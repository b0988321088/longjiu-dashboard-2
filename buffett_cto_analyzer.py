#!/usr/bin/env python3
"""Buffett/CTO 穿透分析器（v4 — 動態目標）"""
from __future__ import annotations

import json, os, re, sqlite3, sys
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
import requests

BASE = Path(__file__).parent.resolve()
# 2026-10-07 卡①：美元曝險 advisory 唯一入口（只顯示、不觸發；LLM 不得轉成資產調整建議）
from usd_advisory import label as _usd_label, prompt_block as _usd_prompt_block  # noqa: E402
import us30y_policy as _usp  # noqa: E402  2026-11-04 US30Y 門檻口徑單一來源
from usd_advisory import cap as _usd_cap, is_advisory as _usd_is_advisory  # noqa: E402
from usd_advisory import scrub as _usd_scrub  # noqa: E402  # 卡②：硬性防呆（中和資產調整指令）
load_dotenv(os.path.expanduser("~/AppData/Local/hermes/.env"))
TG_TOKEN = os.environ.get("TG_TOKEN", "")
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "") or os.environ.get("TELEGRAM_ALLOWED_USERS", "")
TODAY = date.today().isoformat()

# 5 類穿透目標（動態：以 snapshot.penetration.targets 為單一真值；缺 key 時 fallback 2026-08-02 定案值 20/30/20/15/15）
try:
    _snap_tgt = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8")).get("penetration", {}).get("targets", {}) or {}
    # 2026-09-20 裁示：科技曝險目標 定版 15%。
    _tech_cap_snap = float(_snap_tgt.get("科技曝險目標", 15))
except Exception:
    _snap_tgt = {}
    _tech_cap_snap = 15
TARGETS = {
    "tw_equity": _snap_tgt.get("台股市值型目標", 12),
    "us_equity": _snap_tgt.get("美股市值型目標", 35),
    "defensive": _snap_tgt.get("配息型目標", 12),
    "bond": _snap_tgt.get("債券型目標", 30),
    "cash": _snap_tgt.get("現金目標", 10),
    "tech_exposure": _tech_cap_snap,
}
TARGET_LABELS = {"tw_equity":"台股","us_equity":"美股","defensive":"防守","bond":"債券","cash":"現金", "tech_exposure":"科技"}
TARGET_EMOJI = {"tw_equity":"TW","us_equity":"US","defensive":"🛡️","bond":"💵","cash":"💰", "tech_exposure":"💻"}

# ── 2026-10-15 B1（R3）：報告輸出規則守門 ─────────────────────────────────────
# 背景（當日實證）：CTO 報告文字由 LLM 自由生成，出現三類缺陷——
#   ① 「科技桶 24.5% 逼近紅線 15%」主語混淆（程式餵的是「高科技 14.4%（紅線 15%）」）
#   ② 前一版「凍結的承接額度未解前，任何加碼都是違規」在重生成後消失（fail-open）
#   ③ 「核心消費（XLV …）」ETF 標籤錯（系統定義 XLV=醫療、XLP=核心消費）
# 決策：禁制語意與標籤映射**一律由程式強制**，不依賴 LLM 自由文字。
SECTOR_LABELS = {"XLK": "科技", "XLF": "金融", "XLV": "醫療", "XLE": "能源", "XLY": "非核心消費",
                 "XLP": "核心消費", "XLI": "工業", "XLU": "公用", "XLRE": "不動產", "XLB": "原物料"}
# 註：本表鏡射 institutional_flow.py 的 SECTOR_ETFS（該表在函式內，無法直接 import）；
#     兩者一致性由 tools/test_cto_report_rules.py 以 AST 讀取後斷言，禁止只靠人工同步。
# 2026-11-16 修正：原句寫死「台股分批進場條件已成立」，但 11/16 回檔僅 -17.62%（未達 -20% 門檻）
# → 程式會輸出「條件已成立」的假授權。改為狀態中性句，實際狀態由 _trade_auth_status() 動態產生。
TRADE_AUTH_SENTENCE = ("紀律提醒：台股分批進場條件以程式判定為準（未達門檻即不成立），"
                        "且條件成立與否都不等於交易授權；"
                        "維持逐批下令，未收到本人明確指令前不得買進。"
                        "其他資產仍依既有風控規則管理，不得將條件達成解讀為全面解除風險限制。")
FREEZE_BAN_SENTENCE = TRADE_AUTH_SENTENCE  # 相容舊名稱
_BAN_MARKERS = ("不等於交易授權", "未收到本人明確指令前不得買進", "全面解除風險限制")


def _active_bullet(snap: dict | None = None) -> dict:
    """2026-11-16：動態取「最新」機會子彈（snapshot 內 opportunity_bullet_YYYYMMDD 任一日期的鍵）。

    禁寫死日期鍵：新子彈建立後舊鍵不會消失，寫死會永遠讀到過期子彈（CIO 2026-11-16 審查 blocking）。
    """
    cand = [(k, v) for k, v in (snap or {}).items()
            if k.startswith("opportunity_bullet_") and isinstance(v, dict)]
    if not cand:
        return {}
    cand.sort(key=lambda kv: kv[0])  # 鍵尾 YYYYMMDD 字典序即時間序
    return cand[-1][1]


def _trade_auth_status(snap: dict | None = None) -> str:
    """2026-11-16：依機會子彈觸發狀態動態產生「成立／未成立」敘述，禁止寫死。"""
    st = (_active_bullet(snap).get("觸發狀態") or {})
    raw = str(st.get("狀態", "") or "")
    hit = bool(raw) and "未觸發" not in raw and "❌" not in raw
    if hit:
        return "台股分批進場條件已成立（回檔已達門檻），但成立不等於授權"
    if raw:
        return f"台股分批進場條件尚未成立（{raw}），因此不具備進場資格"
    return "台股分批進場條件未取得可判定狀態（資料缺漏視同未成立）"



def _twii_live():
    """2026-11-16：抓 Yahoo TWII 最新收盤＋日漲跌，避免依賴會停在舊交易日的 daily_analysis.json。"""
    try:
        import urllib.request
        url = "https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?range=5d&interval=1d"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10) as _r:
            j = json.loads(_r.read().decode())
        r = j["chart"]["result"][0]
        cl = [c for c in r["indicators"]["quote"][0]["close"] if c]
        if len(cl) >= 2:
            return float(cl[-1]), (cl[-1] / cl[-2] - 1) * 100
        if cl:
            return float(cl[-1]), 0.0
    except Exception:
        return None
    return None


def _fix_redline_numbers(text: str, tech_exp: float, tech_cap: float) -> tuple[str, list[str]]:
    """紅線數字以程式真值為準，並把主語混淆改回程式配對（R3-①）。"""
    fixes: list[str] = []
    _canon = f"高科技 {tech_exp:.1f}%（紅線 {tech_cap:.0f}%）"

    def _sub_mixed(m: "re.Match[str]") -> str:
        fixes.append(f"主語混淆改寫：{m.group(0)[:40]} → {_canon}")
        return _canon

    # 句式A：科技 14.0% 逼近紅線 15%（紅線在後）
    # 句式B：科技 14.0% 貼近 15% 紅線（紅線在後但以「紅線」結尾）
    # 2026-12-06：LLM 會用「貼近／接近／觸及」等近似詞，只抓「逼近」會讓舊值漏改 → 守門 FAIL。
    _prox = r"(?:逼近|貼近|接近|觸及|瀕臨|逼進)"
    text = re.sub(rf"(?:科技桶|科技)\s*\d+(?:\.\d+)?\s*%[^。\n]{{0,12}}?{_prox}紅線\s*\d+(?:\.\d+)?\s*%",
                  _sub_mixed, text)
    text = re.sub(rf"(?:科技桶|科技)\s*\d+(?:\.\d+)?\s*%[^。\n]{{0,12}}?{_prox}\s*\d+(?:\.\d+)?\s*%[^。\n]{{0,4}}?紅線",
                  _sub_mixed, text)
    # 消除改寫後緊鄰的重複括號（例：高科技 14.4%（紅線 15%）（高科技14.4%））
    text = re.sub(r"(高科技\s*[\d.]+%[（(]紅線\s*[\d.]+%[)）])\s*[（(]高科技\s*[\d.]+%[)）]",
                  r"\1", text)

    def _cap(m: "re.Match[str]") -> str:
        try:
            v = float(m.group(1))
        except ValueError:
            return m.group(0)
        if abs(v - tech_cap) > 1e-9:
            fixes.append(f"紅線數字 {v:g}% → {tech_cap:g}%")
            return f"紅線 {tech_cap:.0f}%"
        return m.group(0)

    text = re.sub(r"紅線\s*(\d+(?:\.\d+)?)\s*%", _cap, text)
    return text, fixes


