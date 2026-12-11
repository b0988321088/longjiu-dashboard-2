# -*- coding: utf-8 -*-
"""verify_performance_monthly.py — 「投資績效｜月度比較」防回歸閘門（唯讀）

驗收條件（使用者 2026-10-03 裁示）：
  A. 頁面每月數字 == performance_core 輸出（唯一真值來源）
  B. 7/8/9/10 月的分類**由 core 狀態決定**，不是前端人工判斷 → 以「突變測試」證明：
     把 core 輸出裡 8 月改成基準月、9 月改成歷史參考後重繪，頁面分區必須跟著變
  C. 累計只計「基準月之後且已完成」的月份；基準月／歷史參考／Baseline／進行中一律不列入
  D. HTML 內不得出現未經 core 產生的績效數字（禁止寫死）
  E. 儀表板按鈕存在、目標檔存在且在版控內
  F. Task 1+2 既有輸出零回歸（呼叫 tools/verify_performance_core_task12.py）

用法：python tools/verify_performance_monthly.py [--keep]
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

import build_performance_monthly as bpm  # noqa: E402
import performance_core as pc  # noqa: E402
import monthend_truth  # noqa: E402  # 2026-12-11：與 builder 同源（月底真值層）

PAGE = BASE / "performance_monthly.html"
NUM_RE = re.compile(r"[+-]?\d{1,3}(?:,\d{3})+")
fails: list[str] = []


def chk(cond: bool, label: str, detail: str = "") -> None:
    print(("  ✅ " if cond else "  ❌ ") + label + (f" — {detail}" if detail else ""))
    if not cond:
        fails.append(label)


def payload_of(html: str) -> dict:
    m = re.search(r'<script id="pm-data" type="application/json">(.*?)</script>', html, re.S)
    if not m:
        raise SystemExit("❌ 頁面缺少 pm-data payload（無法驗證）")
    return json.loads(m.group(1))


def main() -> int:
    keep = "--keep" in sys.argv
    html = PAGE.read_text(encoding="utf-8")
    print("== A. 頁面數字 == core 輸出 ==")
    snap = json.loads(bpm.SNAP.read_text(encoding="utf-8"))
    adjust = json.loads(bpm.ADJ.read_text(encoding="utf-8"))
    import sqlite3
    months = sorted(k for k in adjust if len(k) == 7 and k[4] == "-")
    import datetime as dt
    today = dt.date.today()
    db = sqlite3.connect(bpm.DB)
    try:
        # 2026-10-20：builder 改用「最新有效資料日 + 已登錄資金流」；重算必須同參數，
        # 否則 A 段會因「頁面多了 flow/asof 欄位」而誤判不一致。
        asof = pc.latest_asof(snap, db).get("asof") or today.isoformat()
        eff_today = dt.date.fromisoformat(asof)
        # 2026-11-01：頁面的「當月」＝ asof 月份（builder 用 eff_today），不是真實今天。
        # 跨月首日（如 11/1 週日、台股未開、asof 停在 10-29）時原本 append 真實當月 2026-11
        # → core 重算多一個月 → post_months 不同 → 假 FAIL 擋住整條產線。
        if eff_today.strftime("%Y-%m") not in months:
            months.append(eff_today.strftime("%Y-%m"))
        # 2026-12-11 P0：builder 自 12/10 起傳 monthend=monthend_truth.load()（期初改用月底真值），
        #   驗證器未同步 → 重算少一層 → 與頁面逐欄位不符（11 月 -577,777 vs -1,059,291）、
        #   並把頁面正確值誤判為「core 未產生的金額」，07:00 整條產線 false FAIL。
        #   驗證器必須與 builder 同參數，否則驗的是兩份不同口徑。
        fresh = pc.monthly_history(months, snap=snap, adjust_all=adjust, db=db,
                                   today=eff_today, asof=asof, monthend=monthend_truth.load())
    finally:
        db.close()
    fresh["balance"] = {k: snap.get(k) for k in
                        ("total_assets", "total_liabilities", "net_worth", "cash")}
    emb = payload_of(html)
    chk(json.dumps(emb, sort_keys=True) == json.dumps(fresh, sort_keys=True),
        "頁面內嵌資料 == core 重算（逐欄位）",
        f"{len(fresh['months'])} 個月")
    for m in fresh["months"]:
        shown = m["net"]
        txt = f"{shown:+,.0f}"
        chk(txt in html, f"{m['label']} 淨投資績效 {txt} 出現在頁面",
            f"role={m['role']} usable={m['usable']}")

    print("== B. 分類由 core 決定（突變測試）==")
    mut = json.loads(json.dumps(fresh))
    for m in mut["months"]:
        if m["month"] == "2026-08":
            m["role"], m["role_label"] = pc.ROLE_CAPITAL_BASELINE, pc.ROLE_LABEL[pc.ROLE_CAPITAL_BASELINE]
        if m["month"] == "2026-09":
            m["role"], m["role_label"] = pc.ROLE_REFERENCE, pc.ROLE_LABEL[pc.ROLE_REFERENCE]
    mut["baseline_month"] = "2026-08"
    orig = pc.monthly_history
    pc.monthly_history = lambda *a, **k: mut          # noqa: E731 — 只為重繪測試
    tmp = Path(tempfile.gettempdir()) / "verify_pm_mutation.html"
    try:
        bpm.build(today=today, out_path=tmp)
        mut_html = tmp.read_text(encoding="utf-8")
    finally:
        pc.monthly_history = orig
    if not keep and tmp.exists():
        tmp.unlink()
    # 2026-10-20：頁面改為判讀式分區，改用 data-zone 定位（不再依賴標題文字順序）
    base_card = mut_html.split('data-zone="baseline"')[1].split('data-zone="ref"')[0]
    ref_block = mut_html.split('data-zone="ref"')[1].split("</section>")[0]
    chk("2026/08" in base_card, "突變：基準月區跟著 core 改成 2026/08")
    chk("2026/09" in ref_block, "突變：9 月被移到歷史參考區（非寫死）")

    print("== C. 累計口徑 ==")
    acc = fresh["post_accum"]
    post_complete = [m for m in fresh["months"]
                     if m["role"] == pc.ROLE_POST_BASELINE and m["usable"] == pc.USE_COMPLETE]
    chk(acc["n"] == len(post_complete), "累計月數 == 基準後且完成的月數", f"n={acc['n']}")
    chk(acc["n"] == 0 or abs(acc["sum"] - sum(m["net"] for m in post_complete)) < 0.01,
        "累計金額 == 基準後完成月之和")
    excluded = [m["month"] for m in fresh["months"]
                if m["role"] in (pc.ROLE_LEGACY, pc.ROLE_REFERENCE, pc.ROLE_CAPITAL_BASELINE)]
    chk(all(m not in (fresh["post_months"]) for m in excluded),
        "基準月／歷史參考／Baseline 不列入基準後清單", ",".join(excluded))
    chk(sorted(set(fresh["post_months"])) == sorted(
        [m["month"] for m in fresh["months"] if m["role"] == pc.ROLE_POST_BASELINE]),
        "post_months 與 core 角色一致")

    print("== D. 無寫死數字 / 無前端月份判斷 ==")
    def _nums(o, acc):
        if isinstance(o, dict):
            for v in o.values():
                _nums(v, acc)
        elif isinstance(o, list):
            for v in o:
                _nums(v, acc)
        elif isinstance(o, (int, float)) and not isinstance(o, bool):
            acc.add(f"{o:+,.0f}")
            acc.add(f"{o:,.0f}")
        return acc

    core_nums = {x.lstrip("+-") for x in _nums(fresh, set())}
    # core 的文字欄位（如 src「國泰轉貸 1,200萬」）也可能含逗號數字 → 一併允許
    core_nums |= {n.lstrip("+-") for n in NUM_RE.findall(json.dumps(fresh, ensure_ascii=False))}
    # 報表另有「該月市值變化小計」（＝core rows 的 mkt 相加，屬 core 衍生物）→ 一併允許
    for m in fresh["months"]:
        s = sum(r["mkt"] for r in m["rows"])
        core_nums |= {f"{s:+,.0f}".lstrip("+-"), f"{s:,.0f}".lstrip("+-")}
    # 2026-11-25：本月對外單一口徑（2026-11-23 使用者定版）直接引用 data/drawdown_{ym}.json 的
    # caliber 區塊（帳面資產變化／帳務因素／實質市場變化）。該檔為產線計算層輸出（非手寫），
    # 併入白名單，避免合法來源被誤判為「core 未產生的金額」。
    for _f in sorted((BASE / "data").glob("drawdown_*.json")):
        try:
            _cal = json.loads(_f.read_text(encoding="utf-8")).get("caliber") or {}
            core_nums |= {x.lstrip("+-") for x in _nums(_cal, set())}   # 與 core 同格式（+,-,0f／,0f）
        except Exception:
            pass
    body = re.sub(r"<style\b[^>]*>.*?</style>", "", html, flags=re.S)   # CSS 色彩 tuple 非金額
    body = re.sub(r'<pre id="pm-data-json">.*?</pre>', "", body, flags=re.S)  # core 原始輸出區
    body = body.split('<script id="pm-data"')[0]
    stray = sorted({n for n in NUM_RE.findall(body) if n.lstrip("+-") not in core_nums})
    chk(not stray, "HTML 內沒有 core 未產生的金額", ",".join(stray[:6]))
    blocks = re.findall(r"<script\b[^>]*>.*?</script>", html, re.S)
    blob = "\n".join(b for b in blocks if 'id="pm-data"' not in b)
    chk("2026-0" not in blob and "2026/0" not in blob,
        "非資料 script 內沒有月份字串判斷", f"{len(blocks)} 個 script 區塊")
    chk("if(" not in blob, "inline script 無分支邏輯（純資料）")

    print("== E. 儀表板按鈕 ==")
    idx = (BASE / "index.html").read_text(encoding="utf-8")
    # 2026-12-04 修（07:00 產線連日 FAIL）：12/03 資訊架構整理把 31 顆按鈕收進 4 個 Hub，
    #   「績效」按鈕改指向 hub_performance.html，performance_monthly.html 成為 Hub 內連結
    #   → 仍要求 index.html 直接含該 href 會恆 FAIL。改驗「端到端可達」：首頁或績效 Hub 任一含連結。
    _hub_p = BASE / "hub_performance.html"
    _hub_txt = _hub_p.read_text(encoding="utf-8") if _hub_p.exists() else ""
    chk('href="performance_monthly.html"' in idx or "performance_monthly.html" in _hub_txt,
        "index.html 或績效 Hub 可達 performance_monthly.html（12/03 架構：績效收進 Hub）")
    chk(PAGE.exists(), "performance_monthly.html 存在")
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", "performance_monthly.html"],
                             cwd=str(BASE), capture_output=True).returncode == 0
    chk(tracked, "performance_monthly.html 已進版控（否則 Pages 404）")

    print("== F. 契約與發布閘門（F1–F4 分立；不互相冒充）==")
    # 2026-10-09（Phase 03，設計 v2 §2）：原 F 段以 1 個 chk 同時承擔
    #   ①封版契約 ②本輪範圍 ③環境健康度 → 跨任務／跨時間耦合。
    #   改為 4 個獨立斷言，各自判準與失敗原因；環境紅燈不再冒充 Task 1+2 回歸。
    sys.path.insert(0, str(BASE / "tools"))
    import argparse
    import perf_gate_contract as pgc
    _ap = argparse.ArgumentParser(add_help=False)
    _ap.add_argument("--baseline-sha", default=pgc.BASELINE_SHA)
    _ap.add_argument("--candidate", default="HEAD")
    _ap.add_argument("--allowed-files", default="")
    _ap.add_argument("--approval-ref", default="")
    _ap.add_argument("--deliverables", default="")
    _ap.add_argument("--snapshot", default="")
    _ap.add_argument("--approval-tree", default="")
    _ap.add_argument("--build-source", default="")
    # 2026-10-09（使用者裁決，方案 1：閘門作用域修正）
    #   F2／F4 屬「宣告發布批次」契約（範圍宣告、核准產物雜湊），日常產線並非發布批次
    #   → 沿用即恆 FAIL。以模式區分，但**預設為 publish（嚴格、全量 F1–F4）**：
    #   （a）未帶旗標者一律走嚴格路徑（fail-closed 預設）
    #   （b）模式由**可信任的呼叫端**（程式檔：受 pre-push 程式檔規則＋CIO 審查）
    #        明確決定，不得由待驗證的產物（資料／報表檔）自行宣告
    #   （c）呼叫端無法以模式切換規避「發布查核」：發布決策仍由 auto_push／pre-push
    #        的逐 commit 核准與範圍隔離把關，本閘門的 daily 模式不具備發布效力
    _ap.add_argument("--check-mode", default="publish", choices=("publish", "daily"))
    _a, _ = _ap.parse_known_args()
    _split = lambda s: [x.strip() for x in re.split(r"[,\n;]", s or "") if x.strip()]
    _ev = pgc.evaluate(
        baseline_sha=_a.baseline_sha,
        candidate=_a.candidate,
        allowed_files=_split(_a.allowed_files),
        approval_ref=_a.approval_ref,
        deliverables=_split(_a.deliverables),
        snapshot_path=Path(_a.snapshot) if _a.snapshot else None,
        approval_tree=_a.approval_tree,
        build_source=_a.build_source,
    )
    _MODE = (getattr(_a, "check_mode", "publish") or "publish").strip().lower()
    print("\n  閘門模式：" + _MODE + ("（發布批次：F1–F4 全量）" if _MODE == "publish"
          else "（日常產線：F1／F3＋A–E；F2／F4 改由發布步驟查核）"))
    for _k in ("f1", "f2", "f3", "f4"):
        _v = _ev[_k]
        # 2026-10-11（使用者裁決）：未過項原本只印「檢查標籤（證據）」，而標籤是**正面要求**
        #   （例：'封版契約檢查器 rc=0'）→ 讀起來像「它自己說 rc=0，卻被判 ❌」的自我矛盾
        #   （10/11 07:00 實踩：使用者據此判為閘門誤報，實際那 2 條檢查真的 FAIL）。加「未過」前綴消歧義。
        _bad = ["未過「" + c["label"] + "」" + (f"：{c['detail']}" if c["detail"] else "")
                for c in _v["checks"] if not c["ok"]]
        if _MODE == "daily" and _k in ("f2", "f4"):
            print(f"  ⏭ {_k.upper()} {_v['name']}：N/A（非發布批次，改由發布步驟查核）→ 本次不計入 FAIL")
            continue
        chk(_v["ok"], f"{_k.upper()} {_v['name']}",
            ("；".join(_bad) if _bad else "全部通過")[:300])
    _tc, _env = _ev["task_contract"], _ev["environment"]
    if _MODE == "daily":
        print("\n  【任務契約｜發布必要條件】N/A（日常產線模式）  "
              + f"F1={'PASS' if _tc['members']['F1'] else 'FAIL'}"
              + "（F2／F4 僅於發布批次判定）")
    else:
        print("\n  【任務契約｜發布必要條件】" + ("PASS" if _tc["ok"] else "FAIL") + "  "
              + " ".join(f"{k}={'PASS' if v else 'FAIL'}" for k, v in _tc["members"].items()))
    print("  【環境健康度｜獨立呈現】" + ("PASS" if _env["ok"] else "FAIL")
          + f"（F3；快照外紅燈 {len(_ev['f3'].get('new_fails') or [])} 條"
          + f"／範圍類 {len(_ev['f3'].get('scope_class') or [])} 條）")
    for _n in (_ev["f3"].get("new_fails") or []):
        print("      ・F3 快照外紅燈（不計入 Task 1+2 回歸）：" + _n)
    for _n in (_ev["f3"].get("scope_class") or []):
        print("      ・F3 範圍類紅燈（獨立呈現，未濾除）：" + _n)

    total = 12 + len(fresh["months"]) + 14
    print(f"\n=== 月度比較閘門：{'PASS' if not fails else 'FAIL'}（FAIL {len(fails)}）===")
    for f in fails:
        print("  - " + f)
    _tcf = [f for f in fails if f[:2] in ("F1", "F2", "F4")]
    _envf = [f for f in fails if f[:2] == "F3"]
    print(f"  分類：任務契約 {len(_tcf)} 條｜環境健康度 {len(_envf)} 條"
          f"｜A–E {len(fails) - len(_tcf) - len(_envf)} 條")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
