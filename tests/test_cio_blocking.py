#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_cio_blocking.py — 逐項重現 CIO 2026-12-01 的 8 個 blocking 攻擊

這不是「再跑一次 happy path」，而是把審查者實際用來打穿系統的指令重寫成斷言。
每個案例都標明對應的 blocking 編號與攻擊意圖；失敗即代表該 blocking 復發。

執行：python tests/test_cio_blocking.py
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hub"))

from hub import Hub, HubError, validate_record          # noqa: E402
from compute import aggregate, cash_amount_ex, check_rules, compute  # noqa: E402
from ingest import normalize_rows, read_csv            # noqa: E402

PASS, FAIL = 0, 0


def ok(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}" + (f" ｜ {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  ❌ {name}" + (f" ｜ {detail}" if detail else ""))


def tmp_hub() -> tuple[Hub, str]:
    d = tempfile.mkdtemp()
    return Hub(os.path.join(d, "t.db")), d


def rec(key, value, sid, category="asset", **kw):
    r = {"category": category, "key": key, "value": value, "currency": "TWD",
         "unit": "TWD", "as_of": "2026-12-01", "source": "cio-test"}
    r.update(kw)
    return r


# ══════════════════════════════════════════════════════════
# B1：缺資料不得當 0
# ══════════════════════════════════════════════════════════
print("\n【B1】缺資料不得當 0（原攻擊：只有現金＋基金、缺負債 → 假正淨值 14,255,774）")
h, _ = tmp_hub()
sid = h.create_snapshot("2026-12-01", source="b1")
h.add_records(sid, [rec("asset.cash.total", 2049789, sid),
                    rec("asset.cash.restricted_2026", 900000, sid),
                    rec("asset.fund.total", 12205985, sid)])
h.commit_snapshot(sid)
m = compute(h, sid)
ok("缺負債 → 負債為 None（不是 0）", m["liabilities"] is None, str(m["liabilities"]))
ok("缺負債 → 金融資產淨值 None（不是 14,255,774）", m["net_worth_financial"] is None,
   str(m["net_worth_financial"]))
ok("缺負債 → 含房地產淨值 None", m["net_worth_total"] is None, str(m["net_worth_total"]))
ok("computable = False", m["computable"] is False, str(m["computable"]))
ok("blockers 明列缺項", any("負債" in b for b in m["blockers"]), str(m["blockers"])[:70])
rules = {r["id"]: r for r in check_rules(m)}
ok("R7 判 FAIL（不得因無法比較而亮綠）", rules["R7"]["state"] == "FAIL", rules["R7"]["msg"][:40])
ok("R6 判 NOT_VERIFIED", rules["R6"]["state"] == "NOT_VERIFIED", rules["R6"]["state"])
ok("缺負債時不得出現任何非 None 淨值",
   all(m[k] is None for k in ("net_worth", "net_worth_financial", "net_worth_total")))
h.close()

print("【B1-b】缺現金 → 總現金 None（原：cash_amount([]) 回 0）")
h, _ = tmp_hub()
sid = h.create_snapshot("2026-12-01", source="b1b")
h.add_records(sid, [rec("asset.fund.total", 1000000, sid)])
h.commit_snapshot(sid)
m = compute(h, sid)
ok("無現金紀錄 → 總現金 None", m["cash"]["總現金"] is None, str(m["cash"]["總現金"]))
ok("無現金紀錄 → 可動用 None", m["cash"]["可動用"] is None, str(m["cash"]["可動用"]))
ok("無現金紀錄 → 乾粉 None（原 -1,600,000）", m["cash"]["乾粉"] is None, str(m["cash"]["乾粉"]))
h.close()

print("【B1-c】缺指定用途款 → 可動用 None（不得以 900,000 預設代入）")
h, _ = tmp_hub()
sid = h.create_snapshot("2026-12-01", source="b1c")
h.add_records(sid, [rec("asset.cash.total", 2000000, sid)])
h.commit_snapshot(sid)
m = compute(h, sid)
ok("缺 restricted → 指定用途款 None", m["cash"]["指定用途款"] is None)
ok("缺 restricted → 可動用 None", m["cash"]["可動用"] is None)
ok("R1 判 NOT_VERIFIED", {r["id"]: r for r in check_rules(m)}["R1"]["state"] == "NOT_VERIFIED")
h.close()

# ══════════════════════════════════════════════════════════
# B2：NaN／Infinity／非有限數值
# ══════════════════════════════════════════════════════════
print("\n【B2】NaN／Infinity 不得入庫（原：NaN 存成 NULL 被丟棄、inf 讓 round() 崩潰）")
for label, val in [("NaN", float("nan")), ("Infinity", float("inf")), ("-Infinity", float("-inf"))]:
    try:
        validate_record(rec("asset.cash.total", val, "s"), "s")
        ok(f"{label} 應被拒絕", False, "未擋")
    except HubError as e:
        ok(f"{label} 被拒絕", True, str(e)[:44])

h, _ = tmp_hub()
sid = h.create_snapshot("2026-12-01", source="b2")
try:
    h.add_records(sid, [rec("asset.cash.total", float("nan"), sid)])
    ok("NaN 不得寫入 DB", False, "寫入成功")
except HubError:
    ok("NaN 不得寫入 DB", True)
    ok("NaN 失敗後紀錄數為 0（不靜默丟棄單筆）", len(h.load_records(sid)) == 0)
h.close()

# ══════════════════════════════════════════════════════════
# B3：巢狀小計重複計算
# ══════════════════════════════════════════════════════════
print("\n【B3】巢狀小計不得重複加總（原：現金 150,000→300,000、負債翻倍）")
h, _ = tmp_hub()
sid = h.create_snapshot("2026-12-01", source="b3")
h.add_records(sid, [rec("asset.cash.banks_subtotal", 150000, sid),
                    rec("asset.cash.yushan", 50000, sid),
                    rec("asset.cash.cathay", 100000, sid)])
v, why = cash_amount_ex(h.load_records(sid))
ok("小計＋明細但缺 level → 拒絕計算（不得 300,000）", v is None, f"{v}｜{why[:40]}")

sid2 = h.create_snapshot("2026-12-01", source="b3-2")
h.add_records(sid2, [rec("asset.cash.total", 150000, sid2, level=2),
                     rec("asset.cash.yushan", 50000, sid2, level=0, parent_key="asset.cash.total"),
                     rec("asset.cash.cathay", 100000, sid2, level=0, parent_key="asset.cash.total")])
v2, _ = cash_amount_ex(h.load_records(sid2))
ok("明確 level=2 總計 → 150,000（不重複）", v2 == 150000, str(v2))

sid3 = h.create_snapshot("2026-12-01", source="b3-3")
h.add_records(sid3, [
    rec("liability.mortgage.total", 13120575, sid3, category="liability", level=2),
    rec("liability.mortgage.yongfeng", 13120575, sid3, category="liability", level=0,
        parent_key="liability.mortgage.total"),
    rec("liability.pledge.loan", 5900000, sid3, category="liability", level=0)])
v3, _ = aggregate(h.load_records(sid3), "liability.", "liability.total")
ok("負債多子樹 → 19,020,575（原 32,141,150）", v3 == 19020575, str(v3))

sid4 = h.create_snapshot("2026-12-01", source="b3-4")
h.add_records(sid4, [rec("asset.cash.total", 999999, sid4, level=2),
                     rec("asset.cash.yushan", 50000, sid4, level=0, parent_key="asset.cash.total")])
v4, why4 = cash_amount_ex(h.load_records(sid4))
ok("總計與子項對不上帳 → 拒絕計算", v4 is None, f"{v4}｜{why4[:40]}")
h.close()

# ══════════════════════════════════════════════════════════
# B4：committed 快照不可變
# ══════════════════════════════════════════════════════════
print("\n【B4】committed 快照不可變（原：INSERT／DELETE snapshot／改 as_of／DROP TRIGGER 都可繞過）")
h, d = tmp_hub()
sid = h.create_snapshot("2026-12-01", source="b4")
h.add_records(sid, [rec("asset.cash.total", 1000000, sid)])
h.commit_snapshot(sid)
dbpath = str(h.path)
ok("foreign_keys 實際開啟", h.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1)
# 動態驗證（不寫死數字）：名稱逐一比對、不得缺少、不得重複，且每支定義含正確防護條件。
# 目的：日後新增／改版 trigger 時不會再因寫死數字造成假失敗，也不會讓「少一支」被算成通過。
EXPECTED_TRIGGERS = {
    "trg_rec_no_update":         ("records",   "UPDATE", "committed snapshot is immutable"),
    "trg_rec_no_delete":         ("records",   "DELETE", "committed snapshot is immutable"),
    "trg_rec_no_insert":         ("records",   "INSERT", "committed snapshot is immutable"),
    "trg_snap_lock":             ("snapshots", "UPDATE", "status is locked"),
    "trg_snap_no_delete":        ("snapshots", "DELETE", "cannot be deleted"),
    "trg_snap_no_edit_v2":       ("snapshots", "UPDATE", "metadata is immutable"),
    "trg_snap_no_fake_commit":   ("snapshots", "INSERT", "must be created through commit_snapshot"),
    "trg_snap_commit_digest_v2": ("snapshots", "UPDATE", "valid 64-hex commit_digest"),
}
_trows = h.conn.execute(
    "SELECT name, tbl_name, sql FROM sqlite_master WHERE type='trigger'").fetchall()
_names = [r[0] for r in _trows]
_defs = {r[0]: (r[1], (r[2] or "")) for r in _trows}
_missing = sorted(set(EXPECTED_TRIGGERS) - set(_names))
_dup = sorted({n for n in _names if _names.count(n) > 1})
_extra = sorted(set(_names) - set(EXPECTED_TRIGGERS))
ok(f"防護 trigger 名稱逐一齊全（預期 {len(EXPECTED_TRIGGERS)} 支）",
   h.integrity["ok"] and not _missing and not _dup
   and h.integrity["triggers_count"] == len(EXPECTED_TRIGGERS),
   f"missing={_missing} dup={_dup} extra={_extra} count={h.integrity['triggers_count']}")
_bad = []
for _name, (_tbl, _event, _needle) in EXPECTED_TRIGGERS.items():
    if _name not in _defs:
        _bad.append(f"{_name}:缺")
        continue
    _t, _sql = _defs[_name]
    _up = _sql.upper()
    if _t != _tbl:
        _bad.append(f"{_name}:表={_t}")
    if f"ON {_tbl.upper()}" not in _up:
        _bad.append(f"{_name}:對象")
    if _event.upper() not in _up:
        _bad.append(f"{_name}:事件")
    if _needle.upper() not in _up:
        _bad.append(f"{_name}:條件")
ok("每支 trigger 的表／事件／防護條件正確", not _bad,
   (str(_bad[:4]) if _bad else f"{len(EXPECTED_TRIGGERS)}/{len(EXPECTED_TRIGGERS)} 逐支核對"))

try:
    h.conn.execute(
        "INSERT INTO records(record_id,snapshot_id,category,key,value_num,currency,unit,as_of,"
        "updated_at,source,verification_status,schema_version) "
        "VALUES('x',?,'asset','asset.cash.hack',1,'TWD','TWD','2026-12-01','now','h','unverified','1')",
        (sid,))
    h.conn.commit()
    ok("INSERT 進 committed 被擋", False, "成功寫入")
except sqlite3.IntegrityError:
    ok("INSERT 進 committed 被擋", True)

for label, sql in [
    ("DELETE committed 快照被擋", f"DELETE FROM snapshots WHERE snapshot_id='{sid}'"),
    ("UPDATE committed 的 as_of 被擋",
     f"UPDATE snapshots SET as_of='1999-01-01' WHERE snapshot_id='{sid}'"),
]:
    try:
        h.conn.execute(sql)
        h.conn.commit()
        ok(label, False, "成功")
    except sqlite3.IntegrityError:
        ok(label, True)

ok("快照仍存在且 as_of 未變",
   h.get_snapshot(sid)["as_of"] == "2026-12-01" and len(h.load_records(sid)) == 1)
h.close()

print("【B4-d】DROP TRIGGER 屬管理者級操作 → 以離線見證偵測（誠實承認 SQLite 限制）")
sys.path.insert(0, str(ROOT / "tools"))
import witness  # noqa: E402
import io                      # noqa: E402
import contextlib              # noqa: E402

witness.WITNESS_DIR = Path(d) / "wit"
witness.WITNESS_FILE = witness.WITNESS_DIR / "witness.jsonl"
witness.DB = Path(dbpath)
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    witness.record()          # 先記錄「乾淨狀態」
h = Hub(dbpath)
pre = h.conn.execute("SELECT value_num FROM records WHERE key='asset.cash.total'").fetchone()[0]
h.conn.execute("DROP TRIGGER trg_rec_no_update")
h.conn.execute("UPDATE records SET value_num=999999 WHERE key='asset.cash.total'")
h.conn.commit()
h.close()
try:
    Hub(dbpath)
    refused = False
    note = "竟然開啟"
except HubError as e:
    refused = True
    note = str(e)[:46]
ok("竄改後重開 Hub → fail-closed 拒絕（commit_digest 不符）", refused, note)
h = Hub(dbpath, strict_digest=False)          # 調查模式：可讀，但不給「已驗證」身分
ok("DROP TRIGGER 後仍可改資料（SQLite 限制，不否認）",
   h.conn.execute("SELECT value_num FROM records WHERE key='asset.cash.total'").fetchone()[0] == 999999)
ok("調查模式重開仍會重建 trigger（但無法還原已改資料）", h.integrity["ok"], str(h.integrity))
h.close()
buf2 = io.StringIO()
with contextlib.redirect_stdout(buf2):
    rc2 = witness.verify()    # 改完才驗：必須偵測到不一致
ok("離線見證偵測到 DB 內容已變（rc=1）", rc2 == 1, f"rc={rc2}")

print("【B4-e】孤兒父節點應被拒絕")
h, _ = tmp_hub()
try:
    h.create_snapshot("2026-12-01", source="x", parent_snapshot_id="snap-99999999T999999-dead")
    ok("不存在的 parent 被拒絕", False, "成功")
except HubError:
    ok("不存在的 parent 被拒絕", True)
h.close()

# ══════════════════════════════════════════════════════════
# B5：同秒大量快照的排序
# ══════════════════════════════════════════════════════════
print("\n【B5】同秒建立大量快照，最新必須正確（原：46 個同秒快照取到舊的）")
h, _ = tmp_hub()
ids = []
for i in range(46):
    s = h.create_snapshot("2026-12-01", source=f"burst{i}")
    h.add_records(s, [rec("asset.cash.total", 1000 + i, s)])
    if i in (10, 45):
        h.commit_snapshot(s)
    ids.append(s)
# R-1：ids[20] 的 parent 仍是 ids[10]，在 ids[45] 提交後再提交就是造分支 → 必須拒絕
try:
    h.commit_snapshot(ids[20])
    ok("非 latest 的舊快照 → 拒絕提交（R-1）", False, "未擋住")
except HubError as e:
    ok("非 latest 的舊快照 → 拒絕提交（R-1）", True, str(e)[:40])
last = h.latest_committed()
# seq 最大的 committed（ids[45]）才是「最新」：判定只看序號，不看 commit 先後
ok("同秒 46 快照 → latest 依 seq 判定且可重現", last["snapshot_id"] == ids[45],
   last["snapshot_id"])
# 只有明確 allow_branch=True 才寫得進分支，且 latest 仍由 seq 決定（不因後提交而改變）
h.commit_snapshot(ids[20], allow_branch=True)
last2 = h.latest_committed()
ok("allow_branch=True 才可提交分支，latest 仍是 seq 最大者",
   last2["snapshot_id"] == ids[45], last2["snapshot_id"])
seqs = [r["seq"] for r in h.list_snapshots()]
ok("seq 全表嚴格遞減（唯一可靠排序鍵）",
   seqs == sorted(seqs, reverse=True) and len(set(seqs)) == len(seqs), f"{len(seqs)} 筆")
h.close()

# ══════════════════════════════════════════════════════════
# B7：CSV 嚴格拒絕
# ══════════════════════════════════════════════════════════
print("\n【B7】CSV 異常必須整批拒絕（原：重複表頭靜默改值、尾端逗號崩潰）")
d = tempfile.mkdtemp()


def _csv(name, txt):
    p = os.path.join(d, name)
    Path(p).write_text(txt, encoding="utf-8")
    return p


for label, txt in [
    ("重複表頭", "category,key,value,as_of,source,value\nasset,asset.a,1,2026-12-01,t,999\n"),
    ("尾端逗號（欄位多於表頭）", "category,key,value,as_of,source\nasset,asset.a,1,2026-12-01,t,\n"),
]:
    try:
        read_csv(_csv("x.csv", txt))
        ok(f"{label} 被拒絕", False, "未擋")
    except HubError as e:
        ok(f"{label} 被拒絕", True, str(e)[:46])

rows = read_csv(_csv("ok.csv",
                     "category,key,value,as_of,source,currency\n"
                     "asset,asset.a,1000,2026-12-01,t,TWD\n\n\n"
                     "asset,asset.b,2000,2026-12-01,t,TWD\n"))
ok("空白列跳過、正常列保留", len(rows) == 2, f"{len(rows)} 列")

good, errs = normalize_rows([{"category": "asset", "key": "asset.a", "value": "100",
                              "as_of": "2026-12-01", "source": "t"}])
ok("缺 currency → 拒絕（不得預設 TWD）", len(good) == 0 and len(errs) == 1, str(errs)[:50])

good2, errs2 = normalize_rows([{"category": "asset", "key": "asset.a", "value": "解凍",
                                "as_of": "2026-12-01", "source": "t", "currency": "TWD"}])
ok("非數字金額 → 拒絕", len(good2) == 0 and len(errs2) == 1, str(errs2)[:50])

good3, errs3 = normalize_rows([{"category": "risk_policy", "key": "risk_policy.state",
                                "value": "解凍", "as_of": "2026-12-01", "source": "t"}])
ok("政策文字列可匯入（unit=text）", len(good3) == 1 and good3[0]["unit"] == "text",
   str(good3[0]["unit"] if good3 else errs3))

good4, errs4 = normalize_rows([{"category": "liability", "key": "liability.total",
                                "value": "-30000000", "as_of": "2026-12-01",
                                "source": "t", "currency": "TWD"}])
ok("負債為負 → 拒絕（R-2）", len(good4) == 0, str(errs4)[:50])

# ══════════════════════════════════════════════════════════
# B8：rollback 只產生 draft
# ══════════════════════════════════════════════════════════
print("\n【B8】回復只產生 draft，commit 前 metrics 不得改變")
h, _ = tmp_hub()
s1 = h.create_snapshot("2026-11-30", source="v1")
h.add_records(s1, [rec("asset.cash.total", 1000000, s1, as_of="2026-11-30")])
h.commit_snapshot(s1)
s2 = h.create_snapshot("2026-12-01", source="v2")
h.add_records(s2, [rec("asset.cash.total", 2000000, s2)])
h.commit_snapshot(s2)
m2 = compute(h, s2)
draft = h.rollback_to(s1, note="回復測試")
ok("rollback 產生 draft（非 committed）", h.get_snapshot(draft)["status"] == "draft",
   h.get_snapshot(draft)["status"])
still = h.latest_committed()
ok("rollback 後最新 committed 不變", still["snapshot_id"] == s2, still["snapshot_id"])
ok("commit 前 metrics 不變（仍 2,000,000）",
   compute(h, still["snapshot_id"])["cash"]["總現金"] == 2000000)
ok("舊快照資料未被改動",
   compute(h, s1)["cash"]["總現金"] == 1000000)
h.commit_snapshot(draft)
after = h.latest_committed()
ok("commit 後最新 committed 變為 draft", after["snapshot_id"] == draft, after["snapshot_id"])
ok("commit 後 metrics 才改變（回到 1,000,000）",
   compute(h, after["snapshot_id"])["cash"]["總現金"] == 1000000)
h.close()

# ══════════════════════════════════════════════════════════
# R-11：批次寫入不得留半套
# ══════════════════════════════════════════════════════════
print("\n【R-11】批次寫入失敗不得留半套")
h, _ = tmp_hub()
sid = h.create_snapshot("2026-12-01", source="r11")
try:
    h.add_records(sid, [rec("asset.cash.total", 100, sid),
                        rec("asset.fund.total", "壞資料", sid)])
    ok("含錯誤的整批應失敗", False)
except HubError:
    ok("含錯誤的整批應失敗", True)
    ok("失敗後不留任何紀錄", len(h.load_records(sid)) == 0, str(len(h.load_records(sid))))
h.close()

# ══════════════════════════════════════════════════════════
print(f"\n{'=' * 46}\nPASS {PASS}　FAIL {FAIL}")
sys.exit(0 if FAIL == 0 else 1)
