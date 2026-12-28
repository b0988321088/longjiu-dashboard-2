#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""closeout_check.py — 龍九每日收工檢查（一鍵；stdlib only）

把收工要跑的檢查串成一支：原本要手動跑 6 支，現在一支跑完出報告。

步驟
----
1. **排程時點認領偵測**（INC-172）：找出「手動 fire 預先完成未來排程時點」的執行列
   → 這些會讓該次正式排程靜默消失（詳見 release_claimed_occurrences.py 檔頭）。
2. **閉環稽核**：`_audit_closeout.py`（舊值殘留／四源一致／GitHub Pages／git／鏡像／cron／監控檔／認領）。
3. **彙總**：印出結論 + 「需補跑的產出」清單（每筆給可直接複製的指令）。
4. **推送通道稽核**（v4 閘門配套）：`.git/PUSH_LANE.log` 近 24h 各通道使用次數；
   有「例外通道推程式檔」或「自動化以 TAG 推程式被擋」→ 列入問題（前者要補審、後者要遷移該路徑）。
   2026-09-15 起：點名的 commit 先用 `sha_state()` 複核 —— 已補審查紀錄／已上遠端／已被改寫成
   孤兒（不在 HEAD 歷史）者列為「已解決 ℹ️」，只有仍在推送範圍內又沒紀錄的才算 ❌。
5. **auto_record 警告稽核**（INC-180 配套）：`.git/AUTO_WARN.log` 近 24h 的 `data-dirty`／
   `code-dirty`／`range-missing`。前兩類是「別班或有人的未提交變更」（只記錄），
   `range-missing`（推送範圍內有 commit 無審查紀錄 → 那次 push 必定被閘門擋下）列入問題，
   但同樣先用 `sha_state()` 複核（被擋後改走 RECORD 重做、舊 commit 變孤兒者不列問題）。
6. **遠端同步稽核**（INC-236 配套）：本機 `HEAD` 必須等於 `origin/<當前分支>`。
   未推送 commit > 0 或落後遠端 → ❌。理由是閘門只驗「推送範圍內的 commit 有沒有紀錄」，
   推舊 commit 時範圍內沒有新 commit 所以全綠，於是「本機一路產出、遠端停在五天前」
   可以完全靜默（Pages 全站吃舊值）。「推得動」不等於「推對東西」，必須單獨量。
7. **真值一致性**（INC-233）：月支出口徑與儀表板安全線不得漂移（詳見 `step_consistency`）。
8. **驗證器執行心跳**（P0-1）：讀 `data/verifier_heartbeat.json` ——
   `NOT_RUN`（沒跑）／逾期未跑／`FAIL`（跑了但斷言未過）皆列問題（fail-closed）。
   三態不得混為一談；標準不得下調（6 條既有漂移在修好前不得當成 OK）。
9. **GitHub Pages 部署稽核**（2026-10-15 使用者核准）：push 出去 ≠ 部署成功。
   用 GitHub 公開 API 讀「頁面建置與部署」workflow 最新一版的結論：已完成且失敗 → ❌；
   仍在執行／剛 push 未建 run → ⏳（非問題）；查不到 → ⚠️ 明示未驗證（不偽裝通過）。
   為什麼：本機與遠端都同步、④ 的 Pages 檢查也過，線上仍可能停在舊版（deploy 逾時）。
10. **發布機制檔同步**（TD-20261031-01 防再發）：`release_auth.py`／`auto_push.py`／
   `.githooks/pre-push`／`.githooks/pre-commit` 必須「已追蹤 ＋ 工作區 == HEAD」。
   為什麼：事故隔離期間只能在改工作區（HOLD 禁 commit），機制會「能用但沒入庫」；
   clone／checkout 後消失，症狀是「授權了卻推不出去」且無跡可尋。
   實作：`tools/check_publish_mechanism_sync.py`（純讀）。

用法
----
    python closeout_check.py            # 檢查（不動任何東西）
    python closeout_check.py --fix      # 順便釋放被誤認領的時點（先備份 executions.db）
    python closeout_check.py --quiet    # 全綠時只印一行摘要
    python closeout_check.py --silent-ok  # 全綠完全不輸出（cron watchdog 用；有問題才吐整份報告）

exit code：0 = 全部通過；1 = 有問題（或仍有未釋放的認領）。
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import io
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent
LANE_LOG = REPO / ".git" / "PUSH_LANE.log"   # pre-push 閘門的逐筆通道留痕（v3 起）
WARN_LOG = REPO / ".git" / "AUTO_WARN.log"   # auto_record 的警告留痕（INC-180 起）
TOPOLOGY_FILE = REPO / ".git" / "REF_TOPOLOGY.json"  # ref 盤點報告（INC-236 延伸 Phase C，觀測用）
DEPLOY_REF = "origin/clean-main"      # Pages 唯一部署來源（= GitHub default branch，2026-10-07 盤點確認）
sys.path.insert(0, str(REPO))
import release_claimed_occurrences as rco  # noqa: E402
import auto_push as apush  # noqa: E402  （複核 range-missing 是否已補紀錄）
from account_floors import yongfeng_safe_line  # noqa: E402  2026-11-04：永豐安全線＝max(房貸月繳×3, 大戶門檻)

# 已解決狀態的說明字串（v4.2 收工稽核：只有 pending 才算問題）
SETTLED_REASON = {
    "approved": "該 commit 之後已取得審查紀錄",
    "remote": "已在 origin/<branch>（早就推出去，非在飛）",
    "obsolete": "已改寫、不在 HEAD 歷史 → 不會再進入任何推送範圍",
}


def _git(*args: str) -> str:
    p = subprocess.run(["git", *args], cwd=str(REPO), capture_output=True, text=True)
    return (p.stdout or "").strip()


def _is_ancestor(sha: str, ref: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", sha, ref],
                          cwd=str(REPO), capture_output=True).returncode == 0


def sha_state(sha: str) -> str:
    """判斷被閘門／稽核點名的 commit 現在該算不算問題（2026-09-15 新增）。

    回傳：
      approved：(commit, tree) 成對在 .git/CIO_APPROVED 有紀錄（真審或 AUTO 補審）→ 已解決
                （2026-11-27 核准鏈修復：原為「tree 有紀錄就當已解決」，會漏掉
                 「內容已核准、commit 被改寫」的待推 commit；現統一由
                 auto_push.tree_approved → approval_ledger 判成對鍵）
      remote  ：已是 origin/<branch> 的祖先（那顆早就成功推出去了）→ 已解決
      pending ：仍在 HEAD 歷史、未上遠端、又沒有紀錄 → ❌ 真問題（未來 push 必被閘門擋）
      obsolete：已不在 HEAD 歷史（被 amend/rebase 改寫或丟棄）→ ℹ️ 不會再進任何推送範圍

    背景：閘門擋下（TAG-BLOCKED-CODE）或被擋的那次推送範圍（range-missing）若之後改走
    RECORD 重做成新 commit，舊 commit 就變成孤兒；舊寫法只看 tree_approved，會讓這種
    「已改寫重做」的案件在稽核裡掛滿 24h（每晚誤報一次），實際上沒有任何東西待處理。
    """
    if apush.tree_approved(REPO, sha):
        return "approved"
    # 非 commit（例如誤抓到 tree hash）→ 保守視為未解決
    if subprocess.run(["git", "cat-file", "-t", sha], cwd=str(REPO),
                      capture_output=True, text=True).stdout.strip() != "commit":
        return "pending"
    branch = _git("rev-parse", "--abbrev-ref", "HEAD") or "HEAD"
    # 2026-09-28：本地分支 main 的 upstream 是 origin/main（舊線，早已落後），
    #   但實際部署/推送目標是 origin/clean-main（auto_push 明確推 HEAD:clean-main、Pages 讀 clean-main）。
    #   只比 origin/main 會把「早就推上 clean-main 的 commit」誤判 pending → 每日假紅。
    for _ref in (f"origin/{branch}", "origin/clean-main"):
        if _is_ancestor(sha, _ref):
            return "remote"
    if _is_ancestor(sha, "HEAD"):
        return "pending"
    return "obsolete"


