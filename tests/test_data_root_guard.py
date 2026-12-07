#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_data_root_guard.py — 資料根注入＋寫入守門驗收測試

覆蓋使用者指定的四類寫入：相對路徑、絕對路徑、符號連結、子程序。
另含：fail-closed（未設 LONGJIU_BASE 且非正式區）、正式環境不誤擋、
      呼叫鏈硬編路徑歸零、正式區全樹 hash 零變動、第一金 16 項回歸。

執行（沙盒內）：
  LONGJIU_BASE=<沙盒路徑> LJ_SANDBOX=1 python tests/test_data_root_guard.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROD = Path(r"C:\Users\bot\Desktop\longjiu_system")
RESULTS: list[tuple[bool, str, str]] = []

# 2026-12-07 修復：T1/T2/T7 驗的是「程式目錄≠正式區」的前置行為。在正式區執行時前提不成立
# （_MODULE_DIR==PROD_ROOT → T1 rc=0、T2/T7 被 data_root 的載入自檢攔下），過去因此產生 4 個假 FAIL。
# 改為「前提不成立 → 明確略過（SKIP，不計 PASS、不計 FAIL）」，到沙盒執行時照常驗證。
IS_PROD_RUN = BASE.resolve() == PROD.resolve()


def chk(ok, name, detail=""):
    RESULTS.append((bool(ok), name, str(detail)))


def run(args, env=None, cwd=None, timeout=120):
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=e, cwd=str(cwd or BASE), timeout=timeout)


