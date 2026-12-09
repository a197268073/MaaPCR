"""
角色統計（最小版本）
在「角色強化」畫面，用右邊的 > 逐一切換角色，讀取：
  代號（才能開花分頁的碎片名稱）、角色名、Lv、Rank
寫到 output/角色統計_YYYYMMDD_HHMM.csv（Excel 可直接開）

pipeline 用法：
  "action": "Custom",
  "custom_action": "RosterScan",
  "custom_action_param": {"max_count": 20}
"""
import csv
import json
import re
import time
from datetime import datetime
from pathlib import Path

from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction
from maa.context import Context

# ---------- 座標（1280x720）----------
ROI_NAME = [230, 95, 200, 40]        # 上方角色名橫幅「凱留」
ROI_LV = [270, 550, 100, 32]         # 左下 Lv 數值
ROI_RANK = [370, 515, 110, 30]       # 「RANK 41」
ROI_SHARD = [640, 150, 420, 45]      # 才能開花：碎片名稱
TAB_TALENT = (933, 101)              # 「才能開花」分頁
BTN_NEXT = (1235, 360)               # 右邊的 >
WAIT_TAB = 1.0
WAIT_NEXT = 1.5

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"

# OCR 常把繁體認成簡體，先換回來
S2T = str.maketrans({
    "纯": "純", "净": "淨", "记": "記", "忆": "憶", "碎": "碎", "载": "載",
    "战": "戰", "斗": "鬥", "装": "裝", "备": "備", "专": "專", "用": "用",
    "（": "（", "(": "（", ")": "）",
})
SHARD_RE = re.compile(r"^(.+?)的(純淨)?記憶碎片")


def norm(text: str) -> str:
    return text.translate(S2T).replace(" ", "").strip()


def ocr(context: Context, image, roi) -> str:
    """在 roi 內做 OCR，回傳由左到右串起來的文字"""
    detail = context.run_recognition(
        "Roster_OCR",
        image,
        {"Roster_OCR": {"recognition": "OCR", "roi": roi, "expected": []}},
    )
    if not detail or not getattr(detail, "all_results", None):
        return ""
    parts = sorted(detail.all_results, key=lambda r: (r.box[1] // 15, r.box[0]))
    return norm("".join(r.text for r in parts))


def screencap(context: Context):
    ctrl = context.tasker.controller
    ctrl.post_screencap().wait()
    return ctrl.cached_image


def click(context: Context, xy):
    context.tasker.controller.post_click(*xy).wait()


def stopping(context: Context) -> bool:
    return bool(getattr(context.tasker, "stopping", False))


def read_character(context: Context) -> dict:
    click(context, TAB_TALENT)
    time.sleep(WAIT_TAB)
    img = screencap(context)

    shard_raw = ocr(context, img, ROI_SHARD)
    m = SHARD_RE.match(shard_raw)
    code = m.group(1) if m else ""

    lv = re.sub(r"\D", "", ocr(context, img, ROI_LV))
    rank = re.sub(r"\D", "", ocr(context, img, ROI_RANK))
    # 角色名直接取代號去掉括號的部分；橫幅上的短名字（如「凱留」）OCR 常認錯，只在代號讀不到時才用
    name = re.sub(r"（.*?）$", "", code) if code else ocr(context, img, ROI_NAME)

    note = "" if code else f"碎片名稱讀取失敗：{shard_raw or '空白'}"
    return {"代號": code, "角色名": name, "Lv": lv, "Rank": rank,
            "碎片名稱原文": shard_raw, "備註": note}


@AgentServer.custom_action("RosterScan")
class RosterScan(CustomAction):
    FIELDS = ["序號", "代號", "角色名", "Lv", "Rank", "碎片名稱原文", "備註"]

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            param = json.loads(argv.custom_action_param or "{}")
        except json.JSONDecodeError:
            param = {}
        max_count = int(param.get("max_count", 5))

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        path = OUTPUT_DIR / f"角色統計_{datetime.now():%Y%m%d_%H%M%S}.csv"
        print(f"[Roster] 開始掃描，上限 {max_count} 個，輸出到 {path}")

        first_key = None
        prev_key = None
        # utf-8-sig：讓 Excel 正確顯示中文
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=self.FIELDS)
            writer.writeheader()

            count = 0
            while count < max_count:
                if stopping(context):
                    print("[Roster] 收到停止指令")
                    break

                row = read_character(context)
                key = (row["代號"], row["角色名"], row["Lv"], row["Rank"])

                # 繞一圈回到第一個角色 → 結束
                if first_key is not None and key == first_key:
                    print("[Roster] 已回到第一個角色，掃描完成")
                    break
                # 和上一個一模一樣 → 可能 > 沒點到，重點一次
                if key == prev_key:
                    click(context, BTN_NEXT)
                    time.sleep(WAIT_NEXT)
                    row = read_character(context)
                    key = (row["代號"], row["角色名"], row["Lv"], row["Rank"])
                    if key == prev_key:
                        print("[Roster] 切換角色失敗兩次，停止")
                        break

                count += 1
                row["序號"] = count
                writer.writerow(row)
                f.flush()  # 每筆立刻寫入，中途停止也保得住
                print(f"[Roster] {count}. {row['代號'] or '?'} Lv{row['Lv']} R{row['Rank']}")

                if first_key is None:
                    first_key = key
                prev_key = key

                click(context, BTN_NEXT)
                time.sleep(WAIT_NEXT)

        print(f"[Roster] 共 {count} 筆，已存到 {path}")
        return True