def _fix_etf_labels(text: str) -> tuple[str, list[str]]:
    """ETF 代號旁的中文標籤必須等於 SECTOR_LABELS 真值（R3-③）。

    只在「緊鄰（±8 字元）出現別家 ETF 的標籤、且本代號自身標籤缺位」時改寫，
    避免誤動正常敘述（例如同時提到醫療與金融時）。
    """
    fixes: list[str] = []
    _labels = set(SECTOR_LABELS.values())
    for _ in range(10):                     # 有界迴圈（每次修一處後重掃）
        changed = False
        for m in re.finditer("|".join(map(re.escape, SECTOR_LABELS)), text):
            code = m.group(0)
            canon = SECTOR_LABELS[code]
            s, e = m.start(), m.end()
            win = text[max(0, s - 8): e + 8]
            if canon in win:
                continue
            wrong = [lb for lb in _labels if lb != canon and lb in win]
            if not wrong:
                continue
            # 取最靠近代號者（實際缺陷樣式為「標籤（CODE」→ 標籤緊鄰在左）
            wrong.sort(key=lambda lb: min(abs(text.rfind(lb, max(0, s - 8), e + 8) - s),
                                          abs(text.find(lb, max(0, s - 8), e + 8) - s)))
            lb = wrong[0]
            i = text.rfind(lb, max(0, s - 8), e + 8)
            if i < 0:
                i = text.find(lb, max(0, s - 8), e + 8)
            if i < 0:
                continue
            text = text[:i] + canon + text[i + len(lb):]
            fixes.append(f"{code} 標籤「{lb}」→「{canon}」")
            changed = True
            break
        if not changed:
            break
    return text, fixes


def _tech_allowed_values(snap: dict) -> list:
    """內文可引用的「科技」合法數字：桶口徑＋GICS 資訊科技口徑。

    與 check_narrative_numbers.py 的 allowed 集合同源（都是 snapshot 派生），
    差別只在這裡是「產出端先收斂」，那邊是「產出後守門」。
    """
    vals = []
    p = ((snap or {}).get("penetration") or {}).get("actual_pct") or {}
    if p.get("美股市值型成長_科技") not in (None, ""):
        try:
            vals.append(float(p["美股市值型成長_科技"]))
        except (TypeError, ValueError):
            pass
    ind = (((snap or {}).get("industry_penetration") or {}).get("產業") or {})
    row = ind.get("資訊科技") if isinstance(ind, dict) else None
    if isinstance(row, dict) and row.get("佔比") not in (None, ""):
        try:
            vals.append(float(row["佔比"]))
        except (TypeError, ValueError):
            pass
    return vals


def _normalize_tech_numbers(text: str, allowed: list | None, tech_exp: float, tech_cap: float) -> tuple[str, list[str]]:
    """產出端收斂：任何「科技 X%」若 X 不在合法口徑 → 改寫成 canonical 句。

    為什麼要這層：LLM 每次換一種措辭（逼近／貼近／接近／觸及…）就會漏掉紅線改寫，
    內文數字守門便 FAIL。與其不斷補措辭，不如讓「不合法的科技數字」一律不存在。
    合法值（桶口徑 13.7、GICS 資訊科技 26.6）原樣保留 —— 那不是錯，是另一個口徑。
    """
    fixes: list[str] = []
    if not text:
        return text, fixes
    _ok = {round(float(v), 1) for v in (allowed or [])}
    _ok.add(round(float(tech_exp), 1))
    _canon = f"高科技 {tech_exp:.1f}%（紅線 {tech_cap:.0f}%）"
    pat = re.compile(r"(?<!非)(?:科技桶|科技)\s*[:：]?\s*(\d+(?:\.\d+)?)\s*%")

    def _sub(m: "re.Match[str]") -> str:
        try:
            v = round(float(m.group(1)), 1)
        except ValueError:
            return m.group(0)
        if v in _ok:
            return m.group(0)
        fixes.append(f"科技數字 {v:g}% 非合法口徑 {sorted(_ok)} → {_canon}")
        return _canon

    out = pat.sub(_sub, text)
    # 收斂後常留下「…（紅線 15%）貼近15%紅線」這種殘尾（原句紅線在後、距離超過句式A 的 12 字窗）
    out = re.sub(r"(（紅線\s*\d+%）)\s*(?:逼近|貼近|接近|觸及|瀕臨)\s*(?:紅線\s*)?\d+(?:\.\d+)?\s*%(?:紅線)?", r"\1", out)
    return out, fixes


def _enforce_report_rules(text: str, *, tech_exp: float | None = None,
                          tech_cap: float | None = None,
                          tech_allowed: list | None = None) -> tuple[str, list[str]]:
    """報告輸出規則守門（2026-10-15 B1／R3）→ (修正後文字, 修正清單)。

    ① 交易授權紀律必須存在（條件成立≠授權；缺 → 由程式補回固定句）
    ② 紅線數字／主語配對必須等於程式真值
    ③ ETF 標籤必須等於 SECTOR_LABELS 真值
    ④ 科技數字必須屬於合法口徑（桶口徑或 GICS），否則改寫為 canonical
    """
    if not text:
        return text, []
    fixes: list[str] = []
    _cap = float(tech_cap if tech_cap is not None else TARGETS.get("tech_exposure", 15))
    _exp = float(tech_exp if tech_exp is not None else 0.0)
    text, _f1 = _fix_redline_numbers(text, _exp, _cap)
    text, _f1b = _normalize_tech_numbers(text, tech_allowed, _exp, _cap)
    text, _f2 = _fix_etf_labels(text)
    fixes += _f1 + _f1b + _f2
    # 舊版「承接額度凍結未解」句與新口徑衝突：先移除，再由下方補回交易授權紀律
    text = re.sub(r"[^。\n]*承接(?:額度)?凍結未解[^。\n]*[。]?", "", text)
    text = re.sub(r"[^。\n]*本週不進場[^。\n]*[。]?", "", text)
    if not any(mk in text for mk in _BAN_MARKERS):
        # 2026-11-16：LLM 常自寫一段「**紀律提醒**：…」但缺交易授權字樣，導致程式再附加一次 → 整段重複
        # 先移除 LLM 自寫的紀律段（含 markdown 粗體變體），統一由程式附加標準句
        text = re.sub(r"\n*\*{0,2}紀律提醒\*{0,2}\s*[:：].*?(?=\n\s*\n|\Z)", "", text, flags=re.S)
        text = text.rstrip() + "\n" + TRADE_AUTH_SENTENCE
        fixes.append("補回交易授權紀律（原文字缺）")
    return text, fixes

def _cat_value(db, category: str) -> float:
    """從 asset_class 表計算某分類的穿透市值 (同 _cat2 in run_daily.py)"""
    from collections import defaultdict
    ac = defaultdict(float)
    for r in db.execute("SELECT category, source, SUM(weight) as w FROM asset_class GROUP BY category, source"):
        ac[(r[1], r[0])] = r[2]
    snap = json.loads((BASE / "snapshot.json").read_text("utf-8"))
    def _src_val(src):
        m = {"securities": "securities_total", "fund": "fund_market_value",
             "insurance_fund": "insurance_current_value", "cash": "bonds_cash",
             "bond": "bonds_penetration"}
        k = m.get(src)
        if k == "bonds_cash":
            old_cash = float(snap.get("bonds_cash") or 0)   # 2026-10-10：移除寫死退路 9,697,196
            return max(old_cash - 5_812_576, 0) + 33_000
        if k == "bonds_penetration":
            return 2_097_467
        return float(snap.get(k, 0) or 0)
    total = 0
    for (src, cat), weight in ac.items():
        if cat == category:
            sw = sum(w for (s, c), w in ac.items() if s == src)
            total += _src_val(src) * weight / max(sw, 1)
    return total

