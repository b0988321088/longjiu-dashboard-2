# -*- coding: utf-8 -*-
"""
institutional_flow.py — 機構流向雷達 (Institutional Flow Radar)
==============================================================
追蹤大資金流向 + 機構配置邏輯，避免單壓方向。

資料源：
  - 證交所三大法人（每日）：https://www.twse.com.tw/fund/T86
  - CFTC COT（每週五）：https://www.cftc.gov/dea/newcot/com_disagg.txt
  - Fed H.4.1（每週四）：https://www.federalreserve.gov/releases/h41/current/h41.htm
  - USD/TWD（每日）：Yahoo chart API（判斷台幣強升）

輸出：
  - radar_state.json  — 單一真值（日報/週報/TG 都讀這份）
  - 摘要 markdown（stdout，供 cron 推送）

燈號邏輯（radar_config.json 可調）：
  🟢 綠：機構流向 與 個人加碼方向 一致（順勢）
  🟡 黃：個人策略與機構反向（暫停自動加碼，日報載明理由）
  🔴 紅：機構大規模撤離但個人擬加碼（凍結該資產調度）
"""
import json, re, ssl, sys, time, urllib.request
from datetime import datetime, date, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent   # 2026-09-29 CIO minor：禁硬編碼路徑（沙盒/隔離樹會被導回正式倉庫）
from usd_advisory import is_advisory as _usd_is_advisory, cap as _usd_cap_fn  # noqa: E402
from usd_advisory import tier as _usd_tier, tier_limit_text as _usd_tier_text  # noqa: E402
# 2026-10-07 裁決①~③：美元曝險 advisory（只顯示、不觸發）＋政策門檻單一來源＋觀測線命名
SSL_CTX = ssl.create_default_context()
try:
    SSL_CTX = ssl._create_unverified_context()  # CFTC 舊證書相容
except Exception:
    pass

# 抓取總預算（秒）。None = 不限制（單獨呼叫 fetcher 除錯時）；
# main() 會設成 now+420，確保 cron 的 600s subprocess 上限不會被多次 hang 吃掉。
_BUDGET_DEADLINE = None

DEFAULT_CONFIG = {
    "twse": {
        "watch_etfs": ["00878", "0050", "006208", "009816", "00919", "00635U"],
        "外資連續買超_綠": 1,     # 連續 N 日外資淨買超 → 台股綠
        "外資連續賣超_黃": 2,     # 連續 N 日外資淨賣超 → 台股黃
        "外資單日賣超_紅": -2000000000,  # 單日外資賣超 ≥ 20億 → 紅（台股大撤離）
    },
    "cot": {
        "contracts": {
            "黃金": {"keyword": "GOLD", "週增減_綠": 0.0},   # 非商業淨多單週增 → 綠
            "原油": {"keyword": "WTI", "週增減_綠": 0.0},
            "美債10年": {"keyword": "10-YEAR", "週增減_綠": 0.0},
        },
        "週增減_紅": -0.10,  # 非商業淨多單週減 > 10% → 紅
    },
    "fed": {
        "週增_綠": 0.0,       # 資產負債表週增 → 流動性擴張綠
        "週減_紅": -0.02,     # 週減 > 2% → 紅
    },
    "twd": {
        "強升_綠_upgrade": -0.005,  # 台幣單週升值 > 0.5% → 綠燈升級
    },
}


def render_policy_live(sig: dict, data: dict) -> list:
    """政策面的「當日市場對照」— 市場數值一律由當日真值注入（TD-20261014-01）。

    2026-10-14 審查揭露：政策文字曾寫死市場數值（10Y 月動能 +6.2%、USD/TWD 31.76、
    COT 淨多單），與當日 signals 矛盾且過期。本函式改為每次執行時讀當日真值；
    取不到真值時明確標示「真值暫缺」，**不得退回任何靜態舊值**。
    """
    _NA = "（真值暫缺）"
    out = []
    _sig = sig or {}
    _data = data or {}

    # ① 燈號（已由 compute_signals 依當日真值產生）
    for _key in ("美債10年", "台幣", "黃金", "原油", "台股", "Fed流動性"):
        _v = _sig.get(_key)
        if isinstance(_v, dict) and _v.get("note"):
            out.append(f"{_key}：{_v['note']}")
        else:
            out.append(f"{_key}：{_NA}")

    # ② 原始真值（可直接核對，不經燈號文字改寫）
    _tnx = _data.get("tnx") or {}
    if _tnx.get("last") is not None:
        _mom = _tnx.get("momentum")
        _m = f"，月動能 {_mom:+.1f}%" if isinstance(_mom, (int, float)) else ""
        out.append(f"美債10年殖利率 {_tnx['last']:.2f}%{_m}（{_tnx.get('date') or '日期未載'}）")
    else:
        out.append(f"美債10年殖利率：{_NA}")

    _twd = _data.get("twd") or {}
    if _twd.get("last") is not None:
        _wk = _twd.get("週變化")
        _w = f"，週變化 {_wk*100:+.2f}%" if isinstance(_wk, (int, float)) else ""
        out.append(f"美元／台幣 {_twd['last']:.2f}{_w}（{_twd.get('date') or '日期未載'}）")
    else:
        out.append(f"美元／台幣：{_NA}")

    _cot = (_data.get("cot") or {}).get("contracts") or {}
    for _name, _label in (("黃金", "黃金 COT"), ("原油", "原油 COT")):
        _cc = _cot.get(_name)
        if isinstance(_cc, dict) and _cc.get("net") is not None:
            out.append(f"{_label} 淨多單 {_cc['net']:,}（{_cc.get('date') or '日期未載'}）")
        else:
            out.append(f"{_label}：{_NA}")

    return out


def load_json(p, default=None):
    if Path(p).exists():
        try:
            return json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception:
            pass
    return default if default is not None else {}


def save_json(p, obj):
    Path(p).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def http_get(url, timeout=20):
    # 2026-11-30 修復（INC：機構流向雷達 cron 600s 逾時）：
    # TWSE 端點會間歇性 hang（實測同 URL 一次 16s 空回應、一次正常），
    # 舊版每次 40s × 多日期重試 → 累積超過 radar_push 的 600s subprocess 上限。
    # 改為「全域總預算 + 單次上限」：預算用盡立刻丟 TimeoutError，讓上游沿用前次快照，
    # 不再讓整個 cron 被砍（逾時＝連報告頁都產不出來）。
    global _BUDGET_DEADLINE
    if _BUDGET_DEADLINE is not None:
        remain = _BUDGET_DEADLINE - time.time()
        if remain <= 2:
            raise TimeoutError("機構流向雷達抓取總預算用盡（避免 cron 逾時）")
        timeout = max(3, min(timeout, int(remain)))
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Referer": "https://www.twse.com.tw/zh/",
        "Accept": "application/json, text/javascript, */*; q=0.01",
    })
    return urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX).read()


# ─────────────────────────── Fetchers ───────────────────────────

def fetch_twse_money(day=None):
    """證交所三大法人**金額**（單位：元）— BFI82U 汇总表。

    2026-11-23 修：T86 的 r[4] 是「外陸資買賣超**股數**」，原碼把它當金額累加，
    再除以 1e8 印成「億」，並與 radar_config 的 -2,000,000,000 元紅線比較
    → 單位錯配（股數 vs 元），紅燈永遠不會亮、方向也可能與金額相反。
    改以 BFI82U 的「外資及陸資(不含外資自營商) 買賣超」為金額主來源。
    回傳 {"date","外資_元","投信_元","自營_元"} 或 None。
    """
    for back in range(0, 4):
        d = (day or date.today()) - timedelta(days=back)
        if d.weekday() >= 5:
            continue
        for tmpl in ("https://www.twse.com.tw/rwd/zh/fund/BFI82U?dayDate={d}&type=day&response=json",
                     "https://www.twse.com.tw/fund/BFI82U?response=json&dayDate={d}&type=day"):
            url = tmpl.format(d=f"{d:%Y%m%d}")
            try:
                data = json.loads(http_get(url).decode("utf-8", "replace"))
            except Exception:
                continue
            if data.get("stat") != "OK":
                continue
            out = {"date": f"{d:%Y-%m-%d}", "外資_元": None, "投信_元": None, "自營_元": None}
            for r in data.get("data", []):
                if len(r) < 4:
                    continue
                lbl = str(r[0]); 
                try:
                    val = int(str(r[3]).replace(",", ""))
                except Exception:
                    continue
                _l = lbl.strip()
                if _l.startswith("外資及陸資(不含"):   # 排除「外資自營商」列
                    out["外資_元"] = val
                elif _l.startswith("投信"):
                    out["投信_元"] = val
                elif _l.startswith("自營商"):
                    # 自行買賣與避險兩列都要合計（原碼只取第一列，漏 -16,101,874,546）
                    out["自營_元"] = (out["自營_元"] or 0) + val
            if out["外資_元"] is not None:
                return out
    return None


def fetch_twse(day=None):
    """證交所三大法人買賣超（含各標的明細）。週末/休市自動往前找最近交易日。回傳 {date, 外資總買賣超, etfs}

    2026-11-07 修復（T86 抓取失敗＝radar 台股燈號 ⚪）：
      · 單次失敗即整段放棄 → 改為「每個日期最多 2 次嘗試（含 /rwd/zh 端點備援）」，
        只有連續多日全失敗才回報 error，並把失敗原因（HTTP/非 JSON 前 120 字）帶回。
      · UA 加上 Referer／Accept；TWSE 對無 Referer 的請求會回 HTML 擋頁（json.loads 直接爆）。
      · 遇到 stat != OK（休市/無資料）改 continue 下一日，不中斷整輪。
    """
    cfg = load_json(BASE / "radar_config.json", DEFAULT_CONFIG)
    watch = set(cfg["twse"]["watch_etfs"])
    errs = []
    for back in range(0, 4):
        d = (day or date.today()) - timedelta(days=back)
        if d.weekday() >= 5:  # 六日跳過
            continue
        for tmpl in ("https://www.twse.com.tw/fund/T86?response=json&date={d}&selectType=ALL",
                     "https://www.twse.com.tw/rwd/zh/fund/T86?response=json&date={d}&selectType=ALL"):
            url = tmpl.format(d=f"{d:%Y%m%d}")
            for attempt in range(1):
                try:
                    raw = http_get(url).decode("utf-8", "replace")
                    data = json.loads(raw)
                except Exception as e:
                    errs.append(f"{d:%Y-%m-%d} {type(e).__name__}: {str(e)[:80]}")
                    if attempt == 0:
                        time.sleep(1.5)
                    continue
                if data.get("stat") != "OK":
                    errs.append(f"{d:%Y-%m-%d} stat={data.get('stat')}")
                    break
                etfs, etfs_all, total_foreign = {}, {}, 0
                for r in data.get("data", []):
                    if len(r) < 12:
                        continue
                    code = r[0].strip()
                    try:
                        fnet = int(r[4].replace(",", ""))
                    except Exception:
                        continue
                    total_foreign += fnet
                    try:
                        # 2026-11-23：三大法人買賣超在 r[18]（19 欄）；r[11]=自營商合計、
                        # r[12]=自營商(自行買賣)**買進**（恆正，曾誤用導致方向全流入）。
                        # identity 檢查：r[4]+r[10]+r[11] == r[18]
                        if len(r) < 19:
                            continue
                        try:
                            _f = int(r[4].replace(",", ""))
                            _t = int(r[10].replace(",", ""))
                            _d = int(r[11].replace(",", ""))
                            _tot = int(r[18].replace(",", ""))
                        except Exception:
                            continue
                        if _f + _t + _d != _tot:
                            errs.append(f"{code} identity 不符 {_f}+{_t}+{_d}!={_tot}")
                            continue
                        etfs_all[code] = {"name": r[1].strip(), "法人淨買賣超": _tot, "單位": "股"}
                    except Exception:
                        pass
                    if code in watch:
                        etfs[code] = fnet
                mon = fetch_twse_money(d)
                _want = f"{d:%Y-%m-%d}"
                if mon and mon.get("外資_元") is not None and mon.get("date") == _want:
                    return {"date": f"{d:%Y-%m-%d}", "外資總買賣超": mon["外資_元"],
                            "外資單位": "元", "外資總買賣超_股": total_foreign,
                            "投信_元": mon.get("投信_元"), "自營_元": mon.get("自營_元"),
                            "etfs": etfs, "etfs_all": etfs_all}
                # backup：BFI82U 失敗時退回 T86 股數，明確標單位，避免再被當成元
                return {"date": f"{d:%Y-%m-%d}", "外資總買賣超": total_foreign,
                        "外資單位": "股", "外資總買賣超_股": total_foreign,
                        "etfs": etfs, "etfs_all": etfs_all}
    return {"error": "；".join(errs[-4:]) or "近 6 日無交易資料", "date": f"{(day or date.today()):%Y-%m-%d}"}


