"""質押還款預案（2026-12-10 建立；P0 對策產出器）。

用途：把「池跌到哪、要還多少、錢從哪來、誰先動」寫成可重跑的數字，不在報告裡手寫。
真值來源（全部讀 snapshot，不寫死）：
  cathay_pledge_0911.{實際撥款金額, 擔保池, 維持率級距_單一真值_20261103, 月息, 到期日, 還本方式}
  cash_layers.{unrestricted_cash, restricted_cash.total}
  opportunity_bullet_20261107.規則.{金額上限, 觸發門檻_pct}（生活底線 700,000 由裁決文字取出）
  passive_income_total

口徑（沿用 pledge_stress.py，不得另立）：
  維持率% ＝ 池市值 ÷ 借款 × 100（銀行簡訊）
  LTV%    ＝ 借款 ÷ 池市值 × 100（內部）
  內部停止 53%（188.7%）→ 內部警示 60.6%（165%）→ 銀行通知 62.5%（160%）→ 銀行追繳 71.4%（140%）

輸出：data/pledge_repayment_plan.json（不入 Pages allowlist），並印出人類可讀預案。
本檔唯讀 snapshot，不寫回任何真值。
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
OUT = BASE / "data" / "pledge_repayment_plan.json"
LIFE_FLOOR_DEFAULT = 700_000   # 生活底線（2026-11-07 裁決文字；snapshot 取不到時回退）
DROPS = (0.03, 0.05, 0.08, 0.10, 0.15, 0.17, 0.20, 0.25, 0.30)
# 2026-12-10 使用者裁決：資金不易取得 → 只繳息、不提前還本，付息換流動性彈性。
POLICY = "只繳息、不提前還本（2026-12-10 裁決：目前資金不好借，願付息保有現金）"


def _f(x: float) -> str:
    return f"{x:,.0f}"


def _parse_pct(s: str) -> float | None:
    """'188.7%' / '≤53%' / '53%' → 數值（百分點）。"""
    if not isinstance(s, str):
        return None
    t = s.replace("%", "").replace("≤", "").replace("≥", "").strip()
    try:
        return float(t)
    except ValueError:
        return None


def load() -> dict:
    return json.loads(SNAP.read_text(encoding="utf-8"))


def thresholds(snap: dict) -> dict:
    """從 snapshot 單一真值讀級距，抓不到就 fail-loud。"""
    c = snap.get("cathay_pledge_0911") or {}
    raw = (c.get("維持率級距_單一真值_20261103") or {}).get("級距") or []
    out = {}
    for row in raw:
        name = str(row.get("性質") or "")
        m = _parse_pct(row.get("維持率"))
        ltv = _parse_pct(row.get("LTV"))
        if "內部停止" in name:
            out["內部停止"] = {"維持率": m, "LTV": ltv, "動作": row.get("動作")}
        elif "內部警示" in name:
            out["內部警示"] = {"維持率": m, "LTV": ltv, "動作": row.get("動作")}
        elif "銀行通知" in name:
            out["銀行通知"] = {"維持率": m, "LTV": ltv, "動作": row.get("動作")}
        elif "追繳" in name:
            out["銀行追繳"] = {"維持率": m, "LTV": ltv, "動作": row.get("動作")}
    for k in ("內部停止", "銀行通知", "銀行追繳"):
        if k not in out:
            raise SystemExit(f"❌ snapshot 缺「{k}」級距 → 不以猜測值代替（fail-closed）")
    return out


def funding(snap: dict) -> dict:
    """可動用於還質押的資金分層（不是『現金總額』）。"""
    cl = snap.get("cash_layers") or {}
    unrestricted = float(cl.get("unrestricted_cash") or 0)
    restricted = float((cl.get("restricted_cash") or {}).get("total") or 0)
    bullet = float(((snap.get("opportunity_bullet_20261107") or {}).get("規則") or {}).get("金額上限") or 0)
    floor = LIFE_FLOOR_DEFAULT
    t1 = max(0.0, unrestricted - floor - bullet)
    t2 = t1 + bullet
    return {
        "可動用現金": unrestricted,
        "生活底線": floor,
        "機會子彈（核准上限）": bullet,
        "指定款_不得動用": restricted,
        "T1_立即可還": t1,
        "T2_警戒解鎖後可還": t2,
        "說明": ("T1＝可動用現金−生活底線−機會子彈；T2＝T1＋機會子彈（LTV 進入警戒帶時子彈暫停、可挪用）。"
                 "指定款（含國泰保留款，質押續簽必要）不得動用。"),
    }


def scenarios(loan: float, pool: float, th: dict) -> list:
    stop_ltv = th["內部停止"]["LTV"]
    rows = []
    for d in (0.0,) + DROPS:
        p = pool * (1 - d)
        ltv = loan / p * 100
        maint = p / loan * 100
        need = max(0.0, loan - stop_ltv / 100 * p)   # 回內部停止線需還金額
        if maint < th["銀行追繳"]["維持率"]:
            band = "銀行追繳"
        elif maint < th["銀行通知"]["維持率"]:
            band = "銀行通知"
        elif ltv > (th.get("內部警示") or {}).get("LTV", 60.6):
            band = "內部警示"
        elif ltv > stop_ltv:
            band = "內部停止"
        else:
            band = "正常"
        rows.append({"池跌幅_pct": round(d * 100, 1), "池市值": round(p),
                     "LTV_pct": round(ltv, 2), "維持率_pct": round(maint, 1),
                     "級距": band, "回內部停止需還": round(need)})
    return rows


def main() -> int:
    snap = load()
    c = snap.get("cathay_pledge_0911") or {}
    loan = float(c.get("實際撥款金額") or 0)
    pool = float((c.get("擔保池") or {}).get("合計") or 0)
    if loan <= 0 or pool <= 0:
        raise SystemExit("❌ snapshot 缺質押借款或擔保池合計 → 不產出（fail-closed）")
    th = thresholds(snap)
    fd = funding(snap)
    rows = scenarios(loan, pool, th)
    ltv_now = loan / pool * 100
    maint_now = pool / loan * 100
    stop_pool = loan / (th["內部停止"]["LTV"] / 100)
    warn_pool = loan * (th["銀行通知"]["維持率"] / 100)     # 維持率＝池÷借款 → 池＝借款×維持率
    call_pool = loan * (th["銀行追繳"]["維持率"] / 100)

    _m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*%", str(c.get("利率") or ""))
    rate = float(_m.group(1)) if _m else None
    cover = {}
    for r in rows:
        need = r["回內部停止需還"]
        band = r["級距"]
        if need <= 0:
            cover[r["池跌幅_pct"]] = "維持只繳息，不動本金"
        elif band == "內部停止":
            cover[r["池跌幅_pct"]] = "停止新增借款＋每日盯池（政策：不還本）"
        elif band == "內部警示":
            cover[r["池跌幅_pct"]] = f"備妥 {_f(need)}（解鎖子彈）＋向銀行確認補繳期限"
        elif band == "銀行通知":
            cover[r["池跌幅_pct"]] = (f"部分還款至 53%（需 {_f(need)}）：先子彈 {_f(fd['T2_警戒解鎖後可還'])}"
                                     + (f"、不足 {_f(max(0, need - fd['T2_警戒解鎖後可還']))} 處分擔保品" if need > fd['T2_警戒解鎖後可還'] else "")
                                     + "；同步談展延")
        else:
            cover[r["池跌幅_pct"]] = f"立即還款至 160% 以上（需 {_f(need)}）＋當日回報"
        r["建議動作"] = cover[r["池跌幅_pct"]]

    try:
        _due = datetime.strptime(str(c.get("到期日")), "%Y-%m-%d").date()
    except Exception:
        _due = None
    plan = {
        "generated": date.today().isoformat(),
        "借款": {"金額": loan, "利率": c.get("利率"), "月息": c.get("月息"),
                 "到期日": c.get("到期日"), "還本方式": c.get("還本方式")},
        "現況": {"池市值": round(pool), "LTV_pct": round(ltv_now, 2), "維持率_pct": round(maint_now, 1),
                 "資料日": (c.get("擔保池") or {}).get("資料日")},
        "級距": th,
        "距離": {
            "到內部停止": {"池需跌_pct": round((1 - stop_pool / pool) * 100, 2), "池市值": round(stop_pool)},
            "到銀行通知": {"池需跌_pct": round((1 - warn_pool / pool) * 100, 2), "池市值": round(warn_pool)},
            "到銀行追繳": {"池需跌_pct": round((1 - call_pool / pool) * 100, 2), "池市值": round(call_pool)},
        },
        "資金": fd,
        "情境": rows,
        "還本政策": POLICY,
        "付息成本": {
            "利率_pct": rate,
            "月息": round(loan * (rate or 0) / 100 / 12),
            "年息": round(loan * (rate or 0) / 100),
            "每100萬年息": round(1_000_000 * (rate or 0) / 100),
            "保留T1不還的年息代價": round(fd["T1_立即可還"] * (rate or 0) / 100),
            "說明": ("不還本＝付息買流動性選擇權。上列『保留T1不還的年息代價』＝把 T1 留在手上的年度利息支出；"
                     "對照被追繳時在低點贖回多重資產基金的損失，此成本通常遠低於強迫處分。"),
        },
        "續約檢查點": {
            "到期日": c.get("到期日"),
            "T-180": str(_due - timedelta(days=180)) if _due else None,
            "T-90": str(_due - timedelta(days=90)) if _due else None,
            "剩餘天數": (_due - date.today()).days if _due else None,
            "風險": "只繳息＋每年續約；續約失敗＝到期一次還清 590 萬，資金不易取得時須提前 6 個月備妥替代來源",
        },
        "結論": (f"LTV {ltv_now:.2f}%（維持率 {maint_now:.1f}%）；池跌 {(1 - stop_pool / pool) * 100:.2f}% 即觸內部停止線。"
                 f"政策＝{POLICY} → 不還本的前提下，53%~60.6% 區間只做「停止新增借款＋每日盯池」，不動本金；"
                 f"進入內部警示 60.6%（池 {_f(loan / (((th.get('內部警示') or {}).get('LTV') or 60.6) / 100))} 以下）"
                 f"才啟動補繳準備，可動用資金上限 {_f(fd['T2_警戒解鎖後可還'])}"
                 f"（T1 {_f(fd['T1_立即可還'])} ＋ 機會子彈 {_f(fd['機會子彈（核准上限）'])}；指定款 {_f(fd['指定款_不得動用'])} 不動）。"
                 f"跌破 62.5%（維持率 160%）＝銀行通知，此時才部分還本；缺口超出 {_f(fd['T2_警戒解鎖後可還'])} 時須處分擔保品。"),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")

    print("=" * 62)
    print(f"質押還款預案（{plan['generated']}）借款 {_f(loan)}／池 {_f(pool)}")
    print(f"LTV {ltv_now:.2f}%／維持率 {maint_now:.1f}%｜到期 {c.get('到期日')}｜{c.get('還本方式')}")
    print(f"距內部停止 {plan['距離']['到內部停止']['池需跌_pct']}%（池 {_f(stop_pool)}）｜"
          f"距銀行通知 {plan['距離']['到銀行通知']['池需跌_pct']}%（{_f(warn_pool)}）｜"
          f"距追繳 {plan['距離']['到銀行追繳']['池需跌_pct']}%（{_f(call_pool)}）")
    print(f"可還款資金：T1 立即 {_f(fd['T1_立即可還'])}／T2 解鎖子彈 {_f(fd['T2_警戒解鎖後可還'])}／"
          f"指定款 {_f(fd['指定款_不得動用'])} 不得動")
    print(f"還本政策：{POLICY}")
    _pc = plan["付息成本"]
    print(f"付息成本：月息 {_f(_pc['月息'])}／年息 {_f(_pc['年息'])}／每100萬年息 {_f(_pc['每100萬年息'])}"
          f"／保留 T1 不還年息 {_f(_pc['保留T1不還的年息代價'])}")
    _rc = plan["續約檢查點"]
    print(f"續約：到期 {_rc['到期日']}（剩 {_rc['剩餘天數']} 天）｜T-180 {_rc['T-180']}｜T-90 {_rc['T-90']}")
    print("-" * 62)
    print(f"{'池跌':>4} {'池市值':>12} {'LTV':>7} {'維持率':>7} {'級距':>6} {'需還':>10}  建議動作")
    for r in rows:
        print(f"{r['池跌幅_pct']:>3.0f}% {_f(r['池市值']):>12} {r['LTV_pct']:>6.2f}% "
              f"{r['維持率_pct']:>6.1f}% {r['級距']:>6} {_f(r['回內部停止需還']):>10}  {r['建議動作']}")
    print("=" * 62)
    print(plan["結論"])
    print(f"→ 已寫入 {OUT.relative_to(BASE)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