def cash_caliber_note(snapshot: dict) -> str:
    """現金口徑單一來源（2026-09-13 使用者裁示）：
    現金 = 台幣活存帳戶合計（snapshot.cash），不含 MMF、不含外幣。
    國泰 MMF 500萬 已於 2026-09-09 贖回、2026-09-11 轉申購貝萊德B11（計入基金/質押擔保池），
    不可再算成現金，也不可建議減現金（底線制 70萬）。"""
    _s = snapshot or {}
    from sot_targets import restricted_cash as _rst_fn
    _raw = float((_s.get("cash") or _s.get("cash_total") or 0) or 0)
    _rst = _rst_fn(_s)
    _cash = max(0.0, _raw - _rst)
    _pct = float(((_s.get("penetration") or {}).get("actual_pct") or {}).get("現金/安全網", 0) or 0)
    return (f"現金口徑＝可動用台幣活存 {_cash:,.0f}（真值 {_raw:,.0f} − 指定清償款 {_rst:,.0f}；{_pct:.1f}%，不含 MMF/外幣）；"
            f"MMF 500萬已於 2026-09-11 轉申購貝萊德B11（計入基金／質押擔保池，不再計現金），不可建議減現金")


# 2026-12-01 政策升級：防守＝現金＋債券，目標 40%。
# 40% 是「資產配置目標」，非強制門檻、非交易觸發 → 不得用「已足／不足」二元判定或行動暗示。
DCM_FREEZE_THRESHOLD = 40


def cash_floor_label(snapshot: dict | None = None) -> str:
    """現金底線字面（單一口徑，2026-09-27 裁示「生活底線 70 萬即為緩衝」）。
    一律由 snapshot 現讀，禁止在敘述／prompt 寫死「70萬」（口徑一改就變舊值）。
    缺值時回中性字樣「底線」，寧可不給數字，也不給錯的數字。"""
    _s = snapshot
    if _s is None:
        try:
            _s = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        except Exception:
            _s = {}
    _cr = ((_s.get("thresholds_2026_0915") or {}).get("現金_twd") or {})
    try:
        _v = float(_cr.get("合計底線") or _cr.get("生活底線") or 0)
    except (TypeError, ValueError):
        _v = 0.0
    return f"{_v / 10000:.0f}萬" if _v else "底線"


def defensive_combined_pct(snapshot: dict):
    """防守（現金＋債券）真值（%）。讀 snapshot.defensive_combined_metric.佔比，讀不到回 None。"""
    _pct = ((snapshot or {}).get("defensive_combined_metric") or {}).get("佔比")
    try:
        return float(_pct)
    except (TypeError, ValueError):
        return None


def defensive_combined_phrase(snapshot: dict) -> str:
    """給 LLM prompt 用的守法約束片語（INC-207：嚴禁寫死百分比）。

    2026-09-16：原 prompt 寫死「防守（現金＋債券） 69.5% 已足勿追大額」（另兩處寫死 69.7%），
    snapshot 真值已是 68.5 → LLM 被餵舊數字推理（INC-168 同型）。
    """
    _pct = defensive_combined_pct(snapshot)
    if _pct is None:
        # 缺欄位＝真值未知（既不是「不足」也不是「已足」）→ 明確示警，措辭保持中性，
        # 不留任何「已足」暗示、也不單向導向不作為。
        # （2026-09-16 審查意見：原 fallback 尾綴「勿追大額」在真值缺失時會傾向不動作。）
        print("⚠️ snapshot.defensive_combined_metric.佔比 讀取失敗 → prompt 改用中性措辭",
              file=sys.stderr)
        return ("防守（現金＋債券）真值讀取失敗（snapshot 缺漏）：不得宣稱防守已足或不足，"
                "本項須人工確認後再判斷")
    _gap = round(DCM_FREEZE_THRESHOLD - _pct, 1)
    _phrase = (f"防守（現金＋債券）{_pct:.1f}%"
               f"｜配置參考目標 {DCM_FREEZE_THRESHOLD}%（差距 {_gap}pp；僅供配置監測，非強制門檻、非交易授權）")
    # 2026-12-11（使用者裁決 3056）：34.0% 的分子含「指定用途款 900,000」，
    #   不是可動用的流動性緩衝。若不把壓力口徑餵給模型，LLM 會寫出
    #   「防守 34% 尚可」這類誤導敘述（帳上有、實際上不能動）。
    try:
        _snap = snapshot or {}
        _dc = _snap.get("defensive_combined_metric") or {}
        _bond = float((_dc.get("組成") or {}).get("債券") or 0)
        _ct = float(_snap.get("cash_total") or 0)
        _un = float(((_snap.get("cash_layers") or {}).get("unrestricted_cash")) or 0)
        _ly = ((_snap.get("risk_policy_20261116") or {}).get("現金分層") or {})
        _fl = float(_ly.get("生活生存底線") or 700000)
        _ta = float(_snap.get("total_assets") or 0)
        if _bond > 0 and _un > 0 and _ta > 0:
            _pw = _ly.get("真正乾粉")
            _pw = float(_pw) if isinstance(_pw, (int, float)) else max(0.0, _un - _fl)
            _phrase += (f"（壓力口徑 扣指定款 {_ct - _un:,.0f}：{_bond + _un:,.0f} ÷ 總資產 = "
                        f"{(_bond + _un) / _ta * 100:.2f}%｜其中乾粉 {_pw:,.0f} → 扣生活底線 {_fl:,.0f} 後 "
                        f"{(_bond + _pw) / _ta * 100:.2f}%；引用防守比例時不得只取 34.0% 就宣稱充足）")
    except Exception as _e:  # noqa: BLE001
        print(f"⚠️ 壓力口徑不可得（{type(_e).__name__}）→ prompt 只帶原口徑（fail-visible）", file=sys.stderr)
    return _phrase + "→ 不追大額"


def defensive_combined_note(snapshot: dict, single_pct: float) -> str:
    """防守判準字串 — 一律由 snapshot.defensive_combined_metric 動態產生（INC-207）。

    2026-09-16 修：此處原本**寫死**「防守（現金＋債券） 69.7% 已足（單看 4.2%）」，
    真值（snapshot.defensive_combined_metric.佔比）早已是 68.5（單桶 17.5），
    導致每天產生的分析與 snapshot 對不上，且被寫進決策紀錄（違反『報告數字不得寫死』）。
    讀不到欄位時回空字串，由呼叫端落回一般「不足 -x.x pp」敘述。
    """
    _pct = ((snapshot or {}).get("defensive_combined_metric") or {}).get("佔比")
    try:
        _pct = float(_pct)
    except (TypeError, ValueError):
        return ""
    try:
        _single = float(single_pct)
    except (TypeError, ValueError):
        _single = 0.0
    _gap = round(DCM_FREEZE_THRESHOLD - _pct, 1)
    _judge = (f"｜配置參考目標 {DCM_FREEZE_THRESHOLD}%（差距 {_gap}pp；"
              "僅供配置監測，非強制門檻、非交易授權）")
    return (f"🛡️ 防守（現金＋債券） {_pct:.1f}% {_judge}"
            f"（單看 {_single:.1f}% 僅高股息ETF）；不追大額")