def fetch_tw_futures():
    """期交所三大法人**期貨部位**（台股期貨）— openapi，只提供最新交易日。

    用途（2026-11-26 使用者核准）：現貨賣超 2,000 億時，要能分辨
      「現貨撤 ＋ 期貨加空」＝真撤（部位對沖也偏空）
      「現貨賣 ＋ 期貨空單回補」＝換手／避險降低
    注意：openapi 無 date 參數、只回最新交易日 → 「前日→今日」增減由本檔自己
    在 state.tw_futures.history 逐日累積（同 外資連日 的做法）。
    舊路徑 futContractsDate／futContractsDateDown 只回選單頁與 951 byte stub，勿用。
    """
    url = ("https://openapi.taifex.com.tw/v1/"
           "MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate")
    try:
        rows = json.loads(http_get(url, timeout=25).decode("utf-8", "replace"))
    except Exception:
        return None
    if not isinstance(rows, list):
        return None

    def _i(v):
        try:
            return int(str(v).replace(",", ""))
        except Exception:
            return None

    out = {"date": None, "foreign_long": None, "foreign_short": None,
           "foreign_net_oi": None, "foreign_net_vol": None,
           "trust_net_oi": None, "dealer_net_oi": None}
    for r in rows:
        if str(r.get("ContractCode") or "") != "臺股期貨":
            continue
        item = str(r.get("Item") or "")
        if item.startswith("外資"):
            out["date"] = str(r.get("Date") or "")[:8]
            out["foreign_long"] = _i(r.get("OpenInterest(Long)"))
            out["foreign_short"] = _i(r.get("OpenInterest(Short)"))
            out["foreign_net_oi"] = _i(r.get("OpenInterest(Net)"))
            out["foreign_net_vol"] = _i(r.get("TradingVolume(Net)"))
        elif item.startswith("投信"):
            out["trust_net_oi"] = _i(r.get("OpenInterest(Net)"))
        elif item.startswith("自營"):
            out["dealer_net_oi"] = _i(r.get("OpenInterest(Net)"))
    return out if out["foreign_net_oi"] is not None else None


def fetch_margin(day=None) -> dict:
    """證交所信用交易統計（MI_MARGN）：融資餘額水位與變化。

    多殺多的第三段＝融資斷頭。判準不是餘額高低，而是「跌幅期間餘額有沒有減」：
      餘額明顯減少＝斷頭已出場（浮額消化）；餘額幾乎不減＝浮額還在（後面還有賣壓）。
    端點：exchangeReport/MI_MARGN（/rwd/zh 版回 HTML 擋頁，勿用）。
    單位：仟元 → 億元（÷100,000）。回傳 {date, 融資餘額億, 單日增減億/%, 期間增減億/%, series}
    """
    series: list[dict] = []
    errs: list[str] = []
    for back in range(0, 14):
        if len(series) >= 6:
            break
        d = (day or date.today()) - timedelta(days=back)
        if d.weekday() >= 5:
            continue
        url = (f"https://www.twse.com.tw/exchangeReport/MI_MARGN"
               f"?response=json&date={d:%Y%m%d}&selectType=MS")
        try:
            data = json.loads(http_get(url).decode("utf-8", "replace"))
        except Exception as e:
            errs.append(f"{d:%Y-%m-%d} {type(e).__name__}")
            continue
        rows = ((data.get("tables") or [{}])[0].get("data") or [])
        if data.get("stat") != "OK" or not rows:
            continue
        amt = prev_amt = lots = short_lots = None
        for r in rows:
            if len(r) < 6:
                continue
            if r[0].startswith("融資金額"):
                amt = int(r[5].replace(",", "")) / 1e5
                prev_amt = int(r[4].replace(",", "")) / 1e5
            elif r[0].startswith("融資(交易單位)"):
                lots = int(r[5].replace(",", ""))
            elif r[0].startswith("融券"):
                short_lots = int(r[5].replace(",", ""))
        if amt is None:
            continue
        series.append({"date": f"{d:%Y-%m-%d}", "融資餘額億": round(amt, 1),
                       "前日億": round(prev_amt or amt, 1), "融資張數": lots, "融券張數": short_lots})
        time.sleep(0.6)
    if not series:
        return {"error": "；".join(errs[-3:]) or "近 14 日無信用交易資料"}
    series.sort(key=lambda x: x["date"])
    last, first = series[-1], series[0]
    prev = series[-2] if len(series) > 1 else last
    d1 = last["融資餘額億"] - prev["融資餘額億"]
    d1p = d1 / prev["融資餘額億"] * 100 if prev["融資餘額億"] else 0.0
    dN = last["融資餘額億"] - first["融資餘額億"]
    dNp = dN / first["融資餘額億"] * 100 if first["融資餘額億"] else 0.0
    return {"date": last["date"], "融資餘額億": last["融資餘額億"],
            "單日增減億": round(d1, 1), "單日增減%": round(d1p, 2),
            "期間起": first["date"], "期間增減億": round(dN, 1), "期間增減%": round(dNp, 2),
            "融資張數": last["融資張數"], "融券張數": last["融券張數"], "series": series}


def fetch_cftc():
    """CFTC COT 非商業淨多單（Socrata API 6dca-aqww Legacy - Futures Only）。
    黃金/原油抓最新+前一期算週增減；美債10年 CFTC 公開資料僅至 2022-02-01（改用 fetch_tnx 殖利率動能代理）。回傳 {date, contracts}"""
    ctx = SSL_CTX
    api = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
    specs = {
        "黃金": "GOLD%20-%20COMMODITY%20EXCHANGE%20INC%25",
        "原油": "CRUDE%20OIL%2C%20LIGHT%20SWEET-WTI%25",
    }
    contracts = {}
    for key, like in specs.items():
        try:
            url = f"{api}?$where=market_and_exchange_names%20like%20%27{like}%27&$limit=2&$order=report_date_as_yyyy_mm_dd%20DESC"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            rows = json.loads(urllib.request.urlopen(req, timeout=30, context=ctx).read().decode("utf-8"))
            if not rows:
                continue
            cur = rows[0]
            prev = rows[1] if len(rows) > 1 else None
            contracts[key] = {
                "net": round(float(cur.get("noncomm_positions_long_all", 0)) - float(cur.get("noncomm_positions_short_all", 0))),
                "prev": round(float(prev.get("noncomm_positions_long_all", 0)) - float(prev.get("noncomm_positions_short_all", 0))) if prev else None,
                "date": str(cur.get("report_date_as_yyyy_mm_dd", ""))[:10],
            }
        except Exception as e:
            contracts[key] = {"error": str(e)[:60]}
    return {"date": contracts.get("黃金", {}).get("date"), "contracts": contracts}


def fetch_tnx():
    """10年美債殖利率動能（Yahoo ^TNX range=1mo）— 代理美債10年聰明錢方向（CFTC 公開資料僅至2022）。
    殖利率↓ = 債券價格↑ = 聰明錢買債 → 債券綠燈。回傳 {date, last, momentum}"""
    try:
        raw = http_get("https://query1.finance.yahoo.com/v8/finance/chart/%5ETNX?range=1mo&interval=1d")
        d = json.loads(raw.decode("utf-8"))
        closes = d["chart"]["result"][0]["indicators"]["quote"][0]["close"]
        closes = [c for c in closes if c]
        if len(closes) >= 2:
            return {"date": date.today().isoformat(), "last": closes[-1], "momentum": (closes[-1] - closes[0]) / closes[0] * 100}
    except Exception:
        pass
    return {"error": "TNX 抓取失敗"}


def fetch_2y():
    """2 年期美債殖利率（FRED DGS2）— 升息預期最敏感指標。
    2026-12-01 使用者核准新增：原本只有 10Y 月動能代理，缺 2Y 導致「升息預期」無法被雷達看到。
    回傳 {date, last, momentum}（momentum＝近 20 個觀測值變化 %）"""
    try:
        raw = http_get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS2")
        lines = raw.decode("utf-8", errors="ignore").strip().splitlines()[1:]
        vals = []
        for ln in lines:
            parts = ln.split(",")
            if len(parts) >= 2 and parts[1] not in ("", ".", "DGS2"):
                try:
                    vals.append((parts[0], float(parts[1])))
                except ValueError:
                    continue
        if len(vals) >= 2:
            base = vals[max(0, len(vals) - 21)][1]
            last_d, last_v = vals[-1]
            return {"date": last_d, "last": last_v,
                    "momentum": (last_v - base) / base * 100 if base else 0.0}
    except Exception:
        pass
    return {"error": "DGS2 抓取失敗"}


def _policy_veto():
    """美債政策否決（2026-12-01 使用者核准）。
    回傳 (veto: bool, why: str)。條件任一成立即否決「買債順勢」綠燈：
      1. 30Y ≥ 行動線（snapshot.us30y_gate.value ≥ red_line）→ 長端未鬆，回落只是避險買盤
      2. FOMC 有升息票（policy_notes 含「主張升息」）→ 前瞻偏鷹
    缺鍵一律回 (False, "")，不臆測。
    """
    try:
        s = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    except Exception:
        return (False, "")
    g = s.get("us30y_gate") or {}
    try:
        v = float(g.get("value")); red = float(g.get("red_line"))
        if v >= red:
            return (True, f"30Y {v:.3f}% ≥ 行動線 {red:.2f}%（長端未鬆）")
    except (TypeError, ValueError):
        pass
    try:
        notes = json.dumps(s.get("policy_notes") or {}, ensure_ascii=False)
    except Exception:
        notes = ""
    if "主張升息" in notes:
        return (True, "FOMC 有升息票（前瞻偏鷹）")
    return (False, "")


