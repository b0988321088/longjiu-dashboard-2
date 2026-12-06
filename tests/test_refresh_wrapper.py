#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""refresh_live_bundle.py 的四項行為測試（全部在暫存目錄，不碰正式區）。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SB = HERE.parent
WRAPPER = next((q for q in (SB / "scripts" / "refresh_live_bundle.py", SB / "deploy" / "scripts" / "refresh_live_bundle.py") if q.is_file()), SB / "scripts" / "refresh_live_bundle.py")
GOOD = json.loads((next(q for q in (SB / "data" / "live_bundle.json", SB / "OUT" / "live_bundle.json") if q.is_file())).read_text(encoding="utf-8"))

pass_n = fail_n = 0


def ok(name, msg=""):
    global pass_n
    pass_n += 1
    print(f"PASS  {name}" + (f"\n      → {msg}" if msg else ""))


def bad(name, msg):
    global fail_n
    fail_n += 1
    print(f"FAIL  {name}\n      ✗ {msg}")


def mk_repo(tmp: Path, gen_body: str | None) -> Path:
    (tmp / "tools").mkdir(parents=True)
    (tmp / "spec").mkdir()
    (tmp / "data").mkdir()
    shutil.copy(SB / "spec" / "live_bundle.schema.json", tmp / "spec" / "live_bundle.schema.json")
    if gen_body is not None:
        (tmp / "tools" / "live_bundle.py").write_text(gen_body, encoding="utf-8")
    return tmp


def run(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(WRAPPER), "--repo", str(repo),
                           "--out", "data/live_bundle.json"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


GEN_OK = """
import json, sys, argparse
ap = argparse.ArgumentParser(); ap.add_argument('--repo'); ap.add_argument('--out')
a = ap.parse_args()
b = json.loads(%r)
open(a.out, 'w', encoding='utf-8').write(json.dumps(b, ensure_ascii=False))
sys.exit(0)
""" % json.dumps(GOOD, ensure_ascii=False)

GEN_RC2 = """
import sys, argparse
ap = argparse.ArgumentParser(); ap.add_argument('--repo'); ap.add_argument('--out')
ap.parse_args(); sys.exit(2)
"""

GEN_BADBUNDLE = """
import json, sys, argparse
ap = argparse.ArgumentParser(); ap.add_argument('--repo'); ap.add_argument('--out')
a = ap.parse_args()
open(a.out, 'w', encoding='utf-8').write(json.dumps({'schema_version':'1.0','domains':{}}))
sys.exit(0)
"""

with tempfile.TemporaryDirectory() as td:
    # 1. 正常：候選檔驗證通過 → 原子替換
    r1 = mk_repo(Path(td) / "r1", GEN_OK)
    p = run(r1)
    out1 = r1 / "data" / "live_bundle.json"
    try:
        assert p.returncode == 0, f"rc={p.returncode}"
        assert out1.exists(), "未產生 bundle"
        assert json.loads(out1.read_text(encoding="utf-8"))["domains"].keys() == GOOD["domains"].keys()
        assert not (r1 / "data" / ".live_bundle.candidate.json").exists(), "候選檔殘留"
        assert "OK" in (r1 / "logs" / "live_bundle.log").read_text(encoding="utf-8")
        ok("1 正常路徑", "驗證通過→原子替換、候選檔清除、日誌 OK")
    except AssertionError as e:
        bad("1 正常路徑", str(e))

    # 2. 產生器 rc=2（全失敗）：正式 bundle 不變、候選檔清除、exit 0
    r2 = mk_repo(Path(td) / "r2", GEN_RC2)
    old = r2 / "data" / "live_bundle.json"
    old.write_text('{"keep":"old"}', encoding="utf-8")
    before = old.read_text(encoding="utf-8")
    p = run(r2)
    try:
        assert p.returncode == 0, f"wrapper 應 fail-open（rc={p.returncode}）"
        assert old.read_text(encoding="utf-8") == before, "舊 bundle 被動到"
        assert not (r2 / "data" / ".live_bundle.candidate.json").exists(), "候選檔殘留"
        assert "ERROR" in (r2 / "logs" / "live_bundle.log").read_text(encoding="utf-8")
        ok("2 產生失敗", "舊 bundle 原封不動、候選檔清除、ERROR 已記錄、exit 0")
    except AssertionError as e:
        bad("2 產生失敗", str(e))

    # 3. 候選檔結構不合法（domain 只有 0 個）：拒絕替換
    r3 = mk_repo(Path(td) / "r3", GEN_BADBUNDLE)
    out3 = r3 / "data" / "live_bundle.json"
    out3.write_text('{"keep":"old"}', encoding="utf-8")
    before = out3.read_text(encoding="utf-8")
    p = run(r3)
    try:
        assert p.returncode == 0
        assert out3.read_text(encoding="utf-8") == before, "不合格候選檔竟覆蓋正式 bundle"
        assert "驗證失敗" in (r3 / "logs" / "live_bundle.log").read_text(encoding="utf-8")
        ok("3 候選檔不合格", "驗證失敗→保留舊 bundle、日誌留痕")
    except AssertionError as e:
        bad("3 候選檔不合格", str(e))

    # 4. 找不到產生器：不寫任何檔、exit 0
    r4 = mk_repo(Path(td) / "r4", None)
    p = run(r4)
    try:
        assert p.returncode == 0
        assert not (r4 / "data").glob("*.json") or not any((r4 / "data").iterdir())
        assert "找不到" in (r4 / "logs" / "live_bundle.log").read_text(encoding="utf-8")
        ok("4 缺產生器", "不產生任何檔案、ERROR 記錄、exit 0")
    except AssertionError as e:
        bad("4 缺產生器", str(e))

print(f"\n{'='*56}\n{pass_n} PASS / {fail_n} FAIL")
sys.exit(1 if fail_n else 0)
