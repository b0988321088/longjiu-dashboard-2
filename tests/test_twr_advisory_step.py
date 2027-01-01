#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_twr_advisory_step.py — TWR 顧問式檢查的回歸測試

驗的是使用者 2026-12-02 的裁決，不是「程式跑得動」：
  ① PASS 情境：三處同值 → 顧問式 rc=0。
  ② WARN 情境（頁面過期／值不一致）→ 顧問式 rc=0 且留診斷紀錄；strict 才 rc=1。
  ③ P0 情境（核心真值算不出來）→ 兩種模式都 rc=3。
  ④ sync_all.run_steps 語意：advisory 步驟 rc=1 不阻斷、後續步驟照跑；
     advisory 步驟 rc=3 才中斷；一般步驟失敗仍 fail-closed（既有 P0 機制不受影響）。

用法：python tests/test_twr_advisory_step.py   （rc 0=PASS，1=FAIL）
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

FAILED: list[str] = []


def check(cond: bool, label: str, extra: str = "") -> None:
    if cond:
        print(f"  ✅ {label}")
    else:
        print(f"  ❌ {label}" + (f"｜{extra}" if extra else ""))
        FAILED.append(label)


def _load_checker():
    spec = importlib.util.spec_from_file_location(
        "twr_consistency_check", BASE / "scripts" / "check_twr_consistency.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_checker(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(BASE / "scripts" / "check_twr_consistency.py"), *args],
                          cwd=str(BASE), capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def main() -> int:
    mod = _load_checker()

    canon = mod._canonical()
    _early = canon.get("twr_pct") is None and (canon.get("days") or 0) < 2
    if _early:
        print("\n[1] 月初（估值日<2）→ TWR 未形成：result=NA、rc=0（2027-01-01 修，不再誤報 WARN）")
        r = _run_checker("--advisory", "--no-record")
        check(r.returncode == 0, "顧問式 rc=0", f"rc={r.returncode}")
        check("結果：NA" in r.stdout, "輸出標示 NA", r.stdout[-200:])
        check(r.stdout.count("⏭") >= 3, "三項檢查皆判 SKIP", r.stdout[-200:])
        print("\n[2] ⏭ 月初估值日不足 2 天 → WARN 注入（需 canonical TWR）不適用，略過")
    else:
        print("\n[1] PASS：真實產物三處同值 → 顧問式 rc=0")
        r = _run_checker("--advisory", "--no-record")
        check(r.returncode == 0, "顧問式 rc=0", f"rc={r.returncode} out={r.stdout[-300:]}")
        check("PASS" in r.stdout, "輸出標示 PASS", r.stdout[-200:])

        print("\n[2] WARN：注入過期績效頁（TWR 差 0.1pp）")
        twr = canon.get("twr")
        check(twr is not None, "canonical TWR 可取得")
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            stale = tdp / "perf_stale.html"
            payload = {"months": [{"month": canon["ym"], "asof": canon["asof"],
                                   "twr": {"twr": (twr or 0) + 0.001, "reliable": True}}],
                       "baseline_month": canon["ym"], "post_months": [], "reference_months": []}
            stale.write_text('<html><script>const D = ' + json.dumps(payload) + ';</script></html>',
                             encoding="utf-8")

            rec = tdp / "rec"
            w = _run_checker("--perf-html", str(stale), "--advisory", "--record-dir", str(rec))
            check(w.returncode == 0, "顧問式 WARN → rc=0（不阻斷）", f"rc={w.returncode}")
            check("WARN" in w.stdout, "輸出標示 WARN", w.stdout[-300:])
            recfile = rec / "twr_consistency_latest.json"
            check(recfile.exists(), "已產生診斷紀錄 twr_consistency_latest.json")
            if recfile.exists():
                d = json.loads(recfile.read_text(encoding="utf-8"))
                check(d.get("result") == "WARN", "紀錄 result=WARN", str(d.get("result")))
                check(d.get("canonical", {}).get("twr_pct") is not None, "紀錄保留 canonical")
                check(d.get("values", {}).get("perf_page", {}).get("twr_pct") is not None,
                      "紀錄保留績效頁數值")
                check(d.get("values", {}).get("daily_page", {}).get("ret_pct") is not None,
                      "紀錄保留日報數值")
                check(d.get("diff_pp") is not None and abs(d["diff_pp"]) > 0.005,
                      "紀錄保留差異值 diff_pp", str(d.get("diff_pp")))
                check(str(d.get("canonical", {}).get("asof"))[:10] == str(canon["asof"])[:10],
                      "紀錄保留 asof")

            s = _run_checker("--perf-html", str(stale), "--no-record")
            check(s.returncode == 1, "strict 模式 WARN → rc=1（要硬擋時仍擋得住）", f"rc={s.returncode}")

    print("\n[3] P0：核心真值算不出來 → rc=3（兩種模式一致）")
    orig = mod._canonical

    def _boom():
        raise RuntimeError("snapshot 讀取失敗（測試注入）")

    mod._canonical = _boom
    old_argv = sys.argv[:]
    try:
        for mode in (["--advisory", "--no-record"], ["--no-record"]):
            sys.argv = ["check_twr_consistency.py", *mode]
            rc = mod.main()
            check(rc == 3, f"P0 rc=3（{' '.join(mode)}）", f"rc={rc}")
    finally:
        sys.argv = old_argv
        mod._canonical = orig

    print("\n[4] sync_all.run_steps 語意")
    import sync_all

    py = sys.executable
    ok, ran = sync_all.run_steps([("a1", f'"{py}" -c "import sys;sys.exit(1)"', "advisory"),
                                  ("a2", f'"{py}" -c "print(1)"')])
    check(ok is True and ran == 2, "advisory rc=1 不阻斷、後續仍執行", f"ok={ok} ran={ran}")

    ok, ran = sync_all.run_steps([("p0", f'"{py}" -c "import sys;sys.exit(3)"', "advisory"),
                                  ("never", f'"{py}" -c "print(2)"')])
    check(ok is False and ran == 1, "advisory 宣告 P0(rc=3) 才中斷", f"ok={ok} ran={ran}")

    ok, ran = sync_all.run_steps([("hard", f'"{py}" -c "import sys;sys.exit(1)"'),
                                  ("never", f'"{py}" -c "print(3)"')])
    check(ok is False and ran == 1, "一般步驟失敗仍 fail-closed（既有機制不受影響）",
          f"ok={ok} ran={ran}")

    ok, ran = sync_all.run_steps([("ok1", f'"{py}" -c "print(4)"'),
                                  ("ok2", f'"{py}" -c "print(5)"')])
    check(ok is True and ran == 2, "一般步驟全過 → ok", f"ok={ok} ran={ran}")

    print("\n[5] 排程入口接線（regenerate_report.py 9c2b）")
    import io

    regen = (BASE / "regenerate_report.py").read_text(encoding="utf-8").splitlines()

    def _line_no(pred):
        return next((i for i, l in enumerate(regen) if pred(l)), None)

    i_month = _line_no(lambda l: "build_performance_monthly.py" in l)
    i_twr = _line_no(lambda l: l.startswith("# 9c2b."))
    i_next = _line_no(lambda l: l.startswith("# 9c3."))
    i_cmd = _line_no(lambda l: "check_twr_consistency.py --advisory" in l)
    check(i_twr is not None and i_cmd is not None, "regenerate_report 內含 TWR advisory 呼叫",
          f"9c2b={i_twr} cmd={i_cmd}")
    check(i_month is not None and i_twr is not None and i_month < i_twr,
          "順序：月報重產在前、TWR 檢查在後", f"月報={i_month} TWR={i_twr}")
    check(i_next is not None and i_twr is not None and i_twr < i_next,
          "位置：接在 9c2 月報段之後（9c3 之前）", f"TWR={i_twr} 9c3={i_next}")
    _blk = "\n".join(regen[i_twr:i_next])
    check("tools.advisory_step" in _blk, "使用 tools.advisory_step（WARN 不阻斷）", "")
    check('sys.exit(3)' in _blk, "P0（rc=3）才中止本輪", "")
    _sa = (BASE / "sync_all.py").read_text(encoding="utf-8")
    check("check_twr_consistency.py --advisory" in _sa, "sync_all 原有整合保留（未被移除）", "")

    print("\n" + ("✅ 全部 PASS" if not FAILED else f"❌ FAIL（{len(FAILED)} 項）：" + "、".join(FAILED)))
    return 1 if FAILED else 0


if __name__ == "__main__":
    os.chdir(BASE)
    sys.exit(main())
