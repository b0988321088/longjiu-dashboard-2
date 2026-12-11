#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tools/test_snapshot_atomic_read.py — snapshot 原子寫入／重試讀取回歸測試（2026-12-11）

背景：09:10 usd_fx_monitor 與盤前 digest 同分鐘執行；舊版 write_text 直接截斷檔案，
      讀方（pledge_maintenance_alert）撞上半寫入 → 讀不到 snapshot.json、digest 標 rc=1。
測什麼：
  A 正常讀取（對照組）
  B 半寫入 → 重試後讀到完整（修好之後的行為）
  C retries=1 半寫入 → 回 None（證明 B 不是假通過）
  D 原子寫入壓力測試：寫入 500 次期間高頻讀取，讀失敗必須 0 次（舊版必失敗）
執行：python tools/test_snapshot_atomic_read.py
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import safe_update  # noqa: E402
from pledge_maintenance_alert import _load  # noqa: E402

PAYLOAD = {"a": 1, "b": "中文", "c": [1, 2, 3]}


def _write_partial_then_finish(path: Path, delay: float = 0.3) -> None:
    """模擬非原子寫入：先截斷寫一半，delay 後才補完。"""
    half = json.dumps(PAYLOAD, ensure_ascii=False)[:12]
    path.write_text(half, encoding="utf-8")

    def _finish() -> None:
        time.sleep(delay)
        path.write_text(json.dumps(PAYLOAD, ensure_ascii=False), encoding="utf-8")

    threading.Thread(target=_finish, daemon=True).start()


def main() -> int:
    results: list[tuple[str, bool, str]] = []
    tmpdir = Path(tempfile.mkdtemp(prefix="snap_atomic_"))

    # A 正常讀取
    good = tmpdir / "good.json"
    good.write_text(json.dumps(PAYLOAD, ensure_ascii=False), encoding="utf-8")
    ok = _load(good) == PAYLOAD
    results.append(("A 正常讀取", ok, f"got={_load(good)}"))

    # B 半寫入 → 重試讀到完整
    race = tmpdir / "race.json"
    _write_partial_then_finish(race)
    got = _load(race, retries=3, wait=0.25)
    ok = got == PAYLOAD
    results.append(("B 半寫入→重試復原", ok, f"got={type(got).__name__}"))

    # C retries=1 半寫入 → None（證明 B 有效）
    race2 = tmpdir / "race2.json"
    _write_partial_then_finish(race2)
    got = _load(race2, retries=1)
    ok = got is None
    results.append(("C 不重試則失敗（對照）", ok, f"got={type(got).__name__}"))

    # D 原子寫入壓力測試
    target = tmpdir / "snap.json"
    target.write_text(json.dumps(PAYLOAD, ensure_ascii=False), encoding="utf-8")
    orig = safe_update.SNAPSHOT_FILE
    safe_update.SNAPSHOT_FILE = str(target)
    fail = [0]
    stop = threading.Event()

    from atomic_io import load_json as _load_json

    def _reader() -> None:
        # 讀方與實務一致：失敗會重試，重試後仍讀不到才算失敗（半截 JSON 或檔案鎖）
        while not stop.is_set():
            if _load_json(target, default=None, retries=10, wait=0.05) is None:
                fail[0] += 1

    th = threading.Thread(target=_reader, daemon=True)
    th.start()
    for i in range(500):
        payload = dict(PAYLOAD, a=i, pad="x" * 4000)
        safe_update.save_snapshot(payload)
    stop.set()
    th.join(timeout=5)
    safe_update.SNAPSHOT_FILE = orig
    leftovers = list(tmpdir.glob("*.tmp"))
    ok = fail[0] == 0 and not leftovers
    results.append(("D 原子寫入（500 次併發讀）", ok, f"讀失敗 {fail[0]} 次／殘留 tmp {len(leftovers)} 個"))

    print("=== snapshot 原子寫入／重試讀取 ===")
    for name, passed, detail in results:
        print(f"  {'✅' if passed else '❌'} {name} — {detail}")
    total = len(results)
    p = sum(1 for _, ok_, _ in results if ok_)
    print(f"=== {p}/{total} PASS ===")
    return 0 if p == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
