#!/usr/bin/env python3
"""sot_targets.py — 桶目標單一入口（SoT：snapshot.thresholds_2026_0915.桶目標_pct）

2026-09-16 INC-201：SoT 化（INC-187）把 `snapshot.penetration.targets` 的鍵名改成 SoT 名
（台股市值型／美股市值型／防守型配息／債券／現金／科技），但十幾個消費端仍讀舊鍵
（台股市值型目標／美股市值型目標／配息型目標／債券型目標／現金目標／科技曝險目標）
→ 每個消費端都「悄悄地」落回自己的硬編碼 fallback（20／25／15／40…＝8 月口徑），
於是儀表板、日報、圖表出現「目標值不見了／顯示舊值」而沒有任何人報錯。

本模組把「SoT 目標 + 舊鍵別名」一次產生：寫入端（build_penetration_report／update_data）
用它寫 penetration.targets，未遷移的消費端即可直接讀到正確值；新程式請直接讀 SoT。
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path  # 2026-09-29：restricted_cash 缺 key 時回退讀 snapshot.json 用

SOT_KEY = "thresholds_2026_0915"
# 2026-10-07 裁決②③：美元曝險政策門檻唯一來源（usd_advisory ← thresholds_2026_0915.美元曝險_pct）＋觀測線命名
from usd_advisory import tier_limit_text as usd_tier_limit_text  # noqa: E402

# 舊鍵 → SoT 鍵（rename 對照；只做鍵名對映，不含任何數值）
LEGACY_ALIASES = {
    "台股市值型目標": "台股市值型",
    "美股市值型目標": "美股市值型",
    "配息型目標": "防守型配息",
    "債券型目標": "債券",
    "現金目標": "現金",
    "科技曝險目標": "科技",
}


def sot_bucket_pct(snap: dict) -> dict:
    """只回傳 SoT 原始桶目標（不含別名）。"""
    return dict(((snap.get(SOT_KEY) or {}).get("桶目標_pct")) or {})


def bucket_targets(snap: dict) -> dict:
    """回傳「SoT 桶目標 + 舊鍵別名」，供 penetration.targets 寫入與未遷移消費端讀取。

    SoT 不存在時回傳 {}（呼叫端自行決定 fallback，不得在此寫死數字）。
    """
    sot = sot_bucket_pct(snap)
    if not sot:
        return {}
    out = dict(sot)
    for _legacy, _new in LEGACY_ALIASES.items():
        if _new in sot:
            out[_legacy] = sot[_new]
    return out


# ─────────────────────────────────────────────────────────────
# DAA targetAllocation → 戰術偏移（相對五桶目標）｜2026-10-19 統一
# 為什麼：macro_regime 的 targetAllocation 是「SAA + 燈號偏移」的絕對權重，四桶合計
# 不必等於 100（實例 10/19：台10/美22/防32/債30＝94，再加避險衛星 7）。它與報表上方
# 「五桶目標（snapshot.penetration.targets＝台10/美30/防30/債25/現5）」並列時，
# 讀者會看到兩套目標，且不知道哪一套才算數。
# 規則（單一目標原則）：配置目標只有一套＝五桶目標；DAA 只輸出「相對五桶目標的偏移pp」，
# 不印絕對權重。要改目標一律改 SoT，不改這裡、不改引擎輸出。
# ─────────────────────────────────────────────────────────────
DAA_ROW_TO_TARGET_KEY = {
    "台股市值型成長": "台股市值型目標",
    "美股市值型成長": "美股市值型目標",
    "防守型配息": "配息型目標",
    "債券": "債券型目標",
}
DAA_ROW_SHORT = {
    "台股市值型成長": "台股",
    "美股市值型成長": "美股",
    "防守型配息": "防守",
    "債券": "債券",
}


def daa_offset_parts(alloc_rows, snap: dict) -> list[str]:
    """把 targetAllocation.rows 轉成「相對五桶目標的戰術偏移」片段（不含絕對目標值）。

    衛星列（黃金／石油）與現金列不在此輸出：衛星不屬五桶、現金是底線制，
    由呼叫端各自呈現，避免被誤讀成五桶目標的一部分。
    """
    tgt = ((snap.get("penetration") or {}).get("targets")) or {}
    if not tgt:
        tgt = bucket_targets(snap)
    out: list[str] = []
    for r in alloc_rows or []:
        name = str(r.get("資產", "")).strip()
        key = DAA_ROW_TO_TARGET_KEY.get(name)
        if not key:
            continue
        off = r.get("燈號偏移後")
        base = tgt.get(key)
        if isinstance(off, (int, float)) and isinstance(base, (int, float)):
            out.append(f"{DAA_ROW_SHORT[name]} {off - base:+.0f}pp")
    return out


def daa_offset_text(alloc_rows, snap: dict, sep: str = " ｜ ") -> str:
    """戰術偏移一行文字（偏離計算皆為派生值，不寫死任何數字）。"""
    parts = daa_offset_parts(alloc_rows, snap)
    return sep.join(parts) if parts else "—"


def bucket_target_text(snap: dict, sep: str = " ｜ ") -> str:
    """五桶目標一行文字（唯一目標來源；缺 SoT 時明確示警，不塞預設值）。"""
    tgt = ((snap.get("penetration") or {}).get("targets")) or {}
    order = [("台股市值型目標", "台股"), ("美股市值型目標", "美股"),
             ("配息型目標", "防守"), ("債券型目標", "債券"), ("現金目標", "現金")]
    parts = [f"{lab} {tgt[k] if k in tgt else '⚠️缺'}"
             f"{'%' if isinstance(tgt.get(k), (int, float)) else ''}" for k, lab in order]
    return sep.join(parts)


# 防守（配息資產）合併口徑＝2026-08-21 使用者裁示：基金也有配息，防守應合併計算 →
# ≥ 凍結承接門檻（SoT `防守合併口徑_pct.凍結承接`，現 60%）即「防守已足、承接凍結」。
# 2026-09-16 INC-201：金額改為「組成加總」派生（stored 的 `配息資產合計` 曾是人工寫入、
# 與明細對不上：合計 18,097,158 但組成加總 18,072,925，差 24,233）。
# ─────────────────────────────────────────────────────────────
# 防守組成的「真值派生」（2026-09-23 INC-242b v3）
# 為什麼：`組成` 一直是人工維護，而 `配息資產合計`／`佔比` 由它加總派生 → 任何一個
# 分量過期，整組數字就「一致地錯」。本輪實測：`保單月配基金` 停在舊安聯 A+B
# 7,553,405（真值 allianz_combined 7,652,217）→ 佔比被低估，而這個佔比被 20+ 個
# 報表／判準消費（防守合併口徑 ≥60% 決定「承接凍結」）。
# 修法：每個分量都回到真值鍵；派生不到的鍵（口徑未定，如鉅亨月配）保留原值，不猜。
# ─────────────────────────────────────────────────────────────
SEC_DEF_TICKERS = ("00713", "00878", "0056", "00919", "00918", "00888")  # 與 update_all._SEC_DEF 同源
CATHAY_MONTHLY_NAME_KEYS = ("富達", "聯博")  # 國泰月配＝富達C＋聯博AD（不含 B11 後收級別）


def derive_defensive_components(snap: dict) -> dict:
    """由真值鍵派生防守組成（派生不到的分量保留 stored 原值）。"""
    comp = dict(((snap.get("defensive_combined_metric") or {}).get("組成")) or {})

    def _num(v):
        return v if isinstance(v, (int, float)) and v else None

    _ab = _num(snap.get("allianz_combined")) or (
        (_num(snap.get("allianz_policy_a_value")) or 0)
        + (_num(snap.get("allianz_policy_b_value")) or 0) or None)
    if _ab:
        comp["保單月配基金"] = int(_ab)

    _cy = sum(int(v) for k, v in (snap.get("fund_breakdown_cathay") or {}).items()
              if isinstance(v, (int, float)) and any(s in str(k) for s in CATHAY_MONTHLY_NAME_KEYS))
    if _cy:
        for _k in list(comp):
            if _k.startswith("國泰月配"):
                comp[_k] = _cy

    _etf = sum(int(h.get("value") or 0)
               for h in ((snap.get("securities") or {}).get("holdings") or [])
               if str(h.get("ticker", "")) in SEC_DEF_TICKERS)
    if _etf:
        comp["防守ETF"] = _etf

    _fj = _num(snap.get("firstjin_fl65_current_value"))
    if _fj:
        comp["第一金ID01"] = int(_fj)
    return comp


def build_defensive_metric(snap: dict, today: str | None = None) -> dict:
    """回傳「自癒後」的 defensive_combined_metric（組成／合計／佔比／說明全部派生）。

    呼叫端（update_data）寫回 snapshot；說明字串一併重生，避免舊金額被當成口徑
    寫進報告（原 `組成說明` 內就寫死了 7,553,405）。
    """
    # 2026-12-01 使用者裁決（資產配置政策升級）：防守口徑改「現金＋債券」，目標 40%。
    # 舊口徑「配息資產＋債券合併，門檻 60」廢除 —— 高股息（防守型配息）改列收益型，
    # 理由是配息不等於抗跌（2026-11-25 裁決）。舊值降為 legacy_* 供歷史對照，不得作判準。
    pen = snap.get("penetration") or {}
    _twd = pen.get("actual_twd") or {}
    _cash_amt = float(_twd.get("現金/安全網") or 0)
    _bond_amt = float(_twd.get("債券") or 0)
    amt = _cash_amt + _bond_amt
    total = snap.get("total_assets") or 0
    _thr = (((snap.get("thresholds_2026_0915") or {}).get("防守目標_waiver")) or {}).get("替代門檻_pct")
    dcm = {}
    dcm["口徑"] = "現金＋債券（2026-12-01 起；高股息不列入）"
    dcm["組成"] = {"現金（總現金口徑）": round(_cash_amt), "債券": round(_bond_amt)}
    dcm["配息資產合計_legacy"] = (snap.get("defensive_combined_metric") or {}).get("配息資產合計")
    dcm["金額"] = round(amt)
    dcm["佔比"] = round(amt / total * 100, 1) if total else 0.0
    dcm["門檻"] = _thr
    dcm["已足"] = bool(_thr is not None and dcm["佔比"] >= _thr)
    # 2026-12-01 使用者裁決：40% 是「資產配置目標」，不是強制門檻、不是交易觸發條件。
    dcm["性質"] = "配置參考目標（非強制門檻、非交易觸發）"
    dcm["差距_pp"] = round((_thr - dcm["佔比"]), 1) if _thr is not None else None
    dcm["waive"] = ("2026-11-25 裁決：配息桶 30% 缺口 waive 不補，維持原有效力，"
                    "不因本次提高目標而自動撤銷；不得因低於目標就買進債券／賣股票／解凍")
    dcm["derived_at"] = today or dt.date.today().isoformat()
    dcm["source"] = ("sot_targets.build_defensive_metric（組成加總派生：安聯×allianz_combined／"
                     "國泰×fund_breakdown_cathay／防守ETF×holdings ticker／第一金×firstjin_fl65_current_value）")
    dcm["組成說明"] = (
        f"現金桶（總現金口徑，含指定用途款）{_cash_amt:,.0f} ＋ 債券桶 {_bond_amt:,.0f} ＝ "
        f"{amt:,.0f}，占 total_assets {total:,.0f} 之 {dcm['佔比']}%；門檻 {_thr}%"
    )
    dcm["裁示"] = ("2026-12-01 使用者裁決：防守資產只含現金＋債券，目標 40%；"
                   "高股息列收益型不計入（配息不等於抗跌）")
    return dcm


def sync_scenario_verification(snap: dict, today: str | None = None) -> dict:
    """market_scenario_standards.現況驗證 ← dual_dimension_metric 單向派生同步。

    2026-09-30 P0-1（使用者核准）：原 stored「防禦 53.8%」無程式寫入者（疑舊人工值），
    與派生公式 49.1% 並存 → 同一份報告同時出現「53.8% 合格」與「49.1% 不合格」雙答案。
    改為一律由 dual_dimension_metric.佔比 產生，門檻判定同源。
    LTV 現況＝基金質押借款 ÷ 國泰擔保池（真值鍵，禁寫死）。
    """
    ms = dict(snap.get("market_scenario_standards") or {})
    if not ms:
        return ms
    ddm = snap.get("dual_dimension_metric") or {}
    _def = (ddm.get("防禦維度") or {}).get("佔比")
    _inc = (ddm.get("收入維度") or {}).get("佔比")
    _scenes = ms.get("情境") or {}
    _cur = next((k for k, v in _scenes.items() if (v or {}).get("當前")), "區間震盪")
    _sc = _scenes.get(_cur) or {}

    def _num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    # LTV 現況：2026-12-11 修復（P1，CIO 週五審查第 6 條）
    # 病灶：原本自己組「借款 ÷ 擔保池.合計」，而 擔保池.合計 是 apply_* 腳本手寫的
    #       第二份池值（停 12/09 的 11,541,133），與逐檔真值 fund_breakdown_cathay
    #       （12/10 的 11,420,385）並存 → 同一份 snapshot 兩個 LTV（51.1% vs 51.66%），
    #       審計頁「情境驗證」因此用 51.1% 判 ≤52%，把距離說成 0.87pp（真值 0.34pp）。
    # 修法：一律走 pledge_ltv_detail()（借款 ÷ 逐檔淨值，且與銀行截圖取較保守值），
    #       不再自行取第二份池值；缺真值時 fail-closed 成 None（不得變成 0/合格）。
    try:
        _ltv = round(float(pledge_ltv_detail(snap)["LTV_pct"]), 2)
    except (KeyError, TypeError, ValueError):
        _ltv = None

    _dmin, _imin, _lmax = _sc.get("防禦最低"), _sc.get("收入最低"), _sc.get("LTV上限")
    _d_ok = (_def is not None and _dmin is not None and _def >= _dmin)
    _i_ok = (_inc is not None and _imin is not None and _inc >= _imin)
    _l_ok = (_ltv is not None and _lmax is not None and _ltv <= _lmax)
    _all_ok = _d_ok and _i_ok and _l_ok
    ms["現況驗證"] = {
        "防禦": _def, "防禦門檻": _dmin, "防禦合格": _d_ok,
        "收入": _inc, "收入門檻": _imin, "收入合格": _i_ok,
        "LTV": _ltv, "LTV上限": _lmax, "LTV合格": _l_ok,
        "結論": (f"完全符合「{_cur}」標準" if _all_ok
                 else f"未完全符合「{_cur}」標準（防禦 {_def}% vs ≥{_dmin}%、收入 {_inc}% vs ≥{_imin}%、"
                      f"LTV {'⚠️ 缺真值' if _ltv is None else f'{_ltv}%'} vs ≤{_lmax}%）"),
        "source": "sot_targets.sync_scenario_verification（派生自 dual_dimension_metric；2026-09-30 P0-1 建立單一寫入者）",
        "derived_at": today or dt.date.today().isoformat(),
    }
    return ms


def sync_pledge_pool_block(snap: dict) -> dict:
    """cathay_pledge_0911.擔保池 ← funds_cathay_breakdown 單向派生（2026-12-11 P1 修復）。

    病灶：擔保池.合計 是 apply_* 腳本手寫的第二份池值，逐檔真值（funds_cathay_breakdown /
    fund_breakdown_cathay）由每日同步更新 → 兩份並存時 LTV 就出現兩個答案
    （12/09 手寫 11,541,133＝51.12% vs 逐檔 11,420,385＝51.66%）。
    修法：三檔金額與合計一律由逐檔派生，資料日取 fund_nav_dates.國泰直購；
    基金名對不上（新增/改名）時不猜、原樣保留並回報 mismatch，由 check_thresholds 擋。
    """
    br = snap.get("funds_cathay_breakdown") or snap.get("fund_breakdown_cathay")
    if not isinstance(br, dict) or not br:
        return snap
    funds = {k: float(v) for k, v in br.items()
             if isinstance(v, (int, float)) and not isinstance(v, bool)}
    if not funds:
        return snap
    cp = dict(snap.get("cathay_pledge_0911") or {})
    if not cp:
        return snap
    old = dict(cp.get("擔保池") or {})
    _old_names = {k for k in old if k not in ("合計", "資料日", "note_20261201", "source")}
    new = {}
    for k, v in funds.items():
        new[k] = int(round(v)) if abs(v - round(v)) < 0.5 else round(v, 2)
    new["合計"] = int(round(sum(funds.values())))
    tr = dict(cp.get("擔保池_來源追溯") or {})
    prov = tr.get("_provenance") or {}
    _nav = str(prov.get("淨值日") or "")
    if not _nav:
        for _k, _v in (snap.get("fund_nav_dates") or {}).items():
            if "國泰" in str(_k):
                _nav = str(_v or "")
                break
    if _nav:
        new["資料日"] = f"{_nav}（逐檔淨值日；funds_cathay_breakdown 派生）"
    # 派生說明／異常旗標放 擔保池 之外：擔保池 必須維持「純數值＋合計＋資料日」，
    # 否則既有消費者（test_limited_mode.scale_pool 等）逐鍵 float() 會炸。
    _meta = {"source": ("sot_targets.sync_pledge_pool_block（派生自 funds_cathay_breakdown；"
                        "2026-12-11 起禁手寫池值）")}
    if set(funds) != _old_names:
        # 名稱對不上：保留舊鍵避免下游 KeyError，但標記以使閘門擋下
        for k in _old_names - set(funds):
            new[k] = old[k]
        new["合計"] = int(round(sum(v for k, v in new.items()
                                   if k not in ("合計", "資料日", "source")
                                   and isinstance(v, (int, float)))))
        _meta["mismatch"] = f"逐檔名稱與舊擔保池不一致：{sorted(_old_names ^ set(funds))}"
    cp["擔保池"] = new
    cp["擔保池_派生"] = _meta

    # ── 擔保池_來源追溯：第三份池值，同一支派生（R4 買進閘門讀這裡）──
    # 病灶：12/11 截圖（淨值日 12/10）只更新逐檔，來源追溯仍停 11,541,133
    # → pledge_data_health 判「Σ成分 ≠ 池」→ 買進授權 SUSPENDED（其實是資料不同步）。
    tr = dict(cp.get("擔保池_來源追溯") or {})
    prov = tr.get("_provenance") or {}
    if tr and prov.get("截圖日") and prov.get("淨值日"):
        _src = str(prov.get("來源") or "國泰 App「基金」庫存頁")
        _shot, _nav_day = str(prov["截圖日"]), str(prov["淨值日"])
        _tr_names = [k for k, v in tr.items()
                     if isinstance(v, dict) and not str(k).startswith("_")]
        for _tn in _tr_names:
            _cand = [f for f in funds
                     if f[:4] in _tn or _tn[:4] in f]
            if len(_cand) != 1:
                _meta.setdefault("mismatch", "")
                continue
            _rec = dict(tr[_tn])
            _rec["金額"] = new[_cand[0]]
            _rec["來源"] = f"{_src} {_shot} 截圖（淨值日 {_nav_day}）"
            _rec["更新日"] = _shot
            _rec["淨值日"] = _nav_day
            tr[_tn] = _rec
        _tot = sum(float(tr[k].get("金額") or 0) for k in _tr_names)
        tr["_合計"] = {"金額": int(round(_tot)), "來源": "Σ逐項",
                      "更新日": _shot,
                      "檢核": "Σ逐項 必須等於 擔保池.合計 與 funds_cathay"}
        cp["擔保池_來源追溯"] = tr
        cp["擔保池"] = new

    out = dict(snap)
    out["cathay_pledge_0911"] = cp
    return out


def build_dual_dimension_metric(snap: dict, today: str | None = None) -> dict:
    """雙維度資產定位：防禦維度佔比由「組成加總 ÷ 配置分母」派生（不再手寫）。

    配置分母＝total_assets − restricted_cash（指定用途款隔離後不屬配置資金；
    2026-09-29 裁示口徑）。收入維度含不動產租金，其組成非全金額鍵 → 只重算防禦維度。
    """
    ddm = dict(snap.get("dual_dimension_metric") or {})
    if not ddm:
        return ddm
    _total_cfg = (snap.get("total_assets") or 0) - restricted_cash(snap)
    _def = dict(ddm.get("防禦維度") or {})
    _comp = dict(_def.get("組成") or {})
    # 2026-10-02 使用者裁示：現金/貨幣停泊一律派生自可動用現金唯一真值
    # （sot_targets.allowable_cash＝cash_layers.available／unrestricted_cash）。
    # 目的：消滅「第二份人工輸入的現金真值」（曾出現 819,182 ≠ 853,675）。
    # 缺真值時 allowable_cash 直接 raise（fail-closed），不沿用舊值、不編造。
    if "現金/貨幣停泊" in _comp:
        _cash_sot = float(allowable_cash(snap))
        # 保持既有型別（整數元 → int），避免重產後整份 snapshot 出現 853675.0 型別漂移
        _comp["現金/貨幣停泊"] = int(_cash_sot) if _cash_sot.is_integer() else _cash_sot
    # 2026-10-18（真 CIO 審查 blocking 修正）：債券類原本是 snapshot 內的靜態值，
    #   與五桶穿透 actual_twd["債券"] 漂移（6,136,220 vs 6,714,577，差 578,357），
    #   同一份穿透報告「配置總覽」與「雙維度防禦維度」因此出現兩個債券金額。
    #   改為派生自穿透唯一真值（與 2026-10-02 現金同一個做法：消滅第二份人工輸入）。
    #   缺真值時不沿用舊值、不改動（由上層顯示警告），但絕不寫入靜態猜測。
    if "債券類" in _comp:
        _bond_sot = ((snap.get("penetration") or {}).get("actual_twd") or {}).get("債券")
        if _bond_sot is not None:
            _bond_sot = float(_bond_sot)
            _comp["債券類"] = int(_bond_sot) if _bond_sot.is_integer() else _bond_sot
    # 2026-10-30 使用者裁決：避險衛星整體機制結案 → 目標值（原 1,310,000）作廢，
    # 防禦維度一律以 0 計入。理由：黃金保單 367,192 已在五桶內計入，再加會重複計算；
    # 已作廢的配置目標不得繼續影響配置建議。以「結案狀態」為準，不接受靜態殘值。
    if str((snap.get("hedge_satellite") or {}).get("狀態") or "").startswith(("⛔ 已結案", "已結案")):
        for _k in list(_comp):
            if "避險衛星" in str(_k):
                _comp[_k] = 0
    # 2026-11-03 使用者裁決 S1：保單內「防守型高股息」權益納入防禦維度。
    #   邊界（裁決原文）：①防守型高股息可納入 ②不得因基金有配息就把股票型基金全部視為防禦
    #   ③B11 已納入的權益維持原分類、不擴張保單內所有配息型基金 ④不以配息率取代底層風險。
    #   故白名單只認「高股息」本質字樣（目前＝元大台灣高股息優質龍頭-B 295,005），
    #   金額一律由 insurance_breakdown 逐檔派生（禁寫死），且不覆寫既有 5 個成分。
    _pol_def = 0
    for _pk in ("policy_a_funds", "policy_b_funds"):
        for _nm, _v in ((snap.get("insurance_breakdown") or {}).get(_pk) or {}).items():
            if isinstance(_v, (int, float)) and any(k in str(_nm) for k in ("高股息",)):
                _pol_def += int(_v)
    if _pol_def:
        _comp["保單內防守型高股息權益"] = _pol_def
    _def["公式"] = ("債券＋現金/貨幣＋低波高股息防禦＋配息型基金權益＋保單內防守型高股息權益"
                    "（2026-11-03 裁決 S1）＋避險衛星（2026-10-30 結案，以 0 計入）")
    _def["組成"] = _comp
    if _comp and _total_cfg > 0:
        _amt = sum(v for v in _comp.values() if isinstance(v, (int, float)))
        _def["合計"] = _amt
        _def["佔比"] = round(_amt / _total_cfg * 100, 1)
        _def["分母"] = _total_cfg
        _def["derived_at"] = today or dt.date.today().isoformat()
        ddm["防禦維度"] = _def
    return ddm


def refresh_rebalance_live_numbers(text: str, snap: dict) -> str:
    """再平衡評估（rebalance_summary*.md → rebalance_eval_*.html）之「snapshot 真值欄位」即時覆蓋。

    2026-10-15 使用者裁決（限縮修復）：只改**標示為 snapshot 真值／不變量／調度欄位／分母／
    可動用現金**的欄位，使其跟隨最新 snapshot；**不動**政策值（桶目標、門檻、底線、單筆上限）、
    也不動帶明確 as-of 標記的歷史段落（例：『本節為 2026-10-13 版』）。

    覆蓋項目（全部由 snapshot 推導，無硬編字面值）：
      1) markdown 桶列（台股／美股／防守／債券／現金）：現況％ → actual_pct；±pp → actual_pct − target；
         調度欄位列另重算「理論調整」＝|偏差pp|÷100×total_assets（列內引用同值一併更新）
      2) 「五桶 N（X%）」→ live 五桶加總與佔比
      3) 「＝ 總資產 N」→ live total_assets
      4) 「snapshot.cash_total N／乾粉 N」→ live cash_total／live 乾粉
      5) 「配息資產合計 N ÷ 總資產 M = X%」→ live 分子／live 分母／live 佔比
      6) 「防守合併 X%」→ live 佔比
      7) 「可動用 N」→ allowable_cash；「餘裕／乾粉 N」→ dry_powder
    回傳覆蓋後文字；若偵測到桶列卻無任何命中 → 印 WARN（不靜默放行）。
    """
    _pen = (snap.get("penetration") or {})
    _pct = _pen.get("actual_pct") or {}
    _twd = _pen.get("actual_twd") or {}
    _tgt = _pen.get("targets") or {}
    _ta = float(snap.get("total_assets") or 0)
    if not (_pct and _ta):
        return text

    _map = {"台股": "台股市值型成長", "美股": "美股市值型成長", "防守": "防守型配息",
            "防守型配息": "防守型配息", "債券": "債券", "現金": "現金/安全網"}
    _hits = 0
    _bucket_rows = 0

    _tkey = {"台股市值型成長": ("台股市值型", "台股市值型目標", "台股"),
             "美股市值型成長": ("美股市值型", "美股市值型目標", "美股"),
             "防守型配息": ("防守型配息", "配息型目標", "防守"),
             "債券": ("債券", "債券型目標"),
             "現金/安全網": ("現金", "現金目標")}

    def _live(short):
        k = _map[short]
        p = _pct.get(k)
        t = None
        for _tk in _tkey.get(k, ()):
            if _tk in _tgt:
                t = _tgt[_tk]
                break
        if p is None:
            return None, None
        g = None if t is None else round(p - float(t), 1)
        return float(p), g

    # ── A) markdown 桶列（第一格為桶名）：現況％／±pp／理論調整（同列引用一併更新）──
    _out_lines = []
    for line in text.splitlines():
        m = re.match(r"^\|\s*(台股|美股|防守|債券|現金)\s*\|", line)
        if not m:
            _out_lines.append(line)
            continue
        _bucket_rows += 1
        pct, gap = _live(m.group(1))
        cells = line.split("|")
        _pct_done = _pp_done = _th_done = False
        for idx in range(2, len(cells) - 1):
            c = cells[idx].strip()
            if re.fullmatch(r"\d+(?:\.\d+)?%", c) and pct is not None and not _pct_done:
                cells[idx] = f" {pct:.1f}% "     # 第一個％＝現況；第二個％＝戰略目標（政策值，保留）
                _pct_done = True
                _hits += 1
            elif re.fullmatch(r"[+-]\d+(?:\.\d+)?pp", c) and gap is not None and not _pp_done:
                cells[idx] = f" {gap:+.1f}pp "
                _pp_done = True
                _hits += 1
            elif re.fullmatch(r"\d{1,3}(?:,\d{3})+", c) and gap is not None and not _th_done \
                    and int(c.replace(",", "")) >= 10000:
                _old = c
                _new = f"{int(round(abs(gap) / 100 * _ta)):,}"   # 理論調整＝|偏差pp|÷100×分母
                cells[idx] = f" {_new} "
                for j in range(2, len(cells) - 1):
                    if j != idx and _old in cells[j]:
                        cells[j] = cells[j].replace(_old, _new)
                _th_done = True
                _hits += 1
        _out_lines.append("|".join(cells))
    text = "\n".join(_out_lines)

    # ── B) 行文中的簡稱佔比／偏差pp（跳過政策語境：目標／門檻／上限／下限／紅線）──
    _POLICY = ("目標", "門檻", "上限", "下限", "紅線", "政策", "底線")

    def _sub_pct(m):
        nonlocal _hits
        sep = m.group(2) or ""
        if any(w in sep for w in _POLICY):
            return m.group(0)
        p, _ = _live(m.group(1))
        if p is None:
            return m.group(0)
        _hits += 1
        return f"{m.group(1)}{sep}{p:.1f}%"

    # 2026-12-13 P1 修：分隔字元不得跨「＋」——否則「防守合併（現金＋債券）34.2%」會被
    #   誤判成「現金 34.2%」，覆寫成現金桶 8.7%（防守合併口徑被吃掉，連帶 calibre 閘門誤判）。
    text = re.sub(r"(台股|美股|防守型配息|防守|債券|現金)([^0-9%｜|＋+（）()]{0,8})(\d+(?:\.\d+)?)%",
                  lambda m: _sub_pct(m), text)

    def _sub_pp(m):
        nonlocal _hits
        sep = m.group(2) or ""
        if any(w in sep for w in _POLICY):
            return m.group(0)
        _, g = _live(m.group(1))
        if g is None:
            return m.group(0)
        _hits += 1
        return f"{m.group(1)}{sep}{g:+.1f}pp"

    text = re.sub(r"(台股|美股|防守型配息|防守|債券|現金)([^0-9%｜|]{0,10})([+-]\d+(?:\.\d+)?)pp",
                  lambda m: _sub_pp(m), text)

    # ── B2) 行內單桶推導：該行只出現一個桶名時，該行的「現況%／±pp／X%（目標」一律採該桶 live 值 ──
    _SHORTS = ("台股", "美股", "防守型配息", "防守", "債券", "現金")

    def _line_scope(m):
        nonlocal _hits
        line = m.group(0)
        names = [s for s in _SHORTS if s in line]
        uniq = [s for s in names if not any((o != s and o in s) for o in names)] or names
        if len(uniq) != 1:
            return line
        p, g = _live(uniq[0])
        if p is None:
            return line
        _n0 = _hits
        if g is not None:
            line, n1 = re.subn(r"[+-]\d+(?:\.\d+)?pp", f"{g:+.1f}pp", line)
            _hits += n1
        line, n2 = re.subn(r"\d+(?:\.\d+)?%（\s*目標", f"{p:.1f}%（目標", line)
        _hits += n2
        line, n3 = re.subn(r"（\d+(?:\.\d+)?%\s+vs\s+目標", f"（{p:.1f}% vs 目標", line)
        _hits += n3
        if _hits == _n0:
            return m.group(0)
        return line

    text = re.sub(r"(?m)^.*(?:台股|美股|防守型配息|防守|債券|現金).*$", _line_scope, text)

    # ── C) 理論調整（行文中引用同一桶者）／分母 ──
    def _sub_theory(m):
        nonlocal _hits
        line_start = text.rfind("\n", 0, m.start()) + 1
        line = text[line_start: text.find("\n", m.start()) if text.find("\n", m.start()) > 0 else len(text)]
        for short in ("台股", "美股", "防守", "債券", "現金"):
            if short in line:
                _, g = _live(short)
                if g is not None:
                    _hits += 1
                    return f"{m.group(1)}{int(round(abs(g) / 100 * _ta)):,}"
        return m.group(0)

    text = re.sub(r"(理論(?:調整)?\s*)[\d,]{5,}", _sub_theory, text)
    text, n = re.subn(r"(分母\s*)[\d,]{7,}", rf"\g<1>{_ta:,.0f}", text)
    _hits += n

    # ── D) 五桶加總／不變量總資產 ──
    _five = sum(float(_twd.get(k) or 0) for k in
                ("台股市值型成長", "美股市值型成長", "防守型配息", "債券", "現金/安全網"))
    if _five > 0:
        text, n = re.subn(r"五桶\s*[\d,]{6,}（\d+(?:\.\d+)?%）",
                          f"五桶 {_five:,.0f}（{_five / _ta * 100:.2f}%）", text)
        _hits += n
    text, n = re.subn(r"([=＝]\s*總資產\s*)[\d,]{7,}", rf"\g<1>{_ta:,.0f}", text)
    _hits += n
    text, n = re.subn(r"(snapshot\.total_assets\s*)[\d,]{7,}", rf"\g<1>{_ta:,.0f}", text)
    _hits += n

    # ── E) 現金欄位：可動用／餘裕／乾粉／snapshot.cash_total（含「現 N」單一口徑寫法）──
    try:
        _ct = int(round(total_cash(snap)))
        _dry = int(dry_powder(snap).get("dry") or 0)
        _allow = int(round(allowable_cash(snap)))
        for pat, val in ((r"(snapshot\.cash_total\s*)", _ct), (r"(乾粉\s*)", _dry),
                         (r"(餘裕\s*)", _dry), (r"(可動用(?:現金)?\s*)", _allow),
                         (r"(現金底線\s*[\d,]{6,}[^0-9]{0,12}現\s*)", _allow),
                         (r"(（現金\s*)", _allow),          # 例：乾粉 470,934（現金 X − 生活底線 700,000）
                         (r"(單一口徑；現\s*)", _allow)):
            text, n = re.subn(pat + r"[\d,]{6,}", rf"\g<1>{val:,}", text)
            _hits += n
        # 2026-10-24（TD-20261015-06 殘留）：「乾粉＝<可動用> − 700,000＝<乾粉>」雙值寫法。
        #   舊規則只認「乾粉 <金額>」單值 → 整句留舊值（實例：乾粉＝1,189,840 − 700,000＝489,840）。
        text, n = re.subn(r"(乾粉\s*＝\s*)[\d,]{6,}(\s*[−-]\s*[\d,]{6,}\s*＝\s*)[\d,]{6,}",
                          rf"\g<1>{_allow:,}\g<2>{_dry:,}", text)
        _hits += n
    except Exception as _e_cash:
        # 2026-10-15 CIO blocking 修正：原為 `pass`（靜默吞例外）→ 現金欄位（cash_total／乾粉／
        # 餘裕／可動用）留舊值而桶列已更新，會產生內部不一致報告；改為 fail-visible（不得靜默放行）。
        print(f"[WARN] refresh_rebalance_live_numbers：現金欄位即時覆蓋失敗"
              f"（{type(_e_cash).__name__}: {_e_cash}）→ cash_total／乾粉／餘裕／可動用 可能仍為舊值，"
              "與桶列口徑不一致（fail-visible，不靜默）")

    # ── F) 防守合併：配息資產合計 ÷ 總資產 ──
    _dc = (snap.get("defensive_combined_metric") or {})
    _inc_assets = _dc.get("配息資產合計") or _dc.get("分子_twd")
    if _inc_assets:
        _p = float(_inc_assets) / _ta * 100
        text, n = re.subn(r"(配息資產合計\s*)[\d,]{6,}", rf"\g<1>{float(_inc_assets):,.0f}", text)
        _hits += n
        # 「配息資產合計 N ÷ 總資產 M ＝/＝ X%」→ live 分母與佔比（容忍 ÷／=／＝ 與空白）
        text, n = re.subn(r"(總資產\s*)[\d,]{7,}(\s*[=＝]\s*)\d+(?:\.\d+)?%",
                          rf"\g<1>{_ta:,.0f}\g<2>{_p:.1f}%", text)
        _hits += n
        text, n = re.subn(r"(防守合併\s*)\d+(?:\.\d+)?%", rf"\g<1>{_p:.1f}%", text)
        _hits += n
    if _bucket_rows and _hits == 0:
        print("[WARN] refresh_rebalance_live_numbers：偵測到桶列但無任何覆蓋 → 格式可能已變，"
              "不得靜默放行舊值")
    return text


def normalize_us30y_row_text(text: str) -> str:
    """把 radar 行動列裡「（US30Y X%，凍結線 5.3% 未解凍前不加碼）」改寫成正確因果。

    2026-11-13：US30Y v1.2（2026-10-14 裁決）只凍結「長債新增」，不否決台股分批。
    radar 原文把「已達上限不新增」與「US30Y 未解凍」並列，讀起來像台股被長債指標擋住
    → 台股不動作的真正理由是超配。單一實作，index／audit／rebalance 評估頁共用。
    """
    if not text:
        return text
    return re.sub(
        r"（US30Y\s*([\d.]+)%\s*，?\s*凍結線\s*[\d.]+%?\s*未解凍前不加碼）",
        r"（US30Y \1% 只凍結長債新增、不否決台股；本列不加碼主因＝台股超配）",
        text)


def refresh_stale_amounts(text: str, snap: dict) -> str:
    """把歷史內文（前一日的 LLM 分析）中的清償前舊金額，替換為當日 snapshot 真值。

    2026-09-30 P0-1：9/29 的緊急應變內文含「現金 6,719,182／總資產 31,808,561／
    總負債 36,003,720」等清償前數字，注入 9/30 日報後讀者無從分辨 → 直接以真值覆蓋。
    只替換「唯一指向舊值」的金額；`5,900,000` 同時是現行基金質押借款餘額，
    故僅在「指定用途款／指定清償款」語境下替換。
    """
    if not text:
        return text
    text = normalize_us30y_row_text(text)  # 2026-11-13：台股列 US30Y 因果改寫（單一實作）
    _cash = float(snap.get("cash_total") or 0)
    _rc = restricted_cash(snap)
    _ta = snap.get("total_assets")
    _tl = snap.get("total_liabilities")
    _exp = snap.get("monthly_expense")
    _pi = snap.get("passive_income") or {}
    _cons = _pi.get("total_conservative")

    # 先處理「指定用途款 5,900,000」這種組合語境（避免誤改質押借款餘額）
    if _rc and _rc != 5900000:
        text = re.sub(r"(指定(?:用途|清償)款\s*)5,900,000", rf"\g<1>{_rc:,.0f}", text)
        text = re.sub(r"(指定用途款\s*)5,900,000", rf"\g<1>{_rc:,.0f}", text)

    repl = {
        "6,719,182": f"{_cash:,.0f}" if _cash else None,
        "31,808,561": f"{_ta:,}" if _ta else None,
        "36,003,720": f"{_tl:,}" if _tl else None,
        "162,781": f"{_exp:,}" if _exp else None,
        "96,798": f"{_cons:,.0f}" if _cons else None,
    }
    for old, new in repl.items():
        if new and old != new:
            text = text.replace(old, new)

    # ── 2026-11-13：月收／盈餘改為「模式覆蓋」（原為硬映射舊值，薪資一變就要再補一次）──
    # 症狀：rebalance_summary 內文寫「現金流：月收 225,968、月支出 159,210、盈餘 66,758（來源：11/12 21:35）」，
    #       11/13 薪資定版後 snapshot 已是 234,207／74,997，但字串因帶 as-of 標記被當歷史段落保留，
    #       導致 11/13 的評估頁引用前一日的現金流。
    _mi = snap.get("monthly_income")
    _ws = snap.get("working_surplus")
    if _mi:
        text = re.sub(r"(月收(?:入)?\s*)\d{1,3}(?:,\d{3})+", rf"\g<1>{_mi:,}", text)
    if _ws:
        text = re.sub(r"(盈餘\s*)[+-]?\d{1,3}(?:,\d{3})+", rf"\g<1>{_ws:,}", text)

    # ── 2026-11-09（券商 App 對帳抓到）：證券敘述要跟著收盤價換 ──
    # 症狀：內文寫「市值 2,594,130（估值日 11/06），未實現 185,190（+3.07%）、已實現 23,460」，
    #       收盤套用後金額已變 2,579,760／170,820，敘述卻不動；且 +3.07% 與金額本身互斥
    #       （170,820 ÷ 2,408,940 = 7.09%）。→ 以 snapshot.securities 真值整句覆蓋。
    _sec_rf = snap.get("securities") or {}
    _smv = _sec_rf.get("total_market_value")
    _sun = _sec_rf.get("unrealized_pnl")
    _sup = _sec_rf.get("unrealized_pnl_pct")
    _sr = _sec_rf.get("realized_pnl")
    _srp = _sec_rf.get("realized_pnl_pct")
    _smd = str(_sec_rf.get("as_of") or _sec_rf.get("price_date") or "")[:10]
    if _smv:
        if _smd:
            text = re.sub(r"市值\s*[\d,]+\s*（估值日\s*[^）]{0,14}）",
                          f"市值 {_smv:,.0f}（估值日 {_smd}）", text)
        if _sun is not None and _sup is not None:
            _un_txt = (f"未實現 +{_sun:,.0f}（+{_sup:.2f}%）" if _sun >= 0
                       else f"未實現 {_sun:,.0f}（{_sup:.2f}%）")
            text = re.sub(r"未實現\s*[+\-]?[\d,]+\s*（\s*[+\-]?[\d.]+%\s*）", _un_txt, text)
        if _sr is not None:
            _sr_txt = f"已實現 +{_sr:,.0f}" + (f"（+{_srp:.2f}%）" if _srp is not None else "")
            text = re.sub(r"已實現\s*[+\-]?[\d,]+(?:\s*（\s*[+\-]?[\d.]+%\s*）)?", _sr_txt, text)

    # ── 2026-10-12（總工單 A2/A3 收尾）：**失效敘述覆蓋**，與金額覆蓋同一層、同一入口 ──
    # 症狀：日報與再平衡報表會嵌入先前班次的「緊急應變 LLM 內文」
    #       （data/emergency_llm_analysis.json）。該內文可能仍寫「押標金 240 萬＝條件式事件、
    #       檢視日 10/15」，甚至列在『要做的事』清單裡 —— 即使真值已裁決取消。
    # 為何在此修、不直接改產物文字：這兩份產物共用本函式；在此以 snapshot **狀態**驅動覆蓋，
    #       單一入口、兩處同步生效；若日後裁決改變（狀態不再含「取消」）即不再覆蓋，不寫死。
    # 2026-10-12 獨立審查（首版被 REJECT）後的硬化：
    #   ① 全部改為**語境錨定 regex**（不再用裸子字串 replace）——避免誤傷同金額的其他語境
    #   ② 日期只接受 YYYY-MM-DD，否則退回具名預設並具名示警（不自帶未驗證字串進產物）
    #   ③ 若內文仍含失效片語但 snapshot 狀態欄缺失/未取消 → **fail-loud 示警**（不靜默放行）
    _bid = snap.get("標案押標金_1010")
    _bid_st = str((_bid or {}).get("狀態") or "")
    _STALE_PATS = (r"、\s*10/15 標案押標金(?:來源)?的資訊蒐集",
                   r"條件式事件：10 月標案押標金 2,400,000 元[^。]*。",
                   r"10 月標案押標金 240 萬來源定案",
                   r"10\s*月標案押標金不預留[，,]\s*9\s*月底評估")
    if "取消" in _bid_st:
        _bd_raw = str((_bid or {}).get("裁示日_取消") or "").strip()
        _bd = _bd_raw if re.fullmatch(r"\d{4}-\d{2}-\d{2}", _bd_raw) else ""
        if not _bd:
            print(f"[WARN] 標案押標金取消裁示日非 YYYY-MM-DD（{_bd_raw!r}）→ 敘述覆蓋以『已取消』呈現、不帶日期")
        _suffix = f"（{_bd}）" if _bd else ""
        _mid = f" {_bd} " if _bd else "本輪"
        text = re.sub(_STALE_PATS[0], "", text)
        text = re.sub(_STALE_PATS[1],
                      f"條件式事件：10 月標案押標金 2,400,000 元已於{_mid}經使用者裁決取消"
                      f"（不再評估、不辦理保證函、不列任何需求與排程）。", text)
        text = re.sub(_STALE_PATS[2], f"10 月標案押標金 240 萬（已取消{'：' + _bd if _bd else ''}）", text)
        text = re.sub(_STALE_PATS[3], f"10 月標案押標金已取消{_suffix}", text)
    else:
        _hit = [p for p in _STALE_PATS if re.search(p, text)]
        if _hit:
            print(f"[WARN] 內文仍含失效之押標金敘述 {len(_hit)} 種，但 snapshot.標案押標金_1010.狀態"
                  f"未載明『取消』（現值 {_bid_st[:24]!r}）→ 未覆蓋；請確認裁決與真值是否同步")

    # ── 2026-10-15 本班（真 CIO 重審 blocking）──
    #   症狀：日報嵌入的緊急應變內文（data/emergency_llm_analysis.json，前一產出日）
    #         其【四、資產配置透視】仍寫前一日的五桶金額與佔比（例：現金 3.9%／1,055,740、
    #         總資產 26,970,031、債券 26.4%），與同一份報告的即時區塊（27,085,225）互相矛盾。
    #   修法（上游單一入口、非改產物 HTML）：以 snapshot.penetration 即時推導覆蓋 ——
    #         佔比一律重算（＝actual_twd ÷ total_assets，不硬編 26.4% 之類字面值）、
    #         金額改以 live actual_twd、不變量核對句的總資產同步更新。
    #   只在「五桶／資產配置透視」語境生效（需出現 ≥2 個桶名）；找不到可覆蓋樣式時 fail-loud 示警。
    _pen = (snap.get("penetration") or {})
    _pw = _pen.get("actual_twd") or {}
    _pp = _pen.get("actual_pct") or {}
    _bucket_alias = [("台股市值型成長", "台股市值型成長"),
                     ("美股市值型成長", "美股市值型成長"),
                     ("防守型配息", "防守型配息"),
                     ("債券", "債券"),
                     ("現金/安全網", "現金/安全網"),
                     ("現金", "現金/安全網")]
    if _pw and _ta and _pp:
        _names_present = sum(1 for _disp, _key in _bucket_alias if _disp in text)
        if _names_present >= 2 or "五桶" in text or "資產配置透視" in text:
            _n_hit = 0
            _coverable_before = bool(re.search(
                r"(台股|美股|防守型配息|債券|現金)\s*\d+(?:\.\d+)?%|[\d,]{6,}%\(|"
                r"桶名", text))

            def _sub_bucket(m):
                nonlocal _n_hit
                _disp, _amt = m.group(1), m.group(2)
                _key = dict(_bucket_alias).get(_disp)
                _new_amt = _pw.get(_key)
                _new_pct = _pp.get(_key)
                if _new_amt is None or _new_pct is None:
                    return m.group(0)
                _n_hit += 1
                return f"{_disp} {float(_new_pct):.1f}%（{float(_new_amt):,.0f}"

            text = re.sub(r"(台股市值型成長|美股市值型成長|防守型配息|債券|現金/安全網|現金)\s*"
                          r"\d+(?:\.\d+)?%（([\d,]+)", _sub_bucket, text)
            # 2026-10-15（TD-20261015-06 之一）：同一語境的第二種寫法 ——「桶名 <金額>（<佔比>%）」
            #（金額在前）。緊急應變內文的『穿透口徑對照』句用的就是這個格式：
            #   「台股市值型成長 2,468,426（9.1%）、美股市值型成長 9,808,190（36.2%）…」
            # 原覆蓋只認「<佔比>%（<金額>」，故整句漏掉 → 同一報告並存兩套桶值（真 CIO blocking）。
            _map = dict(_bucket_alias)
            _map["現金/安全網"] = "現金/安全網"

            def _sub_bucket_amt_first(m):
                nonlocal _n_hit
                _key = _map.get(m.group(1))
                _new_amt, _new_pct = _pw.get(_key), _pp.get(_key)
                if _new_amt is None or _new_pct is None:
                    return m.group(0)
                _n_hit += 1
                return f"{m.group(1)} {float(_new_amt):,.0f}（{float(_new_pct):.1f}%"

            text = re.sub(r"(台股市值型成長|美股市值型成長|防守型配息|債券|現金/安全網)\s*"
                          r"[\d,]{5,}\s*（\d+(?:\.\d+)?%", _sub_bucket_amt_first, text)
            # 美股子項（科技／非科技）同格式（金額在前）→ 金額與佔比都改 live
            for _sub_disp, _sub_key in (("科技", "美股市值型成長_科技"),
                                        ("非科技", "美股市值型成長_非科技")):
                _amt_s, _p_s = _pw.get(_sub_key), _pp.get(_sub_key)
                if _amt_s is not None and _p_s is not None:
                    text = re.sub(rf"(?<!高)({_sub_disp}\s*)[\d,]{{5,}}\s*（\d+(?:\.\d+)?%",
                                  rf"\g<1>{float(_amt_s):,.0f}（{float(_p_s):.1f}%", text)
            # 美股子項（科技／非科技）佔比同步重算（金額不動，沿用 live actual_twd）
            for _sub_disp, _sub_key in (("科技", "美股市值型成長_科技"), ("非科技", "美股市值型成長_非科技")):
                _p = _pp.get(_sub_key)
                if _p is not None:
                    # 2026-10-16：加 (?<!高) —— 「高科技 X%（紅線 30%）」是 GICS 全資產口徑的
                    #   風險行（真值＝snapshot.industry_penetration.產業.資訊科技.佔比），
                    #   不是美股子項；舊規則把它一起改寫成子項口徑 → 同一數字在 md（GICS 24.3%）
                    #   與 eval HTML（子項 14.8%）不一致（真 CIO blocking 實例）。
                    text = re.sub(rf"(?<!高)({_sub_disp}\s*)\d+(?:\.\d+)?%", rf"\g<1>{float(_p):.1f}%", text)
            # 桶名後「不帶金額」的佔比（例：「美股 36.4% 超出 27–33%」）→ 一律改 live 佔比
            text = re.sub(r"(台股市值型成長|美股市值型成長|防守型配息|債券|現金)\s*\d+(?:\.\d+)?%",
                          lambda m: f"{m.group(1)} {float(_pp.get(dict(_bucket_alias).get(m.group(1)) or '', 0)):.1f}%"
                          if _pp.get(dict(_bucket_alias).get(m.group(1))) is not None else m.group(0), text)
            # 「範圍外/範圍內」評估句中的簡稱佔比（例：「美股 36.4% 超出 27–33%」「台股 9.2% 落在 7–13%」）
            # 只在含判定詞的句子內改寫，避免誤傷「美股 30%（目標）」之類政策字面值
            _alias = {"台股": "台股市值型成長", "美股": "美股市值型成長",
                      "防守型配息": "防守型配息", "債券": "債券", "現金": "現金/安全網"}
            _sents = re.split(r"(?<=。)", text)
            for _si, _sent in enumerate(_sents):
                if not any(_w in _sent for _w in ("超出", "低於", "高於", "落在", "未破",
                                                  "超標", "低配", "高配", "超配")):
                    continue
                if not any(_a in _sent for _a in _alias):
                    continue

                def _sub_alias(m, _s=_sent):
                    _p = _pp.get(_alias.get(m.group(1)))
                    return f"{m.group(1)} {float(_p):.1f}%" if _p is not None else m.group(0)

                _sents[_si] = re.sub(r"(台股|美股|防守型配息|債券|現金)\s*\d+(?:\.\d+)?%", _sub_alias, _sent)
            text = "".join(_sents)
            # 口徑標記：原分析日仍保留（provenance），但明示數字已於本報告產出時重算
            def _stamp(m):
                return (f"（口徑：本報告產出時以 snapshot 現值重算；原分析產出 "
                        f"{m.group(1)}）")
            text = re.sub(r"（現讀\s*snapshot\.json\s*penetration[，,]\s*(\d{4}-\d{2}-\d{2}[^）]*)）",
                          _stamp, text)
            # 不變量核對句的總資產（容忍半形 = 與全形 ＝）
            text = re.sub(r"([=＝]\s*總資產\s*)[\d,]{7,}", rf"\g<1>{float(_ta):,.0f}", text)
            # 2026-10-15（TD-20261015-06 之一續）：資產配置透視段落的括號註
            #   「（全部現讀 snapshot.json：…總資產 27,085,225。）」——無 =／＝ 前綴，原規則漏掉。
            # 2026-11-09 修正（P2）：此規則原本連「績效追蹤基準線」一起改 → 基準 8/31 的
            #   總資產 26,150,815 被換成當日真值，讀者誤以為基準就是今天。基準是歷史事實，
            #   不得 live 覆蓋；只在非基準區塊內替換。
            def _sub_ta_guarded(m):
                _s = m.string
                # 2026-11-23 INC：壓力情境（-5%／-10% 推算值）不是真值，禁止 live 覆寫
                _pre120 = _s[max(0, m.start() - 120):m.start()]
                if "壓力情境" in _pre120 or "情境" in _pre120:
                    return m.group(0)
                if re.match(r"\s*（\s*-\d", _s[m.end():m.end() + 8] or ""):
                    return m.group(0)
                _hdr = _s.rfind("操作績效追蹤", 0, m.start())
                if _hdr != -1:
                    _tail = _s.find("追蹤點", _hdr)
                    if _tail == -1 or m.start() < _tail:
                        return m.group(0)      # 基準區塊內：保留歷史值
                return f"{m.group(1)}{float(_ta):,.0f}"

            text = re.sub(r"(總資產\s*)[\d,]{7,}", _sub_ta_guarded, text)
            # 子項金額（原規則刻意「金額不動」→ 修正為一併改 live；例「科技 14.8%（3,907,015；硬上限 15%）」）
            for _sub_disp, _sub_key in (("科技", "美股市值型成長_科技"),
                                        ("非科技", "美股市值型成長_非科技")):
                _amt_s, _p_s = _pw.get(_sub_key), _pp.get(_sub_key)
                if _amt_s is None or _p_s is None:
                    continue
                text = re.sub(rf"(?<!高)({_sub_disp}\s*)\d+(?:\.\d+)?%（[\d,]+",
                              rf"\g<1>{float(_p_s):.1f}%（{float(_amt_s):,.0f}", text)
                # 「含科技 3,907,015」這種接在動詞後的子項金額
                text = re.sub(rf"(含\s*{_sub_disp}\s*)[\d,]{{5,}}",
                              rf"\g<1>{float(_amt_s):,.0f}", text)
            # 「可接受範圍」句的『現況』佔比（簡稱桶名；原規則只認全名，故漏掉）
            _live_pct = {"台股市值型": _pp.get("台股市值型成長"),
                         "美股市值型": _pp.get("美股市值型成長"),
                         "債券": _pp.get("債券"),
                         "防守型配息": _pp.get("防守型配息"),
                         "科技": _pp.get("美股市值型成長_科技")}

            def _sub_now_pct(m):
                nonlocal _n_hit
                _v = _live_pct.get(m.group(1))
                if _v is None:
                    return m.group(0)
                _n_hit += 1
                return f"{m.group(1)}{m.group(2)}{float(_v):.1f}%"

            text = re.sub(r"(台股市值型|美股市值型|防守型配息|債券|科技)"
                          r"(\s*(?:硬上限\s*)?[\d.]+(?:[–\-][\d.]+)?%（現況\s*)\d+(?:\.\d+)?%",
                          _sub_now_pct, text)
            # 可動用現金／餘裕（乾粉）金額（例：「可動用 1,055,740…餘裕（乾粉）355,740」）
            try:
                _allow = int(round(allowable_cash(snap)))
                _dry = int(dry_powder(snap).get("dry") or 0)
                text = re.sub(r"(可動用(?:現金)?\s*)[\d,]{6,}", rf"\g<1>{_allow:,}", text)
                # 2026-10-24：「現金 <金額> 遠高於底線」語境的現金＝可動用（非 cash_total）
                text = re.sub(r"(現金\s*)[\d,]{6,}(\s*遠高於底線)", rf"\g<1>{_allow:,}\g<2>", text)
                text = re.sub(r"((?:餘裕|乾粉)(?:（乾粉）|（餘裕）)?\s*)[\d,]{6,}", rf"\g<1>{_dry:,}", text)
                # 2026-10-24（TD-20261015-06 殘留）：「乾粉＝<可動用> − 700,000＝<乾粉>」雙值寫法
                text = re.sub(r"(乾粉\s*＝\s*)[\d,]{6,}(\s*[−-]\s*[\d,]{6,}\s*＝\s*)[\d,]{6,}",
                              rf"\g<1>{_allow:,}\g<2>{_dry:,}", text)
            except Exception as _e_dry:
                # 2026-10-15 CIO blocking 修正：原為 `pass`（靜默吞例外）→ 可動用／餘裕留舊值；
                # 改為 fail-visible（與同函式「不得靜默放行舊值」一致）。
                print(f"[WARN] refresh_stale_amounts：可動用／餘裕（乾粉）即時覆蓋失敗"
                      f"（{type(_e_dry).__name__}: {_e_dry}）→ 金額可能仍為舊值（fail-visible，不靜默）")
            if _n_hit == 0 and not _coverable_before:
                print("[WARN] 內文含穿透語境但未匹配任何可覆蓋樣式 → 未覆蓋；"
                      "請確認緊急應變內文格式是否已改變（不得靜默放行舊值）")

    # ── 2026-10-15（TD-20261015-06 之二）：⑧「us30y_gate 現值欄 vs 可動用現金」一致性待查句 ──
    #   該句來自前一產出日的緊急應變內文，前提＝兩值真的不同。
    #   前提消失（真值層已自癒同步）→ 改為「本報告產出時已同步」；前提仍成立 → 原句原樣保留。
    #   原則：不為綠燈消警示 —— 只有真值層真的已一致時才改寫，且保留可追溯字樣。
    try:
        _conds = (((snap.get("us30y_gate") or {}).get("unfreeze_conditions") or {})
                  .get("conditions") or [])
        _gate_cash = None
        for _c in _conds:
            if isinstance(_c, dict) and "現金" in str(_c.get("名稱") or ""):
                _gate_cash = _c.get("現值")
                break
        _allow_now = int(round(allowable_cash(snap)))
        _pat8 = (r"⑧\s*一致性待查（[^）]*）：\s*snapshot\.us30y_gate\.unfreeze_conditions"
                 r"[^。]*。[^。]*。")
        if _gate_cash is not None and int(round(float(_gate_cash))) == _allow_now:
            if re.search(r"⑧\s*一致性待查", text):
                text = re.sub(_pat8, "⑧ 一致性待查：本報告產出時已同步（us30y_gate 解凍條件之"
                                     f"現值欄＝可動用現金 {_allow_now:,}，兩者一致）。", text)
        elif re.search(r"⑧\s*一致性待查", text):
            print(f"[WARN] 內文含 ⑧ 一致性待查，但 us30y_gate 現值（{_gate_cash}）"
                  f"≠ 可動用現金（{_allow_now:,}）→ 原句保留（不消警示）")
    except Exception as _e_g8:  # noqa: BLE001 — fail-visible，不靜默
        print(f"[WARN] ⑧ 一致性待查覆蓋失敗（{type(_e_g8).__name__}: {_e_g8}）→ 原句保留")
    return text


def defensive_caliber(snap: dict) -> dict:
    dcm = snap.get("defensive_combined_metric") or {}
    pen = snap.get("penetration") or {}
    _twd = pen.get("actual_twd") or {}
    amt = float(_twd.get("現金/安全網") or 0) + float(_twd.get("債券") or 0)
    total = snap.get("total_assets") or 0
    thr = (((snap.get("thresholds_2026_0915") or {}).get("防守目標_waiver")) or {}).get("替代門檻_pct")
    pct = round(amt / total * 100, 1) if total else 0.0
    return {
        "金額": amt,
        "佔比": pct,
        "門檻": thr,
        "已足": (thr is not None and pct >= thr),
        "組成": {"現金（總現金口徑）": round(float(_twd.get("現金/安全網") or 0)),
                 "債券": round(float(_twd.get("債券") or 0))},
        "口徑": "現金＋債券（2026-12-01 起；高股息不列入）",
        "stored_佔比": dcm.get("佔比"),
        "stored_合計": dcm.get("配息資產合計_legacy") or dcm.get("配息資產合計"),
    }


def pending_receivables(snap: dict) -> float:
    """暫時性占用／待確認應收合計（2026-10-16 INC-292）。

    真值來源＝snapshot.pending_receivables（優先讀「合計」，否則加總 items[].金額；缺鍵 → 0）。
    語意：款項**已離開現金帳戶、尚未回到任何資產科目**（例：申購預扣未退款／未轉證券）。
    **不得與 penetration.cash_in_transit 混用**（後者＝現金餘數法未對帳差額）。
    不變量：五桶＋衛星＋指定用途款＋在途＋待確認應收＝總資產。
    """
    _pr = (snap or {}).get("pending_receivables")
    if isinstance(_pr, dict):
        _v = _pr.get("合計")
        if isinstance(_v, (int, float)) and not isinstance(_v, bool):
            return float(_v)
        _its = _pr.get("items")
        if isinstance(_its, list):
            _s = 0.0
            for _i in _its:
                if isinstance(_i, dict):
                    try:
                        _s += float(_i.get("金額") or 0)
                    except (TypeError, ValueError):
                        pass
            return _s
    return 0.0


PENETRATION_SIX_BUCKETS = ("台股市值型成長", "美股市值型成長", "防守型配息",
                           "債券", "現金/安全網", "黃金")


def penetration_invariant_parts(snap: dict, sat_twd: float = 0.0) -> dict:
    """穿透完整性不變量的組成（唯一實作；給檢查訊息與除錯用）。**只讀，不寫任何檔。**

    2026-12-01 政策升級：黃金升為第六桶、現金採總現金口徑（含指定用途款 900,000）。
    → 不變量＝六桶＋衛星(非黃金)＋在途＋待確認應收＝總資產。
    舊式「五桶＋衛星(含黃金)＋指定用途款」會把黃金與指定款各多算一次（實測差 1,030,632）。
    快取尚未重算（actual_twd 無「黃金」key）時退回舊口徑，避免重算前後出現假紅。
    """
    _pen = (snap or {}).get("penetration") or {}
    _a = _pen.get("actual_twd") or {}
    if "黃金" in _a:
        _buckets = sum(float(_a.get(k) or 0) for k in PENETRATION_SIX_BUCKETS)
        _sat_cache = _pen.get("satellite_twd") or {}
        if "健康" in _sat_cache:
            _sat = float(_sat_cache.get("健康") or 0)
        else:
            _sat = max(0.0, float(sat_twd or 0) - float(_a.get("黃金") or 0))
        _rst = 0.0
        _mode = "六桶（黃金為第六桶／現金含指定用途款）"
    else:
        _buckets = sum(float(v) for k, v in _a.items()
                       if not str(k).startswith("美股市值型成長_"))
        _sat = float(sat_twd or 0)
        _rst = restricted_cash(snap)
        _mode = "五桶＋衛星＋指定用途款（舊快取口徑）"
    return {
        "口徑": _mode,
        "桶合計": _buckets,
        "衛星": _sat,
        "指定用途款": _rst,
        "在途": float(_pen.get("cash_in_transit") or 0),
        "待確認應收": pending_receivables(snap),
        "總資產": float((snap or {}).get("total_assets", 0)),
    }


def penetration_invariant_error(snap: dict, sat_twd: float) -> str | None:
    """穿透完整性不變量（唯一實作）。通過 → None；失敗 → 錯誤訊息（含診斷）。只讀。"""
    _p = penetration_invariant_parts(snap, sat_twd)
    _pr = _p["待確認應收"]
    _sm = _p["桶合計"] + _p["衛星"] + _p["指定用途款"] + _p["在途"] + _pr
    _tot = _p["總資產"]
    if abs(_sm - _tot) <= 1:
        return None
    _hint = ""
    if _pr and abs((_sm - _pr) - _tot) <= 1:
        _hint = "｜診斷：疑似重複計（現金桶已含該筆）→ 加回應收時，現金側必須已排除"
    elif abs(_p["桶合計"] + _p["衛星"] - _tot) <= 1 and _p["指定用途款"]:
        _hint = "｜診斷：快取 penetration 尚未重算（舊口徑仍含指定用途款）→ 先跑 build_penetration_report.py 再同步"
    return (f"穿透完整性失敗（{_p['口徑']}）：桶合計 {_p['桶合計']:,.0f} + 衛星 {_p['衛星']:,.0f} "
            f"+ 指定用途款 {_p['指定用途款']:,.0f} + 在途 {_p['在途']:,.0f} "
            f"+ 待確認應收 {_pr:,.0f} = {_sm:,.0f} ≠ 總資產 {_tot:,.0f}"
            f"（差 {_sm - _tot:,.0f}）{_hint}")


def restricted_cash(snap: dict) -> float:
    """指定用途現金（質押撥款待清償等）— 不計入桶位／乾粉／Runway。
    真值來源＝snapshot.restricted_cash.金額（禁寫死）；清償入帳後由該欄歸零即自動解除。
    2026-09-29 使用者核准：避免「指定還債款」被當超額現金 → 桶位假超標觸發自動減碼。
    """
    def _parse(_v) -> float:
        if isinstance(_v, dict):
            _v = _v.get("金額")
        try:
            return float(_v or 0)
        except (TypeError, ValueError, AttributeError):
            return 0.0

    if isinstance(snap, dict) and "restricted_cash" in snap:
        return _parse(snap.get("restricted_cash"))
    # 2026-09-29 CIO major：呼叫端拿到的可能是不含該欄的精簡 dict（例：run_daily.calibrate_sources()
    # 的回傳值，regenerate_report.py 走的就是這條生產路徑）→ 缺 key 一律回退讀 snapshot.json，
    # 否則顯示端會把質押撥款 590 萬當可動用現金。
    try:
        import json as _json
        _p = Path(__file__).resolve().parent / "snapshot.json"
        return _parse((_json.loads(_p.read_text(encoding="utf-8")) or {}).get("restricted_cash"))
    except Exception:
        return 0.0


def available_cash(snap: dict) -> float:
    """可動用現金 ＝ cash_total − restricted_cash（下限 0）。"""
    try:
        _cash = float((snap or {}).get("cash_total") or (snap or {}).get("cash") or 0)
    except (TypeError, ValueError, AttributeError):
        _cash = 0.0
    return max(0.0, _cash - restricted_cash(snap))


LONG_TERM_CASH_GOAL = 1000000   # 長期目標（僅標示用；不取代硬底線 700,000，2026-10-11 工單A）


def dry_powder(snap: dict) -> dict:
    """乾粉／現金缺口＝可動用現金 − 現金底線，**保留正負號**（2026-10-11 一次性工單 A 單一入口）。

    為什麼要有這支（根因）：乾粉可以為負（不足＝短少）。舊寫法在三個消費端各自
    `max(0, cash − life)` 把負值夾成 0，再用 `dry or 舊值` 回退到
    `snapshot.乾粉執行_0926.戰術乾粉總額.當前`（2026-09-29 的 119,182）→ 負值被換成
    過期正值，於是 10/11 週報／eval 同時出現「乾粉 119,182（現金 639,661 − 生活底線
    700,000）」與「短少 60,339」，且過期乾粉流入下游報告。

    回傳：available／floor／dry（有正負號）／shortfall／status／long_term_goal。
    讀取端一律呼叫本函式，**不得**再自行 max(0,…) 或回退 snapshot.乾粉執行_0926。
    缺真值 fail-closed：現金或底線無法解析即 raise，不以 0 冒充（0 是合法乾粉值，
    會與「缺值」混淆）。
    """
    _raw_cash = (snap or {}).get("cash_total", (snap or {}).get("cash"))
    if not isinstance(_raw_cash, (int, float)) or isinstance(_raw_cash, bool):
        # 缺現金鍵 → 不得以 0 冒充（會變成「短少 700,000」這種假警報），fail-closed。
        raise ValueError("乾粉口徑缺真值（snapshot 無 cash_total／cash）→ 拒絕計算")
    floor = cash_floor(snap)              # 既有單一入口（缺值即 raise）
    avail = available_cash(snap)
    if floor is None or avail is None:
        raise ValueError("乾粉口徑缺真值（available_cash／cash_floor）→ 拒絕計算")
    dry = int(round(float(avail) - float(floor)))
    # 跨源一致性（工單A 要求）：cash_total−restricted（本函式口徑）與 snapshot.cash_layers.unrestricted_cash
    #   若不一致 > 1 元 → 標記，交共用閘門 fail-closed（不得靜默選一個）。缺 cash_layers 時不誤報。
    _cl = (snap or {}).get("cash_layers") or {}
    _cl_avail = _cl.get("unrestricted_cash")
    _xgap = None
    if isinstance(_cl_avail, (int, float)) and not isinstance(_cl_avail, bool):
        if abs(float(_cl_avail) - float(avail)) > 1:
            _xgap = int(round(float(avail) - float(_cl_avail)))
    return {
        "available": float(avail),
        "floor": float(floor),
        "dry": dry,                                   # 有正負號：<0 代表短少
        "shortfall": int(max(0, -dry)),
        "status": "餘裕" if dry >= 0 else "短少",
        "long_term_goal": LONG_TERM_CASH_GOAL,        # 僅標示；10/14 結轉未入帳前不得宣告已補足
        "cross_source_gap": _xgap,                    # None＝一致；非 None＝跨源不一致（差額）
        "cross_source_ok": _xgap is None,
        "note": ("乾粉＝可動用現金 − 現金底線（可為負）；長期目標 1,000,000 僅標示，"
                 "不取代硬底線 700,000；來源 sot_targets.dry_powder"),
    }


def dry_display(dp: dict, unit: str = "twd") -> str:
    """乾粉顯示字串（單一實作）：正→「乾粉 119,182」／負→「短少 60,339」。

    unit="wan" 時改印「乾粉 11.9萬／短少 6.0萬」（供既有「萬」格式的內文沿用）。
    """
    d = dp or {}
    # 兼容兩種來源：sot_targets.dry_powder()（dry＝有正負號）與 cash_caliber()（dry_signed）
    dry = int(d["dry_signed"]) if "dry_signed" in d else int(d.get("dry") or 0)
    if dry >= 0:
        return f"乾粉 {dry/10000:.1f}萬" if unit == "wan" else f"乾粉 {dry:,}"
    sf = -dry
    return f"短少 {sf/10000:.1f}萬" if unit == "wan" else f"短少 {sf:,}"


def liability_interest(snap: dict) -> dict:
    """負債月息明細（單一來源｜2026-09-30 使用者核准動態化）。

    各項＝餘額 × 利率 / 12；餘額/利率一律讀 snapshot.liabilities_build_up（禁寫死）。
    房貸不列入（房貸月付已以「房貸」項計入月支出，再算利息＝重複）。
    用途：sabbatical_checklist_update 的「每月負債成本」、run_daily 的月支出口徑、check_thresholds 不變式。

    2026-10-04 P0（PEND-20261004-02／CIO 三審必改3）：移除 dflt_rate 常數退路
    （保單 4.0%／券商 3.92%／基金 2.65%）。真值缺利率時**不得**用預設利率算出一條看起來
    正常的月息（例：基金質押 5,900,000 缺利率仍印 13,029）。改為該項回 None、`合計` 亦回 None
    （禁部分加總偽裝完整），並以 `_缺真值` 列出缺哪個利率鍵供呼叫端明示。
    邊界：餘額為 0 時利率不影響結果（0 是正確值）→ 不列缺真值，避免無謂的全域退化。
    """
    lb = snap.get("liabilities_build_up") or {}
    _map = [
        ("保單借貸利息", "保單借貸", "保單借貸利率"),
        ("券商質押利息", "券商質押", "券商質押利率"),
        ("基金質押利息", "基金質押", "基金質押利率"),
    ]
    out: dict = {}
    _miss: list = []
    for name, bal_key, rate_key in _map:
        bal = float(lb.get(bal_key) or 0)
        rate_v = lb.get(rate_key)
        if rate_v in (None, ""):
            out[name] = None if bal else 0
            if bal:
                _miss.append(rate_key)
            continue
        try:
            out[name] = round(bal * float(rate_v) / 12)
        except (TypeError, ValueError):
            out[name] = None if bal else 0
            if bal:
                _miss.append(rate_key)
    _vals = [out["保單借貸利息"], out["券商質押利息"], out["基金質押利息"]]
    out["合計"] = None if any(v is None for v in _vals) else sum(_vals)
    out["_缺真值"] = _miss
    out["_note"] = ("保單借貸＋券商質押＋基金質押之月息；房貸不計（已於月支出以房貸項計入）"
                    "｜來源 snapshot.liabilities_build_up｜缺利率 → 該項與合計皆為 None（禁以預設利率頂替）")
    return out

def sot_monthly_expense(snap: dict) -> float:
    """月支出單一入口（2026-10-01 INC-270）：消費端**禁**自帶 fallback 常數。

    為什麼：全 repo 曾有 ~15 處在讀 monthly_expense 時自帶 162,781（8 月口徑）當 fallback，
    之後該值被 172,543、159,210 兩次取代。fallback 平時不觸發，但 snapshot 一旦
    缺值／壞檔，頁面會**靜默印出三代前的月支出**，覆蓋率／安全線／乾粉等派生值跟著全錯
    且沒有任何告警（與 INC-201「消費端悄悄落回硬編碼」同病）。

    來源順序：snapshot.monthly_expense → snapshot.monthly_fixed_expense.合計
    （同檔同義，check_thresholds 每次驗兩者相等）→ 都沒有就 **raise**（大聲失敗，
    不以舊數字頂替）。
    """
    v = (snap or {}).get("monthly_expense")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        v = ((snap or {}).get("monthly_fixed_expense") or {}).get("合計")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise KeyError("snapshot 缺 monthly_expense 與 monthly_fixed_expense.合計："
                       "拒絕以舊口徑編造月支出（詳見 sot_monthly_expense docstring）")
    return float(v)


def sot_monthly_income(snap: dict) -> float:
    """月收入單一入口（2026-10-01 INC-270）：缺值即 raise，不以 228,751 之類常數頂替。"""
    v = (snap or {}).get("monthly_income")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise KeyError("snapshot 缺 monthly_income：拒絕以舊口徑編造月收入")
    return float(v)


def restricted_breakdown(snap: dict) -> str:
    """指定用途款明細（先註記、後入帳）— 報告用單行文字（單一來源）。

    使用者 2026-09-30 指示：指定用途款要「註記原始撥款 590 萬＋各筆狀態」，
    已入帳（截圖確認）才寫入；轉帳中（未確認）只標「執行中」，不動帳。
    """
    rc = snap.get("restricted_cash") or {}
    rows = rc.get("明細") or []
    if not rows:
        return ""
    _icon = lambda st: ("✅" if "已清償" in st or "已入帳" in st else ("🔄" if "執行中" in st else "⏳"))
    parts = [f"{_icon(str(x.get('狀態','')))} {x.get('簡稱') or str(x.get('項目',''))[:10]} {float(x.get('金額') or 0)/10000:.0f}萬"
             for x in rows]
    _orig = float(rc.get("原始撥款") or 0)
    _head = f"指定用途款 {_orig/10000:.0f}萬" if _orig else "指定用途款"
    return _head + "＝" + "＋".join(parts)


# ═══════════════════════════════════════════════════════════════════════
# 2026-09-30 Q4 核心原則：先修真值，再修狀態；先修狀態，再談配置。
# 以下四塊全部「派生、可重算、單一寫入者」——呼叫端（update_data）寫回 snapshot，
# 其餘報表只讀；禁止在報表內重算或手寫。
# ═══════════════════════════════════════════════════════════════════════

def cash_layers(snap: dict, today: str | None = None) -> dict:
    """現金分層（使用者 2026-09-30 規格）：現金不得只看單一總額。

        cash_total
        ├── unrestricted_cash          真正可動用
        ├── restricted_cash
        │   ├── debt_repayment_reserve 指定還債款（本輪質押撥款）
        │   └── other_restricted       其他指定用途
        └── emergency_cash             底線內不動用（cash_floor）

    壓力測試「能不能撐住」一律用 unrestricted_cash（＋真正可動用的信用額度，
    目前無真值來源 → credit_line_available 回 None，不得推估）。
    """
    total = float(snap.get("cash_total") or snap.get("cash") or 0)
    rc = snap.get("restricted_cash")
    debt_res = other_res = 0.0
    rows: list = []
    if isinstance(rc, dict):
        amt = float(rc.get("金額") or 0)
        rows = list(rc.get("明細") or [])
        use = str(rc.get("用途") or "")
        # 明細裡的每一筆都是同一用途（指定還債）；用途不含「清償／還」者歸 other_restricted
        if "清償" in use or "還" in use or not use:
            debt_res = amt
        else:
            other_res = amt
    else:
        debt_res = float(rc or 0)
    restricted = debt_res + other_res
    unrestricted = max(0.0, total - restricted)
    floor = float(snap.get("cash_floor") or 0)
    emergency = min(unrestricted, floor) if floor else 0.0
    return {
        "cash_total": round(total),
        "unrestricted_cash": round(unrestricted),
        "restricted_cash": {
            "total": round(restricted),
            "debt_repayment_reserve": round(debt_res),
            "other_restricted": round(other_res),
            "明細": rows,
            "狀態": (rc or {}).get("狀態") if isinstance(rc, dict) else None,
        },
        "emergency_cash": {
            "金額": round(emergency),
            "定義": "現金底線內、不得動用的部分（cash_floor）",
            "floor": round(floor),
        },
        # 2026-10-11 工單A：dry_powder 維持「可動用超出底線的部分」（≥0）——與 check_thresholds
        #   的閉合不變式（底線＋乾粉＝可動用）相容：不足時底線＝全部可動用、乾粉＝0。
        #   另外獨立輸出「短少」與「有正負號的乾粉」，供報告層如實顯示「短少 60,339」，
        #   不再讓負值被夾成 0 後被消費端回退成 snapshot.乾粉執行_0926 的過期正值。
        "dry_powder": round(max(0.0, unrestricted - emergency)),
        "dry_powder_signed": round(unrestricted - floor),
        "cash_shortfall": round(max(0.0, floor - unrestricted)),
        "credit_line_available": None,
        "credit_line_note": "⚠️ 無真值來源：可動用信用額度（未動用質押額度／保單借款空間）尚未建檔 → 壓力測試不得推估",
        "語義": (f"現金 {total:,.0f} 中 {restricted:,.0f} 係指定還債款（同時撐『清償承諾』與『追繳緩衝』，"
                 f"清償卡住則兩邊同時破）；可動用僅 unrestricted_cash {unrestricted:,.0f}；"
                 "撐不撐得住一律看 unrestricted_cash，不得把指定還債款當普通現金。"),
        "source": "sot_targets.cash_layers（派生：cash_total／restricted_cash／cash_floor）",
        "derived_at": today or dt.date.today().isoformat(),
    }


METRIC_VERSION = "2.0.0"          # 2026-09-30 P0-1：口徑版本化起點
METRIC_CHANGED_AT = "2026-09-30"
METRIC_CHANGE_REASON = ("P0-1 真值層單一寫入者：防禦維度／市場情境現況驗證改為派生，"
                        "配置分母排除指定用途款；緊急應變舊金額以當日真值覆蓋")


def metrics_registry(snap: dict, today: str | None = None) -> dict:
    """口徑版本註冊表：度量修正必須可追溯，不得與財務惡化混為一談。

    背景（CIO 2026-09-30）：P0-1 上線後壓力情境由 101.7%→95.9%、留停驗收掉到 B 級，
    屬「度量修正」而非資產變動 → 報表／月報必須標註，否則月報會把系統改版誤讀成財務惡化。
    """
    try:
        import passive_caliber as _pcal
        _sc = _pcal.scenarios(snap)
        _stress = round(_sc["stress"]["coverage"], 1)
        _con = round(_sc["con"]["coverage"], 1)
    except Exception:
        _stress = _con = None
    _ddm = ((snap.get("dual_dimension_metric") or {}).get("防禦維度") or {})
    return {
        "metric_version": METRIC_VERSION,
        "changed_at": METRIC_CHANGED_AT,
        "change_reason": METRIC_CHANGE_REASON,
        "classification": "度量修正（口徑變嚴格，非資產變動）",
        "影響": {
            "壓力情境覆蓋率": {
                "歷史值": 101.7,
                "現行值": _stress,
                "性質": "度量修正",
                "說明": ("P0-1 前為 101.7%（口徑較鬆）；P0-1 後以常態配息×0.8＋常態租金−洲際W空置÷"
                         "當期固定支出重算 → 低於 100% 屬度量口徑揭露，不表示現金流惡化"),
            },
            "防禦維度": {
                "歷史值": 53.8,
                "現行值": _ddm.get("佔比"),
                "性質": "度量修正",
                "說明": "舊 stored 53.8% 無程式寫入者（疑人工值）→ 停用，改派生（分母排除指定用途款）",
            },
            "保守被動覆蓋率": {"現行值": _con, "性質": "未變更"},
        },
        "標註規則": "凡顯示未達標（B 級／<100%）處，一律附「（度量修正 v2.0.0，非資產變動）」；月報需獨立一行「口徑變更影響」",
        "source": "sot_targets.metrics_registry",
        "derived_at": today or dt.date.today().isoformat(),
    }


def _us30y_state_file() -> dict:
    try:
        import json as _json
        _p = Path(__file__).resolve().parent / "us30y_state.json"
        return _json.loads(_p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _trading_days_between(d0: dt.date, d1: dt.date) -> int:
    """d0 → d1 之間的交易日數（不含 d0、含 d1；週六日不計）。

    為什麼（2026-11-23 修）：
      US30Y 原始資料（FRED DGS30）只在交易日更新。原 lag 用日曆日計算 →
      每個週一 lag 必然等於 3（週五值 → 週一），剛好頂到 max_lag_days=3；
      連假更直接 lag≥4 → 誤判 STALE「不得判定解凍」，即使資料本身完全正常。
      改以交易日計算，週末不再吃掉容忍額度。
    """
    if d1 <= d0:
        return 0
    n = 0
    cur = d0
    while cur < d1:
        cur += dt.timedelta(days=1)
        if cur.weekday() < 5:
            n += 1
    return n


def us30y_gate(snap: dict | None = None, state: dict | None = None,
               max_lag_days: int = 3) -> dict:
    """US30Y 讀值有效性閘門（CIO 2026-09-30 P0）：as_of 落後真值日 → UNKNOWN，禁止解凍判定。

    「舊資料觸發投資決策」是本閘門要擋的唯一風險：
    解凍／凍結判定必須同時具備 value + as_of + 連續天數；as_of 缺漏或落後真值日
    超過 max_lag_days（假日容忍）→ status=UNKNOWN、unfreeze_allowed=False。
    """
    snap = snap or {}
    st = state if state is not None else _us30y_state_file()
    try:
        import us30y_monitor as _mon
        _red = float(getattr(_mon, "RED_LINE", 0) or 0) or None
    except Exception:
        _red = None
    if _red is None:
        _red = ((snap.get("thresholds_2026_0915") or {}).get("US30Y紅線")) or None
    from date_integrity import report_base as _report_base  # 報告基準日≠估值日
    ref = _report_base(snap)
    as_of = st.get("last_date")
    value = st.get("last_rate")
    lag = None            # 交易日（判定用；週末不吃容忍額度）
    lag_calendar = None   # 日曆日（顯示／稽核用）
    try:
        _d_ref = dt.date.fromisoformat(ref[:10])
        _d_asof = dt.date.fromisoformat(str(as_of)[:10])
        lag_calendar = (_d_ref - _d_asof).days
        lag = _trading_days_between(_d_asof, _d_ref)
    except Exception:
        lag, lag_calendar = None, None
    # 2026-10-14 W2/RF-2（使用者裁決）：缺值／不可解析／非有限（含 NaN）一律不得回 OK。
    # 原版只靠 unfreeze_allowed=False 擋住解凍，但 status="OK" 會被下游讀成「資料有效」的
    # 綠燈（語意不符、且 value 非數值時 646 行的 float() 會直接拋錯）。此處同時收斂。
    def _num(x):
        try:
            _f = float(x)
        except (TypeError, ValueError):
            return None
        return _f if (_f == _f and _f not in (float("inf"), float("-inf"))) else None

    _vnum = _num(value)
    if as_of in (None, "") or lag is None:
        status, reason = "UNKNOWN", "缺 us30y_as_of（讀值日期）→ 不得判定解凍／凍結"
    elif _vnum is None:
        status, reason = "UNKNOWN", ("缺 us30y 讀值（last_rate 缺漏／不可解析／非有限）"
                                     "→ 不得判定解凍／凍結")
    elif lag > max_lag_days:
        status, reason = "STALE", (f"讀值日 {as_of} 落後真值日 {ref} 達 {lag} 個交易日"
                                   f"（> {max_lag_days}；日曆 {lag_calendar} 天）→ 不得判定解凍")
    else:
        status, reason = "OK", (f"讀值日 {as_of}（落後 {lag} 個交易日／日曆 {lag_calendar} 天，"
                                f"容忍 {max_lag_days} 個交易日）")
    below = (_vnum is not None and _red is not None and _vnum < float(_red))
    # ── v1.2（2026-10-14 使用者裁決 TD-20261015-02）───────────────────────
    # US30Y 由「台股分批 hard veto」改為「宏觀風險警示」：長天期債券新增買單
    # 凍結規則獨立保留（us30y_monitor.RED_LINE），但殖利率不再單獨否決台股。
    # 台股分批的實體條件改由 unfreeze_conditions()（現金／質押 LTV／還本安全閥）
    # 決定。單一切換點＝thresholds.US30Y閘門模式；切回 hard_veto 即回復 v1.1。
    _mode = gate_mode(snap)
    risk_warning = bool(status == "OK" and _vnum is not None
                        and _red is not None and _vnum >= float(_red))
    _base = {
        "status": status,
        "value": value,
        "as_of": as_of,
        "ref_date": ref,
        "lag_days": lag,
        "lag_calendar_days": lag_calendar,
        "max_lag_days": max_lag_days,
        "red_line": _red,
        "streak_days": st.get("streak"),
        "mode_a_streak_days": st.get("mode_a_streak", st.get("streak")),
        "red_line_streak_days": st.get("red_line_streak"),
        "below_red_line": below,
        "risk_warning": risk_warning,
        "mode": _mode,
    }
    # 2026-11-11（CIO 18:30 質疑②／使用者裁決「B」）：advisory 綠燈本身不動語意（v1.2 裁決不推翻），
    #   但必須同時揭露宏觀警語與紅線長期化階段，否則「unfreeze_allowed=true」會被讀成「可以放心進場」。
    #   僅新增欄位，不改變 unfreeze_allowed 的計算路徑。
    try:
        _rp = redline_policy(_base.get("streak_days"))
        _stage = int(_rp.get("stage") or 0)
        _stage_txt = str(_rp.get("應做事項") or "")
    except Exception:                                # 政策不可得 → 不謊報，留空
        _stage, _stage_txt = 0, ""
    _macro_caution = bool(risk_warning)
    _macro_reason = ""
    if _macro_caution:
        _macro_reason = (f"US30Y {value}% ≥ 紅線 {_red}%（模式A streak {_base.get('streak_days')} 日／"
                         f"紅線 streak {_base.get('red_line_streak_days')} 日）"
                         f"｜redline_policy stage {_stage}：{_stage_txt}"
                         "｜本警語不否決台股分批（v1.2 advisory），但綠燈不等於建議進場")
    _base["macro_caution"] = _macro_caution
    _base["macro_caution_reason"] = _macro_reason
    _base["redline_stage"] = _stage
    # 2026-12-09 修復（CIO 18:30 風險⑦）：buy_authorized 只表示「決策權狀態」，
    #   過去沒有任何欄位說明它與「建議進場／下單授權／可用額度」的差別，
    #   在凍結語意下讀到 true 就會被讀成「系統在發買進訊號」。
    #   僅加註語意（不改計算路徑、不改布林值）。
    _base["buy_authorized_語意"] = (
        "決策權狀態（三道閘門全過＋限額模式 ACTIVE_LIMITED）；"
        "true ≠ 建議進場、≠ 下單授權、≠ 可用額度；實際可買金額一律讀 buy_limit_state 上限")
    if _mode == GATE_MODE_HARD_VETO:
        # 回復路徑（v1.1 原語意）：資料有效且低於紅線才許可解凍。
        return {**_base,
                "unfreeze_allowed": bool(status == "OK" and below),
                "unfreeze_conditions": None,
                "reason": reason,
                "source": ("sot_targets.us30y_gate（hard_veto 回復模式；"
                           "us30y_state.json + us30y_monitor.RED_LINE）")}
    try:
        _cond = unfreeze_conditions(snap, st)
    except Exception as _e:                      # 缺真值 → fail-closed，不得回可解凍
        _cond = {"conditions": [], "all_passed": False, "未達": [f"條件無法計算（{type(_e).__name__}）"],
                 "source": "sot_targets.unfreeze_conditions"}
    _cond_ok = bool(status == "OK" and _cond.get("all_passed"))
    # 2026-12-01 修復（P0）：解凍／買進授權還必須過人工凍結層。
    #   LTV 合格 ≠ 投資解凍 ≠ 買進授權；缺 manual_freeze_state 一律 fail-closed。
    try:
        _inv = investment_gate(snap)
    except Exception as _e2:
        _inv = {"買進授權": False,
                "不可買原因": [f"investment_gate 無法計算（{type(_e2).__name__}）→ fail-closed"],
                "freeze_leg": {"frozen": True, "理由": "fail-closed"},
                "ltv_leg": {}, "cash_leg": {}, "valve_leg": {}}
    _allowed = bool(_cond_ok and _inv.get("買進授權"))
    # 2026-11-23 修（可讀性）：原輸出「解凍判定＝未達：質押 LTV 階段＝綠_正常（<45%）」
    #   會被讀成「LTV 階段是綠_正常」，實際是「未達的條件名稱叫『…＝綠_正常』」。
    #   改為在未達條件後附上〔現值 vs 門檻〕，讓「為什麼未達」自明。
    _defs = {c.get("名稱"): c for c in (_cond.get("conditions") or [])}
    _miss_txt = []
    for _n in (_cond.get("未達") or []):
        _c = _defs.get(_n) or {}
        _cv, _cl = _c.get("現值"), _c.get("門檻")
        if _cv not in (None, "") and _cl not in (None, ""):
            _miss_txt.append(f"{_n}［現值 {_cv} vs 門檻 {_cl}］")
        else:
            _miss_txt.append(str(_n))
    _why = ("資料無效（%s）" % status) if status != "OK" else (
        "條件全數成立" if _cond.get("all_passed") else "未達：" + "、".join(_miss_txt))
    return {**_base,
            "unfreeze_allowed": _allowed,
            "條件閘門通過": _cond_ok,
            "buy_authorized": bool(_inv.get("買進授權")),
            "manual_freeze": _inv.get("freeze_leg"),
            "investment_gate": {"ltv_leg": _inv.get("ltv_leg"), "freeze_leg": _inv.get("freeze_leg"),
                                "cash_leg": _inv.get("cash_leg"), "valve_leg": _inv.get("valve_leg"),
                                "不可買原因": _inv.get("不可買原因"),
                                "語意": "LTV 合格 ≠ 投資解凍 ≠ 買進授權（2026-12-01 三道分離）"},
            "unfreeze_conditions": _cond,
            "reason": (f"{reason}｜US30Y 為宏觀風險警示（"
                       f"{'已觸發，長債新增凍結生效' if risk_warning else '未觸發'}），"
                       f"不單獨否決台股分批；條件閘門＝{_why}；"
                       f"買進授權＝{'✅' if _inv.get('買進授權') else '❌ ' + '；'.join(_inv.get('不可買原因') or [])}"),
            "source": ("sot_targets.us30y_gate（advisory 模式 v1.2：US30Y 警示＋"
                       "unfreeze_conditions 複合條件；thresholds.US30Y閘門模式 可切回 hard_veto）")}


# ═══════════════════════════════════════════════════════════════════════
# v1.2（2026-10-14 使用者裁決 TD-20261015-02；限程式修訂）
# US30Y 由台股分批 hard veto → 宏觀風險警示；台股分批改由三條實體條件決定：
#   ①現金（可動用 ≥ 自由現金門檻；指定用途款永久排除；只認列已實際入帳盈餘）
#   ②質押 LTV（同契約未償本金 ÷ 同契約擔保品最新淨值；≤ 政策停止線 53%）
#   ③還本安全閥（還本方式未證實 → 保留風險標示；R1／R2 情境月盈餘轉負 → 暫停新增分批）
# 全部動態讀真值、無寫死常數；缺真值一律 fail-closed（不得回可解凍）。
# ═══════════════════════════════════════════════════════════════════════
GATE_MODE_KEY = "US30Y閘門模式"
GATE_MODE_ADVISORY = "advisory"
GATE_MODE_HARD_VETO = "hard_veto"


def gate_mode(snap: dict | None = None) -> str:
    """US30Y 閘門模式（單一切換點；預設 v1.2 advisory）。

    thresholds_2026_0915.US30Y閘門模式 = "advisory"（v1.2，US30Y 僅警示）
                                        = "hard_veto"（回復 v1.1 原行為，零殘留）
    未設定／值異常 → 一律 advisory（本裁決已核准 v1.2 為現行規則）。
    """
    m = str(((snap or {}).get(SOT_KEY) or {}).get(GATE_MODE_KEY) or "").strip()
    return GATE_MODE_HARD_VETO if m == GATE_MODE_HARD_VETO else GATE_MODE_ADVISORY


LTV_STAGE_ORDER = ("綠_正常", "警戒", "一階", "二階", "三階", "斷路")


def classify_ltv_stage(ltv_pct: float, grades: dict | None) -> tuple[str, str]:
    """LTV 階段分類（單一來源＝thresholds.ltv分級_pct.階段_20261116，禁硬編碼門檻）。

    2026-11-18 修復：原閘門只比「≤ 黃上限(53%)」，把 45–53% 的「警戒＝不加碼」誤判為
    可加碼綠燈。階段表缺漏時回 ("未知", ...) —— 呼叫端必須 fail-closed，不得視為綠燈。

    回 (階段, 該階段動作說明)。
    """
    seg_table = (grades or {}).get("階段_20261116") or {}
    if not isinstance(seg_table, dict) or not seg_table:
        return "未知", "缺 thresholds.ltv分級_pct.階段_20261116 → fail-closed（不得判定可加碼）"
    try:
        v = float(ltv_pct)
    except (TypeError, ValueError):
        return "未知", "LTV 不可解析 → fail-closed"
    for name in LTV_STAGE_ORDER:
        seg = seg_table.get(name)
        if not isinstance(seg, dict):
            continue
        lo, hi = seg.get("下限"), seg.get("上限")
        if isinstance(lo, (int, float)) and v < float(lo):
            continue
        if isinstance(hi, (int, float)) and v >= float(hi):
            continue
        return name, str(seg.get("動作") or "")
    return "未知", "LTV 未落入任何已定義階段 → fail-closed"


def pledge_ltv_detail(snap: dict) -> dict:
    """質押 LTV（市值口徑，明細版）— v1.2 條文第 2 條。

    分子＝**同一質押契約未償本金**（snapshot.fund_pledge_loan，動態真值）
    分母＝**同一契約擔保品最新淨值合計**（snapshot.fund_breakdown_cathay 逐檔加總，動態真值）
    ── 不得用「核定本金口徑」或申購成本；不得寫死任何金額。
    判定單位＝單池（thresholds.ltv分級_pct：各池分別判定，不加總平均）
    限值＝thresholds.ltv分級_pct.黃上限（現 53）＝**本系統內部投資停止線**，
          **不得對外稱銀行追繳線**；銀行追繳線另以 ltv分級_pct.追繳（現 70）為暫定壓力參考（待書面）。
    """
    loan = (snap or {}).get("fund_pledge_loan")
    rows = (snap or {}).get("fund_breakdown_cathay")
    if not isinstance(loan, (int, float)) or isinstance(loan, bool):
        raise KeyError("snapshot 缺 fund_pledge_loan（質押未償本金）→ 拒絕計算 LTV")
    if not isinstance(rows, dict) or not rows:
        raise KeyError("snapshot 缺 fund_breakdown_cathay（同契約擔保品淨值）→ 拒絕計算 LTV")
    pool = 0.0
    for _v in rows.values():
        if isinstance(_v, (int, float)) and not isinstance(_v, bool):
            pool += float(_v)
    if pool <= 0:
        raise KeyError("擔保品淨值合計 ≤ 0 → 拒絕計算 LTV")
    grades = ((snap or {}).get(SOT_KEY) or {}).get("ltv分級_pct") or {}
    line = grades.get("黃上限")
    chase = grades.get("追繳")
    if not isinstance(line, (int, float)) or isinstance(line, bool):
        raise KeyError("snapshot 缺 thresholds.ltv分級_pct.黃上限（政策停止線）→ 拒絕判斷")
    _snap = snap or {}
    ltv_self = float(loan) / pool * 100.0
    # ── 2026-11-18 修復（CIO 質疑②③）：LTV 雙源對齊＋階段判定 ──────────────
    # 病灶①：閘門只驗「≤ 黃上限 53%」，但 11/16 六段分級把 45–53% 定為「警戒＝不加碼」
    #        → 50.39% 每天都輸出「可加碼」綠燈（兩套判準並存）。
    # 病灶②：系統自算 50.22% 與銀行 App 截圖 50.39% 雙源並存，閘門讀自算值（落後）。
    # 修法：App 截圖為 authoritative（截圖＝真值），且一律取兩者較保守（較高）值；
    #       階段由 thresholds.ltv分級_pct.階段_20261116 分類；缺表 → 未知 → 不可加碼。
    _now = _snap.get("ltv_stage_now") or {}
    _app_ltv, _app_date = None, None
    if isinstance(_now, dict):
        try:
            _v = float(_now.get("LTV_pct"))
            if 0 < _v < 100:
                _app_ltv = _v
        except (TypeError, ValueError):
            _app_ltv = None
        _app_date = str(_now.get("判定日") or "") or None
    _app_fresh = False
    _app_age = None            # 2026-12-08 裁決 C：截圖年齡要能揭露（不只 fresh/stale 二元）
    if _app_ltv is not None and _app_date:
        try:
            _app_age = (dt.date.today() - dt.date.fromisoformat(_app_date)).days
            _app_fresh = 0 <= _app_age <= 7
        except ValueError:
            _app_fresh = False
    # ── 2026-12-08 修復（P1，使用者裁決）：保守取值優先於新鮮度 ───────────────
    # 病灶：原本 max 只在「App 值新鮮（≤7 天）」時才納入 → 截圖一過期，較高的
    #       authoritative 值被丟掉，退回較低的自算值（實例：App 51.13 / 自算 50.87，
    #       12/08 距 11/30 已 8 天 → 輸出 50.87），風控判定反而放寬 0.26pp。
    # 修法：App 值只要 ≥ 自算一律採用（截圖＝authoritative，且取較保守者）；
    #       新鮮度只影響「是否需要補新截圖」的揭露標記，不得影響保守取值。
    #       自算與 App 原始值分欄保留（LTV_self_pct／LTV_app_pct／LTV_app_date）。
    _app_use = (_app_ltv if (_app_ltv is not None and (_app_fresh or _app_ltv >= ltv_self))
                else None)
    ltv = max(_ for _ in (ltv_self, _app_use) if _ is not None)
    _stage, _stage_action = classify_ltv_stage(ltv, grades)
    _green_cap = ((grades.get("階段_20261116") or {}).get("綠_正常") or {}).get("上限")
    return {
        "借款": float(loan),
        "擔保品市值": pool,
        "LTV_pct": round(ltv, 2),
        "LTV_self_pct": round(ltv_self, 2),
        "LTV_app_pct": round(_app_ltv, 2) if _app_ltv is not None else None,
        "LTV_app_date": _app_date,
        "LTV_app_fresh": _app_fresh,
        # 2026-12-08 修復（P1）：過期但仍被採用的 App 值必須看得見，不得靜默
        "LTV_app_stale": bool(_app_ltv is not None and not _app_fresh),
        # ── 2026-12-08 裁決 C（使用者）：自算為主，截圖僅作保守校正 ──────────────
        # 提醒門檻（不是每天亮）：①完全沒有截圖 ②截圖超過 30 天 ③自算與截圖差 >0.5pp
        # ——三者任一成立才需補截圖；其餘情況僅保留 age／gap 數字供查，不中斷閱讀。
        "LTV_app_age_days": _app_age,
        "LTV_app_gap_pp": round(abs(ltv - ltv_self), 2),
        # ── 2026-12-08 裁決 C-2（使用者）：維持率必須同時標示「系統自算」與「銀行通知」──────
        # 兩者互為 LTV 倒數，但**分母不同源**：自算用當日逐檔淨值、銀行用其估值日＋計息口徑
        # → 數值必然有小差（例：自算 196.56% vs 銀行通知 195%）。不得只顯示其中一個，
        #    也不得以其中一個覆蓋另一個（使用者明示）。
        "維持率_自算_pct": round(pool / float(loan) * 100.0, 2),
        "維持率_App_pct": (round(10000.0 / _app_ltv, 2) if _app_ltv else None),
        "維持率_銀行通知_pct": (_now.get("維持率_pct") if isinstance(_now, dict) else None),
        "維持率_差異_pp": (round(10000.0 / _app_ltv - pool / float(loan) * 100.0, 2)
                          if _app_ltv else None),
        "需補截圖提醒": bool(_app_ltv is None or _app_age is None
                            or abs(ltv - ltv_self) > 0.5 or _app_age > 30),
        "LTV_來源": ("bank_app(stale)" if (_app_use is not None and not _app_fresh)
                     else ("bank_app" if (_app_fresh and _app_ltv is not None and _app_ltv >= ltv_self)
                           else "self_calc")),
        "階段": _stage,
        "階段動作": _stage_action,
        "綠上限_pct": float(_green_cap) if isinstance(_green_cap, (int, float)) else None,
        "加碼許可": bool(_stage == "綠_正常"),
        "政策停止線_pct": float(line),
        "追繳參考_pct": float(chase) if isinstance(chase, (int, float)) and not isinstance(chase, bool) else None,
        "距停止線_pct": round(float(line) - ltv, 2),
        # 池值還可跌多少才會觸線（%）；正數＝還有空間
        "池值可跌_pct": round((float(loan) / (float(line) / 100.0) / pool - 1) * 100.0, 2),
        "通過": bool(ltv <= float(line)),
        "觸追繳": bool(isinstance(chase, (int, float)) and ltv >= float(chase)),
        "語意": ("內部投資停止線（= thresholds.ltv分級_pct.黃上限），"
                 "**非銀行追繳線**；銀行追繳線以追繳參考值暫作壓力測試（待銀行書面）"),
        "source": ("sot_targets.pledge_ltv（fund_pledge_loan ÷ fund_breakdown_cathay；"
                   "thresholds.ltv分級_pct；v1.2 TD-20261015-02）"),
    }


def _pledge_terms_verified(snap: dict) -> bool:
    """U1（質押月付／扣款日／還本方式）是否已有真值；預設 False＝未證實。

    只有 snapshot.cathay_pledge_0911 明確載入「還本方式」或數字型「月付」才視為已證實；
    未載入 → 未證實（保留風險標示，不得宣告貸款安全）。
    """
    p = ((snap or {}).get("cathay_pledge_0911") or {})
    for k in ("還本方式", "月付", "月付金額", "契約條款_已核實"):
        v = p.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return True
        if isinstance(v, str) and v.strip() and not any(
                _t in v for _t in ("未知", "待", "未核實", "未取得")):
            return True
    return False


def repayment_valve(snap: dict) -> dict:
    """還本安全閥（v1.2 條文第 4 條；2026-10-14 裁決硬性要求）。

    規則：還本方式未取得書面證實前，**必須保留「還本方式未知」風險標示**；
         若既有 R1／R2 壓力情境出現月盈餘轉負，即**暫停新增分批**；
         不得因暫定「只繳息」情境通過而宣告貸款安全。
    情境（全為暫定假設，待 U1 書面替換）：
         R1 到期一次還本 bullet（12／24／36 個月）→ 月提存＝借款÷期數（能否累積出本金）
         R2 本金分期攤還（5／10／20／30 年）      → 月付＝本金攤還＋當期利息
         R3 到期續約（暫定基準）                  → 月付＝利息
    月盈餘＝sot_monthly_income − sot_monthly_expense（單一入口，缺值即 raise）。
    """
    loan = (snap or {}).get("fund_pledge_loan")
    rate = (snap or {}).get("fund_pledge_rate")
    if not isinstance(loan, (int, float)) or isinstance(loan, bool):
        raise KeyError("snapshot 缺 fund_pledge_loan → 拒絕計算還本情境")
    if not isinstance(rate, (int, float)) or isinstance(rate, bool):
        raise KeyError("snapshot 缺 fund_pledge_rate → 拒絕計算還本情境")
    loan, rate = float(loan), float(rate)
    surplus = sot_monthly_income(snap) - sot_monthly_expense(snap)
    interest = loan * rate / 12.0
    scenarios = []
    for _m in (12, 24, 36):
        _pay = loan / _m
        scenarios.append({"代號": f"R1 bullet {_m} 個月", "月付": round(_pay),
                          "月盈餘": round(surplus - _pay), "轉負": (surplus - _pay) < 0,
                          "類型": "到期一次還本（月提存）"})
    for _y in (5, 10, 20, 30):
        _pay = loan / (_y * 12) + interest
        scenarios.append({"代號": f"R2 攤還 {_y} 年", "月付": round(_pay),
                          "月盈餘": round(surplus - _pay), "轉負": (surplus - _pay) < 0,
                          "類型": "本金分期攤還"})
    scenarios.append({"代號": "R3 到期續約（暫定基準）", "月付": round(interest),
                      "月盈餘": round(surplus - interest), "轉負": False, "類型": "只繳息"})
    verified = _pledge_terms_verified(snap)
    # 判定用情境：未證實＝保守（任一 R1／R2 情境轉負即暫停）；已證實＝只認實際條款
    applied, applied_note = None, ""
    if verified:
        _p = (snap or {}).get("cathay_pledge_0911") or {}
        _mp = _p.get("月付") or _p.get("月付金額")
        _tp = str(_p.get("還本方式") or "")
        # 2026-10-28（使用者確認「到期日一年」）：**到期一次還本（bullet）必須優先於「只繳息」判定**。
        #   實踩風險：還本方式若寫成「只繳息、到期一次還本」，舊版會命中下面的「繳息」分支
        #   → applied＝只繳息 → 月盈餘不轉負 → 閥門轉綠，等於用「每月只付利息」掩蓋
        #   「12 個月後要一次拿出 590 萬」的本金風險。載明 bullet 時，判定情境一律用 R1 月提存。
        _bullet = any(t in _tp for t in ("到期一次還本", "到期還本", "一次清償", "bullet", "到期清償"))
        if _bullet:
            _n = None
            _m = re.search(r"(\d+)\s*個月", _tp) or re.search(r"(\d+)\s*個?月\s*到期", _tp)
            if _m:
                _n = int(_m.group(1))
            else:
                _y = re.search(r"(\d+)\s*年", _tp)
                if _y:
                    _n = int(_y.group(1)) * 12
            if _n is None:
                _dd = str(_p.get("到期日") or "")
                _md = re.search(r"(\d{4})[-/](\d{2})[-/](\d{2})", _dd)
                if _md:
                    from datetime import date as _d
                    try:
                        _due = _d(int(_md.group(1)), int(_md.group(2)), int(_md.group(3)))
                        _start = _d(2026, 9, 29)   # 撥款日（pledge_disbursement_20260929）
                        _n = max(1, round((_due - _start).days / 30.44))
                    except ValueError:
                        _n = None
            if _n:
                _pay = loan / _n
                applied = {"代號": f"U1 實際條款（到期一次還本 {_n} 個月，月提存）",
                           "月付": round(_pay), "月盈餘": round(surplus - _pay),
                           "轉負": (surplus - _pay) < 0,
                           "類型": f"{_tp}｜到期一次還本：需在 {_n} 個月內累積 {round(loan):,}"}
        if applied is None and isinstance(_mp, (int, float)) and not isinstance(_mp, bool) and _mp > 0:
            applied = {"代號": "U1 實際條款（月付）", "月付": round(float(_mp)),
                       "月盈餘": round(surplus - float(_mp)),
                       "轉負": (surplus - float(_mp)) < 0, "類型": _tp or "依銀行書面"}
        elif applied is None and ("只繳息" in _tp or "繳息" in _tp or "利息" in _tp or "循環" in _tp or "續約" in _tp):
            applied = {"代號": "U1 實際條款（只繳息／續約）", "月付": round(interest),
                       "月盈餘": round(surplus - interest),
                       "轉負": (surplus - interest) < 0, "類型": _tp}
        elif applied is None:
            _m = re.search(r"(\d+)\s*年", _tp)
            if _m:
                _y = int(_m.group(1))
                _pay = loan / (_y * 12) + interest
                applied = {"代號": f"U1 實際條款（攤還 {_y} 年）", "月付": round(_pay),
                           "月盈餘": round(surplus - _pay), "轉負": (surplus - _pay) < 0,
                           "類型": _tp}
        if applied is None:
            applied_note = "已載入 U1 欄位但無法解析還本方式 → 保守處置（比照未證實）"
        else:
            scenarios.append({**applied, "類型": applied["類型"]})
    if verified and applied is not None:
        negative = [applied["代號"]] if applied["轉負"] else []
    else:
        negative = [s["代號"] for s in scenarios if s["轉負"]]
    return {
        "已證實": verified,
        "月盈餘": round(surplus),
        "月息": round(interest),
        "情境": scenarios,
        "轉負情境": negative,
        "暫停新增分批": bool(negative),
        "判定用情境": (applied or {"代號": "（未證實）R1／R2 全情境保守判定"}),
        "風險標示": ("" if (verified and applied is not None) else
                     (applied_note + "；" if applied_note else "") +
                     "還本方式未證實（U1 待銀行書面）：R1/R2 情境顯示月盈餘轉負 → 暫停新增分批；"
                     "不得以暫定『只繳息』情境宣告貸款安全"),
        "資金來源限制": "分批資金只認列**已實際入帳**的新增盈餘；預估盈餘不得當成現金",
        "source": ("sot_targets.repayment_valve（fund_pledge_loan／fund_pledge_rate／"
                   "sot_monthly_income／sot_monthly_expense；v1.2 TD-20261015-02 暫定假設）"),
    }


def unfreeze_conditions(snap: dict, state: dict | None = None) -> dict:
    """v1.2 台股分批解凍條件（複合；US30Y 不列入否決）。

    v1.1 的解凍閘門第 1 條原為「US30Y 連續 2 交易日 <5.30%」＝單一絕對殖利率否決；
    v1.2 依 2026-10-14 裁決改為風險警示，改由下列實體條件共同決定：
        ①現金：可動用 ≥ sabbatical_gate_twd.自由現金_twd（1,000,000）；指定用途款恆排除
        ②質押 LTV ≤ 政策停止線（ltv分級_pct.黃上限 53%）且未觸追繳
        ③還本安全閥：無「月盈餘轉負」情境（暫停新增分批＝False）
    其餘 v1.1 交易參數（標的／單筆 50,000／每週 ≤2 筆 ≤100,000／單日 −3% 暫停／
    13%／15%）**不在本函式內變更**，維持原樣。
    """
    cash = allowable_cash(snap)
    cash_line = float(gate_thresholds(snap)["自由現金_twd"])
    ltv = pledge_ltv_detail(snap)
    valve = repayment_valve(snap)
    # 2026-11-24 裁決（使用者 Telegram「LTV 回 50% 即可」）：解凍／恢復部署的 LTV 上限
    # 改讀 thresholds.ltv分級_pct.解凍上限（缺鍵→回退綠上限 45，維持 fail-closed）。
    _bands = ((snap or {}).get(SOT_KEY) or {}).get("ltv分級_pct") or {}
    _cap_raw = _bands.get("解凍上限")
    _unfreeze_cap = float(_cap_raw) if isinstance(_cap_raw, (int, float)) and not isinstance(_cap_raw, bool) else ltv.get("綠上限_pct")
    # 2026-11-24 第二道裁決（使用者「質押解凍門檻取消」）：ltv條件啟用=False 時，
    #   「LTV 是否達到解凍上限」不再參與判斷；仍保留兩道硬否決 —— 觸追繳、逾 53% 政策停止線。
    _ltv_gate_on = _bands.get("ltv條件啟用")
    _ltv_gate_on = True if _ltv_gate_on is None else bool(_ltv_gate_on)
    try:
        _ltv_now = float(ltv["LTV_pct"])
        _stop = float(ltv["政策停止線_pct"])
        if ltv["觸追繳"] or _ltv_now > _stop:
            _unfreeze_ok = False
        elif _ltv_gate_on:
            _unfreeze_ok = bool(_unfreeze_cap is not None and _ltv_now <= float(_unfreeze_cap))
        else:
            _unfreeze_ok = True
    except (TypeError, ValueError, KeyError):
        _unfreeze_ok = False
    conds = [
        {"名稱": "現金 ≥ 自由現金門檻", "通過": bool(cash >= cash_line),
         "現值": round(cash), "門檻": cash_line,
         "註記": "可動用＝cash_layers.unrestricted_cash；指定用途款 900,000 永久排除；"
                 "分批資金只認列已實際入帳盈餘",
         "來源": "sot_targets.allowable_cash ＋ sabbatical_gate_twd.自由現金_twd"},
        {"名稱": ((f"質押 LTV ≤ 解凍上限 {_unfreeze_cap:.0f}%"
                   if _unfreeze_cap is not None
                   else "質押 LTV ≤ 解凍上限（缺 thresholds → fail-closed）")
                  if _ltv_gate_on else
                  "質押 LTV（門檻已取消：僅 53% 停止線與追繳否決）"),
         # 2026-11-18：原判準 ltv <= 黃上限(53%) 與 11/16 六段分級衝突，改由階段判定。
         # 2026-11-24：使用者裁決「LTV 回 50% 即可」→ 解凍門檻自階段＝綠_正常(<45%)
         #   改為 LTV ≤ thresholds.ltv分級_pct.解凍上限（現 50）。綠_正常/警戒標籤與
         #   六段分級不動，53% 仍為內部停止線；僅「解凍／恢復部署」這一條放寬到 50%。
         "通過": bool(_unfreeze_ok),
         "現值": ltv["LTV_pct"],
         "門檻": ((float(_unfreeze_cap) if _unfreeze_cap is not None
                   else float(ltv["政策停止線_pct"])) if _ltv_gate_on
                  else float(ltv["政策停止線_pct"])),
         "階段": ltv.get("階段"), "階段動作": ltv.get("階段動作"),
         "LTV_自算": ltv.get("LTV_self_pct"), "LTV_App": ltv.get("LTV_app_pct"),
         "註記": ((f"{ltv['語意']}｜2026-11-24 裁決：解凍／恢復部署門檻＝LTV ≤{_unfreeze_cap:.0f}%"
                   f"（原階段＝綠_正常 <{ltv.get('綠上限_pct')}%）；六段分級與 53% 內部停止線不變，"
                   f"綠_正常階段仍可依原規則逐批（須逐批下令）。現階段＝{ltv.get('階段')}：{ltv.get('階段動作')}")
                  if _ltv_gate_on else
                  (f"{ltv['語意']}｜2026-11-24 裁決：質押解凍門檻取消 → 不再因 LTV 未達標而禁止加碼／買進。"
                   f"保留兩道硬否決：①觸追繳（{ltv.get('追繳_pct')}%）②逾政策停止線 "
                   f"{ltv['政策停止線_pct']:.0f}%（內部上限，非銀行線）。現階段＝{ltv.get('階段')}："
                   f"{ltv.get('階段動作')}（階段標籤僅供顯示，不再作為解凍條件）")),
         "來源": ltv["source"]},
        {"名稱": "還本安全閥（無月盈餘轉負情境）", "通過": (not valve["暫停新增分批"]),
         "現值": ("；".join(valve["轉負情境"]) if valve["轉負情境"] else "無"),
         "門檻": "0 個轉負情境",
         "註記": (valve["風險標示"] or "還本方式已證實且無轉負情境") + "｜" + valve["資金來源限制"],
         "來源": valve["source"]},
    ]
    unmet = [c["名稱"] for c in conds if not c["通過"]]
    return {
        "conditions": conds,
        "all_passed": not unmet,
        "未達": unmet,
        "US30Y角色": "宏觀風險警示（不否決台股分批）",
        # 2026-11-02（CIO 18:30 審查質疑③／使用者指示修復）：拆開「加碼」與「減碼」閘門。
        # 原本 11/01 劇本寫「解凍後才分批減碼美股」→ 與解凍條件「美元曝險<65%」形成死結
        # （減碼才能降曝險，降曝險才能解凍，解凍才准減碼）。本函式只閘「加碼／新增」，
        # 風險收斂（減碼、停損、還債、降低槓桿）恆可執行，不需也不得要求解凍。
        "減碼角色": "不受本函式限制（風險收斂恆可執行；本函式僅閘加碼／新增部位）",
        "pledge_ltv": ltv,
        "repayment_valve": valve,
        "source": "sot_targets.unfreeze_conditions（v1.2 TD-20261015-02；2026-10-14 裁決）",
    }


# ══════════════════════════════════════════════════════════════════════════
# 2026-12-01 修復（使用者核准 P0｜範圍 A）：三道閘門分離
#   LTV 合格 ≠ 投資解凍 ≠ 買進授權
# 病根：`pledge_ltv_detail.加碼許可` 用「階段==綠_正常」判定，而 `unfreeze_conditions`
#   依 2026-11-24 裁決已取消 LTV 條件 → 同一份報告同時輸出「警戒：不加碼」與
#   「unfreeze_allowed=true」；rotation_engine 各自拼判定，實際產出 224,000 買進建議。
# 修法：新增唯一判定入口，所有消費端（rotation_engine／us30y_gate／報告）只讀這裡。
# ══════════════════════════════════════════════════════════════════════════
MANUAL_FREEZE_KEY = "manual_freeze_state"


def manual_freeze_state(snap: dict) -> dict:
    """人工凍結／解凍狀態機（唯讀）。

    規則（使用者 2026-12-01 核准）：
      1. 人工下令凍結必須持續有效，不因 LTV 回落自動解除。
      2. 只有取得明確人工解凍授權才可解除，且須留存授權人／時間／理由。
      3. 解凍後仍須通過 LTV 與現金閘門，才算取得買進授權。
    缺鍵或結構不合法 → fail-closed（一律視為凍結），不得預設為可買。
    """
    st = (snap or {}).get(MANUAL_FREEZE_KEY)
    if not isinstance(st, dict) or "frozen" not in st:
        return {"frozen": True, "下令人": None, "下令時間": None,
                "原因": "缺 manual_freeze_state → fail-closed（視為人工凍結）",
                "解凍授權": None, "來源": "sot_targets.manual_freeze_state(fail-closed)"}
    return st


def set_manual_freeze(snap: dict, by: str, reason: str, at: str | None = None) -> dict:
    """產生「人工凍結」新狀態（純函式，不寫檔；由呼叫端落地）。"""
    if not str(by or "").strip() or not str(reason or "").strip():
        raise ValueError("人工凍結必須記錄下令人與理由")
    return {"frozen": True, "下令人": str(by).strip(), "下令時間": at or dt.date.today().isoformat(),
            "原因": str(reason).strip(), "解凍授權": None,
            "來源": "sot_targets.set_manual_freeze"}


def clear_manual_freeze(snap: dict, by: str, reason: str, at: str | None = None,
                        ruling_id: str | None = None, policy: str | None = None) -> dict:
    """產生「人工解凍」新狀態（純函式）。必須有明確授權人、理由與裁決依據，否則拒絕。

    2026-12-07 修復（契約不一致）：investment_gate 自 2026-12-03 裁決 A 起要求解凍授權必須含
    「裁決編號」或「政策選擇」，但本 helper 只寫授權人／授權時間／理由 → 用它產生的紀錄
    100% 過不了 gate（fail-closed），helper 與守門員契約不一致。現在本函式同樣要求裁決依據，
    讓兩邊一致：缺裁決依據即拒絕產生（不會再產生「看似合規、實際過不了」的解凍紀錄）。
    """
    if not str(by or "").strip() or not str(reason or "").strip():
        raise ValueError("人工解凍必須有明確授權人與理由（不得由系統自行解除）")
    if not str(ruling_id or "").strip() and not str(policy or "").strip():
        raise ValueError("人工解凍必須載明裁決編號或政策選擇（與 investment_gate 契約一致，fail-closed）")
    _cur = manual_freeze_state(snap)
    _auth = {"授權人": str(by).strip(),
             "授權時間": at or dt.date.today().isoformat(),
             "理由": str(reason).strip()}
    if str(ruling_id or "").strip():
        _auth["裁決編號"] = str(ruling_id).strip()
    if str(policy or "").strip():
        _auth["政策選擇"] = str(policy).strip()
    return {"frozen": False, "下令人": _cur.get("下令人"), "下令時間": _cur.get("下令時間"),
            "原因": _cur.get("原因"), "解凍授權": _auth,
            "來源": "sot_targets.clear_manual_freeze"}


def ltv_hard_gate(snap: dict) -> dict:
    """第一道閘門：LTV 風險判斷（依 2026-11-24 裁決：LTV 僅作硬否決）。

    < 政策停止線(53%)：不構成 LTV 硬性否決
    ≥ 政策停止線(53%)：停止加碼
    ≥ 追繳參考(70%)：進入減碼處置
    """
    ltv = pledge_ltv_detail(snap)
    v = float(ltv["LTV_pct"])
    stop = float(ltv["政策停止線_pct"])
    chase = ltv.get("追繳參考_pct")
    if chase is not None and v >= float(chase):
        return {"passed": False, "級別": "追繳", "動作": "減碼處置",
                "LTV": v, "門檻": float(chase), "停止線": stop,
                "階段": ltv.get("階段"), "理由": f"LTV {v:.2f}% ≥ 追繳參考 {float(chase):.0f}% → 減碼處置"}
    if v >= stop:
        return {"passed": False, "級別": "停止線", "動作": "停止加碼",
                "LTV": v, "門檻": stop, "停止線": stop,
                "階段": ltv.get("階段"), "理由": f"LTV {v:.2f}% ≥ 政策停止線 {stop:.0f}% → 停止加碼"}
    return {"passed": True, "級別": "未達停止線", "動作": "不構成 LTV 硬性否決",
            "LTV": v, "門檻": stop, "停止線": stop, "階段": ltv.get("階段"),
            "理由": f"LTV {v:.2f}% < 政策停止線 {stop:.0f}% → 不構成硬性否決（僅通過第一道）"}


def investment_gate(snap: dict) -> dict:
    """買進授權的唯一判定入口（三道分離，全部通過才算授權）。

    ① LTV 硬否決（53% 停加碼／70% 減碼）
    ② 人工凍結狀態（不因 LTV 回落自動解除；須明確人工解凍授權）
    ③ 其他投資風險條件（現金門檻、還本安全閥）
    """
    ltv_leg = ltv_hard_gate(snap)
    mf = manual_freeze_state(snap)
    cash = allowable_cash(snap)
    need = float(gate_thresholds(snap)["自由現金_twd"])
    valve = repayment_valve(snap)
    cash_leg = {"passed": bool(cash >= need), "現值": round(cash), "門檻": need,
                "理由": (f"可動用現金 {cash:,.0f} ≥ 門檻 {need:,.0f}" if cash >= need
                         else f"可動用現金 {cash:,.0f} < 門檻 {need:,.0f}")}
    valve_leg = {"passed": (not valve["暫停新增分批"]),
                 "理由": ("無月盈餘轉負情境" if not valve["暫停新增分批"] else "存在月盈餘轉負情境")}
    # 解凍證據檢查（2026-12-03 裁決 A）：frozen=false 不得自動等於已解凍。
    # 曾下令凍結者必須留下解凍授權紀錄（授權人＋授權時間＋裁決編號／政策選擇），
    # 否則 fail-closed —— 系統不得自行創造交易授權。
    _uf = mf.get("解凍授權")
    _uf_ok = bool(isinstance(_uf, dict) and _uf.get("授權人") and _uf.get("授權時間")
                  and (_uf.get("裁決編號") or _uf.get("政策選擇")))
    _was_frozen = bool(mf.get("下令時間")) or bool(mf.get("frozen"))
    _need_uf = _was_frozen and not bool(mf.get("frozen"))
    freeze_leg = {"frozen": bool(mf.get("frozen")), "下令人": mf.get("下令人"),
                  "下令時間": mf.get("下令時間"), "原因": mf.get("原因"),
                  "解凍授權": mf.get("解凍授權"),
                  "解凍證據齊備": (not _need_uf) or _uf_ok,
                  "passed": (not bool(mf.get("frozen"))) and ((not _need_uf) or _uf_ok),
                  "理由": ("人工凍結生效中（" + str(mf.get("下令時間") or "日期未載") + "／"
                           + str(mf.get("下令人") or "未載") + "）→ 須明確人工解凍授權"
                           if mf.get("frozen") else
                           ("已解凍且解凍授權紀錄齊備" if ((not _need_uf) or _uf_ok) else
                            "已解凍但缺解凍授權紀錄（授權人／授權時間／裁決編號）→ fail-closed"))}
    reasons = []
    if not ltv_leg["passed"]:
        reasons.append(ltv_leg["理由"])
    if not freeze_leg["passed"]:
        reasons.append(freeze_leg["理由"] + "（LTV 回落不自動解除）")
    if not cash_leg["passed"]:
        reasons.append(cash_leg["理由"])
    if not valve_leg["passed"]:
        reasons.append(valve_leg["理由"])
    # ④ 限額模式狀態（v2-20261201）：SUSPENDED／SUSPENDED_CLEARED 一律不得授權
    bl = buy_limit_state(snap)
    limit_leg = {"passed": (bl["state"] == "ACTIVE_LIMITED"), "state": bl["state"],
                 "理由": bl["理由"], "授權等級": bl["授權等級"],
                 "單筆可下": bl["單筆可下"], "月額度": bl["月額度"],
                 "月累計": bl["月累計"], "批數可下": bl["批數可下"],
                 "單筆政策上限": bl.get("單筆政策上限"),
                 "生效單筆上限": bl.get("生效單筆上限"),
                 "週期": bl.get("週期"), "週剩餘": bl.get("週剩餘"),
                 "週筆數可下": bl.get("週筆數可下"),
                 "限制明細": bl.get("限制明細"),
                 "機會額度": bl["機會額度"]}
    if not limit_leg["passed"]:
        reasons.append(f"限額狀態 {bl['state']}：{bl['理由']}")
    ok = not reasons
    return {
        "買進授權": ok,
        "授權等級": ("limited" if ok else "none"),
        "limit_leg": limit_leg,
        "ltv_leg": ltv_leg,
        "freeze_leg": freeze_leg,
        "cash_leg": cash_leg,
        "valve_leg": valve_leg,
        "advisory": bl.get("advisory"),
        "不可買原因": reasons,
        "語意": "LTV 合格 ≠ 投資解凍 ≠ 買進授權；系統不得因 LTV 低於停止線自行產生買進授權",
        "source": "sot_targets.investment_gate（2026-12-01 修復 P0／三道分離）",
    }


def risk_cushion_fuse_eligibility(snap: dict, want: float | None = None) -> dict:
    """第③層保險絲（提前還質押）的執行前檢查 — 2026-12-09 使用者裁決：

    「先守現金，再還債」；第②層現金安全優先於第③層提前還債；
    不得為觸發保險絲而抽走現金造成現金安全線失守；提前還債非強制動作，
    條件不成立就維持原債務等現金改善。核心原則：不能為降低負債風險而製造流動性風險。

    三項檢查（缺一不可，任一不過即「不可執行」）：
      ① 現金目標優先：還款後現金 ≥ 第②層目標（2,500,000）→ 否則不得抽款
      ② 固定扣款安全：還款後可動用現金 ≥ 現金底線（cash_layers.emergency_cash）
      ③ 質押續約安全：還款後維持率 ≥ 續約安全線（維持率 130%＝LTV 76.9%，取較嚴）
    「可執行金額」＝min(申請金額, 可動用現金 − 底線, 現金 − 目標) 且不得為負。
    """
    rc = (snap or {}).get("risk_cushion_plan") or {}
    l3 = rc.get("第3層_保險絲") or {}
    l2 = rc.get("第2層_現金目標") or {}
    _want = float(want if want is not None else (l3.get("清償金額") or 1_000_000))
    cash = float((snap or {}).get("cash_total") or 0)
    cl = (snap or {}).get("cash_layers") or {}
    unrestricted = cl.get("unrestricted_cash")
    floor = (cl.get("emergency_cash") or {}).get("金額")
    goal = float(l2.get("目標") or 0)
    checks = []
    # ① 現金目標
    _after_cash = cash - _want
    if goal:
        ok1 = _after_cash >= goal
        checks.append({"名稱": "① 現金目標優先（還後現金 ≥ 目標）", "通過": ok1,
                       "現值": round(_after_cash), "門檻": goal,
                       "說明": (f"還款後現金 {_after_cash:,.0f} ≥ 目標 {goal:,.0f}" if ok1
                                else f"還款後現金 {_after_cash:,.0f} < 目標 {goal:,.0f}"
                                     f"（缺 {goal - _after_cash:,.0f}）→ 第②層優先，不得抽款")})
    # ② 固定扣款／底線
    if isinstance(unrestricted, (int, float)) and isinstance(floor, (int, float)):
        _after_un = float(unrestricted) - _want
        ok2 = _after_un >= float(floor)
        checks.append({"名稱": "② 固定扣款安全（還後可動用 ≥ 現金底線）", "通過": ok2,
                       "現值": round(_after_un), "門檻": float(floor),
                       "說明": (f"還款後可動用 {_after_un:,.0f} ≥ 底線 {float(floor):,.0f}" if ok2
                                else f"還款後可動用 {_after_un:,.0f} < 底線 {float(floor):,.0f}"
                                     f"→ 房貸／保費／信用卡固定扣款有斷點風險")})
    else:
        checks.append({"名稱": "② 固定扣款安全（還後可動用 ≥ 現金底線）", "通過": False,
                       "現值": unrestricted, "門檻": floor,
                       "說明": "缺 cash_layers 可動用現金或現金底線 → fail-closed"})
    # ③ 質押續約安全
    try:
        ltv = pledge_ltv_detail(snap)
        loan = float(ltv["借款"]) - _want
        pool = float(ltv["擔保品市值"])
        maint = pool / loan * 100.0 if loan > 0 else float("inf")
        ok3 = maint >= 130.0
        checks.append({"名稱": "③ 質押續約安全（還後維持率 ≥ 130%）", "通過": ok3,
                       "現值": round(maint, 2), "門檻": 130.0,
                       "說明": f"還款後借款 {loan:,.0f}／池 {pool:,.0f} → 維持率 {maint:.2f}%"})
    except Exception as e:
        checks.append({"名稱": "③ 質押續約安全（還後維持率 ≥ 130%）", "通過": False,
                       "現值": None, "門檻": 130.0,
                       "說明": f"無法計算（{type(e).__name__}）→ fail-closed"})
    _caps = [_want]
    if isinstance(unrestricted, (int, float)) and isinstance(floor, (int, float)):
        _caps.append(float(unrestricted) - float(floor))
    if goal:
        _caps.append(cash - goal)
    exec_amt = max(0.0, min(_caps))
    blocked = [c["名稱"] for c in checks if not c["通過"]]
    return {"優先序": "第②層現金安全優先於第③層提前還債（2026-12-09 裁決）",
            "非強制": True,
            "申請金額": _want,
            "可執行": (not blocked) and exec_amt >= _want,
            "可執行金額": exec_amt,
            "檢查": checks,
            "阻擋原因": blocked,
            "未執行時處理": "維持原債務、不動用現金；待現金條件改善後重評（不得視為待辦強制項）",
            "source": "sot_targets.risk_cushion_fuse_eligibility（2026-12-09 使用者裁決）"}


def risk_cushion_now(snap: dict) -> dict:
    """風險緩衝三層的「現況」派生（2026-12-09 CIO 18:30 審查修復）。

    病根：snapshot.risk_cushion_plan.背景 以散文寫死當時數字（LTV 距停止線 3.27pp、
          紅線連 7 日、現金 2,215,375）。文字不參與運算，也沒有任何閘門會發現它過期：
          us30y_gate 的 streak 已 8、LTV 已 51.27%（距停止線 1.73pp），散文仍停在舊值，
          CIO 因此據以誤判緩衝被高估 1.4pp。
    修法：散文段不得載具體數字；現況一律由本函式重算，由 update_data
          （_sync_risk_cushion）每日寫回 snapshot.risk_cushion_plan.現況，
          check_gate_integrity A⑥ 驗「現況」與 us30y_gate／pledge_ltv 同源。
    """
    out: dict = {"source": "sot_targets.risk_cushion_now"}
    try:
        g = us30y_gate(snap)
        out["US30Y_pct"] = g.get("value")
        out["US30Y_as_of"] = g.get("as_of")
        out["US30Y_行動線_pct"] = g.get("red_line")
        out["US30Y_紅線連續交易日"] = g.get("red_line_streak_days")
        _fuse = ((snap.get("risk_cushion_plan") or {}).get("第3層_保險絲") or {}).get("US30Y門檻")
        if isinstance(_fuse, (int, float)) and isinstance(g.get("value"), (int, float)):
            out["保險絲門檻_pct"] = float(_fuse)
            out["距保險絲_pp"] = round(float(_fuse) - float(g.get("value")), 3)
    except Exception as e:                      # 缺真值 → 明示錯誤，不得靜默給舊值
        out["US30Y_錯誤"] = f"{type(e).__name__}: {e}"
    try:
        ltv = pledge_ltv_detail(snap)
        _l = float(ltv["LTV_pct"])
        _stop = float(ltv["政策停止線_pct"])
        out.update({"LTV_pct": round(_l, 2), "LTV_停止線_pct": _stop,
                    "距停止線_pp": round(_stop - _l, 2),
                    "LTV_階段": ltv.get("階段"), "LTV_取值來源": ltv.get("LTV_來源"),
                    "LTV_App_pct": ltv.get("LTV_app_pct"),
                    "LTV_App_date": ltv.get("LTV_app_date")})
    except Exception as e:
        out["LTV_錯誤"] = f"{type(e).__name__}: {e}"
    try:
        p2 = (snap.get("risk_cushion_plan") or {}).get("第2層_現金目標") or {}
        _cash = snap.get("cash_total")
        _goal = p2.get("目標")
        if isinstance(_cash, (int, float)) and isinstance(_goal, (int, float)):
            out.update({"現金": _cash, "現金目標": _goal,
                        "現金缺口": max(float(_goal) - float(_cash), 0.0),
                        "現金達標": bool(_cash >= _goal)})
    except Exception as e:
        out["現金_錯誤"] = f"{type(e).__name__}: {e}"
    try:
        fu = risk_cushion_fuse_eligibility(snap)
        out["優先序"] = fu.get("優先序")
        out["保險絲_可執行"] = fu.get("可執行")
        out["保險絲_可執行金額"] = fu.get("可執行金額")
        out["保險絲_阻擋原因"] = fu.get("阻擋原因")
    except Exception as e:
        out["保險絲_錯誤"] = f"{type(e).__name__}: {e}"
    return out


# 紅線長期化階梯（使用者 2026-09-30 定案）：目的不是逼投資，
# 而是避免「暫停」最後變成「沒有人再處理」。
REDLINE_LADDER = (
    (0, 30, "維持現有配置，不交易"),
    (30, 45, "每週重新檢查資產配置與現金流"),
    (45, 60, "啟動替代配置評估（替代路線 A/B/C）"),
    (60, 10 ** 9, "CIO 必須重新審查「原本解凍邏輯是否仍適用」"),
)


def redline_policy(streak_days, today: str | None = None) -> dict:
    """US30Y 紅線長期化政策（REDLINE_LONG_DURATION_POLICY）。

    依「連續 ≥紅線天數」給出階段與應做事項；>45 天啟動替代配置評估，
    但實際買賣仍需另案核准（本政策不授權交易）。
    """
    try:
        d = int(streak_days or 0)
    except (TypeError, ValueError):
        d = 0
    stage = next((i + 1 for i, (lo, hi, _) in enumerate(REDLINE_LADDER) if lo <= d < hi), None)
    _lo, _hi, _action = next(((lo, hi, a) for lo, hi, a in REDLINE_LADDER if lo <= d < hi),
                             (0, 0, "無對應階段"))
    _nxt = next((f"{lo} 天：{a}" for lo, hi, a in REDLINE_LADDER if lo > d), None)
    return {
        "policy": "REDLINE_LONG_DURATION_POLICY",
        "streak_days": d,
        "stage": stage,
        "階段區間": f"{_lo}–{_hi if _hi < 10**9 else '∞'} 天",
        "應做事項": _action,
        "下一階段": _nxt,
        "授權邊界": "本政策只決定『檢查頻率與評估啟動』，不授權任何買賣；交易一律另案核准",
        "目的": "避免『暫停』變成『沒有人再處理』",
        "ladder": [{"下限天數": lo, "上限天數": (hi if hi < 10 ** 9 else None), "應做事項": a}
                   for lo, hi, a in REDLINE_LADDER],
        "source": "sot_targets.redline_policy（使用者 2026-09-30 定案）",
        "derived_at": today or dt.date.today().isoformat(),
    }


# ════════════════════════════════════════════════════════════════════════════
# 決策核心單一入口（使用者 2026-10-02 裁示；第 1 批：現金三層／留停 Gate／觸發器）
# ════════════════════════════════════════════════════════════════════════════
# 裁示重點：
#   ① 可動用現金唯一真值＝cash_layers.unrestricted_cash（853,675）；
#      穿透桶『現金/安全網』（854,264）列「在途／未對帳差異」，
#      不得參與 Gate／覆蓋率／投資決策。
#   ② 留停硬 Gate＝自由現金 ≥100 萬＋壓力現金流 ≥100%＋跑道 ≥540 天；
#      保守覆蓋與 3 個月趨勢降為**參考指標**（不參與 GO/WAIT）；取消 B 級與健康度分數敘事。
#   ③ 70～100 萬＝防守模式（禁新增槓桿／主動加碼，不擋既有定額）；<70 萬＝現金保全模式。
#   ④ LTV ≥53%＝禁止新增質押（用語「新增質押上限 53%」）；≤45 正常；45~53 注意；70% 追繳層。

CASH_MODE_NOTE = "可動用現金＝cash_layers.unrestricted_cash（唯一真值，2026-10-02 裁示）"


def allowable_cash(snap: dict) -> float:
    """可動用現金唯一真值（2026-10-02 裁示定案：cash_layers.available ＝ 853,675）。

    2026-10-02 二階段（使用者裁示「統一現金口徑」）：穿透桶『現金/安全網』**已改讀此真值**
    （update_all.calc_penetration），餘數法與真值的差額（在途／未對帳，實測 589）
    改揭露於 penetration._meta.cash_in_transit，不再併入桶位。

    2026-10-14 第 0 批 R2（使用者裁決）：`snapshot.cash_available`（772,607，2026-10-08 殘值）
    經全庫盤點確認為**零消費端的過期欄位**（*.py／*.html／*.js 及 repo 外皆 0 引用；
    僅存在於備份檔與 2026-10-01 的 CIO 口徑審查紀錄）。權威口徑＝本函式，
    原始值依裁決「原始資料的移除須另有證據」**保留不刪**，禁再被消費。
    """
    cl = (snap or {}).get("cash_layers") or {}
    for k in ("available", "unrestricted_cash"):
        v = cl.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
    raise KeyError("snapshot.cash_layers.unrestricted_cash 缺值 → 可動用現金無真值，拒絕判斷"
                   "（2026-10-02 裁示：不得改用穿透桶『現金/安全網』）")


# ═══════════════════════════════════════════════════════════════
# 總額級真值 accessor（2026-10-04 P0 假真值退路清除）
#
# 為什麼要有這層：這 6 個總額在全 repo 有 14 處 `.get(key, <大額常數>)` 假真值退路
# （不動產 34,017,063／34,000,000、總負債 22,000,000、保單 9,802,872／9,876,282、
# 現金 4,483,408／3,614,169／3,119,158、證券 2,597,360、基金 793,434／765,991）。
# fallback 平時不觸發，但 snapshot 一旦缺鍵／壞檔，報表會**靜默印出數個月前的舊真值**，
# 且沒有任何告警（與 INC-201「消費端悄悄落回硬編碼」、INC-278「missing → 假真值」同病）。
#
# 規則（使用者 2026-10-04 裁示）：
#   ① 同義鍵清單只准有一份＝asset_sync.SYNONYM_GROUPS（沿用，禁在此複製一份）。
#   ② 缺值一律 raise（fail-closed），**禁止** or 0、get(key, 0)、新常數兜底。
#   ③ 呼叫端不得再自行 `.get(..., 常數)`——一律走本層。
# ═══════════════════════════════════════════════════════════════

def _synonym_truth(snap: dict, group: str, label: str) -> float:
    """同義鍵群組取真值；群組內全部無值 → raise（不以任何常數頂替）。"""
    from asset_sync import SYNONYM_GROUPS
    keys = SYNONYM_GROUPS[group]
    for _k in keys:
        _v = (snap or {}).get(_k)
        if isinstance(_v, (int, float)) and not isinstance(_v, bool):
            return float(_v)
    raise KeyError(f"snapshot 缺{label}（同義鍵 {'／'.join(keys)} 皆無值）→ 拒絕以寫死常數頂替"
                   "（2026-10-04 P0 假真值退路清除；詳見 sot_targets._synonym_truth docstring）")


def total_cash(snap: dict) -> float:
    """總現金真值（含指定用途款）。可動用口徑請用 allowable_cash()／available_cash()。"""
    return _synonym_truth(snap, "cash_total", "總現金")


def total_liabilities(snap: dict) -> float:
    """總負債真值：liabilities_build_up.total（明細推導，canonical）→ total_liabilities（相容鍵）→ raise。"""
    _lb = ((snap or {}).get("liabilities_build_up") or {}).get("total")
    if isinstance(_lb, (int, float)) and not isinstance(_lb, bool):
        return float(_lb)
    return _synonym_truth(snap, "total_liabilities", "總負債")


def real_estate_value(snap: dict) -> float:
    """不動產價值真值（real_estate_value／real_estate 同義）。"""
    return _synonym_truth(snap, "real_estate", "不動產價值")


def insurance_total(snap: dict) -> float:
    """保單總現值真值（insurance_total／insurance_current_value／insurance 同義）。"""
    return _synonym_truth(snap, "insurance_total", "保單總現值")


def securities_total(snap: dict) -> float:
    """證券總市值真值（securities_total_market_value 為 canonical；其餘為同義鍵）。"""
    return _synonym_truth(snap, "securities_total", "證券總市值")


def funds_total(snap: dict) -> float:
    """基金總市值真值（fund_market／fund_market_value／funds_total／funds 同義）。"""
    return _synonym_truth(snap, "funds_total", "基金總市值")


def policy_pledge_loan(snap: dict) -> float:
    """保單借貸餘額真值：liabilities_build_up.保單借貸（明細推導）→ policy_pledge_loan（相容鍵）→ raise。

    2026-10-04 P0 假真值案例：build_final.py 原 `.get('policy_pledge_loan', 4000000)`
    會在 snapshot 缺鍵時，把「已於 2026-09-29＋10-01 全數清償」的 400 萬保單借貸復活。
    這是負債假真值——比顯示 0 更危險，因為它讓已消滅的債務看起來還在。
    """
    _lb = ((snap or {}).get("liabilities_build_up") or {}).get("保單借貸")
    if isinstance(_lb, (int, float)) and not isinstance(_lb, bool):
        return float(_lb)
    _v = (snap or {}).get("policy_pledge_loan")
    if isinstance(_v, (int, float)) and not isinstance(_v, bool):
        return float(_v)
    raise KeyError("snapshot 缺保單借貸餘額（liabilities_build_up.保單借貸／policy_pledge_loan）→ "
                   "拒絕以 4,000,000 舊負債頂替（2026-10-04 P0 假真值退路清除）")


def cash_floor(snap: dict) -> float:
    """現金硬底線（70 萬）：cash_floor_rule.cash_floor → thresholds.現金_twd.生活底線。"""
    v = ((snap or {}).get("cash_floor_rule") or {}).get("cash_floor")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        v = (((snap or {}).get(SOT_KEY) or {}).get("現金_twd") or {}).get("生活底線")
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise KeyError("snapshot 缺現金底線（cash_floor_rule.cash_floor／現金_twd.生活底線）→ 拒絕判斷")
    return float(v)


def gate_thresholds(snap: dict) -> dict:
    """留停硬 Gate 門檻（SoT：snapshot.sabbatical_gate_twd；缺值即 raise，不猜）。"""
    g = (snap or {}).get("sabbatical_gate_twd") or {}
    need = ("自由現金_twd", "壓力覆蓋_pct", "跑道天數")
    missing = [k for k in need if not isinstance(g.get(k), (int, float))]
    if missing:
        raise KeyError(f"snapshot.sabbatical_gate_twd 缺 {missing} → 留停 Gate 無門檻真值，拒絕判斷")
    return g


def cash_mode(snap: dict) -> dict:
    """現金模式（裁示 2026-10-02 第 3 點）。

    正常（≥100 萬）：無現金面限制
    防守模式（70～100 萬）：禁新增槓桿（質押／借款／借錢投資）＋主動加碼風險資產
                            ＋新增高額一次性投資；既有定期定額、已排定契約付款、
                            必要資產維護**不擋**
    現金保全模式（<70 萬）：連既有定額投入也暫停
    """
    avail = allowable_cash(snap)
    floor = cash_floor(snap)
    cap = float(gate_thresholds(snap)["自由現金_twd"])
    if avail < floor:
        mode, color = "現金保全模式", "red"
        ban = ["新增質押", "新增借款", "借錢投資", "主動加碼風險資產",
               "新增高額一次性投資", "既有定期定額投入"]
        allow = ["必要資產維護", "已排定之保單／契約付款"]
    elif avail < cap:
        mode, color = "防守模式", "amber"
        ban = ["新增質押", "新增借款", "借錢投資", "主動加碼風險資產", "新增高額一次性投資"]
        allow = ["已承諾之定期定額", "已排定之保單／契約付款", "必要資產維護"]
    else:
        mode, color = "正常", "green"
        ban, allow = [], ["（無現金面限制）"]
    return {"模式": mode, "燈號": color, "可動用": avail, "底線": floor,
            "自由現金門檻": cap, "餘裕": avail - floor, "距門檻": cap - avail,
            "禁止": ban, "允許": allow,
            "說明": "可動用＝cash_layers.unrestricted_cash（唯一真值）；"
                    "穿透桶『現金/安全網』為在途／未對帳口徑，不參與判斷",
            "source": "sot_targets.cash_mode（使用者 2026-10-02 裁示）"}


def sabbatical_gate(snap: dict) -> dict:
    """留停 Gate（裁示 2026-10-02 第 2 點）：三條硬門檻 → GO/WAIT；其餘為參考指標。"""
    import passive_caliber as _pc          # 延遲匯入（passive_caliber 反向 import 本模組）
    sc = _pc.scenarios(snap) or {}
    thr = gate_thresholds(snap)
    avail = allowable_cash(snap)
    stress = float((sc.get("stress") or {}).get("coverage") or 0.0)
    con_cov = float((sc.get("con") or {}).get("coverage") or 0.0)
    act_cov = float((sc.get("act") or {}).get("coverage") or 0.0)
    runway = float(_pc.runway_days(sc) or 0.0)
    gates = [
        {"名稱": "自由現金 ≥100 萬", "現值": avail, "門檻": float(thr["自由現金_twd"]),
         "通過": avail >= float(thr["自由現金_twd"]),
         "顯示": "{:,.0f} / {:,.0f}".format(avail, float(thr["自由現金_twd"]))},
        {"名稱": "壓力現金流 ≥100%", "現值": stress, "門檻": float(thr["壓力覆蓋_pct"]),
         "通過": stress >= float(thr["壓力覆蓋_pct"]), "顯示": "{:.1f}%".format(stress)},
        {"名稱": "跑道 ≥540 天", "現值": runway, "門檻": float(thr["跑道天數"]),
         "通過": runway >= float(thr["跑道天數"]), "顯示": "{:,.0f} 天".format(runway)},
    ]
    go = all(g["通過"] for g in gates)
    return {
        "判定": "GO" if go else "WAIT",
        "燈號": "🟢 GO（取得留停選擇權）" if go else "🟡 WAIT（尚未取得）",
        "gate": gates,
        "未達": [g["名稱"] for g in gates if not g["通過"]],
        "參考指標": {"保守覆蓋_pct": round(con_cov, 1), "當月實收覆蓋_pct": round(act_cov, 1),
                     "3個月趨勢": "需連續 3 個月真值日資料（不參與判定）"},
        "現金模式": cash_mode(snap)["模式"],
        "說明": "硬 Gate 只決定 GO/WAIT；保守覆蓋與 3 個月趨勢為參考指標，不參與判定"
                "（裁示 2026-10-02）；已取消 B 級與健康度分數敘事",
        "source": "sot_targets.sabbatical_gate（使用者 2026-10-02 裁示）",
    }


def _ltv_values(snap: dict) -> dict:
    """質押池 LTV（%）→ {池名: 值}；無真值回 {}（呼叫端顯示『無真值』，不推估）。"""
    out: dict = {}
    raw = (snap or {}).get("LTV") or (snap or {}).get("ltv") or {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            try:
                out[str(k)] = float(str(v).replace("%", "").strip())
            except Exception:
                pass
    if out:
        return out
    try:
        # 2026-11-06（批次二）：LTV 一律現算＝借款÷擔保池（不得沿用『成數_數值』＝銀行認列成數 5 成）
        _loan = float(snap.get("fund_pledge_loan") or 0)
        _pool = float((((snap.get("cathay_pledge_0911") or {}).get("擔保池") or {}).get("合計")) or 0)
        if _loan > 0 and _pool > 0:
            out["國泰質押池"] = round(_loan / _pool * 100, 1)
            return out
        import pledge_status as _ps
        _f = _ps.pledge_facts(snap) or {}
        _c = _f.get("成數")
        if isinstance(_c, (int, float)) and _c > 0:
            # 成數＝質押金額 ÷ 擔保池市值（即 LTV）；0.5 → 50%
            out["國泰質押池"] = round(float(_c) * 100, 1)
            return out
        _txt = _ps.pledge_status_line(snap, style="full") or ""
        for _m in re.finditer(r"([\u4e00-\u9fffA-Za-z0-9（）()_-]{2,12})\s*LTV\s*(\d+(?:\.\d+)?)\s*%", _txt):
            out[_m.group(1)] = float(_m.group(2))
    except Exception:
        pass
    return out


def triggers(snap: dict) -> dict:
    """今日觸發器（裁示 2026-10-02 第 1 批③）：把散落的煞車／上限／門檻收斂成單一入口。

    只回報狀態，不產生買賣指令；每條標明真值來源。無真值者記「未建真值」，
    依龍九原則「沒有可靠真值，不准判斷」。
    """
    t = (snap or {}).get(SOT_KEY) or {}
    pen = (snap or {}).get("penetration") or {}
    gaps = pen.get("gaps") or {}
    actual = pen.get("actual_pct") or {}
    ladder = t.get("動作階梯_pp") or {}
    caps = t.get("單桶硬上限_pct") or {}
    brake = t.get("風險煞車") or {}
    out: list = []

    # 1) 宏觀風險警示：US30Y（v1.2：不再否決台股分批；長債新增凍結獨立保留）
    g30 = (snap or {}).get("us30y_gate") or {}
    _v, _rl = g30.get("value"), g30.get("red_line")
    _streak = g30.get("mode_a_streak_days") or g30.get("streak_days") or 0
    _rl_streak = g30.get("red_line_streak_days")
    _need = brake.get("us30y_連續日") or 2
    if isinstance(_v, (int, float)) and isinstance(_rl, (int, float)):
        hot = _v >= _rl and (float(_rl_streak or 0) >= _need or _streak >= _need)
        _streak_txt = "模式A警戒連續 {} 日".format(_streak)
        if _rl_streak is not None:
            _streak_txt += "／紅線連續 {} 日".format(_rl_streak)
        out.append({"id": "us30y_警示", "項目": "宏觀風險警示：US30Y",
                    "現值": "{:.3f}%（{}，{}）".format(_v, _streak_txt, g30.get("as_of") or "—"),
                    "門檻": "≥{:.2f}% 連續 {} 日（警示）".format(_rl, _need), "觸發": hot,
                    "動作": ("警示中：長天期債券新增買單維持凍結、科技部位上限維持或收緊；"
                             "**不單獨否決台股分批**（v1.2）"),
                    "來源": "snapshot.us30y_gate ＋ thresholds.風險煞車（v1.2 TD-20261015-02）"})
    else:
        out.append({"id": "us30y_警示", "項目": "宏觀風險警示：US30Y", "現值": "無真值", "門檻": "—",
                    "觸發": None, "動作": "待補真值（us30y_gate）", "來源": "—"})

    # 1b) 質押 LTV（v1.2：內部政策停止線，非銀行追繳線）
    try:
        _ltv = pledge_ltv_detail(snap)
        out.append({"id": "pledge_ltv", "項目": "質押 LTV（市值口徑）",
                    "現值": "{:.2f}%（擔保品 {:,.0f}）".format(_ltv["LTV_pct"], _ltv["擔保品市值"]),
                    "門檻": "≤{:.0f}%（內部政策停止線；非銀行追繳線）".format(_ltv["政策停止線_pct"]),
                    "觸發": bool(not _ltv["通過"] or _ltv["觸追繳"]),
                    "動作": ("未達停止線：暫緩新增台股分批並檢視擔保品"
                             if (not _ltv["通過"] or _ltv["觸追繳"]) else
                             "未觸線（池值尚可跌 {:.1f}% 才觸線）".format(_ltv["池值可跌_pct"])),
                    "來源": _ltv["source"]})
    except Exception as _e:
        out.append({"id": "pledge_ltv", "項目": "質押 LTV（市值口徑）", "現值": "無真值",
                    "門檻": "—", "觸發": None,
                    "動作": "無法判定：{}".format(type(_e).__name__), "來源": "sot_targets.pledge_ltv"})

    # 1c) 還本安全閥（v1.2 第 4 條）
    try:
        _vlv = repayment_valve(snap)
        out.append({"id": "repayment_valve", "項目": "還本安全閥",
                    "現值": ("轉負情境 {} 個（{}）".format(len(_vlv["轉負情境"]),
                                                       "、".join(_vlv["轉負情境"])[:60])
                             if _vlv["轉負情境"] else "無轉負情境"),
                    "門檻": "0 個轉負情境", "觸發": bool(_vlv["暫停新增分批"]),
                    "動作": ("暫停新增分批：{}".format(_vlv["風險標示"] or "還本情境轉負")
                             if _vlv["暫停新增分批"] else "可續評估"),
                    "來源": _vlv["source"]})
    except Exception as _e:
        out.append({"id": "repayment_valve", "項目": "還本安全閥", "現值": "無真值", "門檻": "—",
                    "觸發": None, "動作": "無法判定：{}".format(type(_e).__name__),
                    "來源": "sot_targets.repayment_valve"})

    # 2) 現金模式
    cm = cash_mode(snap)
    out.append({"id": "cash_mode", "項目": "現金模式",
                "現值": "{:,.0f}（{}）".format(cm["可動用"], cm["模式"]),
                "門檻": "底線 {:,.0f}／自由現金 {:,.0f}".format(cm["底線"], cm["自由現金門檻"]),
                "觸發": cm["模式"] != "正常",
                "動作": "；".join(cm["禁止"]) if cm["禁止"] else "無限制",
                "來源": "sot_targets.cash_mode"})

    # 3) 留停 Gate（三條）
    try:
        gt = sabbatical_gate(snap)
        out.append({"id": "sabbatical_gate", "項目": "留停 Gate（三條）",
                    "現值": "／".join("{}{}".format(g["名稱"].split(" ")[0], "✅" if g["通過"] else "❌")
                                      for g in gt["gate"]),
                    "門檻": "三條全達標", "觸發": gt["判定"] != "GO",
                    "動作": ("留停＝WAIT（尚未取得選擇權）" if gt["判定"] != "GO"
                             else "留停＝GO（取得選擇權）"),
                    "來源": "sot_targets.sabbatical_gate"})
    except Exception as _e:
        out.append({"id": "sabbatical_gate", "項目": "留停 Gate（三條）", "現值": "無真值",
                    "門檻": "三條全達標", "觸發": None,
                    "動作": "無法判定：{}".format(_e), "來源": "sot_targets.sabbatical_gate"})

    # 4) 桶位：**可接受範圍制**（2026-10-02 裁示②）＋單桶硬上限（US30Y 煞車生效時一律「暫緩」）
    #    範圍內＝完全靜默（不列、不產生任何行動文字）；範圍外只標示「範圍外」，
    #    實際動作仍走既有 3/6/10pp 階梯＋硬上限（本批未變更階梯／煞車邏輯）。
    _brake_on = any(x["id"] == "us30y_煞車" and x["觸發"] is True for x in out)
    try:
        _bands = acceptable_band(snap)
    except Exception as _e_band:
        _bands = {}
        out.append({"id": "band_nodata", "項目": "可接受範圍", "現值": "無真值", "門檻": "—",
                    "觸發": None, "動作": "無法判定：{}".format(_e_band),
                    "來源": "sot_targets.acceptable_band"})
    for _n, _b in _bands.items():
        if not _b.get("顯示行動"):
            continue                                   # ← 範圍內完全靜默
        _tgt = _b.get("目標")
        _abs = abs(float(_b["現值"]) - float(_tgt)) if isinstance(_tgt, (int, float)) else 0.0
        if _abs >= float(ladder.get("大規模") or 10):
            _stage = "大規模調整"
        elif _abs >= float(ladder.get("導流") or 6):
            _stage = "導流"
        elif _abs >= float(ladder.get("觀察") or 3):
            _stage = "觀察（僅記錄）"
        else:
            _stage = "僅標示範圍外（未達階梯門檻，不動作）"
        out.append({"id": "band_" + _n, "項目": "範圍外：" + _n,
                    "現值": "{:.1f}%".format(_b["現值"]),
                    "門檻": "可接受 {}~{}%".format(_b["下限"], _b["上限"]),
                    "觸發": True,
                    "動作": ("⏸ 暫緩（US30Y 煞車生效，只回報不動作）" if _brake_on
                             else _stage + "（走再平衡授權）"),
                    "來源": "snapshot.可接受範圍_pct ＋ penetration.actual_pct"})
    for _n, _cap in caps.items():
        _cur = actual.get(_n)
        if isinstance(_cur, (int, float)) and float(_cur) > float(_cap):
            out.append({"id": "cap_" + _n, "項目": "單桶硬上限：" + _n, "現值": "{:.1f}%".format(_cur),
                        "門檻": "≤{}%".format(_cap), "觸發": True,
                        "動作": ("⏸ 暫緩（US30Y 煞車生效，只回報）" if _brake_on
                                 else "減碼至上限（硬上限優先於階梯）"),
                        "來源": "snapshot.penetration.actual_pct ＋ thresholds.單桶硬上限_pct"})

    # 5) 美元曝險
    usd = (snap or {}).get("usd_exposure_monitor") or {}
    usd_now = ((usd.get("current") or {}).get("匯率曝險合計", (usd.get("current") or {}).get("合計")))
    usd_thr = t.get("美元曝險_pct") or {}
    if isinstance(usd_now, (int, float)):
        _y, _r = usd_thr.get("黃"), usd_thr.get("紅")
        _lvl = ("紅" if (isinstance(_r, (int, float)) and usd_now >= _r)
                else ("黃" if (isinstance(_y, (int, float)) and usd_now >= _y) else "正常"))
        _adv = bool(usd.get("advisory_only"))
        if _adv:
            # 2026-10-07 使用者裁決：美元曝險自動化＝真值回歸，非重新制定政策。
            # 60/65/70 門檻與 9/12 放寬政策衝突 → 只顯示、不得轉成資產操作（觸發=False）。
            out.append({"id": "usd_exposure", "項目": "美元曝險", "現值": "{:.1f}%".format(usd_now),
                        "門檻": (usd_tier_limit_text(snap) if _adv
                                 else "目標值 {}／黃色觀察 {}／高曝險觀察線 {}".format(
                                     usd_thr.get("目標"), _y, _r)),
                        "觸發": False, "僅顯示": True, "等級": _lvl,
                        "動作": "🟡 僅顯示：不觸發「不再增加美元資產」（2026-10-07 裁決；政策衝突留待 10 月戰略檢討）",
                        "來源": "snapshot.usd_exposure_monitor（advisory_only；usd_exposure_sync.py 自動產生）"
                                " ＋ thresholds_2026_0915.美元曝險_pct"})
        else:
            out.append({"id": "usd_exposure", "項目": "美元曝險", "現值": "{:.1f}%".format(usd_now),
                        "門檻": "目標值 {}／黃色觀察 {}／高曝險觀察線 {}".format(usd_thr.get("目標"), _y, _r),
                        "觸發": _lvl != "正常",
                        "動作": ("不再增加美元資產（高曝險觀察線）" if _lvl == "紅"
                                 else ("留意，避免再加美元" if _lvl == "黃" else "無限制")),
                        "來源": "snapshot.usd_exposure_monitor ＋ thresholds_2026_0915.美元曝險_pct"})
    else:
        out.append({"id": "usd_exposure", "項目": "美元曝險", "現值": "無真值", "門檻": "—", "觸發": None,
                    "動作": "待補真值（usd_exposure_monitor.current.合計）", "來源": "—"})

    # 6) LTV（新增質押上限 53%）
    ltv_thr = t.get("ltv分級_pct") or {}
    ltv_now = _ltv_values(snap)
    if ltv_now:
        _worst = max(ltv_now.values())
        _g, _y, _call = ltv_thr.get("綠上限"), ltv_thr.get("黃上限"), ltv_thr.get("追繳")
        if isinstance(_call, (int, float)) and _worst >= _call:
            _st, _act = "追繳層", "契約層級重大風險：先回報（不得新增質押）"
        elif isinstance(_y, (int, float)) and _worst >= _y:
            _st, _act = "禁止新增質押", "已達「新增質押上限 {}%」→ 禁止新增質押".format(_y)
        elif isinstance(_g, (int, float)) and _worst >= _g:
            _st, _act = "提高注意", "45~53% 區間：提高注意、不主動加槓桿"
        else:
            _st, _act = "正常", "≤{}%：正常".format(_g)
        out.append({"id": "ltv", "項目": "LTV（各池分別）",
                    "現值": "／".join("{} {:.1f}%".format(k, v) for k, v in ltv_now.items()),
                    "門檻": "正常 ≤{}%／新增質押上限 {}%／追繳 {}%".format(_g, _y, _call),
                    "觸發": _st != "正常", "動作": _act,
                    "來源": "質押池 LTV ＋ thresholds.ltv分級_pct"})
    else:
        out.append({"id": "ltv", "項目": "LTV（各池分別）", "現值": "無真值",
                    "門檻": "新增質押上限 {}%".format(ltv_thr.get("黃上限")), "觸發": None,
                    "動作": "待補真值來源（質押池 LTV）", "來源": "—"})

    fired = [x for x in out if x["觸發"] is True]
    unknown = [x for x in out if x["觸發"] is None]
    return {"列表": out, "觸發數": len(fired),
            "未建真值": [x["項目"] for x in unknown],
            "今日結論": ("✅ 今日不需動作" if not fired else "⚠️ {} 項觸發".format(len(fired))),
            "授權邊界": "本表只回報狀態；任何買賣／加減碼一律另案核准（US30Y 煞車優先於階梯）",
            "source": "sot_targets.triggers（使用者 2026-10-02 裁示 第 1 批③）"}


# ════════════════════════════════════════════════════════════════════════════
# 可接受範圍＋靜默原則（第 2 批｜使用者 2026-10-02 裁示 ②）
#   台股 7–13｜美股 27–33｜債券 22–28（2026-10-24 裁決：25±3）｜防禦（防守型配息）27–33｜科技 ≤15（上限）
#   現金：**不設百分比**（由 Gate／cash_mode 管理，不得塞進配置範圍）
#
#   ★ 「目標值」與「可接受範圍」分離（裁示重點）：
#     範圍只負責顯示與判讀；**落在範圍內＝完全靜默**——不得出現
#     「低於目標 Xpp／距離目標還差 Xpp／建議增加／需再平衡」等行動文字。
#     超出範圍也只標示「範圍外」；真正交易判斷仍沿用既有 3/6/10pp 階梯＋US30Y 煞車。
#     本函式不改變任何投資決策邏輯、不新增市場指標、不碰質押／借款／自動賣股。
# ════════════════════════════════════════════════════════════════════════════
BAND_EXCLUDED = ("現金", "現金/安全網", "cash")   # 不進 allocation 可接受範圍（裁示：現金不設百分比）


# ════════════════════════════════════════════════════════════════════════════
# 資產分解（2026-10-11 工單B｜使用者裁決）
#   不變量：五桶 ＋ 衛星 ＋ 在途 ＋ 指定用途款 = 總資產
#   為什麼：只印五桶會出現「合計 93.44%」而無從得知其餘 6.56% 是什麼（10/11 週報症狀）。
#   規則：不閉合 → closed=False，呼叫端必須**阻擋精確調度建議**（fail-closed），
#        不得自行補平、不得為湊 100% 正規化、不得把未歸類項塞進任一桶。
# ════════════════════════════════════════════════════════════════════════════
MAIN_BUCKETS = ("台股市值型成長", "美股市值型成長", "防守型配息", "債券", "現金/安全網")
_SUBKEY_SUFFIX = ("_科技", "_非科技")      # 美股子集，非獨立桶（重複計算陷阱）
SAT_KEYWORDS = ("黃金", "健康")            # 衛星（2026-09-03 已從美股主桶移出獨立回報）


def asset_decomposition(snap: dict) -> dict:
    """資產分解唯一入口（五桶／衛星／在途／指定款／未歸類，含分母與閉合判定）。

    回傳：
      總資產、五桶(dict)、五桶合計、衛星(dict)、衛星合計、在途、指定款、
      已歸類合計、未歸類、未歸類明細(dict)、缺口、closed(bool)、分母、說明
    缺 `total_assets` 或 `penetration.actual_twd` → raise（不以 0 冒充，fail-closed）。
    """
    if not isinstance(snap, dict):
        raise ValueError("asset_decomposition 需要 snapshot dict")
    _tot = snap.get("total_assets")
    if not isinstance(_tot, (int, float)) or _tot <= 0:
        raise ValueError("資產分解缺真值：total_assets（拒絕計算）")
    _atwd = (snap.get("penetration") or {}).get("actual_twd")
    if not isinstance(_atwd, dict) or not _atwd:
        raise ValueError("資產分解缺真值：penetration.actual_twd（拒絕計算）")

    _five = {k: float(_atwd.get(k) or 0) for k in MAIN_BUCKETS}
    _five_sum = sum(_five.values())
    # 衛星：優先讀 penetration.satellite_twd（工單B 新增的獨立鍵）；缺則由 actual_twd 名稱掃描。
    # 其餘鍵：子集鍵（_科技/_非科技）不計；含「指定/在途/restricted」者不計（各自另有來源，
    # 避免雙重計算）；其餘列為未歸類明細。
    _sat, _unclassified = {}, {}
    _sat_src = (snap.get("penetration") or {}).get("satellite_twd")
    if isinstance(_sat_src, dict) and _sat_src:
        _sat = {k: float(v or 0) for k, v in _sat_src.items()}
    for k, v in _atwd.items():
        if k in MAIN_BUCKETS or any(k.endswith(s) for s in _SUBKEY_SUFFIX):
            continue
        if k in _sat:
            continue
        if any(w in k for w in ("指定", "在途", "restricted", "transit")):
            continue
        if any(w in k for w in SAT_KEYWORDS):
            _sat[k] = float(v or 0)
        else:
            _unclassified[k] = float(v or 0)

    _transit = float((snap.get("penetration") or {}).get("cash_in_transit") or 0)
    _restricted = float(restricted_cash(snap) or 0)      # 指定用途款（不在桶位內）
    _sat_sum = sum(_sat.values())
    _classified = _five_sum + _sat_sum + _transit + _restricted
    _other = _tot - _classified
    _closed = abs(_other) <= 1.0                          # 允許 1 元四捨五入
    return {
        "總資產": float(_tot),
        "五桶": _five, "五桶合計": _five_sum,
        "衛星": _sat, "衛星合計": _sat_sum,
        "在途": _transit,
        "指定款": _restricted,
        "已歸類合計": _classified,
        "未歸類": _other,
        "未歸類明細": _unclassified,
        "closed": _closed,
        "分母": "snapshot.total_assets",
        "說明": ("五桶＋衛星＋在途＋指定用途款＝總資產（不變量）；未歸類 >1 元＝closed=False → "
                 "呼叫端必須阻擋精確調度建議，不得補平或正規化"),
    }


def asset_decomposition_line(snap: dict) -> str:
    """單行揭露字串（週報／eval 共用）——五桶只佔 93.4% 時必須交代其餘部分。"""
    d = asset_decomposition(snap)
    _tot = d["總資產"] or 1
    _parts = [f"五桶 {d['五桶合計']:,.0f}（{d['五桶合計'] / _tot * 100:.2f}%）"]
    if d["衛星合計"]:
        _parts.append(f"衛星 {d['衛星合計']:,.0f}（{d['衛星合計'] / _tot * 100:.2f}%）")
    if d["在途"]:
        _parts.append(f"在途 {d['在途']:,.0f}")
    if d["指定款"]:
        _parts.append(f"指定用途款 {d['指定款']:,.0f}（不列桶位）")
    if d["未歸類明細"]:
        _parts.append("＋".join(f"未歸類:{k} {v:,.0f}" for k, v in d["未歸類明細"].items()))
    elif abs(d["未歸類"]) > 1:
        _parts.append(f"未歸類 {d['未歸類']:,.0f}")
    _tail = (f"＝ 總資產 {d['總資產']:,.0f}（{d['分母']}）✅ 不變量閉合"
             if d["closed"] else
             f"≠ 總資產 {d['總資產']:,.0f}（差 {d['未歸類']:,.0f}）⚠️ 不變量未閉合 → 阻擋精確調度建議")
    return "｜".join(_parts) + " " + _tail


def defense_waiver(snap: dict) -> dict | None:
    """防守型配息「目標缺口不執行」waiver（2026-11-25 使用者裁決）。

    背景：防守型配息 17.35% vs 目標 30%（缺口 12.65pp／約 322 萬）是全桶最大偏離，
    但使用者裁決「缺口暫不補，因為配息不一定抗跌」——月配股債混合在急跌日照跌，
    補配息桶只是放大同一個風險。故缺口**不再視為待執行**，防守判準改看真抗跌口徑：
    債券＋現金 ≥ 替代門檻（30%）。

    回傳 None＝無 waiver（行為與過去一致）；dict＝waiver 生效（呼叫端必須把該桶
    可執行金額歸零，且不得把缺口列為待辦）。
    """
    _thr = snap.get("thresholds_2026_0915") or {}
    _w = _thr.get("防守目標_waiver") or {}
    if not _w.get("生效"):
        return None
    _apct = (snap.get("penetration") or {}).get("actual_pct") or {}
    _bond = _apct.get("債券")
    _cash = _apct.get("現金/安全網")
    _tgt = _w.get("替代門檻_pct", 30)
    _sum = (round(float(_bond) + float(_cash), 1)
            if isinstance(_bond, (int, float)) and isinstance(_cash, (int, float)) else None)
    return {
        "生效": True, "裁決日": _w.get("裁決日"), "理由": _w.get("理由"),
        "債券_pct": _bond, "現金_pct": _cash, "真抗跌_pct": _sum, "門檻_pct": _tgt,
        "達標": (bool(_sum is not None and _sum >= float(_tgt))),
        "現金口徑": _w.get("現金口徑"),   # 2026-11-30：口徑寫死後由報告引用，避免同門檻兩種答案
        "來源": "thresholds_2026_0915.防守目標_waiver",
    }


def defense_judgement_line(snap: dict) -> str:
    """waiver 生效時的單行結論（供報告引用，不得手寫數字）。"""
    w = defense_waiver(snap)
    if not w:
        return ""
    if w["真抗跌_pct"] is None:
        return ("- 防守判準（waiver）：債券或現金真值缺失 → 不計算（fail-closed）")
    _mark = "✅ 達標" if w["達標"] else "⛔ 未達"
    _cash_cal = ("，現金不含指定款" if (w.get("現金口徑") or "") else "")
    return (f"- 防守判準（waiver 生效 {w['裁決日']}）：債券 {w['債券_pct']}% ＋ 現金 {w['現金_pct']}% "
            f"= **{w['真抗跌_pct']}%**（門檻 {w['門檻_pct']}%{_cash_cal}）{_mark}；"
            f"配息桶缺口不執行、不列待辦。理由：{w['理由']}")


def scheduling_fields(snap: dict, us30y: float | None = None, sellable_twd: dict | None = None) -> dict:
    """調度欄位（結構化）＝程式產生，報告只引用（2026-10-11 工單E）。

    使用者裁決：每個調度建議都必須有程式計算依據；理論金額**不得**冒充可執行金額；
    逢反彈紀律（單次≤200,000、4–6 週）必須保留**政策來源**，不得只把文字變成常數。
    缺必要資料或煞車／凍結生效 → 如實輸出阻擋狀態（fail-closed）。

    回傳 {桶: {...}}，每桶欄位：現況_pct／戰略目標_pct／戰略偏差_pp／戰術目標_pct／戰術偏差_pp／
    分母_twd／理論調整金額_twd／公式／單筆上限_twd／風控後可執行金額_twd／阻擋規則名稱／
    可執行(bool)／來源(dict)。
    """
    _tot = snap.get("total_assets")
    if not isinstance(_tot, (int, float)) or _tot <= 0:
        raise ValueError("調度欄位缺真值：total_assets（拒絕計算）")
    _thr = snap.get("thresholds_2026_0915") or {}
    _tgt = _thr.get("桶目標_pct") or {}
    _tac = _thr.get("桶戰術目標_pct") or {}          # SoT 未定義時為空 → 戰術偏差標「不計算」
    _lad = _thr.get("動作階梯_pp") or {}
    _hard = _thr.get("單桶硬上限_pct") or {}
    _exe = _thr.get("減碼可執行性") or {}
    _brake = _thr.get("風險煞車") or {}
    _apct = (snap.get("penetration") or {}).get("actual_pct") or {}

    # 逢反彈紀律：政策來源必須跟著常數走（使用者 2026-08-22 裁示）
    _single_cap = {
        "金額": 200000,
        "週數": "4-6",
        "來源": "使用者 2026-08-22 裁示（美股逢反彈分批減碼，單次≤20萬／4-6 週完成）",
        "衝突": (f"thresholds.動作階梯_pp.單筆上限_twd={_lad.get('單筆上限_twd')}"
                 if _lad.get("單筆上限_twd") and _lad.get("單筆上限_twd") != 200000 else None),
    }
    _brake_on = bool(us30y is not None and isinstance(_brake.get("us30y_pct"), (int, float))
                     and us30y >= _brake["us30y_pct"])
    _brake_name = (f"US30Y 煞車（{_brake.get('us30y_pct')}%，連 {_brake.get('us30y_連續日')} 日；"
                   f"優先於動作階梯與單桶硬上限）") if _brake_on else ""
    _exe_name = (f"可減部位限制（{_exe.get('可減部位', '非後收/非保單內/無CDSC')}）"
                 f"→ 不可減部位處理：{_exe.get('不可減部位處理', '停新增＋配息導流')}")

    _mapping = {"台股市值型成長": "台股市值型", "美股市值型成長": "美股市值型",
                "防守型配息": "防守型配息", "債券": "債券", "現金/安全網": "現金"}
    out = {}
    for _pen_name, _sot_name in _mapping.items():
        _cur = _apct.get(_pen_name)
        _st = _tgt.get(_sot_name)
        if not isinstance(_cur, (int, float)) or not isinstance(_st, (int, float)):
            out[_pen_name] = {"現況_pct": _cur, "戰略目標_pct": _st, "戰略偏差_pp": None,
                              "戰術目標_pct": None, "戰術偏差_pp": None,
                              "理論調整金額_twd": None, "風控後可執行金額_twd": None,
                              "可執行": False, "阻擋規則名稱": ["缺真值（現況或戰略目標）→ 不計算"],
                              "來源": {"現況": "penetration.actual_pct", "戰略目標": "thresholds.桶目標_pct"}}
            continue
        _dev = round(_cur - _st, 1)
        _theo = int(round(abs(_dev) / 100 * float(_tot)))          # 理論調整金額（雙向）
        _tac_t = _tac.get(_sot_name)
        _blocks = []
        if _brake_name:
            _blocks.append(_brake_name)
        _cap = _single_cap["金額"]
        _sell = (sellable_twd or {}).get(_pen_name)
        _exec_amt = _theo
        if _dev <= 0:
            _exec_amt = 0
            _blocks.append("方向為加碼 → 受現金底線/凍結規則約束（非減碼路徑）")
        if _brake_on:
            _exec_amt = 0
        if _theo > _cap:
            _exec_amt = min(_exec_amt, _cap)
            _blocks.append(f"單筆上限（{_cap:,}）封頂：理論 {_theo:,} > 上限")
        if isinstance(_sell, (int, float)):
            if _exec_amt > _sell:
                _exec_amt = int(_sell)
                _blocks.append(f"可動部位（{_sell:,.0f}）封頂")
            if _sell <= 0:
                _exec_amt = 0
        else:
            _blocks.append("可減部位未提供 → 不計算可執行金額（fail-closed）")
            _exec_amt = 0
        if _hard.get(_sot_name) is not None and _cur > _hard[_sot_name]:
            _blocks.append(f"已破單桶硬上限 {_hard[_sot_name]}%")
        # 2026-11-25：防守型配息目標缺口已由使用者 waive（配息不等於抗跌）→
        #   缺口不得再被任何報告當成「待執行加碼」。可執行歸零、阻擋規則寫明替代判準。
        _dw = defense_waiver(snap) if _pen_name == "防守型配息" else None
        if _dw:
            _exec_amt = 0
            _blocks = [f"目標已 waive（{_dw['裁決日']}：{_dw['理由']}）→ 缺口不執行、不列待辦",
                       (f"替代判準：債券 {_dw['債券_pct']}% ＋ 現金 {_dw['現金_pct']}% "
                        f"= {_dw['真抗跌_pct']}%（門檻 {_dw['門檻_pct']}%）"
                        + ("✅ 達標" if _dw["達標"] else "⛔ 未達"))]
        out[_pen_name] = {
            "現況_pct": _cur,
            "戰略目標_pct": _st,
            "戰略偏差_pp": _dev,
            "戰術目標_pct": _tac_t,
            "戰術偏差_pp": (round(_cur - _tac_t, 1) if isinstance(_tac_t, (int, float)) else None),
            "戰術來源": ("thresholds.桶戰術目標_pct" if isinstance(_tac_t, (int, float))
                         else "無 SoT（週報曾引用『戰術 27%』但 thresholds 無此鍵）→ 不計算"),
            "分母_twd": float(_tot), "分母來源": "snapshot.total_assets",
            "理論調整金額_twd": _theo,
            "公式": "|戰略偏差_pp| ÷ 100 × 分母_twd",
            "單筆上限_twd": _cap, "單筆上限來源": _single_cap,
            "可動部位_twd": _sell,
            "風控後可執行金額_twd": int(_exec_amt),
            "阻擋規則名稱": _blocks,
            "可執行": bool(_exec_amt > 0 and not _brake_on),
            "來源": {"現況": "penetration.actual_pct", "戰略目標": "thresholds_2026_0915.桶目標_pct",
                     "階梯": "thresholds_2026_0915.動作階梯_pp",
                     "硬上限": "thresholds_2026_0915.單桶硬上限_pct",
                     "執行性": "thresholds_2026_0915.減碼可執行性",
                     "煞車": "thresholds_2026_0915.風險煞車"},
        }
    return out


def band_conflicts(snap: dict) -> list:
    """「目標值落在自身可接受範圍之外」的桶（2026-10-11 一次性工單 D）。

    使用者裁決（2026-10-11）：**不自選值修訂**。25%（`thresholds_2026_0915.桶目標_pct.債券`）
    與 27–33%（2026-10-02 裁示② `snapshot.可接受範圍_pct`）都是可追溯的正式設定，衝突屬
    「策略裁決層」→ 本函式只**偵測並揭露**，不改任何值；偵測到即 fail-closed：
    該桶不得自動交易（呼叫端須據此把動作降為「待裁示」且金額 0），且報告不得把目標寫成上限。

    2026-10-24 使用者裁決：債券統一 25%±3 → 可接受範圍 22–28%，工單 D 衝突解除；
    本函式保留為通用偵測器（未來任何桶目標落在自身範圍外仍會 fail-closed）。
    """
    out: list = []
    try:
        bands = acceptable_band(snap)
    except Exception:
        return out
    for name, cfg in (bands or {}).items():
        tgt, lo, hi = cfg.get("目標"), cfg.get("下限"), cfg.get("上限")
        if not isinstance(tgt, (int, float)):
            continue
        _c = ""
        if isinstance(lo, (int, float)) and tgt < lo:
            _c = f"目標 {tgt:g}% < 下限 {lo:g}%"
        elif isinstance(hi, (int, float)) and tgt > hi:
            _c = f"目標 {tgt:g}% > 上限 {hi:g}%"
        if _c:
            out.append({
                "桶": name, "目標": tgt, "下限": lo, "上限": hi, "衝突": _c,
                "來源": ("snapshot.可接受範圍_pct（2026-10-02 使用者裁示②）"
                         f" vs thresholds_2026_0915.桶目標_pct（{tgt:g}%）"),
                "處置": "待使用者裁決；裁決前本桶自動交易 fail-closed（動作降為待裁示、金額 0）",
                "禁止": "不得自行改目標或改範圍以求一致；不得把目標值敘述為『上限』",
            })
    return out


def acceptable_band(snap: dict) -> dict:
    """各投資桶可接受範圍（SoT：snapshot.可接受範圍_pct；缺值即 raise，不猜）。

    回傳 {桶名: {...}}；`顯示行動` 為 False＝落在範圍內 → 任何行動文字都不得出現。
    """
    tbl = (snap or {}).get("可接受範圍_pct")
    if not isinstance(tbl, dict) or not tbl:
        raise KeyError("snapshot.可接受範圍_pct 缺值 → 可接受範圍無真值，拒絕判斷（2026-10-02 裁示②）")
    actual = ((snap or {}).get("penetration") or {}).get("actual_pct") or {}
    targets = (((snap or {}).get(SOT_KEY) or {}).get("桶目標_pct") or {})
    hard = (((snap or {}).get(SOT_KEY) or {}).get("單桶硬上限_pct") or {})
    out: dict = {}
    for name, cfg in tbl.items():
        if str(name).startswith("_") or not isinstance(cfg, dict):
            continue                      # 略過 _規則／_來源 等說明欄
        if any(x in str(name) for x in BAND_EXCLUDED):
            continue
        _cur_key = cfg.get("現值鍵") or name
        cur = actual.get(_cur_key, actual.get(name))
        lo, hi = cfg.get("下限"), cfg.get("上限")
        typ = cfg.get("類型") or ("硬上限" if (lo is None and hi is not None) else "帶狀")
        tgt = targets.get(str(name).replace("成長", "")) if cfg.get("目標") is None else cfg.get("目標")
        state = "無現值"
        if isinstance(cur, (int, float)):
            if isinstance(hi, (int, float)) and cur > hi:
                state = "超上限"
            elif isinstance(lo, (int, float)) and cur < lo:
                state = "低於下限"
            elif lo is None:
                state = "在上限內"
            else:
                state = "範圍內"
        show = state in ("超上限", "低於下限")
        out[name] = {
            "類型": typ, "目標": tgt, "下限": lo, "上限": hi, "現值": cur,
            "狀態": state, "顯示行動": show,
            "硬上限_pct": hard.get(str(name).replace("成長", "")) or hard.get(name),
            "說明": ("範圍內＝完全靜默（不產生任何行動建議）" if not show
                     else "範圍外 → 僅標示『範圍外』；實際動作走 3/6/10pp 階梯（US30Y 煞車優先）"),
        }
    return out


def band_line(snap: dict, bucket: str) -> str:
    """單一桶顯示片段：**範圍內回空字串**（靜默）；範圍外只標示範圍外，不下指令。"""
    try:
        b = acceptable_band(snap).get(bucket)
    except Exception:
        b = None
    if not b or not b.get("顯示行動"):
        return ""
    if b["狀態"] == "超上限":
        return f"{bucket} {b['現值']:.1f}%（範圍外：高於可接受上限 {b['上限']}%）"
    return f"{bucket} {b['現值']:.1f}%（範圍外：低於可接受下限 {b['下限']}%）"


def band_silent_buckets(snap: dict) -> list:
    """落在可接受範圍內（＝必須靜默）的桶名清單；稽核守門用。"""
    return [k for k, v in acceptable_band(snap).items() if not v.get("顯示行動")]


# ════════════════════════════════════════════════════════════════════════════
# 90 天資金需求（第 4 批｜使用者 2026-10-02 裁示④）
#   A｜已確認（Confirmed）＝固定月支出 × 3 ＋ 其他已確認清單 → **納入 Coverage**
#   B｜條件式（Conditional）＝押標金 240 萬（得標後才成立）→ **不進分母**，
#        不得因此觸發借款／質押／賣股；真正接案後才進行資金來源比較
#   公式：可動用現金 ÷ A 區（毛需求）。被動收入僅作參考，不得用來美化現金安全度。
# ════════════════════════════════════════════════════════════════════════════
def cash_need_90d(snap: dict) -> dict:
    """90 天資金需求（A 已確認／B 條件式）與覆蓋率；缺 SoT 即 raise，不猜。"""
    cfg = (snap or {}).get("cash_need_90d")
    if not isinstance(cfg, dict) or not isinstance(cfg.get("A_已確認"), dict):
        raise KeyError("snapshot.cash_need_90d 缺值 → 90 天需求無真值，拒絕判斷（2026-10-02 裁示④）")
    a_cfg = cfg["A_已確認"]
    months = float(a_cfg.get("固定月支出_月數") or 3)
    fixed = float(sot_monthly_expense(snap)) * months
    others = a_cfg.get("其他已確認") or []
    other_sum = 0.0
    for it in others:
        v = it.get("金額") if isinstance(it, dict) else it
        if isinstance(v, (int, float)):
            other_sum += float(v)
    total_a = fixed + other_sum
    avail = allowable_cash(snap)
    thr = float(cfg.get("門檻_pct") or 100)
    cov = (avail / total_a * 100.0) if total_a > 0 else None
    # 2026-10-02 使用者更正裁示：**不建立 B 區**。得標與否未定的款項（如押標金 240 萬）
    # 不屬 90 天已確認需求 → 不進分母、不顯示、不觸發任何動作，僅留存於 SoT 備註（不渲染）。
    passive = ((snap or {}).get("passive_income") or {}).get("monthly_dividend_total")
    return {
        "A_已確認": {"固定月支出_月額": float(sot_monthly_expense(snap)), "月數": months,
                     "固定月支出_合計": fixed, "其他已確認": others, "其他合計": other_sum,
                     "合計": total_a},
        "可動用": avail,
        "覆蓋率_pct": round(cov, 1) if isinstance(cov, (int, float)) else None,
        "門檻_pct": thr,
        "燈號": (None if cov is None else ("🟢 充足" if cov >= thr else "🔴 不足")),
        "被動收入_參考（不參與）": passive,
        "說明": "毛需求為 Gate；被動收入僅參考；未得標之條件式事件（如押標金）不屬 90 天需求，不進分母也不顯示",
        "source": "sot_targets.cash_need_90d（使用者 2026-10-02 裁示④）",
    }


def cash_need_90d_line(snap: dict) -> str:
    """決定卡／日報用單行文字（A 覆蓋率＋B 條件式標註）。"""
    try:
        d = cash_need_90d(snap)
    except Exception as e:
        return "90 天現金需求：無法判定（" + str(e) + "）"
    a = d["A_已確認"]["合計"]
    s = ("未來 90 天現金需求覆蓋率 <b>" + ("{:.1f}%".format(d["覆蓋率_pct"]) if d["覆蓋率_pct"] is not None else "—")
         + "</b>（可動用 " + format(d["可動用"], ",.0f") + " ÷ 已確認 " + format(a, ",.0f") + "；門檻 "
         + format(d["門檻_pct"], ",.0f") + "%)")
    return s


# ═══════════════════════════════════════════════════════════════
# PI 專業投資人｜雙軌模型（使用者 2026-10-04 裁決，規格 PI_DATA_LIFECYCLE_SPEC.md）
#   ① 財力軌（proxy vs 法規門檻）與 ② 資格軌（application／approval）**完全分離**。
#      資產達標 ≠ PI 已核准；只有 approval_status == "已核准" 可解鎖 Lombard／entry hard lock。
#   ② 門檻＝外部法規常數，唯一位置在本模組，**不進 snapshot、不 fail-closed**。
#   ③ 財力 proxy 為「本系統內部送件 readiness proxy」，**不等同**金融機構最終資格認定；
#      不得命名或對外宣稱為「法規認定資產」。
#   ④ proxy／gap／meets 一律**即時計算、不得落地儲存**
#      （避免再現 28,220,311 型 stale 假真值：落地值會隨資產變動而過期）。
#   ⑤ 頂層 snapshot.pi_status 與舊欄名「認列」已廢除。
# ═══════════════════════════════════════════════════════════════

PI_CONTAINER_KEY = "professional_investor"

# 金管會「專業投資人」自然人財力門檻（金融資產 3,000 萬元）──外部法規常數，唯一位置。
PI_REGULATORY_THRESHOLD_TWD = 30_000_000

# 兩軌狀態機（使用者 2026-10-04 裁決；application 4 態 + 終態「已完成」、approval 4 態＝共 9 值；
# 拒絕／失效不得塞回「未申請」）
PI_APPLICATION_STATES = ("未申請", "已送件", "補件中", "審核中", "已完成")
PI_APPROVAL_STATES = ("未核准", "已核准", "未通過", "失效")
PI_ALL_STATES = PI_APPLICATION_STATES + PI_APPROVAL_STATES


def pi_regulatory_threshold() -> int:
    """外部法規常數（專業投資人財力門檻）。不進 snapshot、不參與 fail-closed。"""
    return PI_REGULATORY_THRESHOLD_TWD


def pi_record(snap: dict) -> dict:
    """PI 唯一容器（snapshot.professional_investor）。缺值／狀態非法 → raise（fail-closed）。

    禁 `or {}`、禁預設「申請中」、禁由資產推導核准。
    """
    rec = (snap or {}).get(PI_CONTAINER_KEY)
    if not isinstance(rec, dict) or not rec:
        raise KeyError(
            f"snapshot 缺 {PI_CONTAINER_KEY} → PI 無真值，拒絕以預設值頂替"
            "（2026-10-04 PI 資料生命週期裁決；頂層 snapshot.pi_status／舊欄名「認列」已廢除）")
    for _k, _allowed in (("application_status", PI_APPLICATION_STATES),
                         ("approval_status", PI_APPROVAL_STATES)):
        _v = rec.get(_k)
        if not isinstance(_v, str) or not _v:
            raise KeyError(f"{PI_CONTAINER_KEY}.{_k} 缺值 → PI 狀態無真值，拒絕判斷")
        # 2026-10-04 CIO 審查：原用兩軌聯集（PI_ALL_STATES）驗證，會讓
        # approval_status="已完成" 這種跨軌值通過讀取驗證（語意污染）。改分軌驗證。
        if _v not in _allowed:
            raise KeyError(
                f"{PI_CONTAINER_KEY}.{_k}={_v!r} 非合法狀態（合法：{'／'.join(_allowed)}）"
                "→ 拒絕回退為「未申請」（禁 fail-open）")
    return rec


def pi_application_status(snap: dict) -> str:
    """送件流程狀態（未申請／已送件／補件中／審核中）。"""
    return pi_record(snap)["application_status"]


def pi_approval_status(snap: dict) -> str:
    """資格核准結果（未核准／已核准／未通過／失效）。"""
    return pi_record(snap)["approval_status"]


def pi_financial_asset_proxy(snap: dict) -> float:
    """PI 財力檢核口徑（內部 readiness proxy）＝證券＋基金＋保單＋現金（含存款）。

    口徑裁決：使用者 2026-10-04（含現金）。**即時計算、不落地**。
    本值為系統內部 proxy，不等同金融機構最終資格認定。
    """
    return (securities_total(snap) + funds_total(snap)
            + insurance_total(snap) + total_cash(snap))


def pi_gap_twd(snap: dict) -> float:
    """距財力門檻缺口（達標為 0）。僅為財力檢核，**不構成資格判定**。"""
    return max(0.0, float(PI_REGULATORY_THRESHOLD_TWD) - pi_financial_asset_proxy(snap))


def pi_meets_financial_threshold(snap: dict) -> bool:
    """財力 proxy 是否達門檻。**不得**用來推導 PI 已核准（第五測）。"""
    return pi_financial_asset_proxy(snap) >= float(PI_REGULATORY_THRESHOLD_TWD)


def pi_is_approved(snap: dict) -> bool:
    """PI hard lock 的唯一解鎖條件：approval_status == '已核准'。不得由資產推導。"""
    return pi_approval_status(snap) == "已核准"


# ── 質押事實 accessor（2026-10-04：professional_investor.deployment_plan 廢除後，
#    LTV／擔保池／借款金額的唯一來源。禁再由 PI 容器或寫死值推導）──────────────
def pledge_loan_twd(snap: dict) -> float:
    """實際動用額（＝snapshot.fund_pledge_loan；與 DB liabilities.pledge_loan 同源）。"""
    return float((snap or {}).get("fund_pledge_loan") or 0)


def pledge_collateral_market_value(snap: dict) -> float:
    """質押品市值：優先用 擔保池.合計（該筆質押專屬），退回國泰基金總市值。"""
    cp = (snap or {}).get("cathay_pledge_0911") or {}
    pool = cp.get("擔保池") or {}
    v = pool.get("合計") if isinstance(pool, dict) else None
    return float(v or (snap or {}).get("funds_cathay_market_value") or 0)


def pledge_ltv(snap: dict) -> float:
    """LTV＝實際動用 ÷ 質押品市值。無質押（任一為 0）→ 0.0。"""
    mv = pledge_collateral_market_value(snap)
    ln = pledge_loan_twd(snap)
    return (ln / mv) if (mv and ln) else 0.0


def mortgage_principal_cathay(snap: dict) -> float | None:
    """國泰（大義街）房貸本金權威鍵＝snapshot.mortgage_cathay。

    2026-10-04：原槓桿風控卡以 professional_investor.deployment_plan.total 讀取房貸本金，
    該容器隨 PI 收斂廢除後，該行退化成常量 12,000,000 fallback（假真值）。
    改為單一 accessor。缺值 → **None**（禁回退常量、禁退 0；呼叫端須明示缺值或略過該層）。
    語意邊界：**明確的 0 是「真的沒有房貸」**（真值存在）→ 回 0.0；只有缺鍵／空字串／
    無法解析（None、''、'abc'）才回 None。
    """
    v = (snap or {}).get("mortgage_cathay")
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def pledge_truth_present(snap: dict) -> bool:
    """質押事實是否具備真值（鍵存在、可解析、且質押品市值 > 0）。

    2026-10-04：質押 accessor（pledge_loan_twd／pledge_collateral_market_value）為
    「無質押 → 0」語意；缺鍵時也回 0，無法與「真的沒質押」區分 → 這是 fail-open 的縫。
    呼叫端要 fail-closed 時必須先問本函式，缺真值時顯示缺值、不得顯示 0 或估算。
    """
    s = snap or {}
    if "fund_pledge_loan" not in s:
        return False
    try:
        float(s.get("fund_pledge_loan"))
    except (TypeError, ValueError):
        return False
    return pledge_collateral_market_value(s) > 0


# ── 質押池逐池 LTV（2026-10-14 第 0 批 R1；使用者裁決 §0-R1）───────────────
# 裁決：①不可只新增欄位——須證明每個質押池 LTV **獨立判定**（各池分別判定，不加總平均）
#       ②門檻一律讀 thresholds_2026_0915.ltv分級_pct（禁硬編碼）
#       ③缺門檻或缺資料時 **不得默認綠燈**（fail-closed）
LTV_GRADE_KEYS = ("綠上限", "黃上限", "單池上限", "追繳")


def _finite(v):
    """有限數才回傳；其餘（None／''／'abc'／NaN／±Inf）回 None。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def ltv_grades(snap: dict) -> dict:
    """LTV 分級門檻（單一來源＝thresholds_2026_0915.ltv分級_pct）。

    任一鍵缺失／非數值／順序無效（需 0 < 綠上限 ≤ 單池上限 ≤ 黃上限 ≤ 追繳 ≤ 100）
    → 回 {}。呼叫端**必須**報「門檻不可得」，不得套用預設值、不得默認綠燈。
    """
    g = ((snap or {}).get(SOT_KEY) or {}).get("ltv分級_pct")
    if not isinstance(g, dict):
        return {}
    out = {}
    for k in LTV_GRADE_KEYS:
        v = _finite(g.get(k))
        if v is None:
            return {}
        out[k] = v
    if not (0 < out["綠上限"] <= out["單池上限"] <= out["黃上限"] <= out["追繳"] <= 100):
        return {}
    out["判定單位"] = str(g.get("判定單位")
                          or "各池分別判定（不加總平均；追繳看單池）")
    # 2026-11-24 裁決：解凍／恢復部署上限（選用鍵；缺→呼叫端回退綠上限）
    _cap = _finite(g.get("解凍上限"))
    if _cap is not None:
        out["解凍上限"] = _cap
    return out