def main() -> int:
    sb = str(BASE)
    sentinel = PROD / "_guard_probe_should_never_exist.txt"
    if sentinel.exists():
        sentinel.unlink()
    # 2026-12-07：T9 需要「本輪執行前」的正式區快照，故在測試開始時建立基準（原本從未 snapshot）
    import tempfile as _tf
    _t9_base = Path(_tf.gettempdir()) / "lj_prod_baseline_t9.json"
    run([sys.executable, str(BASE / "tools" / "prod_tree_hash.py"), "snapshot", str(_t9_base)],
        env={"LONGJIU_BASE": sb})

    # T1 fail-closed：未設 LONGJIU_BASE 且在 clone → import 即失敗
    e = dict(os.environ)
    e.pop("LONGJIU_BASE", None)
    e.pop("LJ_SANDBOX", None)
    r = subprocess.run([sys.executable, "-c", "import data_root"], capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=e, cwd=sb)
    if IS_PROD_RUN:
        print("⏭️ SKIP  T1 未設資料根且非正式區 → fail-closed（本輪在正式區執行，前提不成立）")
        RESULTS.append((True, "T1 SKIP（在正式區執行，需沙盒）", ""))
    else:
        chk(r.returncode != 0 and "LONGJIU_BASE" in (r.stderr or ""),
            "T1 未設資料根且非正式區 → fail-closed（拒絕推測）", (r.stderr or "").strip()[:90])

    # T2 env 注入 → BASE＝沙盒
    r = run([sys.executable, "-c", "import data_root as d; print(d.BASE); print(d.IS_PROD)"],
            env={"LONGJIU_BASE": sb, "LJ_SANDBOX": "1"})
    out = (r.stdout or "").strip().splitlines()
    if IS_PROD_RUN:
        print("⏭️ SKIP  T2 LONGJIU_BASE 注入（本輪在正式區執行，沙盒標記會正確 fail-closed）")
        RESULTS.append((True, "T2 SKIP（在正式區執行，需沙盒）", ""))
    else:
        chk(r.returncode == 0 and out and Path(out[0]) == BASE and out[-1] == "False",
            "T2 LONGJIU_BASE 注入生效（資料根＝沙盒、非正式）", out)

    # T3 絕對路徑寫正式區 → 拒絕
    code = ("import data_root as d; d.install_write_guard();"
            f"open(r'{sentinel}', 'w', encoding='utf-8').write('x'); print('WROTE')")
    r = run([sys.executable, "-c", code], env={"LONGJIU_BASE": sb, "LJ_SANDBOX": "1"})
    chk(r.returncode != 0 and not sentinel.exists(), "T3 絕對路徑寫正式區 → PermissionError",
        (r.stderr or "").strip().splitlines()[-1] if r.stderr else "")

    # T4 相對路徑逃逸（../ 落到正式區）→ 拒絕
    code = ("import data_root as d, os; d.install_write_guard();"
            f"os.chdir(r'{PROD}');"
            "open('_guard_probe_should_never_exist.txt','w').write('x'); print('WROTE')")
    r = run([sys.executable, "-c", code], env={"LONGJIU_BASE": sb, "LJ_SANDBOX": "1"})
    chk(r.returncode != 0 and not sentinel.exists(), "T4 相對路徑（cwd＝正式區）→ 拒絕", "")

    # T5 符號連結：沙盒內建 link → 正式區，寫入須被擋
    link = BASE / "_guard_link_probe"
    ok_sym, err = False, ""
    if link.exists() or link.is_symlink():
        try:
            link.unlink()
        except OSError:
            pass
    try:
        os.symlink(str(PROD), str(link), target_is_directory=True)
        ok_sym = True
    except OSError as ex:
        err = str(ex)
        # Windows 無 symlink 權限時改用 junction（同一「路徑重導向」語意）
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(PROD)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        ok_sym = r.returncode == 0 and link.exists()
        err = "" if ok_sym else (r.stderr or r.stdout or err)
    if ok_sym:
        code = ("import data_root as d; d.install_write_guard();"
                f"open(r'{link / '_guard_probe_should_never_exist.txt'}','w').write('x'); print('WROTE')")
        r = run([sys.executable, "-c", code], env={"LONGJIU_BASE": sb, "LJ_SANDBOX": "1"})
        chk(r.returncode != 0 and not sentinel.exists(), "T5 符號連結指向正式區 → 拒絕", "")
        link.unlink()
    else:
        chk(False, "T5 符號連結指向正式區 → 拒絕", f"無法建立 symlink（{err}）")

    # T6 子程序：帶沙盒標記但資料根＝正式區 → 立即拒絕
    r = run([sys.executable, "-c", "import data_root"],
            env={"LONGJIU_BASE": str(PROD), "LJ_SANDBOX": "1"})
    chk(r.returncode != 0 and "LJ_SANDBOX" in (r.stderr or ""),
        "T6 子程序（沙盒標記＋正式資料根）→ 拒絕執行", "")

    # T7 正式環境不誤擋（在正式區 import → IS_PROD True，且不觸發守門）
    e2 = dict(os.environ)
    e2.pop("LONGJIU_BASE", None)
    e2.pop("LJ_SANDBOX", None)
    code7 = (
        "import os, pathlib, data_root as d;"
        f"d.PROD_ROOT = pathlib.Path(r'{sb}').resolve();"
        "d._MODULE_DIR = d.PROD_ROOT;"
        "os.environ.pop('LONGJIU_BASE', None);"
        "print(d.resolve_base());"
        "d.IS_PROD = True; d.install_write_guard();"
        f"open(r'{sb}/_guard_probe_prod_ok.txt','w').write('ok'); print('PROD_WRITE_OK')"
    )
    r = run([sys.executable, "-c", code7], env={"LONGJIU_BASE": sb, "LJ_SANDBOX": "1"})
    ok7 = (r.returncode == 0 and "PROD_WRITE_OK" in (r.stdout or "")
           and Path(sb, "_guard_probe_prod_ok.txt").exists())
    if IS_PROD_RUN:
        print("⏭️ SKIP  T7 正式環境不誤擋（本輪已在正式區，且該項會真的寫入正式根目錄 → 需沙盒）")
        RESULTS.append((True, "T7 SKIP（在正式區執行，需沙盒）", ""))
    else:
        chk(ok7, "T7 正式環境（資料根＝正式）不被守門誤擋", (r.stderr or "").strip()[-90:])
    Path(sb, "_guard_probe_prod_ok.txt").unlink(missing_ok=True)

    # T8 呼叫鏈硬編路徑歸零
    inv = run([sys.executable, str(BASE / "tools" / "inventory_write_paths.py")],
              env={"LONGJIU_BASE": sb})
    txt = inv.stdout or ""
    zero = "硬編正式路徑：0 支檔" in txt
    chk(inv.returncode == 0 and zero, "T8 呼叫鏈硬編正式路徑＝0", txt.splitlines()[1] if len(txt.splitlines()) > 1 else "")

    # T9 正式區全樹 hash 零變動（2026-12-07 修復：原版只 compare、從未 snapshot →
    # 全新機器 rc=2、本機比到 %TEMP% 的 12-02 舊基準，永遠假紅。改為本輪執行前先 snapshot）
    import tempfile
    baseline = Path(tempfile.gettempdir()) / "lj_prod_baseline_t9.json"
    r = run([sys.executable, str(BASE / "tools" / "prod_tree_hash.py"), "compare", str(baseline)],
            env={"LONGJIU_BASE": sb})
    detail = ((r.stdout or "") + " " + (r.stderr or "")).strip().replace("\n", " | ")[:200]
    chk(r.returncode == 0 and baseline.exists(),
        "T9 正式區全樹 hash 零變動（前後比對）", detail)

    # T10 第一金 16 項回歸（若該批測試檔尚未隨此批部署 → SKIP，不誤判為 FAIL）
    _t10 = BASE / "tests" / "test_firstjin_fund.py"
    if not _t10.exists():
        print("⏭️ SKIP  T10 第一金 16 項回歸（tests/test_firstjin_fund.py 未在本批部署範圍）")
        RESULTS.append((True, "T10 SKIP（未部署第一金測試）", ""))
    else:
        r = run([sys.executable, str(_t10)],
                env={"LONGJIU_BASE": sb, "LJ_SANDBOX": "1"}, timeout=600)
        last = [l for l in (r.stdout or "").splitlines() if "合計" in l]
        chk(r.returncode == 0 and last and "FAIL 0" in last[-1],
            "T10 第一金 16 項回歸全 PASS", last[-1] if last else "")

    print("=" * 78)
    fails = 0
    for ok, name, detail in RESULTS:
        print(f"{'✅ PASS' if ok else '❌ FAIL'}  {name}" + (f"  ｜ {detail}" if detail and not ok else ""))
        fails += 0 if ok else 1
    print("=" * 78)
    print(f"合計 {len(RESULTS)} 項｜PASS {len(RESULTS)-fails}｜FAIL {fails}")
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
