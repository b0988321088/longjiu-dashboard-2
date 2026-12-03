# -*- coding: utf-8 -*-
"""_apply_policy_us35_20261203.py — 資產配置政策調整（使用者 2026-12-03 Telegram 裁示）

裁示原文（重點）：
  ①「我想要把它設定的比例從 30% 調整到 35%，公差 3%」→ 美股目標 30 → 35，可接受範圍 32–38
  ②「所調整的 5% 部分從防守高股息去做調整」→ 防守型配息目標 17 → 12（六桶合計維持 100）

理由（使用者）：美股超標警告長期存在，但美股部位大部分是基金內的美股且為後收級別
（富達 B 股 C／貝萊德 B11，CDSC 未到期）→ 賣不掉就無法收斂，警告等於噪音。

防守可接受範圍：下限隨目標 -3（14→9）；**上限維持 20 不動**（防守部位約 72% 為後收基金
＋保單內，屬不可減部位，收緊上限只會製造無法執行的減碼訊號）。

本腳本只改 SoT 兩處（thresholds_2026_0915.桶目標_pct、snapshot.可接受範圍_pct），
不動任何金額、不動硬上限（美股硬上限仍 40%）。穿透重算交給 update_data.py（單一寫入者）。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"


def main() -> int:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    shutil.copy2(SNAP, BASE / "snapshot.bak_us35_20261203.json")

    th = snap["thresholds_2026_0915"]
    bt = th["桶目標_pct"]
    before = dict(bt)
    bt["美股市值型"] = 35
    bt["防守型配息"] = 12
    th["說明"] = (
        "所有腳本一律讀本區塊，不得再各自硬編碼；舊值殘留由 check_thresholds.py 掃描擋下｜"
        "2026-12-01 使用者裁決（資產配置政策升級）：台股12／美股30／高股息(防守型配息)17／債券30／"
        "現金10／黃金1＝100；防守資產只含現金＋債券，目標 40%；高股息改列收益型，不得計入防守。"
        "｜2026-12-03 使用者裁決（美股口徑修正）：美股 30→35、防守型配息 17→12，其餘不動，"
        "合計仍為 100；理由＝美股部位多為後收基金/保單內（CDSC 未到期）不可減，長期超標警告無法執行，"
        "改以目標值反映結構現實；減碼紀律不變（僅停新增＋配息導流，不賣後收/保單內）。"
    )

    bands = snap["可接受範圍_pct"]
    b_us = bands["美股市值型成長"]
    b_us["下限"], b_us["上限"] = 32, 38
    b_df = bands["防守型配息"]
    b_df["下限"], b_df["上限"] = 9, 20
    bands["_來源"] = (
        "使用者 2026-12-01 政策升級同步（六桶目標 12/30/17/30/10/1）＋沿用 2026-10-02 裁示②靜默原則、"
        "2026-10-24 債券 ±3 慣例：可接受範圍＝該桶 SoT 目標 ±3；「目標」欄移除，一律派生自 "
        "thresholds_2026_0915.桶目標_pct（避免與政策目標分叉、讓 band_conflicts 真正生效）。"
        "｜2026-12-03 使用者裁決：美股目標 35 → 範圍 32–38；防守目標 12 → 下限下修至 9、"
        "上限維持 20（防守約 72% 為後收/保單內不可減部位，不收緊上限以免產生無法執行的減碼訊號）。"
    )

    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    total = sum(v for k, v in bt.items() if k != "科技")
    print(f"桶目標：{before} → {dict(bt)}")
    print(f"六桶合計（不含科技硬上限）：{total}%")
    print(f"美股 range：{b_us}｜防守 range：{b_df}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
