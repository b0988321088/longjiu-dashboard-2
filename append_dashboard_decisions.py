#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""append_dashboard_decisions.py — dashboard_decisions.json 的唯一寫入入口（核准／決策事件）。

為什麼要有這支（CIO 2026-09-23 ②）：
  CIO Part A（每週一/三 18:30 戰略審計）直接讀 dashboard_decisions.json。過去核准靠
  「晚一點人工補」，CIO 跑的時候看到的是殘缺清單——9/23 就是 3 筆真核准只有 1 筆在檔內。
  這支把「核准事件 → 入庫」變成單一、必經、欄位固定的入口。

設計約束（使用者 2026-10-02 指裁）：
  - 唯一入口：所有 source=user 的決策一律經此寫入（其他寫方不得再直接 append）。
  - 欄位固定產生：id / timestamp（台北 +08:00）/ agent / status / source=user 不由呼叫端自由發揮。
  - 不收尾其他資料流：只碰 dashboard_decisions.json 的 decisions 陣列 + 收據檔。
  - 文字手術寫入（不整檔重排，避免 INC-268 型假 diff）＋寫入前三重驗證。
  - 每次寫入留收據 data/decision_intake_receipts.jsonl，供 reconcile_decision_intake.py 對帳。

用法：
  python append_dashboard_decisions.py --task "標題" --summary "摘要" [--status completed]
                                      [--source user] [--agent Hermes] [--dry-run] [--quiet]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent
DEC_FILE = REPO / "dashboard_decisions.json"
RECEIPT_FILE = REPO / "data" / "decision_intake_receipts.jsonl"
TPE = timezone(timedelta(hours=8))
MARKER = b'  ],\r\n  "meta"'  # 舊版定位標記（已停用，見 _decisions_array_bounds）


def _decisions_array_bounds(raw: bytes):
    """回傳 decisions 陣列的（最後元素結尾 index, 收尾行 index）。

    2026-11-09 修（閉環入庫實踩）：舊版用固定 `MARKER = '  ],\\r\\n  "meta"'` 定位陣列尾，
    但頂層鍵序是 decisions → pending_decisions → meta，該標記**命中的是 pending_decisions
    的收尾** → 新筆被插進 pending_decisions、decisions 筆數不變 → 三重驗證擋下，
    工具永遠回「decisions 筆數未 +1 → 中止」，dashboard_decisions.json 從此寫不進去
    （CIO 唯一讀取面＝此檔，等於裁決入庫斷鏈）。
    改為真解析：找到 "decisions" 的 `[`，做括號配對（跳過字串／轉義）取真正的收尾位置。
    """
    key = raw.find(b'"decisions"')
    if key < 0:
        raise ValueError('找不到 "decisions" 鍵')
    start = raw.find(b"[", key)
    if start < 0:
        raise ValueError('decisions 後找不到 [')
    depth = 0
    in_str = False
    esc = False
    i = start
    while i < len(raw):
        c = raw[i:i + 1]
        if in_str:
            if esc:
                esc = False
            elif c == b"\\":
                esc = True
            elif c == b'"':
                in_str = False
        else:
            if c == b'"':
                in_str = True
            elif c == b"[":
                depth += 1
            elif c == b"]":
                depth -= 1
                if depth == 0:
                    break
        i += 1
    else:
        raise ValueError("decisions 陣列未閉合")
    close = i                                  # ']' 的位置
    line_start = raw.rfind(b"\n", 0, close) + 1  # 收尾行（含縮排）
    j = close - 1
    while j > 0 and raw[j:j + 1] in (b" ", b"\t", b"\r", b"\n"):
        j -= 1
    return j, line_start



def _now():
    return datetime.now(TPE)


def _parse_ts(s):
    """--ts：支援 ISO 或 'YYYY-MM-DD HH:MM:SS'（視為台北時間）。解析失敗即中止，不猜。"""
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=TPE)
        except ValueError:
            continue
    try:
        d = datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=TPE)
    except ValueError:
        raise SystemExit(f"❌ --ts 無法解析：{s}（用 YYYY-MM-DD HH:MM:SS 或 ISO）")


def _next_id(decisions, ts):
    """id 格式沿用管線既有樣式：mem-<YYYYmmddHHMMSS>-<累計筆數>。"""
    return f"mem-{ts.strftime('%Y%m%d%H%M%S')}-{len(decisions)}"


def build_entry(task, summary, status="completed", source="user", agent="Hermes", ts=None,
                supersedes=None):
    dec = json.loads(DEC_FILE.read_text(encoding="utf-8"))
    ts = ts or _now()
    entry = {
        "id": _next_id(dec["decisions"], ts),
        "timestamp": ts.isoformat(),
        "agent": agent,
        "task": task,
        "summary": summary,
        "status": status,
        "source": source,
    }
    # 2026-11-25（CIO 18:30 風險①）：撤回／作廢必須留下機器可讀的指向，
    # 否則舊筆 status=已核准 會被任何按 status 重放的讀方當成「已核准未執行」。
    # 界線：只新增本筆欄位，不改舊筆（歷史不可竄改）。
    if supersedes:
        entry["supersedes"] = supersedes
    return entry


