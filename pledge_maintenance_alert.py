#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pledge_maintenance_alert.py — 國泰基金質押「維持率」每日監控（2026-11-02 使用者核准）

背景（為什麼要有這支）：
    國泰世華「特金質借」以國泰直購三檔基金（富達全球動能 B／貝萊德智慧數據 B11／聯博全球多元收益 AD）
    為擔保池，實撥 590 萬。銀行級距（使用者 2026-11-02 確認）：維持率 160% = 通知、140% = 繳款（追繳）。
    這兩檔後收基金 2029/8、2029/9 才免罰 → **追繳時不能靠賣擔保品補**，唯一緩衝是可動用現金
    與提前還本。故必須在跌破 160% 之前就有預警，而不是等銀行簡訊。

算什麼（全部動態，禁寫死金額）：
    維持率 = 擔保池市值 ÷ 質押借款 × 100
    擔保池市值 = snapshot.funds_cathay_breakdown 逐檔加總（缺則回退 funds_cathay）
    質押借款   = snapshot.fund_pledge_loan（=0 視為無質押 → 靜默）
    門檻       = snapshot.cathay_pledge_0911.維持率_通知線／維持率_繳款線（字串或數字皆可）
                 ＋警示線 = 通知線 + WARN_BUFFER_PP（預設 5pp → 165%），可用 維持率_警示線 覆寫

燈號與輸出（no_agent watchdog 模式：空 stdout = 不推播）：
    🔴 已跌破繳款線（140%）：需補繳，附「補回繳款線／補回通知線」所需還本金額
    🟠 已跌破通知線（160%）：銀行會通知，先備現金
    🟡 進入警示區（165%）：提前預警，距離試算
    🟢 正常：不輸出（--always 可強制輸出）

防噪音（monitor-noise-governance）：
    同一燈號、同一日只推一次（state 檔：pledge_maintenance_state.json）。
    燈號惡化當下必推（不受同日限制）。

續約倒數（2026-11-10 新增，使用者核准）：
    合約是「只繳息＋每年續約」，銀行一年一決 → 到期不續約即一次還本。
    倒數里程碑 T-90／T-60／T-30／T-7／T-0，**每個里程碑只推一次**（記在 state 的
    renewal_announced），且與維持率燈號各自獨立觸發（綠燈日照樣可推續約倒數）。
    到期日換了（已續約）→ renewal_maturity 變動即重置清單，不會被上一輪紀錄吃掉。
    訊息為 advisory-only：只列缺口與續約必問四項，不產生還本／資金調度指令。

用法：
    python pledge_maintenance_alert.py            # cron no_agent
    python pledge_maintenance_alert.py --always    # 人工檢查，一律輸出（不寫 state）
    python pledge_maintenance_alert.py --json      # 機器可讀（含 renewal 區塊）
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
STATE = BASE / "pledge_maintenance_state.json"

WARN_BUFFER_PP = 5.0          # 警示線 = 通知線 + 5pp（刻意常數：緩衝寬度，非金額）
DEFAULT_NOTICE = 160.0        # 銀行未提供時的預設級距（使用者 2026-11-02 確認）
DEFAULT_PAY = 140.0
# 續約倒數里程碑（天）。每個里程碑一生只推一次，狀態記在 pledge_maintenance_state.json。
# 為什麼要有：合約是「只繳息＋每年續約」，銀行一年一決 → 到期不續約即一次還本，
# 這是最容易被忽略的單點（2026-11-10 使用者核准，來源：威利財經角 QA '台灣版買借死'）。
RENEWAL_MILESTONES = (90, 60, 30, 7)


def _num(v, default=None):
    """把 '160%' / 160 / '160' 一律解析成 float。"""
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace("%", "").replace(",", "").strip())
    except Exception:
        return default


def _load(p: Path, default=None, retries: int = 3, wait: float = 0.25):
    """讀 JSON；失敗重試（2026-12-11：同分鐘可能有其他 cron 正在寫 snapshot，非原子寫入會讀到半截）。"""
    for i in range(max(1, retries)):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            if i + 1 < retries:
                time.sleep(wait)
    return default


