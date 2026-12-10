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
ROW_H = 140

COUNT_RE = re.compile(r"^[XxＸ×]?(\d+)$")
# 五欄格子的中心 x（固定），列的 y 才從數量標籤推算
COLS = [122, 266, 410, 554, 699]
COL_TOL = 60


def grid_cells(context: Context, img):
    """回傳畫面上完整可見格子的 (點擊座標, 數量)，由上到下、由左到右。
    數量標籤是小字，OCR 偶爾會漏讀或黏在一起，所以格子位置不靠標籤：
    欄位用固定的 x，只要一列有任何一個標籤讀到就知道那一列的 y；
    標籤沒讀到的格子數量填 None，點開後用說明欄的數量。
    畫面最後一列只取到最右邊有讀到標籤的那欄（清單最後一列可能沒排滿），
    反正它下一頁會變成第一列再讀一次。"""
    labels = []
    for box, text in ocr_boxes(context, img, ROI_GRID):
        m = COUNT_RE.match(text.replace(" ", ""))
        if not m:
            continue
        x, y, w, h = box
        cx, cy = x + w // 2 + CELL_DX, y + h // 2 + CELL_DY
        if cy - 30 < GRID_TOP:  # 上面被切掉的格子
            continue
        col = min(range(len(COLS)), key=lambda i: abs(COLS[i] - cx))
        if abs(COLS[col] - cx) > COL_TOL:
            continue
        labels.append((cy, col, int(m.group(1))))
    # 同一列的 y 會差幾個像素，依 y 分列（差距 < 40 算同一列）
    labels.sort()
    rows = []
    for lb in labels:
        if rows and lb[0] - rows[-1][-1][0] < 40:
            rows[-1].append(lb)
        else:
            rows.append([lb])
    cells = []
    for r, row in enumerate(rows):
        ys = sorted(lb[0] for lb in row)
        y = ys[len(ys) // 2]
        found = {}
        for _, col, c in row:
            found.setdefault(col, c)
        last_col = len(COLS) - 1 if r < len(rows) - 1 else max(found)
        cells += [((COLS[col], y), found.get(col)) for col in range(last_col + 1)]
    return cells


def rows_of(cells):
    """把格子依 y 分列，回傳每列的數量 tuple"""
    rows, last_y = [], None
    for (x, y), c in cells:
        if last_y is None or y - last_y >= 40:
            rows.append([])
        rows[-1].append(c)
        last_y = y
    return [tuple(r) for r in rows]


def stable_cells(context: Context, tries=10):
    """等清單停下來：連續兩次截圖的格子位置都差不多，才回傳"""
    prev = grid_cells(context, screencap(context))
    for _ in range(tries):
        time.sleep(0.3)
        cur = grid_cells(context, screencap(context))
        if len(cur) == len(prev) and all(
                abs(a[0][0] - b[0][0]) <= 4 and abs(a[0][1] - b[0][1]) <= 4 for a, b in zip(cur, prev)):
            return cur
        prev = cur
    return prev


def read_detail(context: Context, xy, count, prev_title, tries=8, interval=0.3):
    """點格子後等說明欄換成這一格的內容：標題換了、而且數量對得上。
    標題一直沒換（點了沒反應）就再點一次；回傳 changed 表示說明欄有沒有換過"""
    title, dcount = "", None
    for attempt in range(3):
        click(context, xy)
        for i in range(tries):
            time.sleep(interval)
            img = screencap(context)
            title = ocr(context, img, ROI_TITLE)
            d = re.sub(r"\D", "", ocr(context, img, ROI_DETAIL_COUNT))
            dcount = int(d) if d else None
            if SHARD_RE.match(title) and count in (None, dcount) and title != prev_title:
                return title, dcount, True
        if title != prev_title:
            return title, dcount, True  # 有換，只是數量對不上（格子小字讀錯），交給 pick_count
    return title, dcount, False


def pick_count(grid: int, detail: int) -> int:
    """格子和說明欄的數量對不上時選一個。
    說明欄常把前面的「×」讀成 7 或 3（37 讀成 737、1 讀成 31），這時用格子的；
    其他情況多半是格子的小字讀漏位數（448 讀成 9），用說明欄的。"""
    g, d = str(grid), str(detail)
    # 只有多一位、而且多出來的是 7 或 3 才是「×」誤讀；162 和 2 這種是格子讀漏了
    if len(d) == len(g) + 1 and d[0] in "73" and d.endswith(g):
        return grid
    return detail


def drag(context: Context, y_from, y_to):
    """用按住→移動→停住→放開的方式捲動，減少慣性造成的多捲"""
    ctrl = context.tasker.controller
    ctrl.post_touch_down(SWIPE_X, y_from).wait()
    steps = 8
    for i in range(1, steps + 1):
        y = y_from + (y_to - y_from) * i // steps
        ctrl.post_touch_move(SWIPE_X, y).wait()
        time.sleep(0.05)
    time.sleep(0.4)
    ctrl.post_touch_up().wait()


def next_page(context: Context, anchor: str, pos: dict, prev_title, rows=2):
    """往上拉 rows 列。上一頁最後一列的第一格（anchor）應該跑到新一頁的第一列：
    點新一頁第一列的格子，名稱是 anchor 或更前面的碎片就代表有重疊；
    是沒看過、或比 anchor 更後面的碎片，就是拉過頭，往回拉一列再確認。
    不能只比數量，因為常有一整列數量都一樣（例如全是 5）。
    點了說明欄沒換的格子不能拿來判斷（標題還是上一頁最後一格），改點同一列下一格。
    回傳 (cells, prev_title, 已經點過的格子 {序號: 結果}, 有沒有往回拉)"""
    drag(context, SWIPE_FROM, SWIPE_FROM - ROW_H * rows)
    cells = stable_cells(context)
    backed = False
    for _ in range(3):
        if not cells or anchor not in pos:
            return cells, prev_title, {}, backed
        first_row = len(rows_of(cells)[0])
        pre, probe = {}, None
        for i in range(first_row):
            res = read_detail(context, cells[i][0], cells[i][1], prev_title)
            pre[i + 1] = res
            prev_title = res[0]
            if res[2] and SHARD_RE.match(res[0]):
                probe = res[0]
                break
        if probe is None or (probe in pos and pos[probe] <= pos[anchor]):
            return cells, prev_title, pre, backed
        print("[Shard] 拉過頭，往回拉一列")
        drag(context, SWIPE_TO, SWIPE_TO + ROW_H)
        cells = stable_cells(context)
        backed = True
    print("[Shard] 警告：找不到跟上一頁重疊的列，可能漏掉碎片")
    return cells, prev_title, {}, backed


@AgentServer.custom_action("ShardScan")
class ShardScan(CustomAction):
    FIELDS = ["序號", "代號", "角色名", "種類", "持有數", "碎片名稱原文", "備註"]

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        path = OUTPUT_DIR / f"碎片統計_{datetime.now():%Y%m%d_%H%M%S}.csv"
        print(f"[Shard] 開始掃描，輸出到 {path}")
        seen, prev_title, n = set(), None, 0
        pos = {}  # 碎片名稱 → 在清單裡的順序，用來確認捲動有沒有過頭
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=self.FIELDS)
                writer.writeheader()
                cells, pre, backed, step = stable_cells(context), {}, False, 2
                for page in range(200):
                    if stopping(context):
                        print("[Shard] 收到停止指令")
                        break
                    new = 0
                    rows = rows_of(cells)
                    anchor_idx = len(cells) - len(rows[-1]) if rows else 0
                    anchor = None
                    for idx, (xy, count) in enumerate(cells, 1):
                        if stopping(context):
                            break
                        if idx in pre:
                            title, dcount, changed = pre[idx]  # 確認重疊時已經點過這一格
                        else:
                            title, dcount, changed = read_detail(context, xy, count, prev_title)
                        if not changed:
                            # 點了兩次說明欄都沒換：可能真的是同一格，也可能點沒反應，記下來方便查
                            print(f"[Shard] 注意：第 {page + 1} 頁第 {idx} 格（×{count}）點了說明欄沒變化")
                        prev_title = title
                        m = SHARD_RE.match(title)
                        if m and changed and title not in pos:
                            pos[title] = len(pos)
                        if idx - 1 == anchor_idx and m:
                            anchor = title
                        if m and title in seen:
                            continue
                        notes = []
                        if not m:
                            notes.append(f"名稱讀取失敗：{title or '空白'}")
                        if count is None:
                            notes.append("格子數量沒讀到，用說明欄的")
                            count = dcount if dcount is not None else ""
                        elif dcount is not None and dcount != count:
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
                        if backed and step == 2:
                            # 剛往回拉過：這頁全看過是正常的，改成只往上拉一列再看一次
                            step = 1
                        else:
                            print("[Shard] 這一頁沒有新的碎片，掃描完成")
                            break
                    else:
                        step = 2
                    cells, prev_title, pre, backed = next_page(context, anchor, pos, prev_title, step)
        except Exception:
            traceback.print_exc()
        print(f"[Shard] 共 {n} 筆，已存到 {path}")
        return True
