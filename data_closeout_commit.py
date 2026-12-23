#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""data_closeout_commit.py — 22:38 收尾自動提交（2026-10-22 建立）

## 為什麼需要這支
21:30 美股緊急應變、21:34-21:40 的夜間產線（日報／macro_regime／
performance_monthly／work_log／snapshot）產出的檔案，常常沒有被任何 job 的
提交範圍涵蓋：
  1. 22:30 費用日結的 commit 只帶 cost 三檔 → 其餘留在工作區
  2. emergency_report_*.html 由 21:30 job 自行 commit，但常在儀表板重產之後
     才產出，或根本沒被 add → index.html 連結指向未入庫檔案 → Pages 404
結果：每晚 22:40 closeout 必亮 ❌，且線上按鈕 404 直到有人手動補。

## 本腳本只做一件事
把「今日該入庫但還沒入庫的資料／報表」提交並推送。

邊界（刻意的）：
- 只收資料／報表副檔名；程式檔一律跳過（交給 CIO 審查通道，不夾帶）
- 未被 index.html 連結的暫存／備份（_bak_*、site/、logs/、__pycache__…）不收
- 上手術台前若已有未推送 commit（別班卡住）→ 不提交，直接 fail-loud
  （2026-12-24 使用者核准第 1 項：清單內「刻意保留、待發布授權」的 commit
  （.git/PENDING_RELEASE.json）不算卡住 → 判「待發布授權」、正常結束 rc=0；
  不在清單的 commit 仍 fail-loud rc=1。未推佇列事實每輪刷新到
  .git/PENDING_RELEASE.status.json；不推送、不改任何既有 commit。）
- 沒事可做 → 完全靜默（no_agent cron 空輸出＝不推送）
- 失敗 → 印出原因並 exit 1（由 22:40 closeout 接手）

## 用法
    python data_closeout_commit.py --dry-run    # 只印計畫，不改任何東西
    python data_closeout_commit.py              # 提交＋推送（成功靜默）
    python data_closeout_commit.py --verbose    # 成功也印摘要
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent
TARGET_BRANCH = "clean-main"
MAX_FILES = 200  # 超過即中止：寧可漏提交，也不要一次掃錯整棵樹

CODE_EXT = {
    ".py", ".sh", ".bash", ".bat", ".ps1", ".cmd", ".toml", ".yml", ".yaml",
    ".js", ".ts", ".sql", ".githooks",
}
DATA_EXT = {
    ".json", ".jsonl", ".csv", ".html", ".htm", ".md", ".txt",
    ".png", ".jpg", ".jpeg", ".webp", ".svg", ".db",
}
# 目錄前綴（正規化為 / 之後比對）
EXCLUDE_DIR_PREFIX = (
    "_bak", "site/", "logs/", "__pycache__/", ".hermes/", ".git/",
    "hunter_cache/", ".archive/", ".bak-", "reviews/", "hermes/",
)
# 檔名前綴（截圖／驗證殘檔等）
EXCLUDE_NAME_PREFIX = (
    "_bak", "_conv_img", "_crop", "_dash", "_final", "_fullpage",
    "_frames", "_chk", "_ab_", "remote_index",
)
EXCLUDE_EXACT = {"index_template.html"}

# 2026-12-24 使用者裁決：時間戳不構成資料變更（見 _is_timestamp_only）
_VOLATILE_KEYS = {
    "bundle_generated_at", "generated_at", "written_at", "updated_at",
    "checked_at", "heartbeat_at", "refreshed_at", "computed_at",
}
_DERIVED_RECEIPT_KEYS = {"sha256", "bytes"}


def _setup_stdout() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def git(*args: str, check: bool = False, timeout: int = 180):
    # 2026-12-05（INC-190 同型根除）：`-c core.quotepath=false` → 中文檔名不被轉義。
    #   本檔以 splitlines() 收集 `--name-only` / `ls-files`，被 quote 的檔名會讓
    #   is_data_file() 判型失敗 → 該檔永遠不進收尾提交（線上 404）。
    r = subprocess.run(
        ["git", "-c", "core.quotepath=false", *args], cwd=str(REPO), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=timeout,
    )
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失敗：{(r.stderr or r.stdout).strip()}")
    return r


