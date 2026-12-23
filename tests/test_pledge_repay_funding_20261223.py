#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_pledge_repay_funding_20261223.py — 30 萬還本資金防護回歸測試

2026-12-23 使用者核准補做：固定三種情境（足／不足／政策檔缺失 → fail-closed），
另加兩條安全不變量：不動 700,000 生活安全底線、不自動挪用 20 萬房貸指定款。

純函式測試：不呼叫任何還款、交易、網路或子程序；不改 snapshot、不寫任何檔案
（政策檔一律用暫存檔）。
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import sot_targets as sot  # noqa: E402


def _policy(tmpdir: str, total: float = 275205.0) -> str:
    p = Path(tmpdir) / "cash_policy_20261210.json"
    p.write_text(json.dumps({"waterline_reserve": {"total": total}}), encoding="utf-8")
    return str(p)


def _snap(unrestricted: float, restricted_items=None) -> dict:
    return {
        "cash_floor": 700000,
        "cash_layers": {
            "cash_total": unrestricted + 900000,
            "unrestricted_cash": unrestricted,
            "restricted_cash": {"total": 900000, "明細": restricted_items or []},
        },
    }


class TestPledgeRepayFunding(unittest.TestCase):
    def test_1_dispatchable_sufficient_allows(self):
        """情境一：自由調度足 300,000 → 允許，且全數由自由調度支應。"""
        with tempfile.TemporaryDirectory() as td:
            r = sot.pledge_repay_funding(_snap(1317422), 300000, policy_path=_policy(td))
        self.assertTrue(r["allowed"], r)
        self.assertEqual(r["shortfall"], 0.0)
        self.assertEqual(r["from_dispatchable"], 300000.0)
        self.assertEqual(r["from_restricted"], 0.0)
        self.assertFalse(r["policy_missing"])
        # 自由調度 = 可動用 − 生活底線 − 水位保留（不可用生活底線去補）
        self.assertAlmostEqual(r["dispatchable"], 1317422 - 700000 - 275205, places=0)

    def test_2_dispatchable_insufficient_stops(self):
        """情境二：自由調度不足 300,000 → 停止自動還本、重新裁決（即使指定款有錢）。"""
        items = [{"項目": "還債準備金", "金額": 900000, "狀態": "⏳ 保留"}]
        with tempfile.TemporaryDirectory() as td:
            # 可動用 800,000 → 自由調度 = 800,000 − 700,000 − 275,205 < 0 → 0
            r = sot.pledge_repay_funding(_snap(800000, items), 300000, policy_path=_policy(td))
        self.assertFalse(r["allowed"], r)
        self.assertGreater(r["shortfall"], 0)
        self.assertEqual(r["from_dispatchable"], 0.0)
        self.assertEqual(r["from_restricted"], 0.0, "指定款不得自動挪用")
        self.assertIn("停止自動還本", r["stop_reason"])
        self.assertIn("重新", r["stop_reason"])

    def test_3_policy_file_missing_fails_closed(self):
        """情境三：政策檔缺失 → fail-closed，不得回退程式預設值繼續還本。"""
        with tempfile.TemporaryDirectory() as td:
            missing = str(Path(td) / "not_exists.json")
            r = sot.pledge_repay_funding(_snap(1317422), 300000, policy_path=missing)
        self.assertFalse(r["allowed"], r)
        self.assertTrue(r.get("policy_missing"))
        self.assertIsNone(r["dispatchable"], "缺政策檔時不得用預設水位算出可還本額")
        self.assertEqual(r["from_dispatchable"], 0.0)
        self.assertEqual(r["from_restricted"], 0.0)
        self.assertIn("停止自動還本", r["stop_reason"])
        self.assertEqual(r["shortfall"], 300000.0)

    def test_4_mortgage_reserved_not_auto_used(self):
        """不變量：20 萬房貸指定款永久排除（即使自由調度不足也不列入可用額）。"""
        items = [{"項目": "洲際W 房貸預繳（轉入永豐扣款帳戶）", "金額": 200000, "狀態": "⏳ 保留"}]
        with tempfile.TemporaryDirectory() as td:
            r = sot.pledge_repay_funding(_snap(800000, items), 300000, policy_path=_policy(td))
        self.assertFalse(r["allowed"])
        self.assertEqual(r["restricted_available"], 0.0, "房貸指定款不得計入可用")
        self.assertEqual(r["from_restricted"], 0.0)

    def test_5_floor_never_touched(self):
        """不變量：可動用低於 700,000 生活底線 → 自由調度 0、不得還本。"""
        with tempfile.TemporaryDirectory() as td:
            r = sot.pledge_repay_funding(_snap(600000), 300000, policy_path=_policy(td))
        self.assertEqual(r["dispatchable"], 0.0)
        self.assertFalse(r["allowed"])
        self.assertEqual(r["cash_floor"], 700000.0)
        self.assertEqual(r["from_dispatchable"], 0.0)
        self.assertGreaterEqual(r["cash_floor"], 700000.0)

    def test_6_pure_function_no_side_effects(self):
        """純函式：不改輸入 snapshot、不產生檔案。"""
        with tempfile.TemporaryDirectory() as td:
            snap = _snap(1317422)
            before = copy.deepcopy(snap)
            sot.pledge_repay_funding(snap, 300000, policy_path=_policy(td))
            self.assertEqual(snap, before)
            self.assertEqual(sorted(p.name for p in Path(td).iterdir()),
                             ["cash_policy_20261210.json"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
