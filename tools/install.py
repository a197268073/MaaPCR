from pathlib import Path

import shutil
import subprocess
import sys
import urllib.request
import zipfile

try:
    import jsonc
except ModuleNotFoundError as e:
    raise ImportError(
        "Missing dependency 'json-with-comments' (imported as 'jsonc').\n"
        f"Install it with:\n  {sys.executable} -m pip install json-with-comments\n"
        "Or add it to your project's requirements."
    ) from e

from configure import configure_ocr_model


working_dir = Path(__file__).parent.parent.resolve()
install_path = working_dir / Path("install")
version = len(sys.argv) > 1 and sys.argv[1] or "v0.0.1"

# the first parameter is self name
if sys.argv.__len__() < 4:
    print("Usage: python install.py <version> <os> <arch>")
    print("Example: python install.py v1.0.0 win x86_64")
    sys.exit(1)

os_name = sys.argv[2]
arch = sys.argv[3]


def get_dotnet_platform_tag():
    """自动检测当前平台并返回对应的dotnet平台标签"""
    if os_name == "win" and arch == "x86_64":
        platform_tag = "win-x64"
    elif os_name == "win" and arch == "aarch64":
        platform_tag = "win-arm64"
    elif os_name == "macos" and arch == "x86_64":
        platform_tag = "osx-x64"
    elif os_name == "macos" and arch == "aarch64":
        platform_tag = "osx-arm64"
    elif os_name == "linux" and arch == "x86_64":
        platform_tag = "linux-x64"
    elif os_name == "linux" and arch == "aarch64":
        platform_tag = "linux-arm64"
    else:
        print("Unsupported OS or architecture.")
        print("available parameters:")
        print("version: e.g., v1.0.0")
        print("os: [win, macos, linux, android]")
        print("arch: [aarch64, x86_64]")
        sys.exit(1)

    return platform_tag


def install_deps():
    if not (working_dir / "deps" / "bin").exists():
        print('Please download the MaaFramework to "deps" first.')
        print('请先下载 MaaFramework 到 "deps"。')
        sys.exit(1)

    if os_name == "android":
        shutil.copytree(
            working_dir / "deps" / "bin",
            install_path,
            dirs_exist_ok=True,
        )
        shutil.copytree(
            working_dir / "deps" / "share" / "MaaAgentBinary",
            install_path / "MaaAgentBinary",
            dirs_exist_ok=True,
        )
    else:
        shutil.copytree(
            working_dir / "deps" / "bin",
            install_path / "runtimes" / get_dotnet_platform_tag() / "native",
            ignore=shutil.ignore_patterns(
                "*MaaDbgControlUnit*",
                "*MaaThriftControlUnit*",
                "*MaaRpc*",
                "*MaaHttp*",
                "plugins",
                "*.node",
                "*MaaPiCli*",
            ),
            dirs_exist_ok=True,
        )
        shutil.copytree(
            working_dir / "deps" / "share" / "MaaAgentBinary",
            install_path / "libs" / "MaaAgentBinary",
            dirs_exist_ok=True,
        )
        shutil.copytree(
            working_dir / "deps" / "bin" / "plugins",
            install_path / "plugins" / get_dotnet_platform_tag(),
            dirs_exist_ok=True,
        )



def install_resource():

    configure_ocr_model()

    shutil.copytree(
        working_dir / "assets" / "resource",
        install_path / "resource",
        dirs_exist_ok=True,
    )
    shutil.copy2(
        working_dir / "assets" / "interface.json",
        install_path,
    )

    with open(install_path / "interface.json", "r", encoding="utf-8") as f:
        interface = jsonc.load(f)

    interface["version"] = version

    with open(install_path / "interface.json", "w", encoding="utf-8") as f:
        jsonc.dump(interface, f, ensure_ascii=False, indent=4)


def install_chores():
    shutil.copy2(
        working_dir / "README.md",
        install_path,
    )
    shutil.copy2(
        working_dir / "LICENSE",
        install_path,
    )
    # MFA 會讀 Assets/logo.ico 當視窗與工作列圖示
    (install_path / "Assets").mkdir(parents=True, exist_ok=True)
    shutil.copy2(
        working_dir / "assets" / "logo.ico",
        install_path / "Assets" / "logo.ico",
    )


# Windows 版附上免安裝的 Python 和 maafw，使用者不用自己裝 Python 也能跑 agent
PYTHON_VERSION = "3.12.10"
MAAFW_PY_VERSION = "5.13.0"  # 要和 install.yml 的 MAAFW_VERSION 一致
# agent 用到的其他套件（roster.py 用 OpenCV 判斷星星顏色）
AGENT_PACKAGES = ["opencv-python-headless==5.1.0.95"]


def install_python():
    if os_name != "win":
        return

    py_arch, pip_platform = {
        "x86_64": ("amd64", "win_amd64"),
        "aarch64": ("arm64", "win_arm64"),
    }[arch]
    url = (
        f"https://www.python.org/ftp/python/{PYTHON_VERSION}/"
        f"python-{PYTHON_VERSION}-embed-{py_arch}.zip"
    )
    python_dir = install_path / "python"
    archive = working_dir / "python-embed.zip"
    print(f"Downloading {url}")
    urllib.request.urlretrieve(url, archive)
    with zipfile.ZipFile(archive) as z:
        z.extractall(python_dir)
    archive.unlink()

    # 免安裝版預設不讀 site-packages，要在 ._pth 加上路徑
    pth = next(python_dir.glob("python*._pth"))
    lines = pth.read_text(encoding="utf-8").splitlines()
    lines = ["import site" if l.strip() == "#import site" else l for l in lines]
    lines.insert(1, "Lib/site-packages")
    pth.write_text("\n".join(lines) + "\n", encoding="utf-8")

    subprocess.check_call(
        [
            sys.executable, "-m", "pip", "install",
            "--target", str(python_dir / "Lib" / "site-packages"),
            "--platform", pip_platform,
            "--python-version", ".".join(PYTHON_VERSION.split(".")[:2]),
            "--only-binary=:all:",
            "--no-compile",
            f"maafw=={MAAFW_PY_VERSION}",
            *AGENT_PACKAGES,
        ]
    )

    # 讓 MFA 用附帶的 Python 啟動 agent
    with open(install_path / "interface.json", "r", encoding="utf-8") as f:
        interface = jsonc.load(f)
    if "agent" in interface:
        interface["agent"]["child_exec"] = "./python/python.exe"
    with open(install_path / "interface.json", "w", encoding="utf-8") as f:
        jsonc.dump(interface, f, ensure_ascii=False, indent=4)


def install_agent():
    shutil.copytree(
        working_dir / "agent",
        install_path / "agent",
        dirs_exist_ok=True,
    )


if __name__ == "__main__":
    install_deps()
    install_resource()
    install_chores()
    install_agent()
    install_python()

    print(f"Install to {install_path} successfully.")
