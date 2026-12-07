#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_limited_mode.py — 限額模式驗收測試（v2-20261201，23 案）

對應使用者 2026-12-01 核可的 23 項測試：
  L1  FROZEN 零買進           L13 SUSPENDED_CLEARED 無 token 拒絕
  L2  解凍後 limited 額度      L14 新 token 恢復
  L3  51.99 仍 limited         L15 舊 token 失效
  L4  52.00 暫停               L16 暫停期 LTV 回 45 不自動買
  L5  池跌2% 暫停              L17 第 5 批拒絕
  L6  53 停止加碼              L18 月累計滿拒絕
  L7  70 減碼處置              L19 常態/機會額度不混用
  L8  池值 8 天 fail-closed    L20 機會額度二次發放拒絕
  L9  Σ成分≠合計 fail-closed   L21 跨月歸零
  L10 機會額度可用條件         L22 frozen 與 state 矛盾 → frozen 優先
  L11 SUSPENDED_CLEARED 不授權 L23 round 邊界 51.9999→52.00
  L12 frozen 時不得設 ACTIVE_LIMITED
"""
import copy
import json
import sys
from datetime import date, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import sot_targets as st

SNAP = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
TODAY = date.today()
PERIOD = TODAY.strftime("%Y-%m")
RESULTS = []


def ck(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("✅ " if ok else "❌ ") + name + (f"｜{detail}" if detail else ""))


def base():
    """乾淨基底：維持凍結（現況），參數照定稿。"""
    s = copy.deepcopy(SNAP)
    s["buy_limit_policy"] = {
        "版本": "v2-20261201", "state": "FROZEN", "授權等級": "none",
        "月額度_twd": 37498, "單筆上限_twd": 10000, "月批數上限": 4,
        "period": PERIOD, "月累計_used_twd": 0, "月批數_used": 0,
        "機會額度_twd": 112447, "機會額度_LTV上限_pct": 50.0,
        "機會額度_locked": False, "回凍_LTV_pct": 52.0,
        "基準池值": None, "基準日": None,
    }
    s["manual_unfreeze_token"] = None
    s["manual_freeze_state"] = {
        "frozen": True, "下令人": "使用者", "下令時間": "2026-11-16",
        "原因": "測試基底（人工凍結）", "解凍授權": None,
    }
    return s


def set_ltv(s, pct):
    """以借款金額反推指定 LTV（借款 = 池 × pct）。

    2026-12-07 修復：sot_targets 自 2026-11-18 起 LTV 取「自算 vs 銀行 App 判定」較保守者
    （max）。本函式若只改借款，App 判定值（snapshot.ltv_stage_now，範例 51.13%）會永遠壓在上面，
    導致 L3 以後每個情境都停在 51.13 → 測試失效。因此同步把 App 判定值設為同一目標值，
    讓「自算＝銀行截圖」雙源一致（測試本來就假設兩者相同）。
    """
    pool = float(s["funds_cathay"])
    s["fund_pledge_loan"] = pool * pct / 100.0
    stage = s.get("ltv_stage_now")
    if isinstance(stage, dict):
        stage["LTV_pct"] = float(pct)
        stage["判定日"] = TODAY.isoformat()
    return s


def scale_pool(s, ratio):
    """整池等比縮放（維持 Σ成分 = 合計 = funds_cathay）。"""
    bd = s["fund_breakdown_cathay"]
    for k in list(bd.keys()):
        bd[k] = round(bd[k] * ratio, 2)
    pool = round(sum(bd.values()), 2)
    s["funds_cathay"] = pool
    bb = s["funds_cathay_breakdown"]
    for k in list(bb.keys()):
        bb[k] = round(float(bb[k]) * ratio, 2)
    pl = s["cathay_pledge_0911"]["擔保池"]
    for k in list(pl.keys()):
        if k in ("合計", "資料日", "note_20261201"):
            continue
        pl[k] = round(float(pl[k]) * ratio, 2)
    pl["合計"] = pool
    tr = s["cathay_pledge_0911"]["擔保池_來源追溯"]
    for k, v in tr.items():
        if isinstance(v, dict) and "金額" in v:
            v["金額"] = round(float(v["金額"]) * ratio, 2)
    return s


def grant(s, gid="ufz-test-001"):
    s["manual_unfreeze_token"] = {
        "grant_id": gid, "授權人": "使用者",
        "授權時間": "2026-12-01T15:00:00+08:00", "理由": "測試用授權",
        "mode": "limited", "consumed_at": None, "invalidated_at": None,
    }
    s["buy_limit_policy"]["active_grant_id"] = gid
    return s


def unfreeze(s, gid="ufz-test-001"):
    s["manual_freeze_state"] = {
        "frozen": False, "下令人": "使用者", "下令時間": "2026-12-01",
        "原因": "測試解凍", "解凍授權": {"授權人": "使用者", "grant_id": gid},
    }
    grant(s, gid)
    s["buy_limit_policy"]["state"] = "ACTIVE_LIMITED"
    s["buy_limit_policy"]["基準池值"] = float(s["funds_cathay"])
    s["buy_limit_policy"]["基準日"] = TODAY.isoformat()
    return s


print("=" * 74)
print("🧪 限額模式驗收測試（23 案）")
print("=" * 74)

# L1
s = base()
bl = st.buy_limit_state(s)
ck("L1 FROZEN＋LTV 51.13% → 零買進", bl["state"] == "FROZEN" and bl["單筆可下"] == 0,
   f"state={bl['state']}／單筆可下={bl['單筆可下']}")

# L2
s = unfreeze(set_ltv(base(), 51.13))
bl = st.buy_limit_state(s)
ck("L2 解凍＋51.13% → ACTIVE_LIMITED 且額度正確",
   bl["state"] == "ACTIVE_LIMITED" and bl["單筆可下"] == 10000 and bl["月額度"] == 37498,
   f"state={bl['state']}／單筆可下={bl['單筆可下']}")

# L3
s = unfreeze(set_ltv(base(), 51.99))
bl = st.buy_limit_state(s)
ck("L3 51.99% → 仍 ACTIVE_LIMITED", bl["state"] == "ACTIVE_LIMITED", f"state={bl['state']}")

# L4
s = unfreeze(set_ltv(base(), 52.00))
bl = st.buy_limit_state(s)
ck("L4 52.00% → SUSPENDED", bl["state"] == "SUSPENDED", f"state={bl['state']}／{bl['suspend_reasons'][:1]}")

# L5
# 2026-12-07 修復：R2 依裁決維持「嚴格 <2%」，故跌剛好 2% 不得觸發（邊界即政策）。
# 原案例用 0.98 期待暫停，前提已失效 → 改用 0.975（跌 2.5%，真跨門檻），並改驗 R2 命中。
s = unfreeze(base())
s = scale_pool(s, 0.975)
bl = st.buy_limit_state(s)
has_r2 = any(str(r).startswith("R2") for r in bl["suspend_reasons"])
ck("L5 池跌 2.5% → SUSPENDED（R2 命中；2% 整點因嚴格 < 不觸發）",
   bl["state"] == "SUSPENDED" and has_r2,
   f"state={bl['state']}／reasons={[str(r)[:24] for r in bl['suspend_reasons']]}")
# L5b 邊界：跌剛好 2.0% 不得觸發 R2（政策嚴格 <）
s = unfreeze(base())
s = scale_pool(s, 0.98)
bl = st.buy_limit_state(s)
ck("L5b 池跌剛好 2.0% → 不觸發 R2（嚴格小於）",
   not any(str(r).startswith("R2") for r in bl["suspend_reasons"]),
   f"reasons={[str(r)[:24] for r in bl['suspend_reasons']]}")

# L6
s = unfreeze(set_ltv(base(), 53.00))
g = st.investment_gate(s)
ltv_leg = g["ltv_leg"]
ck("L6 53.00% → 停止加碼（硬否決）",
   (not g["買進授權"]) and ("停止" in str(ltv_leg.get("動作")) or ltv_leg.get("passed") is False),
   f"動作={ltv_leg.get('動作')}")

# L7
s = unfreeze(set_ltv(base(), 70.00))
ltv_leg = st.ltv_hard_gate(s)
ck("L7 70.00% → 減碼處置", "減碼" in str(ltv_leg.get("動作")), f"動作={ltv_leg.get('動作')}")

# L8
s = unfreeze(base())
s["cathay_pledge_0911"]["擔保池"]["資料日"] = (TODAY - timedelta(days=8)).isoformat()
bl = st.buy_limit_state(s)
ck("L8 池值 8 天 → fail-closed 暫停",
   bl["state"] == "SUSPENDED" and any("R4" in r for r in bl["suspend_reasons"]),
   str(bl["suspend_reasons"][:1]))

# L9
s = unfreeze(base())
tr = s["cathay_pledge_0911"]["擔保池_來源追溯"]
first = [k for k, v in tr.items() if isinstance(v, dict) and "金額" in v][0]
tr[first]["金額"] = float(tr[first]["金額"]) + 50000
bl = st.buy_limit_state(s)
ck("L9 Σ成分≠合計 → fail-closed", bl["state"] == "SUSPENDED" and any("Σ" in r for r in bl["suspend_reasons"]),
   str([r for r in bl["suspend_reasons"] if "Σ" in r][:1]))

# L10
s = unfreeze(set_ltv(base(), 49.9))
s["buy_limit_policy"]["基準池值"] = float(s["funds_cathay"])
s["penetration"]["actual_pct"]["台股市值型成長"] = 12.0
bl = st.buy_limit_state(s)
opp = bl["機會額度"]
ck("L10 LTV 49.9%＋池≥基準＋台股<13% → 機會額度可用",
   opp["可用"] and opp["額度"] == 112447, f"可用={opp['可用']}／額度={opp['額度']:,.0f}／{opp['原因']}")

# L11
s = unfreeze(set_ltv(base(), 52.00))
s["buy_limit_policy"]["state"] = "SUSPENDED"
s["buy_limit_policy"]["active_grant_id"] = None
s = set_ltv(s, 51.13)  # 條件解除
bl = st.buy_limit_state(s)
ck("L11 SUSPENDED＋條件解除 → SUSPENDED_CLEARED 且不授權",
   bl["state"] == "SUSPENDED_CLEARED" and bl["單筆可下"] == 0,
   f"state={bl['state']}／單筆可下={bl['單筆可下']}")

# L12
s = base()
try:
    st.set_buy_limit_state(s, "ACTIVE_LIMITED", by="tester", reason="測試")
    ok12 = False
    detail12 = "未拋錯（應拒絕）"
except ValueError as e:
    ok12 = True
    detail12 = str(e)[:40]
ck("L12 frozen=true 時寫入 ACTIVE_LIMITED → 拒絕", ok12, detail12)

# L13
s = unfreeze(base())
s["manual_unfreeze_token"] = None
s["buy_limit_policy"]["state"] = "SUSPENDED_CLEARED"
bl = st.buy_limit_state(s)
ck("L13 SUSPENDED_CLEARED＋無 token → 拒絕", bl["state"] == "SUSPENDED_CLEARED" and bl["單筆可下"] == 0,
   f"state={bl['state']}／{bl['理由'][:28]}")

# L14
s = unfreeze(base())
bl = st.buy_limit_state(s)
ck("L14 SUSPENDED_CLEARED＋新 token → ACTIVE_LIMITED", bl["state"] == "ACTIVE_LIMITED", f"state={bl['state']}")

# L15
s = unfreeze(base())
s["manual_unfreeze_token"]["invalidated_at"] = "2026-12-01T16:00:00+08:00"
bl = st.buy_limit_state(s)
ck("L15 舊 token（已作廢）→ 拒絕", bl["state"] != "ACTIVE_LIMITED" and bl["單筆可下"] == 0,
   f"state={bl['state']}")

# L16
s = unfreeze(set_ltv(base(), 52.00))
s["buy_limit_policy"]["state"] = "SUSPENDED"
s["manual_unfreeze_token"]["invalidated_at"] = "2026-12-01T16:00:00+08:00"
s = set_ltv(s, 45.00)
bl = st.buy_limit_state(s)
ck("L16 暫停期 LTV 回 45% → 仍 SUSPENDED_CLEARED（不自動買）",
   bl["state"] == "SUSPENDED_CLEARED" and bl["單筆可下"] == 0, f"state={bl['state']}")

# L17
s = unfreeze(base())
s["buy_limit_policy"]["月批數_used"] = 4
bl = st.buy_limit_state(s)
ck("L17 月已 4 批，第 5 批 → 拒絕", bl["單筆可下"] == 0 and bl["批數可下"] == 0,
   f"批數可下={bl['批數可下']}／單筆可下={bl['單筆可下']}")

# L18
s = unfreeze(base())
s["buy_limit_policy"]["月累計_used_twd"] = 37498
bl = st.buy_limit_state(s)
ck("L18 月累計已滿 → 拒絕", bl["單筆可下"] == 0, f"月剩餘={bl['月剩餘']}／單筆可下={bl['單筆可下']}")

# L19
s = unfreeze(set_ltv(base(), 49.9))
s["buy_limit_policy"]["基準池值"] = float(s["funds_cathay"])
s["penetration"]["actual_pct"]["台股市值型成長"] = 12.0
bl = st.buy_limit_state(s)
ck("L19 常態與機會額度不混用",
   bl["單筆可下"] == 10000 and bl["機會額度"]["額度"] == 112447 and bl["單筆可下"] != bl["機會額度"]["額度"],
   f"常態單筆={bl['單筆可下']}／機會={bl['機會額度']['額度']:,.0f}")

# L20
s = unfreeze(set_ltv(base(), 49.9))
s["buy_limit_policy"]["基準池值"] = float(s["funds_cathay"])
s["buy_limit_policy"]["機會額度_locked"] = True
s["penetration"]["actual_pct"]["台股市值型成長"] = 12.0
bl = st.buy_limit_state(s)
ck("L20 機會額度已鎖定 → 不二次發放", not bl["機會額度"]["可用"], str(bl["機會額度"]["原因"][:1]))

# L21
s = unfreeze(base())
s["buy_limit_policy"]["period"] = "2026-11"
s["buy_limit_policy"]["月累計_used_twd"] = 37498
s["buy_limit_policy"]["月批數_used"] = 4
bl = st.buy_limit_state(s)
ck("L21 跨月 → 額度與批數歸零",
   bl["月累計"] == 0 and bl["批數已用"] == 0 and bl["單筆可下"] == 10000,
   f"月累計={bl['月累計']}／批數={bl['批數已用']}／單筆可下={bl['單筆可下']}")

# L22
s = unfreeze(base())
s["manual_freeze_state"]["frozen"] = True   # 與 state=ACTIVE_LIMITED 矛盾
bl = st.buy_limit_state(s)
g = st.investment_gate(s)
ck("L22 frozen 與 state 矛盾 → frozen 優先（不授權）",
   bl["state"] == "FROZEN" and not g["買進授權"], f"state={bl['state']}／buy={g['買進授權']}")

# L23
s = unfreeze(base())
pool = float(s["funds_cathay"])
s["fund_pledge_loan"] = pool * 51.9999 / 100.0
bl = st.buy_limit_state(s)
raw = float(s["fund_pledge_loan"]) / pool * 100
ck("L23 51.9999% → round 後 52.00 → SUSPENDED",
   bl["state"] == "SUSPENDED", f"raw={raw:.4f}／round={round(raw,2)}／state={bl['state']}")

print("-" * 74)
ok = sum(1 for _, o, _ in RESULTS if o)
print(f"合計 {len(RESULTS)} 項｜PASS {ok}｜FAIL {len(RESULTS)-ok}")
if ok == len(RESULTS):
    print("✅ 全數通過")
else:
    print("❌ 未過：", [n for n, o, _ in RESULTS if not o])
    sys.exit(1)