def compute(snap: dict) -> dict:
    br = snap.get("funds_cathay_breakdown") or {}
    pool = sum(float(v or 0) for v in br.values()) if br else float(snap.get("funds_cathay") or 0)
    loan = float(snap.get("fund_pledge_loan") or 0)
    cp = snap.get("cathay_pledge_0911") or {}
    notice = _num(cp.get("維持率_通知線"), DEFAULT_NOTICE)
    pay = _num(cp.get("維持率_繳款線"), DEFAULT_PAY)
    warn = _num(cp.get("維持率_警示線"), notice + WARN_BUFFER_PP)
    ratio = (pool / loan * 100.0) if loan > 0 else None
    # 2026-11-06（使用者裁決）：LTV 內部停止線。LTV＝借款÷池市值，與銀行維持率互為倒數，不得混用。
    ltv = (loan / pool * 100.0) if pool > 0 else None
    _bands = (snap.get("thresholds_2026_0915") or {}).get("ltv分級_pct") or {}
    ltv_stop = _num(_bands.get("黃上限"), 53)
    ltv_target = _num(_bands.get("單池上限"), 50)
    # ── 2026-11-16（使用者裁決「照草案」）：LTV 第二段六段分級 ──
    # 只做判讀與提示，不產生任何下單／調度指令。
    ltv_stage = None
    if ltv is not None:
        _stages = _bands.get("階段_20261116") or {}
        _green = _num(_bands.get("綠上限"), 45)
        _cuts = [("綠_正常", _green)]
        for _k, _dflt in (("警戒", 53.0), ("一階", 57.0), ("二階", 60.0), ("三階", 62.5)):
            _cuts.append((_k, _num((_stages.get(_k) or {}).get("上限"), _dflt)))
        ltv_stage = "斷路"
        for _name, _up in _cuts:
            if ltv < _up:
                ltv_stage = _name
                break
    _stage_act = ((_bands.get("階段_20261116") or {}).get(ltv_stage) or {}).get("動作") if ltv_stage else None
    # 2026-11-19：池值估值日。LTV 用的是 snapshot 的國泰明細，明細落後幾天，
    #   算出的 LTV 就只是「下限」——今天的跌幅還沒進池值。提示時必須講清楚，
    #   否則會把「51% 還沒到 53%」誤讀成安全（實際可能已經跨線）。
    _navd = snap.get("fund_nav_dates") or {}
    cathay_nav_date = next((v for k, v in _navd.items() if "國泰" in str(k)), None)
    return {"pool": pool, "loan": loan, "ratio": ratio,
            "ltv": ltv, "ltv_stop": ltv_stop, "ltv_target": ltv_target,
            "ltv_stage": ltv_stage, "ltv_stage_action": _stage_act,
            "ltv_unfreeze_ltv": (_num(_bands.get("黃上限"), 53)
                                 if _bands.get("ltv條件啟用") is False
                                 else _num(_bands.get("解凍上限", _bands.get("綠上限")), 50)),
            "ltv_gate_on": (_bands.get("ltv條件啟用") is not False),
            "cathay_nav_date": cathay_nav_date,
            "notice": notice, "pay": pay, "warn": warn,
            "rate": snap.get("fund_pledge_rate"), "due_day": snap.get("fund_pledge_due_day")}


def level_of(m: dict) -> str:
    if m["ratio"] is None:
        return "none"
    r = m["ratio"]
    if r <= m["pay"]:
        return "red"
    if r <= m["notice"]:
        return "orange"
    if r <= m["warn"]:
        return "yellow"
    return "green"


# ── 2026-11-16（使用者裁決「照草案」＋「必還」）：LTV 階段提示與解凍提醒 ──
# 純提示：只判讀階段與解凍條件，不產生任何下單／還本／質押指令。
_LTV_SEV = {"綠_正常": 0, "警戒": 1, "一階": 2, "二階": 3, "三階": 4, "斷路": 5}
UNFREEZE_CASH_FLOOR = 700000.0


def _usable_cash(snap: dict):
    cl = snap.get("cash_layers") or {}
    for v in (cl.get("unrestricted_cash"), cl.get("可動用現金"),
              (snap.get("cash_now") or {}).get("unrestricted_cash"), snap.get("cash_usable")):
        if isinstance(v, (int, float)) and v:
            return float(v)
    return None