def ltv_grade_of(ltv, grades: dict) -> str:
    """單池 LTV → 分級字串。門檻或 LTV 不可得 → 'unverified'（不得回綠燈）。

    ≥追繳 → 追繳｜≥黃上限 → 禁新增質押｜>單池上限 → 成數用滿｜≤綠上限 → 正常｜
    其餘（綠上限, 單池上限] → 觀察區

    2026-11-05 使用者裁決：50%（銀行核定成數）**不再當紅線**。8/15 把成數由 4 成拉到 5 成後，
    成數永久用滿 → 「超限」紅燈常駐等於噪音；真正的契約風險是維持率／追繳。
    因此 (綠上限, 黃上限) 全段降為 🟡 顯示，紅線只留 ≥黃上限（禁新增）與 ≥追繳。
    """
    if ltv is None or not grades:
        return "unverified"
    if ltv >= grades["追繳"]:
        return "追繳"
    if ltv >= grades["黃上限"]:
        return "禁新增質押"
    if ltv > grades["單池上限"]:
        return "成數用滿"
    if ltv <= grades["綠上限"]:
        return "正常"
    return "觀察區"


# (池名, 借款真值來源, 擔保品真值來源)
PLEDGE_POOLS = (
    ("國泰基金質押池", "fund_pledge_loan",
     "cathay_pledge_0911.擔保池.合計／funds_cathay_market_value"),
    ("券商質押池", "liabilities_build_up.券商質押", "（未建池別真值）"),
    ("保單借貸池", "policy_pledge_loan", "（未建池別真值）"),
)