def _norm(p: str) -> str:
    p = p.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def is_data_file(path: str) -> bool:
    """資料／報表才收；程式檔與暫存備份一律跳過。"""
    norm = _norm(path)
    p = Path(norm)
    ext = p.suffix.lower()
    if ext in CODE_EXT or ext not in DATA_EXT:
        return False
    if p.name in EXCLUDE_EXACT:
        return False
    if norm.startswith(EXCLUDE_DIR_PREFIX):
        return False
    if p.name.startswith(EXCLUDE_NAME_PREFIX):
        return False
    return True


def linked_targets() -> set[str]:
    """今日正式交付物＝index.html 連結 ∪ 今日報表內的當日連結（單一判準）。

    2026-11-10 修正：原本只讀 index.html。但台股版緊急報告只被「當日日報」連到，
    而且寫成 Pages 絕對 URL → 永遠掃不到 → 每晚漏收、線上 404，隔天早上才手動補
    （2026-11-06 手動入庫、11-09 隔天 10:57 補、11-10 再次漏收）。
    判準收斂到 `links_config.today_deliverable_links()`，與 22:40 稽核共用同一份定義。
    """
    import links_config as _links_cfg

    return set(_links_cfg.today_deliverable_links(str(REPO)))


def _index_only_links() -> set[str]:
    """舊行為（僅 index.html 的相對連結）：保留作對照與回退，不參與正式判定。"""
    idx = REPO / "index.html"
    if not idx.exists():
        return set()
    html = idx.read_text(encoding="utf-8", errors="replace")
    out: set[str] = set()
    for u in re.findall(r'href="([^"]+)"', html):
        u = u.split("#")[0].split("?")[0].strip()
        while u.startswith("./"):
            u = u[2:]
        if not u or u.startswith(("http", "mailto", "javascript:", "#")):
            continue
        if u.endswith("/"):
            continue
        out.add(u)
    return out


def collect() -> tuple[list[str], list[str], list[str]]:
    """回傳 (全部候選, 已追蹤修改, 未入庫但被今日報表連結的正式報表)。"""
    modified = set(git("diff", "--name-only").stdout.splitlines())
    modified |= set(git("diff", "--cached", "--name-only").stdout.splitlines())
    untracked = set(git("ls-files", "--others", "--exclude-standard").stdout.splitlines())
    linked = linked_targets()

    tracked_pick = sorted(p for p in modified if is_data_file(p))
    # 正式報表：本機存在、被今日報表連結、卻完全不在版控 → 線上必然 404
    published = set(git("ls-files").stdout.splitlines())
    missing_reports = sorted(
        p for p in untracked
        if p in linked and p not in published and is_data_file(p)
    )
    # 2026-12-18 修（連續兩天補檔：12/16 market_squeeze_2026-12-16.html、12/17 market_squeeze_2026-12-17.html
    # ＋ emergency_taiex_report_2026-12-17.html）：allowlist 有條目、版控沒有 → 次日 07:00 push 被
    # 「allowlist 有條目未入庫」閘門整站拒推。成因＝檔名日期是 T-1、被 T 的日報表連結 →
    # today_deliverable_links(date_str=T-1) 掃不到。收尾時改以 allowlist 為第二判準補收。
    allow: set[str] = set()
    try:
        allow = {
            ln.strip() for ln in (REPO / "scripts" / "pages_allowlist.txt").read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        }
    except OSError:
        pass
    allow_missing = sorted(p for p in untracked if p in allow and is_data_file(p))
    gap = sorted(set(missing_reports) | set(allow_missing))
    return sorted(set(tracked_pick) | set(gap)), tracked_pick, gap


def _heartbeat_stale() -> bool:
    """心跳是否落後當前真值（snapshot 比心跳檔新 → 該重驗）。"""
    hb = REPO / "data" / "verifier_heartbeat.json"
    snap = REPO / "snapshot.json"
    try:
        if not hb.exists():
            return True
        return snap.stat().st_mtime > hb.stat().st_mtime + 1.0
    except Exception:  # noqa: BLE001
        return True


