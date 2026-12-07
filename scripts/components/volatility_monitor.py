"""投資波動損失檢視卡（2026-09-16 建立）

用途：把「近 2/6/15/30 交易日的總資產與投資部位變動」換算成「約幾個月配息」，
      再補一段最壞情境模擬（市場再跌 5%），讓波動從「帳面數字」變成可感知的生活量尺。

兩處消費端，樣式不同（2026-09-16 INC-209 修）：
  - 儀表板（build_dashboard.py）：theme="dark"（Tailwind 深色指揮中心）
  - 日報（run_daily.render_daily_report）：theme="light"（日報自己的 .card/.callout 設計系統）
    ⚠️ 日報沒有載入 Tailwind，直接塞深色版會變沒樣式的裸文字。

BASE 一律由 __file__ 推算：舊版用 Path(".").resolve()，只要 cron 的 CWD 不是 repo 根目錄，
就會靜默降級成「⚠️ 無歷史資產差異資料」（不報錯、卡片變空）。
"""
import io
import json
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]      # longjiu_system 根目錄（不吃 CWD）
SNAPSHOT = BASE / "snapshot.json"
HISTORY = BASE / "asset_diff_history.json"


def get_asset_diff_history():
    try:
        content = io.open(HISTORY, encoding="utf-8").read()
        return json.loads(content)
    except Exception:
        return {}


def inv(r):
    return ((r.get("securities_market", 0) or 0)
            + (r.get("fund_market", 0) or 0)
            + (r.get("insurance_current", 0) or 0))


def _periods(R, today):
    """回傳 [(label, 起始日 dict)]，不含資料不足的期間。"""
    all_dates = sorted([k for k in R.keys() if k <= today])
    out = []
    for label, off in (("近2交易日", 2), ("近6交易日", 6), ("近15交易日", 15), ("近30交易日", 30)):
        idx = len(all_dates) - 1 - off
        if idx < 0:
            continue
        prev = R.get(all_dates[idx])
        if prev:
            out.append((label, prev))
    return out


def _pledge_metrics():
    """質押水位（真值：snapshot.fund_pledge_loan／funds_cathay）。回 None 表示資料不足。"""
    try:
        s = json.load(io.open(SNAPSHOT, encoding="utf-8"))
    except Exception:
        return None
    loan = float(s.get("fund_pledge_loan") or 0)
    pool = float(s.get("funds_cathay") or 0)
    if loan <= 0 or pool <= 0:
        return None
    ltv_self = loan / pool * 100              # 自算 LTV（當日逐檔淨值口徑）
    stop = 53.0
    pool_at_stop = loan / stop * 100          # LTV 觸 53% 時的池值
    # 2026-12-01 修（使用者核准 Bug②）：原式 (pool/pool_at_stop-1) 是除以「目標池值」，
    # 等於把跌幅放大了 (pool-pool_at_stop)/pool_at_stop 倍；正確應除以「現池值」。
    # 例：11,538,737 → 11,132,075 應為 3.52%，原式得 3.65%。
    buf_pct = (1 - pool_at_stop / pool) * 100  # 池值還能跌幾 %
    maint = pool / loan * 100                 # 維持率（自算：當日逐檔淨值口徑）
    # 2026-12-08 裁決 C-2（使用者）：維持率必須同時標示「系統自算」與「銀行通知」。
    # 兩者分母不同源（自算用當日逐檔淨值；銀行用其估值日＋計息口徑）→ 數值必然有差，
    # 例如自算 196.56% vs 銀行通知 195%。不得只顯示其中一個。
    _now = s.get("ltv_stage_now") or {}
    app_ltv = bank_maint = None
    try:
        app_ltv = float(_now.get("LTV_pct"))
    except (TypeError, ValueError):
        app_ltv = None
    try:
        bank_maint = float(_now.get("維持率_pct"))
    except (TypeError, ValueError):
        bank_maint = None
    # LTV 也雙標（2026-12-08 裁決 C-2）：採用值＝自算與 App 取較保守（較高），
    # 與 sot_targets.pledge_ltv_detail 同政策；自算原始值另存供對照。
    ltv = max(_v for _v in (ltv_self, app_ltv) if _v is not None) if app_ltv else ltv_self
    return {"loan": loan, "pool": pool, "ltv": ltv, "ltv_self": ltv_self, "stop": stop,
            "pool_at_stop": pool_at_stop, "buf_pct": buf_pct, "maint": maint,
            "app_ltv": app_ltv, "app_date": str(_now.get("判定日") or "") or None,
            "app_maint": (round(10000.0 / app_ltv, 2) if app_ltv else None),
            "bank_maint": bank_maint,
            "bank_maint_txt": (((str(_now.get("維持率_顯示") or "").split("（")[0].strip()
                                 or ("%.0f" % bank_maint))
                                + "（原值 %.2f%%）" % bank_maint)
                               if bank_maint is not None else None),
            "maint_date": str(_now.get("維持率_日期") or _now.get("判定日") or "") or None,
            "pool_at_160": loan * 1.60, "pool_at_140": loan * 1.40}