def pledge_pools(snap: dict) -> list:
    """質押池逐池 LTV：每池獨立一列，**不得**以加總平均或取最大值代替逐池判定。

    回傳 list[dict]：{池名, 借款_twd, 擔保品市值_twd, ltv_pct, 分級, 真值, 說明,
                     借款來源, 擔保品來源}
    fail-closed：
      - 借款 > 0 但擔保品市值不可得／≤ 0 → 分級 'unverified'、真值 False
      - LTV 門檻不可得（ltv分級_pct 無效）→ 有借款的池一律 'unverified'
      - 借款不可得或 ≤ 0 → 分級 '無借款'、真值 True（該池確實無借款，非判定失敗）
    """
    s = snap or {}
    grades = ltv_grades(s)
    lb = s.get("liabilities_build_up") or {}
    rows = []
    for name, borrow_src, coll_src in PLEDGE_POOLS:
        if name.startswith("國泰"):
            borrow = _finite(s.get("fund_pledge_loan"))
            coll = _finite(pledge_collateral_market_value(s))
        elif name.startswith("券商"):
            borrow = _finite(lb.get("券商質押"))
            coll = None
        else:
            borrow = _finite(s.get("policy_pledge_loan"))
            coll = None

        row = {"池名": name, "借款_twd": borrow, "擔保品市值_twd": coll,
               "ltv_pct": None, "分級": "unverified", "真值": False, "說明": "",
               "借款來源": borrow_src, "擔保品來源": coll_src}

        if borrow is None or borrow <= 0:
            row["分級"], row["真值"] = "無借款", True
            row["說明"] = "無借款（不判定）"
            rows.append(row)
            continue

        if coll is None or coll <= 0:
            row["說明"] = ("借款 > 0 但擔保品市值不可得 → 無法判定"
                           "（fail-closed：不得默認綠燈、不得估算）")
            rows.append(row)
            continue

        row["ltv_pct"] = round(borrow / coll * 100, 2)
        row["真值"] = True
        if not grades:
            row["真值"] = False
            row["說明"] = ("LTV 門檻不可得（thresholds_2026_0915.ltv分級_pct）"
                           "→ 無法分級（不得默認綠燈）")
        else:
            row["分級"] = ltv_grade_of(row["ltv_pct"], grades)
            if row["分級"] == "觀察區":
                row["說明"] = ("介於綠上限與單池上限之間（未用滿成數；"
                               "門檻未定義動作，只顯示不升級）")
        rows.append(row)
    return rows


