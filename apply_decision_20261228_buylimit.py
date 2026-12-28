#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2026-12-28 決策落地：限額模式維持 SUSPENDED（不開新 grant）＋三個再談閘門。

使用者 2026-12-28 核准（提案：維持 SUSPENDED、不開新 grant；複核日 2027-01-05）：
  ① data/buy_limit_review_20270105.json  — 決策與三閘門定版（機器可讀）
  ② schedule_events.json                  — 2027-01-05 複核事件（去重）
  ③ pending_decisions.json                — 觀測卡（已確認；due 2027-01-05）
  ④ snapshot.buy_limit_review_20261228    — 指向決策檔（供報表引用）

現金保留口徑固定 463,564（＝可動用 1,163,564 − 底線 700,000，公式派生；不另存 463,000）。
"""
import json
from datetime import datetime
from pathlib import Path
import sys

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import pending_store  # noqa: E402

TODAY = "2026-12-28"
DUE = "2027-01-05"
CARD_ID = "pend-20261228-buylimit-suspended"

DECISION = {
    "定版": "2026-12-28 使用者核准（Telegram 提案：維持 SUSPENDED，不開新 grant）",
    "結論": "限額模式維持 state=SUSPENDED（顯示 SUSPENDED_CLEARED）；不開新 grant；條件解除不等於自動解凍",
    "複核日": DUE,
    "複核腳本": "python buy_limit_review_gates.py",
    "三個再談閘門": [
        {"id": "G1", "條件": "可動用現金 ≥ 2,500,000（basis＝unrestricted_cash；指定款 900,000 不計入達標）",
         "2026-12-28_現值": 1163564, "通過": False,
         "進度_pct": 46.5,
         "並列": {"總水庫": 2063564, "總水庫_pct": 82.5, "保留口徑": 463564, "保留口徑_pct": 18.5},
         "備註": "缺口 1,336,436（可動用 46.5%）｜並列 總水庫 2,063,564（82.5%）／保留 463,564（18.5%）"},
        {"id": "G2", "條件": "質押 LTV ≤ 50.00%（回凍線 52.00%，留 2pp 緩衝）",
         "2026-12-28_現值": 51.13, "通過": False, "備註": "距回凍線僅 0.87pp；池值再跌約 1.7% 即觸 R1"},
        {"id": "G3", "條件": "US30Y < 5.20 且不在紅線區間（≥5.30 連續天數 0）",
         "2026-12-28_現值": 5.432, "通過": False, "備註": "紅線連續 84 日 → 階段 4；長債新增凍結仍獨立生效"},
    ],
    "規則": "三閘門全數成立才提請開新授權（state→ACTIVE_LIMITED＋新 grant_id；舊 A-2026-12-03-1420 作廢不動、不重用）",
    "現金保留口徑": {
        "值": 463564,
        "公式": "可動用 1,163,564 − 生活底線 700,000",
        "顯示": "儀表短寫「約 46.4 萬」；不得另存 463,000 寫死值",
    },
    "state_at_核准": {"policy_state": "SUSPENDED", "resolved": "SUSPENDED_CLEARED", "單筆可下": 0},
}

EVENT = {
    "date": DUE,
    "status": "📋 複核",
    "item": "🔒 限額模式複核：維持 SUSPENDED／不開新 grant — 三閘門 G1 現金≥2,500,000／G2 LTV≤50%／G3 US30Y<5.20",
    "importance": "medium",
    "category": "決策",
    "note": ("2026-12-28 使用者核准：維持 SUSPENDED、不開新 grant。本日執行 python buy_limit_review_gates.py "
             "看三閘門；全數成立才提請開新授權（state→ACTIVE_LIMITED＋新 grant_id，舊 A-2026-12-03-1420 作廢不動）。"
             "定版＝data/buy_limit_review_20270105.json。"),
}

CARD = {
    "date": TODAY,
    "id": CARD_ID,
    "title": "限額模式維持 SUSPENDED（不開新 grant）｜複核 2027-01-05",
    "status": "已確認",
    "status_raw": ("⏸ 2026-12-28 使用者核准：維持 SUSPENDED、不開新 grant；三閘門（G1 現金≥2,500,000／"
                   "G2 LTV≤50%／G3 US30Y<5.20）全數成立才提請開新授權；複核日 2027-01-05"),
    "needs_due_date": False,
    "due_date": DUE,
    "due_date_source": "既有文字（2026-12-28 裁決：2027-01-05 真值日複核）",
    "last_confirmed": TODAY,
    "owner": "CEO",
    "external_owner": None,
    "tags": "限額模式,SUSPENDED,治理,複核,限額",
    "note": ("2026-12-28 核准內容：①限額模式維持 SUSPENDED（風控 R1–R4 全解除，但 state 仍 SUSPENDED，不自動解凍）"
             "②不開新 grant（舊 A-2026-12-03-1420 作廢不動）③三個再談閘門：G1 現金總額≥2,500,000、G2 質押 LTV≤50.00%、"
             "G3 US30Y<5.20 且不在紅線區間；全數成立才提請新授權 ④現金保留口徑固定 463,564（可動用−底線，公式派生）"
             "⑤複核日 2027-01-05，執行 python buy_limit_review_gates.py。同日現值：現金 2,063,564／LTV 51.13%／US30Y 5.432%。"),
}


def main() -> int:
    # ① 決策檔
    dp = BASE / "data" / "buy_limit_review_20270105.json"
    dp.parent.mkdir(parents=True, exist_ok=True)
    dp.write_text(json.dumps(DECISION, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("① 決策檔 →", dp.name)

    # ② schedule_events（去重：同日 + item 含「限額模式複核」）
    ep = BASE / "schedule_events.json"
    evs = json.loads(ep.read_text(encoding="utf-8"))
    if any(str(e.get("date")) == DUE and "限額模式複核" in str(e.get("item", "")) for e in evs):
        print("② schedule_events：已存在，略過")
    else:
        evs.append(EVENT)
        ep.write_text(json.dumps(evs, ensure_ascii=False, indent=2), encoding="utf-8")  # 守門：schedule_events.json canonical indent=2、無尾換行
        print("② schedule_events：新增 1 筆（", DUE, "）")

    # ③ pending_decisions（走 pending_store 交易 + 語意驗證）
    pp = BASE / "pending_decisions.json"
    with pending_store.transaction(pp) as tx:
        cards = tx.data
        if any(isinstance(c, dict) and c.get("id") == CARD_ID for c in cards):
            print("③ pending_decisions：已存在，略過")
        else:
            cards.append(CARD)
            pending_store._validate_pending_semantics(pp, cards)
            tx.stage(cards)
            print("③ pending_decisions：新增卡", CARD_ID)

    # ④ snapshot 指向（供報表／下次真值日引用；不覆寫 policy.state）
    sp = BASE / "snapshot.json"
    snap = json.loads(sp.read_text(encoding="utf-8"))
    blk = {
        "核准日": TODAY,
        "結論": "維持 SUSPENDED（不開新 grant）",
        "複核日": DUE,
        "決策檔": "data/buy_limit_review_20270105.json",
        "複核腳本": "buy_limit_review_gates.py",
        "三個閘門": ["G1 現金≥2,500,000", "G2 LTV≤50.00%", "G3 US30Y<5.20"],
        "現金保留": 463564,
        "更新時間": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    if snap.get("buy_limit_review_20261228") != blk:
        snap["buy_limit_review_20261228"] = blk
        sp.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")  # canonical：indent=1、無尾換行
        print("④ snapshot.buy_limit_review_20261228 已寫入")
    else:
        print("④ snapshot：已存在，略過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