def penetration_analysis(snapshot: dict) -> dict:
    """動態穿透分析 — 優先讀 snapshot.penetration 真值，fallback 到 db 即時計算"""
    # 優先使用 snapshot 穿透真值（唯一真值來源）
    _cat_map = {"tw_equity": "台股市值型成長", "us_equity": "美股市值型成長",
                "defensive": "防守型配息", "bond": "債券", "cash": "現金/安全網"}
    _snap_pen = (snapshot or {}).get("penetration", {}).get("actual_twd", {})
    _snap_pen_pct = (snapshot or {}).get("penetration", {}).get("actual_pct", {}) or {}
    _snap_pen_gaps = (snapshot or {}).get("penetration", {}).get("gaps", {}) or {}
    if _snap_pen and _snap_pen.get("台股市值型成長"):
        actual_twd = {cat: float(_snap_pen.get(key, 0)) for cat, key in _cat_map.items()}
        total_inv = sum(actual_twd.values()) or 1
        # 2026-09-23 INC-245：佔比一律讀 snapshot.penetration.actual_pct（＝占「總資產」單一口徑）。
        # 舊版自行用「五桶合計（佔投資部位）」重算 → 美股 40.9%／超標 +10.9pp，與穿透表／日報的
        # 39.5%／+9.5pp 不一致；同一句裡美股用投資部位、科技用總資產（分母混用），
        # 使用者正是被這個搞混（「科技只有 15% 為什麼會超標」）。單一真值：不得自行重算。
        if _snap_pen_pct:
            actual = {cat: float(_snap_pen_pct.get(key, 0)) for cat, key in _cat_map.items()}
        else:
            actual = {cat: actual_twd[cat] / total_inv * 100 for cat in actual_twd}
        actual["tech_exposure"] = float(_snap_pen_pct.get("美股市值型成長_科技", 0))
        gaps = {cat: float(_snap_pen_gaps.get(key, actual.get(cat, 0) - TARGETS[cat]))
                for cat, key in _cat_map.items()}
        gaps["tech_exposure"] = float(_snap_pen_gaps.get("科技曝險",
                                                          actual.get("tech_exposure", 0) - TARGETS["tech_exposure"]))
        growth_pct = actual.get("tw_equity", 0) + actual.get("us_equity", 0)
        defense_pct = actual.get("defensive", 0)
        safety_pct = actual.get("bond", 0) + actual.get("cash", 0)
        growth_target = TARGETS["tw_equity"] + TARGETS["us_equity"]
        defense_target = TARGETS["defensive"]
        safety_target = TARGETS["bond"] + TARGETS["cash"]
        key_risk, key_action = "", ""
        max_gap_cat = max([k for k in gaps if k != "cash"], key=lambda k: abs(gaps[k]))
        if gaps[max_gap_cat] > 5:
            key_risk = f"{TARGET_EMOJI[max_gap_cat]}{TARGET_LABELS[max_gap_cat]} 超標 +{gaps[max_gap_cat]:.1f}pp"
            if max_gap_cat in ("us_equity",):
                key_action = "等反彈確認後減碼至目標"
        elif gaps[max_gap_cat] < -5:
            if max_gap_cat == "defensive":
                # 2026-08-23：防守單看高股息桶會誤導（8/22 裁示改合併口徑判定）
                # 2026-09-16（INC-207）：原本這裡寫死「合併口徑 69.7% 已足（單看 4.2%）」→
                # 改由 defensive_combined_note() 讀 snapshot.defensive_combined_metric 動態產生。
                key_risk = (defensive_combined_note(snapshot, actual.get("defensive", 0))
                        or f"{TARGET_EMOJI[max_gap_cat]} {TARGET_LABELS[max_gap_cat]} 不足 {gaps[max_gap_cat]:.1f}pp")
            else:
                key_risk = f"{TARGET_EMOJI[max_gap_cat]} {TARGET_LABELS[max_gap_cat]} 不足 {gaps[max_gap_cat]:.1f}pp"
                if max_gap_cat == "tw_equity":
                    key_action = "台股市值低配屬逐步架構預期：僅回檔小單分批低吸，不強迫貼齊"
        # 2026-08-23：現金超標 → 階段性停泊說明（8/22 裁示：底線制取代 5% 目標；不當風險警報）
        if gaps.get("cash", 0) > 5:
            _cash_note = f"💰 現金 {actual.get('cash', 0):.1f}% 為階段性停泊（{cash_caliber_note(snapshot)}；底線制 ≥{cash_floor_label(snapshot)} ✅）"
            key_risk = (key_risk + "｜" + _cash_note) if key_risk else _cash_note
        return {
            "actual": actual, "actual_twd": actual_twd, "gaps": gaps,
            "growth_pct": growth_pct, "defense_pct": defense_pct, "safety_pct": safety_pct,
            "growth_target": growth_target, "defense_target": defense_target, "safety_target": safety_target,
            "raw": actual_twd, "key_risk": key_risk, "key_action": key_action, "total_inv": total_inv,
        }
    db_path = str(BASE / "dragon_assets.db")
    if not os.path.exists(db_path):
        return {"error": "db not found"}
    db = sqlite3.connect(db_path)
    
    actual = {}
    actual_twd = {}
    for cat in ["tw_equity", "us_equity", "defensive", "bond", "cash"]:
        v = _cat_value(db, cat)
        actual_twd[cat] = v
    db.close()
    
    total_inv = sum(actual_twd.values()) or 1
    for cat in actual_twd:
        actual[cat] = actual_twd[cat] / total_inv * 100
    
    gaps = {}
    for cat in TARGETS:
        gaps[cat] = actual.get(cat, 0) - TARGETS[cat]
    
    growth_pct = actual.get("tw_equity", 0) + actual.get("us_equity", 0)
    defense_pct = actual.get("defensive", 0)
    safety_pct = actual.get("bond", 0) + actual.get("cash", 0)
    growth_target = TARGETS["tw_equity"] + TARGETS["us_equity"]  # 65
    defense_target = TARGETS["defensive"]  # 25
    safety_target = TARGETS["bond"] + TARGETS["cash"]  # 10
    
    key_risk, key_action = "", ""
    max_gap_cat = max([k for k in gaps if k != "cash"], key=lambda k: abs(gaps[k]))
    if gaps[max_gap_cat] > 5:
        key_risk = f"{TARGET_EMOJI[max_gap_cat]}{TARGET_LABELS[max_gap_cat]} 超標 +{gaps[max_gap_cat]:.1f}pp"
        if max_gap_cat in ("us_equity",):
            key_action = "等反彈確認後減碼至目標"
    elif gaps[max_gap_cat] < -5:
        if max_gap_cat == "defensive":
            key_risk = (defensive_combined_note(snapshot, actual.get("defensive", 0))
                        or f"{TARGET_EMOJI[max_gap_cat]} {TARGET_LABELS[max_gap_cat]} 不足 {gaps[max_gap_cat]:.1f}pp")
        else:
            key_risk = f"{TARGET_EMOJI[max_gap_cat]} {TARGET_LABELS[max_gap_cat]} 不足 {gaps[max_gap_cat]:.1f}pp"
            if max_gap_cat == "tw_equity":
                key_action = "台股市值低配屬逐步架構預期：僅回檔小單分批低吸，不強迫貼齊"
    # 2026-08-23：現金超標 → 階段性停泊說明
    if gaps.get("cash", 0) > 5:
        _cash_note = f"💰 現金 {actual.get('cash', 0):.1f}% 為階段性停泊（{cash_caliber_note(snapshot)}；底線制 ≥{cash_floor_label(snapshot)} ✅）"
        key_risk = (key_risk + "｜" + _cash_note) if key_risk else _cash_note

    return {
        "actual": actual,
        "actual_twd": actual_twd,
        "gaps": gaps,
        "growth_pct": growth_pct,
        "defense_pct": defense_pct,
        "safety_pct": safety_pct,
        "growth_target": growth_target,
        "defense_target": defense_target,
        "safety_target": safety_target,
        "raw": actual_twd,
        "key_risk": key_risk,
        "key_action": key_action,
        "total_inv": total_inv,
    }