def fetch_fed():
    """Fed H.4.1 總資產（單位：百萬美元／Millions of dollars，週四發布）。

    2026-09-20 修（INC-230）：官網表格已改為 span 式標記，金額不再緊跟 <td>，
    舊 regex（label 後第一個 <td> 直接接數字）永不命中 → 靜默回「解析失敗」，
    而呼叫端只在有 total_assets 時才建基準 → 該燈號長期缺值也無告警。
    正解：先定位 label 那一格，再取「右邊那一格」的文字內容抓第一個金額。
    """
    try:
        h = http_get("https://www.federalreserve.gov/releases/h41/current/h41.htm").decode("utf-8", errors="ignore")
        i = h.find("Total factors supplying reserve funds")
        if i < 0:
            return {"error": "H.4.1 頁面找不到 Total factors 標籤"}
        tail = h[i:]
        j = tail.find("</td>")                      # label 自己那一格
        cell = tail[j + 5: j + 3000]                # 右側＝本期金額欄
        cell = re.sub(r"<[^>]+>", " ", cell).replace("&#xa0;", " ").replace("&nbsp;", " ")
        m = re.search(r"\d[\d,]{4,}", cell)
        if not m:
            return {"error": "H.4.1 金額欄解析失敗"}
        _d = re.search(r"([A-Z][a-z]+ \d{1,2}, \d{4})", h)   # 表格發布日
        return {"date": date.today().isoformat(),
                "as_of": _d.group(1) if _d else "",
                "total_assets": float(m.group(0).replace(",", "")),
                "unit": "million USD"}
    except Exception as e:
        return {"error": str(e)[:80]}


def fetch_twd():
    """USD/TWD 匯率（Yahoo chart，range=5d 取週變化）"""
    try:
        raw = http_get("https://query1.finance.yahoo.com/v8/finance/chart/TWD=X?range=5d&interval=1d")
        d = json.loads(raw.decode("utf-8"))
        closes = d["chart"]["result"][0]["indicators"]["quote"][0]["close"]
        closes = [c for c in closes if c]
        if len(closes) >= 2:
            return {"date": date.today().isoformat(), "last": closes[-1], "週變化": (closes[-1] - closes[0]) / closes[0]}
    except Exception:
        pass
    return {"error": "匯率抓取失敗"}


# ─────────────────────────── Phase 2：產業資金流向 ───────────────────────────

# 台股 ETF → 產業桶（名稱關鍵字優先，輔以代碼集）
_TW_SECTOR_CODES = {
    "0050": "市值型", "006208": "市值型", "009816": "市值型", "00850": "市值型", "006204": "市值型",
    "00924": "科技", "00891": "科技", "00895": "科技", "00851": "科技", "00981A": "科技",
    "0055": "金融", "00635U": "原物料避險", "00642U": "原物料避險", "00738U": "原物料避險",
    "00679B": "債券", "00795B": "債券", "00937B": "債券", "00751B": "債券",
    "00878": "高股息防禦", "0056": "高股息防禦", "00919": "高股息防禦", "00918": "高股息防禦",
    "00713": "高股息防禦", "00929": "高股息防禦", "00934": "高股息防禦", "00936": "高股息防禦",
    "00940": "高股息防禦", "00944": "高股息防禦", "00900": "高股息防禦",
}


def _tw_sector_bucket(code: str, name: str) -> str:
    if code in _TW_SECTOR_CODES:
        return _TW_SECTOR_CODES[code]
    # 個股/ETF 名稱關鍵字分類（依順序檢查，先專有名詞後通用）
    for kw_bucket, kws in _TW_NAME_KW:
        if any(k in name for k in kws):
            return kw_bucket
    if any(k in name for k in ["科技", "半導體", "5G", "AI", "伺服器", "機器人", "ICT"]):
        return "科技"
    if any(k in name for k in ["金融", "銀行"]):
        return "金融"
    if any(k in name for k in ["高息", "高股息", "低波", "永續高息"]):
        return "高股息防禦"
    if "債" in name:
        return "債券"
    if any(k in name for k in ["黃金", "石油", "原物料", "能源"]):
        return "原物料避險"
    return "其他"


# 個股名稱 → 產業桶（T86 含全部上市櫃，名稱關鍵字分類；順序=優先權）
_TW_NAME_KW = [
    ("台積電", ["台積電", "積電"]),
    ("科技", ["聯發科", "鴻海", "廣達", "緯創", "英業達", "仁寶", "和碩", "日月光", "聯電", "台達電",
               "大立光", "瑞昱", "聯詠", "矽力", "力積電", "南亞科", "華邦電", "旺宏", "群創", "友達",
               "佳世達", "研華", "光寶", "台光電", "欣興", "景碩", "譜瑞", "祥碩", "創意", "世芯"]),
    ("通訊服務", ["中華電", "遠傳", "台灣大", "台灣大哥大"]),
    ("金融", ["金控", "銀行", "證券", "保險", "產險", "壽險", "租賃", "票券"]),
    ("生技醫療", ["生技", "藥", "醫", "美時", "葡萄王", "大樹", "合一"]),
    ("航運", ["長榮", "陽明", "萬海", "華航", "長榮航", "星宇"]),
    ("鋼鐵", ["中鋼", "鋼鐵", "豐興", "東和"]),
    ("塑化", ["台塑", "南亞", "台化", "台塑化", "塑膠", "石化"]),
    ("食品", ["統一", "味全", "大成", "卜蜂", "佳格", "聯華食"]),
    ("能源", ["台電", "綠能", "中興電", "士電", "華城"]),
    ("汽車", ["裕隆", "和泰", "中華車", "三陽", "東陽"]),
    ("營建", ["台泥", "亞泥", "潤泰", "興富發", "遠雄", "國建", "皇翔"]),
    ("百貨", ["遠百", "特力", "統一超", "全家"]),
    ("不動產", ["信義", "永慶", "愛山林"]),
]


def aggregate_tw_sector(tw: dict) -> dict:
    """將 T86 全部標的（ETF+個股）法人淨買賣超依產業桶彙總（Phase 2）"""
    agg = {}
    for code, v in (tw.get("etfs_all") or {}).items():
        b = _tw_sector_bucket(code, v.get("name", ""))
        agg.setdefault(b, {"法人淨買賣超": 0, "檔數": 0})
        agg[b]["法人淨買賣超"] += v.get("法人淨買賣超", 0)
        agg[b]["檔數"] += 1
    for b in agg:
        agg[b]["方向"] = "inflow" if agg[b]["法人淨買賣超"] > 0 else ("outflow" if agg[b]["法人淨買賣超"] < 0 else "neutral")
    return agg


def fetch_us_sector():
    """美股 SPDR 板塊 ETF 月動能 + relative strength vs SPY（Phase 2，Yahoo 免費）"""
    SECTOR_ETFS = {"XLK": "科技", "XLF": "金融", "XLV": "醫療", "XLE": "能源", "XLY": "非核心消費",
                   "XLP": "核心消費", "XLI": "工業", "XLU": "公用", "XLRE": "不動產", "XLB": "原物料"}
    spy_mom = None
    try:
        raw = http_get("https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=1mo&interval=1d")
        closes = [c for c in json.loads(raw.decode("utf-8"))["chart"]["result"][0]["indicators"]["quote"][0]["close"] if c]
        if len(closes) >= 2:
            spy_mom = (closes[-1] - closes[0]) / closes[0] * 100
    except Exception:
        pass
    out = {}
    for tk, name in SECTOR_ETFS.items():
        try:
            raw = http_get(f"https://query1.finance.yahoo.com/v8/finance/chart/{tk}?range=1mo&interval=1d")
            closes = [c for c in json.loads(raw.decode("utf-8"))["chart"]["result"][0]["indicators"]["quote"][0]["close"] if c]
            if len(closes) >= 2:
                mom = (closes[-1] - closes[0]) / closes[0] * 100
                rs = round(mom - spy_mom, 1) if spy_mom is not None else None
                out[tk] = {"產業": name, "動能%": round(mom, 1), "RS_vs_SPY": rs,
                           "方向": "inflow" if mom > 0.5 else ("outflow" if mom < -0.5 else "neutral")}
        except Exception:
            continue
    return {"date": date.today().isoformat(), "spy_動能%": round(spy_mom, 1) if spy_mom is not None else None, "etfs": out}


def compute_sector_flow(tw, us_sec, state):
    """產業資金流向 → 寫入 state['sector_flow']（Phase 2）"""
    flow = {"generated_at": datetime.now().isoformat()}

    # 台股產業桶
    tw_sector = aggregate_tw_sector(tw)
    flow["台股"] = tw_sector

    # 美股板塊
    us_out = {}
    for tk, v in (us_sec or {}).get("etfs", {}).items():
        us_out[f"{v['產業']}({tk})"] = {"動能%": v["動能%"], "RS_vs_SPY": v.get("RS_vs_SPY"), "方向": v["方向"]}
    flow["美股"] = us_out
    flow["SPY基準"] = us_sec.get("spy_動能%") if us_sec else None

    # 輪動總結：台股最強/最弱桶 + 美股 RS 最強板塊
    try:
        tw_sorted = sorted(tw_sector.items(), key=lambda x: -x[1]["法人淨買賣超"])
        if tw_sorted:
            parts = [f"{b} {v['法人淨買賣超']/1e6:+.0f}百萬股" for b, v in tw_sorted
                     if abs(v["法人淨買賣超"] or 0) >= 1_000_000]   # < 100 萬股視為噪音
            flow["台股總結"] = "三大法人淨買賣（股數）：" + "，".join(parts)
    except Exception:
        pass
    try:
        us_sorted = sorted(us_out.items(), key=lambda x: -(x[1]["RS_vs_SPY"] or -99))
        if us_sorted and us_sorted[0][1]["RS_vs_SPY"] is not None:
            flow["美股總結"] = f"RS最強 {us_sorted[0][0]}（{us_sorted[0][1]['RS_vs_SPY']:+.1f}pp vs SPY）｜最弱 {us_sorted[-1][0]}"
    except Exception:
        pass

    state["sector_flow"] = flow
    return flow


# ─────────────────────────── Signals ───────────────────────────