def _refresh_heartbeat() -> None:
    """提交前把驗證器心跳跑到最新（2026-12-02 修：22:45 收工檢查每晚結構性 ❌）。

    事故：22:38 收尾提交後 snapshot 仍被改寫（淨值日／保單說明），22:45 收工檢查讀到
    舊心跳 → 判定「心跳版本落後於 snapshot」。契約不變：closeout_check 步驟⑧ 仍只讀
    data/verifier_heartbeat.json、不重跑驗證器（2026-10-05 責任分離裁決）；本函式只
    負責「在收尾提交前把心跳對齊當前真值」，讓 22:45 讀到的 PASS 對應當前版本。
    僅在 snapshot 比心跳新時執行 → 無資料變更的晚上維持靜默、不多造 commit。
    """
    if not _heartbeat_stale():
        return
    r = subprocess.run(
        [sys.executable, str(REPO / "tools" / "run_verifier_heartbeat.py")],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=600,
    )
    tail = ((r.stdout or "") + (r.stderr or "")).strip().splitlines()
    print("[HEARTBEAT] " + (tail[-1] if tail else f"rc={r.returncode}"))


def _has_cio_record(sha: str) -> bool:
    """commit 是否已落審查紀錄（.git/CIO_APPROVED 以 tree/commit 逐筆綁定）。

    2026-12-04 事故：本腳本原本只印「不是本腳本產生的」，無法判斷是哪一顆卡住、
    為什麼卡住。程式檔缺紀錄時 pre-push 閘門會擋下整段 range，下游每一顆都推不出去。
    """
    p = REPO / ".git" / "CIO_APPROVED"
    if not p.exists():
        return False
    try:
        txt = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    s = (sha or "").strip()
    return bool(s) and (s in txt or s[:12] in txt or s[:8] in txt)


def unpushed_count() -> int:
    r = git("rev-list", "--count", f"origin/{TARGET_BRANCH}..HEAD")
    try:
        return int((r.stdout or "0").strip() or 0)
    except ValueError:
        return 0


