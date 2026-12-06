#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""L1-B 數字一致性測試（B 組）：bundle 每個欄位 vs 引擎原始檔逐欄比對。

只讀正式區檔案（不寫），bundle 取自沙盒 OUT/。任何一欄不等就 FAIL。
"""
from __future__ import annotations

import glob
import json
import os
import sys

SB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.environ.get("LJ_REPO") or (SB if os.path.isfile(os.path.join(SB, "snapshot.json")) else os.path.abspath(os.path.join(SB, "..", "longjiu_system")))
BUNDLE = next((q for q in (os.path.join(SB, "data", "live_bundle.json"), os.path.join(SB, "OUT", "live_bundle.json")) if os.path.isfile(q)), os.path.join(SB, "data", "live_bundle.json"))

pass_n = fail_n = 0


def check(name, got, want):
    global pass_n, fail_n
    if got == want:
        pass_n += 1
        print(f"PASS  {name}")
    else:
        fail_n += 1
        print(f"FAIL  {name}\n      bundle={got!r}\n      engine={want!r}")


def jload(p):
    return json.load(open(p, encoding="utf-8"))


def latest(pat):
    fs = sorted(glob.glob(os.path.join(REPO, pat)))
    return fs[-1] if fs else None


B = jload(BUNDLE)
D = B["domains"]

# ── drawdown ──
src = jload(latest("data/drawdown_*.json"))
p = D["drawdown"]["payload"]
check("drawdown.assets.end", p["assets"]["end"], src["assets"]["end"])
check("drawdown.assets.chg", p["assets"]["chg"], src["assets"]["chg"])
check("drawdown.p2t.pct", p["p2t"]["pct"], src["p2t"]["pct"])
check("drawdown.peak.date", p["peak"]["date"], src["peak"]["date"])
check("drawdown.period.end", p["period"]["end"], src["period"]["end"])
check("drawdown.attrib_top3", len(p["attrib_top3"]), len(src.get("attrib", src.get("attrib_top3", []))[:3]))

# ── twr ──
src = jload(latest("data/twr_consistency_*.json"))
p = D["twr"]["payload"]
check("twr.canonical.twr_pct", p["canonical"]["twr_pct"], src["canonical"]["twr_pct"])
check("twr.canonical.days", p["canonical"]["days"], src["canonical"]["days"])
check("twr.canonical.snap_date", p["canonical"]["snap_date"], src["canonical"]["snap_date"])
check("twr.result", p["result"], src["result"])
check("twr.diff_pp", p["diff_pp"], src["diff_pp"])

# ── valuation ──
src = jload(latest("data/fund_nav_*.json"))
p = D["valuation"]["payload"]
check("valuation.total.uncovered_truth_twd", p["total"]["uncovered_truth_twd"], src["total"]["uncovered_truth_twd"])
check("valuation.total.diff_pct", p["total"]["diff_pct"], src["total"]["diff_pct"])
check("valuation.allianz_b.coverage_pct", p["accounts"]["allianz_b"]["coverage_pct"],
      src["accounts"]["allianz_b"]["coverage_pct"])
check("valuation.allianz_b.diff_twd", p["accounts"]["allianz_b"]["diff_twd"],
      src["accounts"]["allianz_b"]["diff_twd"])
_oldest = min((v.get("nav_date") for v in (src.get("navs") or {}).values() if v.get("nav_date")), default=None)
check("valuation.nav_oldest", p["nav_oldest"], _oldest)

# ── dis ──
src = jload(latest("data/dis_status_*.json"))
p = D["dis"]["payload"]
check("dis.status", p["status"], src["status"])
check("dis.layers.L2_financial", p["layers"]["L2_financial"], src["layers"]["L2_financial"])
check("dis.market_conclusion_allowed", p["market_conclusion_allowed"], src["market_conclusion_allowed"])
check("dis.items 數", len(p["items"]), len(src["items"]))
def _norm(v):
    if isinstance(v, dict):
        return {k: _norm(x) for k, x in v.items() if x is not None}
    return v


check("dis.items 日期", [_norm(i.get("value")) for i in p["items"]],
      [_norm(i.get("value")) for i in src["items"]])

# ── radar ──
src = jload(os.path.join(REPO, "radar_state.json"))
p = D["radar"]["payload"]
check("radar.外資連日", p["外資連日"], src.get("twse", {}).get("外資連日") or src.get("外資連日"))
check("radar.外資連日_日期", p["外資連日_日期"],
      (src.get("twse") or {}).get("外資連日_日期") or src.get("外資連日_日期"))
check("radar.last_run(日)", D["radar"]["source_as_of"], src["last_run"][:10])

# ── macro ──
src = jload(latest("macro_regime_*.json"))
p = D["macro"]["payload"]
check("macro.燈號", p["燈號"], src["燈號"])
check("macro.US30Y", p["主觸發"]["US30Y"], round(src["主觸發"]["US30Y"], 6))
check("macro 已停用含科技穿透曝險", p["輔助因子_已停用"], ["科技穿透曝險"])
check("macro 不再輸出 14.0", "科技穿透曝險" in p["輔助因子"], False)

# ── penetration ──
snap = jload(os.path.join(REPO, "snapshot.json"))
p = D["penetration"]["payload"]
pen = snap["penetration"]
check("penetration.actual_pct", p["actual_pct"], pen["actual_pct"])
check("penetration.updated_at", p["updated_at"], pen["updated_at"])
check("penetration.total_assets", p["total_assets"], snap["total_assets"])
check("penetration 無持股層", "holdings" in p, False)

# ── verifier ──
src = jload(latest("data/verifier_heartbeat*.json"))
p = D["verifier"]["payload"]
check("verifier.pass_count", p.get("pass_count"), src.get("pass_count"))

print(f"\n{'='*56}\n{pass_n} PASS / {fail_n} FAIL")
sys.exit(1 if fail_n else 0)