def compute_signals(tw, cot, fed, twd, tnx, cfg, state):
    """三色燈號。回傳 {signals: {類別: {color, note}}, summary}"""
    sig = {}
    c = cfg
    today = date.today().isoformat()

    # 台股：外資方向 vs 個人台股慢慢買（順勢/反向）
    tw_sig = "⚪"
    tw_note = "—"
    if "外資總買賣超" not in tw:
        tw_note = "無交易日資料（週末/休市）"
    else:
        fnet = tw["外資總買賣超"]
        _tw_date = tw.get("date", today)
        _cur_unit = tw.get("外資單位", "元")          # 元=BFI82U 金額；股=T86 股數 backup
        _u = "億" if _cur_unit == "元" else "億股"
        prev_days = state.get("twse", {}).get("外資連日", [])
        # 2026-11-23：單位由「股數」改為「金額」。舊狀態的數列是股數，與元混算會讓
        # 「連N日」與方向全錯 → 元口徑一律用 BFI82U 回補近 3 個交易日重建（同日重跑亦同）
        _prev_unit = state.get("twse", {}).get("外資連日_單位")
        if _cur_unit == "元":
            _seen, _hist = set(), []
            for _b in range(0, 4):
                _d = date.fromisoformat(_tw_date) - timedelta(days=_b)
                if _d.weekday() >= 5:
                    continue
                _m = fetch_twse_money(_d)
                if _m and _m.get("外資_元") is not None and _m.get("date") not in _seen:
                    _seen.add(_m["date"])
                    _hist.append(_m["外資_元"])
                if len(_hist) >= 3:
                    break
            streak = list(reversed(_hist)) or ([fnet] if fnet else [])
        else:
            if _prev_unit and _prev_unit != _cur_unit:
                prev_days = []
            if state.get("twse", {}).get("外資連日_日期") == _tw_date and prev_days:
                prev_days = prev_days[:-1]
            streak = (prev_days + [fnet])[-3:] if fnet else prev_days
        # 2026-10-14 修：原本 `sum(1 for v in streak if v > 0)` 數的是「近 3 日買超**天數**」，
        # 不是「**連續**買超天數」→ 陣列 [+2.2億, -6.1億, +7.0億] 會誤報「連2日」
        # （前一日實為淨賣超）。改為由最新往回數、遇反向即停。
        buy_days, sell_days = 0, 0
        for _v in reversed(streak[-3:]):
            if _v > 0:
                buy_days += 1
            else:
                break
        for _v in reversed(streak[-3:]):
            if _v < 0:
                sell_days += 1
            else:
                break
        if _cur_unit != "元":
            # 股數 backup 不能與「元」門檻比較（161M 股 ≫ -2e9 元，紅燈結構性失效）
            if sell_days >= c["twse"]["外資連續賣超_黃"]:
                tw_sig, tw_note = "🟡", "外資連賣（股數口徑，紅燈不判定）— 台股加碼暫緩"
            else:
                tw_sig, tw_note = "⚪", f"外資淨{fnet/1e8:+.1f}億股（股數口徑，紅燈不判定）"
        elif fnet < c["twse"]["外資單日賣超_紅"]:
            tw_sig, tw_note = "🔴", f"外資單日賣超 {abs(fnet)/1e8:.1f}{_u} 大撤離 — 凍結台股加碼"
        elif buy_days >= c["twse"]["外資連續買超_綠"]:
            tw_sig, tw_note = "🟢", f"外資淨買超 {fnet/1e8:.1f}{_u}（連{buy_days}日）— 台股慢慢買順勢"
        elif sell_days >= c["twse"]["外資連續賣超_黃"]:
            tw_sig, tw_note = "🟡", "外資連賣 — 台股加碼暫緩，等方向"
        else:
            tw_sig, tw_note = "⚪", f"外資淨{(fnet/1e8):+.1f}{_u}{'（買超）' if fnet > 0 else '（賣超）'} — 中性"
        state.setdefault("twse", {})["外資連日"] = streak[-3:]
        state["twse"]["外資連日_日期"] = _tw_date
        state["twse"]["外資連日_單位"] = _cur_unit
    sig["台股"] = {"color": tw_sig, "note": tw_note}

    # 避險衛星（黃金/原油）：COT 聰明錢方向（美債10年改用 TNX 動能，見下方）
    for key in ["黃金", "原油"]:
        cc = cot.get("contracts", {}).get(key)
        if not cc or cc.get("error"):
            sig[key] = {"color": "⚪", "note": "COT 資料待接（美債10年 CFTC 僅至2022）" if key == "美債10年" else "COT 無資料"}
            continue
        prev = cc.get("prev") or state.get("cot", {}).get(key, {}).get("net")
        chg = ((cc["net"] - prev) / abs(prev)) if prev else 0
        threshold = c["cot"]["週增減_紅"]
        if prev is None:
            sig[key] = {"color": "⚪", "note": f"淨多單 {cc['net']:,}（基準建立中）"}
        elif chg <= threshold:
            sig[key] = {"color": "🔴", "note": f"淨多單 {cc['net']:,} 週減 {chg*100:.1f}% — 聰明錢撤離"}
        elif chg >= 0:
            sig[key] = {"color": "🟢", "note": f"淨多單 {cc['net']:,} 週增 {chg*100:.1f}% — 順勢"}
        else:
            sig[key] = {"color": "🟡", "note": f"淨多單 {cc['net']:,} 週減 {chg*100:.1f}% — 觀望"}
        state.setdefault("cot", {})[key] = {"net": cc["net"], "date": cc["date"]}

    # 美債10年：CFTC 公開資料僅至 2022 → 用 10Y 殖利率動能代理（殖利率↓=買債=順勢）
    # 2026-12-01 使用者核准：①加政策否決（30Y 行動線／FOMC 升息票）②補 2Y（升息預期）③燈號標期間
    # 根因：原燈號只看 10Y 過去一個月動能，屬落後指標；11 月股災期間 10Y 回落是避險買盤，
    #       30Y 仍在 5.30 上方（長端未鬆），雷達卻亮綠燈 → 顯示誤導（系統實際行動是不加債）。
    _2y = fetch_2y()
    _veto, _veto_why = _policy_veto()
    _2y_txt = ""
    if _2y.get("last") is not None:
        _2y_txt = f"｜2Y {_2y['last']:.2f}%（近1月 {_2y['momentum']:+.2f}%）"
        state.setdefault("data", {})["tw2y"] = {"date": _2y.get("date"), "last": _2y["last"],
                                                "momentum": _2y["momentum"]}
    if tnx.get("momentum") is not None:
        mom = tnx["momentum"]
        _lv = tnx.get("last") or 0
        if mom <= -2.0:
            _c, _t = "🟢", f"10Y {_lv:.2f}%（近1月 {mom:+.1f}%）債價↑"
        elif mom <= 0:
            _c, _t = "🟢", f"10Y {_lv:.2f}%（近1月 {mom:+.1f}%）緩步下行"
        elif mom <= 3.0:
            _c, _t = "🟡", f"10Y {_lv:.2f}%（近1月 {mom:+.1f}%）上行，觀望"
        else:
            _c, _t = "🔴", f"10Y {_lv:.2f}%（近1月 {mom:+.1f}%）急升，承壓"
        if _veto:
            if _c == "🟢":
                _c = "🟡"   # 政策否決：不得給順勢綠燈
            _t += f"｜政策否決：{_veto_why}"
        sig["美債10年"] = {"color": _c, "note": _t + _2y_txt}
    else:
        sig["美債10年"] = {"color": "⚪", "note": "TNX 資料待接" + _2y_txt}

    # Fed 流動性
    if fed.get("total_assets"):
        prev_fed = state.get("fed", {}).get("total_assets")
        if prev_fed:
            chg = (fed["total_assets"] - prev_fed) / prev_fed
            if chg <= c["fed"]["週減_紅"]:
                sig["Fed流動性"] = {"color": "🔴", "note": f"資產負債表週縮 {chg*100:.1f}%"}
            elif chg >= c["fed"]["週增_綠"]:
                sig["Fed流動性"] = {"color": "🟢", "note": f"資產負債表週擴 {chg*100:.1f}%"}
            else:
                sig["Fed流動性"] = {"color": "🟡", "note": f"資產負債表 {chg*100:+.1f}%"}
        else:
            # 單位＝百萬美元，除以 1e3 得十億美元（B）；2026-09-20 修：原換算倍率錯，6,797B 會印成 0B
            sig["Fed流動性"] = {"color": "⚪", "note": "基準建立中"}
        # 2026-10-12 資安處置（公開面）：radar_state.json 為公開檔 → **不得落地 Fed 總資產**（資產分母）。
    #   只保留日期與變化率（變化率足以驅動燈號，分母本身無需公開）；內部需要絕對值時改讀 fetch 當次結果。
    # 2026-11-30 修復：Fed H41 抓取失敗時不可讓整支雷達 KeyError 掛掉（實測 16:15 班次
    # federalreserve.gov 回應逾時 → fed=None → 舊版此行直接 KeyError，報告頁/儀表板全不產出）。
    if isinstance(fed, dict) and fed.get("date"):
        state["fed"] = {"date": fed["date"]}
        if "Fed流動性" not in sig:
            sig["Fed流動性"] = {"color": "⚪", "note": "H41 已抓到日期、基準待建立"}
    else:
        print("  ⚠️ Fed H41 抓取失敗 → 沿用前次 state.fed，Fed 燈號標註延遲")
        sig["Fed流動性"] = {"color": "⚪", "note": "H41 抓取失敗（本輪沿用前次基準）"}

    # 台幣強升 → 綠燈升級
    if twd.get("週變化") is not None:
        if twd["週變化"] <= c["twd"]["強升_綠_upgrade"]:
            for k, v in sig.items():
                if v["color"] == "🟢":
                    v["color"] = "🟢🔥"
                    v["note"] += "＋台幣強升，升級強烈綠燈"
        sig["台幣"] = {"color": "⚪", "note": f"USD/TWD {twd.get('last', 0):.2f} 週變化 {twd.get('週變化', 0)*100:+.2f}%"}

    return sig


def _yi(v):
    return (v / 1e8) if isinstance(v, (int, float)) else None


def render_carry(tw, margin=None) -> list[str]:
    """現貨賣超的錢去哪了 —— 用「對應買方」回答，不猜匯出（匯出無日資料）。

    11/25 實例：外資 -1,236.5 億，投信 +550.3 億接走 45%，其餘由自營（同為賣方）、
    融資戶與其他帳戶吸收。三大法人合計＝三者加總，缺口才是散戶/公司派/外資其他帳戶。
    """
    f = _yi((tw or {}).get("外資總買賣超"))
    if f is None:
        return []
    t = _yi((tw or {}).get("投信_元"))
    d = _yi((tw or {}).get("自營_元"))
    parts = [f"外資 {f:+,.1f} 億"]
    if t is not None:
        if f < 0 and t > 0:
            parts.append(f"投信 {t:+,.1f} 億（接走 {abs(t) / abs(f) * 100:.0f}%）")
        else:
            parts.append(f"投信 {t:+,.1f} 億")
    if d is not None:
        parts.append(f"自營 {d:+,.1f} 億")
    total = f + (t or 0) + (d or 0)
    line = "  現貨承接：" + "｜".join(parts) + f"｜三大法人合計 {total:+,.1f} 億"
    if isinstance(margin, dict) and isinstance(margin.get("單日增減億"), (int, float)):
        line += f"｜融資 {margin['單日增減億']:+,.1f} 億（{margin.get('date')}，散戶）"
    return [line]


def render_tw_futures(fut) -> list[str]:
    """外資台指期部位 —— 判斷現貨賣超是「真撤」還是「換手/避險降」。"""
    if not fut or fut.get("foreign_net_oi") is None:
        return ["  期貨部位：本輪未取得（期交所 openapi）"]
    net = fut["foreign_net_oi"]
    prev = fut.get("prev_net_oi")
    side = f"淨空單 {abs(net):,} 口" if net < 0 else f"淨多單 {net:,} 口"
    line = (f"  期貨部位：外資台指期 {side}"
            f"（多 {fut.get('foreign_long') or 0:,}／空 {fut.get('foreign_short') or 0:,}）")
    if fut.get("trust_net_oi") is not None:
        line += f"｜投信淨多 {fut['trust_net_oi']:+,} 口"
    if prev is not None:
        line += f"｜前日 {prev:+,} → 今日 {net:+,}（{net - prev:+,} 口）"
    if fut.get("stale"):
        line += "｜⚠️ 延遲（本輪抓取失敗，顯示前次快照）"
    out = [line]
    if prev is not None:
        if net < 0 and net < prev:
            out.append("  → 現貨賣超＋期貨空單加碼＝真撤（避險與方向單一起偏空）")
        elif net < 0 and net > prev:
            out.append("  → 現貨賣超但期貨空單回補＝換手／避險降低，不等於加碼看空")
    return out