def step_claims(fix: bool, quiet: bool) -> int:
    """回傳『未解決的認領數』。"""
    db = rco.default_db()
    jobs = rco.load_jobs()
    claims = rco.find_claims(db)
    if not claims:
        if not quiet:
            print("① 排程時點認領：✅ 乾淨（沒有被預先完成的未來時點）")
        return 0
    print(f"① 排程時點認領：❌ {len(claims)} 筆未來時點已被手動執行預先完成 → 該次排程會靜默消失")
    for c in claims:
        j = jobs.get(c["job_id"], {})
        print(f"   🔴 {c['job_id'][:12]} {(j.get('name') or '')[:26]}｜認領 {c['scheduled_instant']}")
        print(f"        補跑：{rco.rerun_hint(c['job_id'], jobs)}")
    if fix:
        bak = rco.release(db, claims)
        left = rco.find_claims(db)
        print(f"   🔧 已釋放 {len(claims)} 筆（備份 {bak.name}）→ 殘留 {len(left)} 筆")
        return len(left)
    print("   （未釋放。加 --fix 一鍵釋放後再補跑上面指令）")
    return len(claims)


def step_audit(quiet: bool) -> tuple:
    """回傳 (exit_code, 結論行, 完整輸出)。"""
    p = subprocess.run([sys.executable, str(REPO / "_audit_closeout.py")],
                       capture_output=True, text=True, cwd=str(REPO))
    out = (p.stdout or "") + (p.stderr or "")
    concl = next((l.strip() for l in out.splitlines() if l.startswith("閉環稽核結果")), "（無結論行）")
    if not quiet:
        print("\n② 閉環稽核輸出：\n" + out.rstrip())
    else:
        print(f"② 閉環稽核：{concl}")
    return p.returncode, concl, out