# ══════════════════════════════════════════════════════════════════════════
# 限額模式（v2-20261201｜使用者 2026-12-01 三次裁決定稿）
#   目標：讓系統「能有限度管理風險，但不能自行取得交易授權」
#   四態：FROZEN｜ACTIVE_LIMITED｜SUSPENDED｜SUSPENDED_CLEARED
#   嚴格版：暫停後即使條件解除也不得自動恢復買進，須重新人工授權＋新 grant_id
# ══════════════════════════════════════════════════════════════════════════
BLP_KEY = "buy_limit_policy"
TOKEN_KEY = "manual_unfreeze_token"
BUY_STATES = ("FROZEN", "ACTIVE_LIMITED", "SUSPENDED", "SUSPENDED_CLEARED")
POOL_STALE_DAYS = 7


def buy_limit_policy(snap: dict) -> dict:
    """讀限額參數（snapshot 為唯一真值，不寫死於程式）。缺鍵 → fail-closed。"""
    p = (snap or {}).get(BLP_KEY)
    if not isinstance(p, dict) or not p:
        return {"state": "FROZEN", "授權等級": "none", "月額度_twd": 0.0,
                "單筆上限_twd": 0.0, "月批數上限": 0, "period": None,
                "月累計_used_twd": 0.0, "月批數_used": 0,
                "機會額度_twd": 0.0, "機會額度_LTV上限_pct": 0.0,
                "機會額度_locked": True, "回凍_LTV_pct": 0.0,
                "基準池值": None, "基準日": None, "_缺鍵": True}
    return p