def render_summary(sig, tw, cot, fed, sector_flow=None, margin=None, twfut=None):
    lines = [f"📡 機構流向雷達 {date.today().isoformat()}"]
    reds = [k for k, v in sig.items() if (v.get("color") or "").startswith("🔴")]
    yellows = [k for k, v in sig.items() if (v.get("color") or "").startswith("🟡")]
    lines.append(f"燈號：🔴紅 {len(reds)}｜🟡黃 {len(yellows)}｜綠 {sum(1 for v in sig.values() if (v.get('color') or '').startswith('🟢'))}")
    for k, v in sig.items():
        lines.append(f"  {v.get('color') or '⚪'} {k}：{v['note']}")
    # 2026-11-26 使用者核准：現貨承接結構 ＋ 外資期貨部位
    lines += render_carry(tw, margin)
    lines += render_tw_futures(twfut)
    if tw.get("etfs"):
        etf_txt = "、".join(f"{k} {v/1000:+.0f}千" for k, v in tw["etfs"].items() if v)
        lines.append(f"  追蹤ETF法人：{etf_txt}")
    # Phase 2：產業資金流向摘要
    if sector_flow:
        lines.append("  ── 產業資金流向（Phase 2）──")
        if sector_flow.get("台股總結"):
            lines.append(f"  台股：{sector_flow['台股總結']}")
        if sector_flow.get("美股總結"):
            lines.append(f"  美股：{sector_flow['美股總結']}")
    return "\n".join(lines)


def fetch_fred_series(series_id: str, start: str = "2025-01-01"):
    """抓 FRED 單一序列（CSV）→ [(date_str, float)]，空值/缺值自動略過。"""
    url = (f"https://fred.stlouisfed.org/graph/fredgraph.csv"
           f"?id={series_id}&cosd={start}")
    raw = http_get(url, timeout=30).decode("utf-8", "replace")
    out = []
    for i, line in enumerate(raw.strip().splitlines()):
        if i == 0:
            continue
        parts = line.split(",")
        if len(parts) < 2:
            continue
        d, v = parts[0].strip(), parts[1].strip()
        if not v or v == ".":
            continue
        try:
            out.append((d, float(v)))
        except ValueError:
            continue
    return out


def refresh_bond_sensitivity(state, cfg=None):
    """2026-11-23：債券升息敏感度由 FRED 即時生成（原為 2026-09-20 手寫文字，
    停在「9/17 起 4.00」兩個多月未更新，頁面被誤讀成資料只到 9/17）。

    真值來源（全部即時、不寫死）：
      DFEDTARU = 聯邦資金目標利率上限；DGS10／DGS30 = 10Y／30Y 殖利率。
    輸出寫回 state.policy_notes['債券升息敏感度'] 與 state['bond_sensitivity']（結構化，供閘門與報告讀）。
    抓取失敗時 fail-loud：文字標明「自動更新失敗」，不沿用舊值假裝新鮮。
    """
    cfg = cfg or {}
    _b = (cfg.get("bond") or {})
    hi_line = float(_b.get("us30y_顯示線", 5.20))
    act_line = float(_b.get("us30y_行動線", 5.30))
    need_n = int(_b.get("行動線連日", 5))

    up = fetch_fred_series("DFEDTARU")
    y10 = fetch_fred_series("DGS10")
    y30 = fetch_fred_series("DGS30")
    if not up or not y10 or not y30:
        raise RuntimeError("FRED 序列為空（DFEDTARU/DGS10/DGS30）")

    # 政策利率：取最後一筆，並回推「這一個利率是哪天開始的」
    cur_rate, cur_dt = up[-1][1], up[-1][0]
    eff_dt = cur_dt
    for d, v in reversed(up):
        if abs(v - cur_rate) > 1e-9:
            break
        eff_dt = d

    # 30Y 連續高於行動線天數（自最後一筆往回數，遇缺日略過、遇低於即停）
    streak = 0
    for d, v in reversed(y30):
        if v >= act_line:
            streak += 1
        else:
            break
    d30, v30 = y30[-1]
    d10, v10 = y10[-1]
    above = streak >= need_n
    _md = lambda s: f"{s[5:7]}/{s[8:10]}"

    text = (f"政策利率上限 {cur_rate:.2f}%（{eff_dt} 起；FRED 至 {cur_dt} 未再調整）"
            f"｜10Y {v10:.2f}%（{_md(d10)}）｜30Y {v30:.2f}%（{_md(d30)}，"
            f"{'高於' if v30 >= act_line else '低於'} {act_line:.2f} 行動線"
            + (f"，已連 {streak} 個交易日" if streak else "")
            + f"）→ 債券桶{'不新增（行動線觸發）' if above else ('觀察' if v30 >= hi_line else '可維持')}"
            f"；敏感部位＝保單內債券（PIMCO/M&G/摩根）＋00983D")

    pn = state.setdefault("policy_notes", {})
    pn["債券升息敏感度"] = text
    pn["債券升息敏感度_as_of"] = d30
    return {"as_of": d30, "政策利率上限": cur_rate, "政策利率起算日": eff_dt,
            "10Y": v10, "10Y_date": d10, "30Y": v30, "30Y_date": d30,
            "30Y連續高於行動線日數": streak, "行動線": act_line, "顯示線": hi_line,
            "行動線觸發": above, "text": text, "source": "FRED DFEDTARU/DGS10/DGS30"}


def refresh_fed_liquidity(fed, cfg=None):
    """Fed 流動性三態（2026-12-10 新增；修「基準建立中」永久缺值）。

    病根：2026-10-12 資安處置把 total_assets 從 radar_state.json 剝離後，
    compute_signals 仍以 state['fed']['total_assets'] 當比較基準 → 基準永遠建不起來，
    Fed 燈號結構性停在「基準建立中」（不是抓不到資料，是沒有地方放基準）。

    解法：基準存 repo 外的本機檔（~/.lj_local/fed_liquidity_baseline.json），
    radar_state 只落「變化率＋三態」，不落絕對水位 → 同時滿足 2026-10-12 公開面規則。

    序列（FRED CSV，免金鑰）：
      WALCL     Fed 資產負債表（週）— 主判準
      RRPONTSYD 隔夜逆回購（日）— 水位下降＝資金回到市場（偏寬鬆）
      WTREGEN   TGA 財政部帳戶（週）— 上升＝從市場抽水（偏緊縮）
    任一序列抓不到 → 該項略過；WALCL 抓不到 → color=⚪ 且明示「無資料」，不猜、不內插。
    """
    out_path = Path.home() / ".lj_local" / "fed_liquidity_baseline.json"

    def _chg(series, n):
        """最後一筆對 n 筆前（週頻 n=4≈4 週、日頻 n=20≈4 週）的變化率；不足回 None。"""
        if not series or len(series) <= n:
            return None, None
        (d_old, v_old), (d_last, v_last) = series[-1 - n], series[-1]
        if not v_old:
            return None, None
        return (v_last - v_old) / v_old, (d_last, d_old)

    try:
        walcl = fetch_fred_series("WALCL")
    except Exception:
        walcl = []
    if not walcl and isinstance(fed, dict) and fed.get("total_assets"):
        # FRED 掛掉時退回 H.4.1 當日值（只有一筆，無法算變化 → 由下方 w4=None 走無資料）
        walcl = [(fed.get("date") or date.today().isoformat(), float(fed["total_assets"]))]
    try:
        rrp = fetch_fred_series("RRPONTSYD", start="2025-06-01")
    except Exception:
        rrp = []
    try:
        tga = fetch_fred_series("WTREGEN", start="2025-06-01")
    except Exception:
        tga = []

    w4, w_dates = _chg(walcl, 4)
    r4, _ = _chg(rrp, 20)
    t4, _ = _chg(tga, 4)
    src = "FRED WALCL/RRPONTSYD/WTREGEN（絕對水位不落地公開檔）"

    if w4 is None:
        return {"as_of": None, "regime": "無資料", "color": "⚪",
                "note": "Fed 資產負債表序列不足 → 無資料，不猜",
                "text": "Fed 流動性：無資料（WALCL 取得失敗或不足 5 筆，不以 0 代替）",
                "walcl_4w_pct": None, "rrp_4w_pct": None, "tga_4w_pct": None,
                "source": src}

    score, parts = 0, []
    if w4 >= 0.003:
        score += 1
        parts.append(f"擴表 {w4*100:+.2f}%")
    elif w4 <= -0.003:
        score -= 1
        parts.append(f"縮表 {w4*100:+.2f}%")
    else:
        parts.append(f"資產負債表 {w4*100:+.2f}%")
    if r4 is not None:
        if r4 <= -0.10:
            score += 1
            parts.append(f"RRP 釋放 {r4*100:+.0f}%")
        elif r4 >= 0.10:
            score -= 1
            parts.append(f"RRP 吸收 {r4*100:+.0f}%")
        else:
            parts.append(f"RRP {r4*100:+.0f}%")
    if t4 is not None:
        if t4 >= 0.05:
            score -= 1
            parts.append(f"TGA 抽水 {t4*100:+.0f}%")
        elif t4 <= -0.05:
            score += 1
            parts.append(f"TGA 放水 {t4*100:+.0f}%")
        else:
            parts.append(f"TGA {t4*100:+.0f}%")

    if score >= 1:
        regime, color = "寬鬆", "🟢"
    elif score <= -1:
        regime, color = "緊縮", "🔴"
    else:
        regime, color = "中性", "🟡"
    note = f"4 週：{'／'.join(parts)} → {regime}"

    # 基準存 repo 外（僅內部用；公開面只放變化率）
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        save_json(out_path, {"date": walcl[-1][0], "walcl": walcl[-1][1],
                             "updated": datetime.now().isoformat()})
    except Exception as _e:
        print(f"  ⚠️ Fed 流動性基準檔寫入失敗（僅影響下次基準）：{_e}")

    return {"as_of": (w_dates[0] if w_dates else None), "regime": regime, "color": color,
            "note": note, "text": f"Fed 流動性：{note}（週頻，{w_dates[0] if w_dates else '—'}）",
            "walcl_4w_pct": round(w4 * 100, 3),
            "rrp_4w_pct": (round(r4 * 100, 2) if r4 is not None else None),
            "tga_4w_pct": (round(t4 * 100, 2) if t4 is not None else None),
            "source": src}


