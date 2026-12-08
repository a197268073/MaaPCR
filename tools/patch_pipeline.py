"""
MaaPCR pipeline 批次修正工具
用法（在專案根目錄執行）：
    python tools/patch_pipeline.py          # 預覽會改哪些地方，不寫檔
    python tools/patch_pipeline.py --apply  # 真的寫入

做三件事：
1. 簡繁容錯：expected 裡常被 OCR 認成簡體的繁體字，改成 [繁简] 都收
2. 點擊重試：有 next 的點擊節點，在 next 最後加上自己
   → 第一下沒點到、畫面沒變時，會再點一次
3. 重試上限：原本不是迴圈的節點，加上 max_hit，避免無限狂點
"""
import json
import re
import sys
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent.parent / "assets" / "resource" / "pipeline"
APPLY = "--apply" in sys.argv
RETRY_MAX_HIT = 6

# 繁體 → 簡體（OCR 常混淆的字）
T2S = {
    "強": "强", "頁": "页", "險": "险", "戰": "战", "鬥": "斗", "領": "领",
    "關": "关", "閉": "闭", "過": "过", "確": "确", "認": "认", "掃": "扫",
    "蕩": "荡", "禮": "礼", "務": "务", "執": "执", "鍵": "键", "開": "开",
    "動": "动", "選": "选", "對": "对", "隊": "队", "競": "竞", "賽": "赛",
    "獎": "奖", "勵": "励", "發": "发", "進": "进", "覽": "览", "場": "场",
    "資": "资", "載": "载", "獲": "获", "體": "体", "經": "经", "當": "当",
    "週": "周", "滿": "满", "點": "点", "從": "从", "續": "续", "結": "结",
    "東": "东", "還": "还", "準": "准", "備": "备", "設": "设", "級": "级",
    "數": "数", "團": "团", "優": "优", "壓": "压", "陣": "阵", "禦": "御", "門": "门", "劇": "剧", "轉": "转", "證": "证", "沒": "没", "復": "复",
}

# 不加點擊重試的節點（切換類、或重複點會出事的）
NO_RETRY = {
    "Gift_UncheckStamina",   # 勾選框：模板只認打勾狀態，本身就安全，但保守起見不動
    "Sch_RunAll",            # 重試由 Sch_Watch / Sch_RunAllRetry 處理，加上自己會連點
    "Common_ClosePopup",     # 保底關彈窗：由 [JumpBack] 回到入口重新判斷，不需要自己重試
    "Startup_DownloadOK",    # 重試經由 Startup_Download 回來，不需要自己重試
}
# 這些前綴的節點會在一次任務裡被正常地多次觸發，不加 max_hit
NO_MAXHIT_PREFIX = ("Common_", "Exp_Event", "Exp_Special", "Startup_")


def widen(expected: str) -> str:
    """把 expected 裡的繁體字換成 [繁简]，已經在 [...] 裡的不動"""
    out, in_class = [], False
    for ch in expected:
        if ch == "[":
            in_class = True
        elif ch == "]":
            in_class = False
        if not in_class and ch in T2S:
            out.append(f"[{ch}{T2S[ch]}]")
        else:
            out.append(ch)
    return "".join(out)


def patch_node(name, node, log):
    changed = False

    # 1. 簡繁容錯
    exp = node.get("expected")
    if isinstance(exp, str):
        new = widen(exp)
        if new != exp:
            log.append(f"  {name}: expected {exp!r} -> {new!r}")
            node["expected"] = new
            changed = True
    elif isinstance(exp, list):
        new = [widen(e) if isinstance(e, str) else e for e in exp]
        if new != exp:
            log.append(f"  {name}: expected {exp!r} -> {new!r}")
            node["expected"] = new
            changed = True

    # 2. 點擊重試
    is_click = node.get("action") == "Click"
    has_recog = node.get("recognition") not in (None, "DirectHit")
    nxt = node.get("next")
    if is_click and has_recog and not nxt and name not in NO_RETRY:
        # 終點節點：點完沒反應就再點；畫面變了就由 Common_End 收尾
        node["next"] = [name, "Common_End"]
        log.append(f"  {name}: 終點節點加上重試 + Common_End")
        changed = True
        if "max_hit" not in node and not name.startswith(NO_MAXHIT_PREFIX):
            node["max_hit"] = RETRY_MAX_HIT
            log.append(f"  {name}: max_hit = {RETRY_MAX_HIT}")
        return changed
    if is_click and has_recog and nxt and name not in NO_RETRY:
        plain = [re.sub(r"^\[JumpBack\]", "", n) for n in nxt]
        already_loop = name in plain
        if not already_loop:
            nxt.append(name)
            log.append(f"  {name}: next 加上自己（重試）")
            changed = True
            # 3. 重試上限
            if "max_hit" not in node and not name.startswith(NO_MAXHIT_PREFIX):
                node["max_hit"] = RETRY_MAX_HIT
                log.append(f"  {name}: max_hit = {RETRY_MAX_HIT}")
    return changed


def main():
    if not PIPELINE_DIR.exists():
        print(f"找不到 {PIPELINE_DIR}，請在專案根目錄執行")
        sys.exit(1)
    total = 0
    common = PIPELINE_DIR / "common.json"
    cdata = json.loads(common.read_text(encoding="utf-8"))
    if "Common_End" not in cdata:
        print("[common.json]\n  新增 Common_End（空節點，用來收尾）")
        cdata["Common_End"] = {}
        if APPLY:
            common.write_text(json.dumps(cdata, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
    for path in sorted(PIPELINE_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        log = []
        file_changed = False
        for name, node in data.items():
            if isinstance(node, dict) and patch_node(name, node, log):
                file_changed = True
        if log:
            print(f"\n[{path.name}]")
            print("\n".join(log))
            total += len(log)
        if APPLY and file_changed:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
    print(f"\n共 {total} 處修改。" + ("已寫入。" if APPLY else "這是預覽，加上 --apply 才會寫入。"))


if __name__ == "__main__":
    main()