def _pledge_block(theme: str) -> str:
    m = _pledge_metrics()
    if not m:
        return ""
    # 維持率雙標（2026-12-08 裁決 C-2）：自算為主，銀行通知同列；兩者不得互相覆蓋
    _mt = f"{m['maint']:.2f}%（自算）"
    if m.get("bank_maint_txt"):
        _d = ("，" + m["maint_date"][5:]) if m.get("maint_date") else ""
        _mt += "｜銀行通知 " + m["bank_maint_txt"] + _d
    elif m.get("app_maint") is not None:
        _mt += "｜App 反推 %.2f%%" % m["app_maint"]
    # LTV 雙標：採用值（較保守）＋自算原始值；兩者不同時必須同時呈現
    _lt = f"{m['ltv']:.2f}%"
    if m.get("app_ltv") and abs(m["ltv"] - m["ltv_self"]) >= 0.005:
        if abs(m["ltv"] - m["app_ltv"]) < 0.005:
            _lt += "（銀行；自算 %.2f%%）" % m["ltv_self"]
        else:
            _lt += "（自算 %.2f%%／銀行 %.2f%%）" % (m["ltv_self"], m["app_ltv"])
    flag = "🔴" if m["ltv"] >= m["stop"] else ("🟡" if m["ltv"] >= 52 else "🟢")
    if theme == "dark":
        return ("<div class='luxury-card p-6 space-y-3'>"
                f"<h4 class=\"text-md font-bold text-white\">🏦 質押水位（LTV {flag} {_lt}）</h4>"
                "<ul class='text-xs text-slate-300 space-y-1.5 list-disc pl-4'>"
                f"<li>借款 {m['loan']:,.0f}／擔保池 {m['pool']:,.0f}｜維持率 {_mt}</li>"
                f"<li>距 {m['stop']:.0f}% 停止線：池需 <b>{m['pool_at_stop']:,.0f}</b>"
                f"（還能跌 {m['buf_pct']:.2f}%）</li>"
                f"<li>距 160% 通知線：池需 {m['pool_at_160']:,.0f}｜140% 追繳線：池需 {m['pool_at_140']:,.0f}</li>"
                "</ul></div>")
    return ('<div class="callout callout-bear">'
            f"<strong>🏦 質押水位（LTV {flag} {_lt}）</strong>"
            f"<div>借款 <b>{m['loan']:,.0f}</b>／擔保池 <b>{m['pool']:,.0f}</b>"
            f"｜維持率 <b>{_mt}</b></div>"
            f"<div>距 {m['stop']:.0f}% 停止線：池需 <b>{m['pool_at_stop']:,.0f}</b>"
            f"（還能跌 <b>{m['buf_pct']:.2f}%</b>）</div>"
            f"<div style=\"font-size:13px;color:#6b7280\">160% 通知線池需 {m['pool_at_160']:,.0f}｜"
            f"140% 追繳線池需 {m['pool_at_140']:,.0f}</div></div>")