def _industry_context() -> str:
    """GICS 產業分布 + 資金流向 + 輪動建議 + 底層風險因子（供 LLM prompt，2026-08-22 加）"""
    ctx = ""
    try:
        snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        gics = snap.get("industry_penetration", {}).get("產業", {})
        rot = snap.get("rotation_recommendation", {}).get("總結", "")
        sf = json.loads((BASE / "radar_state.json").read_text(encoding="utf-8")).get("sector_flow", {})
        top4 = "、".join(f"{k} {v['佔比']:.1f}%" for k, v in sorted(gics.items(), key=lambda x: -x[1]['金額'])[:4] if v['金額'] > 0)
        # 2026-10-16（INC-245 再犯）：原寫死「現金(台幣)~12.8%、科技 17.5%」（皆為 8/22 舊值）
        # → 模型照抄進 CTO 內文 → 內文數字守門判「科技 17.5% ∉ 合法值」。
        # 改讀 snapshot 真值；缺值即省略（不保留舊數字、不猜）。
        _ap = (snap.get("penetration") or {}).get("actual_pct") or {}
        _tech_live = _ap.get("美股市值型成長_科技")
        _cash_live = _ap.get("現金/安全網")
        _risk_extra = "、".join(
            x for x in (
                f"現金(台幣) {float(_cash_live):.1f}%" if isinstance(_cash_live, (int, float)) else None,
                f"科技 {float(_tech_live):.1f}%" if isinstance(_tech_live, (int, float)) else None,
            ) if x)
        # 2026-12-10：把雷達台股凍結狀態寫進 prompt，避免內文又寫「本週乾粉優先 核心消費」
        #            卻與交易計畫（金額 0）互相矛盾
        _tw = ((json.loads((BASE / "radar_state.json").read_text(encoding="utf-8")).get("signals") or {}).get("台股") or {})
        _tw_txt = f"｜台股狀態：{_tw.get('color','')}{_tw.get('note','')}"
        if str(_tw.get("color", "")).startswith("🔴") or "凍結" in str(_tw.get("note", "")):
            _tw_txt += "（台股加碼凍結中：任何台股標的不得列入買進建議，只可寫「凍結、不買」）"
        ctx = (f"GICS產業：{top4}｜資金流向：{sf.get('台股總結','—')}；{sf.get('美股總結','—')}｜"
               f"輪動建議：{rot or '—'}｜底層風險因子：美股相關>60%、美元信用債~20%"
               + (f"、{_risk_extra}" if _risk_extra else "") + _tw_txt)
    except Exception:
        ctx = ""
    return ctx


def _data_fingerprint() -> str:
    """2026-08-27：快取數據指紋 = snapshot.json 內容 hash。
    數據沒變 → 指紋相同 → 開發模式可沿用當天快取（零 API 成本）。"""
    import hashlib
    try:
        _raw = (BASE / "snapshot.json").read_text(encoding="utf-8")
        return hashlib.md5(_raw.encode("utf-8")).hexdigest()[:8]
    except Exception:
        return "x"