def _declared_pending() -> tuple[set[str], dict]:
    """使用者宣告「刻意保留、待發布授權」的 commit 清單（.git/PENDING_RELEASE.json）。

    2026-12-24 使用者核准第 1 項：6 顆未推 commit 刻意保留，cron 不得自動推送，
    22:38 收尾提交遇此情況判「待發布授權」並正常結束（rc=0）。
    清單缺席／壞檔 → 回空集合（fail-closed：回到原本拒動 rc=1 的行為）。
    """
    try:
        doc = json.loads((REPO / ".git" / "PENDING_RELEASE.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return set(), {}
    commits = {str(s).strip() for s in (doc.get("commits") or []) if str(s).strip()}
    return commits, doc


def pending_release_status() -> dict:
    """未推佇列分類（唯讀 git，不 fetch、不 stage、不 commit、不 push）。

    使用者 2026-12-24 建議的待發布清單欄位：未發布顆數／最早待發布時間／
    是否含程式與已上線檔案變更／CIO 紀錄／是否有未宣告 commit。
    每輪刷新 .git/PENDING_RELEASE.status.json（正式清單在 PENDING_RELEASE.json，不被本函式改寫）。
    """
    rows = git("log", "--format=%H%x09%ci%x09%s",
               f"origin/{TARGET_BRANCH}..HEAD").stdout.strip().splitlines()
    declared, doc = _declared_pending()

    allow: set[str] = set()
    try:
        allow = {
            ln.strip() for ln in (REPO / "scripts" / "pages_allowlist.txt")
            .read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        }
    except OSError:
        pass

    items: list[dict] = []
    unknown: list[str] = []
    public_touched: set[str] = set()
    for row in rows:
        parts = row.split("\t")
        if len(parts) < 3:
            continue
        sha, cdate, subj = parts[0], parts[1], parts[2]
        files = [p.strip() for p in git("show", "--pretty=format:", "--name-only", sha)
                 .stdout.splitlines() if p.strip()]
        code = sorted({p for p in files if Path(p).suffix.lower() in CODE_EXT})
        public_touched |= {p for p in files if _norm(p) in allow}
        is_decl = sha in declared
        if not is_decl:
            unknown.append(sha)
        items.append({
            "sha": sha,
            "date": cdate,
            "subject": subj[:80],
            "declared_pending": is_decl,
            "code_files": len(code),
            "data_files": len({p for p in files if Path(p).suffix.lower() in DATA_EXT}),
            "has_cio_record": _has_cio_record(sha),
        })

    earliest = ""
    if items:
        earliest = git("log", "--reverse", "--format=%ci",
                       f"origin/{TARGET_BRANCH}..HEAD").stdout.strip().splitlines()[:1]
        earliest = earliest[0] if earliest else ""

    out = {
        "schema": "pending_release_status_v1",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "target_branch": TARGET_BRANCH,
        "ahead_count": len(items),
        "declared_pending_count": sum(1 for i in items if i["declared_pending"]),
        "undeclared_commits": unknown,
        "earliest_pending_at": earliest,
        "latest_pending_at": items[0]["date"] if items else "",
        "contains_code_commits": [i["sha"][:8] for i in items if i["code_files"]],
        "touches_published_files": sorted(public_touched)[:40],
        "all_have_cio_record": bool(items) and all(i["has_cio_record"] for i in items),
        "emergency_release_needed": None,
        "emergency_release_note": "需人工判定：本檔只記錄事實，不自動判定緊急發布",
        "paging_blocked": (REPO / ".git" / "PUSH_HOLD").exists(),
        "declared_reason": doc.get("reason"),
        "declared_at": doc.get("declared_at"),
        "commits": items,
    }
    try:
        (REPO / ".git" / "PENDING_RELEASE.status.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass
    out["unknown"] = unknown  # 內部用（不寫檔）
    return out


def _strip_volatile(obj):
    """遞迴移除「產生時間」類欄位（只比實質內容，2026-12-24 使用者裁決）。"""
    if isinstance(obj, dict):
        return {k: _strip_volatile(v) for k, v in obj.items() if k not in _VOLATILE_KEYS}
    if isinstance(obj, list):
        return [_strip_volatile(v) for v in obj]
    return obj


def _is_timestamp_only(path: str) -> bool:
    """該檔相對 HEAD 是否「只有時間戳（與其衍生欄位）變動」。

    2026-12-24 使用者裁決（第二種方式）：只有實質內容變化才納入提交；
    refresh_live_bundle 每次只換 bundle_generated_at／written_at（＋由此重算的
    sha256／bytes）不得產生新的資料 commit。
    fail-safe：非 .json、讀不到 HEAD 版本、解析失敗 → 一律回 False（照常提交，不吞資料）。
    """
    p = REPO / path
    if p.suffix.lower() != ".json" or not p.exists():
        return False
    try:
        old = json.loads(git("show", f"HEAD:{path}").stdout or "null")
        new = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False
    if _strip_volatile(old) == _strip_volatile(new):
        return True
    # 衍生回執（*.receipt.json）：本體檔實質未變時，sha256／bytes 只是跟著時間戳重算
    if path.endswith(".receipt.json"):
        base = path[: -len(".receipt.json")] + ".json"
        if _is_timestamp_only(base) and isinstance(old, dict) and isinstance(new, dict):
            o = {k: v for k, v in old.items() if k not in _DERIVED_RECEIPT_KEYS}
            n = {k: v for k, v in new.items() if k not in _DERIVED_RECEIPT_KEYS}
            return _strip_volatile(o) == _strip_volatile(n)
    return False


def _unpushed_action(q: dict, ahead: int, hold: bool, *, verbose: bool = False) -> str:
    """未推佇列處置（2026-12-24 使用者核准第 1 項：僅限修復 cron）。

    - PUSH_HOLD 生效 → "proceed"：cron 收尾提交照常完成（本地 commit），只是不推送 → rc=0。
      （使用者 2026-12-24：日常運作／本地 commit 照常累積，發布維持人工授權）
    - 無 HOLD 且未推佇列全在 .git/PENDING_RELEASE.json 宣告清單內 → "stop_ok"：
      判「待發布授權」→ 不提交不推送、rc=0。
    - 其餘（含清單缺檔／有未宣告 commit）→ "fail"：照舊 fail-loud，由下方逐顆診斷接手（rc=1）。
    """
    all_declared = q.get("ahead_count") == ahead and not q.get("unknown")
    if hold:
        code_unknown = [c["sha"] for c in (q.get("commits") or [])
                        if c.get("code_files") and not c.get("declared_pending")]
        if code_unknown:
            print("⚠️ 未推佇列含未宣告程式 commit：" + ", ".join(s[:8] for s in code_unknown)
                  + "（發布授權前須過 CIO 審查；本輪不推送）")
        elif verbose:
            print(f"⏳ 待發布授權：HOLD 生效中 → 未推 {ahead} 顆只做本地提交、不推送"
                  f"（刻意保留 {q.get('declared_pending_count', 0)} 顆）")
        return "proceed"
    if all_declared:
        if verbose:
            print(f"⏳ 待發布授權：未推 {ahead} 顆皆為刻意保留"
                  f"（宣告於 {q.get('declared_at')}）→ 本輪不提交、不推送，正常結束（rc=0）")
        return "stop_ok"
    return "fail"


def main() -> int:
    _setup_stdout()
    ap = argparse.ArgumentParser(description="收尾自動提交：資料/報表 → commit → push")
    ap.add_argument("--dry-run", action="store_true", help="只印計畫，不提交、不推送")
    ap.add_argument("--verbose", action="store_true", help="成功也印摘要（預設靜默）")
    args = ap.parse_args()

    # 2026-10-31 緊急事故隔離／2026-12-24 修訂：PUSH_HOLD 生效時一律不 push（本檔只擋發布），
    # 本地 commit 照常（pre-commit 2026-11-19 起僅警告）；解鎖發布＝使用者另行授權（release_auth）。
    # 本腳本原本是全 repo 唯一「收所有資料檔」卻沒有 HOLD 檢查的自動提交入口，
    # 事故中被判定為高風險路徑（會把非自身產生的 snapshot.json 一併帶走）。
    # 語意與 nightly_dashboard_sync / morning_deploy 一致；解除＝刪除 .git/PUSH_HOLD。
    # 2026-12-24（使用者核准第 1 項）：進 HOLD 前先把未推佇列分類（唯讀），
    # 讓「刻意保留、待發布授權」與 HOLD 都走正常結束（rc=0），不再把保留中的 commit 當故障。
    _q = pending_release_status()
    _hold = (REPO / ".git" / "PUSH_HOLD").exists()
    if _hold and args.verbose:
        print(f"⏸️ PUSH_HOLD 生效：本輪只做本地 commit、不推送｜未推 {_q['ahead_count']} 顆"
              f"（刻意保留 {_q['declared_pending_count']} 顆，待發布授權）")

    # L1-B: 刷新 live bundle（fail-open：失敗只記 log，不阻擋收尾；候選檔→驗證→原子替換）
    try:
        subprocess.run([sys.executable, str(REPO / "scripts" / "refresh_live_bundle.py"),
                        "--repo", str(REPO), "--out", "data/live_bundle.json"],
                       cwd=str(REPO), timeout=180, capture_output=True)
    except Exception:
        pass

    now = datetime.now()
    stamp = now.strftime("%Y-%m-%d %H:%M")

    fetch = git("fetch", "origin", "--quiet", timeout=120)
    if fetch.returncode != 0:
        print(f"❌ 收尾提交失敗：git fetch 失敗（{now:%H:%M}）\n{(fetch.stderr or '').strip()}")
        return 1

    # 2026-11-19 事故：本腳本以 git push HEAD:<branch> 推送，會帶走 origin..HEAD 之間
    # 所有 commit。21:45 同類流程因此把兩顆尚未取得發布授權的 commit 一起推上線。
    # 記錄「本輪呼叫前」HEAD，稍後 push 前斷言佇列裡沒有非本輪 commit。
    _head0 = git("rev-parse", "HEAD").stdout.strip()
    ahead = unpushed_count()
    if ahead > 0:
        # 2026-12-24 使用者核准第 1 項：fetch 後重新分類。
        if _q.get("ahead_count") != ahead or _q.get("unknown"):
            _q = pending_release_status()
        _act = _unpushed_action(_q, ahead, _hold, verbose=args.verbose)
        if _act == "stop_ok":
            return 0
        if _act == "proceed":
            ahead = 0  # HOLD：只擋發布，收尾提交照常做
    if ahead > 0:
        # 2026-12-04 檢討：原本只印「不是本腳本產生的」＋ hash 清單，看不出根因。
        # 實際事故：一支缺 CIO 紀錄的程式 commit 讓 pre-push 閘門擋下整段 range，
        # 晚報（22:00）與 nightly sync 各自 commit 後推不出去，本腳本 22:38 拒動、
        # 22:45 收工檢查跟著 ❌。改為逐顆診斷（含程式檔？有無紀錄？）＋可複製的修復指令。
        rows = git(
            "log", "--format=%h%x09%s", f"origin/{TARGET_BRANCH}..HEAD"
        ).stdout.strip().splitlines()
        print(f"❌ 收尾提交中止：推送範圍已有 {ahead} 顆未推 commit（不是本腳本產生的），逐顆診斷：")
        code_missing: list[str] = []
        for row in rows:
            if "\t" not in row:
                continue
            _h, _subj = row.split("\t", 1)
            _files = [
                p.strip()
                for p in git("show", "--pretty=format:", "--name-only", _h).stdout.splitlines()
                if p.strip()
            ]
            _code = sorted({p for p in _files if Path(p).suffix.lower() in CODE_EXT})
            _rec = _has_cio_record(_h)
            if _code:
                _tag = "✅ 有紀錄" if _rec else "❌ 無紀錄 → 卡住 pre-push 閘門（根因）"
                print(f"   - {_h} {_subj[:60]}｜含程式檔 {len(_code)} 支 {_code[:3]}｜{_tag}")
                if not _rec:
                    code_missing.append(_h)
            else:
                print(
                    f"   - {_h} {_subj[:60]}｜純資料/報表｜"
                    f"{'✅ 有紀錄' if _rec else '⚠️ 無紀錄（可用 auto_record 補）'}"
                )
        print("   → 修復：")
        if code_missing:
            print(f"      python cio_gemini_review.py --range origin/{TARGET_BRANCH}..HEAD")
        print(f"      git push origin HEAD:{TARGET_BRANCH}")
        print("      程式檔不得走 AUTO 車道；純資料 commit 才可用 auto_record.py --commit <sha> 補紀錄。")
        return 1


    # 2026-12-02（使用者「修復」）：收集檔案前先把驗證器心跳對齊當前真值，
    # 讓 22:45 收工檢查讀到的 PASS 對應當前 snapshot（詳見 _refresh_heartbeat docstring）。
    _refresh_heartbeat()

    files, tracked_pick, missing_reports = collect()

    # 2026-12-24 使用者裁決（第二種方式）：只有實質內容變動才提交。
    # 只有時間戳（與其衍生欄位）變動的檔 → 排除、還原回 HEAD，不留 dirty 給 22:45 收工檢查。
    _ts_only = [p for p in files if _is_timestamp_only(p)]
    if _ts_only:
        files = [p for p in files if p not in _ts_only]
        tracked_pick = [p for p in tracked_pick if p not in _ts_only]
        if not args.dry_run:
            git("checkout", "--", *_ts_only, timeout=60)
        if args.verbose:
            print("⏭️ 僅時間戳變動 → 不提交並還原：" + ", ".join(_ts_only))

    if not files:
        if args.verbose:
            print(f"✅ 收尾提交：無待提交資料（{stamp}）")
        return 0

    if len(files) > MAX_FILES:
        print(f"❌ 收尾提交中止：候選 {len(files)} 檔超過上限 {MAX_FILES}，疑似掃錯範圍")
        return 1

    if args.dry_run:
        print(f"[dry-run] 收尾提交計畫（{stamp}）：{len(files)} 檔")
        for p in tracked_pick:
            print(f"  M {p}")
        for p in missing_reports:
            print(f"  A {p}  ← 今日連結／allowlist 有但未入庫")
        return 0

    add = git("add", "-f", "--", *files, timeout=120)
    if add.returncode != 0:
        print(f"❌ 收尾提交失敗：git add 失敗\n{(add.stderr or '').strip()}")
        return 1

    staged = [p for p in git("diff", "--cached", "--name-only").stdout.splitlines() if p]
    if not staged:
        if args.verbose:
            print(f"✅ 收尾提交：無實際變更（{stamp}）")
        return 0

    # 安全閥：staged 內不得出現程式檔（避免夾帶進資料通道）
    bad = [p for p in staged if Path(p).suffix.lower() in CODE_EXT]
    if bad:
        git("reset", "-q", "--", *staged)
        print(f"❌ 收尾提交中止：staged 含程式檔 {bad}（應走 CIO 審查）")
        return 1

    msg = f"data: 收尾自動提交 {len(staged)} 檔（{now:%Y-%m-%d %H:%M}）[cioreviewed]"
    commit = git("commit", "-q", "-m", msg, timeout=180)
    if commit.returncode != 0:
        print(f"❌ 收尾提交失敗：git commit 失敗\n{((commit.stdout or '') + (commit.stderr or '')).strip()[:800]}")
        return 1
    head = git("rev-parse", "HEAD").stdout.strip()

    # 2026-12-24 使用者核准第 1 項：PUSH_HOLD 生效時本輪只完成「本地 commit」，
    # 不推送（發布須另行取得授權）→ 正常結束 rc=0。
    if _hold:
        _q = pending_release_status()
        if args.verbose:
            print(f"⏸️ PUSH_HOLD 生效：已本地提交 {len(staged)} 檔 → {head[:8]}（未推送）"
                  f"｜未推 {_q['ahead_count']} 顆待發布授權")
        return 0

    # 3-0b) 未推佇列範圍斷言（2026-11-19 未授權發布事故）
    if _head0 and not _hold:
        _rv = git("rev-parse", "--verify", "--quiet", f"origin/{TARGET_BRANCH}")
        if _rv.returncode == 0:
            _pre = git("rev-list", "--count", f"origin/{TARGET_BRANCH}..{_head0}")
            try:
                _pre_n = int((_pre.stdout or "0").strip() or 0)
            except ValueError:
                _pre_n = 0
            if _pre_n > 0:
                _rel_ok = False
                try:
                    import release_auth as _ra
                    _rel_ok = bool(_ra.verify()[0])
                except Exception:  # noqa: BLE001
                    _rel_ok = False
                if not _rel_ok:
                    _lst = git("log", "--oneline", "-12",
                               f"origin/{TARGET_BRANCH}..{_head0}").stdout.strip()
                    print(f"⛔ 未推佇列在本輪呼叫前已有 {_pre_n} 顆 commit → 拒絕推送")
                    print(f"   原因：push 會把它們一起帶上線（未授權發布）。清單：\n   "
                          + (_lst or "（讀取失敗）").replace("\n", "\n   "))
                    print("   處置：取得發布授權（release_auth）或由使用者裁決後人工推送。")
                    return 3

    push = git("push", "origin", f"HEAD:{TARGET_BRANCH}", timeout=300)
    if push.returncode != 0:
        print(
            f"❌ 收尾提交：commit {head[:8]} 成功但推送失敗（{stamp}）\n"
            f"{((push.stdout or '') + (push.stderr or '')).strip()[-1200:]}\n"
            f"→ commit 留在本機，重跑本腳本或依閘門指示處理。"
        )
        return 1

    git("fetch", "origin", "--quiet", timeout=120)
    remote = git("rev-parse", f"origin/{TARGET_BRANCH}").stdout.strip()
    left = unpushed_count()
    if remote != head or left != 0:
        print(
            f"❌ 收尾提交：推送後驗證不一致（local {head[:8]} / remote {remote[:8]} / 未推 {left}）"
        )
        return 1

    if args.verbose:
        detail = f"，其中新增正式報表 {len(missing_reports)} 檔" if missing_reports else ""
        print(f"✅ 收尾提交完成：{len(staged)} 檔 → {head[:8]}（{stamp}{detail}）")
    return 0


if __name__ == "__main__":
    import re  # noqa: E402  (linked_targets 使用)

    sys.exit(main())