def _review_inline(R, today, cur, theme: str, lookback: int = 30) -> str:
    """評估檢討（併入「最壞情境模擬」卡內，不另開卡）：近 N 筆低點→現況回復、收復比例。"""
    dates = sorted([k for k in R.keys() if k <= today])[-lookback:]
    if len(dates) < 5:
        return ""
    base = R[dates[0]]
    lo_d = min(dates, key=lambda k: R[k]["total_assets"])
    lo = R[lo_d]
    t0 = base.get("total_assets") or 0
    tl = lo.get("total_assets") or 0
    tc = cur.get("total_assets") or 0
    if not t0 or not tl:
        return ""
    drop = t0 - tl
    rec = tc - tl
    rec_share = (rec / drop * 100) if drop else 0
    i0, il, ic = inv(base), inv(lo), inv(cur)
    inv_drop = (il / i0 - 1) * 100 if i0 else 0
    inv_rec = (ic / il - 1) * 100 if il else 0
    m = _pledge_metrics()
    ltv_txt = ""
    if m:
        ltv_txt = (f"目前 LTV {m['ltv']:.2f}%，距 {m['stop']:.0f}% 停止線僅 {m['stop']-m['ltv']:.2f}pp"
                   f"（池還能跌 {m['buf_pct']:.2f}%）。")
    if theme == "dark":
        return ("<div class='border-t border-slate-700 mt-3 pt-3 space-y-2'>"
                "<div class=\"text-xs font-bold text-amber-300\">🔍 評估檢討：低點回檔與回復</div>"
                "<ul class='text-xs text-slate-300 space-y-1.5 list-disc pl-4'>"
                f"<li>近 {len(dates)} 筆低點 <b>{lo_d}</b>：總資產 {tl:,.0f}（{tl/t0*100-100:+.2f}%）</li>"
                f"<li>低點 → 最新 {tc:,.0f}：<b>{rec:+,.0f}（{rec_pct_guard(tl, rec):+.2f}%）</b>，"
                f"收復低點跌幅 <b>{rec_share:.1f}%</b></li>"
                f"<li>投資部位 高→低 {inv_drop:+.2f}%、自低點 {inv_rec:+.2f}%</li>"
                f"<li>檢討：跌幅大小由配置決定（台股比重低＝跌得少也彈得少）；"
                f"能改變結果的是<b>水位</b>，不是選股。{ltv_txt}</li>"
                "</ul></div>")
    return ('<div style="border-top:1px dashed #d1d5db;margin-top:10px;padding-top:8px">'
            "<strong>🔍 評估檢討：低點回檔與回復</strong>"
            f"<div>近 {len(dates)} 筆低點 <b>{lo_d}</b>：總資產 <b>{tl:,.0f}</b>（{tl/t0*100-100:+.2f}%）</div>"
            f"<div>低點 → 最新 <b>{tc:,.0f}</b>：<b>{rec:+,.0f}</b>"
            f"（{rec_pct_guard(tl, rec):+.2f}%），收復低點跌幅 <b>{rec_share:.1f}%</b></div>"
            f"<div>投資部位 高→低 <b>{inv_drop:+.2f}%</b>、自低點 <b>{inv_rec:+.2f}%</b></div>"
            f"<div style=\"font-size:13px;color:#6b7280\">檢討：跌幅由配置決定（台股比重低＝跌得少也彈得少）；"
            f"能改變結果的是水位，不是選股。{ltv_txt}</div></div>")


def rec_pct_guard(base_val, delta) -> float:
    return (delta / base_val * 100) if base_val else 0.0


def make_volatility_report(theme: str = "dark") -> str:
    d = get_asset_diff_history()
    _missing = ("<p style='color:#64748b;font-size:14px'>⚠️ 無歷史資產差異資料</p>"
                if theme == "light" else
                "<p class='text-xs text-slate-400'>⚠️ 無歷史資產差異資料</p>")
    if not d:
        return _missing

    R = {r["date"]: r for r in d.values()}
    today = date.today().isoformat()
    cur = R.get(today)
    if not cur:
        # fallback: 用最近一筆資料的日期
        all_dates = sorted([k for k in R.keys() if k <= today])
        if all_dates:
            today = all_dates[-1]
            cur = R.get(today)
        if not cur:
            return ("<p style='color:#64748b;font-size:14px'>⚠️ 無歷史資產差異資料</p>"
                    if theme == "light" else
                    "<p class='text-xs text-slate-400'>⚠️ 無歷史資產差異資料</p>")

    periods = _periods(R, today)
    try:
        _md = json.load(io.open(SNAPSHOT, encoding="utf-8")).get("monthly_dividend")
    except Exception:
        _md = None
    monthly_dividend = float(_md) if _md else 0

    if theme == "dark":
        return _render_dark(today, cur, periods, monthly_dividend, R)
    return _render_light(today, cur, periods, monthly_dividend, R)