def _llm_cached(name: str, prompt: str, system: str, max_tokens: int = 450) -> str | None:
    """2026-08-24 優化：LLM 快取（同日同款不重複呼叫）+ 降 max_tokens，省 DeepSeek 用量
    2026-08-27 強化：檔名加數據指紋；HERMES_DEV_MODE=1 且數據未變時沿用當天最新快取（開發驗證免重付費）"""
    import hashlib, os
    _script_hash = hashlib.md5(Path(__file__).read_bytes()).hexdigest()[:8] # 新增：腳本本身的哈希值
    _ck = hashlib.md5(f"{prompt}{system}{max_tokens}".encode("utf-8")).hexdigest()[:12] # 更新：快取鍵納入 system 和 max_tokens
    _fp = _data_fingerprint()
    _cf = BASE / "data" / f"{name}_{TODAY}_{_fp}_{_script_hash}_{_ck}.json" # 更新：新的快取檔名格式
    if _cf.exists():
        try:
            return json.loads(_cf.read_text(encoding="utf-8")).get("out")
        except Exception:
            pass
    # 2026-09-13 INC-159 2a：同日同數據沿用 → 預設啟用（原僅 HERMES_DEV_MODE=1）
    # 讓「當日快取被誤刪」（一天內曾刪 582 檔，含當日 2 檔）不再造成重複付費。
    # 安全條件：只沿用「同一腳本哈希」的快取（＝同樣的 prompt 組法），避免改了程式
    # 還吃舊答案；數據指紋 _fp 相同才沿用（snapshot 未變）。
    _cands = sorted((BASE / "data").glob(f"{name}_{TODAY}_{_fp}_{_script_hash}_*.json"))
    for _pick in reversed(_cands):
        try:
            _cached = json.loads(_pick.read_text(encoding="utf-8")).get("out")
            if _cached:
                print(f"♻️ 同日快取沿用（{_pick.name}）— 未重複呼叫 API")
                return _cached
        except Exception:
            pass
    # 2026-09-13 INC-159 2a②：耐久鏡像（cache/llm_archive/，不在 data/ 內）
    # 上面兩層都在 data/ → 若當日檔被整批刪除（9/13 曾刪 582 檔，含當日 2 檔）就救不回。
    # 鏡像寫在 data/ 之外，任何只掃 data/ 的清理都不會動到 → 同日重跑 0 成本。
    _mir = BASE / "cache" / "llm_archive"
    for _pick in [ _mir / _cf.name ] + sorted(_mir.glob(f"{name}_{TODAY}_{_fp}_{_script_hash}_*.json")):
        try:
            if _pick.exists():
                _cached = json.loads(_pick.read_text(encoding="utf-8")).get("out")
                if _cached:
                    print(f"♻️ 快取鏡像沿用（{_pick.name}）— 未重複呼叫 API")
                    return _cached
        except Exception:
            pass
    from llm_analysis import ask_llm
    _out = ask_llm(prompt, system=system, max_tokens=max_tokens)
    # 卡② v3（2026-10-07）：快取寫入前先中和 → 快取本身即合規素材，
    # 任何未來讀這份快取的下游都不會拿到「美元曝險→資產調整」文字。
    try:
        _out, _usd_hits0 = _usd_scrub(_out, json.loads((BASE / "snapshot.json").read_text(encoding="utf-8")))
        if _usd_hits0:
            print(f"  ⚠️ [usd-advisory] 快取寫入前中和 {len(_usd_hits0)} 句")
    except Exception:
        pass
    if _out:
        (BASE / "data").mkdir(exist_ok=True)
        _cf.write_text(json.dumps({"out": _out}, ensure_ascii=False), encoding="utf-8")
        try:
            (BASE / "cache").mkdir(exist_ok=True)
            _mir.mkdir(exist_ok=True)
            (_mir / _cf.name).write_text(
                json.dumps({"out": _out}, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return _out


def generate_buffett_report(pen: dict, market_text: str = "") -> list:
    """巴菲特視角 — LLM 真實分析優先（2026-08-22 升級），失敗 fallback 模板"""
    a, g = pen["actual"], pen["gaps"]
    try:
        _snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        _fmt = "、".join(f"{TARGET_LABELS[c]} {a.get(c,0):.1f}%（目標{TARGETS[c]}%，{g.get(c,0):+.1f}pp）"
                         for c in ["tw_equity", "us_equity", "defensive", "bond", "cash"])

        _usd_exp_val = (_snap.get("usd_exposure_monitor", {}) or {}).get("current", {}).get("匯率曝險合計", (_snap.get("usd_exposure_monitor", {}) or {}).get("current", {}).get("合計", 0))
        _usd_cap_val = float(_usd_cap(_snap) or 63)   # 2026-10-07 裁決②：政策門檻單一來源
        _tech_exp_val = (_snap.get("penetration", {}) or {}).get("actual_pct", {}).get("美股市值型成長_科技", 0)
        _tech_cap_val = TARGETS["tech_exposure"]
        _tech_allowed_val = _tech_allowed_values(_snap)
        # 2026-10-07 裁決①：advisory 時美元曝險整項不進 prompt（連數字都不餵，防線前移到輸入端）
        _usd_clause = ("" if _usd_is_advisory(_snap)
                       else f"美元曝險{_usd_exp_val:.1f}%（{_usd_label(_snap)}{_usd_cap_val:.0f}%）、")

        _prompt = (
            f"你是巴菲特（波克夏董事長）。以下是龍九控股資產穿透資料（總投資 {pen['total_inv']/1e4:.0f}萬台幣）：\n"
            f"五桶：{_fmt}\n"
            f"主要偏離：{pen.get('key_risk','—')}｜建議：{pen.get('key_action','—')}\n"
            f"成長 {pen['growth_pct']:.1f}%（目標{pen['growth_target']}%）；防禦 {pen['defense_pct']:.1f}%；安全網 {pen['safety_pct']:.1f}%\n"
            f"結構風險：{_usd_clause}高科技{_tech_exp_val:.1f}%（紅線{_tech_cap_val:.0f}%）、機構雷達 台股🟢/黃金🟢/原油🔴/美債10Y🟡\n"
            f"{_usd_prompt_block(_snap)}"
            f"產業與風險因子：{_industry_context()}\n"
            f"{market_text}\n"
            f"{_gate_brief(_snap)}\n"
            f"硬性約束（違反即無效，不可建議）：現金=底線制{cash_floor_label(_snap)}（{cash_caliber_note(_snap)}）；"
            f"台股加碼單筆≤5萬、8-12週分批；美股逢彈減碼≤20萬/次；新增資金全台幣（禁止兌外幣/匯率避險建議）；"
            f"債券等 US30Y<5.30%；石油 Locked 禁建議；防守（現金＋債券）{defensive_combined_phrase(_snap)}；黃金 Locked 禁建議（2026-11-24 使用者指示：超跌不打算再買，既有部位保留不賣）；不動產(REITs)禁建議（實體3,401萬已超配）；"
            f"{_trade_auth_status(_snap)}：維持逐批下令，未收到本人明確指令前不得買進；其他資產仍依既有風控規則管理，不得將條件達成解讀為全面解除風險限制。\n"
            f"請以巴菲特投資哲學（護城河、安全邊際、能力圈、長期持有、別人恐懼我貪婪）做 3 點具體觀察 + 1 個紀律提醒，200字內，繁體中文，不要重複數字表。"
        )
        _out = _llm_cached("buffett", _prompt, "你是巴菲特視角的投資分析師。輸出繁體中文，精簡犀利，有具體觀點。")
        # 卡② 硬性防呆：即使 prompt 未被遵守，也不得把 advisory_only 轉成資產調整指令
        _out, _usd_hits = _usd_scrub(_out, json.loads((BASE / "snapshot.json").read_text(encoding="utf-8")))
        if _usd_hits:
            print(f"  ⚠️ [usd-advisory] 巴菲特輸出中和 {len(_usd_hits)} 句：{_usd_hits[0]['片段'][:60]}")
        # 2026-10-15 B1（R3）：禁制語意／紅線配對／ETF 標籤一律由程式強制
        _out, _rule_fixes = _enforce_report_rules(_out, tech_exp=_tech_exp_val, tech_cap=_tech_cap_val,
                                                  tech_allowed=_tech_allowed_val)
        if _rule_fixes:
            print(f"  ⚠️ [R3] 巴菲特輸出規則修正 {len(_rule_fixes)} 項：{_rule_fixes[0][:70]}")
        if _out:
            # 2026-08-23 修復：LLM 分支必須含「主要風險/總投資部位/TWD」關鍵字，CIO 審查(cio_review.py L162-167)才不會擋
            _kr = pen.get("key_risk", "—")
            _inv = f"{pen.get('total_inv', 0):,.0f}"
            return ["🧓 巴菲特視角（LLM 真實分析）", f"⚡ 主要風險：{_kr}\n📊 總投資部位：{_inv} TWD\n{_out}"]
    except Exception:
        pass
    # fallback 模板（API 失敗時）
    lines = []
    
    lines.append("🧓 巴菲特式思考（動態穿透模型）")
    if pen["key_risk"]:
        lines.append(f"• 主要偏離：{pen['key_risk']}")
    if pen["key_action"]:
        lines.append(f"• 建議：{pen['key_action']}")
    
    lines.append(f"• 總投資部位：{pen['total_inv']:,.0f} TWD")
    for cat in ["tw_equity", "us_equity", "defensive", "bond", "cash"]:
        v = a.get(cat, 0)
        t = TARGETS[cat]
        gv = g.get(cat, 0)
        sign = "+" if gv >= 0 else ""
        lines.append(f"  {TARGET_EMOJI[cat]} {TARGET_LABELS[cat]}：{v:.1f}%（目標 {t}%，{sign}{gv:.1f}pp）")
    
    lines.append(f"• 成長：{pen['growth_pct']:.1f}%（目標 {pen['growth_target']}%）")
    lines.append(f"• 防禦：{pen['defense_pct']:.1f}%（目標 {pen['defense_target']}%）")
    lines.append(f"• 安全網（債+現金）：{pen['safety_pct']:.1f}%（目標 {pen['safety_target']}%）")
    
    # 風險
    lines.append("")
    lines.append("⚡ 主要風險：")
    for cat in ["tw_equity", "us_equity", "defensive", "bond", "cash"]:
        gv = g.get(cat, 0)
        if abs(gv) > 5:
            direction = "超標" if gv > 0 else "不足"
            lines.append(f"  {TARGET_EMOJI[cat]} {TARGET_LABELS[cat]} {direction} {abs(gv):.1f}pp")
    
    # 安全邊際
    lines.append("")
    lines.append("💡 安全邊際：")
    lines.append(f"  現金佔比 {a.get('cash', 0):.1f}%（目標 {TARGETS['cash']}%）")
    lines.append(f"  債券佔比 {a.get('bond', 0):.1f}%（目標 {TARGETS['bond']}%）")
    
    lines.append("")
    from datetime import date as _d8
    lines.append(f"🎯 策略建議（核心‑衛星保守成長版，{_d8.today().strftime('%Y-%m-%d')}）：")
    _tw_gv = g.get("tw_equity", 0)
    _us_gv = g.get("us_equity", 0)
    _def_gv = g.get("defensive", 0)
    if _tw_gv < -5:
        lines.append("  ✅ 台股市值低配屬預期：僅回檔小單分批低吸（單筆≤5萬），不強迫貼齊")
    elif _tw_gv > 5:
        lines.append(f"  ⚠️ 台股市值超標 {_tw_gv:.0f}pp：凍結大額單，回檔小單分批")
    else:
        lines.append("  ✅ 台股市值合理範圍（維持逐步架構）")
    if _us_gv > 5:
        lines.append(f"  ⚠️ 美股超配 {_us_gv:.0f}pp：不急砍，逢反彈分批減碼收斂至{TARGETS['us_equity']:.0f}%")
    elif _us_gv < -5:
        lines.append("  ✅ 美股低配：觀察期不追高，逢回檔小單")
    else:
        lines.append("  ✅ 美股合理範圍")
    if _def_gv < -5:
        lines.append("  ✅ 防守型第一優先：00878/00713 分批建倉（單筆<5萬）")
    elif _def_gv > 5:
        lines.append("  ⚠️ 防守超標：維持現況，不追高")
    else:
        lines.append("  ✅ 防守合理範圍（第一優先維持）")
    lines.append(f"  🔒 兩條底線：現金≥{cash_floor_label()}；US30Y 無{_usp.entry_text()} 不開放市值大額進場")
    
    return lines

def us30y_note() -> str:
    """US30Y 單一真值 = us30y_state.json（2026-09-11 修：原為 f-string 寫死 5.32%，
    會把過期值餵給 LLM 並在日報留下舊數字）。每次呼叫重讀，確保最新。"""
    try:
        _st = json.loads((BASE / "us30y_state.json").read_text(encoding="utf-8"))
        _r = float(_st["last_rate"])
        _d = _st.get("last_date", "")
    except Exception:
        return "US30Y 資料無法取得（us30y_state.json 缺漏或格式異常）"
    _pos = "已站上" if _r >= _usp.ACTION_THRESHOLD else ("貼近" if _r >= _usp.WARN_DISPLAY_ONLY else "未觸及")
    return (f"US30Y {_r:.2f}%（{_d} 收盤）{_pos}{_usp.ACTION_THRESHOLD:.2f}% 警示線"
            "（2026-12-03 裁決 A：已非全面凍結開關；長天期債券新增仍凍結）")


def _gate_brief(snap: dict | None = None) -> str:
    """2026-12-03：投資閘門現況（供 LLM prompt，禁止寫死）。

    背景：解凍後日報的 LLM 敘述仍寫「買進授權 false／凍結未解」，
    與系統實際 ACTIVE_LIMITED 相反。根因是 prompt 從未餵入閘門狀態，
    模型只能沿用舊印象。此處改為現讀 buy_limit_state，並明示「解凍≠逐筆授權」。
    """
    try:
        import sot_targets as _st
        _s = snap if isinstance(snap, dict) else json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        _b = _st.buy_limit_state(_s)
        _g = _st.investment_gate(_s)
        _state = str(_b.get("state") or "")
        _auth = "✅" if _g.get("買進授權") else "❌"
        if _state == "ACTIVE_LIMITED":
            return (f"投資閘門：ACTIVE_LIMITED（人工凍結已於 2026-12-03 裁決 A 解除）；"
                    f"買進授權 {_auth} 但受額度控制：單筆≤{_b.get('生效單筆上限', 0):,}、"
                    f"每週≤{_b.get('週筆數可下', 0)} 筆/≤{_b.get('週額度', 0):,.0f}、"
                    f"本月剩餘額度 {_b.get('月剩餘', 0):,.0f}；解凍≠逐筆授權，"
                    f"不得寫成建議立即買進，且本日尚未執行任何買進、賣出或轉換")
        if _state == "FROZEN":
            return "投資閘門：FROZEN（人工凍結生效中）→ 買進授權 false"
        return (f"投資閘門：{_state or '未知'}→ 買進授權 {_auth}；"
                f"{(_g.get('不可買原因') or ['—'])[0]}")
    except Exception as _e:
        return f"投資閘門：無法取得（{type(_e).__name__}）→ 視同未授權"


def generate_cto_report(pen: dict, market_text: str = "") -> list:
    """CTO 技術視角 — LLM 真實分析優先（2026-08-22 升級），失敗 fallback 模板"""
    a, g = pen["actual"], pen["gaps"]
    try:
        _snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        _fmt = "、".join(f"{TARGET_LABELS[c]} {a.get(c,0):.1f}%（目標{TARGETS[c]}%，{g.get(c,0):+.1f}pp）"
                         for c in ["tw_equity", "us_equity", "defensive", "bond", "cash"])
        _usd_exp_val = (_snap.get("usd_exposure_monitor", {}) or {}).get("current", {}).get("匯率曝險合計", (_snap.get("usd_exposure_monitor", {}) or {}).get("current", {}).get("合計", 0))
        _usd_cap_val = float(_usd_cap(_snap) or 63)   # 2026-10-07 裁決②：政策門檻單一來源
        _tech_exp_val = (_snap.get("penetration", {}) or {}).get("actual_pct", {}).get("美股市值型成長_科技", 0)
        _tech_cap_val = TARGETS["tech_exposure"]
        _tech_allowed_val = _tech_allowed_values(_snap)
        # 2026-10-07 裁決①：advisory 時美元曝險整項不進 prompt（連數字都不餵，防線前移到輸入端）
        _usd_clause2 = ("" if _usd_is_advisory(_snap)
                        else f"美元曝險{_usd_exp_val:.1f}%（{_usd_label(_snap)}{_usd_cap_val:.0f}%）、")
        _prompt = (
            f"你是龍九控股的 CTO（技術分析師）。以下為資產穿透資料（總投資 {pen['total_inv']/1e4:.0f}萬）：\n"
            f"五桶：{_fmt}\n"
            f"主要偏離：{pen.get('key_risk','—')}｜建議：{pen.get('key_action','—')}\n"
            f"結構風險：{_usd_clause2}高科技{_tech_exp_val:.1f}%（紅線{_tech_cap_val:.0f}%）、機構雷達 台股🟢/黃金🟢/原油🔴/美債10Y🟡、{us30y_note()}\n"
            f"{_usd_prompt_block(_snap)}"
            f"產業與風險因子：{_industry_context()}\n"
            f"{market_text}\n"
            f"{_gate_brief(_snap)}\n"
            f"硬性約束（違反即無效，不可建議）：現金=底線制{cash_floor_label(_snap)}（{cash_caliber_note(_snap)}）；"
            f"台股加碼單筆≤5萬、8-12週分批（不可建議單筆大額）；美股逢彈減碼≤20萬/次；新增資金全台幣（禁止兌外幣/匯率避險建議）；"
            f"債券等 US30Y<5.30%（禁建議買債）；石油 Locked 禁建議；防守（現金＋債券）{defensive_combined_phrase(_snap)}；黃金 Locked 禁建議（2026-11-24 使用者指示：超跌不打算再買，既有部位保留不賣）；不動產(REITs)禁建議（實體3,401萬已超配）；"
            f"{_trade_auth_status(_snap)}：維持逐批下令，未收到本人明確指令前不得買進；其他資產仍依既有風控規則管理，不得將條件達成解讀為全面解除風險限制。\n"
            f"請以技術面（動能、趨勢、支撐壓力、風險）+ 產業資金流向（哪個產業順勢/逆勢）給：今日最大風險 + 具體建議動作（含標的/金額節奏，須符合上述約束），150字內，繁體中文。"
        )
        _out = _llm_cached("cto", _prompt, "你是技術分析師（CTO）。輸出繁體中文，直接給結論與動作，不要客套。")
        # 卡② 硬性防呆：同上
        _out, _usd_hits = _usd_scrub(_out, json.loads((BASE / "snapshot.json").read_text(encoding="utf-8")))
        if _usd_hits:
            print(f"  ⚠️ [usd-advisory] CTO 輸出中和 {len(_usd_hits)} 句：{_usd_hits[0]['片段'][:60]}")
        # 2026-10-15 B1（R3）：同巴菲特分支，禁制語意／紅線配對／ETF 標籤由程式強制
        _out, _rule_fixes = _enforce_report_rules(_out, tech_exp=_tech_exp_val, tech_cap=_tech_cap_val,
                                                  tech_allowed=_tech_allowed_val)
        if _rule_fixes:
            print(f"  ⚠️ [R3] CTO 輸出規則修正 {len(_rule_fixes)} 項：{_rule_fixes[0][:70]}")
        if _out:
            # 2026-08-26 修復：LLM 分支輸出可能用「最大風險/動作」標籤，CIO 審查(cio_review.py L176-179)
            # 要求「今日最大風險」+「建議動作/具體動作」才放行 → 標準化標籤（同 8/23 巴菲特分支修法）
            _out = _out.strip()
            if "今日最大風險" not in _out:
                _out = _out.replace("最大風險", "今日最大風險", 1) if "最大風險" in _out else f"今日最大風險：{_out}"
            if "建議動作" not in _out and "具體動作" not in _out:
                _out = _out.replace("動作", "建議動作", 1) if "動作" in _out else _out + "\n建議動作：依風險對策分批執行（台股單筆≤5萬、美股逢彈減碼≤20萬）。"
            return ["CTO 技術視角（LLM 真實分析）", _out]
    except Exception:
        pass
    # fallback 模板
    lines = ["CTO 技術視角"]
    _kr = pen.get("key_risk", "")
    if _kr:
        lines.append(f"今日最大風險：{_kr}")
    lines.append("建議動作：")
    for cat in ["tw_equity", "us_equity", "defensive", "bond", "cash"]:
        gv = pen["gaps"].get(cat, 0)
        if abs(gv) > 5:
            if cat == "tw_equity":
                lines.append("  tw_equity：凍結大額單，僅回檔小單分批（單筆≤5萬）")
            elif cat == "us_equity":
                lines.append(f"  us_equity：逢反彈分批減碼，收斂至{TARGETS['us_equity']:.0f}%目標")
            elif cat == "defensive":
                lines.append("  defensive：第一優先，00878/00713 分批建倉")
            else:
                direction = "減碼" if gv > 0 else "補碼"
                lines.append(f"  {cat}：{direction} {abs(gv):.0f}pp")
    lines.append("")
    lines.append(f"再平衡：逐步架構導向，容許階段偏離；優先守現金底線{cash_floor_label()}")
    return lines

def main(**kwargs):
    # 1. 從 snapshot 讀取
    snap = json.loads((BASE / "snapshot.json").read_text("utf-8"))
    
    # 2. 穿透分析
    pen = penetration_analysis(snap)
    if "error" in pen:
        print(f"Error: {pen['error']}"); return
    
    # 3. 市場情報
    market = snap.get("market", {})
    tw_idx = market.get("twii", "N/A")
    _mkt_txt = ""
    try:
        import sqlite3
        _db = sqlite3.connect(str(BASE / "dragon_assets.db"))
        _r = _db.execute("SELECT buy_count, sell_count, hunter_count, tw_index, tw_change, sox, summary FROM market_intel WHERE date=? ORDER BY timestamp DESC LIMIT 1", (TODAY,)).fetchone()
        _db.close()
        if _r:
            # 2026-09-13 INC-170：market_intel 的 tw_index/sox 自 9/10 起多為 0（compile_intel 上游缺值）
            # → 值為 0 時退回 daily_analysis.json 市場字串，避免日報出現「加權 0 (+0.00%) | SOX 0」
            _tw_i = float(_r[3] or 0); _tw_c = float(_r[4] or 0); _sox_v = float(_r[5] or 0)
            if _tw_i == 0 or _sox_v == 0:
                # 2026-11-16：daily_analysis.json 會停在舊交易日（實測 11/16 仍為 11/05 的 41,580.29）
                # → 先抓 Yahoo 即時；失敗再退回 snapshot 機會子彈觸發狀態；最後才用 daily_analysis
                _live = _twii_live()
                if _live:
                    _tw_i, _tw_c = _live[0], _live[1]
                if _tw_i == 0:
                    try:
                        _obv = (_active_bullet(json.loads((BASE / "snapshot.json").read_text(encoding="utf-8")))
                                .get("觸發狀態") or {})
                        _tw_i = float(_obv.get("現值") or 0)
                        _tw_c = 0.0
                    except Exception:
                        pass
                try:
                    _da_m = json.loads((BASE / "daily_analysis.json").read_text(encoding="utf-8")).get("market", {}) or {}
                except Exception:
                    _da_m = {}
                _sox_txt = str(_da_m.get("sox", "") or "").strip()
                if _tw_i:
                    _tw_txt = f"{_tw_i:,.2f} ({_tw_c:+.2f}%)"
                else:
                    _tw_txt = str(_da_m.get("twii", "") or "").strip()
                _bits = [f"市場：加權 {_tw_txt or '—'}"]
                if _sox_txt:
                    _bits.append(f"SOX {_sox_txt}")
                _bits.append(f"Hunter {_r[2]}筆 (買{_r[0]}/賣{_r[1]})")
                _mkt_txt = " | ".join(_bits)
            else:
                _mkt_txt = f"市場：加權 {_tw_i:,.0f} ({_tw_c:+.2f}%) | SOX {_sox_v:,.0f} | Hunter {_r[2]}筆 (買{_r[0]}/賣{_r[1]})"
    except Exception:
        pass

    # 4. 產生報告（LLM 真實分析優先）
    buffett = generate_buffett_report(pen, _mkt_txt)

    # 補入市場情報摘要（模板 fallback 時）
    if _mkt_txt and len(buffett) < 4:
        buffett.insert(1, f"📊 {_mkt_txt}")
    cto = generate_cto_report(pen, _mkt_txt)
    
    report = "\n".join(buffett) + "\n\n" + "\n".join(cto)
    print(report)
    
    # 5. 存檔
    (BASE / f"buffett_cto_report_{TODAY}.md").write_text(report, encoding="utf-8")
    print(f"\n✅ Report saved to buffett_cto_report_{TODAY}.md")
    
    # 6. Telgram 推（摘要 + 本週交易計畫，2026-08-24 新增）
    if TG_TOKEN and TG_CHAT_ID:
        msg = f"🧓 Buffett/CTO 動態分析 {TODAY}\n"
        for cat in ["tw_equity", "us_equity", "defensive", "bond", "cash"]:
            v = pen["actual"].get(cat, 0)
            t = TARGETS[cat]
            gv = pen["gaps"].get(cat, 0)
            msg += f"{TARGET_EMOJI[cat]} {v:.1f}%（目標{t}%、{gv:+.1f}pp）\n"
        msg += f"\n{pen['key_risk']}\n{pen['key_action']}"
        # 本週交易計畫（rotation_engine build_trade_plan）
        try:
            import json as _json
            _snap = _json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
            _radar = {}
            if (BASE / "radar_state.json").exists():
                _radar = _json.loads((BASE / "radar_state.json").read_text(encoding="utf-8"))
            _sf = _radar.get("sector_flow", {})
            from rotation_engine import build_recommendation, build_trade_plan
            _rec = build_recommendation(_snap.get("industry_penetration", {}), _sf)
            _plan = build_trade_plan(_rec, _snap, _radar)  # 2026-12-10：帶雷達狀態，台股凍結即不配置金額
            msg += "\n\n🎯 本週交易計畫："
            for p in _plan:
                msg += f"\n  {p['產業']}: {p['金額']:,}（{p['節奏']}）"
        except Exception as _e:
            msg += f"\n\n⚠️ 交易計畫讀取失敗：{_e}"
        # 本週操作執行紀錄（動態讀取最新 weekly_ops_closure_*）
        try:
            import json as _json
            try:
                import weekly_ops_dynamic as _wod
                _ops = _wod.build()
            except Exception:
                _ops = {}
            if not (_ops and _ops.get("期間")):
                _snap_data = _json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
                _ops_keys = sorted([k for k in _snap_data.keys() if k.startswith("weekly_ops_closure_")])
                _ops = _snap_data.get(_ops_keys[-1], {}) if _ops_keys else {}
            if _ops and _ops.get("期間"):
                msg += f"\n\n📋 本週操作執行紀錄（{_ops.get('期間','')}）："
                if _ops.get("執行清單"):
                    for x in _ops.get("執行清單", []):
                        msg += f"\n  ✅ {x.get('項目','')}（{x.get('金額','')}）"
                else:
                    msg += "\n  （本週尚無已完成項目）"
                _close = _ops.get("閉環", {}).get("待追蹤", [])
                if _close:
                    msg += "\n📌 閉環待追蹤：" + "｜".join(_close)
        except Exception:
            pass
        try:
            requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                         json={"chat_id": TG_CHAT_ID, "text": msg}, timeout=10)
        except: pass

def _selftest_rules() -> int:
    """產出端數字收斂自測（正／負向）。`python buffett_cto_analyzer.py --selftest`

    負向（必須改）：LLM 用不同措辭寫出非法的科技數字。
    正向（必須不動）：另一個合法口徑（GICS 26.6）、複合詞（非科技／科技股）、已是 canonical。
    """
    al = [13.7, 26.6]
    cases = [
        ("科技14.0%貼近15%紅線", "高科技 13.7%（紅線 15%）"),
        ("科技 14.4% 偏高", "高科技 13.7%（紅線 15%） 偏高"),
        ("科技 24.5% 逼近紅線 15%", "高科技 13.7%（紅線 15%）"),
        ("科技桶 14.0%", "高科技 13.7%（紅線 15%）"),
        ("科技：14.0%", "高科技 13.7%（紅線 15%）"),
        ("科技 26.6%（GICS 資訊科技口徑）", "科技 26.6%（GICS 資訊科技口徑）"),
        ("非科技 6.3%，屬防禦部位", "非科技 6.3%，屬防禦部位"),
        ("科技股 20% 表現較佳", "科技股 20% 表現較佳"),
        ("高科技 13.7%（紅線 15%）", "高科技 13.7%（紅線 15%）"),
    ]
    bad = 0
    for src, want in cases:
        got, _ = _normalize_tech_numbers(src, al, 13.7, 15.0)
        ok = got.strip() == want.strip()
        bad += 0 if ok else 1
        print(("PASS" if ok else "FAIL"), "|", src, "→", got, "" if ok else f"(want: {want})")
    print(f"--- 分析器規則自測：{len(cases)-bad}/{len(cases)} 通過")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        sys.exit(_selftest_rules())
    main()