def stage_block(m: dict, snap: dict) -> str:
    ltv, stage = m.get("ltv"), m.get("ltv_stage")
    if ltv is None or not stage:
        return ""
    usable = _usable_cash(snap)
    floor = UNFREEZE_CASH_FLOOR
    L = [f"【LTV 階段】{ltv:.2f}% → {stage}",
         f"· 動作：{m.get('ltv_stage_action') or '—'}"]
    # 2026-11-19：池值落後就明說「這是下限」。跨線判斷靠這行才不會誤讀成安全。
    _cn = m.get("cathay_nav_date")
    if _cn:
        try:
            from datetime import date as _date
            from date_integrity import parse_date as _pd, trading_days_between as _tdb
            _d = _pd(_cn)
            if _d:
                _lag = _tdb(_d, _date.today())
                if _lag >= 1:
                    L.append(f"· ⚠️ 池值估值日 {_d.isoformat()}（落後 {_lag} 個交易日）→ "
                             f"LTV {ltv:.2f}% 是下限，實際可能更高")
        except Exception:  # noqa: BLE001  日期模組異常不得讓告警整則消失
            pass
    _cap = float(m.get('ltv_unfreeze_ltv') or 50)
    _gate_on = bool(m.get('ltv_gate_on', True))
    if not _gate_on:
        L.append(f"· 解凍門檻：質押 LTV 條件已取消（2026-11-24 裁決）→ 僅保留 "
                 f"{_cap:.0f}% 政策停止線與追繳硬否決；加碼仍須逐筆下令")
    elif stage == "綠_正常" or (ltv is not None and ltv <= _cap):
        if usable is not None:
            ok = usable >= floor
            L.append(f"· 解凍條件：LTV≤{_cap:.0f}%＋可動用現金 ≥ {floor:,.0f}"
                     f"（現 {usable:,.0f}{'，✅ 已符合' if ok else '，❌ 未達'}）")
        L.append("· ⚠️ 解凍不自動生效：仍需一次明確裁決（Telegram ✅ 落 dashboard_decisions）；"
                 "本則只通知「符合條件」，不代表已解凍")
    else:
        L.append(f"· 解凍門檻：LTV≤{_cap:.0f}% 且可動用現金 ≥ {floor:,.0f}，需明確裁決")
    return "\n".join(L)