def append_entry(entry, dry_run=False):
    """文字手術插入 decisions 陣列尾；回傳 (ok, msg)。"""
    raw = DEC_FILE.read_bytes()
    before = json.loads(raw.decode("utf-8"))
    try:
        j_end, i_close_line = _decisions_array_bounds(raw)
    except ValueError as e:
        return False, f"{e} → 中止，未寫入"
    body = json.dumps(entry, ensure_ascii=False, indent=2).replace("\n", "\r\n  ")
    new = raw[:j_end + 1] + b"," + b"\r\n  " + body.encode("utf-8") + b"\r\n" + raw[i_close_line:]

    # 三重驗證（寫入前）
    try:
        after = json.loads(new.decode("utf-8"))
    except Exception as e:
        return False, f"插入後 JSON 解析失敗：{e}"
    if len(after["decisions"]) != len(before["decisions"]) + 1:
        return False, "decisions 筆數未 +1 → 中止"
    if after["decisions"][-1].get("id") != entry["id"]:
        return False, "新筆不在 decisions 陣列尾 → 中止"
    for k in before:
        if k == "decisions":
            continue
        if k not in after or after[k] != before[k]:
            return False, f"其他頂層鍵被動到（{k}）→ 中止"

    if dry_run:
        return True, f"[dry-run] 將寫入 id={entry['id']}｜{entry['task'][:40]}（{len(before['decisions'])} → {len(after['decisions'])}）"

    backup = DEC_FILE.with_suffix(f".json.bak-append-{_now().strftime('%Y%m%d%H%M%S')}")
    shutil.copy2(DEC_FILE, backup)
    tmp = DEC_FILE.with_suffix(".json.tmp")
    tmp.write_bytes(new)
    os.replace(tmp, DEC_FILE)
    return True, (f"✅ 已入庫 id={entry['id']}｜{entry['task'][:40]}"
                  f"（decisions {len(before['decisions'])} → {len(after['decisions'])}；備份 {backup.name}）")


def write_receipt(entry, ok, msg):
    RECEIPT_FILE.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "ts": entry.get("timestamp"),
        "id": entry.get("id"),
        "task": entry.get("task"),
        "source": entry.get("source"),
        "ok": bool(ok),
        "note": msg,
    }
    with RECEIPT_FILE.open("a", encoding="utf-8", newline="") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\r\n")


# 本次入庫的「寫入集」＝就該被提交的檔案集（單一入口自己收尾，不靠人記得）
OWN_FILES = ("dashboard_decisions.json", "data/decision_intake_receipts.jsonl")


def _git(*args):
    return subprocess.run(["git", *args], cwd=str(REPO), capture_output=True,
                          text=True, encoding="utf-8", errors="replace")


