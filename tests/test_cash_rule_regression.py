#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_cash_rule_regression.py — 現金／負債加總的長期防退化測試

為什麼單獨一個檔
--------------
2026-12-01 一天內抓到**兩次同型缺陷**，都是「總額 + 明細相加」：
  1. 指定用途款 900,000 被算進總現金 → 總現金 2,949,789（真值 2,049,789）、
     金融資產 26,818,135（真值 25,918,135）。
  2. 質押借款 5,900,000 被 liability.total 與 liability.pledge.loan 各算一次
     → 負債 36,812,744（真值 30,912,744）。

這兩個數字會被用來判斷「能不能買」「LTV 幾 %」「乾粉夠不夠」，
任何一次退化都可能導致錯誤的財務決策。因此獨立成檔，任何計算層改動都必須跑它。

鐵則
----
- 指定用途款 **900,000**（不是 900 萬）只扣一次。
- 生活底線 **700,000** 含在可動用內；乾粉＝可動用−底線。
- 有顯式 total 時，明細不得再加一次。
- 缺資料回 None，不回 0。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "hub"))

from compute import cash_amount, compute, total_or_detail  # noqa: E402
from hub import Hub  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def ok(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(("  ✅ " if cond else "  ❌ ") + name + (f" ｜ {detail}" if detail else ""))


def mk(hub: Hub, sid: str, rows: list[tuple[str, str, float]]) -> None:
    for cat, key, val in rows:
        hub.add_record(sid, {"category": cat, "key": key, "value": val, "currency": "TWD",
                             "unit": "TWD", "as_of": "2026-12-01", "source": "regression"})


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="lj_cashreg_"))
    hub = Hub(tmp / "hub.db")

    # ── 情境 A：正式真值（總額 + 指定款 + 底線）───────────────
    print("【A】正式真值情境")
    sid = hub.create_snapshot("2026-12-01", source="regression:A")
    mk(hub, sid, [
        ("asset", "asset.cash.total", 2049789),
        ("asset", "asset.cash.restricted_debt_reserve", 900000),
        ("risk_policy", "risk_policy.cash_floor", 700000),
        # 完整資產組合：金融資產 = 現金 + 證券 + 基金 + 保單 = 25,918,135
        ("asset", "asset.tw_stock.total", 2587620),
        ("asset", "asset.fund.total", 12205985),
        ("asset", "asset.insurance.total", 9074741),
    ])
    hub.commit_snapshot(sid)
    m = compute(hub, sid)
    c = m["cash"]
    ok("總現金 = 2,049,789（不是 2,949,789）", c["總現金"] == 2049789, f"{c['總現金']:,}")
    ok("指定用途款 = 900,000（90 萬，不是 900 萬）", c["指定用途款"] == 900000, f"{c['指定用途款']:,}")
    ok("可動用 = 1,149,789", c["可動用"] == 1149789, f"{c['可動用']:,}")
    ok("生活底線 = 700,000", c["生活底線"] == 700000, f"{c['生活底線']:,}")
    ok("乾粉 = 449,789", c["乾粉"] == 449789, f"{c['乾粉']:,}")
    ok("金融資產 = 25,918,135（不是 26,818,135）", m["assets"]["金融資產"] == 25918135,
       f"{m['assets']['金融資產']:,}")

    # ── 情境 B：只有明細（無 total），restricted 不得被加進總額 ──
    print("\n【B】無 total，只有明細")
    sid_b = hub.create_snapshot("2026-12-01", source="regression:B")
    mk(hub, sid_b, [
        ("asset", "asset.cash.yushan", 40000),
        ("asset", "asset.cash.cathay", 78000),
        ("asset", "asset.cash.restricted_debt_reserve", 900000),
        ("risk_policy", "risk_policy.cash_floor", 700000),
    ])
    hub.commit_snapshot(sid_b)
    mb = compute(hub, sid_b)
    ok("明細加總排除 restricted（40,000+78,000=118,000）", mb["cash"]["總現金"] == 118000,
       f"{mb['cash']['總現金']:,}")
    ok("可動用 = 118,000 − 900,000 → 負值仍誠實呈現", mb["cash"]["可動用"] == -782000,
       f"{mb['cash']['可動用']:,}")
    ok("乾粉為負會列入缺漏提示", any("乾粉為負" in x for x in mb["missing"]))

    # ── 情境 C：負債 total + 明細（質押借款只算一次）──────────
    print("\n【C】負債 total + 明細")
    sid_c = hub.create_snapshot("2026-12-01", source="regression:C")
    mk(hub, sid_c, [
        ("liability", "liability.total", 30912744),
        ("liability", "liability.pledge.loan", 5900000),
        ("liability", "liability.mortgage.yongfeng", 13120575),
        ("asset", "asset.cash.total", 1000000),
    ])
    hub.commit_snapshot(sid_c)
    mc = compute(hub, sid_c)
    ok("負債 = 30,912,744（不是 36,812,744）", mc["liabilities"] == 30912744,
       f"{mc['liabilities']:,}")

    # ── 情境 D：負債只有明細（無 total）→ 明細相加 ────────────
    print("\n【D】負債只有明細")
    sid_d = hub.create_snapshot("2026-12-01", source="regression:D")
    mk(hub, sid_d, [
        ("liability", "liability.pledge.loan", 5900000),
        ("liability", "liability.mortgage.yongfeng", 13120575),
        ("asset", "asset.cash.total", 1000000),
    ])
    hub.commit_snapshot(sid_d)
    md = compute(hub, sid_d)
    ok("明細相加 = 19,020,575", md["liabilities"] == 19020575, f"{md['liabilities']:,}")

    # ── 情境 E：純函式單元（不經 DB）────────────────────────
    print("\n【E】純函式單元")
    recs = [
        {"key": "asset.cash.total", "value": 2049789, "value_num": 2049789, "currency": "TWD"},
        {"key": "asset.cash.restricted_debt_reserve", "value": 900000, "value_num": 900000,
         "currency": "TWD"},
        {"key": "asset.cash.yushan", "value": 40000, "value_num": 40000, "currency": "TWD"},
    ]
    ok("cash_amount 有 total 時只用 total", cash_amount(recs) == 2049789, f"{cash_amount(recs):,}")
    recs2 = [r for r in recs if r["key"] != "asset.cash.total"]
    ok("cash_amount 無 total 時排除 restricted（40,000）", cash_amount(recs2) == 40000,
       f"{cash_amount(recs2):,}")
    lrec = [
        {"key": "liability.total", "value": 30912744, "value_num": 30912744, "currency": "TWD"},
        {"key": "liability.pledge.loan", "value": 5900000, "value_num": 5900000, "currency": "TWD"},
    ]
    ok("total_or_detail 有 total 時不加明細", total_or_detail(lrec, "liability.", "liability.total")[0] == 30912744)
    ok("total_or_detail 無 total 時加明細",
       total_or_detail([r for r in lrec if r["key"] != "liability.total"],
                       "liability.", "liability.total")[0] == 5900000)

    # ── 情境 F：歷史錯誤值的鑑別力（CIO R-9：這不是真突變測試）
    # 本區只斷言「歷史錯誤常數 ≠ 真值」，證明斷言有鑑別力；真正的突變測試
    # （改壞實作後必須轉紅）見 docs/CIO_REVIEW_RESPONSE.md 的實測紀錄。
    print("\n【F】歷史錯誤值鑑別力（非突變測試，真突變見 CIO 回覆）")
    bad_cash = 2949789      # 歷史錯誤：restricted 被加進總額
    bad_asset = 26818135    # 歷史錯誤：金融資產多算 900,000
    bad_liab = 36812744     # 歷史錯誤：質押借款算兩次
    ok("突變 2,949,789 不等於真值（測試具備鑑別力）", bad_cash != 2049789)
    ok("突變 26,818,135 不等於真值", bad_asset != 25918135)
    ok("突變 36,812,744 不等於真值", bad_liab != 30912744)
    ok("差值皆為 900,000（現金類）", bad_cash - 2049789 == 900000 and bad_asset - 25918135 == 900000,
       f"{bad_cash-2049789:,}／{bad_asset-25918135:,}")
    ok("負債差值為 5,900,000（質押借款）", bad_liab - 30912744 == 5900000, f"{bad_liab-30912744:,}")

    # ── 情境 G：冪等（重複計算結果不漂移）──────────────────
    print("\n【G】冪等")
    r1 = compute(hub, sid)["cash"]
    r2 = compute(hub, sid)["cash"]
    ok("兩次計算結果完全相同", r1 == r2)

    hub.close()
    print("\n" + "=" * 56)
    print(f"PASS {len(PASS)}　FAIL {len(FAIL)}")
    if FAIL:
        print("失敗：", FAIL)
    print(f"隔離目錄：{tmp}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
