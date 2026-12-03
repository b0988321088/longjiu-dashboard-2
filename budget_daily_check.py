#!/usr/bin/env python3
"""budget_daily_check.py - 每週信用卡預算管家（口徑 v2，2026-12-03）

資料來源（全部走 mb_source 匯入契約，禁自建搜尋路徑）：
1. Moneybook 帳單 CSV   → 各卡最近一期「有效帳單」（金額 > 0）
2. Moneybook 帳戶 CSV   → 當期未繳餘額、帳戶水位（全額自動扣繳的現金來源）
3. Moneybook 明細 CSV   → 該期一次性支出（醫療/旅遊/稅費/保費/學費）穿透
4. snapshot.credit_card_budget → 逐卡月預算（合計必須等於 snapshot.cc_monthly_avg_4cards）

口徑 v2 修正的三個真實缺陷（2026-12-03）：
① 逐卡月預算原本是 7/17 建檔時寫死的四個數字（永豐 6,135／富邦 4,203／台新 6,763），
   與同報表引用的帳本基準 38,000 自相矛盾（卡片合計只有 27,670）→ 永豐、富邦每月必觸 P1。
   改為 snapshot 單一來源，缺鍵或合計不等於 38,000 一律 fail-closed（不產出報告）。
② 負數帳單（退款／沖銷）曾被 `abs()` 當成帳單金額 → 玉山顯示「帳單 3,085 < 未繳 9,726」
   這種不可能的組合。改為負數只記錄退款、不當帳單；該卡無 60 天內有效帳單時，
   改取當期未繳並在報告標明來源。
③ 一次性支出（例：2026-11 永豐醫療 15,946，占該期帳單 86%）拿來比「生活月預算」必然爆表。
   改為先扣除一次性再做超支判定，一次性另列提醒、不列 P1。
"""

from pathlib import Path
from logging_config import get_logger
logger = get_logger("budget_daily_check")
import json
import mb_source  # 2026-10-08 ②-budget：MB 匯入契約（單一來源；禁自建搜尋路徑）

BASE = Path(__file__).resolve().parent
REPORT = BASE / "BUDGET_WEEKLY_REPORT.md"
SNAPSHOT = BASE / "snapshot.json"

CARDS = ["玉山", "台新", "永豐", "台北富邦"]

_CC_MAP = {"玉山銀行": "玉山", "台新銀行": "台新", "永豐銀行": "永豐", "台北富邦": "台北富邦"}

# 一次性支出分類（不計入生活月預算判定；來源＝MB 明細「分類」欄）
ONE_OFF_CATS = ("醫療", "旅遊", "稅費", "保費", "學費")
ONE_OFF_WINDOW_DAYS = 45      # 帳單期別回推 45 天視為該期消費窗
BILL_STALE_DAYS = 60          # 超過 60 天無有效帳單 → 改取當期未繳
SAFETY_LINE = 40000           # 玉山/富邦生活帳戶安全線


class BudgetCaliberError(Exception):
    """月預算口徑不成立（缺鍵／合計不符）→ fail-closed，不得用舊值頂替。"""


def _load(kind):
    """走 mb_source 匯入契約（單一來源；消費端不自建搜尋路徑）。

    2026-10-08 SEC-P0／②-budget：原版自掃 4 個目錄且只認 *.csv → 使用者上傳的 ZIP 看不到，
    永遠讀到舊匯出（實測停留 9/02）。契約失敗一律回 (None, 原因)，**不得**退回舊檔。
    """
    try:
        d = mb_source.load(kind)
    except mb_source.MBSourceError as e:
        return None, str(e)
    if d is None:
        return None, f"找不到含「{kind}」的 Moneybook 匯出（ZIP 或 CSV）"
    return d, None


def _safe_float(v):
    try:
        return float(str(v).replace(",", "") or 0)
    except (TypeError, ValueError):
        return 0.0


def _due(s):
    """'2026/11/30' → date（解析失敗回 None）。"""
    import datetime as _dt
    try:
        y, m, d = [int(x) for x in str(s).strip().replace("-", "/").split("/")]
        return _dt.date(y, m, d)
    except Exception:
        return None


