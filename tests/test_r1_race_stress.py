#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R-1 競態壓力測試（隔離區；只證明「同一 parent 最多一個成功」與「單線歷史」）

A 段：20 輪 × 2 程序，同一 parent 同時提交 → 每輪恰好 1 個成功、歷史不成叉
B 段：4 程序 × 10 次提交 × 3 輪 → 40 筆 committed、單線、seq 唯一且連續
C 段：壓力測試後 DB 仍可驗證（commit_digest 全部正確、trigger 8/8）
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hub"))
from hub import Hub  # noqa: E402

ROUNDS = 20
PASS = 0
FAIL = 0


def ok(label: str, cond: bool, note: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {label}" + (f" ｜ {note}" if note else ""))
    else:
        FAIL += 1
        print(f"  ❌ {label}" + (f" ｜ {note}" if note else ""))


WORKER_PAIR = r'''
import json, os, sys, time
sys.path.insert(0, r"{hubdir}")
from hub import Hub
db, barrier, tag = sys.argv[1], sys.argv[2], sys.argv[3]
h = Hub(db)
sid = h.create_snapshot("2026-12-01", source="race" + tag)
h.add_records(sid, [{{"category": "asset", "key": "asset.cash.total",
    "value": 1000.0, "currency": "TWD", "unit": "TWD",
    "as_of": "2026-12-01", "source": "race" + tag}}])
open(os.path.join(barrier, tag), "w").write("ready")           # 兩邊都建好 draft 才一起衝
while len(os.listdir(barrier)) < 2:
    time.sleep(0.005)
try:
    h.commit_snapshot(sid)
    print(json.dumps({{"tag": tag, "ok": True, "sid": sid}}))
except Exception as e:
    print(json.dumps({{"tag": tag, "ok": False, "sid": sid, "err": str(e)[:90]}}))
h.close()
'''.replace("{{", "{").replace("}}", "}")     # 先寫成可讀模板再還原成正常 f-string 前的字面

WORKER_LOOP = r'''
import sys, time
sys.path.insert(0, r"{hubdir}")
from hub import Hub
db, n, tag = sys.argv[1], int(sys.argv[2]), sys.argv[3]
h = Hub(db)
for i in range(n):
    for attempt in range(30):
        sid = h.create_snapshot("2026-12-01", source="p" + tag)
        h.add_records(sid, [{{"category": "asset", "key": "asset.cash.total",
            "value": 1000000.0 + i, "currency": "TWD", "unit": "TWD",
            "as_of": "2026-12-01", "source": "p" + tag}}])
        try:
            h.commit_snapshot(sid)
            break
        except Exception:
            h.abandon_snapshot(sid)
            time.sleep(0.02 * (attempt + 1))
    else:
        raise SystemExit("commit 重試 30 次仍失敗")
h.close()
'''.replace("{{", "{").replace("}}", "}")


def chain_of(db: Path) -> list[tuple]:
    c = sqlite3.connect(str(db))
    try:
        return c.execute("SELECT snapshot_id, parent_snapshot_id, seq, status "
                         "FROM snapshots ORDER BY seq").fetchall()
    finally:
        c.close()


def linear(rows: list[tuple]) -> bool:
    committed = [r for r in rows if r[3] == "committed"]
    prev = None
    for sid, parent, _seq, _st in committed:
        if parent != prev:
            return False
        prev = sid
    return True


def part_a() -> None:
    print(f"\n【A】{ROUNDS} 輪 × 2 程序，同一 parent 同時提交（每輪恰好 1 個成功）")
    tmp = Path(tempfile.mkdtemp())
    db = tmp / "pair.db"
    w = tmp / "w.py"
    w.write_text(WORKER_PAIR.replace("{hubdir}", str(ROOT / "hub")), encoding="utf-8")
    h = Hub(db)
    base = h.create_snapshot("2026-12-01", source="base")
    h.add_records(base, [{"category": "asset", "key": "asset.cash.total", "value": 1.0,
                          "currency": "TWD", "unit": "TWD", "as_of": "2026-12-01",
                          "source": "base"}])
    h.commit_snapshot(base)
    h.close()

    double_win = 0
    for rd in range(1, ROUNDS + 1):
        barrier = tmp / f"b{rd}"
        barrier.mkdir()
        procs = [subprocess.Popen([sys.executable, str(w), str(db), str(barrier), t],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                 for t in ("1", "2")]
        outs = [p.communicate()[0].decode(errors="replace") for p in procs]
        res = []
        for o in outs:
            for line in o.strip().splitlines():
                try:
                    res.append(json.loads(line))
                except Exception:
                    pass
        wins = [r for r in res if r.get("ok")]
        errs = [r.get("err", "") for r in res if not r.get("ok")]
        rows = chain_of(db)
        committed = [r for r in rows if r[3] == "committed"]
        if len(wins) != 1 or len(committed) != rd + 1 or not linear(rows):
            double_win += 1
            print(f"    第 {rd} 輪異常：成功={len(wins)} committed={len(committed)} "
                  f"linear={linear(rows)} errs={errs}")
        else:
            print(f"    · 第 {rd:2d} 輪：1 成功 / 1 被拒"
                  f"（{errs[0][:26] if errs else '—'}）｜committed={len(committed)}")
    ok(f"{ROUNDS} 輪皆「恰好一個成功」且歷史維持單線", double_win == 0,
       f"異常輪數={double_win}")
    rows = chain_of(db)
    null_parent = [r for r in rows if r[3] == "committed" and r[1] is None]
    ok("沒有意外產生的 parent=None 分支（僅第一張可為 None）",
       len(null_parent) == 1, f"None parent 的 committed={len(null_parent)}")
    seqs = [r[2] for r in rows]
    ok("seq 唯一且連續", seqs == list(range(1, len(seqs) + 1)), f"{len(seqs)} 筆")
    h = Hub(db)
    ok("壓力測試後仍可驗證（commit_digest 全部正確）",
       h.digest_check["ok"], f"checked={h.digest_check['checked']}")
    ok("trigger 8/8 完整", h.integrity["ok"] and h.integrity["triggers_count"] == 8,
       str(h.integrity["triggers_count"]))
    h.close()
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)


def part_b() -> None:
    print("\n【B】4 程序 × 10 次提交 × 3 輪（400 次併發提交）")
    for rd in range(1, 4):
        tmp = Path(tempfile.mkdtemp())
        db = tmp / "loop.db"
        w = tmp / "w.py"
        w.write_text(WORKER_LOOP.replace("{hubdir}", str(ROOT / "hub")), encoding="utf-8")
        Hub(db).close()
        procs = [subprocess.Popen([sys.executable, str(w), str(db), "10", str(i)],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                 for i in range(1, 5)]
        outs = [(p.wait(), (p.communicate()[0] or b"").decode(errors="replace").strip())
                for p in procs]
        rows = chain_of(db)
        committed = [r for r in rows if r[3] == "committed"]
        seqs = [r[2] for r in rows]
        ok(f"第 {rd} 輪：4 程序全數正常結束",
           all(c == 0 for c, _ in outs), f"rc={[c for c, _ in outs]}")
        ok(f"第 {rd} 輪：committed=40 且單線歷史",
           len(committed) == 40 and linear(rows), f"committed={len(committed)}")
        ok(f"第 {rd} 輪：seq 唯一且連續", seqs == list(range(1, len(seqs) + 1)),
           f"{len(seqs)} 筆")
        for c, out in outs:
            if c != 0:
                print(f"    ↳ 失敗子程序：{out[-300:]}")
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    print("=" * 64)
    print("R-1 競態壓力測試（隔離區；不 commit、不 push）")
    print("=" * 64)
    part_a()
    part_b()
    print("\n" + "=" * 64)
    print(f"PASS {PASS}　FAIL {FAIL}")
    print("=" * 64)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
