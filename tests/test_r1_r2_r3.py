#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R-1／R-2／R-3 驗收測試（隔離區專用，不動正式區）

R-1 單線歷史：分支提交必須失敗（含多程序競爭、preview 後 latest 被推進）
R-2 提交摘要：commit_digest 必須綁定「身分＋內容」，偽造／移植必須被偵測
R-3 遷移原子：重複啟動不壞、多程序同時開檔、DDL 失敗回滾、中間 schema 不可見

證據形態刻意分成兩條獨立路徑：
  · Hub 的重算（hub.commit_digest）
  · 見證工具的獨立重寫（witness._commit_digest_report）
兩邊必須一致；只改一邊就會被交叉核對抓到。

執行：python tests/test_r1_r2_r3.py
回傳碼：0 = 全部通過；1 = 有項目失敗
"""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "tools"))

import hub as hubmod                  # noqa: E402
import ingest                          # noqa: E402
import witness                         # noqa: E402
from hub import Hub, HubError          # noqa: E402

# 測試基準＝去識別化 fixture（真實 data/hub.db 不得進入公開儲存庫）
DELIVERED_DB = ROOT / "tests" / "fixtures" / "hub_sample.db"
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = "") -> None:
    results.append((name, ok, note))
    print(f"  {'✅' if ok else '❌'} {name}" + (f" ｜ {note}" if note else ""))


def fresh_copy() -> Path:
    """複製交付 DB 到暫存（測試不得動到交付檔本身）。"""
    d = Path(tempfile.mkdtemp()) / "hub.db"
    shutil.copy2(DELIVERED_DB, d)
    return d


def sql(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(str(db), timeout=30.0)


def rec(key: str, value: float, parent: str | None = None) -> dict:
    return {"category": key.split(".")[0], "key": key, "value": value,
            "currency": "TWD", "unit": "TWD", "as_of": "2026-12-01",
            "source": "r-test", "level": 0 if parent is None else 1,
            "parent_key": parent}


# ══════════════════════════════════════════════════════════
# R-1 單線歷史
# ══════════════════════════════════════════════════════════
def r1_branch_rejected() -> None:
    print("\n【R-1a】同父兩張快照 → 只能提交一張（先提交者勝）")
    db = fresh_copy()
    h = Hub(db)
    base = h.latest_committed()["snapshot_id"]
    a = h.create_snapshot("2026-12-01", source="r1a", parent_snapshot_id=base)
    h.add_records(a, [rec("asset.cash.total", 100.0)])
    b = h.create_snapshot("2026-12-01", source="r1b", parent_snapshot_id=base)
    h.add_records(b, [rec("asset.cash.total", 200.0)])
    h.commit_snapshot(a)
    try:
        h.commit_snapshot(b)
        check("分支快照（parent 已非 latest）→ 拒絕提交", False, "未擋住")
    except HubError as e:
        check("分支快照（parent 已非 latest）→ 拒絕提交", True, str(e)[:46])
    check("latest 仍為先提交者", h.latest_committed()["snapshot_id"] == a)
    h.close()
    shutil.rmtree(db.parent, ignore_errors=True)


def r1_two_processes() -> None:
    print("\n【R-1b】兩個程序同時以同一 parent 提交 → 只有一個成功")
    tmp = Path(tempfile.mkdtemp())
    db = tmp / "race.db"
    worker = tmp / "w.py"
    worker.write_text(
        "import json, os, sys, time\n"
        f"sys.path.insert(0, r'{ROOT / 'hub'}')\n"
        "from hub import Hub\n"
        "db, barrier, tag = sys.argv[1], sys.argv[2], sys.argv[3]\n"
        "h = Hub(db)\n"
        "sid = h.create_snapshot('2026-12-01', source=tag)\n"
        "h.add_records(sid, [{'category':'asset','key':'asset.cash.total',\n"
        "    'value':float(tag),'currency':'TWD','unit':'TWD',\n"
        "    'as_of':'2026-12-01','source':tag}])\n"
        "open(os.path.join(barrier, tag), 'w').write('ready')\n"
        "while len(os.listdir(barrier)) < 2:      # 兩邊都建好快照才開始搶提交\n"
        "    time.sleep(0.02)\n"
        "try:\n"
        "    h.commit_snapshot(sid)\n"
        "    print(json.dumps({'tag': tag, 'ok': True}))\n"
        "except Exception as e:\n"
        "    print(json.dumps({'tag': tag, 'ok': False, 'err': str(e)[:80]}))\n"
        "h.close()\n", encoding="utf-8")
    barrier = tmp / "barrier"
    barrier.mkdir()
    Hub(db).close()                       # 先把 schema 建好，避免初始化競態干擾本題
    procs = [subprocess.Popen([sys.executable, str(worker), str(db), str(barrier), t],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
             for t in ("1", "2")]
    outs = [p.communicate()[0].decode(errors="replace") for p in procs]
    parsed = []
    for out in outs:
        for line in out.strip().splitlines():
            with contextlib.suppress(Exception):
                parsed.append(json.loads(line))
    wins = [p for p in parsed if p.get("ok")]
    loses = [p for p in parsed if p.get("ok") is False]
    check("兩個程序只有一個提交成功", len(wins) == 1 and len(loses) == 1,
          f"成功={len(wins)} 被拒={len(loses)}")
    check("被拒者的理由是分支（parent 已非 latest）",
          bool(loses) and "分支" in loses[0].get("err", ""),
          (loses[0].get("err") if loses else "無")[:46])
    c = sql(db)
    committed = c.execute("SELECT COUNT(*) FROM snapshots WHERE status='committed'").fetchone()[0]
    c.close()
    check("DB 內只有一條 committed 主線（1 筆）", committed == 1, f"committed={committed}")
    shutil.rmtree(tmp, ignore_errors=True)


def r1_preview_toctou() -> None:
    print("\n【R-1c】preview 通過後 latest 被推進 → commit 必須拒絕（不得靜默分支）")
    db = fresh_copy()
    h = Hub(db)
    base = h.latest_committed()["snapshot_id"]
    rows = [{"category": "asset", "key": "asset.cash.total", "value": 500.0,
             "currency": "TWD", "unit": "TWD", "as_of": "2026-12-01", "source": "r1c",
             "level": 2}]
    pv = ingest.preview(h, base, rows)
    check("preview 本身通過", pv["can_commit"], f"errors={len(pv['errors'])}")

    # 期間另一個程序（另一條連線）先提交了一份新快照
    other = Hub(db)
    sid2 = other.create_snapshot("2026-12-01", source="intruder")
    other.add_records(sid2, [rec("asset.cash.total", 777.0)])
    other.commit_snapshot(sid2)
    other.close()

    try:
        ingest.commit_preview(h, pv, as_of="2026-12-01", source="r1c")
        check("過期基準的 commit → 拒絕", False, "未擋住（已靜默分支）")
    except HubError as e:
        check("過期基準的 commit → 拒絕", True, str(e)[:46])
    check("latest 仍是搶先提交的那張", h.latest_committed()["snapshot_id"] == sid2)
    h.close()
    shutil.rmtree(db.parent, ignore_errors=True)


# ══════════════════════════════════════════════════════════
# R-2 提交摘要
# ══════════════════════════════════════════════════════════
def _migrated_copy() -> Path:
    """複製交付 DB 並用新程式開一次（完成 cd1/null → cd2 遷移）。"""
    db = fresh_copy()
    h = Hub(db)
    h.close()
    return db


def r2_sql_gates() -> None:
    print("\n【R-2a】SQL 閘門：偽 commit／無摘要／改已提交資料")
    db = _migrated_copy()
    c = sql(db)

    # 1) 直接 INSERT committed
    try:
        c.execute("INSERT INTO snapshots(snapshot_id, as_of, created_at, status, seq) "
                  "VALUES ('snap-fake-0001','2026-12-01','2026-12-01T00:00:00+08:00','committed',99999)")
        c.commit()
        check("直接 INSERT status='committed' → 拒絕", False, "未擋住")
    except sqlite3.DatabaseError as e:
        c.rollback()
        check("直接 INSERT status='committed' → 拒絕", True, str(e)[:46])

    # 2) 手工把 draft 轉 committed（不帶摘要）
    c.execute("INSERT INTO snapshots(snapshot_id, as_of, created_at, status, seq) "
              "VALUES ('snap-fake-0002','2026-12-01','2026-12-01T00:00:00+08:00','draft',99998)")
    c.commit()
    try:
        c.execute("UPDATE snapshots SET status='committed' WHERE snapshot_id='snap-fake-0002'")
        c.commit()
        check("draft→committed 無 commit_digest → 拒絕", False, "未擋住")
    except sqlite3.DatabaseError as e:
        c.rollback()
        check("draft→committed 無 commit_digest → 拒絕", True, str(e)[:46])

    # 3) 摘要長度對但非十六進位
    try:
        c.execute("UPDATE snapshots SET status='committed', commit_digest=? "
                  "WHERE snapshot_id='snap-fake-0002'", ("z" * 64,))
        c.commit()
        check("commit_digest 非 hex → 拒絕", False, "未擋住")
    except sqlite3.DatabaseError as e:
        c.rollback()
        check("commit_digest 非 hex → 拒絕", True, str(e)[:46])

    # 4) 改已提交快照的資料與中繼欄位
    sid = c.execute("SELECT snapshot_id FROM snapshots WHERE status='committed' "
                    "ORDER BY seq LIMIT 1").fetchone()[0]
    for stmt, label in [
        ("UPDATE records SET value_num=1 WHERE snapshot_id=?", "直改 committed 的 records.value_num"),
        ("DELETE FROM records WHERE snapshot_id=?", "刪除 committed 的 records"),
        ("UPDATE snapshots SET as_of='1999-01-01' WHERE snapshot_id=?", "直改 committed 的 as_of"),
        ("UPDATE snapshots SET seq=999999 WHERE snapshot_id=?", "直改 committed 的 seq（劫持 latest）"),
        ("DELETE FROM snapshots WHERE snapshot_id=?", "刪除 committed 快照"),
    ]:
        try:
            c.execute(stmt, (sid,))
            c.commit()
            check(f"{label} → 拒絕", False, "未擋住")
        except sqlite3.DatabaseError as e:
            c.rollback()
            check(f"{label} → 拒絕", True, str(e)[:40])
    c.close()
    shutil.rmtree(db.parent, ignore_errors=True)


def r2_forged_digest() -> None:
    print("\n【R-2b】直接 SQL 偽造 64-hex 摘要 → SQL 層擋不住，程式層必須偵測")
    db = _migrated_copy()
    c = sql(db)
    c.execute("INSERT INTO snapshots(snapshot_id, as_of, created_at, status, seq) "
              "VALUES ('snap-forged-0001','2026-12-01','2026-12-01T00:00:00+08:00','draft',99997)")
    c.execute("INSERT INTO records(record_id, snapshot_id, category, key, value_num, currency,"
              " unit, as_of, updated_at, source, verification_status, schema_version, level)"
              " VALUES ('r-forged-1','snap-forged-0001','asset','asset.cash.total',123.0,'TWD',"
              "'TWD','2026-12-01','2026-12-01T00:00:00+08:00','atk','unverified','hub-v1',2)")
    c.commit()
    wrote = False
    try:
        c.execute("UPDATE snapshots SET status='committed', commit_digest=? "
                  "WHERE snapshot_id='snap-forged-0001'", ("a" * 64,))
        c.commit()
        wrote = True
    except sqlite3.DatabaseError as e:
        c.rollback()
        print(f"    ↳ SQL 層已擋（{str(e)[:40]}）")
    c.close()
    check("偽造摘要確實寫進 DB（否則本題無意義）", wrote,
          "SQL 層已擋 → 改由下一層驗證" if not wrote else "已寫入，進入偵測")

    if wrote:
        try:
            Hub(db)
            check("偽造摘要 → 開檔 fail-closed 拒絕", False, "竟可開啟")
        except HubError as e:
            check("偽造摘要 → 開檔 fail-closed 拒絕", True, str(e)[:46])
        h = Hub(db, strict_digest=False)
        check("strict_digest=False 可調查，但 digest_check.ok=False",
              h.digest_check["ok"] is False,
              f"mismatch={len(h.digest_check['mismatches'])}")
        ev = h.conn.execute("SELECT COUNT(*) FROM integrity_events "
                            "WHERE kind='commit_digest_mismatch'").fetchone()[0]
        h.close()
        check("偵測事件已寫入 integrity_events", ev >= 1, f"筆數={ev}")

        wf = Path(tempfile.mkdtemp()) / "w.jsonl"
        with contextlib.redirect_stdout(io.StringIO()):
            witness.record(db=db, witness_file=wf)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = witness.verify(db=db, witness_file=wf)
        res = json.loads(buf.getvalue())
        check("見證工具獨立偵測到偽造摘要（rc=1）",
              rc == 1 and res["commit_digest_ok"] is False,
              f"counts={res['commit_digest_counts']}")
    shutil.rmtree(db.parent, ignore_errors=True)


def r2_digest_transplant() -> None:
    print("\n【R-2c】移植摘要：把 A 的 commit_digest 貼到內容相同的 B 上")
    db = _migrated_copy()
    h = Hub(db)
    base = h.latest_committed()["snapshot_id"]
    a = h.create_snapshot("2026-12-01", source="tA", parent_snapshot_id=base)
    h.add_records(a, [rec("asset.cash.total", 100.0)])
    h.commit_snapshot(a)
    digest_a = h.get_snapshot(a)["commit_digest"]

    b = h.create_snapshot("2026-12-01", source="tB", parent_snapshot_id=a)
    h.add_records(b, [rec("asset.cash.total", 100.0)])   # 內容完全相同
    h.close()

    c = sql(db)
    c.execute("UPDATE snapshots SET status='committed', commit_digest=? "
              "WHERE snapshot_id=?", (digest_a, b))
    c.commit()
    c.close()

    try:
        Hub(db)
        check("移植 A 的摘要到 B → 開檔拒絕", False, "竟可開啟")
    except HubError as e:
        check("移植 A 的摘要到 B → 開檔拒絕", True, str(e)[:46])

    h2 = Hub(db, strict_digest=False)
    bad = h2.digest_check["mismatches"]
    check("僅 B 被判不符（A 仍相符）",
          len(bad) == 1 and bad[0]["snapshot_id"] == b,
          f"mismatch={[m['snapshot_id'] for m in bad]}")
    h2.close()
    shutil.rmtree(db.parent, ignore_errors=True)


def r2_cross_implementation() -> None:
    print("\n【R-2d】Hub 與見證工具的摘要實作必須一致（改一邊就會被抓到）")
    db = _migrated_copy()
    h = Hub(db)
    hub_digest = h.commit_digest(h.latest_committed()["snapshot_id"])
    h.close()
    rep = witness._commit_digest_report(db)
    w_digest = rep["counts"], rep["ok"]
    c = sql(db)
    stored = c.execute("SELECT commit_digest FROM snapshots WHERE status='committed' "
                       "ORDER BY seq DESC LIMIT 1").fetchone()[0]
    c.close()
    check("Hub 重算 == DB 內存放值", hub_digest == stored, hub_digest[:16] + "…")
    check("見證工具獨立重算 → 全部 ok", rep["ok"] and rep["counts"].get("ok", 0) >= 1,
          str(w_digest))
    shutil.rmtree(db.parent, ignore_errors=True)


# ══════════════════════════════════════════════════════════
# R-3 遷移原子性
# ══════════════════════════════════════════════════════════
LEGACY_DDL = """
CREATE TABLE snapshots (
    snapshot_id TEXT PRIMARY KEY, as_of TEXT NOT NULL, created_at TEXT NOT NULL,
    status TEXT NOT NULL, parent_snapshot_id TEXT, note TEXT, source TEXT);
