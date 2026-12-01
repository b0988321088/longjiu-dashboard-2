#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第二層：獨立攻擊測試（不重用既有 fixture、不共用既有測試資料）

治理前提（使用者裁決）：
  修復者不得再用自己設計的測試，作為自己修復成功的主要證據。
  本檔刻意與 tests/test_cio_blocking.py、test_lifecycle.py 使用不同的
  攻擊形狀與不同的資料建構方式（純 SQL 造樹、逐筆 insert、複製既有 DB 再破壞），
  且第一段先證明「我讀的是本輪交付 DB」，不是測試自建 DB。

七種攻擊形狀（裁決指定）：
  A1 有 level、沒有 parent_key
  A2 A→B、B→A 循環（含自引用）
  A3 混合 TWD / USD
  A4 舊 DB（level NULL）與新程式混用
  A5 WAL 已更新但主 DB hash 不變
  A6 多程序同時 commit
  A7 直接 SQL 修改最新快照受保護欄位

執行：python tests/test_adversarial_independent.py
回傳碼：0 = 全部擊落；1 = 有攻擊穿透
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hub"))
sys.path.insert(0, str(ROOT / "tools"))

import compute              # noqa: E402
from hub import Hub, HubError  # noqa: E402

DELIVERED_DB = ROOT / "tests" / "fixtures" / "hub_sample.db"   # 去識別化 fixture
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, note: str = "") -> None:
    results.append((name, ok, note))
    print(f"  {'✅' if ok else '❌'} {name}" + (f" ｜ {note}" if note else ""))