def step_push_lanes(quiet: bool) -> list:
    """③ 推送通道稽核（v4 閘門配套）：看 .git/PUSH_LANE.log 近 24h 各通道使用次數。

    通道：RECORD（CIO 審查紀錄）／TAG（[cioreviewed] 純資料）／SKIPREVIEW／DELETE。
    問題條件（回傳問題清單）：
      - SKIPREVIEW-CODE：走例外通道且含程式檔（未經真審就上線）→ 必須回頭補審
      - TAG-BLOCKED-CODE：自動化想用 TAG 推程式被擋下 → 該路徑需遷移到 RECORD（會靜默斷推，要提早處理）
    """
    problems: list = []
    if not LANE_LOG.exists():
        if not quiet:
            print("③ 推送通道：⚪ 尚無 PUSH_LANE.log（閘門 v3 起才寫）")
        return problems
    cut = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)
    counts: dict = {}
    flagged: list = []
    for ln in LANE_LOG.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = ln.split("\t")
        if len(parts) < 4:
            continue
        try:
            ts = dt.datetime.strptime(parts[0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        except Exception:
            continue
        if ts < cut:
            continue
        lane = parts[1]
        counts[lane] = counts.get(lane, 0) + 1
        if lane in ("SKIPREVIEW-CODE", "TAG-BLOCKED-CODE"):
            flagged.append((lane, parts[2], sha_state(parts[2])))
    if not quiet:
        used = "、".join(f"{k}×{v}" for k, v in sorted(counts.items())) or "無推送"
        print(f"③ 推送通道（近 24h）：{used}")
    settled: list = []
    for lane, sha, st in flagged:
        tag = f"{lane} {sha[:12]}"
        if st != "pending":
            settled.append(f"{tag}｜{SETTLED_REASON[st]}")
            continue
        if lane == "SKIPREVIEW-CODE":
            problems.append(f"程式檔走例外通道（未經真審、仍在推送範圍）：{tag}")
        else:
            problems.append(f"自動化以 TAG 推程式被擋（該路徑需改走 RECORD、仍在推送範圍）：{tag}")
    if not quiet and settled:
        print(f"   （已解決、不列問題：{len(settled)} 筆）")
        for s in settled:
            print(f"     ℹ️ {s}")
    return problems


def step_auto_warns(quiet: bool) -> list:
    """④ auto_record 警告稽核（近 24h）：`.git/AUTO_WARN.log`。

    INC-180：警告若只印在 cron 的 stdout 等於沒人看到 → 收進每日收工稽核。
    kind：data-dirty（他班未提交資料檔）／code-dirty（工作區有人留著未提交程式檔）／
          range-missing（推送範圍內有 commit 無審查紀錄 → 該次 push 必定被閘門擋下）。
    只有 range-missing 列入問題（data/code-dirty 是常態，記錄供追蹤）。
    """
    problems: list = []
    if not WARN_LOG.exists():
        if not quiet:
            print("④ auto_record 警告：⚪ 尚無 AUTO_WARN.log（INC-180 起才寫）")
        return problems
    cut = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)
    counts: dict = {}
    last: dict = {}
    missed: list = []
    resolved: list = []
    for ln in WARN_LOG.read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = ln.split("\t")
        if len(parts) < 5:
            continue
        try:
            ts = dt.datetime.strptime(parts[0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        except Exception:
            continue
        if ts < cut:
            continue
        kind = parts[3]
        counts[kind] = counts.get(kind, 0) + 1
        last[kind] = f"{parts[1]} {parts[2]}｜{parts[4][:70]}"
        if kind == "range-missing":
            # 逐顆複核：被點名的 commit 若之後已補上審查紀錄／已上遠端／已被改寫 → 視為已解決，不列問題
            # （否則一筆「當下落後、稍後補齊」的正常過程會在稽核裡掛 24 小時）
            shas = re.findall(r"\b[0-9a-f]{7,40}\b", parts[4])
            unresolved = [s for s in shas if sha_state(s) == "pending"]
            if unresolved:
                missed.append(f"{parts[1]} {parts[2]}｜{parts[4][:70]}")
            else:
                resolved.append(f"{parts[1]} {parts[2]}")
    if not quiet:
        used = "、".join(f"{k}×{v}" for k, v in sorted(counts.items())) or "無警告"
        print(f"④ auto_record 警告（近 24h）：{used}")
        for k in sorted(last):
            print(f"   - {k} 最後：{last[k]}")
        if resolved:
            print(f"   （range-missing 已補紀錄／已改寫、不列問題：{len(resolved)} 筆）")
        if not missed and (counts or resolved):
            print("   ℹ️ 以上皆為他班／歷史 range 的未提交檔或已補紀錄案件 → 非本次問題（真問題只有 range-missing 未補）")
    for x in missed:
        problems.append(f"推送範圍有 commit 無審查紀錄（該次 push 會被擋）：{x}")
    return problems


SNAP_FILE = REPO / "snapshot.json"
INDEX_FILE = REPO / "index.html"
LIFE_ACCOUNT_MIN = "40000"   # 玉山／富邦生活帳戶安全線（4 萬，刻意常數；非 3 個月支出）
MASKED_TOKENS = {"●●●", "•••"}   # public_mask 的遮蔽哨兵（公開面政策；語意＝已遮蔽但需與真值一致）
# 行庫卡 key → snapshot.cash_detail 帳戶名（口徑與 build_dashboard 的 _bank_state 相同）
_BANK_KEY2SNAP = {
    "cathay":  ("活期儲蓄存款", "數位存款帳戶２類"),
    "taiwan":  ("敦南Richart子帳戶", "文心綜活儲存款-薪轉", "敦南Richart數位一般帳戶"),
    "sinopac": ("營業部DAWHO活期儲蓄存款", "市政分行活期儲蓄存款"),
    "yushan":  ("臺幣綜存",),
    "fubon":   ("數位活儲",),
}
EXPECT_SAFE_ANCHORS = 1      # 「月支出×3」安全線錨點數（2026-09-28 起只剩台新；國泰／永豐改自身房貸口徑）
EXPECT_LOAN_SAFE_ANCHORS = 2 # 「房貸月繳×3」安全線錨點數（國泰 safe_line_cathay／永豐 safe_line_sinopac）
EXPECT_BANK_MIN = 3          # 銀行卡門檻數（國泰／台新／永豐；將來銀行 2026-09-28 移除）
EXPECT_LIFE_MIN = 2          # 生活帳戶門檻數（玉山／台北富邦）


def _hold_block_has_exit(src: str) -> bool:
    """pre-commit 的 PUSH_HOLD 區塊裡是否有 `exit 1`（凍結 commit＝語意錯誤）。

    2026-11-19（使用者核准收尾）：原實作用單一正則 `PUSH_HOLD.*?(?=\nfi\b)` 抓區塊，
    只要區塊內出現字串 `fi`（確認提示、註解、變數名）就會提早截斷 → 判定失真。
    改為逐行掃描：從含 PUSH_HOLD 的 if 起始行起，追蹤 if/fi 巢狀深度，只取同層的 fi，
    區塊內任何 `exit 1` 即判定為「凍結 commit」。
    """
    lines = (src or "").splitlines()
    start = None
    for i, ln in enumerate(lines):
        if "PUSH_HOLD" in ln and re.match(r"\s*if\b", ln):
            start = i
            break
    if start is None:
        return False                      # hook 沒有 PUSH_HOLD 檢查 → 不在此步判定
    depth = 0
    for ln in lines[start:]:
        code = ln.strip()
        if re.match(r"if\b", code):
            depth += 1
        elif code == "fi" or code.startswith("fi ") or code.startswith("fi;"):
            depth -= 1
            if depth <= 0:
                return False
        elif re.match(r"exit\s+1\b", code):
            return True
    return False


def step_hold_semantics(quiet: bool) -> list:
    """⑪ HOLD 語意自檢（2026-11-19 二次故障事故）。

    凍結的目標是「發布」，不是「入庫」。若 .git/PUSH_HOLD 生效而 pre-commit
    仍會 exit 1，當天 22:38 收尾提交會被拒 → 當日產物堆在工作區 → 本檢查 ②
    必然失敗，且 cron 連續告警三次才被人看到。這條自檢把「上鎖造成二次故障」
    變成當日可見、可定位的問題，而不是三天後才回頭查。
    """
    if not (REPO / ".git" / "PUSH_HOLD").exists():
        return []
    hook = REPO / ".githooks" / "pre-commit"
    try:
        src = hook.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    if _hold_block_has_exit(src):
        if not quiet:
            print("⑪ HOLD 語意：❌ pre-commit 在 HOLD 生效時拒絕 commit → 當日產物無法入庫")
        return ["HOLD 語意矛盾：pre-commit 凍結 commit（凍結應只作用於發布）→ 收工檢查 ②（未提交）必失敗；"
                "修法：`.githooks/pre-commit` 改為僅警告，或跑 tools/hold_impact_preview.py 診斷"]
    if not quiet:
        print("⑪ HOLD 語意：✅ 只凍結發布、允許入庫")
    return []


def step_remote_sync(quiet: bool) -> list:
    """⑤ 遠端同步稽核（2026-09-21 INC-236）：本機不得有「推不上去」的 commit 累積。

    INC-236 實例：refspec 左手寫成舊的 local main，把 9/16 的內容當成新進度推上
    origin/clean-main（git push 回 0、看起來成功），本機 clean-main 卻一路 commit 到
    5 天後才被使用者發現（Pages 全站吃 9/14-9/16 的舊值、226 顆未上線）。
    閘門驗的是「推送範圍內每顆 commit 有無審查紀錄」——推舊 commit 時範圍內沒有新
    commit，所以全部通過。「推得動」與「推對東西」是兩件事，必須另外量。

    檢查（HEAD 必須等於 origin/<當前分支>）：
      - 未推送 commit 數 > 0 → ❌（並印出最早幾顆，方便直接追）
      - 落後遠端（origin 有本機沒有的）→ ❌（有人從別處推過、本機該 pull/rebase）
      - 讀不到 origin/<branch>（未 fetch／無 upstream）→ ⚠️ 印出、不算問題（首次推送情境）
    """
    problems: list = []
    branch = _git("rev-parse", "--abbrev-ref", "HEAD")
    if not branch or branch == "HEAD":
        problems.append("遠端同步：HEAD 處於 detached（不在任何分支上）→ 推送會推錯東西")
        return problems
    # 2026-09-24 修正（INC-236 補強）：推送目標固定是 clean-main
    # （auto_push.py DEFAULT_REFS = ["HEAD:clean-main"]），故遠端同步的比對基準一律取
    # origin/clean-main，不隨當前分支變動 —— 本機常態在 main 上作業（推 HEAD→origin/clean-main），
    # 拿 origin/main 當基準會誤報（9/24 22:40「main 領先 origin/main 2 顆」即此類）。
    # 但直接跳過非 clean-main 分支會讓 INC-236（本機一路產出、Pages 吃舊值）失去守門 → 不採跳過。
    remote_ref = "origin/clean-main"
    if subprocess.run(["git", "rev-parse", "--verify", "--quiet", remote_ref],
                      cwd=str(REPO), capture_output=True, text=True).returncode != 0:
        if not quiet:
            print(f"⑤ 遠端同步：⚪ 讀不到 {remote_ref}（未 fetch／尚無 upstream）→ 略過")
        return problems

    ahead = _git("rev-list", "--count", f"{remote_ref}..HEAD")
    behind = _git("rev-list", "--count", f"HEAD..{remote_ref}")
    try:
        n_ahead, n_behind = int(ahead or 0), int(behind or 0)
    except ValueError:
        if not quiet:
            print(f"⑤ 遠端同步：⚪ 解析 rev-list 失敗（{ahead!r}/{behind!r}）→ 略過")
        return problems

    if n_ahead == 0 and n_behind == 0:
        if not quiet:
            print(f"⑤ 遠端同步：✅ {branch} == {remote_ref}（{_git('rev-parse', '--short', 'HEAD')}）")
        return problems

    # 2026-11-19：PUSH_HOLD 生效期間，「本機領先遠端」是刻意的治理狀態（發布待授權），
    # 不是 INC-236 那種「以為推了其實沒推」的事故。→ 列為預期、不計入 problems，
    # 但保留可見輸出（不靜默）；HOLD 解除後自動恢復嚴格判定，不會掩蓋真漏推。
    _hold = (Path(__file__).resolve().parent / ".git" / "PUSH_HOLD").exists()
    if n_ahead:
        oldest = _git("log", "--oneline", "--reverse", f"{remote_ref}..HEAD").splitlines()[:3]
        if _hold:
            if not quiet:
                print(f"⑤ 遠端同步：⏸️ {n_ahead} 顆未推送（PUSH_HOLD 生效中 → 預期，非漏推）")
                for ln in oldest:
                    print(f"     - {ln}")
                # 2026-11-19（使用者核准收尾）：HOLD 期間不列問題，但「線上實際落後多久」
                #   必須可見 —— 否則凍結久了會誤以為線上是最新的（11/19 就是落後一整天仍全綠）。
                _dep = _git("log", "-1", "--format=%cI", remote_ref).strip()
                if _dep:
                    try:
                        _ts = dt.datetime.fromisoformat(_dep)
                        _days = (dt.datetime.now(_ts.tzinfo) - _ts).days
                        _span = f"已 {_days} 天未更新" if _days >= 1 else "今日更新過"
                    except ValueError:
                        _span = "時間無法解析"
                    print(f"   線上現況：{remote_ref} 停在 {_dep[:16].replace('T', ' ')}"
                          f"（{_span}）→ 上面這 {n_ahead} 顆的內容尚未上線，非最新版")
        else:
            problems.append(
                f"遠端同步：{n_ahead} 顆 commit 未推送（{branch} 領先 {remote_ref}）→ Pages 吃舊值"
            )
            if not quiet:
                print(f"⑤ 遠端同步：❌ {n_ahead} 顆未推送")
                for ln in oldest:
                    print(f"     - {ln}")
                print("   修法：git push --force-with-lease origin HEAD:clean-main")
    if n_behind:
        problems.append(f"遠端同步：本機落後 {remote_ref} {n_behind} 顆（別處推過，需 pull/rebase）")
        if not quiet:
            print(f"⑤ 遠端同步：❌ 落後 {n_behind} 顆 → git fetch && git rebase origin/clean-main")
    return problems


def step_consistency(quiet: bool) -> list:
    """⑥ 真值一致性（2026-09-21 INC-233）：月支出口徑與儀表板安全線不得靜默漂移。

    檢查：
      - snapshot：monthly_expense_cash + monthly_expense_accrual == monthly_expense（缺欄位／非數字＝❌）
      - snapshot：若殘留 monthly_fixed_expense.分層 重複來源 → 必須與頂層同值（單一來源＝缺席才正常）
      - index.html：safe_line 錨點與 data-min 門檻數量必須齊全、值等於月支出×3；不得殘留佔位符
    原則：畸形值不得讓本步拋例外（否則 cron --silent-ok 只剩 traceback、丟掉整份問題清單）。
    """
    import json as _json

    def _num(v):
        """寬鬆轉數字：None／布林／空字串／千分位／浮點 → int；真的非數字才回 None（由呼叫端列為問題）。"""
        if v is None or isinstance(v, bool):
            return None
        try:
            return int(float(str(v).replace(",", "").strip()))
        except Exception:
            return None

    problems: list = []
    expense = cash = accrual = None   # 先綁定：畸形 snapshot 時摘要列印也不得 UnboundLocalError
    try:
        snap = _json.loads(SNAP_FILE.read_text(encoding="utf-8"))
    except Exception as e:                                     # snapshot 壞掉不算本步問題（別班會亮）
        if not quiet:
            print(f"⑥ 真值一致性：⚪ 無法讀 snapshot（{e}）")
        return problems
    try:                        # ① snapshot 側（獨立 try：這裡壞掉不得遮住儀表板檢查）
        if not isinstance(snap, dict):
            raise TypeError(f"snapshot 根不是物件（{type(snap).__name__}）")
        expense = _num(snap.get("monthly_expense"))
        if expense is None:
            problems.append(f"monthly_expense 不是數字（{snap.get('monthly_expense')!r}）")
        cash = _num(snap.get("monthly_expense_cash"))
        accrual = _num(snap.get("monthly_expense_accrual"))
        if snap.get("monthly_expense_cash") is None or snap.get("monthly_expense_accrual") is None:
            problems.append("月支出分層欄位缺失（monthly_expense_cash／monthly_expense_accrual）→ 無法驗證現金扣帳口徑")
        elif cash is None or accrual is None:
            problems.append(f"月支出分層非數字（現金 {snap.get('monthly_expense_cash')!r}／帳上 {snap.get('monthly_expense_accrual')!r}）")
        elif expense is not None and cash + accrual != expense:
            problems.append(f"月支出分層不合：現金扣帳 {cash} + 帳上計息 {accrual} ≠ 月支出 {expense}")
        mfe = snap.get("monthly_fixed_expense")
        if mfe is not None and not isinstance(mfe, dict):
            problems.append(f"monthly_fixed_expense 型別異常（{type(mfe).__name__}）")
        lay = (mfe or {}).get("分層") if isinstance(mfe, dict) else None
        if isinstance(lay, dict):   # 單一來源＝不該有這個副本；有副本就必須同值（2026-09-21 已刪除重複來源）
            for k, v in (("現金扣帳合計", cash), ("帳上計息合計", accrual), ("合計", expense)):
                if v is None:
                    continue
                if _num(lay.get(k)) != v:
                    problems.append(f"分層副本漂移：monthly_fixed_expense.分層.{k}={lay.get(k)!r} ≠ {v}")
        elif lay is not None:
            problems.append(f"monthly_fixed_expense.分層 型別異常（{type(lay).__name__}）")
    except Exception as e:
        problems.append(f"真值一致性（snapshot 側）檢查異常：{type(e).__name__}: {e}")
    try:                        # ② 產出側
        if expense is None:
            if not quiet:
                print("⑥ 真值一致性：⚪ monthly_expense 無法解析，儀表板比對略過")
        else:
            # 2026-09-28 使用者裁示：房貸扣款行安全線＝自身房貸月繳×3（國泰／永豐）；台新＝月支出×3。
            #   期望值一律由 snapshot 現算（禁寫死），真值一動門檻跟著動。
            try:   # 2026-10-01：國泰月繳改讀派生真值（rate×本金/12），與產出側同源
                from mortgage_rate import cathay_monthly as _cg_mo_safe
                _cat_loan = _num(_cg_mo_safe(snap))
            except Exception:
                _cat_loan = _num(snap.get("mortgage_cathay_monthly"))
            _sin_loan = _num(snap.get("mortgage_sinopac_monthly"))
            for _nm, _lv in (("mortgage_cathay_monthly", _cat_loan), ("mortgage_sinopac_monthly", _sin_loan)):
                if _lv is None or _lv <= 0:
                    problems.append(f"snapshot 房貸月繳欄位不可用（{_nm}={snap.get(_nm)!r}）→ 無法驗證房貸口徑安全線")
            safe3 = expense * 3
            want = f"{safe3:,}"
            want_cat = None
            try:   # 2026-12-28：國泰安全線＝(房貸月繳＋基金質押息)×3（與產出側同源）
                from mortgage_rate import cathay_account_out as _cg_out
                _co = _cg_out(snap) or {}
                if _co.get("安全線"):
                    want_cat = f"{_co['安全線']:,}"
                else:
                    if not quiet:
                        print(f"⑥ 真值一致性：⚠️ 國泰安全線缺真值（{'、'.join(_co.get('缺') or [])}）")
            except Exception as _e:
                if not quiet:
                    print(f"⑥ 真值一致性：⚠️ 國泰安全線派生失敗（{type(_e).__name__}）")
            # 2026-11-04 使用者裁示：永豐安全線＝max(房貸月繳×3, 大戶門檻 300,000)（與產出層同源）
            want_sin = f"{yongfeng_safe_line(_sin_loan * 3):,.0f}" if _sin_loan is not None else None
            if not INDEX_FILE.exists():
                problems.append(f"index.html 不存在（無法驗證安全線 {want}）")
            else:
                html = INDEX_FILE.read_text(encoding="utf-8", errors="replace")
                def _anchors(key: str) -> list:
                    return re.findall('data-k="%s">([^<]*)<' % re.escape(key), html)
                # 2026-10-12 資安處置：公開頁行庫餘額／安全線已由 public_mask 遮蔽為哨兵值。
                #   本檢查的意圖（頁面必須與真值一致）不變：值＝真值 **或** 哨兵皆算一致，
                #   其餘（舊值／寫死值）一律仍判 ❌，不放寬。
                anchors = _anchors("safe_line")           # 月支出×3（台新）
                bad = sorted({v for v in anchors if v != want and v not in MASKED_TOKENS})
                if bad:
                    problems.append(f"index.html 安全線錨點為 {bad}（應為 {want}＝月支出 {expense:,}×3）")
                if len(anchors) != EXPECT_SAFE_ANCHORS:
                    problems.append(f"index.html 安全線錨點數量 {len(anchors)} ≠ {EXPECT_SAFE_ANCHORS}（元素被刪／結構變動）")
                for _k, _w, _lbl in (("safe_line_cathay", want_cat, "國泰(房貸月繳＋基金質押息)×3"),
                                     ("safe_line_sinopac", want_sin, "永豐 max(房貸月繳×3, 大戶門檻)")):
                    _a = _anchors(_k)
                    if _w is None:
                        problems.append(f"index.html {_k} 無法驗證：snapshot 缺房貸月繳值（mortgage_*_monthly）")
                        continue
                    _bad2 = sorted({v for v in _a if v != _w and v not in MASKED_TOKENS})
                    if _bad2:
                        problems.append(f"index.html {_k} 錨點為 {_bad2}（應為 {_w}＝{_lbl}）")
                    if len(_a) != 1:
                        problems.append(f"index.html {_k} 錨點數量 {len(_a)} ≠ 1（房貸往來行庫卡片被改動）")
                mins = re.findall('data-min="([^"]*)"', html)
                life = [v for v in mins if v == LIFE_ACCOUNT_MIN]
                bank = [v for v in mins if v != LIFE_ACCOUNT_MIN]
                # data-min 是未加千分位的原始數字（want* 為顯示格式）→ 比對用原始值
                _allowed = {str(safe3)}
                # 2026-12-28：國泰門檻＝(房貸月繳＋基金質押息)×3（want_cat 由 cathay_account_out 派生）
                if want_cat:
                    _allowed.add(want_cat.replace(",", ""))
                if _sin_loan:
                    _allowed.add(str(int(yongfeng_safe_line(_sin_loan * 3))))
                for v in sorted(set(bank)):
                    if not v.isdigit():
                        problems.append(f"index.html 銀行卡門檻格式錯誤 {v!r}（JS Number() 會得 NaN）")
                    elif v not in _allowed:
                        problems.append(f"index.html 銀行卡門檻不在允許集合（月支出×3={want}／國泰(房貸＋質押息)×3={want_cat}／"
                                        f"永豐 max(房貸×3, 大戶門檻)={want_sin}）：{v}")
                if len(bank) != EXPECT_BANK_MIN:
                    problems.append(f"index.html 銀行卡門檻數量 {len(bank)} ≠ {EXPECT_BANK_MIN}")
                if len(life) != EXPECT_LIFE_MIN:
                    problems.append(f"index.html 生活帳戶門檻數量 {len(life)} ≠ {EXPECT_LIFE_MIN}")
                # 2026-09-28（CIO 審查）：卡片靜態配色／狀態字樣必須與門檻一致
                #   （防 build_dashboard 的對齊 regex 靜默失配 → 藍框紅字或假充裕）
                _cd_snap = snap.get("cash_detail", {}) or {}
                def _bank_truth(key: str):
                    return sum((_num(_cd_snap.get(_k)) or 0) for _k in _BANK_KEY2SNAP.get(key, ()))
                _cpat = re.compile(
                    r'<div class="border-(red|blue)-500/20 bg-\1-500/10 p-4 rounded-xl space-y-1">'
                    r'<div class="flex justify-between text-xs font-bold text-(red-400|blue-300)">'
                    r'<span>([^<]*)</span><span class="bank-status" data-val-k="([a-z]+)"[^>]*data-min="([0-9]*)"[^>]*>([^<]*)</span>'
                    r'</div><p class="text-lg[^"]*"><span data-k="\4">([^<]*)</span>')
                _n_cards = 0
                for _m in _cpat.finditer(html):
                    _col, _tcol, _name, _key, _minv, _stext, _val = _m.groups()
                    _n_cards += 1
                    # 2026-10-12 資安處置：顯示值可能為哨兵（●●●）→ 此時以 snapshot 真值判定，
                    #   否則本檢查會把正確的遮蔽誤判成「餘 0 vs 門檻」而全排假紅。
                    _v = None if _val.strip() in MASKED_TOKENS else _num(_val)
                    if _v is None:
                        _v = _bank_truth(_key)
                    _mn = _num(_minv) or 0
                    _want_ok = _v >= _mn
                    if _want_ok != (_col == "blue"):
                        problems.append(f"index.html {_name} 卡片配色與門檻不一致（餘 {_v:,} vs 門檻 {_mn:,} → 應為 {'🟢' if _want_ok else '🔴'}）")
                    _want_txt = "🟢 充裕" if _want_ok else "🔴 警報"
                    if _stext.strip() != _want_txt:
                        problems.append(f"index.html {_name} 狀態文字 {_stext.strip()!r} ≠ {_want_txt}")
                    if _tcol != ("blue-300" if _want_ok else "red-400"):
                        problems.append(f"index.html {_name} 標題配色 {_tcol} 與狀態不符")
                if _n_cards != 5:
                    problems.append(f"index.html 行庫卡片數 {_n_cards} ≠ 5（國泰／台新／永豐／玉山／富邦；結構被動過）")
                for _ph in ("__SAFE_LINE_RAW__", "__SAFE_LINE_CATHAY_RAW__", "__SAFE_LINE_SINOPAC_RAW__"):
                    if _ph in html:
                        problems.append(f"index.html 殘留未取代佔位符 {_ph}")
    except Exception as e:
        problems.append(f"真值一致性（index.html 側）檢查異常：{type(e).__name__}: {e}")
    if not quiet:
        _c = f"{cash:,}" if cash is not None else "—"
        _a = f"{accrual:,}" if accrual is not None else "—"
        _e = f"{expense:,}" if expense is not None else "—"
        print(f"⑥ 真值一致性：月支出 {_e}（現金 {_c}＋帳上 {_a}）"
              f"｜{'❌ ' + str(len(problems)) + ' 項' if problems else '✅'}")
    return problems


# ── ⑦ 門檻／不變式閘門（2026-10-04 INC：收工稽核的涵蓋面缺口）────────────────
# 缺口：本檔的 15 類稽核「不含」check_thresholds 的 blocking 不變式（含「未閉環 pending 卡狀態
#       不得含隱藏關鍵字」）。實踩：一張完成卡狀態含「已完成」→ build_dashboard 以子字串過濾
#       使整卡靜默隱藏數日，而收工稽核仍報「全部通過 ✅」。
# 責任分離：check_thresholds.py 仍是唯一 threshold／invariant checker；本步**只呼叫它的
#       blocking contract（rc）**，不在此重寫任何斷言（否則就成為第二份真值）。
# 為何 --sot-only：日報渲染行比對（INC-238）讀磁碟上「當日」日報檔、且必須與同期 snapshot 同源；
#       22:00 晚報校準會合法地移動 snapshot → 收工時跑它屬「設計上必然假失敗」，那是產報時序
#       關卡（已由 sync_all 步驟 2 以 --sot-only ＋ 產報後 --report-only 負責）。
#       --sot-only 仍涵蓋全部不變式：SoT 完整性／消費端引用／決策端現金口徑／雙維度自洽／
#       負債月息口徑／穿透完整性／基金口徑閉合／舊門檻字面／真值層（含 pending 隱藏關鍵字）。
# fail-closed：腳本不存在／逾時／無法執行／rc≠0 → 一律回傳問題（不得宣告收工全綠）。
THRESHOLD_CHECKER = REPO / "check_thresholds.py"
THRESHOLD_ARGS = ("--sot-only",)
THRESHOLD_TIMEOUT = 180
# 2026-11-11（使用者核准）：風險煞車優先序的可測斷言（US30Y 煞車期間不得出現任何交易型動作）。
# 這條原本只存在於人的記憶裡；CIO 質疑③指出「超標 vs 煞車」的優先序不能靠記住 → 每天跑。
BRAKE_CHECKER = REPO / "check_risk_brake_priority.py"
BRAKE_TIMEOUT = 120


def step_threshold_invariants(quiet: bool, checker: Path | None = None) -> list:
    """⑦ 呼叫 check_thresholds.py 的 blocking contract；FAIL → 回傳問題清單（fail-closed）。

    checker：**僅供測試**注入沙盒副本（預設＝正式腳本）。刻意不做成環境變數開關，
             以免有人用環境變數把閘門指到假腳本。
    副作用：無——檢查器為純讀取，且強制 LJ_NO_TELEGRAM=1（不推 Telegram／Notion、不開瀏覽器）。
    """
    ck = Path(checker) if checker else THRESHOLD_CHECKER
    if not ck.exists():
        return [f"門檻不變式檢查器不存在：{ck}（fail-closed，不得宣告收工全綠）"]
    env = dict(os.environ)
    env["LJ_NO_TELEGRAM"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        p = subprocess.run([sys.executable, str(ck), *THRESHOLD_ARGS],
                           cwd=str(ck.parent), capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           timeout=THRESHOLD_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return [f"門檻不變式檢查逾時（>{THRESHOLD_TIMEOUT}s）→ fail-closed"]
    except Exception as e:
        return [f"門檻不變式檢查無法執行：{type(e).__name__}: {e} → fail-closed"]

    out = p.stdout or ""
    err = p.stderr or ""
    if p.returncode != 0:
        # stdout/stderr 一律保留：不能只留下「檢查失敗」四個字
        print("⑦ 門檻／不變式（check_thresholds.py --sot-only）：❌ FAIL")
        for ln in out.rstrip().splitlines()[-40:]:
            print("   " + ln)
        if err.strip():
            for ln in err.rstrip().splitlines()[-20:]:
                print("   [stderr] " + ln)
        bad = [ln.strip() for ln in out.splitlines() if ln.strip().startswith("❌")]
        head = "；".join(bad[:5]) if bad else f"rc={p.returncode}（無 ❌ 行，詳見上方原始輸出）"
        return [f"門檻不變式檢查 FAIL（rc={p.returncode}）：{head}"]
    if not quiet:
        print("⑦ 門檻／不變式（check_thresholds.py --sot-only）：✅")
    return []


def step_brake_priority(quiet: bool) -> list:
    """⑦b 風險煞車優先序（check_risk_brake_priority.py）——煞車期間出現任何交易型動作即 FAIL。

    為什麼獨立成一步：⑦ 驗的是「門檻口徑」，這步驗的是「優先序與 no-op 行為」。
    兩者失效模式不同——口徑全對但順序錯（防守桶分支排在凍結之前），照樣會輸出增持
    並帶金額（2026-11-11 實測：舊碼 B4/B6 就是這樣 FAIL）。純讀取，不改任何檔案。
    """
    if not BRAKE_CHECKER.exists():
        return [f"風險煞車檢查器不存在：{BRAKE_CHECKER}（fail-closed，不得宣告收工全綠）"]
    env = dict(os.environ)
    env["LJ_NO_TELEGRAM"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        p = subprocess.run([sys.executable, str(BRAKE_CHECKER)],
                           cwd=str(BRAKE_CHECKER.parent), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=BRAKE_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return [f"風險煞車優先序檢查逾時（>{BRAKE_TIMEOUT}s）→ fail-closed"]
    except Exception as e:                                   # noqa: BLE001
        return [f"風險煞車優先序檢查無法執行：{type(e).__name__}: {e} → fail-closed"]
    out = (p.stdout or "").rstrip()
    if p.returncode != 0:
        print("⑦b 風險煞車優先序（check_risk_brake_priority.py）：❌ FAIL")
        for ln in out.splitlines()[-20:]:
            print("   " + ln)
        bad = [ln.strip() for ln in out.splitlines() if ln.strip().startswith("❌")]
        head = "；".join(bad[:4]) if bad else f"rc={p.returncode}（無 ❌ 行，詳見上方輸出）"
        return [f"風險煞車優先序 FAIL（rc={p.returncode}）：{head}"]
    if not quiet:
        print("⑦b 風險煞車優先序（check_risk_brake_priority.py）：✅")
    return []


# ── ⑧ 驗證器執行心跳（P0-1，2026-10-05 使用者核准）─────────────────────────────
# 缺口：tools/verify_ficriteria.py（留停 FI 門檻回歸保護）自 2026-10-03 起
#       AttributeError 全死、連續兩天未被偵測。根因不是它壞，而是**沒有呼叫端**
#       —— 沒有呼叫端就沒有心跳，「沒跑」與「跑了但失敗」同一個狀態（都＝什麼都沒有）。
# 責任分離：本步**只讀**心跳檔（data/verifier_heartbeat.json），不重跑驗證器；
#       重跑由 tools/run_verifier_heartbeat.py 專責（cron 每日呼叫）。
# fail-closed：檔缺／NOT_RUN／逾期未跑／FAIL → 一律回傳問題（不得宣告收工全綠）。
# 標準不得下調：驗證器在修好前即使「已知」也不得當成 OK；2026-10-13 修復後真實結果為
#       57 PASS / 0 FAIL（rc=0），本步仍只認「心跳檔本身」與其版本指紋，不因已知而放行。
# TD-20261013-07（使用者 2026-10-13 裁決，三項範圍之一）：心跳必須能證明其 PASS 對應
#       **當前**真值與**當前**驗證器版本；真值或驗證器在心跳之後被改寫 → 該 PASS 不得沿用。
#       同時：cron wrapper（wrappers/run_verifier_heartbeat.py）設計上恆回 rc=0，
#       「排程程序執行成功」≠「驗證器通過」；本步輸出必須把兩者分開講清楚。
HEARTBEAT_FILE = REPO / "data" / "verifier_heartbeat.json"
HEARTBEAT_STALE_HOURS = 48   # 每日排程；容忍一次漏跑，超過即視為「沒跑」
SNAPSHOT_FILE = REPO / "snapshot.json"
VERIFIER_FILE = REPO / "tools" / "verify_ficriteria.py"


def _file_mtime_iso(p: Path):
    """檔案 mtime → 台北時區 ISO 字串（與 tools/run_verifier_heartbeat.py:_mtime_iso 同口徑）。"""
    try:
        tpe = dt.timezone(dt.timedelta(hours=8))
        return dt.datetime.fromtimestamp(p.stat().st_mtime, tpe).isoformat()
    except OSError:
        return None


def _hb_version_problems(hb: dict) -> list:
    """心跳版本指紋 vs 當前檔案版本（TD-20261013-07 項一）。

    心跳的 PASS 只證明「跑的那一刻」；真值（snapshot.json）或驗證器
    （tools/verify_ficriteria.py）在心跳之後被改寫時，該 PASS 不能沿用到當前版本，
    否則真值更新後仍可能亮綠燈。缺指紋＝無法證明 → 同樣回報（fail-closed）。
    """
    out: list = []
    for label, key, path in (("真值 snapshot.json", "snapshot_mtime", SNAPSHOT_FILE),
                             ("驗證器 verify_ficriteria.py", "verifier_mtime", VERIFIER_FILE)):
        hb_v = hb.get(key)
        cur = _file_mtime_iso(path)
        if hb_v is None or cur is None:
            out.append(f"心跳缺 {key} 指紋（心跳檔={hb_v!r}／現值={cur!r}）"
                       f"→ 無法證明該 PASS 對應當前{label}")
        elif str(hb_v) != str(cur):
            out.append(f"心跳版本落後：心跳驗的是 {label}={hb_v}，現值={cur}"
                       f"→ 該 PASS 不適用於當前版本（請重跑 tools/run_verifier_heartbeat.py）")
    return out


def step_verifier_heartbeat(quiet: bool) -> list:
    """⑧ 讀驗證器執行心跳；NOT_RUN／逾期／FAIL 皆回傳問題清單（fail-closed）。"""
    if not HEARTBEAT_FILE.exists():
        return [f"驗證器心跳檔不存在（{HEARTBEAT_FILE.name}）→ verify_ficriteria "
                f"從未被執行（NOT_RUN，無聲失效）"]
    try:
        hb = json.loads(HEARTBEAT_FILE.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return [f"驗證器心跳檔無法解析：{type(e).__name__}: {e} → 視為 NOT_RUN"]

    st = str(hb.get("execution_status") or "NOT_RUN")
    streak = hb.get("consecutive_failure_count")
    last_run = hb.get("last_run_at")

    fresh = True
    if last_run:
        try:
            t = dt.datetime.fromisoformat(str(last_run))
            if t.tzinfo is None:
                t = t.replace(tzinfo=dt.timezone(dt.timedelta(hours=8)))
            age_h = (dt.datetime.now(t.tzinfo) - t).total_seconds() / 3600.0
            fresh = age_h <= HEARTBEAT_STALE_HOURS
        except Exception:  # noqa: BLE001
            fresh = False

    ver_problems = _hb_version_problems(hb)

    if st == "PASS" and fresh and not ver_problems:
        if not quiet:
            print(f"⑧ 驗證器心跳：✅ PASS（{hb.get('pass_count')} PASS / "
                  f"{hb.get('fail_count')} FAIL；指紋對得上當前真值與驗證器版本）"
                  f"｜註：cron wrapper（排程程序執行成功）rc 恆 0，不具驗證語意，"
                  f"本步只認驗證器結論（TD-20261013-07）")
        return []

    if not fresh:
        return [f"驗證器未在 {HEARTBEAT_STALE_HOURS}h 內執行（last_run_at={last_run}）"
                f"→ NOT_RUN（無聲失效；cron 呼叫端可能沒跑）。註：cron wrapper rc=0 只代表"
                f"排程程序執行成功，不代表驗證器通過"]

    if ver_problems:
        # 狀態本身可能是舊的 PASS —— 一律以「版本不一致」回報，不得沿用舊 PASS
        return [f"驗證器心跳與當前版本不一致（狀態={st}）：" + "；".join(ver_problems)
                + "→ 修正前不得宣告收工全綠"]

    if st == "FAIL":
        return [f"驗證器 FAIL（{hb.get('pass_count')} PASS / {hb.get('fail_count')} FAIL；"
                f"連續失敗 {streak}；rc={hb.get('exit_code')}）→ 業務斷言未過，"
                f"修正前不得宣告收工全綠"]

    return [f"驗證器執行狀態異常：execution_status={st!r}（應為 PASS／FAIL／NOT_RUN）"
            f"→ 視為 NOT_RUN"]


# ── ⑨ GitHub Pages 部署稽核（2026-10-15 使用者核准）─────────────────────────────
# 2026-11-19 修正：11/06 核准 INC-PAGES-DEPLOY-OPTIMIZATION 後，Pages 改由自建
# workflow「pages-allowlist-deploy」部署（.github/workflows/pages.yml），legacy 的
# 「pages build and deployment」不再產生新 run。本常數原本只認 legacy 名稱，
# 導致 ⑨ 對每次推送都判「未觸發」——但 44f51d59 的 run 實際 completed/success。
# → 兩種名稱都接受，legacy 保留以兼容尚未切換的時期。
# 2026-11-19（使用者核准收尾）：移除未被任何程式使用的 PAGES_WORKFLOW 單值常數（死碼）——
#   留著只會在下次 workflow 改名時製造「兩處真值」的漂移空間。
PAGES_WORKFLOWS = ("pages-allowlist-deploy", "pages build and deployment")
PAGES_GRACE_MIN = 30          # push 後 GitHub 建立 run 的寬限（分鐘）


def _repo_slug() -> str | None:
    """從 origin remote 取 owner/repo（支援 git@github.com-alias:owner/repo.git 與 https 形式）。"""
    try:
        url = _git("remote", "get-url", "origin").strip()
    except Exception:  # noqa: BLE001
        return None
    m = re.search(r"[:/]([^/:]+)/([^/]+?)(?:\.git)?$", url)
    return f"{m.group(1)}/{m.group(2)}" if m else None


def _pages_runs(slug: str, timeout: int = 15):
    """讀 Pages workflow 最近數筆 run（公開 API，無需 token；失敗回 None ＝未驗證）。"""
    # 註：Pages 的 legacy build 其 event 為 dynamic／workflow_dispatch，不是 push；
    #     因此**不可**加 event 篩選（加了會查不到任何 run → 誤判「未觸發」）。
    url = f"https://api.github.com/repos/{slug}/actions/runs?per_page=30"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "longjiu-closeout-check"})
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8") or "{}").get("workflow_runs") or []
        except urllib.error.HTTPError as e:
            if e.code in (403, 429) or attempt == 2:      # 限流不重試
                return None
        except Exception:  # noqa: BLE001
            if attempt == 2:
                return None
    return None


def step_publish_mechanism(quiet: bool) -> list:
    """發布機制檔必須「已追蹤＋工作區==HEAD」（TD-20261031-01 防再發）。

    INC-236 事故隔離時機制只改在工作區（HOLD 禁 commit）→ 事後才補入庫。
    若再發生，clone／checkout 後機制消失：不會誤發布，但「授權了卻推不出去」
    且沒有人知道原因。判準與理由見 tools/check_publish_mechanism_sync.py。
    """
    try:
        import importlib.util
        p = Path(__file__).resolve().parent / "tools" / "check_publish_mechanism_sync.py"
        spec = importlib.util.spec_from_file_location("check_publish_mechanism_sync", p)
        mod = importlib.util.module_from_spec(spec)      # type: ignore[arg-type]
        spec.loader.exec_module(mod)                      # type: ignore[union-attr]
        return list(mod.check(Path(__file__).resolve().parent))
    except Exception as exc:  # noqa: BLE001
        # 檢查自己跑不起來也要 fail-closed（不能靜默當成通過）
        return [f"發布機制同步檢查執行失敗：{type(exc).__name__}: {exc}"]


def step_pages_deploy(quiet: bool) -> list:
    """⑨ GitHub Pages 部署稽核：**推得動、遠端有，都不等於線上跑的是這一版**。

    2026-10-14 23:59 的實際失敗模式：本機＝遠端＝HEAD、④ 的 Pages 檢查全過、收工檢查全綠，
    但 Pages 的 deploy job 逾時（deploy 步驟固定 10 分鐘上限）失敗 → 線上停在「上一次成功的
    版本」，費用頁整整落後一版，只靠人工看到 GitHub 失敗通知才發現。故單獨量部署結論。

    三態不得混為一談（fail-closed，但不把網路問題當成部署失敗）：
      · 最新一版（= 部署來源 sha）已部署成功 → ✅
      · run 仍在佇列／執行中，或剛 push 未建 run（< 寬限）→ ⏳（非問題）
      · 已完成的 run 結論為失敗（failure／timed_out／startup_failure／action_required）→ ❌
      · 查不到（無網路／API 限流／無 remote）→ ⚠️ 明示「未驗證」，不偽裝成通過、不阻擋產線
    """
    slug = _repo_slug()
    if not slug:
        if not quiet:
            print("⑨ Pages 部署：⚠️ 讀不到 origin remote → 本步未驗證（不阻擋）")
        return []
    try:
        deploy_sha = _git("rev-parse", DEPLOY_REF).strip() or _git("rev-parse", "HEAD").strip()
    except Exception:  # noqa: BLE001
        deploy_sha = ""
    if not deploy_sha:
        return ["Pages 部署稽核：讀不到部署來源 sha（HEAD／origin）→ 無法確認線上版本"]

    runs = _pages_runs(slug)
    if runs is None:
        if not quiet:
            print("⑨ Pages 部署：⚠️ 查不到 GitHub API（網路／限流）→ 本步未驗證（不阻擋產線）")
        return []

    mine = [r for r in runs
            if r.get("name") in PAGES_WORKFLOWS and (r.get("head_sha") or "").startswith(deploy_sha[:40])]
    if not mine:
        try:
            ts = _git("show", "-s", "--format=%cI", deploy_sha).strip()
            age_min = (dt.datetime.now(dt.timezone.utc)
                       - dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() / 60.0
        except Exception:  # noqa: BLE001
            age_min = 999.0
        if age_min <= PAGES_GRACE_MIN:
            if not quiet:
                print(f"⑨ Pages 部署：⏳ 剛推送（{age_min:.0f} 分前）尚未建立 run → 待 GitHub 觸發")
            return []
        print(f"⑨ Pages 部署：❌ 未觸發（已推送 {age_min:.0f} 分鐘仍無對應 run）｜"
              f"{deploy_sha[:8]}｜Pages 來源設定被改？")
        return [f"Pages 未觸發部署：{DEPLOY_REF} @ {deploy_sha[:8]} 已推送 {age_min:.0f} 分鐘"
                f"仍無對應 workflow run（Pages 來源設定被改？）→ 線上不會更新"]

    run = mine[0]
    rid = run.get("id")
    url = run.get("html_url") or f"https://github.com/{slug}/actions/runs/{rid}"
    status = str(run.get("status") or "")
    concl = str(run.get("conclusion") or "")

    if status != "completed":
        if not quiet:
            print(f"⑨ Pages 部署：⏳ 進行中（{status}）｜{deploy_sha[:8]}｜{url}")
        return []

    if concl == "success":
        if not quiet:
            print(f"⑨ Pages 部署：✅ 最新一版已上線（{concl}）｜{deploy_sha[:8]}｜"
                  f"run #{rid}")
        return []

    if concl == "cancelled":
        if not quiet:
            print(f"⑨ Pages 部署：⚠️ 本版 run 被取消（多半被後續 push 取代）｜{deploy_sha[:8]}｜{url}")
        return []

    msg = (f"Pages 部署失敗：run #{rid}（{concl}）｜{deploy_sha[:8]} → 線上仍是上一次成功的版本，"
           f"最新產出未上線（本機與遠端同步不代表線上已更新）：{url}")
    print(f"⑨ Pages 部署：❌ {concl}｜run #{rid}｜{deploy_sha[:8]}｜{url}")
    return [msg]


def step_ref_topology(quiet: bool) -> None:
    """⑩ ref topology 稽核（2026-10-07 INC-236 延伸 Phase C）：**觀測與預警，不阻擋產線**。

    為什麼：INC-236 的失敗模式（ref 選錯、push 回 0、系統自認成功）不能只靠人工偶然發現。
    Phase A 已在 auto_push 推送前擋住「source 非 HEAD／destination 非部署分支」；
    本步把「有哪些本機/遠端 ref、誰落後、upstream 指向哪、stale 多久」持續寫成報告，
    讓 stale local clean-main、誤導性 upstream 這類結構性風險不再無聲存在。

    契約：**永不**回傳問題、不影響 exit code（它是預警，不是新的 deployment gate）。
    唯讀（只讀 git ref 與寫 .git/REF_TOPOLOGY.json，不改任何 ref、不動工作區檔案）。
    """
    try:
        fmt = ("%(refname:short)\t%(objectname:short=10)\t%(upstream:short)\t"
               "%(upstream:track)\t%(committerdate:format:%Y-%m-%d %H:%M)")
        def _rows(refglob: str) -> list:
            out = []
            for ln in _git("for-each-ref", f"--format={fmt}", refglob).splitlines():
                parts = (ln.split("\t") + [""] * 5)[:5]
                out.append({
                    "name": parts[0], "sha": parts[1], "upstream": parts[2],
                    "track": parts[3].strip("[]"), "last_commit": parts[4],
                })
            return out

        locals_ = _rows("refs/heads")
        # 排除 origin/HEAD（symbolic ref；short name 會顯示成 "origin"，不是真分支）
        remotes = [r for r in _rows("refs/remotes/origin/*") if r["name"] not in ("origin", "origin/HEAD")]
        deploy_sha = _git("rev-parse", "--short=10", DEPLOY_REF) or "?"

        flags = []
        for b in locals_:
            if b["name"] == "clean-main" and b["sha"] != deploy_sha:
                flags.append(f"local {b['name']} = stale（{b['sha']} ≠ {DEPLOY_REF} {deploy_sha}）"
                             f"→ 與部署分支同名，誤當推送來源會推上舊內容")
            if b["upstream"] and b["upstream"] != DEPLOY_REF:
                flags.append(f"local {b['name']} 的 upstream = {b['upstream']}（非部署來源）"
                             f"→ git status/pull 語義誤導")
        for r in remotes:
            if r["name"] not in ("origin", "origin/HEAD", "origin/clean-main"):
                flags.append(f"遠端另存 {r['name']}（{r['last_commit']}）→ 非部署來源，勿當推送目標")

        report = {
            "generated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(timespec="seconds"),
            "deployment_ref": DEPLOY_REF,
            "deployment_sha": deploy_sha,
            "deployment_note": "GitHub default_branch 與 Pages source 皆為 clean-main（repo public）",
            "local_branches": locals_,
            "remote_branches": remotes,
            "flags": flags,
        }
        TOPOLOGY_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

        if not quiet:
            print(f"⑩ ref topology（觀測／不阻擋）：部署來源 {DEPLOY_REF} @ {deploy_sha}")
            for b in locals_:
                up = f" → {b['upstream']}({b['track']})" if b["upstream"] else "（無 upstream）"
                print(f"     local {b['name']} @ {b['sha']}{up}　最後 {b['last_commit']}")
            for r in remotes:
                print(f"     remote {r['name']} @ {r['sha']}　最後 {r['last_commit']}")
            for f in flags:
                print(f"     ⚠️ {f}")
            print(f"     報告：{TOPOLOGY_FILE}")
    except Exception as e:  # noqa: BLE001
        # 觀測步不得因畸形輸入讓整份收工檢查變成 traceback
        if not quiet:
            print(f"⑩ ref topology：⚪ 讀取失敗（{type(e).__name__}: {e}）→ 略過（本步為觀測，不阻擋）")


def main() -> int:
    ap = argparse.ArgumentParser(description="龍九每日收工檢查（一鍵）")
    ap.add_argument("--fix", action="store_true", help="釋放被誤認領的排程時點")
    ap.add_argument("--quiet", action="store_true", help="全綠時只印摘要")
    ap.add_argument("--silent-ok", action="store_true",
                    help="全綠時完全不輸出（cron watchdog 用：只有出問題才吐報告）")
    args = ap.parse_args()

    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    buf = io.StringIO()
    sink = contextlib.redirect_stdout(buf) if args.silent_ok else contextlib.nullcontext()
    with sink:
        if not (args.quiet or args.silent_ok):
            print("=" * 52)
            print(f"龍九收工檢查　{stamp}")
            print("=" * 52)

        left_claims = step_claims(args.fix, args.quiet or args.silent_ok)
        rc, concl, out = step_audit(args.quiet or args.silent_ok)
        lane_problems = step_push_lanes(args.quiet or args.silent_ok)
        warn_problems = step_auto_warns(args.quiet or args.silent_ok)
        sync_problems = step_remote_sync(args.quiet or args.silent_ok)
        cons_problems = step_consistency(args.quiet or args.silent_ok)
        thr_problems = step_threshold_invariants(args.quiet or args.silent_ok)
        brake_problems = step_brake_priority(args.quiet or args.silent_ok)
        hb_problems = step_verifier_heartbeat(args.quiet or args.silent_ok)
        hold_problems = step_hold_semantics(args.quiet or args.silent_ok)
        pages_problems = step_pages_deploy(args.quiet or args.silent_ok)
        mech_problems = step_publish_mechanism(args.quiet or args.silent_ok)
        # ⑩ ref topology：觀測與預警，**不**併入 problems（不阻擋產線；INC-236 延伸 Phase C）
        step_ref_topology(args.quiet or args.silent_ok)

        problems = []
        if left_claims:
            problems.append(f"未釋放的排程認領 {left_claims} 筆")
        if "全部通過" not in concl:
            problems.append(concl.replace("閉環稽核結果：", ""))
        problems.extend(lane_problems)
        problems.extend(warn_problems)
        problems.extend(sync_problems)
        problems.extend(cons_problems)
        problems.extend(thr_problems)
        problems.extend(brake_problems)
        problems.extend(hb_problems)
        problems.extend(hold_problems)

        problems.extend(pages_problems)
        problems.extend(mech_problems)

        print()
        print("=" * 52)
        if not problems:
            print(f"收工檢查：全部通過 ✅　（{stamp}）")
        else:
            print("收工檢查：❌ 有問題")
            for x in problems:
                print(f"  - {x}")
        print("=" * 52)

    if args.silent_ok:
        if not problems:
            return 0                      # 全綠 → 靜默（cron 不推送）
        print(buf.getvalue().rstrip())    # 有問題 → 完整報告整份吐出
        return 1
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