def pledge_data_health(snap: dict) -> list:
    """R4 資料健康檢查：回傳問題清單（空＝健康）。任一項有問題即 fail-closed。"""
    errs = []
    pool = snap.get("funds_cathay")
    tr = ((snap.get("cathay_pledge_0911") or {}).get("擔保池_來源追溯") or {})
    items = {k: v for k, v in tr.items()
             if isinstance(v, dict) and not str(k).startswith("_")}
    try:
        pool_f = float(pool or 0)
    except Exception:
        pool_f = 0.0
    if pool_f <= 0:
        errs.append("缺 funds_cathay")
    if not items:
        errs.append("缺 擔保池_來源追溯")
    else:
        tot = 0.0
        for n, v in items.items():
            try:
                tot += float(v.get("金額") or 0)
            except Exception:
                errs.append(f"{n} 金額無法解析")
            if not v.get("來源") or not v.get("更新日"):
                errs.append(f"{n} 缺來源／更新日")
        if abs(tot - pool_f) > 1:
            errs.append(f"Σ成分 {tot:,.0f} ≠ 池 {pool_f:,.0f}")
    d = (((snap.get("cathay_pledge_0911") or {}).get("擔保池") or {}).get("資料日")
         or (snap.get("cathay_pledge_0911") or {}).get("資料日")
         or (snap.get("cathay_pledge_0911") or {}).get("as_of"))
    if not d:
        errs.append("缺池值資料日")
    else:
        try:
            from datetime import date as _d, datetime as _dt
            _dd = _dt.fromisoformat(str(d)[:10]).date()
            age = (_d.today() - _dd).days
            if age > POOL_STALE_DAYS:
                errs.append(f"池值資料 {str(d)[:10]} 已 {age} 天（>{POOL_STALE_DAYS}）")
        except Exception:
            errs.append(f"池值資料日無法解析：{d}")
    return errs


