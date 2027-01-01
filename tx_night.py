#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""台指期夜盤每日推播（2026-11-25 使用者要求）

用途：每天夜盤時段（15:00–次日 05:00）取近月台指期（TX）盤後報價，推 Telegram。
資料源：期交所 MIS 即時報價 API
  POST https://mis.taifex.com.tw/futures/api/getQuoteList
  MarketType=0 → 一般交易時段（日盤），SymbolID 尾碼 -F
  MarketType=1 → 盤後交易時段（夜盤），SymbolID 尾碼 -M

用法：
  python tx_night.py            # 印出訊息（不自行發 TG；cron 由 stdout 推播）
  python tx_night.py --dry-run  # 同上，語意標記

歷史紀錄：data/tx_night.json（逐次 append，同日覆寫）
"""
import argparse
import datetime as dt
import json
import re
import ssl
import sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
OUT_JSON = BASE / "data" / "tx_night.json"
API = "https://mis.taifex.com.tw/futures/api/getQuoteList"
UA = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
# 2026-12-25 備援：期交所 MIS 開始擋 Cloudflare（HTTP 403 Just a moment…）
# 備援① TradingView 掃描器（TAIFEX:TXF1!，延遲約 15 分鐘）— 夜盤時段即時性可接受，訊息會標來源
TV_API = "https://scanner.tradingview.com/futures/scan"
TV_SYMBOL = "TAIFEX:TXF1!"
TV_COLS = ["close", "change", "change_abs", "high", "low", "open", "volume", "update_mode"]
# 備援② 期交所 OpenAPI 日報（官方、T+1 發布，只能取到上一場）
OAPI = "https://openapi.taifex.com.tw/v1/DailyMarketReportFut"
# 2027-01-01 修：mis.taifex.com.tw 與 www.taifex.com.tw 整站 403（Cloudflare），
#   不是 header／UA 問題（補 Origin/Referer 仍 403）→ 每晚都掛「⚠️ MIS 失敗」的雜訊。
#   改為熔斷：MIS 出現 403 後冷卻 12h 內直接走備援、不再嘗試也不印警告（來源行照實標示）。
MIS_STATE = BASE / "data" / "tx_mis_state.json"
MIS_BLOCK_HOURS = 12


def _mis_blocked() -> bool:
    try:
        st = json.loads(MIS_STATE.read_text(encoding="utf-8"))
        return float(st.get("blocked_until") or 0) > dt.datetime.now().timestamp()
    except Exception:
        return False


def _mark_mis_blocked(err: str) -> None:
    try:
        MIS_STATE.parent.mkdir(parents=True, exist_ok=True)
        MIS_STATE.write_text(
            json.dumps(
                {
                    "blocked_until": dt.datetime.now().timestamp() + MIS_BLOCK_HOURS * 3600,
                    "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
                    "reason": str(err)[:120],
                },
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass

MONTH_LETTER = {c: i + 1 for i, c in enumerate("ABCDEFGHIJKL")}  # A=1 … L=12
_SYM_RE = re.compile(r"^TXF([A-L])(\d)-([FM])$")


def _ctx():
    c = ssl.create_default_context()
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    return c


def _quote_list(market_type):
    body = json.dumps(
        {
            "MarketType": str(market_type),
            "SymbolType": "F",
            "KindID": "1",
            "CID": "TXF",
            "ExpireMonth": "",
            "RowIndices": "1,2,3,4,5,6,7",
        }
    ).encode()
    req = urllib.request.Request(API, data=body, headers=UA)
    d = json.loads(urllib.request.urlopen(req, timeout=15, context=_ctx()).read().decode("utf-8", "replace"))
    return (d.get("RtData") or {}).get("QuoteList") or []


def _tv_quote():
    """備援①：TradingView 掃描器取近月台指期（延遲約 15 分鐘）。回傳與 _parse 同結構的 dict。"""
    payload = {
        "symbols": {"tickers": [TV_SYMBOL], "query": {"types": []}},
        "columns": TV_COLS,
    }
    req = urllib.request.Request(
        TV_API,
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "User-Agent": UA["User-Agent"],
            "Referer": "https://www.tradingview.com/",
        },
    )
    d = json.loads(urllib.request.urlopen(req, timeout=20, context=_ctx()).read().decode("utf-8", "replace"))
    rows = d.get("data") or []
    if not rows:
        raise RuntimeError("TradingView 無回傳")
    v = dict(zip(TV_COLS, rows[0].get("d") or []))
    if v.get("close") is None:
        raise RuntimeError("TradingView 無收盤價")
    now = dt.datetime.now()
    mode = str(v.get("update_mode") or "")
    delay = "延遲約 15 分鐘" if "delayed" in mode or "900" in mode else "即時"
    return {
        "sym": TV_SYMBOL,
        "contract": "TX（連續近月）",
        "sort_key": (9999, 12),
        "last": v.get("close"),
        "ref": (v["close"] - v["change_abs"]) if v.get("change_abs") is not None else None,
        "diff": v.get("change_abs"),
        "pct": v.get("change"),
        "open": v.get("open"),
        "high": v.get("high"),
        "low": v.get("low"),
        "vol": v.get("volume"),
        "oi": None,
        "date": f"{now:%Y%m%d}",
        "time": f"{now:%H%M}",
        "src": f"TradingView（{delay}）",
        "approx": True,
    }


def _oapi_quote(session):
    """備援②：期交所 OpenAPI 日報（官方、T+1）。session=「盤後」或「一般」，取近月單式。"""
    req = urllib.request.Request(OAPI, headers={"User-Agent": UA["User-Agent"]})
    rows = json.loads(urllib.request.urlopen(req, timeout=30, context=_ctx()).read().decode("utf-8", "replace"))
    cand = []
    for r in rows:
        if (r.get("Contract") or "") != "TX" or (r.get("TradingSession") or "") != session:
            continue
        cm = str(r.get("ContractMonth(Week)") or "")
        if "/" in cm or not cm.isdigit() or len(cm) != 6:
            continue  # 只取單式近月，排除價差組合單
        cand.append(r)
    if not cand:
        raise RuntimeError(f"OpenAPI 無 {session} 近月資料")
    r = sorted(cand, key=lambda x: x["ContractMonth(Week)"])[0]
    ymd = str(r.get("Date") or "")
    ym = str(r["ContractMonth(Week)"])
    return {
        "sym": "TX-" + ("M" if session == "盤後" else "F"),
        "contract": f"{ym[:4]}/{ym[4:6]}",
        "sort_key": (int(ym[:4]), int(ym[4:6])),
        "last": _num(r.get("Last")),
        "ref": None,
        "diff": _num(r.get("Change")),
        "pct": _num(str(r.get("%") or "").replace("%", "")),
        "open": _num(r.get("Open")),
        "high": _num(r.get("High")),
        "low": _num(r.get("Low")),
        "vol": _num(r.get("Volume")),
        "oi": None,
        "date": ymd,
        "time": "",
        "src": f"期交所 OpenAPI 日報（{session}，T+1 官方）",
        "approx": False,
    }


def _fetch(session_type):
    """MIS 為主；403／失敗時依序退 TradingView（夜盤）、OpenAPI（官方上一場）。回傳 (quote, err)。

    熔斷（2027-01-01）：MIS 曾回 403（Cloudflare 整站）→ 冷卻期內直接跳過 MIS，err 回空字串，
    避免每晚推播都掛「⚠️ MIS 失敗」；來源仍由 📡 報價來源 行標示。
    """
    err = ""
    cooling = _mis_blocked()
    if cooling:
        err = "期交所 MIS 冷卻中（先前 403）"
    else:
        try:
            q = _near([_parse(x) for x in _quote_list(session_type)])
            if q:
                q["src"] = "期交所 MIS"
                q["approx"] = False
                return q, ""
            err = "期交所 MIS 無符合契約"
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:60]}"
            if "403" in str(e):
                _mark_mis_blocked(err)
    # 備援①（僅夜盤：TradingView 連續近月＝夜盤盤後走勢）
    if session_type == 1:
        try:
            return _tv_quote(), ("" if cooling else f"MIS 失敗（{err}）→ 改用 TradingView")
        except Exception as e2:
            err = f"{err}；TradingView 也失敗（{str(e2)[:40]}）"
    # 備援② OpenAPI（官方、上一場）
    try:
        return _oapi_quote("盤後" if session_type == 1 else "一般"), (
            "" if cooling else f"MIS 失敗（{err[:60]}）→ 改用期交所 OpenAPI（前一場）"
        )
    except Exception as e3:
        return None, f"{err}；OpenAPI 也失敗（{str(e3)[:40]}）"


def _num(s):
    s = (s or "").replace(",", "").strip()
    if not s:
        return None
    try:
        return float(s)
    except Exception:
        return None


def _parse(q):
    """把 MIS 單筆報價轉成 dict；解析不到近月契約代碼時回 None。"""
    m = _SYM_RE.match(q.get("SymbolID") or "")
    if not m:
        return None
    mon = MONTH_LETTER[m.group(1)]
    yr = 2020 + int(m.group(2))
    return {
        "sym": q.get("SymbolID"),
        "contract": f"{yr}/{mon:02d}",
        "sort_key": (yr, mon),
        "last": _num(q.get("CLastPrice")),
        "ref": _num(q.get("CRefPrice")),
        "diff": _num(q.get("CDiff")),
        "pct": _num(q.get("CDiffRate")),
        "open": _num(q.get("COpenPrice")),
        "high": _num(q.get("CHighPrice")),
        "low": _num(q.get("CLowPrice")),
        "vol": _num(q.get("CTotalVolume")),
        "oi": _num(q.get("OpenInterest")),
        "date": (q.get("CDate") or "").strip(),
        "time": (q.get("CTime") or "").strip(),
    }


def _near(rows):
    """近月＝(年, 月) 最小者；排除現貨 TXF-S/-P 與無成交價者。"""
    rows = [r for r in rows if r and r.get("last") is not None]
    if not rows:
        return None
    return sorted(rows, key=lambda r: r["sort_key"])[0]


def _fmt(n, dp=0):
    return "—" if n is None else f"{n:,.{dp}f}"


def _fmt_pct(p):
    return "—" if p is None else f"{p:+.2f}%"


def _fmt_diff(d):
    return "—" if d is None else f"{d:+,.0f}"


def _hhmm(t):
    if not t or len(t) < 4:
        return "—"
    return f"{t[0:2]}:{t[2:4]}:{t[4:6]}" if len(t) >= 6 else f"{t[0:2]}:{t[2:4]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只印不記檔（cron wrapper 用）")
    args = ap.parse_args()

    now = dt.datetime.now()
    night = day = None
    err = ""
    night, err_n = _fetch(1)
    day, err_d = _fetch(0)
    if err_n:
        err = f"夜盤報價抓取失敗：{err_n}" if night is None else err_n
    if not night and not day:
        print(f"⛔ 台指期夜盤：{err or '期交所無回應'}（{now:%m/%d %H:%M}）")
        return 1

    lines = []
    if night:
        nd = night["date"]
        nd_disp = f"{nd[4:6]}/{nd[6:8]}" if len(nd) == 8 else "—"
        stale = len(nd) == 8 and nd != f"{now:%Y%m%d}"
        tag = "夜盤（上一場，已收盤）" if stale else "夜盤（進行中）"
        lines.append(f"TW 台指期{tag}｜近月 {night['contract']}｜{nd_disp} {_hhmm(night['time'])}")
        lines.append(
            f"　現價 {_fmt(night['last'])}　{_fmt_diff(night['diff'])} 點（{_fmt_pct(night['pct'])}）"
        )
        lines.append(
            f"　高 {_fmt(night['high'])}／低 {_fmt(night['low'])}　量 {_fmt(night['vol'])} 口"
        )
        if day and day.get("last") is not None:
            gap = night["last"] - day["last"]
            gp = gap / day["last"] * 100 if day["last"] else None
            # 日盤尚未收盤時（09:00–13:45）不能寫「日盤收」，否則口徑錯
            day_live = (
                day.get("date") == f"{now:%Y%m%d}"
                and dt.time(9, 0) <= now.time() <= dt.time(13, 45)
            )
            base_tag = "今日日盤現價" if day_live else "日盤收"
            if not day_live and day.get("date") and day["date"] != f"{now:%Y%m%d}":
                base_tag = f"前一交易日（{day['date'][4:6]}/{day['date'][6:8]}）日盤收"
            lines.append(f"　對{base_tag} {_fmt(day['last'])}：{_fmt_diff(gap)} 點（{_fmt_pct(gp)}）")
        if night["oi"] is not None:
            lines.append(f"　未平倉 {_fmt(night['oi'])} 口")
    else:
        lines.append("TW 台指期夜盤：查無報價")
        if day:
            lines.append(
                f"　（最近日盤 {day['contract']} 收 {_fmt(day['last'])}，{_fmt_diff(day['diff'])} 點／{_fmt_pct(day['pct'])}）"
            )
    if night and night.get("src") and "MIS" not in night["src"]:
        lines.append(f"　📡 報價來源：{night['src']}")
    if err:
        lines.append(f"　⚠️ {err}")

    msg = "\n".join(lines)

    if not args.dry_run:
        try:
            OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
            hist = {}
            if OUT_JSON.exists():
                try:
                    hist = json.loads(OUT_JSON.read_text(encoding="utf-8"))
                except Exception:
                    hist = {}
            hist[f"{now:%Y-%m-%d}"] = {
                "captured_at": now.isoformat(timespec="seconds"),
                "night": night,
                "day": day,
            }
            if len(hist) > 400:
                for k in sorted(hist)[:-400]:
                    hist.pop(k, None)
            OUT_JSON.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as e:
            print(f"（歷史寫入失敗：{str(e)[:50]}）")

    print(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
