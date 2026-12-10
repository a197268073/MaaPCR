"""
角色統計
在「角色強化」畫面，用右邊的 > 逐一切換角色，輸出兩個 CSV（Excel 可直接開）：
  output/角色明細_*.csv      每個造型一行
  output/依角色名彙總_*.csv  同名角色合併（專武2 的純淨碎片可共用）

pipeline 用法：
  "action": "Custom", "custom_action": "RosterScan",
  "custom_action_param": {"max_count": 20}
"""
import csv
import json
import re
import time
import traceback
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

# ================= 座標（1280x720）=================
TAB_TALENT = (933, 101)              # 「才能開花」分頁
TAB_UE = (1027, 101)                 # 「專用裝備」分頁
BTN_NEXT = (1235, 360)               # 右邊的 >

ROI_LV = [270, 550, 100, 32]         # 左下 Lv 數值
ROI_RANK = [370, 515, 110, 30]       # 「RANK 41」
# 才能開花
ROI_SHARD_NAME = [640, 150, 420, 45]     # 「凱留的純淨記憶碎片」
ROI_SHARD_COUNT = [960, 352, 190, 32]    # 「1/120」或「-」
ROI_STARS = (165, 425, 330, 55)          # 星星那一排
# 專用裝備（右側面板，預設顯示專武1）
ROI_UE_TITLE = [640, 150, 420, 45]       # 專武名稱，無專武時是「???」
ROI_UE_CAP = [1050, 150, 210, 40]        # 「強化Lv上限 290」或「SP」
ROI_UE_ICON = [880, 295, 120, 35]        # 圖示下方的「Lv290」「LvMAX」
ROI_UE2_STARS = (388, 172, 104, 22)      # 專武2 格子下方的小星星
ROI_UE2_PLUS = (425, 125, 55, 55)        # 專武2 未裝備時的黃色加號

WAIT_TAB = 1.0
WAIT_NEXT = 1.5
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "output"

# ================= 碎片消耗 =================
SP_COST = 300                         # 專武SP（一般碎片）
SIX_STAR_COST = 50                    # 升 6★：一般 50 + 自己造型的純淨 50
UE2_COST = {0: 0, 1: 60, 2: 75, 3: 95, 4: 120, 5: 150}   # 專武2 累計（純淨，同名共用）


def ue1_cost(cap: int) -> int:
    """專武1 依強化上限換算已消耗的一般碎片"""
    if cap <= 0:
        return 0
    if cap <= 130:
        return 50 + (max(cap, 30) - 30) // 20 * 10
    if cap <= 230:
        return 100 + (cap - 130) // 10 * 15
    return 250 + (min(cap, 370) - 230) // 10 * 5


# ================= 工具 =================
S2T = str.maketrans({"纯": "純", "净": "淨", "浄": "淨", "记": "記", "忆": "憶", "载": "載",
                     "恰": "怜",  # OCR 常把「怜」讀成「恰」，角色名沒有「恰」
                     "(": "（", ")": "）", "?": "？"})
SHARD_RE = re.compile(r"^(.+?)的(純淨)?記憶碎片")


def norm(text: str) -> str:
    return text.translate(S2T).replace(" ", "").strip()