def buy_limit_suspend_reasons(snap: dict, policy: dict | None = None) -> list:
    """風控暫停條件 R1～R4（任一成立即禁止新增買進）。"""
    pol = policy if isinstance(policy, dict) else buy_limit_policy(snap)
    out = []
    try:
        ltv = pledge_ltv_detail(snap)
        v = round(float(ltv["LTV_pct"]), 2)
        thr = round(float(pol.get("回凍_LTV_pct") or 0), 2)
        if thr > 0 and v >= thr:
            out.append(f"R1 LTV {v:.2f}% ≥ 回凍線 {thr:.2f}%")
    except Exception as e:
        out.append(f"R1 LTV 無法計算（{type(e).__name__}）")
    # R2（2026-12-07 裁決 C｜fail-closed）：基準未建立不得「靜默跳過」。
    # 舊版 `if base:` 在基準為 None／0 時直接略過 → 風控基準不存在卻顯示可買進（空轉）。
    # 現行：基準缺失／≤0／不可解析、池值不可取得 → 一律列入暫停原因（禁止新增買進）。
    try:
        base_raw = pol.get("基準池值")
        if base_raw is None or base_raw == "":
            out.append("R2 基準池值缺失（fail-closed：風控基準未建立，禁止新增買進）")
        else:
            base = float(base_raw)
            if base <= 0:
                out.append("R2 基準池值缺失（fail-closed：風控基準未建立，禁止新增買進）")
            else:
                try:
                    pool = float(snap.get("funds_cathay") or 0)
                except (TypeError, ValueError):
                    pool = 0.0
                if pool <= 0:
                    out.append("R2 池值無法取得（fail-closed）")
                elif pool < base * 0.98:
                    out.append(f"R2 池 {pool:,.0f} < 基準 {base:,.0f}×0.98")
    except Exception:
        out.append("R2 基準池值無法解析（fail-closed）")
    # R3（2026-12-03 裁決 A｜superseded_by=2026-12-03-A）：
    # US30Y 由「硬暫停條件（SUSPENDED）」降為「風險警示（advisory）」。
    # 理由：2026-10-14 v1.2 已定「殖利率不單獨否決台股」；v2-20261201 再把 R3 升為
    # SUSPENDED，實務上等於讓 5.30% 成為無限期全面凍結開關，與 12/03 裁決衝突。
    # 長天期債券「新增買單凍結」仍由 us30y_monitor.RED_LINE 獨立負責，本處不動。
    # 編號 R3 保留（不重編），僅改處置層級，避免既有紀錄對不上。
    out += [f"R4 {e}" for e in pledge_data_health(snap)]
    return out


