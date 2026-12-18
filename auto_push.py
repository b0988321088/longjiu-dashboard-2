#!/usr/bin/env python
"""auto_push.py — 自動化路徑的「保證推得上去」統一出口（2026-09-14）

為什麼有這支：
  15 條自動化路徑各自手寫「commit → auto_record → git push」三件事，結果出現三種
  「腳本走完但沒送上去」的實例：
    ① 推送範圍裡有「沒落紀錄」的 commit（別條路徑／別人的 commit 夾在中間）→ 閘門擋下，
       但腳本只印一句 ⚠️ 就結束（cron 看起來成功）
    ② push 一次失敗就放棄（SSH/網路抖一下＝當晚沒上線），沒有重試
    ③ 沒有人驗證「遠端真的前進了」——`git push` 回 0 不等於線上是最新的（也可能是
       no-op：其實沒東西可推，或推了舊 ref）
  這支把三件事收成一個出口：**確保範圍內每顆 commit 都有審查紀錄 → 重試推送 → 驗證遠端 sha**。

用法：
  python auto_push.py --script evening_sync.py --auto-stage --commit "auto: 晚報校準 2026-09-14"
  python auto_push.py --script radar_push.py --own radar_state.json radar_report_2026-10-19.html   # 已自行 commit，只補紀錄＋推
        注意：--own 只做「字面路徑」比對（publish_gate 不展開 glob）→ 一律傳實際檔名，
              傳 glob（如 radar_report_*.html）會被判 OWN_OUTSIDE 越權而擋下。
  python auto_push.py --script regenerate_report.py                    # 日報/儀表板路徑：純資料/報表，走 auto_record 落 RECORD（INC-183）

參數：
  --script NAME       呼叫端腳本名（寫進 RECORD reviewer，並寫入 AUTO_PUSH.log）
  --auto-stage        先 `git add -A` ＋ `auto_record.py --clean-stage`（add -A 型路徑用）
  --commit MSG        有 staged 變更就 commit（沒有變更則跳過，不算失敗）
  --record {auto,skip}
                      auto（預設）：推送範圍內每顆「沒有紀錄」的 commit 逐顆補落 RECORD；
                                    若其中含程式檔 → 拒絕推送（程式改動必須走真 CIO 審查）
                      skip：完全不動紀錄（呼叫端已自行走 cio_approve 真審查）
  --own GLOB...       轉發給 auto_record：本 job 產出未提交 → 硬擋
  --baseline SHA      本輪「自己 commit 之前」的 HEAD sha（先 commit 再呼叫本檔的產線必填）。
                      未推佇列斷言改以它為基準：origin/分支..baseline 必須 0 顆，
                      否則代表佇列裡有非本輪產生的 commit → 拒推（2026-11-19 未授權發布事故）。
                      不給 → 以「呼叫當下的 HEAD」為基準（commit 由本檔內部完成的用法）。
                      必須可解析且為 HEAD 的祖先，否則 rc=6、完全不推送。
  --branch REF        預設 HEAD:clean-main；source 必須解析到當前 HEAD（見「refspec 治理」）
  --no-verify         略過遠端 sha 驗證（不建議）
  --dry-run           只印將做什麼，不動任何東西

退出碼（cron 依此判斷有沒有送上去）：
  0 = 已推且遠端 sha 已驗證（或本來就無事可做）
  3 = 範圍內有未落紀錄的強制真 CIO commit（程式／設定檔、治理或特殊類別、或未命中白名單的
      純資料）→ 拒絕推送；訊息按實際類別揭露，不得把純資料講成程式改動（2026-10-15 修正）
  4 = push 重試後仍失敗
  5 = push 回 0 但遠端 sha 與 HEAD 不符（線上是舊的）
  6 = 環境問題（不在 repo／remote 讀不到）
  7 = refspec 治理拒推（source 未解析到當前 HEAD／destination 非部署分支）
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_REFS = ["HEAD:clean-main"]
DEPLOY_BRANCH = "clean-main"
# 2026-10-07 INC-236 延伸（Phase A）：push source／destination 治理
#   ① 被推送的 source **必須解析到當前 HEAD**：推本機其他分支或舊 sha（stale local clean-main、
#      舊 local main）一律拒推 —— INC-236 的失敗模式正是「推舊內容、git push 回 0、系統自認成功」。
#   ② NOT-FF 檢查以「實際 source → destination」為準，不再拿 HEAD 代替 source。
#   ③ destination 只允許 DEPLOY_BRANCH（Pages 唯一部署來源），避免推錯分支卻無人察覺。
EXIT_REFSPEC = 7
# 2026-09-16 INC-198：原本是 ["clean-main", "clean-main:main"] —— 來源是**本機分支**，不是 HEAD。
# HEAD detached（例如 `git checkout <sha>` 看舊版後忘了回來）時，本機分支仍停在舊 commit，
# 於是「推上去的是舊內容、returncode 卻是 0」，只有第 5 步驗證以 rc=5 現形（看起來像網路問題）。
# 改為一律推 HEAD：工具的工作就是「把現在的 HEAD 送上正式分支」，再配合推送前安全檢查（見 main()）。
# 2026-09-21 INC-236：移除 HEAD:main —— local main 停在 5301e5d1（9/16）從未被手動更新；
#   9/21 误執行 `git push --force origin main:clean-main` 把舊 main 送上 remote clean-main，
#   Pages 吃了舊值 5 天（226 commit 未上線）。只推 clean-main 即夠（Pages 唯一部署目標），
#   main 遠端分支保留開發歷史用，本機不再維護。
CODE_RE = r"\.(py|sh|bat|ps1|cmd|toml|yml|yaml|js|ts|sql)$|^\.githooks/|^\.gitattributes$|^\.gitignore$|^index_template\.html$"


def dest_of(refspec: str) -> str:
    """refspec → 目標分支名（'HEAD:clean-main' → 'clean-main'；'clean-main' → 'clean-main'）。"""
    return refspec.split(":")[-1].strip()


def parse_refspec(refspec: str) -> tuple[str, str]:
    """refspec → (source, destination)。git push 語義：'a:b' 推 a 到 b；'b' 等於 'b:b'。

    2026-10-07 INC-236 延伸 Phase A：閘門要驗的是**實際被推送的 source 與 destination**，
    不能只看 HEAD（舊版就是拿 HEAD 代表 source，才會讓 stale ref 有機可乘）。
    """
    r = refspec.strip()
    while r.startswith("+"):          # force 前綴不影響來源判定
        r = r[1:]
    if ":" in r:
        src, dst = r.split(":", 1)
    else:
        src = dst = r

    def _short(x: str) -> str:
        x = x.strip()
        for p in ("refs/heads/", "refs/tags/"):
            if x.startswith(p):
                return x[len(p):]
        return x

    return _short(src), _short(dst)


def source_sha(base: Path, refspec: str) -> str | None:
    """解析 refspec 的 source 成 commit sha（解析不到回 None）。"""
    src, _ = parse_refspec(refspec)
    if not src:
        return None
    p = run(["git", "rev-parse", "--verify", "--quiet", f"{src}^{{commit}}"], base)
    s = p.stdout.strip()
    return s if (p.returncode == 0 and s) else None


def validate_refspecs(base: Path, refs: list, head: str, dry_run: bool, script: str) -> int | None:
    """推送前 refspec 治理（2026-10-07 INC-236 延伸 Phase A）。

    回傳 None＝可推；否則回傳中止用的 exit code。違反即**拒推**，不是先推後驗。
      ① source 必須解析到**當前 HEAD** —— 推本機其他分支／舊 sha 一律拒
         （INC-236：推舊內容、git push 回 0、看起來成功，Pages 卻吃舊值）。
      ② destination 必須是 DEPLOY_BRANCH —— 避免推錯分支卻無人察覺。
    """
    for spec in refs:
        src, dst = parse_refspec(spec)
        if dst != DEPLOY_BRANCH:
            print(f"❌ auto_push：refspec destination 不是部署分支 {DEPLOY_BRANCH}：{spec}", file=sys.stderr)
            print(f"   destination 解析為 '{dst}'；Pages 唯一部署來源是 {DEPLOY_BRANCH}，推別的分支不會上線。",
                  file=sys.stderr)
            log(base, f"REFSPEC-REJECT\t{script}\tDEST\t{spec}\t{head[:12]}")
            return EXIT_REFSPEC
        s_sha = source_sha(base, spec)
        if s_sha is None:
            print(f"❌ auto_push：refspec source 無法解析：{spec}", file=sys.stderr)
            log(base, f"REFSPEC-REJECT\t{script}\tUNRESOLVED\t{spec}\t{head[:12]}")
            return EXIT_REFSPEC
        if s_sha != head:
            print("❌ auto_push：refspec source 不是當前 HEAD → 拒推（避免把舊內容當新進度推上 Pages）",
                  file=sys.stderr)
            print(f"   refspec    = {spec}（source '{src}' → {s_sha[:12]}）", file=sys.stderr)
            print(f"   當前 HEAD  = {head[:12]}", file=sys.stderr)
            print("   修法：改用預設 refspec（不帶 --branch），或 git checkout 到正確的 commit 後重跑。",
                  file=sys.stderr)
            log(base, f"REFSPEC-REJECT\t{script}\tSRC-STALE\t{spec}\t{s_sha[:12]}")
            return EXIT_REFSPEC
        if dry_run:
            print(f"[dry-run] refspec 治理通過：{spec}（source {s_sha[:12]} == HEAD）")
    return None


def run(args: list[str], cwd: Path, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout)


def base_dir() -> Path:
    p = run(["git", "rev-parse", "--show-toplevel"], Path.cwd())
    if p.returncode != 0:
        print("❌ auto_push：不在 git repo 內", file=sys.stderr)
        sys.exit(6)
    return Path(p.stdout.strip())


def git_dir(base: Path) -> Path:
    p = run(["git", "rev-parse", "--git-dir"], base)
    gd = Path(p.stdout.strip()) if p.returncode == 0 and p.stdout.strip() else Path(".git")
    return gd if gd.is_absolute() else (base / gd)


def tree_approved(base: Path, commit: str) -> bool:
    """該 commit 是否已有「成對」的核准憑證（2026-11-27：commit+tree 雙綁）。

    原版只比 tree（parts[1] == t），於是 reset／合併改寫 commit 後仍回 True，
    auto_push 便認為「不需補紀錄」；但 publish_gate 以 commit 為 key 判「無核准紀錄」
    → 兩套標準打架，push 卡在「程式已核准、紀錄綁錯 commit」。
    改為單一實作（approval_ledger），查核不過一律 fail-closed。
    """
    p = run(["git", "rev-parse", f"{commit}^{{tree}}"], base)
    if p.returncode != 0:
        return False
    t = p.stdout.strip()
    try:
        if str(base) not in sys.path:
            sys.path.insert(0, str(base))
        import approval_ledger as ledger  # noqa: E402 — 單一查核實作
        ok, _reason, _hit = ledger.verify_commit(commit, t, base=str(base))
        return ok
    except Exception as e:  # noqa: BLE001 — 帳本不可用 → fail-closed（不猜、不放行）
        print(f"⚠️ approval_ledger 不可用（{str(e)[:80]}）→ 視為未核准（fail-closed）",
              file=sys.stderr)
        return False


def commit_has_code(base: Path, commit: str) -> list[str]:
    """該 commit 內「publish_gate 會強制真 CIO 審查」的檔（函式名沿用歷史，語義已擴大）。

    2026-10-12（週清實踩）：單一真值改為 `auto_record.force_cio_paths`（＝閘門 `special_reason`
    ∪ 程式副檔名）。舊版只認程式副檔名，於是含 `dashboard_decisions.json`／`work_log.json`／
    `reviews/`／`logs/` 的 commit 被當成「純資料 commit」而補落 AUTO 章 —— 閘門照樣必擋
    （CIO_REQUIRED），且那顆 commit 留在範圍內會讓所有 producer 一起被擋。
    """
    # 2026-12-05：改用 auto_record.changed_paths（-z NUL 解析）——舊版 split("\t") 對中文檔名
    #   會拿到轉義字串，force_cio_paths 判錯 → 整批被擋或誤放。
    try:
        if str(base) not in sys.path:
            sys.path.insert(0, str(base))
        from auto_record import changed_paths as _changed_paths  # noqa: E402 — 路徑解析單一入口
        paths = _changed_paths(base, commit)
    except Exception as e:  # noqa: BLE001 — 解析不可用 → fail-closed
        print(f"⚠️ 無法解析 commit 變更清單（{e}）→ 保守處理：視為含強制 CIO 類檔",
              file=sys.stderr)
        return ["<changed_paths unavailable>"]
    try:
        if str(base) not in sys.path:
            sys.path.insert(0, str(base))
        from auto_record import force_cio_paths  # noqa: E402 — 落版側 ⊇ 閘門側，單一真值
    except Exception:  # noqa: BLE001
        print("⚠️ 載不到 auto_record.force_cio_paths → 保守處理：本 commit 視為含強制 CIO 類檔（fail-closed）",
              file=sys.stderr)
        return paths or ["<force_cio_paths unavailable>"]
    try:
        return force_cio_paths(paths, base)
    except Exception as e:  # noqa: BLE001 — publish_gate 不可用 → fail-closed（視為含強制 CIO 類檔）
        print(f"⚠️ publish_gate 不可用（{str(e)[:80]}）→ 本 commit 視為含強制 CIO 類檔（fail-closed）",
              file=sys.stderr)
        return paths or ["<publish_gate unavailable>"]


# 2026-12-14：網路類推送失敗 ≠ 治理失敗。斷線時 push 必然失敗，若一律回 rc=4，
#   多條產線會同時發失敗通知（12/12 實例：一次 IPv4 斷線炸 7 支 cron）。
#   判定為網路問題 → rc=0 ＋ 明確警告 ＋ NET-PENDING 記錄，commit 留在本機待補推；
#   閘門拒絕(3)／環境問題(6)／遠端 sha 真的不符(5) 仍 fail-loud。
#   哨兵：22:45 closeout_check 的「遠端同步」檢查仍會抓未推 commit，不會完全靜默。
_NET_MARKS = (
    "could not resolve", "connection timed out", "operation timed out",
    "network is unreachable", "failed to connect", "connection refused",
    "ssh: connect", "connection closed", "timed out", "timeout",
)


def fix_class_commits_ok(base: Path, commits: list[str]) -> tuple[bool, str]:
    """2026-12-18 使用者核准（選項 2）：未推佇列是否全部屬「修復類」可自動放行。

    條件（全部成立才算）：①每顆 commit 都有 CIO APPROVED 紀錄（tree 綁定；CIO 只在
    APPROVE／blocking=0 時落紀錄）②變更檔案不含 governance/fix_auto_release.json 的
    protected_patterns（投資參數／真值／金額門檻檔）。任一不成立即 fail-closed（照舊拒推）。
    """
    if not commits:
        return False, "空佇列（不適用）"
    try:
        cfg = json.loads((base / "governance" / "fix_auto_release.json").read_text(encoding="utf-8"))
        pats = list(cfg.get("protected_patterns") or [])
    except Exception as e:  # noqa: BLE001 — 規則檔不可用 → fail-closed
        return False, f"規則檔不可用：{str(e)[:60]}"
    if not pats:
        return False, "protected_patterns 為空 → fail-closed"
    import fnmatch
    try:
        from auto_record import changed_paths as _changed_paths  # 路徑解析單一入口
    except Exception as e:  # noqa: BLE001
        return False, f"changed_paths 不可用：{str(e)[:60]}"
    for c in commits:
        if not tree_approved(base, c):
            return False, f"{c[:8]} 無 CIO APPROVED 紀錄"
        try:
            files = _changed_paths(base, c)
        except Exception as e:  # noqa: BLE001
            return False, f"{c[:8]} 無法解析變更檔：{str(e)[:60]}"
        for f in files:
            fn = str(f).replace("\\", "/")
            base_name = fn.rsplit("/", 1)[-1]
            for pat in pats:
                if fnmatch.fnmatch(fn, pat) or fnmatch.fnmatch(base_name, pat):
                    return False, f"{c[:8]} 含保護檔：{fn}"
    return True, f"{len(commits)} 顆全屬修復類"


def is_network_failure(text: str) -> bool:
    t = (text or "").lower()
    return any(m in t for m in _NET_MARKS)


def log(base: Path, line: str) -> None:
    try:
        with open(git_dir(base) / "AUTO_PUSH.log", "a", encoding="utf-8") as fh:
            ts = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            fh.write(f"{ts}\t{line}\n")
    except Exception:  # noqa: BLE001
        pass


def remote_sha(base: Path, branch: str) -> str | None:
    r = run(["git", "ls-remote", "origin", f"refs/heads/{branch}"], base, timeout=120)
    if r.returncode != 0:
        return None
    out = r.stdout.strip().split()
    return out[0] if out else ""


def push_once(base: Path, refspec: str, lease: bool) -> subprocess.CompletedProcess:
    args = ["git", "push", "origin", refspec] + (["--force-with-lease"] if lease else [])
    return run(args, base, timeout=300)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", default="unknown")
    ap.add_argument("--auto-stage", action="store_true")
    ap.add_argument("--commit", default="")
    ap.add_argument("--record", choices=["auto", "skip"], default="auto")
    ap.add_argument("--own", nargs="+", default=[])
    # 2026-11-19（review 修正）：先 commit 再呼叫本檔的產線要傳「自己 commit 前」的 HEAD，
    # 否則未推佇列斷言會把呼叫端自己的 commit 誤判為陌生 commit → 一律 rc=3（產線全鎖死）。
    ap.add_argument("--baseline", default="",
                    help="本輪 commit 之前的 HEAD sha（未推佇列斷言的基準；不給＝呼叫當下 HEAD）")
    ap.add_argument("--branch", default="")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    # 2026-10-31 緊急事故隔離：本檔是唯一推送出口，一律受 .git/PUSH_HOLD 約束。
    # 唯一例外：.git/RELEASE_AUTH 一次性發布授權（release_auth.py 逐項驗證 HEAD／範圍／
    # 分支／遠端／期限／使用次數；消費與稽核在 pre-push，此處只做預檢不消費）。
    if (Path(__file__).resolve().parent / ".git" / "PUSH_HOLD").exists():
        try:
            import release_auth
            _ok, _reason, _fp = release_auth.verify()
        except Exception as _exc:  # noqa: BLE001
            _ok, _reason, _fp = False, f"{type(_exc).__name__}: {_exc}", {}
            # TD-20261031-03④：預檢自己拋例外時也要留拒絕紀錄，否則原因只存在 stdout。
            try:
                release_auth.log_reject(Path(__file__).resolve().parent,
                                        f"auto_push 預檢例外：{_reason}")
            except Exception:  # noqa: BLE001
                pass
        if not _ok:
            print(f"⏸️ PUSH_HOLD 生效且無有效一次性授權：{_reason}")
            return 0
        print(f"🔓 一次性發布授權有效（{len(_fp.get('commits') or [])} 顆，{_fp.get('branch')}）："
              f"交由 pre-push 消費並執行")

    base = base_dir()
    # 2026-11-19：記錄「本輪呼叫前」的 HEAD，供稍後未推佇列範圍斷言使用。
    _head0 = run(["git", "rev-parse", "HEAD"], base).stdout.strip()
    # 2026-11-19（review 修正）：--baseline 覆寫基準，讓「先 commit 再 push」的產線推得動
    #   自己的 commit，同時仍擋住「佇列裡本來就有別人的 commit」的情形。
    #   fail-closed：解析不到、或不是 HEAD 的祖先 → 直接 rc=6，不做任何推送。
    _baseline_raw = (a.baseline or "").strip()
    if _baseline_raw:
        _bv = run(["git", "rev-parse", "--verify", "--quiet", _baseline_raw + "^{commit}"], base)
        _b_sha = (_bv.stdout or "").strip() if _bv.returncode == 0 else ""
        if not _b_sha:
            print(f"❌ --baseline 無法解析：{_baseline_raw}（rc=6，不推送）", file=sys.stderr)
            log(base, f"BASELINE-BAD\t{a.script}\t{_baseline_raw[:40]}")
            return 6
        if run(["git", "merge-base", "--is-ancestor", _b_sha, "HEAD"], base).returncode != 0:
            print(f"❌ --baseline 不是 HEAD 的祖先：{_b_sha[:12]}（rc=6，不推送）", file=sys.stderr)
            log(base, f"BASELINE-NOT-ANCESTOR\t{a.script}\t{_b_sha[:12]}")
            return 6
        if not a.dry_run:
            log(base, f"PUSH-BASELINE\t{a.script}\t{_b_sha[:12]}")
        _head0 = _b_sha
    refs = [a.branch] if a.branch else list(DEFAULT_REFS)
    # 2026-10-07 INC-236 延伸：refs 一律先過 validate_refspecs（source 必須解析到 HEAD、
    # destination 必須是部署分支），推送前就擋 —— 不是先推、再看遠端 sha 是否相符。

    # 1) staging（add -A 型路徑）——閘門強制真 CIO 類檔先 unstage，避免掃進本 job 的 commit
    if a.auto_stage:
        if a.dry_run:
            print("[dry-run] 將 git add -A ＋ auto_record --clean-stage")
        else:
            run(["git", "add", "-A"], base)
            cs = run([sys.executable, str(base / "auto_record.py"), "--clean-stage"], base, timeout=180)
            if (cs.stdout or "").strip():
                print(cs.stdout.strip())
            if cs.returncode != 0:
                # 2026-10-12：clean-stage 失敗（含 publish_gate 不可用的 fail-closed）→ 不得繼續
                # commit／push，否則等於用「沒清過的 staging」把閘門強制類檔一起送上線。
                print(f"❌ auto-stage：clean-stage 失敗（rc={cs.returncode}）→ 不 commit、不推送",
                      file=sys.stderr)
                if (cs.stderr or "").strip():
                    print("   " + cs.stderr.strip().splitlines()[-1][:200], file=sys.stderr)
                log(base, f"CLEAN-STAGE-FAIL\t{a.script}\trc={cs.returncode}")
                return 3

    # 2) commit（有 staged 變更才做；委外 commit 的路徑用 --record skip 或自行 commit）
    if a.commit:
        if a.dry_run:
            print(f"[dry-run] 將 commit：{a.commit}")
        else:
            staged = run(["git", "diff", "--cached", "--quiet"], base).returncode != 0
            if not staged:
                print("ℹ️ 無 staged 變更 → 略過 commit（仍會確保既有 commit 推得上去）")
            else:
                c = run(["git", "commit", "-m", a.commit], base, timeout=120)
                print((c.stdout or c.stderr).strip().splitlines()[-1] if (c.stdout or c.stderr) else "")

    head = run(["git", "rev-parse", "HEAD"], base).stdout.strip()
    if not head:
        print("❌ 讀不到 HEAD", file=sys.stderr)
        return 6

    # 3-0b) 未推佇列範圍斷言（2026-11-19 事故：未授權發布）
    #   事故：21:45 tools/flush_leftover_artifacts.py 建 commit 後 push，而 git push HEAD
    #   必然帶走 origin/<branch>..HEAD 之間「所有」commit → 把 21:19 兩顆尚未取得發布授權
    #   的 commit（P0 口徑修正、六項決策入庫）一起推上 clean-main，線上提前發布。
    #   既有防護只驗「每顆 commit 有無 CIO RECORD」；RECORD ≠ 發布授權，故補此斷言：
    #   若「呼叫前」HEAD 已領先遠端，代表佇列裡有非本輪產生的 commit → 拒推。
    #   例外：.git/RELEASE_AUTH 有效一次性授權（release_auth 逐項驗範圍／期限／次數）。
    _primary0 = dest_of(refs[0])
    if (_head0 and run(["git", "rev-parse", "--verify", "--quiet", f"origin/{_primary0}"],
                       base).returncode == 0):
        _pre = run(["git", "rev-list", "--count", f"origin/{_primary0}..{_head0}"], base)
        try:
            _pre_n = int((_pre.stdout or "0").strip() or 0)
        except ValueError:
            _pre_n = 0
        if _pre_n > 0:
            try:
                import release_auth as _ra
                _rel_ok = bool(_ra.verify()[0])
            except Exception:  # noqa: BLE001
                _rel_ok = False
            if not _rel_ok:
                # 2026-12-18 使用者核准（選項 2）：未推佇列全屬修復類 → 自動放行
                # （每顆有 CIO APPROVED 紀錄且不含投資參數/真值/金額保護檔；見 fix_class_commits_ok）
                _q = run(["git", "rev-list", f"origin/{_primary0}..{_head0}"], base).stdout.split()
                _fc_ok, _fc_why = fix_class_commits_ok(base, _q)
                if _fc_ok:
                    print(f"✅ 未推佇列 {len(_q)} 顆全屬修復類（{_fc_why}）→ 依 2026-12-18 政策自動放行")
                    log(base, f"FIX-AUTO-RELEASE\t{a.script}\t{len(_q)}\t{_head0[:12]}")
                else:
                    _lst = run(["git", "log", "--oneline", "-12",
                                f"origin/{_primary0}..{_head0}"], base).stdout.strip()
                    print(f"⛔ 未推佇列在本輪呼叫前已有 {_pre_n} 顆 commit → 拒絕推送", file=sys.stderr)
                    print("   原因：push 會把它們一起帶上線（未授權發布）。清單：", file=sys.stderr)
                    print("   " + (_lst or "（讀取失敗）").replace("\n", "\n   "), file=sys.stderr)
                    print(f"   （修復類放行未通過：{_fc_why}）", file=sys.stderr)
                    print("   處置：取得發布授權（release_auth）或由使用者裁決後人工推送；"
                          "若本輪是自己先 commit 再呼叫（佇列裡只有自己的 commit），改傳 --baseline <本輪 commit 前的 HEAD>。",
                          file=sys.stderr)
                    log(base, f"UNPUSHED-FOREIGN\t{a.script}\t{_pre_n}")
                    if a.dry_run:
                        print("[dry-run] 依上方判定：實跑時會以 rc=3 拒推")
                    else:
                        return 3

    # 3-0a) refspec 治理（2026-10-07 INC-236 延伸 Phase A）：驗「實際被推送的 source ref →
    #       destination ref」，不再用 HEAD 代表 source；違反即拒推（rc=7），不進行任何推送。
    _rej = validate_refspecs(base, refs, head, a.dry_run, a.script)
    if _rej is not None:
        return _rej

    # 3-0) 推送前安全檢查（2026-09-16 INC-198）——舊版在這裡是啞的：HEAD detached 時照推本機分支的舊內容。
    if run(["git", "symbolic-ref", "-q", "HEAD"], base).returncode != 0:
        print("❌ auto_push：HEAD 處於 detached（不在任何分支上）→ 拒絕推送。", file=sys.stderr)
        print("   修法：git checkout -B clean-main HEAD（先確認是 fast-forward）後重跑。", file=sys.stderr)
        log(base, f"DETACHED-HEAD\t{a.script}\t{head[:12]}")
        return 6
    for _ref in refs:
        _dst = dest_of(_ref)
        if run(["git", "rev-parse", "--verify", "--quiet", f"origin/{_dst}"], base).returncode != 0:
            continue  # 遠端尚無此分支（首次推送）
        _src_sha = source_sha(base, _ref) or head
        # 2026-10-07 INC-236 延伸：NOT-FF 看的是「被推的 source」而不是 HEAD
        if run(["git", "merge-base", "--is-ancestor", f"origin/{_dst}", _src_sha], base).returncode != 0:
            print(f"❌ auto_push：被推的 source（{_src_sha[:12]}）不是 origin/{_dst} 的後代（非 fast-forward）→ 拒絕推送，避免把遠端回捲。",
                  file=sys.stderr)
            print(f"   若確實要回捲，請人工執行：git push origin HEAD:{_dst}（本工具不代人回捲正式分支）", file=sys.stderr)
            log(base, f"NOT-FF\t{a.script}\t{_dst}\t{head[:12]}")
            return 6

    # 3) 推送範圍內的紀錄覆蓋（本支的核心價值）
    primary = dest_of(refs[0])
    rng = run(["git", "rev-list", f"origin/{primary}..HEAD"], base)
    if rng.returncode != 0:
        print(f"⚠️ 讀不到 origin/{primary}（尚未 fetch／遠端不存在）→ 跳過範圍檢查，直接嘗試推送")
        pending = []
    else:
        pending = [c for c in rng.stdout.split() if not tree_approved(base, c)]

    if pending and a.record == "auto":
        bad: list[tuple[str, list[str]]] = [(c, commit_has_code(base, c)) for c in pending]
        blockers = [(c, f) for c, f in bad if f]
        if blockers:
            # 2026-09-23 INC push_window_blocked_evening_cron（本班實際踩到，22:00 晚報）：
            # 拒推前先補落「不含程式檔」的 pending commit 紀錄。否則一顆未審程式 commit 會連坐
            # 同範圍的資料/報表 commit 也沒紀錄 → 下一輪自動化推送再被擋一次（要人工回補才通）。
            # 只補資料檔 commit、仍然 return 3 不推送 → fail-closed 不變、程式檔規則不動。
            for _c, _f in bad:
                if _f:
                    continue
                if a.dry_run:
                    print(f"[dry-run] 將補落 RECORD（資料檔）：{_c[:12]}")
                    continue
                _ar = run([sys.executable, str(base / "auto_record.py"), "--script", f"{a.script}(pre-block)",
                           "--commit", _c], base, timeout=300)
                _tail = ((_ar.stdout or "") + (_ar.stderr or "")).strip().splitlines()
                print(f"✅ 拒推前補落 RECORD：{_c[:12]}" if _ar.returncode == 0
                      else f"⚠️ 拒推前補落紀錄失敗：{_c[:12]}（仍拒推，下次仍會擋）｜{_tail[-1][:140] if _tail else ''}")
            try:
                from publish_gate import force_cio_reasons as _fcr, force_cio_summary as _fcs  # noqa: E402
            except Exception as _e:  # noqa: BLE001 — 分類器不可用不得改變判定（仍拒推），只降級為列檔名
                _fcr = _fcs = None
                print(f"⚠️ 載不到 publish_gate 分類器（{str(_e)[:80]}）→ 僅列檔名（拒推判定不變）",
                      file=sys.stderr)
            # 2026-10-15（P0-3 複審／使用者裁決「修正分類依據，不繞過發布閘門」）：
            #   舊訊息把「閘門不給 AUTO 授權的整個集合」一律講成「含程式檔」→ 純資料 commit
            #   （如 asset_diff_history.json／buffett_cto_report_*.md）被誤報為程式改動。
            #   本處改按實際類別揭露（程式／設定檔、治理或特殊類別、未命中白名單的純資料），
            #   rc 與攔截能力完全不變（仍是 fail-closed，仍需真 CIO 落紀錄）。
            print("❌ 推送範圍內有未落紀錄的強制真 CIO commit → 不推送（每顆都需真 CIO 審查）",
                  file=sys.stderr)
            for c, f in blockers:
                if _fcr and _fcs:
                    _sum, _det = _fcs(_fcr(f, base))
                    print(f"   - {c[:12]}：{_sum}", file=sys.stderr)
                    for _d in _det[:6]:
                        print(f"       · {_d}", file=sys.stderr)
                else:
                    print(f"   - {c[:12]}：{', '.join(f[:4])}", file=sys.stderr)
            print("   怎麼修：對該 commit 跑真審查後 `python cio_approve.py --result <審查JSON> --reviewer CIO-Gemini --commit <sha>`", file=sys.stderr)
            print("   注意：clone／全新環境不會帶 .git/CIO_APPROVED（它不在版控裡）→ 在該環境看到「整段範圍都未落紀錄」屬正常；", file=sys.stderr)
            print("        落紀錄請用 cio_approve.py／auto_record.py，不要手改檔案（TAB 分隔格式手改易錯，會被判為無紀錄）。", file=sys.stderr)
            log(base, f"REFUSED\t{a.script}\t{','.join(c[:12] for c, _ in blockers)}")
            return 3
        for c, _ in bad:
            if a.dry_run:
                print(f"[dry-run] 將補落 RECORD：{c[:12]}")
                continue
            ar = run([sys.executable, str(base / "auto_record.py"), "--script", f"{a.script}(range)",
                      "--commit", c], base, timeout=300)
            if ar.returncode != 0:
                print(f"❌ {c[:12]} 補落紀錄失敗 → 不推送：{((ar.stdout or '') + (ar.stderr or ''))[-200:]}",
                      file=sys.stderr)
                log(base, f"RECORD-FAIL\t{a.script}\t{c[:12]}")
                return 3
            print(f"✅ 補落 RECORD：{c[:12]}")

    # 3c) 發布授權閘門（PG-20261011 v2）—— 白名單 ＋ 本次實際變更集合
    #     必要性：3b 的 --own 由呼叫端自備（G1），無法證明「變更本身」有權發布；
    #     且舊守門只在 not pending 時生效。此閘門以「變更檔案集合」判定 AUTO/CIO，
    #     **不看 --script** → 呼叫端無法以自稱取得授權（R7 結構性消除）。
    #     放置於 dry-run 之前，使 --dry-run 亦能驗證閘門結果而不推送。
    try:
        sys.path.insert(0, str(base))
        from publish_gate import decide as _pg_decide  # noqa: E402
        _pg = _pg_decide(base, f"origin/{primary}", a.own, allowlist_ref="HEAD", head_ref=head)
    except Exception as _e:  # noqa: BLE001
        print(f"❌ 發布授權閘門載入失敗 → 不推送：{_e}", file=sys.stderr)
        log(base, f"GATE-ERROR\t{a.script}\t{str(_e)[:160]}")
        return 3
    if not _pg["ok"]:
        # 2026-10-16（TOCTOU 假失敗修正）：冪等成功路徑 ——
        #   本輪起始 HEAD 之外沒有其他未推內容（_n_self<=1）、且遠端在本輪期間已前進（_n_behind>0）
        #   → 表示本輪產出已被其他流程涵蓋上線（本腳本為「重產型」：隔日再跑即用最新狀態重算），
        #     此時再推必為 non-fast-forward。原行為直接回 rc=3 → cron 假報 failed
        #     （實例：nightly_dashboard_sync 22:15 commit，真 CIO 審查耗時約 40 分鐘，
        #      期間另一流程完成 commit+push 並把本輪產出一起帶上線）。
        _ids = [b["id"] for b in _pg["blockings"]]
        if _ids == ["RANGE_EMPTY"]:
            _self = run(["git", "rev-list", "--count", f"origin/{primary}..{head}"], base)
            _behind = run(["git", "rev-list", "--count", f"{head}..origin/{primary}"], base)
            try:
                _n_self = int((_self.stdout or "0").strip() or 0)
                _n_behind = int((_behind.stdout or "0").strip() or 0)
            except ValueError:
                _n_self, _n_behind = 1, 0
            # 2026-10-17（PEND-20261011-11 RF1）：本輪**根本沒產生 commit** ——
            #   無 staged 變更 → --auto-stage 沒東西可 stage → origin..HEAD 為空。
            #   這是 no-op，不是失敗：重產型腳本（radar_weekly／nightly／evening_sync…）
            #   在「輸入未變、產出逐位元相同」時必然走到這裡。原本一律 rc=3 →
            #   cron 假報 failed（2026-10-17 週六雷達即此：資料未更新、產出一致）。
            #   仍**明確印出**無變更（不靜默）：腳本若壞掉導致「本來該有變更卻沒有」，
            #   使用者會在訊息裡看到這行，不會被當成正常綠燈。
            if _n_self == 0:
                print("ℹ️ 本輪無新 commit（產出與遠端一致）→ 無事可推，判定 no-op 成功")
                log(base, f"NOOP-EMPTY\t{a.script}\t{head[:12]}\tbehind={_n_behind}")
                return 0
            if _n_behind > 0 and _n_self <= 1:
                print(f"ℹ️ 本輪期間遠端已前進 {_n_behind} 顆（其他流程已推送）→ "
                      f"本輪產出已被涵蓋、無事可推（重產型腳本，隔日再跑即重算）→ 判定冪等成功")
                log(base, f"IDEMPOTENT-BEHIND\t{a.script}\t{head[:12]}\tbehind={_n_behind}")
                return 0
        print(f"❌ 發布授權閘門拒絕（模式={_pg['mode']}，blocking {_pg['blocking_count']}）"
              f"→ 不推送", file=sys.stderr)
        for _b in _pg["blockings"]:
            print(f"   - [{_b['id']}] {_b['text']}", file=sys.stderr)
        log(base, f"GATE-REJECT\t{a.script}\t{_pg['mode']}\t"
                  f"{','.join(b['id'] for b in _pg['blockings'])}")
        return 3

    if a.dry_run:
        print(f"[dry-run] 將推送 {refs}（HEAD {head[:12]}）")
        return 0

    # 3b) --own 守門：即使沒有待補紀錄的 commit，也要確認「本 job 產出」已進 commit
    #     （否則會出現「紀錄說推了、內容其實是舊的」靜默落後）
    # 2026-10-19（INC）：原本把 --own 轉呼叫 `auto_record.py --dry-run`，但該支的健檢會要求
    #   「本 commit 只能走 AUTO 章」→ 只要本 job 產物含 index.html 等強制真 CIO 檔（雷達即如此），
    #   即使產出已全部進 commit、也已取得真 CIO RECORD，仍回非 0 → 永遠推不出去（10-19 實證：
    #   「本 job 產出未提交」但 git status 根本沒有 radar 檔）。改為本地比對工作區 dirty 清單，
    #   語義同 auto_record ④-1：fnmatch 全路徑或 basename。
    if a.own and not pending:
        st = run(["git", "status", "--porcelain"], base)
        dirty_paths: list[str] = []
        for _line in (st.stdout or "").splitlines():
            _p = _line[3:].strip()
            if " -> " in _p:                     # rename／copy：取新路徑
                _p = _p.split(" -> ", 1)[1]
            _p = _p.strip().strip('"')
            if _p:
                dirty_paths.append(_p)
        own_dirty = sorted({
            _p for _p in dirty_paths
            if any(fnmatch.fnmatch(_p, _pat) or fnmatch.fnmatch(os.path.basename(_p), _pat)
                   for _pat in a.own)
        })
        if own_dirty:
            print(f"❌ 本 job 產出未提交 → 不推送\n   {', '.join(own_dirty[:5])}", file=sys.stderr)
            log(base, f"OWN-DIRTY\t{a.script}\t{','.join(own_dirty[:5])}")
            return 3

    # 4) 推送（每支最多 3 次，2/5/10 秒退避）
    for ref in refs:
        lease = ":" in ref and ref.split(":")[0] != ref.split(":")[1]
        ok, last = False, None
        for attempt in range(3):
            last = push_once(base, ref, lease)
            if last.returncode == 0:
                ok = True
                break
            print(f"⚠️ push {ref} 第 {attempt + 1} 次失敗，重試中…〔{(last.stderr or '').strip().splitlines()[-1][:120] if (last.stderr or '').strip() else ''}〕")
            time.sleep([2, 5, 10][min(attempt, 2)])
        if not ok:
            err = ((last.stderr or "") + (last.stdout or "")).strip()[-300:]
            if is_network_failure(err):
                print(f"⚠️ push {ref} 失敗：判定為網路不通（非授權、非閘門問題）"
                      f"→ commit 留在本機，待線路恢復補推\n   {err}", file=sys.stderr)
                log(base, f"NET-PENDING\t{a.script}\t{ref}\t{head[:12]}\t{err[:120].replace(chr(10), ' ')}")
                return 0
            print(f"❌ push {ref} 重試 3 次仍失敗 → 本次未推送\n   {err}", file=sys.stderr)
            log(base, f"PUSH-FAIL\t{a.script}\t{ref}\t{head[:12]}\t{err[:160].replace(chr(10), ' ')}")
            return 4

    # 5) 驗證遠端真的前進（不是只信 returncode）
    if not a.no_verify:
        problems = []
        for ref in refs:
            branch = ref.split(":")[-1]
            rsha = remote_sha(base, branch)
            if rsha is None:
                problems.append(f"{branch}：讀不到遠端 sha")
            elif rsha != head:
                problems.append(f"{branch}：遠端 {rsha[:12]} ≠ 被推的 source {head[:12]}")
        if problems:
            msg = "；".join(problems)
            if all("讀不到遠端 sha" in p for p in problems):
                print(f"⚠️ 推送後讀不到遠端 sha（判定網路不通；push 本身已回 0）"
                      f"→ 待線路恢復再驗證\n   {msg}", file=sys.stderr)
                log(base, f"NET-PENDING\t{a.script}\t{msg[:120]}")
                return 0
            print(f"❌ 推送後驗證不符（線上是舊的）→ {msg}", file=sys.stderr)
            log(base, f"VERIFY-FAIL\t{a.script}\t{msg}")
            return 5
        print(f"✅ 已推送並驗證遠端 sha：{head[:12]}（{'、'.join(r.split(':')[-1] for r in refs)}）")
    else:
        print(f"✅ 已推送（未驗證遠端）：{head[:12]}")

    log(base, f"OK\t{a.script}\t{head[:12]}\t{len(pending)} 顆補紀錄")
    return 0


if __name__ == "__main__":
    sys.exit(main())