def load_card_budget():
    """逐卡月預算：snapshot 單一來源。缺鍵／合計不符帳本基準 → raise（fail-closed）。"""
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    raw = snap.get("credit_card_budget")
    if not isinstance(raw, dict):
        raise BudgetCaliberError("snapshot.credit_card_budget 缺漏（禁寫死退路）")
    per = {}
    for card in CARDS:
        if card not in raw:
            raise BudgetCaliberError(f"snapshot.credit_card_budget 缺 '{card}'")
        per[card] = int(raw[card])
    anchor = int(snap.get("cc_monthly_avg_4cards") or 0)
    if not anchor:
        raise BudgetCaliberError("snapshot.cc_monthly_avg_4cards 缺漏")
    if sum(per.values()) != anchor:
        raise BudgetCaliberError(
            "逐卡預算合計 {:,} ≠ 帳本基準 cc_monthly_avg_4cards {:,}".format(
                sum(per.values()), anchor))
    return per, anchor, str(raw.get("_caliber") or "")


def parse_moneybook_bill():
    """各卡最近一期有效帳單。回傳 (stmts, meta)。

    語義分離（②-budget C）：export_date＝檔案匯出日（新鮮度）；due＝帳單期別（事件時間）。

    2026-11-26 修：舊版 `if amt <= 0: continue` 會跳過退款期，玉山因此退回 9/22 舊帳單 25,906。
    2026-12-03 再修：改 `abs()` 也是錯的（退款被當成帳單）→ 負數只記退款、不取絕對值。
    """
    d, err = _load("帳單")
    if d is None:
        print("⚠️ 帳單來源問題：{}".format(err))
        return None, {"error": err, "export_date": None, "statement_due": None}
    bills = {}     # card -> (date, amount, due_str)
    refunds = {}   # card -> (date, amount, due_str)
    today = __import__("datetime").date.today()
    for row in d["rows"]:
        bank = row.get("金融機構", "")
        if bank not in _CC_MAP or row.get("帳單類型", "") != "信用卡":
            continue
        card = _CC_MAP[bank]
        due_str = str(row.get("繳費截止日", "") or "").strip()
        dt = _due(due_str)
        amt = _safe_float(row.get("帳單金額", 0))
        if dt is None or amt == 0:
            continue
        if amt > 0:
            if card not in bills or dt > bills[card][0]:
                bills[card] = (dt, int(round(amt)), due_str)
        elif card not in refunds or dt > refunds[card][0]:
            refunds[card] = (dt, int(round(-amt)), due_str)

    stmts = {}
    for card in CARDS:
        b = bills.get(card)
        r = refunds.get(card)
        note = ""
        if r and (b is None or r[0] > b[0]):
            note = "帳單 CSV {} 為退款/沖銷 {:,}".format(r[2], r[1])
        if b and (today - b[0]).days <= BILL_STALE_DAYS:
            stmts[card] = {"amount": b[1], "due": b[2], "kind": "bill",
                           "from_unpaid": False, "note": note}
        else:
            stmts[card] = {"amount": None, "due": None, "kind": "none",
                           "from_unpaid": True,
                           "note": (note + "；" if note else "") +
                                   "無 {} 天內有效帳單 → 取當期未繳".format(BILL_STALE_DAYS)}
    return stmts, {"export_date": d["export_date"], "origin": d["origin"],
                   "container": d["container"], "member": d.get("member"),
                   "statement_due": mb_source.latest_statement_due(d["rows"]), "error": None}


def parse_moneybook_account():
    """信用卡未繳餘額（當期循環）與帳戶水位。"""
    d, err = _load("帳戶")
    if d is None:
        print("⚠️ 帳戶來源問題：{}".format(err))
        return None, {"date": None, "export_date": None, "error": err}
    owed = {card: 0 for card in CARDS}
    other = 0
    cash = {}
    banks = {}
    for row in d["rows"]:
        if row.get("幣別", "TWD") != "TWD":
            continue
        inst = row.get("機構名稱", "")
        name = row.get("帳戶名稱", "") or ""
        amt = _safe_float(row.get("帳戶金額", 0))
        if "卡" in name:
            card = _CC_MAP.get(inst)
            if amt < 0:
                if card:
                    owed[card] += int(-amt)
                else:
                    other += int(-amt)
            continue
        if "貸款" in name or "房貸" in name:
            continue
        if inst in ("玉山銀行", "台北富邦", "台新銀行", "永豐銀行") and amt > 0:
            cash[inst] = cash.get(inst, 0) + amt
        if "活" in name and amt > 0:
            banks[inst] = banks.get(inst, 0) + amt
    return owed, {"date": d["export_date"], "export_date": d["export_date"],
                  "origin": d["origin"], "container": d["container"],
                  "cash": cash, "banks": banks, "other": other, "error": None}