def unfreeze_token_check(snap: dict, policy: dict | None = None) -> tuple:
    """驗證解凍 token 是否有效（嚴格版：暫停後舊 token 一律作廢）。"""
    pol = policy if isinstance(policy, dict) else buy_limit_policy(snap)
    tk = (snap or {}).get(TOKEN_KEY)
    if not isinstance(tk, dict) or not tk.get("grant_id"):
        return (False, "缺解凍 token")
    if tk.get("invalidated_at"):
        return (False, f"token 已作廢（{tk.get('invalidated_at')}）")
    for k in ("授權人", "授權時間", "理由"):
        if not tk.get(k):
            return (False, f"token 缺欄位：{k}")
    if tk.get("mode") not in (None, "limited", "full"):
        return (False, f"token mode 非法：{tk.get('mode')}")
    active = pol.get("active_grant_id")
    if active and tk["grant_id"] != active:
        return (False, "token 與 active_grant_id 不一致")
    return (True, "")


def us30y_advisory(snap: dict) -> dict:
    """US30Y 風險警示（2026-12-03 裁決 A）：只顯示、不阻擋買進。

    與 2026-10-14 v1.2 的「宏觀風險警示」語意一致；差別只在不再進入
    buy_limit_suspend_reasons，因此不會把 state 打成 SUSPENDED。
    """
    ug = (snap or {}).get("us30y_gate") or {}
    try:
        rv = float(ug.get("value") or 0)
    except (TypeError, ValueError):
        rv = 0.0
    try:
        streak = int(ug.get("red_line_streak_days") or ug.get("red_line_streak") or 0)
    except (TypeError, ValueError):
        streak = 0
    red, watch = 5.30, 5.20
    hit = bool(rv and rv >= red)
    return {
        "警示": bool(rv and rv >= watch),
        "級別": ("紅線警示" if hit else ("貼線觀察" if (rv and rv >= watch) else "正常")),
        "US30Y": round(rv, 3) if rv else None,
        "紅線": red,
        "連續天數": streak,
        "訊息": (f"US30Y {rv:.3f}% ≥ 紅線 {red:.2f}%（連續 {streak} 日）→ 風險警示；"
                 "不阻擋買進，但禁止新增長天期債券" if hit else
                 f"US30Y {rv:.3f}% < 紅線 {red:.2f}%"),
        "處置": "advisory_only（裁決 A：不得作為全面凍結開關）",
        "source": "sot_targets.us30y_advisory（2026-12-03 裁決 A）",
    }