CREATE TABLE records (
    record_id TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL, category TEXT NOT NULL,
    key TEXT NOT NULL, value_text TEXT, value_num REAL, currency TEXT NOT NULL,
    unit TEXT NOT NULL, as_of TEXT NOT NULL, updated_at TEXT NOT NULL,
    source TEXT NOT NULL, verification_status TEXT NOT NULL, schema_version TEXT NOT NULL,
    note TEXT, raw_json TEXT);
CREATE TRIGGER trg_snap_old_lock BEFORE UPDATE ON snapshots
WHEN OLD.status='committed' AND NEW.status<>'committed'
BEGIN SELECT RAISE(ABORT, 'committed snapshot status is locked'); END;
"""


def _make_legacy_db(path: Path) -> None:
    c = sqlite3.connect(str(path))
    c.executescript(LEGACY_DDL)
    c.execute("INSERT INTO snapshots(snapshot_id, as_of, created_at, status, parent_snapshot_id,"
              " note, source) VALUES ('snap-legacy-1','2026-11-01','2026-11-01T09:00:00+08:00',"
              "'committed',NULL,'legacy','old')")
    for i in range(3):
        c.execute("INSERT INTO records(record_id, snapshot_id, category, key, value_num,"
                  " currency, unit, as_of, updated_at, source, verification_status,"
                  " schema_version) VALUES (?,?,?,?,?,'TWD','TWD','2026-11-01',"
                  "'2026-11-01T09:00:00+08:00','old','confirmed','hub-v1')",
                  (f"r-{i}", "snap-legacy-1", "asset", f"asset.k{i}", 10.0 * (i + 1)))
    c.commit()
    c.close()


class ObservingHub(Hub):
    """在遷移交易中途，用另一條唯讀連線看 schema（證明中間態不可見）。"""
    obs: dict | None = None

    def _apply_digest_migration(self, need):            # noqa: D102
        res = super()._apply_digest_migration(need)
        try:
            c = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
            cols = [r[1] for r in c.execute("PRAGMA table_info(snapshots)")]
            trg = sorted(r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"))
            c.close()
            ObservingHub.obs = {"cols": cols, "triggers": trg}
        except Exception as e:                            # noqa: BLE001
            ObservingHub.obs = {"error": repr(e)}
        return res


def r3_legacy_migration() -> None:
    print("\n【R-3a】舊 schema（無 seq／無 commit_digest）→ 升級且留痕")
    d = Path(tempfile.mkdtemp())
    db = d / "legacy.db"
    _make_legacy_db(db)

    ObservingHub.obs = None
    h = ObservingHub(db)
    obs = ObservingHub.obs or {}
    cols = obs.get("cols") or []
    trg = obs.get("triggers") or []
    check("遷移交易中，其他連線仍看到舊 schema（無 commit_digest 欄）",
          "commit_digest" not in cols, f"cols={cols[:6]}")
    check("遷移交易中，其他連線看不到半套 trigger（新 trigger 尚不存在）",
          "trg_snap_commit_digest_v2" not in trg, f"triggers={trg}")

    check("開檔後欄位補齊", {"seq", "commit_digest"} <=
          {r[1] for r in h.conn.execute("PRAGMA table_info(snapshots)")})
    check("開檔後 8 道 trigger 齊備", h.integrity["triggers_count"] == 8,
          str(h.integrity["triggers_count"]))
    check("commit_digest 已補算為 cd2 且相符", h.digest_check["ok"],
          f"checked={h.digest_check['checked']}")
    ev = [tuple(r) for r in h.conn.execute(
        "SELECT kind, detail FROM integrity_events ORDER BY event_id")]
    migrated = [e for e in ev if e[0] == "commit_digest_migrated"]
    check("升級留痕（commit_digest_migrated）", len(migrated) == 1,
          migrated[0][1][:60] if migrated else "無")
    h.close()

    h2 = Hub(db)
    ev2 = h2.conn.execute("SELECT COUNT(*) FROM integrity_events").fetchone()[0]
    check("重複開檔為冪等（不再產生遷移事件）", ev2 == len(ev), f"{len(ev)} → {ev2}")
    h2.close()
    shutil.rmtree(d, ignore_errors=True)


def r3_cd1_upgrade_and_unknown() -> None:
    print("\n【R-3b】cd1（只摘要 records）可升級；無法解釋的摘要必須拒絕")
    db = _migrated_copy()
    h = Hub(db)
    sid = h.latest_committed()["snapshot_id"]
    cd1 = h.commit_records_digest(sid)
    h.close()
    c = sql(db)
    for t in ("trg_snap_no_edit_v2", "trg_snap_commit_digest_v2"):
        c.execute(f"DROP TRIGGER IF EXISTS {t}")     # 模擬舊版：先移除新版閘門
    c.execute("UPDATE snapshots SET commit_digest=? WHERE snapshot_id=?", (cd1, sid))
    c.commit()
    c.close()

    h = Hub(db)
    check("cd1 摘要 → 判定為可驗證的舊版並升級為 cd2", h.digest_check["ok"],
          h.digest_check["mismatches"][:1])
    kinds = [json.loads(r[0]) for r in h.conn.execute(
        "SELECT detail FROM integrity_events WHERE kind='commit_digest_migrated' "
        "ORDER BY event_id DESC LIMIT 1")]
    check("升級事件標明來源為 records-only(cd1)",
          bool(kinds) and "records-only(cd1)" in json.dumps(kinds[0], ensure_ascii=False),
          json.dumps(kinds[0], ensure_ascii=False)[:70] if kinds else "無")
    h.close()

    # 無法解釋的摘要（既非 cd2 也非 cd1）
    c = sql(db)
    for t in ("trg_snap_no_edit_v2", "trg_snap_commit_digest_v2"):
        c.execute(f"DROP TRIGGER IF EXISTS {t}")
    c.execute("UPDATE snapshots SET commit_digest=? WHERE snapshot_id=?",
              ("deadbeef" * 8, sid))
    c.commit()
    c.close()
    try:
        Hub(db)
        check("無法解釋的摘要 → 拒絕開檔（不得自動洗成合法值）", False, "竟可開啟")
    except HubError as e:
        check("無法解釋的摘要 → 拒絕開檔（不得自動洗成合法值）", True, str(e)[:56])
    shutil.rmtree(db.parent, ignore_errors=True)


def r3_multiprocess_open() -> None:
    print("\n【R-3c】四個程序同時開新 DB → 全部成功、schema 完整")
    tmp = Path(tempfile.mkdtemp())
    db = tmp / "multi.db"
    worker = tmp / "o.py"
    worker.write_text(
        "import json, sys\n"
        f"sys.path.insert(0, r'{ROOT / 'hub'}')\n"
        "from hub import Hub\n"
        "db = sys.argv[1]\n"
        "try:\n"
        "    h = Hub(db)\n"
        "    print(json.dumps({'ok': True, 'triggers': h.integrity['triggers_count'],\n"
        "        'digest_ok': h.digest_check['ok']}))\n"
        "    h.close()\n"
        "except Exception as e:\n"
        "    print(json.dumps({'ok': False, 'err': str(e)[:100]}))\n", encoding="utf-8")
    procs = [subprocess.Popen([sys.executable, str(worker), str(db)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
             for _ in range(4)]
    outs = []
    for p in procs:
        for line in p.communicate()[0].decode(errors="replace").strip().splitlines():
            with contextlib.suppress(Exception):
                outs.append(json.loads(line))
    check("四個程序全部開檔成功", len(outs) == 4 and all(o.get("ok") for o in outs),
          str([o.get("err", "ok") for o in outs])[:80])
    check("每個程序看到的 trigger 數都是 8", all(o.get("triggers") == 8 for o in outs),
          str([o.get("triggers") for o in outs]))
    c = sql(db)
    trg = sorted(r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'"))
    cols = [r[1] for r in c.execute("PRAGMA table_info(snapshots)")]
    c.close()
    check("最終 schema 完整（8 trigger／含 seq 與 commit_digest 欄）",
          len(trg) == 8 and {"seq", "commit_digest"} <= set(cols), f"triggers={len(trg)}")
    shutil.rmtree(tmp, ignore_errors=True)


def r3_ddl_failure_rollback() -> None:
    print("\n【R-3d】DDL 中途失敗 → 整批回滾，不得留下半套 schema")
    tmp = Path(tempfile.mkdtemp())
    db = tmp / "broken.db"
    orig = hubmod.DDL
    hubmod.DDL = orig + "\nCREATE TABLE broken_table( ;\n"      # 語法錯誤
    try:
        Hub(db)
        check("DDL 壞語句 → 開檔失敗", False, "竟然成功")
    except Exception as e:                                    # noqa: BLE001
        check("DDL 壞語句 → 開檔失敗", True, type(e).__name__ + ": " + str(e)[:40])
    finally:
        hubmod.DDL = orig
    c = sql(db)
    tables = [r[0] for r in c.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    cols = [r[1] for r in c.execute("PRAGMA table_info(snapshots)")] if "snapshots" in tables else []
    c.close()
    check("失敗後磁碟上沒有半套表（snapshots 不存在）", "snapshots" not in tables,
          f"tables={tables}")
    check("失敗後沒有殘留遷移欄位", "commit_digest" not in cols, f"cols={cols}")
    # 復原後仍可正常建立，證明失敗是乾淨的回滾
    h = Hub(db)
    check("移除壞語句後可正常建立（回滾乾淨）", h.integrity["ok"],
          str(h.integrity["triggers_count"]))
    h.close()
    shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    print("=" * 64)
    print("R-1／R-2／R-3 驗收（隔離區；不 commit、不 push）")
    print("=" * 64)
    r1_branch_rejected()
    r1_two_processes()
    r1_preview_toctou()
    r2_sql_gates()
    r2_forged_digest()
    r2_digest_transplant()
    r2_cross_implementation()
    r3_legacy_migration()
    r3_cd1_upgrade_and_unknown()
    r3_multiprocess_open()
    r3_ddl_failure_rollback()

    npass = sum(1 for _, ok, _ in results if ok)
    nfail = len(results) - npass
    print("\n" + "=" * 64)
    print(f"PASS {npass}　FAIL {nfail}")
    if nfail:
        print("失敗：", [n for n, ok, _ in results if not ok])
    print("=" * 64)
    return 0 if nfail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