def parse_one_off(stmts):
    """該期一次性支出（明細穿透）。回傳 (dict, meta)。

    窗口＝帳單期別回推 ONE_OFF_WINDOW_DAYS 天（無有效帳單者以今日回推）。明細未覆蓋→標未判定，
    此時**不扣減**（寧可照原帳單判定，不可默默放寬）。
    """
    import datetime as _dt
    d, err = _load("明細")
    if d is None:
        return {}, {"error": err, "export_date": None}
    today = _dt.date.today()
    out = {}
    for card, bank in ((c, b) for b, c in _CC_MAP.items()):
        st = stmts.get(card) or {}
        end = _due(st.get("due")) if st.get("due") else today
        end = end or today
        start = end - _dt.timedelta(days=ONE_OFF_WINDOW_DAYS)
        total = 0
        cats = {}
        hit_days = 0
        for row in d["rows"]:
            if row.get("機構名稱") != bank or "卡" not in (row.get("帳戶名稱") or ""):
                continue
            dt = _due(row.get("消費日"))
            if dt is None or not (start <= dt <= end):
                continue
            hit_days += 1
            cat = (row.get("分類") or "").strip()
            amt = _safe_float(row.get("金額", 0))
            if cat in ONE_OFF_CATS and amt < 0:
                total += int(round(-amt))
                cats[cat] = cats.get(cat, 0) + int(round(-amt))
        out[card] = {"amount": total, "cats": cats,
                     "covered": hit_days > 0, "window": (start.isoformat(), end.isoformat())}
    return out, {"export_date": d["export_date"], "origin": d["origin"],
                 "container": d["container"], "member": d.get("member"), "error": None}


def _pct(actual, budget):
    return (actual / budget - 1) * 100 if budget else 0.0


def _level(pct):
    if pct >= 20:
        return "🚨 P1"
    if pct >= 10:
        return "⚠️ P2"
    return "✅"


def _age(d):
    import datetime as _dt
    if not d:
        return -1
    try:
        y, m, dd = [int(x) for x in d.split("-")]
        return (_dt.date.today() - _dt.date(y, m, dd)).days
    except Exception:
        return -1


