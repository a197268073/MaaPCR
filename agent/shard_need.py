"""
碎片需求計算
讀 output 資料夾裡最新的「角色統計」和「碎片統計」，算每個角色升到 5★、專武1 升滿還差多少一般碎片：
  output/碎片需求_*.csv

不操作遊戲，也可以直接執行：python agent/shard_need.py
"""
import csv
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from maa.agent.agent_server import AgentServer
from maa.context import Context
from maa.custom_action import CustomAction

from roster import OUTPUT_DIR, ue1_cost

# 升星需要的一般碎片（升到 5★ 為止；1★、2★ 目前沒有角色，數字還沒確認）
STAR_UP = {3: 120, 4: 150}
UE1_FULL = ue1_cost(370)

FIELDS = ["序號", "代號", "角色名", "星級", "專武1", "專武1上限", "升5★需要", "專武1需要",
          "合計需要", "持有一般碎片", "還差", "備註"]


def latest(prefix: str) -> Path:
    files = sorted(OUTPUT_DIR.glob(f"{prefix}_*.csv"))
    if not files:
        raise FileNotFoundError(f"output 資料夾裡沒有「{prefix}」的 CSV，請先跑對應的統計")
    return files[-1]


def read_csv(path: Path) -> list:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def need_for(row: dict, notes: list):
    star = int(row["星級"]) if row.get("星級", "").isdigit() else 0
    star_need = 0
    if not star:
        notes.append("星級不明")
    for s in range(star, 5) if star else []:
        if s in STAR_UP:
            star_need += STAR_UP[s]
        else:
            notes.append(f"{s}→{s + 1}★ 消耗未設定")

    ue1 = row.get("專武1", "")
    cap = row.get("專武1上限", "")
    if ue1 in ("MAX", "SP"):
        ue1_need = 0
    elif ue1 in ("無", ""):
        ue1_need = 0
    elif ue1 == "未裝備":
        ue1_need = UE1_FULL
    elif cap.isdigit():
        ue1_need = UE1_FULL - ue1_cost(int(cap))
    else:
        ue1_need = 0
        notes.append("專武1上限不明")
    return star_need, ue1_need


def compute() -> Path:
    roster_path, shard_path = latest("角色統計"), latest("碎片統計")
    roster, shards = read_csv(roster_path), read_csv(shard_path)
    if roster and "專武1上限" not in roster[0]:
        raise ValueError(f"{roster_path.name} 是舊格式，請用新版重跑角色統計")
    held = {r["代號"]: int(r["持有數"]) for r in shards
            if r.get("種類") == "一般" and r.get("持有數", "").isdigit()}

    out = OUTPUT_DIR / f"碎片需求_{datetime.now():%Y%m%d_%H%M%S}.csv"
    total_short = 0
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for i, r in enumerate(roster, 1):
            notes = []
            star_need, ue1_need = need_for(r, notes)
            need = star_need + ue1_need
            have = held.get(r.get("代號", ""), 0)
            short = max(need - have, 0)
            total_short += short
            w.writerow({
                "序號": i, "代號": r.get("代號", ""), "角色名": r.get("角色名", ""),
                "星級": r.get("星級", ""), "專武1": r.get("專武1", ""),
                "專武1上限": r.get("專武1上限", ""),
                "升5★需要": star_need, "專武1需要": ue1_need, "合計需要": need,
                "持有一般碎片": have, "還差": short, "備註": "；".join(notes),
            })
    print(f"[ShardNeed] 角色：{roster_path.name}，碎片：{shard_path.name}")
    print(f"[ShardNeed] 全部角色合計還差 {total_short} 片，已存到 {out}")
    return out


@AgentServer.custom_action("ShardNeed")
class ShardNeed(CustomAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            compute()
            return True
        except Exception as e:
            print(f"[ShardNeed] 失敗：{e}")
            return False


if __name__ == "__main__":
    compute()