def renewal_info(snap: dict) -> dict:
    """續約到期日與剩餘天數。來源：snapshot.fund_pledge_maturity（缺則 cathay_pledge_0911.到期日）。

    欄位值是「2027-09-29（每年續約）」這種帶註記的字串 → 只取第一個 YYYY-MM-DD，
    取不到就回 None（不猜、不預設日期）。
    """
    raw = str(snap.get("fund_pledge_maturity") or "").strip()
    if not raw:
        raw = str((snap.get("cathay_pledge_0911") or {}).get("到期日") or "").strip()
    mt = re.search(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if not mt:
        return {"maturity": None, "days_left": None, "raw": raw}
    try:
        mat = date(int(mt.group(1)), int(mt.group(2)), int(mt.group(3)))
    except ValueError:
        return {"maturity": None, "days_left": None, "raw": raw}
    return {"maturity": mat.isoformat(), "days_left": (mat - date.today()).days, "raw": raw}


def renewal_milestone(info: dict) -> str | None:
    """回傳「已進入哪個倒數視窗」的鍵（T-90／T-60／T-30／T-7／T-0）；>90 天回 None。

    必須由小到大掃（7→30→60→90）才不會在剩 30 天時誤報 T-90（2026-11-10 自測抓到）。
    """
    d = info.get("days_left")
    if d is None:
        return None
    if d <= 0:
        return "T-0"
    for mm in sorted(RENEWAL_MILESTONES):
        if d <= mm:
            return f"T-{mm}"
    return None


def renewal_block(info: dict, m: dict, due_key: str, surplus: float | None = None) -> str:
    """續約倒數訊息。advisory-only：只顯示缺口與必問項，不產生還本／調度指令。"""
    loan = float(m.get("loan") or 0)
    rate = float(m.get("rate") or 0)
    d = int(info.get("days_left") or 0)
    head = "已到期／待補辦續約" if d <= 0 else f"剩 {d} 天"
    # 註記只取「日期以外的說明」（例：每年續約），避免與到期日重複顯示
    note = str(info.get("raw") or "").replace(str(info.get("maturity") or ""), "").strip("（）() 　")
    mat_txt = f"{info['maturity']}（{note}）" if note else str(info["maturity"])
    L = [f"🗓️ 質押續約倒數 {due_key}｜{head}",
         f"到期日 {mat_txt}",
         f"不續約＝一次還本 {loan:,.0f}（只繳息、無攤還；月息 {loan * rate / 12:,.0f}）"]
    if surplus and surplus > 0:
        L.append(f"月盈餘 {surplus:,.0f} vs 一次還本 → 缺口約 {loan / surplus:,.0f} 個月盈餘"
                 "（銀行一年一決，續約失敗時月現金流無法支應）")
    L.append(f"續約必問四項：① 維持率門檻是否調整（現 通知 {m['notice']:.0f}%／繳款 {m['pay']:.0f}%）"
             f"② 利率是否重定（現 {rate * 100:.2f}%）③ 可否部分還本 ④ 提前清償違約金")
    L.append("※ advisory：只顯示缺口與必問項，不產生還本／資金調度指令")
    return "\n".join(L)


def render(m: dict, lv: str, snap: dict) -> str:
    pool, loan, r = m["pool"], m["loan"], m["ratio"]
    icon = {"red": "🔴", "orange": "🟠", "yellow": "🟡", "green": "🟢"}[lv]
    head = {"red": "已跌破繳款線（銀行追繳）",
            "orange": "已跌破通知線",
            "yellow": "進入警示區",
            "green": "正常"}[lv]
    L = [f"{icon} 質押維持率 {r:.1f}% — {head}",
         f"擔保池 {pool:,.0f} ÷ 借款 {loan:,.0f}（國泰直購三檔）"]
    # 距各線距離
    L.append(f"級距：通知 {m['notice']:.0f}%／繳款 {m['pay']:.0f}%／警示 {m['warn']:.0f}%")
    for name, thr in (("通知線", m["notice"]), ("繳款線", m["pay"])):
        need = loan * thr / 100.0
        if pool > need:
            L.append(f"· 距{name}：可再跌 {abs((need / pool - 1) * 100):.1f}%（{abs(need - pool):,.0f} 元）｜門檻池值 {need:,.0f}")
        else:
            L.append(f"· {name}已破：池值需回升至 {need:,.0f}（+{need - pool:,.0f}）")
    # 補救金額（還本/補繳，把維持率拉回指定線：還本額 = loan - pool/線）
    if lv in ("red", "orange"):
        back_notice = max(0.0, loan - pool / (m["notice"] / 100.0))
        back_pay = max(0.0, loan - pool / (m["pay"] / 100.0))
        L.append(f"還本補回：至繳款線 {back_pay:,.0f}｜至通知線 {back_notice:,.0f}（後收基金不可賣，須用現金或提前還本）")
    # 敏感度與現金緩衝
    if pool > 0 and loan > 0:
        L.append(f"敏感度：池子每跌 1% = {pool * 0.01:,.0f} 元 = 維持率 -{pool * 0.01 / loan * 100:.1f}pp")
    cash_now = snap.get("cash_layers") or {}
    usable = cash_now.get("unrestricted_cash") or cash_now.get("可動用") or snap.get("cash_usable")
    if isinstance(usable, (int, float)) and usable:
        L.append(f"可動用現金 {usable:,.0f}｜月息 {loan * float(m['rate'] or 0) / 12:,.0f}（每月 {m['due_day'] or '?'} 日扣）")

    # ── 2026-11-06（使用者裁決）：LTV 內部停止線提示 ──
    # 只顯示數字與缺口，不產生任何借款／質押／資金調度指令；不取代上面 160%／140% 銀行級距。
    _ltv, _stop = m.get("ltv"), m.get("ltv_stop")
    _tgt = m.get("ltv_target") or 50
    if _ltv and _stop and pool > 0:
        _pool_at = loan / (_stop / 100.0)                      # 觸線時的池值
        _gap = pool - _pool_at                                  # 池還能跌多少錢
        L.append("")
        L.append(f"【LTV 內部停止線】{_ltv:.2f}%｜停止線 {_stop:.0f}%｜目標回 {_tgt:.0f}%"
                 f"（維持率 {r:.1f}% 為倒數，勿混用）")
        if _ltv < _stop:
            L.append(f"· 距停止線：池可再跌 {abs(_gap) / pool * 100:.2f}%（{abs(_gap):,.0f} 元）→ 觸線池值 {_pool_at:,.0f}")
            # 觸線後的補救成本（以觸線當下池值計算，供事前準備；非行動指令）
            _pay_t = max(0.0, loan - (_tgt / 100.0) * _pool_at)
            _add_t = max(0.0, loan / (_tgt / 100.0) - _pool_at)
            L.append(f"· 觸線後補救（池 {_pool_at:,.0f}）：還本 {_pay_t:,.0f} 或補擔保品 {_add_t:,.0f} → 回 {_tgt:.0f}%")
        else:
            _pay_t = max(0.0, loan - (_tgt / 100.0) * pool)
            _add_t = max(0.0, loan / (_tgt / 100.0) - pool)
            L.append(f"· ⚠️ 已達／超過停止線：還本 {_pay_t:,.0f} 或補擔保品 {_add_t:,.0f} → 回 {_tgt:.0f}%")
        if isinstance(usable, (int, float)) and usable and _pay_t > 0:
            L.append(f"· 理論補款 {_pay_t:,.0f} 元 vs 可動用現金 {usable:,.0f} 元"
                     f"（{_pay_t / usable:.2f} 倍）"
                     + ("（❗現金不足額）" if _pay_t > usable else "（現金足額）"))
        L.append("· 後收基金（富達 2029/8、B11 2029/9 前）不可低成本變現，緩衝只能靠現金或提前還本")

    # ── 2026-12-25 使用者核准：留停／退休防線（掛既有 11/16 LTV 階段，不自建第二套門檻）──
    _sd = snap.get("sabbatical_defense_20261225") or {}
    if _sd and pool > 0 and loan > 0:
        L.append("")
        L.append(f"【留停防線】LTV {loan / pool * 100:.2f}%（沿用 2026-11-16 LTV 階段，不新增第二套門檻）")
        for _row in (_sd.get("留停專屬動作") or []):
            L.append(f"· {_row.get('區段')} → {_row.get('動作')}")
        if _sd.get("不動用"):
            L.append(f"· 不動用：{_sd['不動用']}")
    return "\n".join(L)


def pool_light(m: dict, snap: dict) -> dict:
    """質押池每日燈號（2026-12-09 使用者核准的第 1 項）。

    純監控：只描述「現在的池值、LTV、還差幾 pp、乾粉能撐多少跌幅、要不要調資金」，
    不產生任何賣出／還本／加碼指令。燈號 ≠ 賣出授權。

    可承受池跌幅 d 的解：LTV 觸停止線時 loan /(pool×(1−d)) = stop/100
      → d = 1 − loan / (stop/100 × pool)
    乾粉 = 可動用現金 − 生活底線（與 snapshot.cash_layers 同口徑，不重複扣指定用途款）。
    需資金調度：可承受跌幅 < 5%（池再跌 5% 內就要補款）且乾粉 < 觸線後回目標所需還本。
    """
    pool = _num(m.get("pool")) or 0.0
    loan = _num(m.get("loan")) or 0.0
    stop = _num(m.get("ltv_stop"), 53.0)
    target = _num(m.get("ltv_target"), 50.0)
    ltv = _num(m.get("ltv"))
    usable = _usable_cash(snap)
    dry = (usable - UNFREEZE_CASH_FLOOR) if isinstance(usable, (int, float)) else None
    out = {"as_of": date.today().isoformat(), "pool": round(pool, 0), "loan": round(loan, 0),
           "ltv_pct": round(ltv, 2) if ltv is not None else None,
           "stop_line_pct": stop, "pp_to_stop": (round(stop - ltv, 2) if ltv is not None else None),
           "usable_cash": round(usable, 0) if isinstance(usable, (int, float)) else None,
           "dry_powder": round(dry, 0) if dry is not None else None,
           "nav_date": m.get("cathay_nav_date"),
           "maint_pct": round(_num(m.get("ratio")) or 0, 2) if m.get("ratio") else None}
    drop = None
    if pool > 0 and loan > 0 and stop:
        drop = (1.0 - loan / (stop / 100.0 * pool)) * 100.0
        out["pool_can_drop_pct"] = round(drop, 2)
        pool_at = loan / (stop / 100.0)
        out["pool_at_stop"] = round(pool_at, 0)
        out["pay_at_stop"] = round(max(0.0, loan - target / 100.0 * pool_at), 0)
        out["add_collateral_at_stop"] = round(max(0.0, loan / (target / 100.0) - pool_at), 0)
        # 乾粉用盡的池跌幅：需還款(d) = 乾粉 → loan − stop/100×pool×(1−d) = 乾粉
        if isinstance(dry, (int, float)) and dry >= 0:
            _numerator = loan - dry
            if _numerator > 0:
                out["dry_exhaust_drop_pct"] = round((1.0 - _numerator / (stop / 100.0 * pool)) * 100.0, 2)
    need_dispatch = False
    if drop is not None:
        need_dispatch = (drop < 5.0) and (dry is not None and dry < (out.get("pay_at_stop") or 0))
        if drop <= 0:
            need_dispatch = True
    out["need_dispatch"] = bool(need_dispatch)
    # ── 2026-12-10 使用者裁決：質押補繳要用「自由調度資金」，不是名目乾粉 ──
    # 自由調度 = 可動用 − 生活底線 − 房貸扣款行水位保留（國泰 78,000／永豐 197,205）。
    # 政策唯一來源：data/cash_policy_20261210.json（禁寫死 275,205）。
    policy = _load(BASE / "data" / "cash_policy_20261210.json", {}) or {}
    wl = _num((policy.get("waterline_reserve") or {}).get("total"))
    floor = _num(((policy.get("layers") or {}).get("生活安全底線") or {}).get("amount"), UNFREEZE_CASH_FLOOR)
    out["cash_floor"] = floor
    out["waterline_reserve"] = wl
    dispatch = None
    if isinstance(usable, (int, float)) and wl is not None:
        dispatch = usable - float(floor or 0) - wl
        out["dispatchable_cash"] = round(dispatch, 0)
        out["policy_source"] = "data/cash_policy_20261210.json"
        if pool > 0 and loan > 0 and stop and dispatch > 0:
            out["dispatch_exhaust_drop_pct"] = round(
                (1.0 - (loan - dispatch) / (stop / 100.0 * pool)) * 100.0, 2)
        elif dispatch is not None and dispatch <= 0:
            out["dispatch_exhaust_drop_pct"] = 0.0
    # 需資金調度以「自由調度」判定（名目乾粉會低估風險）
    if dispatch is not None and out.get("pool_can_drop_pct") is not None:
        out["need_dispatch"] = bool(
            out["pool_can_drop_pct"] <= 0
            or (out["pool_can_drop_pct"] < 5.0 and dispatch < (out.get("pay_at_stop") or 0)))
    out["abnormal"] = bool((ltv is not None and ltv >= 52.0) or (drop is not None and drop < 2.0))
    out["note"] = ("pool_can_drop_pct 為動態估值（池值、乾粉、停止線三者算出來的），不是永久安全保證；"
                   "池值估值日落後時，可承受跌幅會高估。")
    return out


def render_pool_light(pl: dict) -> str:
    if not pl or pl.get("ltv_pct") is None:
        return ""
    L = ["【質押池每日燈號】",
         f"· 池市值 {pl['pool']:,.0f}｜借款 {pl['loan']:,.0f}｜LTV {pl['ltv_pct']:.2f}%（維持率 {pl['maint_pct']:.2f}%）",
         f"· 距 {pl['stop_line_pct']:.0f}% 停止線 {pl['pp_to_stop']:+.2f}pp"
         + (f"｜池可再跌 {pl['pool_can_drop_pct']:.2f}%（觸線池值 {pl['pool_at_stop']:,.0f}）" if 'pool_can_drop_pct' in pl else ""),
         (f"· 自由調度 **{pl['dispatchable_cash']:,.0f}**（可動用 {pl['usable_cash']:,.0f} − 生活底線 {pl.get('cash_floor',0):,.0f} − 房貸水位保留 {pl.get('waterline_reserve',0):,.0f}）"
          + (f"｜可支撐池跌 {pl['dispatch_exhaust_drop_pct']:.2f}%" if pl.get('dispatch_exhaust_drop_pct') is not None else "")
          + (f"（名目乾粉 {pl['dry_powder']:,.0f} / {pl['dry_exhaust_drop_pct']:.2f}% 僅供對照，非耐震度）" if pl.get('dry_exhaust_drop_pct') is not None else "")
          if pl.get("dispatchable_cash") is not None else "· 自由調度不可計算（缺可動用現金或水位政策檔）"),
         ("· 需資金調度：是（池跌 5% 內即需補款且乾粉不足）" if pl.get("need_dispatch")
          else "· 需資金調度：否"),
         "· 此為監控燈號，不等於賣出授權；觸線處置仍須你下令。"]
    return "\n".join(L)



def _funding_order_lines(pl: dict, repay: float) -> str:
    """2026-12-23 使用者裁示第 2 項（有條件同意）：還本資金順序＋安全限制。
    ① dispatchable 優先 ② 不足才動指定款（20 萬房貸指定款不得自動挪用）
    ③ 不得動用 700,000 生活底線 ④ 資金不足 → 停止自動還本、重新裁決。"""
    try:
        disp = _num((pl or {}).get("dispatchable_cash"))
        floor = _num((pl or {}).get("cash_floor")) or 700000.0
        if disp is None:
            return "· 資金順序：自由調度不可計算 → 停止自動還本、重新裁決"
        if disp >= repay:
            return (f"· 資金順序（12-23 裁示）：自由調度 {disp:,.0f} 優先 → 本次全數由自由調度支應"
                    f"（不動指定款、不動生活底線 {floor:,.0f}）")
        return (f"· 資金順序（12-23 裁示）：自由調度 {disp:,.0f} 不足 {repay:,.0f}"
                f"（差 {repay - disp:,.0f}）→ 不動生活底線 {floor:,.0f}、20 萬房貸指定款不得自動挪用"
                f" → ⛔ 停止自動還本、重新提交裁決")
    except Exception as _e:
        return f"· 資金順序檢查失敗（{type(_e).__name__}）→ 停止自動還本、重新裁決"


def repay_trigger_block(pl: dict, rule: dict) -> str | None:
    """2026-12-16 使用者核准的「事前授權還本」：LTV ≥ 觸發線 → 推播還本提醒。

    規則來源（禁寫死）：data/pledge_repay_rule_20261216.json（status=active 才生效）。
    系統唯讀：只提醒，不會也不能自己搬錢；還本由使用者在國泰世華執行後回報。
    與 2026-12-10「只繳息不還本」的關係：使用者 2026-12-16 明示例外，僅限本條觸發。
    """
    if not isinstance(rule, dict) or str(rule.get("status") or "") != "active":
        return None
    trig = _num(rule.get("ltv_trigger_pct"))
    repay = _num(rule.get("repay_twd"))
    ltv = _num((pl or {}).get("ltv_pct"))
    if trig is None or repay is None or ltv is None:
        return None
    if ltv < trig:
        return None
    loan = _num((pl or {}).get("loan")) or 0.0
    pool = _num((pl or {}).get("pool")) or 0.0
    new_loan = loan - repay
    if loan <= 0 or pool <= 0 or new_loan <= 0:
        return None
    L = ["⚡ 質押還本觸發｜事前授權（2026-12-16）",
         f"· LTV {ltv:.2f}% ≥ 觸發線 {trig:.2f}% → 還本 {repay:,.0f}",
         f"· 還後：借款 {new_loan:,.0f}｜LTV {new_loan / pool * 100:.2f}%"
         f"（維持率 {pool / new_loan * 100:.1f}%）",
         f"· 資金來源：{rule.get('source_funds') or '自由調度資金'}",
         _funding_order_lines(pl, repay),
         "· 系統唯讀：僅提醒；實際還本你在國泰世華執行 → 完成後告知以更新 snapshot"]
    return "\n".join(L)


def main() -> int:
    always = "--always" in sys.argv
    as_json = "--json" in sys.argv
    snap = _load(SNAP)
    if not isinstance(snap, dict):
        sys.stderr.write("pledge_maintenance_alert：讀不到 snapshot.json\n")
        return 1
    m = compute(snap)
    if m["loan"] <= 0:
        # 無質押 → 靜默（避免「沒有借款也算綠燈」每天推一則廢話）
        if as_json:
            print(json.dumps({"level": "none", "reason": "fund_pledge_loan=0"}, ensure_ascii=False))
        return 0
    lv = level_of(m)
    today = date.today().isoformat()
    # ── 2026-12-09（使用者核准第 1 項）：質押池每日燈號 ──
    # 每日一律寫 data/pledge_pool_daily.json（機器可讀、供日報引用）；
    # Telegram 只在「異常」時才推（LTV ≥52% 或 池可承受跌幅 <2%），正常靜默。
    pl = pool_light(m, snap)
    try:
        (BASE / "data").mkdir(exist_ok=True)
        (BASE / "data" / "pledge_pool_daily.json").write_text(
            json.dumps(pl, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    except Exception:
        pass
    st = _load(STATE, {}) or {}

    # ── 續約倒數（2026-11-10 新增）：與維持率燈號各自獨立觸發 ──
    # 換了到期日（已續約、或銀行改約）→ 重置已通知清單，避免新一輪被舊紀錄吃掉。
    ren = renewal_info(snap)
    if str(st.get("renewal_maturity") or "") != str(ren.get("maturity") or ""):
        st["renewal_maturity"] = ren.get("maturity")
        st["renewal_announced"] = []
    announced = [str(x) for x in (st.get("renewal_announced") or [])]
    ms = renewal_milestone(ren)
    ren_txt = None
    if ms and ms not in announced:
        ren_txt = renewal_block(ren, m, ms, _num(snap.get("working_surplus")))
        st["renewal_announced"] = announced + [ms]

    # ── 2026-11-16（使用者裁決）：LTV 階段變動＋解凍提醒，與維持率燈號各自獨立 ──
    _stage = m.get("ltv_stage") or ""
    _sev_now = _LTV_SEV.get(_stage, 0)
    _sev_last = _LTV_SEV.get(str(st.get("last_ltv_stage") or ""), 0)
    _usable = _usable_cash(snap)
    ltv_txt = None
    if _sev_now >= 1:
        st["ltv_unfreeze_announced"] = None          # 回到警戒以上 → 重新武裝解凍通知
        if _sev_now >= 2 and (_sev_now > _sev_last or st.get("ltv_alert_date") != today):
            ltv_txt = stage_block(m, snap)           # 一階以上：惡化或當日未推 → 推
    elif _stage == "綠_正常":
        if (_sev_last >= 1 and st.get("ltv_unfreeze_announced") != "done"
                and _usable is not None and _usable >= UNFREEZE_CASH_FLOOR):
            ltv_txt = stage_block(m, snap)           # 回綠且現金達標 → 通知一次
            st["ltv_unfreeze_announced"] = "done"
    if _stage:
        st["last_ltv_stage"] = _stage
        st["last_ltv_pct"] = round(float(m["ltv"]), 2) if m.get("ltv") is not None else None
        if ltv_txt:
            st["ltv_alert_date"] = today

    pool_txt = None
    if pl.get("abnormal") and st.get("pool_alert_date") != today:
        pool_txt = render_pool_light(pl)
        st["pool_alert_date"] = today

    # ── 2026-12-16（使用者核准）：事前授權還本觸發（LTV ≥ 觸發線 → 推播一次／日）──
    _repay_rule = _load(BASE / "data" / "pledge_repay_rule_20261216.json", {}) or {}
    _rt = repay_trigger_block(pl, _repay_rule)
    repay_txt = None
    if _rt and st.get("repay_trigger_date") != today:
        repay_txt = _rt
        st["repay_trigger_date"] = today

    if as_json:
        print(json.dumps({**{k: v for k, v in m.items()}, "level": lv,
                          "renewal": ren, "renewal_milestone": ms,
                          "ltv_stage": _stage, "ltv_stage_due": bool(ltv_txt),
                          "pool_light": pl,
                          "repay_triggered": bool(_rt),
                          "repay_trigger_text": _rt,
                          "unfreeze_triggered": bool(ltv_txt and _stage == "綠_正常")},
                         ensure_ascii=False, default=str))
        return 0

    # 防噪音：同日同燈號只推一次；燈號惡化（排序變差）當下必推
    order = {"green": 0, "yellow": 1, "orange": 2, "red": 3, "none": -1}
    worse = order.get(lv, 0) > order.get(st.get("last_level", "green"), 0)
    same = st.get("last_alert_date") == today and st.get("last_level") == lv
    maint_due = bool(always) or (lv != "green" and (worse or not same))

    if not maint_due and not ren_txt and not ltv_txt and not pool_txt and not repay_txt:
        if lv == "green":
            _save_state(today, lv, st.get("last_alert_date"), st)
        return 0

    parts = []
    if maint_due:
        parts.append(render(m, lv, snap))
    if repay_txt:
        parts.append(repay_txt)
    if ltv_txt:
        parts.append(ltv_txt)
    if pool_txt:
        parts.append(pool_txt)
    if ren_txt:
        parts.append(ren_txt)
    print("\n\n".join(parts))
    if not always:                        # --always 只給人看，不污染 state（否則會吃掉當日真警示）
        _save_state(today, lv, (today if maint_due and lv != "green" else st.get("last_alert_date")), st)
    return 0


def _save_state(today: str, lv: str, alert_date, st: dict | None = None) -> None:
    try:
        d = dict(st or {})
        d.update({"last_date": today, "last_level": lv, "last_alert_date": alert_date})
        STATE.write_text(json.dumps(d, ensure_ascii=False, indent=1),
                         encoding="utf-8", newline="\n")
    except Exception:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
