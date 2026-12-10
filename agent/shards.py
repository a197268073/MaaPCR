"""
碎片統計
在「道具一覽 → 記憶碎片」分頁，逐格點開讀名稱與持有數，輸出：
  output/碎片統計_*.csv

格子上只有頭像和「×數量」，名稱要點開後從右邊說明欄讀。
每次往上拉兩列（畫面約可見三列多），上下頁會重疊一列，用名稱去重；
拉完一頁沒有任何新碎片就代表到底了。

pipeline 用法：
  "action": "Custom", "custom_action": "ShardScan"
"""
import csv
import re
import time
import traceback
from datetime import datetime

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

from roster import OUTPUT_DIR, SHARD_RE, click, ocr, ocr_boxes, screencap, stopping

# ================= 座標（1280x720）=================
ROI_GRID = [60, 90, 720, 520]          # 左邊格子區（不含右邊說明欄）
GRID_TOP = 95                          # 格子區上緣，點擊位置要在這之下
ROI_TITLE = [825, 108, 420, 45]        # 說明欄標題「初音的記憶碎片」
ROI_DETAIL_COUNT = [830, 258, 125, 36]  # 說明欄圖示上的「×963」
# 數量標籤在格子右下，格子中心大約在標籤左上方
CELL_DX, CELL_DY = -30, -45
# 往上拉兩列（列距約 140）
SWIPE_X, SWIPE_FROM, SWIPE_TO = 420, 540, 260

COUNT_RE = re.compile(r"^[XxＸ×]?(\d+)$")


def grid_cells(context: Context, img):
    """回傳畫面上完整可見格子的 (點擊座標, 數量)，由上到下、由左到右"""
    cells = []
    for box, text in ocr_boxes(context, img, ROI_GRID):
        m = COUNT_RE.match(text.replace(" ", ""))
        if not m:
            continue
        x, y, w, h = box
        cx, cy = x + w // 2 + CELL_DX, y + h // 2 + CELL_DY
        if cy - 30 < GRID_TOP:  # 上面被切掉的格子
            continue
        cells.append(((cx, cy), int(m.group(1))))
    # 同一列的 y 會差幾個像素，先依 y 分列（差距 < 40 算同一列），列內再依 x 排
    cells.sort(key=lambda c: c[0][1])
    rows = []
    for c in cells:
        if rows and c[0][1] - rows[-1][0][0][1] < 40:
            rows[-1].append(c)
        else:
            rows.append([c])
    return [c for row in rows for c in sorted(row, key=lambda c: c[0][0])]


def read_detail(context: Context, xy, count, prev_title, tries=8, interval=0.3):
    """點格子後等說明欄換成這一格的內容：標題換了、而且數量對得上"""
    click(context, xy)
    title, dcount = "", None
    for i in range(tries):
        time.sleep(interval)
        img = screencap(context)
        title = ocr(context, img, ROI_TITLE)
        d = re.sub(r"\D", "", ocr(context, img, ROI_DETAIL_COUNT))
        dcount = int(d) if d else None
        if SHARD_RE.match(title) and dcount == count and title != prev_title:
            break
    return title, dcount


def pick_count(grid: int, detail: int) -> int:
    """格子和說明欄的數量對不上時選一個。
    說明欄常把前面的「×」讀成 7 或 3（37 讀成 737、1 讀成 31），這時用格子的；
    其他情況多半是格子的小字讀漏位數（448 讀成 9），用說明欄的。"""
    g, d = str(grid), str(detail)
    if len(d) > len(g) and d.endswith(g):
        return grid
    return detail


def swipe_up(context: Context):
    """用按住→移動→停住→放開的方式捲動，減少慣性造成的多捲"""
    ctrl = context.tasker.controller
    ctrl.post_touch_down(SWIPE_X, SWIPE_FROM).wait()
    steps = 8
    for i in range(1, steps + 1):
        y = SWIPE_FROM + (SWIPE_TO - SWIPE_FROM) * i // steps
        ctrl.post_touch_move(SWIPE_X, y).wait()
        time.sleep(0.05)
    time.sleep(0.4)
    ctrl.post_touch_up().wait()
    time.sleep(0.8)


@AgentServer.custom_action("ShardScan")
class ShardScan(CustomAction):
    FIELDS = ["序號", "代號", "角色名", "種類", "持有數", "碎片名稱原文", "備註"]

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        path = OUTPUT_DIR / f"碎片統計_{datetime.now():%Y%m%d_%H%M%S}.csv"
        print(f"[Shard] 開始掃描，輸出到 {path}")
        seen, prev_title, n = set(), None, 0
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=self.FIELDS)
                writer.writeheader()
                for page in range(200):
                    if stopping(context):
                        print("[Shard] 收到停止指令")
                        break
                    cells = grid_cells(context, screencap(context))
                    new, old = 0, 0
                    for xy, count in cells:
                        if stopping(context):
                            break
                        title, dcount = read_detail(context, xy, count, prev_title)
                        prev_title = title
                        m = SHARD_RE.match(title)
                        if m and title in seen:
                            old += 1
                            continue
                        notes = []
                        if not m:
                            notes.append(f"名稱讀取失敗：{title or '空白'}")
                        if dcount is not None and dcount != count:
                            notes.append(f"格子 {count}／說明欄 {dcount}")
                            count = pick_count(count, dcount)
                        if m:
                            seen.add(title)
                            new += 1  # 只算成功讀到名稱的，避免到底後讀失敗的格子讓它一直捲
                        n += 1
                        code = m.group(1) if m else ""
                        row = {
                            "序號": n,
                            "代號": code,
                            "角色名": re.sub(r"（.*?）", "", code),
                            "種類": "純淨" if m and m.group(2) else "一般",
                            "持有數": count,
                            "碎片名稱原文": title,
                            "備註": "；".join(notes),
                        }
                        writer.writerow(row)
                        f.flush()
                        print(f"[Shard] {n}. {title} ×{count}")
                    if new == 0:
                        print("[Shard] 這一頁沒有新的碎片，掃描完成")
                        break
                    if page > 0 and old == 0:
                        print("[Shard] 警告：這一頁跟上一頁沒有重疊，可能捲太多漏掉一列")
                    swipe_up(context)
        except Exception:
            traceback.print_exc()
        print(f"[Shard] 共 {n} 筆，已存到 {path}")
        return True
