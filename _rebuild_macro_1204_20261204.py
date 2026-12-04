# -*- coding: utf-8 -*-
"""_rebuild_macro_1204_20261204.py — P1 修復：用修好的引擎函式重建 12/04 的
targetAllocation 與 再平衡建議（不重抓行情、不動情境評分/緊急應變）

理由：12/04 13:03 產出的 macro_regime_2026-12-04.json 兩個區塊有缺陷（方向寫死、
未吃可接受範圍、rows 未標示口徑），但當日行情與情境評分已定稿並被日報引用，
重跑 run() 會把 20:xx 的盤後價格寫回、造成與日報不同批。故只就地重建這兩段。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import macro_regime as M

BASE = Path(__file__).resolve().parent
P = BASE / "macro_regime_2026-12-04.json"


def main() -> int:
    snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    old = json.loads(P.read_text(encoding="utf-8"))
    shutil.copy2(P, BASE / ".backup" / "macro_regime_2026-12-04_before_rebuild.json")

    light = old["燈號"]
    regime = old["情境評分"]

    alloc = M.target_allocation(snap, light, regime)
    rb = M._rebalance_suggestion(snap, regime, light)

    out = dict(old)
    out["targetAllocation"] = alloc
    out["再平衡建議"] = rb
    out["修復註記_20261204"] = {
        "時間": "2026-12-04 20:15（台北，P1 修復；未重抓行情、情境評分與緊急應變維持 13:03 版本）",
        "①方向": "再平衡建議的 action 由偏離符號決定（原防守/債券寫死『增持』→ 防守 17.1% 超目標仍建議增持 1,765,811）",
        "②範圍": "先判 snapshot.可接受範圍_pct（10/02 裁示②）：範圍內＝觀察（靜默）；原碼硬編 ±2/±5 階梯",
        "③口徑": "targetAllocation.rows 新增 方向／口徑／現況偏離pp／現況在範圍內／可執行，避免 rows 金額被讀成可執行減碼",
        "④合計": f"紅燈偏移淨 -3pp 導致偏移後合計 {alloc['燈號偏移後合計%']}%（殘差 {alloc['未分配pp(歸現金緩衝)']:+.1f}pp 歸現金）",
        "目標來源": "snapshot.penetration.targets（已含 12/03 政策：美股 35／防守 12，範圍 32–38／9–20）",
        "⑤觀察（未改，另一工單）": (
            "台股紅燈偏移 -2pp 實際不生效：target_allocation 對台股只給 cap、drift=0，"
            "clamp 到 [12,12] 把 -2 吃掉 → 偏移後台股永遠等於目標；因台股 12.8% 在範圍 9–15% 內（靜默）"
            "現階段無錯誤建議，故本次不動行為，僅記錄待評估。"),
    }
    P.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")

    print("== rows ==")
    for r in alloc["rows"]:
        print(f"  {r['資產']}: target={r['target']} 偏移後={r.get('燈號偏移後')} "
              f"金額={r.get('建議金額(±)')} 方向={r.get('方向')} "
              f"現況偏離={r.get('現況偏離pp')} 範圍內={r.get('現況在範圍內')}")
    print("合計校驗:", alloc["合計校驗"])
    print("== 再平衡建議 ==")
    for o in rb["清單"]:
        print(f"  {o['資產']}: 現況{o.get('現況%')}% 目標{o.get('目標%')}% "
              f"偏離{o['偏離pp']:+.1f}pp | {o['建議']} | {o['金額']:,}")
    print("觸發再平衡:", rb["觸發再平衡"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