def ocr(context: Context, image, roi) -> str:
    detail = context.run_recognition(
        "Roster_OCR", image,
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


def color_runs(img, roi, lo, hi, frac=0.55, min_len=8) -> int:
    """在 roi 裡依欄位投影，數某個顏色有幾塊（星星會黏在一起，所以不用連通區域）"""
    x, y, w, h = roi
    hsv = cv2.cvtColor(img[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    col = (cv2.inRange(hsv, np.array(lo), np.array(hi)) > 0).sum(0)
    if col.max() < 10:
        return 0
    on = list(col > col.max() * frac) + [False]
    runs, length = 0, 0
    for v in on:
        if v:
            length += 1
        else:
            if length >= min_len:
                runs += 1
            length = 0
    return runs


def color_pixels(img, roi, lo, hi) -> int:
    x, y, w, h = roi
    hsv = cv2.cvtColor(img[y:y + h, x:x + w], cv2.COLOR_BGR2HSV)
    return int((cv2.inRange(hsv, np.array(lo), np.array(hi)) > 0).sum())


GOLD = ([15, 110, 170], [35, 255, 255])
PINK = ([150, 60, 180], [178, 255, 255])
PLUS = ([15, 130, 180], [35, 255, 255])


def digits(s: str) -> str:
    return re.sub(r"\D", "", s)


# ================= 讀一個角色 =================
def open_tab(context: Context, tab, roi, ready, tries=8, interval=0.4):
    """點分頁後等到 roi 的文字符合 ready 才回傳，避免畫面還沒切換就讀到舊內容"""
    click(context, tab)
    time.sleep(WAIT_TAB)
    for _ in range(tries):
        img = screencap(context)
        text = ocr(context, img, roi)
        if ready(text):
            return img, text
        time.sleep(interval)
    return img, text


def read_talent(context: Context, row: dict, notes: list):
    # 才能開花分頁的標題是「…記憶碎片」
    img, raw = open_tab(context, TAB_TALENT, ROI_SHARD_NAME, lambda t: bool(SHARD_RE.match(t)))
    row["碎片名稱原文"] = raw
    m = SHARD_RE.match(raw)
    if m:
        row["代號"] = m.group(1)
        row["角色名"] = re.sub(r"（.*?）", "", m.group(1))
    else:
        notes.append(f"碎片名稱讀取失敗：{raw or '空白'}")
    pure = bool(m and m.group(2))

    gold = color_runs(img, ROI_STARS, *GOLD)
    pink = color_runs(img, ROI_STARS, *PINK)
    star = 6 if gold >= 5 and (pink > 0 or pure) else gold
    row["星級"] = star or ""
    if star == 0:
        notes.append("星級讀取失敗")
    if pure and star != 6:
        notes.append("有純淨碎片但不是6★，星級待確認")

    cnt = ocr(context, img, ROI_SHARD_COUNT)
    mc = re.search(r"(\d+)/\d+", cnt)
    if mc:
        row["持有一般碎片"] = int(mc.group(1))
        row["碎片來源"] = "才能開花"

    lv = digits(ocr(context, img, ROI_LV))
    row["Lv"] = lv[-3:] if len(lv) > 3 else lv  # 等級最多 3 位數，實測 400 曾讀成 4400
    row["Rank"] = digits(ocr(context, img, ROI_RANK))


def read_ue(context: Context, row: dict, notes: list):
    # 專用裝備分頁的標題是專武名稱或「？？？」，還顯示「記憶碎片」代表還沒切過去
    img, title = open_tab(context, TAB_UE, ROI_UE_TITLE, lambda t: bool(t) and "記憶碎片" not in t)
    cap_text = ocr(context, img, ROI_UE_CAP)
    icon = ocr(context, img, ROI_UE_ICON).upper()

    if re.fullmatch(r"[？]{2,}", title) or not title:
        row["專武1"] = "無"
        cap = 0
    elif "SP" in cap_text.upper() or "SP" in icon:
        row["專武1"] = "SP"
        cap = 370
    else:
        mcap = re.search(r"(\d{2,3})", cap_text)
        cap = int(mcap.group(1)) if mcap else 0
        lv = digits(icon).lstrip("0")
        if "MAX" in icon:
            row["專武1"] = "MAX"
            cap = cap or 370
        elif not cap and not lv:
            # 有專武但還沒裝備：沒有上限文字，圖示下也沒有 Lv（實測胡桃（聖誕節））
            row["專武1"] = "未裝備"
        else:
            # 圖示下的 Lv 常多讀到前面的字（330 讀成 7330、30 讀成 530），取不超過上限的最長尾段
            if cap:
                lv = next((lv[i:] for i in range(len(lv)) if int(lv[i:]) <= cap), lv)
            row["專武1"] = lv or "?"
            if not cap:
                notes.append(f"專武上限讀取失敗：{cap_text or '空白'}")
    row["專武1上限"] = cap or ""

    if color_pixels(img, ROI_UE2_PLUS, *PLUS) > 150:
        row["專武2"] = "未裝備"
        ue2 = 0
    else:
        ue2 = color_runs(img, ROI_UE2_STARS, *GOLD, min_len=4)
        row["專武2"] = ue2 or ""
    return cap, min(ue2, 5)


def read_character(context: Context) -> dict:
    row, notes = {}, []
    try:
        read_talent(context, row, notes)
        cap, ue2 = read_ue(context, row, notes)
        six = row.get("星級") == 6
        row["已用一般碎片"] = ue1_cost(cap) + (SP_COST if row.get("專武1") == "SP" else 0) \
            + (SIX_STAR_COST if six else 0)
        row["專武2已用純淨"] = UE2_COST[ue2]
        row["6★已用純淨"] = SIX_STAR_COST if six else 0
    except Exception as e:  # 單一角色出錯不要中斷整個掃描
        notes.append(f"錯誤：{e}")
        traceback.print_exc()
    row["備註"] = "；".join(notes)
    return row


# ================= 主流程 =================
@AgentServer.custom_action("RosterScan")
class RosterScan(CustomAction):
    FIELDS = ["序號", "代號", "角色名", "星級", "Lv", "Rank", "專武1", "專武1上限", "專武2",
              "已用一般碎片", "專武2已用純淨", "6★已用純淨", "持有一般碎片", "碎片來源",
              "碎片名稱原文", "備註"]
    SUM_FIELDS = ["角色名", "造型數", "代號列表", "專武2已用純淨合計", "6★已用純淨合計",
                  "已用一般碎片合計"]

    @staticmethod
    def key(row):
        # 代號每個造型唯一；讀不到代號時才用其他欄位組合
        return row.get("代號") or (row.get("碎片名稱原文"), row.get("星級"), row.get("Lv"),
                                   row.get("Rank"), row.get("專武1"), row.get("專武2"))

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            param = json.loads(argv.custom_action_param or "{}")
        except json.JSONDecodeError:
            param = {}
        max_count = int(param.get("max_count", 5))

        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
        detail_path = OUTPUT_DIR / f"角色明細_{stamp}.csv"
        print(f"[Roster] 開始掃描，上限 {max_count} 個，輸出到 {detail_path}")

        rows, first_key, prev_key = [], None, None
        with open(detail_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=self.FIELDS, extrasaction="ignore")
            writer.writeheader()
            while len(rows) < max_count:
                if stopping(context):
                    print("[Roster] 收到停止指令")
                    break
                row = read_character(context)
                k = self.key(row)
                # 還是上一個角色：先多等一下（換角色有時比較慢），仍然沒換才再按一次 >
                # 不直接重按，避免畫面只是慢了一點卻被跳過一個角色
                retry = 0
                while k == prev_key and retry < 3:
                    retry += 1
                    if retry == 3:
                        click(context, BTN_NEXT)
                    time.sleep(WAIT_NEXT)
                    row = read_character(context)
                    k = self.key(row)
                if k == prev_key:
                    print("[Roster] 切換角色失敗，停止")
                    break
                if first_key is not None and k == first_key:
                    print("[Roster] 已回到第一個角色，掃描完成")
                    break
                row["序號"] = len(rows) + 1
                rows.append(row)
                writer.writerow(row)
                f.flush()
                print(f"[Roster] {row['序號']}. {row.get('代號') or '?'} "
                      f"★{row.get('星級')} 專武1={row.get('專武1')} 專武2={row.get('專武2')}")
                first_key = first_key or k
                prev_key = k
                click(context, BTN_NEXT)
                time.sleep(WAIT_NEXT)

        self.write_summary(rows, OUTPUT_DIR / f"依角色名彙總_{stamp}.csv")
        print(f"[Roster] 共 {len(rows)} 筆，已存到 {OUTPUT_DIR}")
        return True

    def write_summary(self, rows, path):
        groups = defaultdict(list)
        for r in rows:
            groups[r.get("角色名") or "（未知）"].append(r)
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=self.SUM_FIELDS)
            w.writeheader()
            for name, rs in groups.items():
                w.writerow({
                    "角色名": name,
                    "造型數": len(rs),
                    "代號列表": "、".join(r.get("代號") or "?" for r in rs),
                    "專武2已用純淨合計": sum(r.get("專武2已用純淨", 0) for r in rs),
                    "6★已用純淨合計": sum(r.get("6★已用純淨", 0) for r in rs),
                    "已用一般碎片合計": sum(r.get("已用一般碎片", 0) for r in rs),
                })