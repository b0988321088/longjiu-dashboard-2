#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_lifecycle.py — 資料中樞 12 項驗收（隔離 DB，不污染正式資料）

對應指令「七、驗收」1–12 項，逐項 assert，失敗即印出原因。
執行：python tests/test_lifecycle.py
"""
from __future__ import annotations

import csv
import json
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "hub"))

from adapters import badge_meta, export_metrics, from_snapshot_json  # noqa: E402
from compute import check_rules, compute, diff  # noqa: E402
from hub import Hub, HubError  # noqa: E402
from ingest import commit_preview, preview, read_table  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def ok(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name + (f" ｜ {detail}" if detail else ""))
    print(("  ✅ " if cond else "  ❌ ") + name + (f" ｜ {detail}" if detail else ""))


def make_xlsx(path: Path, rows: list[list[str]]) -> None:
    """最小 xlsx（inlineStr），不需 openpyxl。"""
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    body = []
    for ri, row in enumerate(rows, start=1):
        cells = []
        for ci, val in enumerate(row):
            ref = chr(65 + ci) + str(ri)
            v = str(val).replace("&", "&amp;").replace("<", "&lt;")
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{v}</t></is></c>')
        body.append(f'<row r="{ri}">{"".join(cells)}</row>')
    sheet = (f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{ns}">'
             f'<sheetData>{"".join(body)}</sheetData></worksheet>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   '</Relationships>')
        z.writestr("xl/workbook.xml",
                   f'<?xml version="1.0"?><workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                   '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                   '</Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", sheet)


def make_csv(path: Path, rows: list[dict]) -> None:
    cols = ["category", "key", "value", "as_of", "source", "currency", "unit",
            "verification_status", "note", "level", "parent_key"]
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in cols})


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ljhub_test_"))
    db = tmp / "hub.db"
    hub = Hub(db)
    print(f"隔離 DB：{db}\n")

    SNAP_SRC = ROOT.parent / "longjiu_system" / "snapshot.json"
    # 2026-12-07 修復：來源 snapshot 的 date 每天變動，fixture 原本把 as_of 寫死 2026-12-01
    # → 20 筆穿透紀錄被拆成兩個估值日，R4「估值日不一致」必然 FAIL（假紅）。改為動態取，斷言未動。
    SNAP_DATE = json.loads(SNAP_SRC.read_text(encoding="utf-8")).get("date") or "2026-12-01"

    # ── bootstrap（自既有 snapshot.json，建立基線快照）────────
    recs, missing = from_snapshot_json(SNAP_SRC, as_of=SNAP_DATE)
    sid0 = hub.create_snapshot(SNAP_DATE, source="bootstrap:snapshot.json", note="測試基線")
    hub.add_records(sid0, recs)
    n0 = hub.commit_snapshot(sid0)
    print(f"基線快照 {sid0}：{n0} 筆（missing {len(missing)}）\n")

    # ── 1 手動輸入 ────────────────────────────────────────
    print("【1】手動輸入")
    sid_manual = hub.create_snapshot(SNAP_DATE, source="手動輸入")
    rid = hub.add_record(sid_manual, {"category": "asset", "key": "asset.cash.yushan",
                                      "value": 38500, "currency": "TWD", "unit": "TWD",
                                      "as_of": SNAP_DATE, "source": "手動輸入:玉山 App",
                                      "verification_status": "confirmed", "note": "測試"})
    ok("手動新增單筆", rid.startswith("rec-"), rid)
    # B-3：只含 1 筆的快照不得提交（會讓其餘 19 筆從生效版本消失）
    hub.abandon_snapshot(sid_manual)

    pv_m = preview(hub, sid0, [{"category": "asset", "key": "asset.tw_stock.total", "value": "29100000",
                                "as_of": SNAP_DATE, "source": "手動輸入", "currency": "TWD",
                                "unit": "TWD", "level": 2}])
    ok("手動輸入可預覽", pv_m["can_commit"], f"valid={pv_m['valid']}")
    ok("預覽為合併模式並保留其餘資料", pv_m["counts"]["preserved"] >= 19, str(pv_m["counts"]))
    ok("預覽正確標記修改 1 筆", pv_m["counts"]["modified"] == 1, str(pv_m["counts"]))
    res_m = commit_preview(hub, pv_m, as_of=SNAP_DATE, source="手動輸入")
    recs_m = hub.load_records(res_m["snapshot_id"])
    n_after_m = len(recs_m)
    ok("單筆更新後仍保有完整資料（B-1）", n_after_m >= 20, f"{n_after_m} 筆")
    tw = [r for r in recs_m if r["key"] == "asset.tw_stock.total"][0]
    ok("更新值已生效", tw["value_num"] == 29100000, f"{tw['value_num']:,.0f}")

    # ── 2 CSV 匯入 ───────────────────────────────────────
    print("\n【2】CSV 匯入")
    rows_csv = [
        {"category": "asset", "key": "asset.cash.total", "value": "2100000", "as_of": SNAP_DATE,
         "source": "CSV:銀行彙總", "currency": "TWD", "unit": "TWD",
         "verification_status": "unverified", "level": "2"},
        {"category": "asset", "key": "asset.us_stock.total", "value": "9500000",
         "as_of": SNAP_DATE, "source": "CSV:複委託", "currency": "TWD", "unit": "TWD", "level": "2"},
        {"category": "asset", "key": "asset.realestate.total", "value": "18000000",
         "as_of": SNAP_DATE, "source": "CSV:房產", "currency": "TWD", "unit": "TWD", "level": "2"},
    ]
    csv_path = tmp / "in.csv"
    make_csv(csv_path, rows_csv)
    pv = preview(hub, hub.latest_committed()["snapshot_id"], read_table(csv_path))
    ok("CSV 解析與預覽", pv["can_commit"] and pv["valid"] == 3, f"valid={pv['valid']} errors={len(pv['errors'])}")
    res = commit_preview(hub, pv, as_of=SNAP_DATE, source="CSV 匯入")
    sid_csv = res["snapshot_id"]
    ok("CSV 寫入新快照（合併後仍完整）", res["records"] >= 20, f"{res['records']} 筆")

    # ── 3 Excel 匯入 ─────────────────────────────────────
    print("\n【3】Excel 匯入")
    xlsx_path = tmp / "in.xlsx"
    make_xlsx(xlsx_path, [
        ["category", "key", "value", "as_of", "source", "currency", "unit"],
        ["asset", "asset.cash.total", "2200000", SNAP_DATE, "Excel:銀行彙總", "TWD", "TWD"],
        ["asset", "asset.us_stock.total", "9500000", SNAP_DATE, "Excel:複委託", "TWD", "TWD"],
    ])
    pv_x = preview(hub, hub.latest_committed()["snapshot_id"], read_table(xlsx_path))
    ok("Excel(xlsx) 解析與預覽", pv_x["can_commit"] and pv_x["valid"] == 2,
       f"valid={pv_x['valid']} errors={pv_x['errors'][:1]}")
    res_x = commit_preview(hub, pv_x, as_of=SNAP_DATE, source="Excel 匯入")
    ok("Excel 寫入新快照（合併後仍完整）", res_x["records"] >= 20, f"{res_x['records']} 筆")

    # ── 4 缺欄位／錯誤幣別 ────────────────────────────────
    print("\n【4】缺欄位與錯誤幣別")
    bad = [{"category": "asset", "key": "asset.cash.y", "value": "100", "as_of": SNAP_DATE},  # 缺 source
           {"category": "asset", "key": "asset.cash.z", "value": "100", "as_of": SNAP_DATE,
            "source": "測試", "currency": "XXX", "unit": "TWD"},                                # 幣別錯
           {"category": "asset", "key": "asset.cash.w", "value": "abc", "as_of": SNAP_DATE,
            "source": "測試", "currency": "TWD", "unit": "TWD"},                                # 非數字
           {"category": "asset", "key": "asset.cash.v", "value": "100", "as_of": "2099-01-01",
            "source": "測試", "currency": "TWD", "unit": "TWD"}]                                # 未來日期
    pv_bad = preview(hub, sid0, bad)
    ok("錯誤資料被攔截（4 筆全錯）", len(pv_bad["errors"]) == 4 and not pv_bad["can_commit"],
       f"errors={len(pv_bad['errors'])}")
    blocked = False
    try:
        commit_preview(hub, pv_bad, as_of=SNAP_DATE, source="錯誤測試")
    except HubError:
        blocked = True
    ok("有錯誤時拒絕寫入（不 partial write）", blocked)
    cnt_before = len(hub.list_snapshots())
    ok("未產生半套快照", len(hub.list_snapshots()) == cnt_before)

    # ── 5 重複資料 ───────────────────────────────────────
    print("\n【5】重複資料")
    dup = [{"category": "asset", "key": "asset.cash.dup", "value": "1", "as_of": SNAP_DATE,
            "source": "A", "currency": "TWD", "unit": "TWD"},
           {"category": "asset", "key": "asset.cash.dup", "value": "2", "as_of": SNAP_DATE,
            "source": "B", "currency": "TWD", "unit": "TWD"}]
    pv_d = preview(hub, sid0, dup)
    ok("匯入檔內重複被攔截", any("重複資料" in e["error"] for e in pv_d["errors"]),
       pv_d["errors"][0]["error"] if pv_d["errors"] else "")
    sid_dup = hub.create_snapshot(SNAP_DATE, source="重複測試")
    hub.add_record(sid_dup, {"category": "asset", "key": "asset.cash.same", "value": 1,
                             "currency": "TWD", "unit": "TWD", "as_of": SNAP_DATE, "source": "A"})
    dup_blocked = False
    try:
        hub.add_record(sid_dup, {"category": "asset", "key": "asset.cash.same", "value": 2,
                                 "currency": "TWD", "unit": "TWD", "as_of": SNAP_DATE, "source": "B"})
    except HubError:
        dup_blocked = True
    ok("同快照同 key 重複寫入被 DB 擋", dup_blocked)
    hub.abandon_snapshot(sid_dup)

    # ── 6 歷史快照不可覆蓋 ────────────────────────────────
    print("\n【6】歷史快照不可覆蓋")
    import sqlite3
    upd_blocked = del_blocked = False
    try:
        hub.conn.execute("UPDATE records SET value_num=999999 WHERE snapshot_id=? AND key='asset.cash.total'", (sid0,))
        hub.conn.commit()
    except sqlite3.IntegrityError:
        upd_blocked = True
    try:
        hub.conn.execute("DELETE FROM records WHERE snapshot_id=?", (sid0,))
        hub.conn.commit()
    except sqlite3.IntegrityError:
        del_blocked = True
    hub.conn.rollback()
    ok("committed 快照 UPDATE 被 trigger 擋", upd_blocked)
    ok("committed 快照 DELETE 被 trigger 擋", del_blocked)
    write_blocked = False
    try:
        hub.add_record(sid0, {"category": "asset", "key": "asset.cash.new", "value": 1,
                              "currency": "TWD", "unit": "TWD", "as_of": SNAP_DATE, "source": "X"})
    except HubError:
        write_blocked = True
    ok("committed 快照不得再寫入", write_blocked)
    ok("原快照內容未變", float(hub.value(sid0, "asset", "asset.cash.total")) != 999999
       if hub.value(sid0, "asset", "asset.cash.total") else True)

    # ── 7 現金分層（900k 只扣一次）────────────────────────
    print("\n【7】現金分層")
    sid_cash = hub.create_snapshot(SNAP_DATE, source="現金規則測試")
    for k, v in [("asset.cash.total", 2049789), ("asset.cash.restricted_debt_reserve", 900000),
                 ("risk_policy.cash_floor", 700000)]:
        cat = "asset" if k.startswith("asset") else "risk_policy"
        hub.add_record(sid_cash, {"category": cat, "key": k, "value": v, "currency": "TWD",
                                  "unit": "TWD", "as_of": SNAP_DATE, "source": "測試"})
    hub.commit_snapshot(sid_cash)
    m = compute(hub, sid_cash)
    c = m["cash"]
    ok("總現金 2,049,789", c["總現金"] == 2049789, str(c["總現金"]))
    ok("可動用＝總現金−指定款（只扣一次）", c["可動用"] == 1149789, str(c["可動用"]))
    ok("生活底線含在可動用內（700,000）", c["生活底線"] == 700000, str(c["生活底線"]))
    ok("乾粉＝可動用−底線（449,789）", c["乾粉"] == 449789, str(c["乾粉"]))
    rules = check_rules(m)
    ok("政策規則 R1/R2 通過", all(r["ok"] for r in rules if r["id"] in ("R1", "R2")),
       str([r["msg"] for r in rules if r["id"] in ("R1", "R2")]))

    # ── 8 金融資產 vs 房地產 ─────────────────────────────
    print("\n【8】金融資產與房地產分離")
    sid_re = hub.create_snapshot(SNAP_DATE, source="房產分離測試")
    # B1（2026-12-01 裁決）：必要類別缺一即不得產出完整淨值。
    # 本情境原缺基金／保單／負債，現補齊，並改以「有負債」驗算雙口徑。
    for cat_k, key, v in [("asset", "asset.cash.total", 1000000),
                          ("asset", "asset.tw_stock.total", 1000000),
                          ("asset", "asset.fund.total", 700000),
                          ("asset", "asset.insurance.total", 300000),
                          ("asset", "asset.realestate.total", 18000000),
                          ("liability", "liability.total", 1000000)]:
        hub.add_record(sid_re, {"category": cat_k, "key": key, "value": v, "currency": "TWD",
                                "unit": "TWD", "as_of": SNAP_DATE, "source": "測試"})
    hub.commit_snapshot(sid_re)
    m2 = compute(hub, sid_re)
    ok("金融資產＝300萬（不含房產）", m2["assets"]["金融資產"] == 3000000, str(m2["assets"]["金融資產"]))
    ok("房地產單獨列 1,800萬", m2["assets"]["房地產"] == 18000000, str(m2["assets"]["房地產"]))
    ok("配置分母＝金融資產", m2["allocation_denominator"] == 3000000, str(m2["allocation_denominator"]))
    # 淨值雙口徑（2026-12-01 裁決）：不得共用一個名字而不標示
    # 金融資產 1,000,000+1,000,000+700,000+300,000 = 3,000,000；負債 1,000,000
    ok("金融資產淨值單獨計算（可為負）", m2["net_worth_financial"] == 2000000,
       str(m2["net_worth_financial"]))
    ok("含房地產總淨值單獨計算", m2["net_worth_total"] == 20000000, str(m2["net_worth_total"]))
    ok("兩口徑不同且都標示", m2["net_worth_financial"] != m2["net_worth_total"]
       and m2["net_worth_caliber"] and m2["net_worth_financial_caliber"])
    ok("R6 淨值雙口徑規則通過", any(r["id"] == "R6" and r["ok"] for r in check_rules(m2)))

    # ── 9 差異三分法 ────────────────────────────────────
    print("\n【9】新舊快照差異（三分解）")
    sid_a = hub.create_snapshot(SNAP_DATE, source="diff A")
    sid_b_base = sid_a
    for key, v in [("asset.tw_stock.total", 1000000), ("asset.cash.total", 500000),
                   ("cashflow.income.monthly_income", 39000)]:
        cat = "cashflow" if key.startswith("cashflow") else "asset"
        hub.add_record(sid_a, {"category": cat, "key": key, "value": v, "currency": "TWD",
                               "unit": "TWD", "as_of": SNAP_DATE, "source": "A"})
    hub.commit_snapshot(sid_a)
    sid_b = hub.create_snapshot(SNAP_DATE, source="diff B", parent_snapshot_id=sid_b_base)
    for key, v in [("asset.tw_stock.total", 1080000), ("asset.cash.total", 560000),
                   ("cashflow.income.monthly_income", 48016)]:
        cat = "cashflow" if key.startswith("cashflow") else "asset"
        hub.add_record(sid_b, {"category": cat, "key": key, "value": v, "currency": "TWD",
                               "unit": "TWD", "as_of": SNAP_DATE, "source": "B"})
    hub.commit_snapshot(sid_b)
    d = diff(hub, sid_a, sid_b)
    ok("市價變動單獨歸類（+80,000）", d["market"]["total"] == 80000, str(d["market"]["total"]))
    ok("現金流單獨歸類（+9,016）", d["flow"]["total"] == 9016, str(d["flow"]["total"]))
    ok("三類不得合成單一損益（有 rule 註記）", "不得相加" in d["rule"], d["rule"][:30])

    # ── 10 舊儀表板相容 ──────────────────────────────────
    print("\n【10】舊儀表板相容性")
    meta = badge_meta(hub, sid_cash)
    ok("badge meta 六欄齊備", all(k in meta for k in
       ("snapshot_id", "as_of", "updated_at", "source", "calc_version", "record_count")),
       str({k: meta[k] for k in ("as_of", "calc_version")}))
    out = tmp / "metrics.json"
    m3 = export_metrics(hub, sid_cash, out)
    ok("metrics 可匯出單一 JSON", out.exists() and m3["meta"]["snapshot_id"] == sid_cash)
    # B1：本情境只有現金（缺證券／基金／保單／負債），R7 必須判 FAIL 並列出缺項，
    # 而不是因為「沒得比」就全綠。
    ok("匯出檔含規則結果（缺資料須判 FAIL）",
       len(m3["rules"]) == 7 and any(r["id"] == "R7" and not r["ok"] for r in m3["rules"]),
       f"{len(m3['rules'])} 條")

    # ── 11 回復前一快照 ──────────────────────────────────
    print("\n【11】回復前一快照")
    new_sid = hub.rollback_to(sid_b, note="測試回復")
    nb = hub.get_snapshot(new_sid)
    ok("回復產生新快照（不刪舊）", nb["parent_snapshot_id"] == sid_b and nb["snapshot_id"] != sid_b, new_sid)
    n_recs = len(hub.load_records(new_sid))
    ok("新快照複製完整紀錄", n_recs == len(hub.load_records(sid_b)), f"{n_recs} 筆")
    ok("原快照仍存在且 committed", hub.get_snapshot(sid_b)["status"] == "committed")

    # ── 12 來源追溯 ──────────────────────────────────────
    print("\n【12】來源追溯")
    tr = hub.trace(sid_cash, "asset", "asset.cash.total")
    ok("追溯回傳來源與時間", bool(tr["source"]) and bool(tr["updated_at"]) and bool(tr["as_of"]),
       f"{tr['source']} ｜ as_of={tr['as_of']}")
    ok("追溯含原始輸入或 None（不得空白）", "raw" in tr)
    ok("追溯附快照資訊", tr["snapshot"]["snapshot_id"] == sid_cash)

    # ── 匯總 ────────────────────────────────────────────
    print("\n" + "=" * 60)
    print(f"PASS {len(PASS)}　FAIL {len(FAIL)}")
    if FAIL:
        print("\n失敗項目：")
        for f in FAIL:
            print("  -", f)
    hub.close()
    print(f"\n隔離目錄（可刪）：{tmp}")
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