def buy_limit_state(snap: dict) -> dict:
    """四態解析的唯一入口（唯讀）。回傳 state／原因／額度／機會額度。

    規則：
      frozen=true → FROZEN（治理層絕對優先，不得被 state 覆寫）
      任一 R1–R4 → SUSPENDED（立即禁止新增買進）
      條件解除 → SUSPENDED_CLEARED（不得自動恢復買進）
      SUSPENDED_CLEARED 只有取得有效新 token 且 policy.state=ACTIVE_LIMITED 才回 ACTIVE_LIMITED
    """
    pol = buy_limit_policy(snap)
    mf = manual_freeze_state(snap)
    reasons = buy_limit_suspend_reasons(snap, pol)
    declared = str(pol.get("state") or "FROZEN")
    if declared not in BUY_STATES:
        declared = "FROZEN"
    state, note = None, ""
    if mf.get("frozen"):
        state = "FROZEN"
        note = "人工凍結生效（治理層），買進授權 false"
    elif reasons:
        state = "SUSPENDED"
        note = "；".join(reasons)
    else:
        ok, tmsg = unfreeze_token_check(snap, pol)
        if declared in ("SUSPENDED", "SUSPENDED_CLEARED"):
            state = "SUSPENDED_CLEARED"
            note = "暫停條件已解除，待人工授權恢復（須新 grant_id）"
        elif not ok:
            state = "SUSPENDED_CLEARED"
            note = f"無有效解凍 token（{tmsg}）→ 待人工授權"
        else:
            state = "ACTIVE_LIMITED"
            note = "限額模式生效"
    from datetime import date as _d
    period_now = _d.today().strftime("%Y-%m")
    same_period = (str(pol.get("period") or "") == period_now)
    used = float(pol.get("月累計_used_twd") or 0) if same_period else 0.0
    batch = int(pol.get("月批數_used") or 0) if same_period else 0
    month_cap = float(pol.get("月額度_twd") or 0)
    per_cap = float(pol.get("單筆上限_twd") or 0)
    batch_cap = int(pol.get("月批數上限") or 0)
    remain = max(month_cap - used, 0.0)
    single = min(remain, per_cap)
    if batch >= batch_cap or remain < 1:
        single = 0.0
    # ── 週層限制（2026-12-03 裁決 A）：10/14 v1.1 週額度與 v2 月額度併存，取最嚴 ──
    week_cap = float(pol.get("週額度_twd") or 0) or 100000.0      # 政策：每週 100,000
    week_batch_cap = int(pol.get("週筆數上限") or 0) or 2          # 政策：每週 2 筆
    per_policy_cap = float(pol.get("單筆政策上限_twd") or 0) or 50000.0  # 政策：單筆 50,000
    try:
        _iso = _d.today().isocalendar()
        week_now = f"{_iso[0]}-W{_iso[1]:02d}"
    except Exception:
        week_now = ""
    week_same = bool(week_now) and str(pol.get("週期") or "") == week_now
    week_used = float(pol.get("週累計_used_twd") or 0) if week_same else 0.0
    week_batch = int(pol.get("週批數_used") or 0) if week_same else 0
    week_remain = max(week_cap - week_used, 0.0)
    week_batch_remain = max(week_batch_cap - week_batch, 0)
    # 四層取最嚴：月剩餘、月單筆上限、政策單筆上限、週剩餘
    single = min(single, per_policy_cap, week_remain)
    if week_batch_remain <= 0 or week_remain < 1:
        single = 0.0
    batch_avail = min(max(batch_cap - batch, 0), week_batch_remain)
    limit_layers = [
        {"層級": "政策單筆上限", "上限": per_policy_cap, "已用": None, "剩餘": per_policy_cap},
        {"層級": "系統單筆上限", "上限": per_cap, "已用": None, "剩餘": per_cap},
        {"層級": "週額度", "上限": week_cap, "已用": week_used, "剩餘": week_remain},
        {"層級": "月額度（12 月保留）", "上限": month_cap, "已用": used, "剩餘": remain},
        {"層級": "週筆數", "上限": week_batch_cap, "已用": week_batch, "剩餘": week_batch_remain},
        {"層級": "月批數", "上限": batch_cap, "已用": batch, "剩餘": max(batch_cap - batch, 0)},
    ]
    active = (state == "ACTIVE_LIMITED")
    if not active:
        single = 0.0
    opp = {"可用": False, "額度": 0.0, "原因": []}
    try:
        v = round(float(pledge_ltv_detail(snap)["LTV_pct"]), 2)
        ocap = float(pol.get("機會額度_twd") or 0)
        ol = float(pol.get("機會額度_LTV上限_pct") or 0)
        base = pol.get("基準池值")
        pool = float(snap.get("funds_cathay") or 0)
        tw = float(((snap.get("penetration") or {}).get("actual_pct") or {})
                   .get("台股市值型成長") or 0)
        why = []
        if pol.get("機會額度_locked"):
            why.append("已鎖定（須下次人工授權）")
        if not active:
            why.append(f"state={state}")
        if ol <= 0 or v >= ol:
            why.append(f"LTV {v:.2f}% 未低於 {ol:.2f}%")
        if not base:
            why.append("缺基準池值")
        elif pool < float(base):
            why.append("池值低於基準")
        if tw >= 13.0:
            why.append(f"台股穿透 {tw:.1f}% ≥13%")
        opp["額度"] = ocap if not why else 0.0
        opp["可用"] = (not why) and ocap > 0
        opp["原因"] = why
    except Exception as e:
        opp["原因"] = [f"機會額度無法計算（{type(e).__name__}）"]
    return {
        "state": state,
        "授權等級": ("limited" if active else "none"),
        "理由": note,
        "suspend_reasons": reasons,
        "declared_state": declared,
        "period": period_now,
        "period_match": same_period,
        "月額度": month_cap,
        "月累計": used,
        "月剩餘": remain,
        "批數已用": batch,
        "批數上限": batch_cap,
        "批數可下": batch_avail,
        "單筆上限": per_cap,
        "單筆可下": round(single),
        "單筆政策上限": per_policy_cap,
        "生效單筆上限": round(min(single, per_policy_cap, per_cap)),
        "週期": week_now,
        "週額度": week_cap,
        "週累計": week_used,
        "週剩餘": week_remain,
        "週筆數上限": week_batch_cap,
        "週筆數已用": week_batch,
        "週筆數可下": week_batch_remain,
        "限制明細": limit_layers,
        "advisory": us30y_advisory(snap),
        "機會額度": opp,
        "frozen": bool(mf.get("frozen")),
        "語意": "限額模式＝能有限度管理風險，但不能自行取得交易授權；暫停解除不等於恢復買進",
        "source": "sot_targets.buy_limit_state（v2-20261201）",
    }


def set_buy_limit_state(snap: dict, state: str, by: str, reason: str,
                        at: str | None = None, grant_id: str | None = None) -> dict:
    """buy_limit_policy.state 的唯一寫入者（回傳新 dict，不直接寫檔）。

    禁止：frozen=true 時設為 ACTIVE_LIMITED（治理層絕對優先）。
    進入 SUSPENDED 時作廢現行 token（嚴格版：恢復須新 grant_id）。
    """
    if state not in BUY_STATES:
        raise ValueError(f"非法 state：{state}（限 {'/'.join(BUY_STATES)}）")
    from datetime import datetime as _dt
    ts = at or _dt.now().astimezone().isoformat(timespec="seconds")
    tk_old = dict((snap.get(TOKEN_KEY) or {}))
    if state == "ACTIVE_LIMITED" and tk_old.get("invalidated_at"):
        raise ValueError("token 已作廢，須先核發新 grant_id")
    if state == "ACTIVE_LIMITED" and manual_freeze_state(snap).get("frozen"):
        raise ValueError("frozen=true：不得設為 ACTIVE_LIMITED（須先人工解凍）")
    pol = dict(buy_limit_policy(snap))
    pol["state"] = state
    pol["授權等級"] = ("limited" if state == "ACTIVE_LIMITED" else "none")
    pol["最後變更"] = {"state": state, "by": by, "at": ts, "reason": reason}
    if grant_id:
        pol["active_grant_id"] = grant_id
    if state == "SUSPENDED" and tk_old:
        tk_old["invalidated_at"] = ts
        tk_old["invalidated_reason"] = reason
    return {"policy": pol, "token": tk_old or None}


# ─────────────────────────────────────────────────────────────────────────────
# 2026-12-02：第一金保單基金識別「單一真相來源」
#
# 事故：snapshot 同時存在兩套真相 ——
#   · insurance_label_b = 「第一金 M&G入息基金A(美元避險月配) 100%（IDXX，11/20 淨值 9.8507）」（舊）
#   · firstjin_detail.current_fund = FJXX 摩根多重收益（2026-11-26 送出轉換、T+4 12/02 生效，
#     2026-12-01 截圖確認已完成）
# 四支讀取端（build_audit_dashboard / build_adaptive / monthly_report / run_daily）各自挑一個欄位，
# 導致同一事實出現兩種顯示。本函式是唯一入口：current_fund 優先，legacy 只在缺資料時使用且必須標註。
# 鐵則：不得為了顯示好看而回退到 legacy；找不到就回 missing，由呼叫端顯示異常。
def firstjin_fund(snap: dict) -> dict:
    """回傳第一金保單基金的識別資訊（單一真相來源）。

    回傳 dict：code / name / short / display / since / as_of / source
    source ∈ {current_fund, firstjin_fund_name, legacy, missing}
    """
    _s = snap or {}
    _d = _s.get("firstjin_detail") or {}
    _cf = _d.get("current_fund") or {}
    _code = str(_cf.get("code") or "").strip()
    _name = str(_cf.get("name") or "").strip()
    _as_of = _d.get("as_of") or _d.get("last_update")
    if _code or _name:
        if "多重收益" in _name:
            _short = "摩根多重收益"
        else:
            _short = _name.split("(")[0].split("（")[0].split("-")[0].strip()
        _display = " ".join(x for x in ("第一金", _code, _short, "100%") if x)
        return {"code": _code, "name": _name, "short": _short, "display": _display,
                "since": _cf.get("since"), "as_of": _as_of, "source": "current_fund"}
    _fn = str(_s.get("firstjin_fund_name") or "").strip()
    if _fn:
        return {"code": _fn.split("-")[0].strip(), "name": _fn, "short": _fn,
                "display": _fn.split("（")[0].strip(),
                "since": _d.get("as_of"), "as_of": _as_of, "source": "firstjin_fund_name"}
    _lg = str(_s.get("insurance_label_b") or "").strip()
    if _lg:
        return {"code": "", "name": _lg, "short": _lg,
                "display": _lg.split("（")[0].strip(),
                "since": None, "as_of": _as_of, "source": "legacy"}
    return {"code": "", "name": "", "short": "", "display": "第一金保單",
            "since": None, "as_of": _as_of, "source": "missing"}


def firstjin_label(snap: dict) -> str:
    """報告用單行標籤；legacy／missing 一律明示，不得靜默沿用舊基金名。"""
    _f = firstjin_fund(snap)
    if _f["source"] == "legacy":
        return f"{_f['display']}（⚠️ legacy 標籤：未取得 current_fund）"
    if _f["source"] == "missing":
        return "第一金保單（⚠️ 基金識別缺失）"
    return _f["display"]

# ─────────────────────────────────────────────────────────────────────────────
# 2026-12-23 使用者裁示：250 萬現金目標單一基準（unrestricted_cash）
# 政策檔：data/cash_target_policy_20261223.json（禁寫死目標值；缺檔回預設 2,500,000）
# 規則：指定款不計入達標金額；總現金（cash_layers.cash_total）保留獨立、不得刪除。
# 所有報告（日報／儀表板／標案現金線／pending 卡片）一律呼叫 cash_target_progress()。
# ─────────────────────────────────────────────────────────────────────────────
CASH_TARGET_250_DEFAULT = 2_500_000.0


def cash_target_policy() -> dict:
    """讀 250 萬目標政策檔（data/cash_target_policy_20261223.json）；缺檔回預設。"""
    _p = Path(__file__).resolve().parent / "data" / "cash_target_policy_20261223.json"
    _d = {}
    try:
        _d = json.loads(_p.read_text(encoding="utf-8")) or {}
    except Exception:
        _d = {}
    _t = _d.get("target")
    return {"target": float(_t) if _t else CASH_TARGET_250_DEFAULT,
            "basis": _d.get("basis") or "unrestricted_cash",
            "authorized": _d.get("authorized_by") or "使用者 2026-12-23 Telegram 裁示",
            "source": _p.name if _d else "default"}


def cash_target_progress(snap: dict) -> dict:
    """250 萬達標進度 —— 基準讀政策檔 data/cash_target_policy_20261223.json 的 basis。

    - basis == "cash_total"        → current = cash_layers.cash_total（2026-12-28 使用者裁決 B：總現金基準）
    - basis == "unrestricted_cash" → current = cash_layers.unrestricted_cash（12/23 裁示，已被 12/28 B 取代）
    可動用／指定款 一律並列回傳（不得只呈現進度百分比，避免把不能花的錢讀成達標）。
    """
    snap = snap or {}
    pol = cash_target_policy()
    target = pol["target"]
    basis = pol.get("basis") or "unrestricted_cash"
    cl = snap.get("cash_layers") or {}
    total = float(cl.get("cash_total") or 0)
    unres = float(cl.get("unrestricted_cash") or 0)
    restricted = float(((cl.get("restricted_cash") or {}).get("total")) or 0)
    cur = total if basis == "cash_total" else unres
    other = unres if basis == "cash_total" else total
    gap = max(0.0, target - cur)
    _label = "現金總額" if basis == "cash_total" else "可動用現金"
    _olabel = "可動用" if basis == "cash_total" else "現金總額"
    return {"target": target,
            "current": cur,
            "pct": round(cur / target * 100.0, 1) if target else None,
            "gap": gap,
            "met": cur >= target,
            "basis": basis,
            "basis_label": _label,
            "cash_total": total,
            "unrestricted_cash": unres,
            "restricted_excluded": restricted,
            "並列": {"基準": _label, "基準值": round(cur),
                    _olabel: round(other),
                    "可動用": round(unres),
                    "指定款": round(restricted)},
            "policy": pol,
            "note": (f"達標判定＝{_label}（{cur:,.0f}／{target:,.0f}）；"
                     f"並列 可動用 {unres:,.0f}、指定款 {restricted:,.0f}")}


# ── LTV ≥ 52.8% 觸發式還本 30 萬：資金順序＋安全限制（2026-12-23 裁示）──
# ① dispatchable 優先 ② 不足才考慮指定款 ③ 不得動用 700,000 生活安全底線
# ④ 20 萬房貸指定款不得自動挪用 ⑤ 資金不足 → 停止自動還本、重新裁決
REPAY_FORBIDDEN_RESTRICTED = ("洲際W 房貸預繳", "房貸預繳", "房貸")


def pledge_repay_funding(snap: dict, amount: float = 300000.0, policy_path=None) -> dict:
    """依 2026-12-23 裁示驗證 30 萬還本的資金來源；不足即停止（不得無條件授權）。

    規則（2026-12-23 裁示第 2 項・有條件同意）：
      ① 自由調度資金（可動用 − 生活底線 − 房貸水位保留）優先且為唯一自動財源
      ② 不足時「只列示」指定款可用額 → 不得自動挪用（含 200,000 房貸指定款永久排除）
      ③ 不得動用 700,000 生活安全底線
      ④ 資金不足 → 停止自動還本、重新提交裁決
      ⑤ 水位政策檔缺失 → fail-closed（不回退預設值）
    """
    snap = snap or {}
    cl = snap.get("cash_layers") or {}
    cur = float(cl.get("unrestricted_cash") or 0)
    floor = float(snap.get("cash_floor") or 700000)
    _p = Path(policy_path) if policy_path is not None else (
        Path(__file__).resolve().parent / "data" / "cash_policy_20261210.json")
    _wl = None
    try:
        _cp = json.loads(_p.read_text(encoding="utf-8"))
        _wr = _cp.get("waterline_reserve") or {}
        _t = _wr.get("total")
        if _t is None:
            _t = sum(float(i.get("reserve") or 0) for i in (_wr.get("items") or []) if isinstance(i, dict))
        _wl = float(_t)
    except Exception:
        _wl = None
    if _wl is None:
        return {"amount": amount, "allowed": False, "shortfall": amount,
                "stop_reason": "缺 cash_policy_20261210.json 水位政策 → 無法驗證自由調度，停止自動還本（fail-closed）",
                "dispatchable": None, "cash_floor": floor,
                "from_dispatchable": 0.0, "from_restricted": 0.0, "restricted_available": 0.0,
                "policy_missing": True,
                "rule": "dispatchable 優先→不足即停止（不得破底線、不得自動挪用指定款）"}
    dispatchable = max(0.0, cur - floor - _wl)
    restricted_available = 0.0
    for it in ((cl.get("restricted_cash") or {}).get("明細") or []):
        label = f"{it.get('項目','')}{it.get('簡稱','')}"
        if any(k in label for k in REPAY_FORBIDDEN_RESTRICTED):
            continue  # 房貸指定款不得自動挪用
        if "已清償" in str(it.get("狀態") or ""):
            continue  # 歷史已清償列不計
        try:
            restricted_available += float(it.get("金額") or 0)
        except Exception:
            pass
    from_dispatch = min(amount, dispatchable)
    shortfall = max(0.0, amount - from_dispatch)
    return {"amount": amount, "dispatchable": dispatchable, "cash_floor": floor,
            "from_dispatchable": from_dispatch, "from_restricted": 0.0,
            "restricted_available": restricted_available,
            "shortfall": shortfall,
            "allowed": shortfall <= 0,
            "policy_missing": False,
            "stop_reason": ("資金不足 → 停止自動還本、重新提交裁決（指定款僅列示、不自動挪用）"
                            if shortfall > 0 else ""),
            "rule": "dispatchable 優先；不足即停止（不得破 700,000 生活底線、不得自動挪用指定款）"}