def main():
    global _BUDGET_DEADLINE
    _BUDGET_DEADLINE = time.time() + 420   # 7 分鐘總預算 < radar_push 的 900s 上限
    cfg = load_json(BASE / "radar_config.json", DEFAULT_CONFIG)
    if not Path(BASE / "radar_config.json").exists():
        save_json(BASE / "radar_config.json", DEFAULT_CONFIG)
    state = load_json(BASE / "radar_state.json", {})

    # 2026-11-30 修復②：抓取順序改「關鍵優先」（台幣/10Y/Fed/融資 → 台股法人 → 次要）。
    # 原因：總預算用盡時後面的 fetcher 會被餓死；舊順序把 twd/tnx 排在 TWSE 重試之後，
    # 曾導致台幣/10Y 全 None、台股燈號掉成 ⚪（比沒更新更糟＝假新鮮值）。
    twd = fetch_twd() or {}
    tnx = fetch_tnx() or {}
    fed = fetch_fed() or {}
    mg = fetch_margin()  # 2026-11-19：多殺多第 3 段（融資斷頭）判準，取代原本無資料的推論
    tw = fetch_twse() or {}
    cot = fetch_cftc() or {}
    twfut = fetch_tw_futures()  # 2026-11-26：外資台指期部位（現貨賣超是避險還是真撤）
    us_sec = fetch_us_sector() or {}

    # 2026-11-23：債券升息敏感度改由 FRED 即時生成（手寫版停在 9/17 兩個月）
    try:
        state["bond_sensitivity"] = refresh_bond_sensitivity(state, cfg)
        print(f"  💵 債券升息敏感度（FRED 自動）：{state['bond_sensitivity']['text']}")
    except Exception as _bs_err:
        _pn_fail = state.setdefault("policy_notes", {})
        _pn_fail["債券升息敏感度"] = f"⚠️ 自動更新失敗（{_bs_err.__class__.__name__}: {_bs_err}）→ 數值不可信，請人工確認"
        # 2026-11-23 CIO 審查：失敗時必須清掉上一輪結構值，否則下游讀 state['bond_sensitivity']
        # 會拿到「舊的 30Y／行動線觸發」卻配上「更新失敗」的文字，形同假新鮮值。
        state.pop("bond_sensitivity", None)
        print(f"  ⚠️ 債券升息敏感度自動更新失敗：{_bs_err}")

    sig = compute_signals(tw, cot, fed, twd, tnx, cfg, state)
    # 2026-12-10：Fed 流動性三態（修「基準建立中」結構性缺值）。必須在 state["signals"]=sig 之前覆蓋。
    try:
        _fl = refresh_fed_liquidity(fed, cfg)
        state["fed_liquidity"] = _fl
        if _fl.get("color"):
            sig["Fed流動性"] = {"color": _fl["color"], "note": _fl["note"]}
        print(f"  🏦 {_fl.get('text')}")
    except Exception as _fl_err:
        state.pop("fed_liquidity", None)
        sig["Fed流動性"] = {"color": "⚪", "note": f"流動性計算失敗（{_fl_err.__class__.__name__}）→ 無資料"}
        print(f"  ⚠️ Fed 流動性計算失敗：{_fl_err}")
    sector_flow = compute_sector_flow(tw, us_sec, state)  # Phase 2：產業資金流向
    state["last_run"] = datetime.now().isoformat()
    # 瘦身：etfs_all（14,867 筆）不寫入 state，只保留彙總結果，避免 radar_state 膨脹
    _tw_slim = {k: v for k, v in tw.items() if k != "etfs_all"}
    _keep2y = (state.get("data") or {}).get("tw2y")   # compute_signals 內已寫入的 2Y（此處覆蓋前先保留）
    # 2026-12-07 修復（資安回歸）：radar_state.json 是公開檔，2026-10-12 已明定「不得落地 Fed 總資產」
    # （見上方 776 行註解），但 2026-11-19 的瘦身改寫把原始 fed dict 塞進 state["data"]["fed"]，
    # total_assets 從巢狀路徑復活（test_public_exposure 抓到）。此處只保留日期欄位（live_bundle 的
    # fed_date 需要 date/as_of），資產分母一律不落地；燈號本來就只靠變化率。
    _fed_slim = ({k: fed.get(k) for k in ("date", "as_of") if fed.get(k)}
                 if isinstance(fed, dict) else {})
    state["data"] = {"twse": _tw_slim, "cot": cot, "fed": _fed_slim, "twd": twd, "tnx": tnx,
                     "us_sector": us_sec, "margin": mg}
    if _keep2y:
        state["data"]["tw2y"] = _keep2y
    state["signals"] = sig

    # 2026-11-26：期貨部位歷史 — openapi 只給最新交易日，自己逐日累積才有「前日→今日」
    _fut_old = state.get("tw_futures") or {}
    _fut_hist = list(_fut_old.get("history") or [])
    if twfut:
        if not _fut_hist or _fut_hist[-1].get("date") != twfut["date"]:
            _fut_hist.append({k: twfut.get(k) for k in
                              ("date", "foreign_net_oi", "foreign_long", "foreign_short",
                               "trust_net_oi", "dealer_net_oi")})
        twfut["prev_net_oi"] = (_fut_hist[-2].get("foreign_net_oi")
                                if len(_fut_hist) >= 2 else None)
        state["tw_futures"] = {**twfut, "history": _fut_hist[-12:]}
    elif _fut_old.get("foreign_net_oi") is not None:
        # 抓取失敗：沿用前次快照但明確標延遲，不假裝是本輪新值
        print("  ⚠️ 期交所三大法人期貨抓取失敗 → 沿用前次快照並標記延遲")
        twfut = {**_fut_old, "stale": True, "prev_net_oi": None}
    else:
        print("  ⚠️ 期交所三大法人期貨抓取失敗 → 本輪無期貨部位資料")
    state["sector_flow"] = sector_flow
    # TD-20261014-01：政策面「當日市場對照」必須在存檔前生成，否則不會落地到 radar_state.json。
    try:
        state["policy_live"] = {"generated": state["last_run"],
                                "lines": render_policy_live(sig, state["data"])}
    except Exception as _e:  # pragma: no cover - 防禦性
        state["policy_live"] = {"generated": state["last_run"],
                                "lines": [f"（當日市場對照生成失敗：{_e.__class__.__name__}）"]}
    save_json(BASE / "radar_state.json", state)

    # ── 2026-09-21 治本（INC-234）：sector_flow 一更新，就地重算產業輪動建議 ──
    # 血淚：雷達 16:15 刷新 sector_flow 後，全系統沒有任何步驟重算 rotation_recommendation
    #       （rotation_engine.main() 只在 build_rebalance_dashboard 內被呼叫，時間點在雷達之前）
    #       → 建議名單停在舊資金流：9/21 金融的資金分數仍是 9/20 的 -3，被誤列「避開」。
    # 位置必須在「本週投資計劃」之前：weekly_plan 的產業輪動列讀 snapshot.rotation_recommendation。
    try:
        import rotation_engine as _rot_eng
        _snap_rot = load_json(BASE / "snapshot.json", {})
        _rot_rec = _rot_eng.build_recommendation(_snap_rot.get("industry_penetration", {}), sector_flow)
        _rot_rec["交易計畫"] = _rot_eng.build_trade_plan(_rot_rec, _snap_rot, state)
        _snap_rot["rotation_recommendation"] = _rot_rec
        save_json(BASE / "snapshot.json", _snap_rot)
        print(f"  ✅ 產業輪動建議已重算（依據雷達 {str(sector_flow.get('generated_at'))[:19]}）：{_rot_rec['總結']}")
    except Exception as _rot_err:
        print(f"  ⚠️ 產業輪動建議重算失敗：{_rot_err}")

    summary = render_summary(sig, tw, cot, fed, sector_flow, margin=mg, twfut=twfut)
    print(summary)
    if mg and not mg.get("error"):
        print(f"  💳 融資餘額 {mg['融資餘額億']:,.0f} 億（{mg['date']}）："
              f"單日 {mg['單日增減億']:+,.1f} 億（{mg['單日增減%']:+.2f}%）；"
              f"{mg['期間起']} 起 {mg['期間增減%']:+.2f}%"
              + ("｜🔴 斷頭啟動（單日減 >1%）" if mg["單日增減%"] <= -1 else "｜浮額未消化"))
    elif mg:
        print(f"  💳 融資餘額：未取得（{mg.get('error', '')}）")

    # 黃/紅燈輸出給 cron 判斷（非空即有警示）
    alerts = [f"{k}：{v['note']}" for k, v in sig.items() if v["color"].startswith(("🔴", "🟡"))]
    if alerts:
        print("\n⚠️ ALERTS:\n" + "\n".join("  " + a for a in alerts))
    # 政策面標註（2026-08-29：使用者提供貝森特會議升息可能 → 原油政策利空 vs COT 機械綠燈矛盾）
    try:
        _pn = (state.get("policy_notes") or {})
        if _pn:
            # 2026-10-14 修：政策文字是「事件紀錄」（可能已數週前），其中的市場數值會與當日
            # signals 矛盾（實測：政策文字寫 10Y 動能 +6.2%、USD/TWD 31.76，當日為 +5.2%／32.15）
            # → 輸出時明確標示事件日期，並宣告市場數值一律以當日燈號為準。
            print(f"\n🏛️ 政策面標註（政策事件：{_pn.get('記錄時間') or '未標'}）:")
            print("  ⓘ 以下為政策事件與解讀紀錄；市場數值一律以當日燈號為準")
            # TD-20261014-01：當日市場對照（已於存檔前生成，此處僅輸出）
            _live = (state.get("policy_live") or {}).get("lines") or []
            if _live:
                print("\n  📊 當日市場對照（程式注入當日真值）:")
                for _line in _live:
                    print(f"     {_line}")
            else:
                print("\n  📊 當日市場對照：未生成（真值暫缺）")
            for _k, _v in _pn.items():
                if isinstance(_v, dict):
                    _c = _v.get("內容", "")
                    _imp = _v.get("對資產影響", "")
                    if _c:
                        print(f"  📰 {_k.replace('新聞','').replace('_',' ')}: {_c}")
                    if _imp:
                        print(f"     💡 影響: {_imp}")
                elif isinstance(_v, str) and _v and _k not in ("來源", "記錄時間", "會議正名", "原油綜合判斷", "債券升息敏感度", "債券升息敏感度_as_of", "與雷達衝突"):
                    print(f"  📌 {_k}: {_v}")
            # 會議正名/來源/時間
            if _pn.get("會議正名"):
                print(f"  🗓️ {_pn['會議正名']}")
            if _pn.get("原油綜合判斷"):
                print(f"  🛢️ {_pn['原油綜合判斷']}")
            if _pn.get("債券升息敏感度"):
                print(f"  💵 {_pn['債券升息敏感度']}")
            if _pn.get("與雷達衝突"):
                print(f"  ⚠️ {_pn['與雷達衝突']}")
    except Exception as e:
        print(f"  ⚠️ 政策面標註讀取失敗: {e}")
    # 📋 本週投資計劃（2026-08-29：整合所有變數 → 行動結論）
    try:
        import json as _json
        _snap = {}
        _sp = BASE / "snapshot.json"
        if _sp.exists():
            _snap = _json.loads(_sp.read_text(encoding="utf-8"))
        _pen = _snap.get("penetration", {}).get("actual_pct", {})
        def _ap(k, d=0):
            return _pen.get(k, d)
        # 2026-10-11 工單A（根因）：原式 `max(0, 現金 − 指定款 − 底線)` 把負值夾成 0，接著
        #   `if not _dry:` 又回退到 snapshot.乾粉執行_0926 的 9/29 舊值（119,182）
        #   → weekly_plan 寫出「乾粉 11.9萬」，與 eval 同頁的「短少 60,339」互相矛盾，
        #   且過期乾粉流入下游報告。改走單一入口 sot_targets.dry_powder()：保留正負號、
        #   不再回退任何舊值（缺真值 fail-closed）。
        from sot_targets import dry_powder as _dp_fn, dry_display as _dry_txt_fn
        from sot_targets import cash_floor as _cf_fn   # 2026-10-04 P0延伸：現金底線單一入口（缺值 fail-closed）
        _floor_dry = _cf_fn(_snap)                      # 原 .get("cash_floor", 700000) 假真值退路已移除
        _dp = _dp_fn(_snap)
        _dry = _dp["dry"]                               # 有正負號（<0＝短少）
        _dry_wan = _dry_txt_fn(_dp, "wan")              # 「乾粉 11.9萬」／「短少 6.0萬」
        _usd = _snap.get("usd_exposure_monitor", {}).get("current", {}).get("匯率曝險合計", _snap.get("usd_exposure_monitor", {}).get("current", {}).get("合計", 0))
        _hs = _snap.get("hedge_satellite", {})
        _conv = _snap.get("insurance_conversion_0826b", {})

        # 2026-09-15：標題日期改讀單一真值「本次執行即將寫入 radar_state.weekly_plan 的日期」
        # ⚠️ 不可讀 radar_state.json 檔內的值：本次執行尚未寫檔（寫檔在後段），讀檔會拿到前一次的日期
        #    → 標題滯後一天（16:15 當下顯示昨天）。真值＝date.today()，與本檔後段寫入 weekly_plan.日期 同一運算式。
        _plan_title_date = f"{date.today().month}/{date.today().day}"

        print(f"\n📋 本週投資計劃（{_plan_title_date} 全資產面結論 — 五桶+衛星+負債+輪動+節點）:")
        lines = []
        _pen5 = _snap.get("penetration", {}).get("actual_pct", {}) or {}
        _tw5 = _pen5.get("台股市值型成長", 7.5); _us5 = _pen5.get("美股市值型成長", 43.4)
        # 2026-10-11 工單C：改由 ③ 防守 行直接呼叫 defensive_caliber() 揭露「金額÷分母」與
        #   待確認試算；此處原先的 _def5（含寫死 fallback 69.2）已無使用 → 移除，避免假真值殘留。
        _rot5 = ((_snap.get("rotation_recommendation", {}) or {}).get("建議") or [{}])[0]
        # ① 台股（2026-09-05：觀望 gate — PI質押款到位 + Fed 數據/重大事件前不投入）
        try:
            _pd = json.loads((BASE / "pending_decisions.json").read_text(encoding="utf-8"))
            _gate = any("升息警戒" in (x.get("title") or "")
                        and str(x.get("status", "")).startswith("⏳")
                        for x in (_pd if isinstance(_pd, list) else []))
        except Exception:
            _gate = False
        # 2026-09-13：目標與門檻一律讀 snapshot（原寫死 10%/40%/45%）
        import pledge_status as _ps
        _tgt5 = (_snap.get("penetration", {}).get("targets", {}) or {})
        _tw_t = _tgt5.get("台股市值型目標", 12)
        _us_t = _tgt5.get("美股市值型目標", 30)
        _rh8 = _snap.get("rhythm08", {}) or {}
        # 2026-09-15 INC-187：真值優先序 — us30y_state（us30y_monitor 每日更新）優於
        # rhythm08.indicators（人工維護，實測 9/15 仍停在 9/10 的 5.361）→ 避免煞車用過期值判斷
        try:  # 真值：us30y_state.json（us30y_monitor 每日更新；snapshot 無此鍵、rhythm08 易過期）
            _us30_v = float(json.loads((BASE / "us30y_state.json").read_text(encoding="utf-8")).get("last_rate"))
        except Exception:
            _us30_v = ((_snap.get("us30y_state") or {}).get("last_rate")
                       or (_rh8.get("indicators", {}) or {}).get("us30y"))
        _us30_gate = ((_rh8.get("thresholds", {}) or {}).get("us30y", {}) or {}).get("taa_global_freeze", 5.3)
        if _gate:
            lines.append(f"⏸️ 台股觀望（{_tw5:.1f}% vs 目標{_tw_t}%）→ {_ps.pledge_status_line(_snap, style='short')}；US30Y {_us30_v}%（凍結線 {_us30_gate}%）；僅大跌 -5% 才小單 ≤5萬")
        else:
            # 2026-10-21（使用者核准）：原版不分超配/缺口一律印「缺口 +x pp → 分批慢慢買」，
            #   實測 11.1% vs 目標 10%（+1.1pp）明明超配卻顯示「缺口」、還叫你去買，
            #   與「桶超標不動新增」及同批美股列（超配→煞車）互相矛盾 → 依正負號分流：
            #   超配/達標＝不新增（US30Y 未解凍前不加碼）；只有真缺口才分批買。
            _tw_gap = _tw5 - float(_tw_t)
            # 2026-11-19（使用者指出）：台股 12.0% 在可接受範圍 7–13% 內，原版仍印
            #   「超配 +2.0pp → 已達上限、不新增」→ 違反 10/02 裁示②「範圍內完全靜默」，
            #   且「已達上限」與事實不符（上限 13%、未曾觸及）。改為三段：範圍內靜默／
            #   超出上限才講超配／真缺口才分批買。
            _rng5 = ((_snap.get("可接受範圍_pct") or {}).get("台股市值型成長") or {})
            _lo5, _hi5 = _rng5.get("下限"), _rng5.get("上限")
            _in_band5 = (_lo5 is not None and _hi5 is not None
                         and float(_lo5) <= _tw5 <= float(_hi5))
            # 2026-11-26 使用者核准：桶位行改 ⚪ ＋ 明寫「桶位」
            #   原因：同一則訊息上方「台股 🔴」是資金面燈號，桶位行用 🟢 會被讀成「系統認可台股」，
            #   11/25 外資賣超 1,236.5 億時就是這種誤讀。
            #   桶位判定（偏離目標/在不在可接受範圍）與資金面燈號是兩套語意，不得共用同一組燈號。
            if _tw_gap >= 0 and _in_band5:
                lines.append(f"⚪ 台股桶位（{_tw5:.1f}%，可接受範圍 {_lo5}–{_hi5}%）→ 範圍內不動作（US30Y {_us30_v}% 僅凍結長債新增，不否決台股）")
            elif _tw_gap >= 0:
                lines.append(f"⚪ 台股桶位（{_tw5:.1f}% vs 目標{_tw_t}%，超配 {_tw_gap:+.1f}pp）→ 超出原案目標、不新增（US30Y {_us30_v}%，凍結線 {_us30_gate}% 未解凍前不加碼）")
            else:
                lines.append(f"⚪ 台股桶位（{_tw5:.1f}% vs 目標{_tw_t}%，缺口 {_tw_gap:+.1f}pp）→ 0050/006208 分批慢慢買（單筆 ≤5萬）")
        # ② 美股（2026-09-15 INC-187 使用者核准：門檻收斂 + 可執行性 + 煞車優先序）
        # ① 觸發帶讀 thresholds SoT（導流帶），不再寫死 +5
        # ② 減碼只能減「非後收、非保單內、無 CDSC」部位（國泰池 92% 後收、保單內無 CDSC 但屬長線）
        # ③ 風險煞車（US30Y ≥ 紅線）優先於一切減碼 → 只回報不動作
        _th5 = (_snap.get("thresholds_2026_0915") or {})
        _lad5 = (_th5.get("動作階梯_pp") or {})
        _cap5 = (_th5.get("單桶硬上限_pct") or {})
        _brake5 = (_th5.get("風險煞車") or {})
        _us_trig = float(_lad5.get("導流", 6))
        _us_cap5 = float(_cap5.get("美股市值型", 40))
        try:
            _brake_on = bool(_us30_v) and float(_us30_v) >= float(_brake5.get("us30y_pct", 5.30))
        except Exception:
            _brake_on = False
        # 可動部位＝證券美股 ETF + 鉅亨非台股基金（保單內 equity 與國泰後收三檔不可動）
        _sellable = 0.0
        try:
            _SEC_US_T = {"00646", "009823", "009824", "00924"}
            for _h in ((_snap.get("securities") or {}).get("holdings") or []):
                if _h.get("ticker") in _SEC_US_T:
                    _sellable += float(_h.get("shares", 0)) * float(_h.get("price", 30))
            for _g, _gv in ((_snap.get("funds_breakdown") or {})).items():
                if not isinstance(_gv, dict):
                    continue
                for _fn, _fv in _gv.items():
                    if not isinstance(_fv, (int, float)):
                        continue
                    if any(_k in _fn for _k in ["台灣", "奔騰", "路博邁台灣", "台中銀", "高股息", "優息",
                                                "0050", "006208", "009816"]):
                        continue
                    _sellable += float(_fv) * 0.8   # 保守：非台股基金部位估 8 成可動
        except Exception:
            _sellable = 0.0
        _over_pp = _us5 - _us_t
        _over_twd = max(0.0, _over_pp) / 100 * float(_snap.get("total_assets", 0) or 0)
        if _over_pp <= _us_trig:
            lines.append(f"⏸️ 美股（{_us5:.1f}% vs 目標{_us_t}%）超配 {_over_pp:+.1f}pp ≤ 導流帶 {_us_trig:.0f}pp → 續持")
        elif _brake_on:
            lines.append(f"⏸️ 美股（{_us5:.1f}% vs 目標{_us_t}%，超配 {_over_pp:+.1f}pp）→ 煞車中（US30Y {_us30_v}% ≥ {_brake5.get('us30y_pct', 5.30)}%）只回報不動作")
        elif _over_pp > _us_cap5 - _us_t:
            lines.append(f"🟡 美股（{_us5:.1f}% vs 目標{_us_t}%）已破單桶硬上限 {_us_cap5:.0f}% → 停新增＋配息導流（不賣後收/保單內）")
        elif _over_twd > _sellable:
            lines.append(f"⏸️ 美股（{_us5:.1f}% vs 目標{_us_t}%，超配 {_over_pp:+.1f}pp ≈ {_over_twd:,.0f}）> 可動部位 {_sellable:,.0f} → 停新增＋配息導流（不賣後收/保單內）")
        else:
            lines.append(f"🔴 美股（{_us5:.1f}% vs 目標{_us_t}%，超配 {_over_pp:+.1f}pp）→ 逢彈減碼 ≤20萬/次（可動 {_sellable:,.0f}）")
        # 工單E（2026-10-11）：調度欄位一律由程式產生（sot_targets.scheduling_fields），報告只引用
        #   —— 防止「理論調整金額」被當成「風控後可執行金額」。缺可減部位／煞車生效 → 如實輸出阻擋。
        from sot_targets import scheduling_fields as _sf_fn
        _sf = (_sf_fn(_snap, us30y=_us30_v, sellable_twd={"美股市值型成長": _sellable}) or {}).get("美股市值型成長") or {}
        if _sf:
            _cap_src = _sf.get("單筆上限來源") or {}
            lines.append(
                f"　↳ 調度欄位：戰略目標 {_sf.get('戰略目標_pct')}%／戰略偏差 {_sf.get('戰略偏差_pp'):+.1f}pp／"
                f"理論調整 {_sf.get('理論調整金額_twd'):,}（{_sf.get('公式')}；分母 {_sf.get('分母_twd'):,.0f}）／"
                f"風控後可執行 {_sf.get('風控後可執行金額_twd'):,}"
                + (f"（單筆上限 {_cap_src.get('金額'):,}／{_cap_src.get('週數')} 週；來源：{_cap_src.get('來源')}）"
                   if _cap_src.get("金額") else "")
                + f"／阻擋規則：{('；'.join(_sf.get('阻擋規則名稱') or []) or '無')}"
                + f"｜戰術偏差：{_sf.get('戰術來源')}")
            if _cap_src.get("衝突"):
                lines.append(f"　↳ ⚠️ 單筆上限設定衝突：{_cap_src['衝突']}（取嚴者 200,000；待裁決）")
        # ③ 防守（工單C 2026-10-11：揭露口徑定義＋分母＋待確認項目；**值不動**）
        #   使用者裁決：配息資產合計 ÷ 總資產，≠防守桶＋債券；鉅亨月配列「分類待確認」，
        #   並揭露「排除待確認項目的試算」。原句只寫「合併口徑 66.6% 已足」→ 無法回溯口徑。
        from sot_targets import defensive_caliber as _dc_fn     # INC-201 單一入口
        _dc5 = _dc_fn(_snap)
        _dc_amt, _dc_pct = _dc5["金額"], _dc5["佔比"]
        _dc_thr = _dc5["門檻"]
        _dc_tot = float(_snap.get("total_assets") or 0)
        # 2026-12-01 政策升級：防守＝現金（總現金口徑）＋債券，目標 40%。
        #   40% 是「資產配置目標」，非強制門檻、非交易觸發 → 禁用「已足／未達門檻」二元判定。
        _dc_gap = round(_dc_thr - _dc_pct, 1) if isinstance(_dc_thr, (int, float)) else None
        lines.append(
            f"⏸️ 防守（現金＋債券 {_dc_amt:,.0f} ÷ 總資產 {_dc_tot:,.0f} = {_dc_pct:.1f}%"
            + (f"｜配置參考目標 {_dc_thr:g}%，差距 {_dc_gap}pp；僅供配置監測，非強制門檻、非交易授權"
               if _dc_gap is not None else "")
            + "）→ 不動作（00878/00713 不加碼）"
              "｜口徑＝現金（含指定用途款）＋債券；高股息改列收益型，不計入防守"
              "｜2026-11-25 債券目標缺口 waive 維持有效（不補、不列待辦）")
        # 2026-11-25 使用者裁決：目標 30% 的缺口 waive（配息不等於抗跌）→
        #   卡片必須明示「缺口不執行＋替代判準」，否則讀者仍會把它當成待補的缺口。
        try:
            from sot_targets import defense_waiver as _dwf5
            _dw5 = _dwf5(_snap)
            if _dw5:
                lines.append(
                    f"　↳ ⛔ 目標 30% 缺口已 waive（{_dw5['裁決日']}）：不補、不列待辦｜"
                    f"替代判準＝債券 {_dw5['債券_pct']}% ＋ 現金 {_dw5['現金_pct']}% "
                    f"= {_dw5['真抗跌_pct']}%（門檻 {_dw5['門檻_pct']}%）"
                    + ("✅ 達標" if _dw5["達標"] else "⛔ 未達"))
        except Exception:
            pass
        # ④ 債券（比例與目標讀 snapshot，原寫死 23.1%/25%）
        _bond5 = _pen5.get("債券", 0); _bond_t = _tgt5.get("債券型目標", 30)
        # 工單D（2026-10-11）：目標 25% 與自身可接受範圍 27–33% 的設定衝突必須在此揭露
        #   （不自行改值、不稱 25% 為上限）；裁決前本桶不自動交易（fail-closed）。
        from sot_targets import band_conflicts as _bc_fn5
        _bc5 = {_c["桶"]: _c for _c in _bc_fn5(_snap)}.get("債券")
        lines.append(f"⏸️ 債券 {_bond5:.1f}%（目標 {_bond_t}%）→ 等 US30Y 回落凍結線 {_us30_gate}% 以下才新增"
                     + (f"｜⚠️ 設定衝突：{_bc5['衝突']}（{_bc5['來源']}）→ 待裁決；"
                        "裁決前本桶不自動交易（fail-closed）" if _bc5 else ""))
        # ⑤ 現金/乾粉
        _cash5 = _pen5.get("現金/安全網", 0)
        from sot_targets import cash_floor as _cf_fn5   # 2026-10-04 P0延伸：現金底線單一入口
        _floor5 = _cf_fn5(_snap)                        # 原 .get("cash_floor", 700000) 假真值退路已移除
        if _dry <= 0:
            # 2026-10-11 工單A：乾粉為負＝短少 → 不得再寫「優先吸納」（沒有可部署金額，
            #   否則同一份報告會出現「短少 6.0萬」＋「✅ 乾粉優先吸納」自相矛盾）。
            lines.append(f"💰 現金 {_cash5:.1f}% → 底線 {_floor5:,.0f} 守；{_dry_wan} → 先補現金底線、"
                         f"本週不做新增部署（指定款不得視為可動用）")
        elif _rot5.get("產業") and not _gate:
            lines.append(f"💰 現金 {_cash5:.1f}% → 底線 {_floor5:,.0f} 守；{_dry_wan} 優先「{_rot5.get('產業','—')}」（{_rot5.get('動作','')}）")
        elif _gate:
            lines.append(f"💰 現金 {_cash5:.1f}% → 底線 {_floor5:,.0f} 守；{_dry_wan} 保留（觀望 gate 未解除前零新增）")
        else:
            lines.append(f"💰 現金 {_cash5:.1f}% → 底線 {_floor5:,.0f} 守；{_dry_wan} 保留（本週無「低配＋資金流入」標的，等訊號）")
        # ⑥ 避險衛星（2026-10-30 使用者裁決：整體機制結案）
        if str(_hs.get("狀態") or "").startswith(("⛔ 已結案", "已結案")):
            lines.append(f"⛔ 避險衛星：已結案（2026-10-30）— 目標作廢、不再加碼；部位保留不賣（黃金 {_hs.get('黃金現況',0):,}／石油 {_hs.get('石油現況',0):,}）")
        elif _hs.get("黃金延後_0829"):
            lines.append("⏸️ 避險衛星：黃金A10 32萬 8/30 生效（保單內）；00635U ~105萬 延後（華許放鷹+金價偏高）→ 等回檔")
        else:
            lines.append(f"🟢 避險衛星：黃金現況 {_hs.get('黃金現況',0):,} → PI 後 00635U 分批 ≤20萬/次")
        # ⑦ 美元曝險（2026-10-07 裁決①~③：只顯示、不觸發；政策門檻單一來源；觀測線命名）
        _usd_mon = _snap.get("usd_exposure_monitor", {}) or {}
        _usd_val = ((_usd_mon.get("current") or {}).get("匯率曝險合計", (_usd_mon.get("current") or {}).get("合計")))
        if _usd_is_advisory(_snap):
            # 2026-11-06：圖示改依實際等級（原硬編 🟡，與「目標值內」文字矛盾）
            _tier_txt = str(_usd_tier(_snap, _usd_val))
            _usd_icon = ("🟢" if _tier_txt.startswith("目標值內")
                         else ("🔴" if "高曝險" in _tier_txt else "🟡"))
            lines.append(f"{_usd_icon} 美元曝險 {_usd_val}%（{_tier_txt}；{_usd_tier_text(_snap)}）"
                         f"→ 僅顯示，不觸發換匯／減碼")
        elif _usd_val is not None and float(_usd_val) > float(_usd_cap_fn(_snap) or 63):
            lines.append(f"🔴 美元曝險 {_usd_val}% 超標（目標值 ≤{_usd_cap_fn(_snap):.0f}%）→ 美股減碼/美元定存到期轉台幣")
        else:
            lines.append(f"🟡 美元曝險 {_usd_val}%（目標值 ≤{float(_usd_cap_fn(_snap) or 63):.0f}%）→ 未達減碼閾值，續觀察")
        # ⑧ 保單轉換（2026-11-02 動態化：原寫死「9/10 送出、T+4 預期 9/16 生效」
        #   → 10 月、11 月都沒轉換，畫面卻永遠停在九月，使用者指證「不應該停在九月份」。
        #   真值＝snapshot.policy_switch（最後一次生效日／本期未轉換原因／轉換規則／下次檢視）
        _psw = (_snap.get("policy_switch") or {})
        if _psw.get("display"):
            lines.append(_psw["display"])
        elif _psw.get("last_effective"):
            lines.append(
                f"✅ 保單轉換：最後一次 {_psw.get('last_effective')} T+4 生效完成"
                f"｜本期：{_psw.get('paused_reason','')}｜下次檢視：{_psw.get('next_review','')}")
        else:
            lines.append("❓ 保單轉換：snapshot.policy_switch 缺值（禁沿用舊敘述，待補真值）")
        # ⑨ 負債/質押
        lines.append(_ps.pledge_status_line(_snap) + "；到位前全面觀望")
        # ⑩ 產業輪動（2026-09-21：避開名單與「無優先標的」狀態全部動態讀輪動引擎；
        #   原寫死「避開「公用事業」」→ 引擎實際避開名單含金融等，日報/儀表板字面與結論不一致）
        _rot_rec5 = (_snap.get("rotation_recommendation", {}) or {})
        _rot_avoid5 = "、".join(r.get("產業", "") for r in (_rot_rec5.get("避開") or [])[:3]) or "無"
        if _gate:
            lines.append(f"⏸️ 產業輪動：乾粉保留（觀望 gate 未解除）｜避開「{_rot_avoid5}」")
        elif _rot5.get("產業"):
            lines.append(f"📊 產業輪動：買「{_rot5.get('產業','—')}」（{_rot5.get('標的','')}）｜避開「{_rot_avoid5}」")
        else:
            lines.append(f"📊 產業輪動：本週無「低配＋資金流入」標的 → 乾粉保留｜避開「{_rot_avoid5}」")
        for l in lines:
            print("  " + l)
        # 2026-09-05：結構化存 radar_state.weekly_plan（主儀表板「本週動作與執行清單」動態讀取）
        try:
            import datetime as _dt
            _rows = []
            for _l in lines:
                _parts = _l.split(" ", 1)
                _act = _parts[0].strip() or "📋"
                _body = _parts[1].strip() if len(_parts) > 1 else _l
                _CATS = ("台股", "美股", "防守", "債券", "現金", "避險衛星",
                         "美元曝險", "保單轉換", "質押", "PI", "產業輪動")
                _cat = next((_c for _c in _CATS if _body.startswith(_c)), None)
                if not _cat:
                    _cat = next((_c for _c in _CATS if _c in _body),
                                _body.split("（", 1)[0].strip())
                if _body.startswith(_cat):
                    _body = _body[len(_cat):].strip().lstrip("：: ")
                _rows.append({"動作": _act, "類別": _cat, "內容": _body})
            _st = load_json(BASE / "radar_state.json", {})
            # 2026-12-02：記錄產出時所用的 snapshot 時點與總資產，供下游（審計頁）偵測
            # 「radar 文字 vs 頁首 snapshot」as-of 不一致，避免同頁兩個真相卻看起來正常。
            _prov = {"snapshot_as_of": (_snap or {}).get("date")
                     if isinstance(_snap, dict) else None,
                     "snapshot_total_assets": (_snap or {}).get("total_assets")
                     if isinstance(_snap, dict) else None,
                     "built_at": _dt.datetime.now().isoformat(timespec="seconds")}
            _st["weekly_plan"] = {"日期": _dt.date.today().isoformat(), "rows": _rows, **_prov}
            save_json(BASE / "radar_state.json", _st)
        except Exception as _e2:
            print(f"  ⚠️ weekly_plan 存檔失敗: {_e2}")
    except Exception as e:
        print(f"  ⚠️ 本週投資計劃產生失敗: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
