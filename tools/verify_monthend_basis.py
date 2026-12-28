#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/verify_monthend_basis.py — 驗證「月初基準」口徑（2026-12-10 事故回歸測試）

事故：dragon_assets.db 為 32 天滾動窗，月初查上月底落空時 `_db_asset_on` 靜默退回窗內最早一筆
      → 2026-11 期初被當成 11-09，11/01–11/08 帳面 -481,514 整段漏計；
      月份統計顯示 -577,777，實際應為 -1,059,291（含 11/06 華航買進 21,100 的資金流調整）。
修法：performance_core 期初/期末優先序＝db 精確日 → 月底真值（data/monthend_truth.json）
      → 校正檔月初市值 → db 非精確日（並標缺口天數）；所有呼叫端統一注入 monthend_truth.load()。

檢查項（任一 FAIL 即 exit 1）：
  C1 月底真值自檢：每筆四桶和 == total，且含 source
  C2 期初來源：2026-08 起每個閉月 mv0_source/mv1_source 不得是「db(非精確日)」且 gap>0
  C3 11 月回歸：core 算出 net 必須等於「三類帳面 + 資金流 + 配息 − 手續費」手算值
  C4 跨報表一致：mtd_data.json 月份統計 vs performance_monthly.html payload，同月 net 必須相等
  C5 期初天數：11 月期初 asof 必須是 2026-10-31（不得為 11-09）

用法：python tools/verify_monthend_basis.py [--quiet]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

FAIL: list[str] = []
WARN: list[str] = []


def fail(msg: str) -> None:
    FAIL.append(msg)


def warn(msg: str) -> None:
    WARN.append(msg)


def c1_monthend_selfcheck() -> dict:
    import monthend_truth
    me = monthend_truth.load(refresh=True)
    if not me:
        fail("C1 月底真值為空（data/monthend_truth.json 缺失或無 months）")
        return {}
    for day, v in sorted(me.items()):
        if not isinstance(v, dict):
            fail(f"C1 {day} 不是物件")
            continue
        try:
            s = sum(float(v[k]) for k in ("cash", "securities", "insurance", "funds"))
        except (KeyError, TypeError, ValueError):
            fail(f"C1 {day} 缺四桶欄位")
            continue
        tot = float(v.get("total") or 0)
        if abs(s - tot) > 1:
            fail(f"C1 {day} 四桶和 {s:,.0f} ≠ total {tot:,.0f}")
        if not v.get("source"):
            warn(f"C1 {day} 無 source 註記")
    return me


def c2_c3_c5_core(me: dict) -> None:
    import performance_core as pc
    adj = json.loads((BASE / "investment_performance_adjust.json").read_text(encoding="utf-8"))
    snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    db = sqlite3.connect(str(BASE / "dragon_assets.db"))
    try:
        months = [k for k in sorted(adj) if len(k) == 7 and k[4] == "-"]
        h = pc.monthly_history(months, snap=snap, adjust_all=adj, db=db, monthend=me)
        by = {m["month"]: m for m in h.get("months", [])}
        # C2：閉月不得落在「非精確 db 且 gap>0」
        # 2026-12-28 修：C2 只管「已閉月」。當月（月結日未到）期末日必然是
        #   db 最新一列（gap = 距月底天數，如 12/28 基準日 → gap 3）→ 這是
        #   正常現象不是基準偏移，卻每天讓 sync_all 第 51/52 步 fail-closed
        #   中斷（整個 12 月都擋）。判準＝當月跳過，其餘閉月照驗。
        _cur_ym = dt.date.today().strftime("%Y-%m")
        for mk, m in by.items():
            if mk == _cur_ym:
                continue
            for side in ("mv0", "mv1"):
                if str(m.get(f"{side}_source") or "").startswith("db(非精確日)") and (m.get(f"{side}_gap_days") or 0) > 0:
                    fail(f"C2 {mk} {side} 使用非精確日 {m.get(f'{side}_asof')}，缺口 {m.get(f'{side}_gap_days')} 天")
        # C5：11 月期初必須是 10-31
        m11 = by.get("2026-11")
        if m11 is None:
            warn("C5 無 2026-11（校正檔缺該月）")
        else:
            if m11.get("mv0_asof") != "2026-10-31":
                fail(f"C5 2026-11 期初 asof={m11.get('mv0_asof')}，應為 2026-10-31")
            # C3：用 rows 手算核對 net（不硬編數字）
            gross = sum(float(r.get("gross") or 0) for r in m11["rows"])
            inv = sum(float(r.get("invest") or 0) for r in m11["rows"])
            upd = sum(float(r.get("upd") or 0) for r in m11["rows"])
            fin = sum(float(r.get("flow_in") or 0) for r in m11["rows"])
            fout = sum(float(r.get("flow_out") or 0) for r in m11["rows"])
            div = sum(float(r.get("div") or 0) for r in m11["rows"])
            fee = sum(float(r.get("fee") or 0) for r in m11["rows"])
            hand = gross - inv - upd + fout - fin + div - fee - float(m11.get("interest") or 0)
            if abs(hand - float(m11["net"])) > 1:
                fail(f"C3 2026-11 net {m11['net']:,.0f} ≠ 手算 {hand:,.0f}")
            if abs(gross) < 1:
                fail("C3 2026-11 帳面變化為 0（期初/期末未接上）")
            print(f"  ℹ️ 2026-11 期初 {m11.get('mv0_asof')}（{m11.get('mv0_source')}）→ 期末 {m11.get('mv1_asof')}"
                  f"｜帳面 {gross:+,.0f}｜net {float(m11['net']):+,.0f}")
    finally:
        db.close()


def c4_cross_report() -> None:
    try:
        mtd = json.loads((BASE / "mtd_data.json").read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        fail(f"C4 讀不到 mtd_data.json：{e}")
        return
    mtd_by = {m["month"]: float(m.get("net") or 0) for m in (mtd.get("months") or [])}
    try:
        h = (BASE / "performance_monthly.html").read_text(encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        fail(f"C4 讀不到 performance_monthly.html：{e}")
        return
    # payload 內嵌 JSON：抓 "month":"YYYY-MM" 後最近的 "net":值（同物件內）
    pm_by = {}
    for m in re.finditer(r'"month"\s*:\s*"(\d{4}-\d{2})"', h):
        seg = h[m.end():m.end() + 1200]
        nm = re.search(r'"net"\s*:\s*(-?[\d.]+)', seg)
        if nm:
            pm_by[m.group(1)] = float(nm.group(1))
    common = sorted(set(mtd_by) & set(pm_by))
    if not common:
        fail("C4 兩份報表沒有共同月份可比對（payload 解析失敗？）")
    for mk in common:
        if abs(mtd_by[mk] - pm_by[mk]) > 1:
            fail(f"C4 {mk} 月份統計 {mtd_by[mk]:,.0f} ≠ 績效頁 {pm_by[mk]:,.0f}")
    print(f"  ℹ️ 跨報表比對 {len(common)} 個月：{'、'.join(common)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    me = c1_monthend_selfcheck()
    if me:
        c2_c3_c5_core(me)
    c4_cross_report()
    print()
    if FAIL:
        print(f"❌ FAIL {len(FAIL)} 項")
        for f in FAIL:
            print(f"   - {f}")
        for w in WARN:
            print(f"   ⚠️ {w}")
        return 1
    if WARN and not a.quiet:
        for w in WARN:
            print(f"   ⚠️ {w}")
    print(f"✅ PASS（月底基準口徑一致｜FAIL 0／WARN {len(WARN)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
