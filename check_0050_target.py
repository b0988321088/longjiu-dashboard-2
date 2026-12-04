#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_0050_target.py — 0050 到價通知（2026-12-04 建立）

使用者指示（2026-12-04）：
    「等 0050 那些股票上來了我在賣掉再來做調整，目前先維持，
      幫我監控一下，等 0050 100 塊的時候再通知我。」
    → 台股部位不主動調整；0050 收盤 ≥ 100 時通知，屆時才討論賣出。

設計原則：
  1. 靜默優先：未觸發完全不輸出（no_agent cron 無 stdout = 不發 TG、零打擾）
  2. 官方價優先：TWSE STOCK_DAY（月檔最後一筆收盤）；Yahoo 僅備援
  3. 一次性警報 + 滯回：觸發後 armed=false，跌回 target-hysteresis 才重新武裝，
     避免連續多日重複通知
  4. 抓價失敗不裝死也不連環吵：每日最多一行警告

用法：
    python check_0050_target.py            # cron 模式（靜默）
    python check_0050_target.py --now      # 手動模式：一律印出目前狀態
    python check_0050_target.py --reset    # 重新武裝（使用者改門檻或想再收一次）
"""
import json
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG = BASE / "data" / "price_alerts.json"
STATE = BASE / "data" / "price_alerts_state.json"
HYSTERESIS = 2.0  # 跌回 target-2 才重新武裝

DEFAULT_CFG = {
    "0050": {
        "target": 100.0,
        "direction": "up",
        "note": "使用者 2026-12-04：0050 到 100 通知，屆時再評估賣出；在此之前台股部位維持不動",
    }
}


def _load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return json.loads(json.dumps(default))


def _save_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=timeout).read()


def twse_close(code):
    """TWSE 個股月檔 → (收盤, 資料日期)。官方價，優先使用。"""
    ym = date.today().strftime("%Y%m01")
    url = ("https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY"
           f"?date={ym}&stockNo={code}&response=json")
    d = json.loads(_get(url))
    rows = d.get("data") or []
    if not rows:
        raise ValueError("TWSE 無資料列")
    last = rows[-1]
    # 欄位：日期, 成交股數, 成交金額, 開盤, 最高, 最低, 收盤, 漲跌, 筆數
    close = float(str(last[6]).replace(",", ""))
    roc = str(last[0]).split("/")
    dstr = f"{int(roc[0]) + 1911}-{int(roc[1]):02d}-{int(roc[2]):02d}"
    return close, dstr


def yahoo_close(code):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{code}.TW"
           "?interval=1d&range=5d")
    d = json.loads(_get(url))
    res = d["chart"]["result"][0]
    closes = [c for c in res["indicators"]["quote"][0]["close"] if c]
    ts = res["timestamp"][-1]
    return float(closes[-1]), datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def main():
    manual = "--now" in sys.argv
    if "--reset" in sys.argv:
        st = _load_json(STATE, {})
        for k in st:
            st[k]["armed"] = True
            st[k]["last_alert_date"] = None
        _save_json(STATE, st)
        print("✅ 已重新武裝所有到價監控")
        return 0

    cfg = _load_json(CONFIG, DEFAULT_CFG)
    if not CONFIG.exists():
        _save_json(CONFIG, cfg)

    st = _load_json(STATE, {})
    lines_out = []
    rc = 0

    for code, c in cfg.items():
        target = float(c["target"])
        hysteresis = float(c.get("hysteresis", HYSTERESIS))
        s = st.setdefault(code, {"armed": True, "last_alert_date": None})
        src = ""
        try:
            try:
                close, dstr = twse_close(code)
                src = "TWSE 官方收盤"
            except Exception:
                close, dstr = yahoo_close(code)
                src = "Yahoo 備援價"
        except Exception as e:
            warn_key = f"warn_{date.today().isoformat()}"
            if s.get("last_warn") != warn_key:
                print(f"⚠️ {code} 取價失敗（{type(e).__name__}）— 今日略過，明日重試")
                s["last_warn"] = warn_key
                _save_json(STATE, st)
            if manual:
                print(f"{code}：取價失敗（{e}）")
            continue

        gap = close - target
        gap_pct = gap / target * 100
        if manual:
            print(f"{code}：{dstr} 收盤 {close:.2f}（{src}）｜目標 {target:.2f}｜"
                  f"差 {gap:+.2f}（{gap_pct:+.2f}%）｜armed={s.get('armed')}")

        # 觸發
        if close >= target and s.get("armed", True):
            lines_out.append(
                f"🔔 0050 到價通知（{dstr} 收盤）\n"
                f"現價 {close:.2f} ≥ 目標 {target:.2f}（{gap_pct:+.2f}%）｜{src}\n"
                f"── 你 12/04 的指示 ──\n"
                f"「等 0050 100 塊的時候再通知我」→ 現在到了，可以討論賣出。\n"
                f"下一步（不會自動執行，等你指示）：\n"
                f"① 我列出 0050 部位與可賣張數、成本、預估稅費\n"
                f"② 你決定賣幾張、留幾張\n"
                f"③ 賣出後把資金導到哪（債券梯凍結中／00878／現金）\n"
                f"註：{c.get('note', '')}"
            )
            s["armed"] = False
            s["last_alert_date"] = dstr

        # 滯回重新武裝
        elif close <= target - hysteresis and not s.get("armed", True):
            s["armed"] = True
            s["last_alert_date"] = None

        s["last_close"] = close
        s["last_date"] = dstr
        s["last_source"] = src
        _save_json(STATE, st)

    if lines_out:
        print("\n\n".join(lines_out))
    return rc


if __name__ == "__main__":
    sys.exit(main())