def _render_dark(today, cur, periods, monthly_dividend, R) -> str:
    parts = [f'<h4 class="text-md font-bold text-white">📊 投資波動損失檢視（{today}）</h4>',
             "<div class='grid grid-cols-1 md:grid-cols-2 gap-4'>"]
    for label, prev in periods:
        dt = cur["total_assets"] - prev["total_assets"]
        di = inv(cur) - inv(prev)
        pt = (dt / prev["total_assets"] * 100) if prev["total_assets"] else 0
        pi = (di / inv(prev) * 100) if inv(prev) else 0
        parts.append("<div class='bg-slate-900/40 p-4 rounded-xl border border-slate-800 space-y-2'>")
        parts.append(f"<span class='text-xs font-bold text-red-400'>{label}</span>")
        parts.append("<ul class='text-xs text-slate-300 space-y-1.5 list-disc pl-4'>")
        parts.append(f"<li>總資產 {dt:+,.0f} TWD ({pt:+.2f}%)</li>")
        parts.append(f"<li>投資部位 {di:+,.0f} TWD ({pi:+.2f}%)</li>")
        parts.append(f"<li>約 {abs(di) / monthly_dividend:.1f} 個月配息</li>" if monthly_dividend > 0
                     else "<li>月配息數據缺失或為零，無法計算相對波動</li>")
        parts.append("</ul></div>")
    parts.append("</div>")
    parts.append("<div class='luxury-card p-6 space-y-4'>")
    parts.append('<h4 class="text-md font-bold text-white">🚨 短線壓力：市場再跌 5%（-10%／-20%／-30% 階梯見本區「每日資產防禦檢查」）</h4>')
    parts.append("<ul class='text-xs text-slate-300 space-y-1.5 list-disc pl-4'>")
    parts.append(f"<li>總投資部位預估損失：{inv(cur) * 0.05:,.0f} TWD</li>")
    parts.append(f"<li>其中保單資產預估損失：{cur.get('insurance_current', 0) * 0.05:,.0f} TWD</li>")
    parts.append("</ul>")
    parts.append(_review_inline(R, today, cur, "dark"))
    parts.append("</div>")
    parts.append(_pledge_block("dark"))
    return "\n".join(parts)


def _render_light(today, cur, periods, monthly_dividend, R) -> str:
    """日報版：沿用日報自己的設計系統（.card / .callout-bear），不用 Tailwind。"""
    parts = [f"<h2>📊 投資波動損失檢視（{today}）</h2>", '<div class="card">',
             '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px">']
    for label, prev in periods:
        dt = cur["total_assets"] - prev["total_assets"]
        di = inv(cur) - inv(prev)
        pt = (dt / prev["total_assets"] * 100) if prev["total_assets"] else 0
        pi = (di / inv(prev) * 100) if inv(prev) else 0
        _md_txt = (f"約 {abs(di) / monthly_dividend:.1f} 個月配息" if monthly_dividend > 0
                   else "月配息數據缺失，無法換算")
        parts.append('<div style="border:1px solid #e5e7eb;border-radius:10px;padding:10px 12px">')
        parts.append(f'<div style="font-weight:700;color:#ef4444;font-size:15px;margin-bottom:4px">{label}</div>')
        parts.append('<div style="font-size:15px;line-height:1.9">')
        parts.append(f'<div>總資產 <b style="float:right">{dt:+,.0f}</b>（{pt:+.2f}%）</div>')
        parts.append(f'<div>投資部位 <b style="float:right">{di:+,.0f}</b>（{pi:+.2f}%）</div>')
        parts.append(f'<div style="color:#6b7280">{_md_txt}</div>')
        parts.append("</div></div>")
    parts.append("</div></div>")
    parts.append('<div class="callout callout-bear">')
    parts.append("<strong>🚨 短線壓力：市場再跌 5%（-10%／-20%／-30% 階梯見本區「每日資產防禦檢查」）</strong>")
    parts.append(f"<div>總投資部位預估損失：<b>{inv(cur) * 0.05:,.0f} TWD</b></div>")
    parts.append(f"<div>其中保單資產預估損失：<b>{cur.get('insurance_current', 0) * 0.05:,.0f} TWD</b></div>")
    parts.append(_review_inline(R, today, cur, "light"))
    parts.append("</div>")
    parts.append(_pledge_block("light"))
    return "\n".join(parts)