def calculate_budget_status(budget, anchor, caliber, stmts, bill_meta, cycle, acct, one_off, one_meta):
    total_budget = sum(budget.values())
    now_str = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M")

    rows = {}
    for card in CARDS:
        st = stmts.get(card) or {}
        cur = cycle.get(card, 0) if cycle else 0
        stmt = st.get("amount")
        if stmt is None:                      # 無有效帳單 → 退當期未繳（來源已標示）
            stmt = cur
        oo = one_off.get(card) or {}
        oo_amt = int(oo.get("amount") or 0) if oo.get("covered", True) else 0
        oo_amt = min(oo_amt, stmt)
        living = max(stmt - oo_amt, 0)
        pct = _pct(living, budget[card])
        rows[card] = {"budget": budget[card], "stmt": stmt, "due": st.get("due"),
                      "src": "bill" if st.get("kind") == "bill" else "unpaid",
                      "one_off": oo_amt, "one_off_cats": oo.get("cats") or {},
                      "one_off_covered": oo.get("covered", True),
                      "living": living, "pct": pct, "level": _level(pct),
                      "cur": cur, "note": st.get("note") or ""}

    total_stmt = sum(r["stmt"] for r in rows.values())
    total_oo = sum(r["one_off"] for r in rows.values())
    total_living = sum(r["living"] for r in rows.values())
    total_cycle = sum(cycle.values()) if cycle else 0

    lines = []
    lines.append("# 每週預算報告")
    lines.append("")
    lines.append("生成時間：{}".format(now_str))
    lines.append("")
    lines.append("## 信用卡明細")
    lines.append("")
    lines.append("| 信用卡 | 月預算 | 帳單(期別) | 一次性 | 生活型 | 生活型vs預算 | 當期未繳 | 警示 |")
    lines.append("|--------|------:|-----------:|-------:|-------:|-------------:|---------:|------|")
    for card in CARDS:
        r = rows[card]
        label = ("{:,}（{}）".format(r["stmt"], r["due"]) if r["src"] == "bill"
                 else "{:,}（未繳·代）".format(r["stmt"]))
        lines.append("| {} | {:,} | {} | {:,} | {:,} | {:+.1f}% | {:,} | {} |".format(
            card, r["budget"], label, r["one_off"], r["living"], r["pct"], r["cur"], r["level"]))
    lines.append("| **四卡合計** | **{:,}** | **{:,}** | **{:,}** | **{:,}** | **{:+.1f}%** | **{:,}** | — |".format(
        total_budget, total_stmt, total_oo, total_living, _pct(total_living, total_budget), total_cycle))
    lines.append("")
    lines.append("> 口徑：**生活型＝該期帳單 − 一次性支出**（醫療/旅遊/稅費/保費/學費），"
                 "超支判定只看生活型；一次性另列提醒。")
    lines.append("> 預算：逐卡月預算來自 snapshot.credit_card_budget，四卡合計強制等於帳本基準 **{:,}**。"
                 "各卡帳單期別不同（見「期別」），合計僅供參考，不作超支判定。".format(anchor))
    if caliber:
        lines.append("> 校正依據：{}".format(caliber))
    for card in CARDS:
        if rows[card]["src"] == "unpaid" and rows[card]["note"]:
            lines.append("> {}：{}".format(card, rows[card]["note"]))
    lines.append("")

    lines.append("## 異常警示")
    lines.append("")
    alerts = []
    for card in CARDS:
        r = rows[card]
        if r["pct"] >= 20:
            alerts.append("- 🚨 **P1** {} 生活型帳單 {:,} 超預算 {:.1f}%（預算 {:,}；已扣除一次性 {:,}；當期未繳 {:,}）".format(
                card, r["living"], r["pct"], r["budget"], r["one_off"], r["cur"]))
        elif r["pct"] >= 10:
            alerts.append("- ⚠️ **P2** {} 生活型帳單 {:,} 高於預算 {:.1f}%（預算 {:,}；當期未繳 {:,}）".format(
                card, r["living"], r["pct"], r["budget"], r["cur"]))
    tot_pct = _pct(total_living, total_budget)
    if tot_pct >= 20:
        alerts.append("- 🚨 **P1** 四卡生活型合計 {:,} 超預算 {:+.1f}%；當期未繳（將全額扣繳）{:,}".format(
            total_living, tot_pct, total_cycle))
    elif tot_pct >= 10:
        alerts.append("- ⚠️ **P2** 四卡生活型合計 {:,} 高於預算 {:+.1f}%".format(total_living, tot_pct))

    notes = []
    for card in CARDS:
        r = rows[card]
        if r["one_off"] > 0:
            cats = "、".join("{} {:,}".format(k, v) for k, v in sorted(r["one_off_cats"].items(), key=lambda x: -x[1]))
            notes.append("- 💡 一次性支出 {} {:,}（{}）→ 不計入超支判定；該期帳單 {:,} 的 {:.0f}%".format(
                card, r["one_off"], cats, r["stmt"], r["one_off"] / r["stmt"] * 100 if r["stmt"] else 0))
        elif not r["one_off_covered"]:
            notes.append("- ⚠️ 資料品質：{} 該期明細未覆蓋，一次性支出未判定（未扣減）".format(card))
    alerts.extend(notes)

    if bill_meta.get("export_date") and _age(bill_meta["export_date"]) > 14:
        alerts.append("- 🚨 **P1（資料品質）** 帳單匯出檔資料日 {}（{} 天前）逾 14 天未更新；"
                      "請確認 Moneybook ZIP 是否已上傳（契約：ZIP 為 canonical 來源）".format(
                          bill_meta["export_date"], _age(bill_meta["export_date"])))
    elif not bill_meta.get("export_date"):
        alerts.append("- 🚨 **P1（資料品質）** 帳單資料來源失效：{}".format(
            bill_meta.get("error") or "無來源（不得靜默退回舊檔）"))

    if not alerts:
        lines.append("- ✅ 四卡生活型支出均在月預算內（合計 {:,}／預算 {:,}）".format(total_living, total_budget))
    else:
        if not any(a.startswith("- 🚨") or a.startswith("- ⚠️ **P") for a in alerts):
            lines.append("- ✅ 四卡生活型支出均在月預算內（合計 {:,}／預算 {:,}）".format(total_living, total_budget))
        lines.extend(alerts)
    lines.append("")

    lines.append("## 現金流影響")
    lines.append("")
    other = acct.get("other", 0)
    lines.append("- 四卡當期未繳（每月全額自動扣繳，無循環利息）：{:,} TWD".format(total_cycle))
    if other:
        lines.append("- 其他卡（國泰 CUBE 等）當期未繳：{:,} TWD；**全部卡費合計 {:,} TWD**".format(
            other, total_cycle + other))
    lines.append("- 四卡月預算：{:,} TWD".format(total_budget))
    if total_oo:
        lines.append("- 本期一次性支出合計：{:,} TWD（已實際發生，計入現金流但不列入超支判定）".format(total_oo))
    lines.append("- 相對帳本基準衝擊（未繳合計 − 月預算）：{:+,} TWD".format(total_cycle - total_budget))
    cash = acct.get("cash", {})
    if cash:
        lines.append("- 帳戶水位（{}）：{}".format(
            acct.get("date", "?"), "、".join("{} {:,}".format(k, int(v)) for k, v in sorted(cash.items()))))
        for bank in ("玉山銀行", "台北富邦"):
            bal = cash.get(bank)
            card = _CC_MAP[bank]
            if bal is None:
                continue
            after = int(bal - (cycle.get(card, 0) if cycle else 0))
            flag = "🔴 扣卡費後跌破安全線" if after < SAFETY_LINE else "🟢 安全"
            lines.append("- {} 扣抵 {} 卡費 {:,} 後餘 {:+,}（安全線 {:,}）→ {}".format(
                bank, card, cycle.get(card, 0) if cycle else 0, after, SAFETY_LINE, flag))
    lines.append("")

    lines.append("## 資料來源")
    lines.append("")
    lines.append("- " + mb_source.describe("帳單", bill_meta))
    lines.append("- " + mb_source.describe("帳戶", acct))
    lines.append("- " + mb_source.describe("明細", one_meta))
    lines.append("- 帳單期別（最新繳費截止日）：{}".format(bill_meta.get("statement_due") or "—"))
    lines.append("- 月預算：snapshot.credit_card_budget（四卡合計 {:,} ＝ cc_monthly_avg_4cards）".format(total_budget))
    lines.append("- 語義分離：**匯出日＝資料新鮮度**；**期別＝帳單事件時間**（兩者不同，不得混用）")
    lines.append("- 執行腳本：budget_daily_check.py 口徑 v2（來源走 MB 匯入契約 mb_source.py）")
    lines.append("")

    report = "\n".join(lines)
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write(report)
    return report


def main():
    try:
        budget, anchor, caliber = load_card_budget()
    except BudgetCaliberError as e:
        print("🚨 月預算口徑失敗（fail-closed，不產出報告）：{}".format(e))
        raise SystemExit(2)
    stmts, bill_meta = parse_moneybook_bill()
    cycle, acct = parse_moneybook_account()
    if stmts is None:
        stmts = {card: {"amount": None, "due": None, "kind": "none", "from_unpaid": True,
                        "note": "帳單來源失效，取當期未繳"} for card in CARDS}
    if cycle is None:
        cycle = {card: 0 for card in CARDS}
    one_off, one_meta = parse_one_off(stmts)
    report = calculate_budget_status(budget, anchor, caliber, stmts, bill_meta or {},
                                     cycle, acct or {}, one_off, one_meta)
    print(report)
    print("Report written to {}".format(REPORT))


if __name__ == "__main__":
    main()