def sha256(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def rec(key, value, level=None, parent=None, ccy="TWD"):
    """最簡 record 形狀：直接餵 compute，不經過 Hub（避免共用既有 fixture）。"""
    return {"key": key, "value_num": value, "level": level, "parent_key": parent,
            "currency": ccy, "category": key.split(".")[0], "as_of": "2026-12-01"}


# ══════════════════════════════════════════════════════════
# A0 前置：證明後續測試讀的是「本輪交付 DB」
# ══════════════════════════════════════════════════════════
def a0_prove_delivered_db() -> dict:
    print("\n【A0】交付 DB 身分證明（不是測試自建 DB）")
    if not DELIVERED_DB.exists():
        check("交付 DB 存在", False, str(DELIVERED_DB))
        return {}
    c = sqlite3.connect(f"file:{DELIVERED_DB}?mode=ro", uri=True)
    snap = c.execute("SELECT snapshot_id, as_of, status, seq FROM snapshots "
                     "ORDER BY seq DESC LIMIT 1").fetchone()
    tot = c.execute("SELECT COUNT(*) FROM records WHERE snapshot_id=?",
                    (snap[0],)).fetchone()[0]
    lv_null = c.execute("SELECT COUNT(*) FROM records WHERE snapshot_id=? AND level IS NULL",
                        (snap[0],)).fetchone()[0]
    lv_dist = c.execute("SELECT level, COUNT(*) FROM records WHERE snapshot_id=? "
                        "GROUP BY level ORDER BY level", (snap[0],)).fetchall()
    pc_null = c.execute("SELECT COUNT(*) FROM records WHERE snapshot_id=? AND parent_key IS NULL",
                        (snap[0],)).fetchone()[0]
    cur = c.execute("SELECT COUNT(*) FROM records WHERE snapshot_id=? AND currency IS NULL",
                    (snap[0],)).fetchone()[0]
    c.close()
    print(f"  DB       : {DELIVERED_DB}")
    print(f"  sha256   : {sha256(DELIVERED_DB)[:32]}…")
    print(f"  最新快照 : {snap[0]}｜as_of {snap[1]}｜status {snap[2]}｜seq {snap[3]}")
    print(f"  紀錄數   : {tot}｜level 分布 {lv_dist}｜level NULL {lv_null}｜parent NULL {pc_null}｜currency NULL {cur}")
    check("交付 DB 可讀且為 committed", snap[2] == "committed", snap[0])
    check("level 全部非 NULL", lv_null == 0, f"NULL={lv_null}")
    check("currency 全部非 NULL", cur == 0, f"NULL={cur}")
    return {"snapshot_id": snap[0], "count": tot}


# ══════════════════════════════════════════════════════════
# A1 有 level、沒有 parent_key
# ══════════════════════════════════════════════════════════
def a1_level_without_parent() -> None:
    print("\n【A1】有 level、沒有 parent_key（舊版會把小計當根全加）")
    # 形狀一：小計與明細同層，全無 parent
    rows = [rec("asset.cash.total", 150000, 2),
            rec("asset.cash.yushan", 50000, 0),
            rec("asset.cash.cathay", 100000, 0)]
    v, why = compute.cash_amount_ex(rows)
    check("同層小計+明細 → 拒絕", v is None, f"值={v}｜{why[:40]}")

    # 形狀二：沒有 total，只有兩組小計與明細（CIO 的 Z2）
    rows2 = [rec("asset.cash.banks_subtotal", 100000, 1),
             rec("asset.cash.broker_subtotal", 100000, 1),
             rec("asset.cash.esun", 50000, 0),
             rec("asset.cash.fubon", 50000, 0)]
    v2, _ = compute.cash_amount_ex(rows2)
    check("多組小計無 total → 拒絕", v2 is None, f"值={v2}")

    # 形狀三：非標準總計鍵冒充（CIO 的 Z3）
    rows3 = [rec("asset.cash.total_amount", 2000000),
             rec("asset.cash.yushan", 50000, 0)]
    v3, _ = compute.cash_amount_ex(rows3)
    check("total_amount 冒充 → 拒絕", v3 is None, f"值={v3}")

    # 形狀四：負債同形（CIO 的 Z4）
    rows4 = [rec("liability.total", 13120575, 2),
             rec("liability.mortgage", 12000000, 0),
             rec("liability.credit", 1120575, 0)]
    v4, _ = compute.aggregate(rows4, "liability.", "liability.total")
    check("負債同形 → 拒絕", v4 is None, f"值={v4}")

    # 反例：正確巢狀不得被誤殺
    good = [rec("asset.cash.total", 150000, 2),
            rec("asset.cash.yushan", 50000, 0, "asset.cash.total"),
            rec("asset.cash.cathay", 100000, 0, "asset.cash.total")]
    vg, _ = compute.cash_amount_ex(good)
    check("正確巢狀仍算出 150,000", vg == 150000, f"值={vg}")


# ══════════════════════════════════════════════════════════
# A2 循環
# ══════════════════════════════════════════════════════════
def a2_cycles() -> None:
    print("\n【A2】A→B、B→A 循環與自引用（舊版回 0 並讓淨值看起來正常）")
    ab = [rec("liability.a", 1000, 1, "liability.b"),
          rec("liability.b", 1000, 1, "liability.a")]
    v, why = compute.aggregate(ab, "liability.", "liability.total")
    check("A→B→A → 拒絕", v is None, f"值={v}｜{why[:40]}")

    self_ref = [rec("liability.x", 500, 1, "liability.x")]
    v2, why2 = compute.aggregate(self_ref, "liability.", "liability.total")
    check("X.parent=X → 拒絕", v2 is None, f"值={v2}｜{why2[:40]}")

    three = [rec("liability.a", 100, 1, "liability.b"),
             rec("liability.b", 100, 1, "liability.c"),
             rec("liability.c", 100, 1, "liability.a")]
    v3, _ = compute.aggregate(three, "liability.", "liability.total")
    check("A→B→C→A 三元環 → 拒絕", v3 is None, f"值={v3}")

    # 循環不得讓淨值變成 0 或正常值
    asset = [rec("asset.tw_stock.total", 29000000)]
    liab = ab
    na, _ = compute.aggregate(asset, "asset.", "asset.total")
    nl = v
    check("循環負債不得產生淨值", nl is None, f"負債={nl}")


# ══════════════════════════════════════════════════════════
# A3 混合幣別
# ══════════════════════════════════════════════════════════
def a3_mixed_currency() -> None:
    print("\n【A3】TWD / USD 混合（舊版把 30,000 USD 當 30,000 TWD 加）")
    rows = [rec("asset.tw_stock.total", 1000000, ccy="TWD"),
            rec("asset.us_stock.total", 30000, ccy="USD")]
    v, why = compute._sum_ex(rows, ("asset.tw_stock", "asset.us_stock"))
    check("USD 混入 TWD → missing", v is None, f"值={v}｜{why[:50]}")

    only_twd = [rec("asset.tw_stock.total", 1000000, ccy="TWD")]
    vt, _ = compute._sum_ex(only_twd, ("asset.tw_stock",))
    check("純 TWD 正常計算", vt == 1000000, f"值={vt}")

    # 匯入層：currency=USD 配 unit=TWD 必須被拒
    from hub import validate_record
    try:
        validate_record({"category": "asset", "key": "asset.us_stock.total", "value": 30000,
                         "as_of": "2026-12-01", "source": "atk", "currency": "USD",
                         "unit": "TWD", "level": 0}, "snap-00000000T000000-0000")
        check("currency 與 unit 矛盾 → 拒絕", False, "未擋住")
    except HubError as e:
        check("currency 與 unit 矛盾 → 拒絕", True, str(e)[:40])


# ══════════════════════════════════════════════════════════
# A4 舊 DB（level NULL）與新程式混用
# ══════════════════════════════════════════════════════════
def a4_old_db_new_code() -> None:
    print("\n【A4】舊 DB（level 全 NULL）餵給新程式")
    tmp = Path(tempfile.mkdtemp()) / "old.db"
    shutil.copy2(DELIVERED_DB, tmp)
    # 模擬「當時還沒有 trigger 的舊 DB」：先拆保護，再把 level 全部清成 NULL
    c = sqlite3.connect(tmp)
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
        c.execute(f"DROP TRIGGER {t}")
    c.execute("UPDATE records SET level=NULL, parent_key=NULL")
    c.commit(); c.close()

    h = Hub(tmp)
    sid = h.latest_committed()["snapshot_id"]
    recs = h.load_records(sid)
    null_level = sum(1 for r in recs if r.get("level") is None)
    check("舊 DB 的 level 確實全 NULL", null_level == len(recs), f"{null_level}/{len(recs)}")

    v, why = compute.cash_amount_ex(recs)
    # 期望值由 fixture 自身讀出（不寫死金額，避免把真實數字帶進版控）
    _c = sqlite3.connect(f"file:{DELIVERED_DB}?mode=ro", uri=True)
    exp_cash = _c.execute(
        "SELECT value_num FROM records WHERE key='asset.cash.total'").fetchone()[0]
    _c.close()
    # 明確的 asset.cash.total 仍可算出（不得因為沒分層就否決已知總計），
    # 但整份資料無分層資訊時，blocker 必須出現、R7 不得亮綠。
    check("舊 DB 的現金值可算出（明確 total）", v == exp_cash, f"值={v} 期望={exp_cash}")

    m = compute.compute(h, sid)
    has_layer_blocker = any("無分層資訊" in b for b in m["blockers"])
    check("舊 DB 必須出現「無分層資訊」blocker", has_layer_blocker,
          f"blockers={m['blockers'][:2]}")
    r7 = [r for r in compute.check_rules(m) if r["id"] == "R7"][0]
    check("舊 DB R7 不得 PASS", r7["state"] != "PASS", f"R7={r7['state']}")
    check("舊 DB computable=False", m["computable"] is False)

    # 新程式開啟舊 DB 時必須把保護補回來並留痕
    post = h._probe_integrity()
    check("新程式重開後 trigger 補齊", post["ok"],
          f"missing={post['triggers_missing']} count={post['triggers_count']}")
    h.close()
    shutil.rmtree(tmp.parent, ignore_errors=True)


# ══════════════════════════════════════════════════════════
# A5 WAL 已更新、主 DB hash 不變
# ══════════════════════════════════════════════════════════
def a5_wal_divergence() -> None:
    print("\n【A5】WAL 已寫入、主 DB hash 不變（只看主檔會漏）")
    tmp = Path(tempfile.mkdtemp()) / "wal.db"
    shutil.copy2(DELIVERED_DB, tmp)
    # 用獨立 witness 目錄，避免污染交付見證
    import witness
    orig_db, orig_dir = witness.DB, witness.WITNESS_DIR
    witness.DB = tmp
    witness.WITNESS_DIR = tmp.parent / "witness"
    try:
        import io, contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            witness.record()
        base = sha256(tmp)

        c = sqlite3.connect(str(tmp))
        c.execute("CREATE TABLE attacker(x INTEGER)")
        c.execute("INSERT INTO attacker(x) VALUES (1)")
        c.commit()                       # 提交，但不 checkpoint
        now = sha256(tmp)
        wal = Path(str(tmp) + "-wal")
        wal_bytes = wal.stat().st_size if wal.exists() else 0

        check("主 DB hash 未變（攻擊成立的前提）", base == now)
        check("WAL 檔確實有內容", wal_bytes > 0, f"{wal_bytes} bytes")

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = witness.verify()
        res = json.loads(buf.getvalue())
        check("見證偵測到未 checkpoint 的變更",
              rc == 1 and not res["data_digest_match"],
              f"rc={rc} data_match={res['data_digest_match']} "
              f"protection_match={res['protection_digest_match']} "
              f"commit_digest_ok={res['commit_digest_ok']}")
        c.execute("DROP TABLE attacker"); c.commit(); c.close()
    finally:
        witness.DB, witness.WITNESS_DIR = orig_db, orig_dir
        shutil.rmtree(tmp.parent, ignore_errors=True)


# ══════════════════════════════════════════════════════════
# A6 多程序同時 commit
# ══════════════════════════════════════════════════════════
def a6_concurrent_commit() -> None:
    print("\n【A6】多程序同時 commit（舊版 seq 撞號）")
    tmp = Path(tempfile.mkdtemp())
    db = tmp / "con.db"
    worker = tmp / "w.py"
    worker.write_text(
        "import sys, time\n"
        f"sys.path.insert(0, r'{ROOT / 'hub'}')\n"
        "from hub import Hub\n"
        "db, n, tag = sys.argv[1], int(sys.argv[2]), sys.argv[3]\n"
        "h = Hub(db)\n"
        "for i in range(n):\n"
        "    for attempt in range(30):\n"
        "        sid = h.create_snapshot('2026-12-01', source='p'+tag)\n"
        "        h.add_records(sid, [{'category':'asset','key':'asset.cash.total','value':1000000+i,\n"
        "            'currency':'TWD','unit':'TWD','as_of':'2026-12-01','source':'p'+tag}])\n"
        "        try:\n"
        "            h.commit_snapshot(sid)\n"
        "            break\n"
        "        except Exception:\n"
        "            # R-1：別人先提交了 → 本快照已非 latest，只能放棄並重取最新為父\n"
        "            h.abandon_snapshot(sid)\n"
        "            time.sleep(0.02*(attempt+1))\n"
        "    else:\n"
        "        raise SystemExit('commit 重試 30 次仍失敗（疑似死結）')\n"
        "h.close()\n", encoding="utf-8")
    procs = [subprocess.Popen([sys.executable, str(worker), str(db), "10", str(i)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
             for i in range(1, 5)]
    outs = [(p.wait(), p.stdout.read().decode(errors="replace").strip()) for p in procs]
    codes = [c for c, _ in outs]
    check("四個程序皆正常結束（R-1 分支衝突以重試收斂）", all(c == 0 for c in codes), f"rc={codes}")
    for c, out in outs:
        if c != 0:
            print(f"    ↳ 失敗子程序輸出：{out[-400:]}")

    c = sqlite3.connect(db)
    tot = c.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    uniq = c.execute("SELECT COUNT(DISTINCT seq) FROM snapshots").fetchone()[0]
    seqs = sorted(r[0] for r in c.execute("SELECT seq FROM snapshots"))
    chain = c.execute("SELECT snapshot_id, parent_snapshot_id FROM snapshots "
                      "WHERE status='committed' ORDER BY seq").fetchall()
    c.close()
    check("seq 無重複", tot == uniq, f"{tot} 筆 / {uniq} 唯一")
    check("seq 連續 1..N", seqs == list(range(1, tot + 1)), f"MAX={seqs[-1] if seqs else 0}")
    # R-1 的併發證據：committed 必須是一條單線（每張的 parent＝前一張），不得分叉
    prev = None
    linear = True
    for sid, parent in chain:
        if parent != prev:
            linear = False
        prev = sid
    check("併發下仍維持單線歷史（parent 逐一相接）", linear and len(chain) == 40,
          f"committed={len(chain)}")
    shutil.rmtree(tmp, ignore_errors=True)


# ══════════════════════════════════════════════════════════
# A7 直接 SQL 修改最新快照受保護欄位
# ══════════════════════════════════════════════════════════
def a7_direct_sql_tamper() -> None:
    print("\n【A7】直接 SQL 修改最新快照受保護欄位")
    tmp = Path(tempfile.mkdtemp()) / "tamp.db"
    shutil.copy2(DELIVERED_DB, tmp)
    h = Hub(tmp)
    sid = h.latest_committed()["snapshot_id"]
    rcols = [r[1] for r in h.conn.execute("PRAGMA table_info(records)")]
    h.close()

    targets = [(c, v) for c, v in
               [("note", "被改"), ("created_at", "1999-01-01T00:00:00"),
                ("source", "被改來源"), ("value_num", 1.0)]
               if c in rcols]
    for col, val in targets:
        c = sqlite3.connect(tmp)
        try:
            c.execute(f"UPDATE records SET {col}=? WHERE snapshot_id=?", (val, sid))
            c.commit()
            blocked = False
            note = "未擋住"
        except sqlite3.DatabaseError as e:
            blocked = True
            note = str(e)[:40]
        finally:
            c.close()
        check(f"直改 records.{col} → 拒絕", blocked, note)

    # seq 被改 → latest 不得被劫持
    c = sqlite3.connect(tmp)
    try:
        c.execute("UPDATE snapshots SET seq=999999 WHERE snapshot_id=?", (sid,))
        c.commit()
        hijack = False
    except sqlite3.DatabaseError:
        hijack = True
    c.close()
    check("直改 snapshots.seq → 拒絕（不得劫持 latest）", hijack)
    shutil.rmtree(tmp.parent, ignore_errors=True)


def main() -> int:
    print("=" * 64)
    print("第二層：獨立攻擊測試（七種形狀）")
    print("=" * 64)
    a0_prove_delivered_db()
    a1_level_without_parent()
    a2_cycles()
    a3_mixed_currency()
    a4_old_db_new_code()
    a5_wal_divergence()
    a6_concurrent_commit()
    a7_direct_sql_tamper()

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