def settle_own(entry, skip_push=False):
    """把本次入庫的寫入集就地提交（純資料檔），回傳一行狀態。

    為什麼（2026-10-02 修復）：22:40 收工稽核連續判「已追蹤未提交」——入庫寫的兩個檔
    落在 22:00 晚報（git add -A）之後，過去靠人記得一起提交；10/2 就是漏掉收據檔
    （決策本體提交了、收據留在工作區）。單一入口就該在同一輪提交自己的寫入集。

    界線：
      · 只提交 OWN_FILES（不用 git add -A，不碰別條路徑）
      · 無變更就不 commit（靜默）
      · **只在本 commit 是唯一待推 commit 時**才順手推送；已有其他待推 commit 時不代推
        （避免把使用者尚未核准的內容提前上線），交由既有推送路徑處理
    """
    add = _git("add", "--", *OWN_FILES)
    if add.returncode != 0:
        return f"⚠️ 入庫收尾：git add 失敗 {(add.stderr or add.stdout or '').strip()[:200]}"
    if _git("diff", "--cached", "--quiet", "--", *OWN_FILES).returncode == 0:
        return "ℹ️ 入庫收尾：無變更，未提交"
    # 2026-11-19（review 修正）：commit 前的 HEAD＝本輪佇列基準（auto_push --baseline）。
    _pre = (_git("rev-parse", "HEAD").stdout or "").strip()
    c = _git("commit", "-m", f"data(decisions): 入庫 {entry['id']}｜{entry['task'][:40]}", "--", *OWN_FILES)
    if c.returncode != 0:
        return f"⚠️ 入庫收尾：commit 失敗 {(c.stderr or c.stdout or '').strip()[:200]}"
    head = (_git("rev-parse", "--short", "HEAD").stdout or "").strip()

    if skip_push:
        # 2026-11-11（CIO 18:30 質疑①）：入庫 ≠ 發布。過去本工具唯一的收尾方式是「1 顆待推
        # 就自動 push」，於是「沒有 push 授權」等於「不准記錄」——當天的人工裁示就整批缺席，
        # CIO Part A 只能看到殼。--no-push 讓「記錄」與「上線」脫鉤。
        # 2026-12-15 事故：--no-push 留下的未推 commit 會觸發 auto_push 的未推佇列斷言
        # （origin..baseline 必須 0 顆），把之後每一條自動推送一起擋死（21:45 巡檢 rc=1、
        # 22:00 晚報 rc=3、22:38 收尾靜默失敗）。規則：用 --no-push 就必須同一回合取得
        # 使用者 ✅ 授權後釋放，不可放過夜；否則改用預設（佇列空時會自動推自己那一顆）。
        _q = (_git("rev-list", "--count", "origin/clean-main..HEAD").stdout or "").strip()
        return (f"✅ 入庫已提交 {head}（--no-push：未推送，待獨立發布授權）\n"
                f"⚠️ 未推佇列現有 {_q or '?'} 顆 → 不即刻取得 ✅ 授權，今晚 21:45 巡檢／22:00 晚報"
                f"／22:38 收尾全部會被未推佇列斷言擋下（rc=1/3）；\n"
                f"   釋放：python auto_push.py --script append_dashboard_decisions.py "
                f"--baseline <remote sha>")

    ahead = _git("rev-list", "--count", "origin/clean-main..HEAD")
    n = (ahead.stdout or "").strip()
    if ahead.returncode != 0:
        return f"✅ 入庫已提交 {head}（讀不到 origin/clean-main → 未推送，交由既有推送路徑）"
    if n != "1":
        return f"✅ 入庫已提交 {head}（待推 {n} 顆，含本筆 → 不代推，交由既有推送路徑）"
    _ap_cmd = [sys.executable, "auto_push.py", "--script", "append_dashboard_decisions.py"]
    if _pre:
        _ap_cmd += ["--baseline", _pre]
    p = subprocess.run(_ap_cmd,
                       cwd=str(REPO), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    tail = ((p.stdout or "").strip().splitlines() or [""])[-1]
    return (f"✅ 入庫已提交並推送 {head}" if p.returncode == 0
            else f"⚠️ 入庫已提交 {head}，推送失敗 rc={p.returncode}：{tail[:160]}")


def main():
    ap = argparse.ArgumentParser(description="dashboard_decisions.json 唯一寫入入口（核准/決策事件）")
    ap.add_argument("--task", required=True)
    ap.add_argument("--summary", required=True)
    ap.add_argument("--status", default="completed")
    ap.add_argument("--source", default="user")
    ap.add_argument("--agent", default="Hermes")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--allow-duplicate", action="store_true",
                    help="明確允許同日同任務同來源再寫一筆（預設＝去重，P0-2）")
    ap.add_argument("--no-push", action="store_true",
                    help="只提交、不推送（入庫≠發布；無發布授權時必用，2026-11-11 CIO 質疑①）")
    ap.add_argument("--supersedes", default=None,
                    help="被本筆撤回/作廢的舊決策 id（寫入機器可讀指向，不改舊筆）")
    ap.add_argument("--ts", default=None,
                    help="指定事件時間（ISO 或 YYYY-MM-DD HH:MM:SS，台北時間）；補登當日已發生的裁示用")
    a = ap.parse_args()

    entry = build_entry(a.task, a.summary, a.status, a.source, a.agent, ts=_parse_ts(a.ts),
                        supersedes=a.supersedes)

    # ── duplicate guard（P0-2，2026-10-05 使用者核准）────────────────────────
    # 同一決策／同一任務／同一 execution 不得產生多筆等價收據。
    # 命中 → 不 append、**也不寫收據**（沒產生新筆就沒有收據；否則會讓
    # reconcile_decision_intake 的「收據 ∩ 檔案」出現假缺口）。
    # 語義＝idempotent no-op（rc 0）：重跑安全，不是失敗。
    if not a.allow_duplicate:
        from memory_helper import find_duplicate
        dec = json.loads(DEC_FILE.read_text(encoding="utf-8"))
        dup = find_duplicate(dec.get("decisions") or [], entry)
        if dup is not None:
            print(f"♻️ 已存在等價收據（同日同任務同來源 id={dup.get('id')}）→ 略過，未 append"
                  f"｜{a.task[:40]}（如確需再記一次請加 --allow-duplicate）")
            return 0

    ok, msg = append_entry(entry, dry_run=a.dry_run)
    if not a.dry_run:
        write_receipt(entry, ok, msg)
    print(msg)
    if not ok:
        return 1
    if not a.quiet and not a.dry_run:
        r = subprocess.run([sys.executable, str(REPO / "reconcile_decision_intake.py"), "--quiet"],
                           capture_output=True, text=True)
        out = (r.stdout or "").strip()
        if r.returncode == 1:
            print("❌ 入庫後對帳未通過（缺口）→ 明細：")
            print(out or (r.stderr or "").strip())
        elif r.returncode == 2:
            print("⚠️ 對帳有來源未查核：")
            print(out or (r.stderr or "").strip())
        elif out:
            print(out)
    if not a.dry_run:
        print(settle_own(entry, skip_push=a.no_push))
    return 0


if __name__ == "__main__":
    sys.exit(main())
