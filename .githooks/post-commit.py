#!/usr/bin/env python3
"""Git post-commit hook (active): ① scripts 同步到 hermes/scripts/ ② [cioreviewed] 決策軌跡"""
from pathlib import Path
import os, shutil, subprocess, json, sys

BASE = Path(__file__).resolve().parent.parent


def _hermes_dir() -> Path | None:
    """解析 Hermes 資料目錄（Home 下的 AppData/Local/hermes）。

    2026-09-14 INC：原本直接用 Path.home() → 在 HOME 被污染的環境（實測：我的 Python 沙箱
    把 HOME 指向 C:\\...\\Temp\\xxx）會把鏡像寫到不存在的路徑，同步「靜默失敗」
    （traceback 之後照樣 exit 0），repo 改了、cron 端腳本卻是舊的。
    改為多來源解析：HERMES_HOME 環境變數 → USERPROFILE → 固定路徑 → Path.home()，
    取第一個「真的存在」的；全都不存在就大聲失敗，不再靜默。
    """
    cands: list[Path] = []
    env = os.environ.get("HERMES_HOME")
    if env:
        cands.append(Path(env))
    for key in ("USERPROFILE", "HOME"):
        h = os.environ.get(key)
        if h:
            cands.append(Path(h) / "AppData/Local/hermes")
    cands.append(Path(r"C:\Users\bot\AppData\Local\hermes"))
    cands.append(Path.home() / "AppData/Local/hermes")
    for c in cands:
        try:
            if c.is_dir():
                return c
        except OSError:
            continue
    return None


HERMES = _hermes_dir()
if HERMES is None:
    print(
        "  ❌ post-commit 中止：找不到 Hermes 資料目錄（HOME=%s USERPROFILE=%s）"
        % (os.environ.get("HOME"), os.environ.get("USERPROFILE")),
        file=sys.stderr,
    )
    print("     → 本次 commit 的 scripts 鏡像未同步，cron 端可能仍跑舊版邏輯", file=sys.stderr)
    sys.exit(1)
TARGET = HERMES / "scripts"

# ── 失敗留痕（2026-10-05 INC：靜默漂移）─────────────────────────────
# 病灶：原本只有 ③ 自我驗證會寫 MIRROR_SYNC_FAILED；⓪（轉發器部署）與 ①（硬編碼清單）
# 在任何例外下就中止 —— 沒有 marker、沒有同步，而 git 不理 post-commit 的退出碼，
# 於是「repo 改了、cron 端仍跑舊版」可以完全無痕（9/14 與 10/5 兩次復發同型）。
# 修法：① 統一 _hook_fail()（marker＋append-only log＋stderr）
#       ② sys.excepthook 兜住所有未捕捉例外（含 ① 的裸 copy2）
MARKER = BASE / ".git" / "MIRROR_SYNC_FAILED"
HOOK_LOG = BASE / ".git" / "hook_sync.log"


def _env_snapshot() -> str:
    """留痕用：HERMES 解析受這些環境變數影響，事故時要能還原當時的值。"""
    return "HERMES_HOME=%r USERPROFILE=%r HOME=%r" % (
        os.environ.get("HERMES_HOME"), os.environ.get("USERPROFILE"), os.environ.get("HOME"))


def _log(line: str) -> None:
    try:
        with open(HOOK_LOG, "a", encoding="utf-8") as f:
            f.write("%s\t%s\n" % (__import__("datetime").datetime.now().isoformat(timespec="seconds"), line))
    except Exception:
        pass


def _hook_fail(reason: str) -> None:
    """任何失敗路徑都要留痕（呼叫端負責 exit）——只印 stdout 等於沒人看到。"""
    try:
        MARKER.write_text(
            "%s 未同步：%s\n" % (__import__("datetime").datetime.now().isoformat(timespec="seconds"), reason),
            encoding="utf-8",
        )
    except Exception:
        pass
    _log("FAIL\t%s\t%s" % (reason, _env_snapshot()))
    print("  ❌ post-commit 未完成：%s" % reason, file=sys.stderr)
    print("     → 已寫入 .git/%s（cron 端可能仍是舊版邏輯）" % MARKER.name, file=sys.stderr)


def _excepthook(et, ev, tb):
    _hook_fail("uncaught:%s:%s" % (et.__name__, ev))
    sys.__excepthook__(et, ev, tb)


sys.excepthook = _excepthook
_log("START\tHERMES=%s\t%s" % (HERMES, _env_snapshot()))

SCRIPTS = [
    "update_all.py", "run_daily.py", "daily_intel.py",
    "hunter_intel.py", "asset_diff_monitor.py", "daily_deploy.py",
    "pre_push_audit.py", "budget_daily_check.py", "calendar_sync.py",
    "notion_bridge.py", "cost_monitor.py", "penetration_monitor.py",
    "compile_intel.py", "sync_all.py", "decision_json.py",
    # 2026-09-14（P2）：auto_record.py 是自動化路徑的落紀錄 helper，cron/鏡像端腳本會呼叫它
    "auto_record.py", "cio_approve.py",
    # 2026-09-14：auto_push.py 是「紀錄＋重試推送＋遠端驗證」的統一出口，各推送路徑都呼叫它
    "auto_push.py",
    # 2026-09-16：每週一 03:00 全量深度清理的 cron 入口（cron script 欄位只吃 scripts 目錄內的
    # 單一檔名、不吃參數 → 需要一支根目錄入口檔並鏡像過去，否則 job 以 "Script not found" 失敗）
    "weekly_system_cleanup.py",
]


def _is_forwarder(p: Path) -> bool:
    """薄轉發器 = cron 端刻意保留的轉發層（指向 repo 真值），不可被真身覆蓋。"""
    try:
        t = p.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return False
    return ("薄轉發器" in t) or ("REPO_SCRIPT" in t)


ok = 0
# ⓪ 轉發器部署與驗證（2026-09-22）
#    既有 ①② 對 hermes 端的「薄轉發器」一律跳過（保護轉發層不被真身覆蓋），
#    代價是：轉發器一旦在 hermes/scripts 遺失或重建，48 個 cron job 會集體
#    "Script not found"（8/10 曾發生）。故改為 repo/wrappers/ = 轉發器唯一來源，
#    這裡強制對齊並逐位元驗證；不一致就大聲失敗，不讓 cron 靜默跑不到腳本。
WRAPPERS_SRC = BASE / "wrappers"
if WRAPPERS_SRC.is_dir():
    w_ok, w_bad = 0, []
    for _src in sorted(WRAPPERS_SRC.glob("*.py")):
        _dst = TARGET / _src.name
        try:
            if (not _dst.exists()) or _dst.read_bytes() != _src.read_bytes():
                shutil.copy2(_src, _dst)
                w_ok += 1
            if _dst.read_bytes() != _src.read_bytes():
                w_bad.append(_src.name)
        except Exception as _e:
            w_bad.append(f"{_src.name}({_e})")
    print(f"  🔁 wrapper deploy: {w_ok} 支補齊/更新（來源 repo/wrappers/）")
    if w_bad:
        print(f"  ❌ 轉發器自我驗證失敗：{len(w_bad)} 支不一致 → {', '.join(w_bad[:6])}")
        print("     → hermes/scripts 的轉發器與 repo/wrappers/ 不符，cron 可能 Script not found")
        _hook_fail("⓪ 轉發器部署失敗 %d 支：%s" % (len(w_bad), ", ".join(w_bad[:6])))
        sys.exit(1)

# ① 硬編碼清單（hermes-only 或缺檔時補齊）
#    2026-10-05：改 fail-loud。原為裸 copy2 —— 目標檔被鎖（Windows：同時間另一支 pipeline
#    正在跑）或目標目錄不存在就丟 traceback，整個 hook 死在這裡（②③ 不執行、無 marker）。
_bad1: list[str] = []
for name in SCRIPTS:
    src = BASE / name
    dst = TARGET / name
    if not (src.exists() and not _is_forwarder(dst)):
        continue
    try:
        shutil.copy2(src, dst)
        ok += 1
    except Exception as e:
        _bad1.append(f"{name}({e})")
if _bad1:
    _hook_fail("① 硬編碼清單複製失敗 %d 支：%s" % (len(_bad1), ", ".join(_bad1[:6])))
    sys.exit(1)

# ② 全量鏡像：repo 與 hermes/scripts 同名的非轉發器檔一律對齊
#    （2026-09-11 INC：舊版只同步硬編碼 15 檔，其餘 18 檔靜默漂移，
#     導致 cron 跑 6 週前的邏輯 — pnl 門檻仍 20%、cio_review_ingest 落後 109 行）
mirrored = 0
for src in sorted(BASE.glob("*.py")):
    dst = TARGET / src.name
    if not dst.exists() or _is_forwarder(dst):
        continue
    try:
        if dst.read_bytes() != src.read_bytes():
            shutil.copy2(src, dst)
            mirrored += 1
    except Exception as e:
        print(f"  ⚠️ sync skip {src.name}: {e}")

print(f"  🔁 auto-sync: {ok} scripts -> hermes/scripts/ (+{mirrored} 全量鏡像修正)")

# ③ 自我驗證（2026-09-14）：複製完「讀回來比對」，不一致就大聲失敗。
#    實測踩過：commit 當下的複製沒有真的落地（5 支腳本在鏡像仍是舊內容，原因未明；
#    手動重跑 hook 才同步）→ 若沒人比對就會靜默漂移，cron 端跑舊版邏輯（與 9/11 同病灶）。
#    ⚠️ 這裡 exit 1 會讓 git commit 回非零碼（commit 本身已完成）→ 呼叫端會視為失敗而不推送，
#       這是刻意的：鏡像沒同步 = cron 會跑錯版本，寧可中斷也要讓人看到。
_marker = MARKER  # 2026-10-05：抽到檔頭統一（所有失敗路徑共用同一個 marker 語義）
bad: list[str] = []
for _name in sorted({*SCRIPTS, *(p.name for p in BASE.glob("*.py"))}):
    _src = BASE / _name
    _dst = TARGET / _name
    if not _src.exists() or not _dst.exists() or _is_forwarder(_dst):
        continue
    try:
        if _src.read_bytes() != _dst.read_bytes():
            bad.append(_name)
    except Exception:
        bad.append(_name)
if bad:
    _hook_fail("③ 自我驗證失敗 %d 支：%s" % (len(bad), ", ".join(bad[:10])))
    print(f"  ❌ 鏡像自我驗證失敗：{len(bad)} 支內容不一致 → {', '.join(bad[:6])}")
    print("     → cron 端可能仍是舊版邏輯，請查鏡像目標與權限")
    sys.exit(1)
if _marker.exists():
    _marker.unlink()
_log("OK\tok=%d mirrored=%d\t%s" % (ok, mirrored, _env_snapshot()))
print(f"  ✅ 鏡像自我驗證通過（{len(SCRIPTS)} 硬編碼清單 + 同名檔逐位元比對）")

# 決策軌跡自動化（2026-09-02 CIO 風險2）：[cioreviewed] commit 同步寫入 trail
try:
    _msg = subprocess.run(
        ["git", "log", "-1", "--format=%s"], capture_output=True, text=True, cwd=BASE
    ).stdout.strip()
    if _msg and "[cioreviewed]" in _msg:
        _hash = subprocess.run(
            ["git", "log", "-1", "--format=%h"], capture_output=True, text=True, cwd=BASE
        ).stdout.strip()
        _trail_dir = HERMES / "data"
        _trail_dir.mkdir(parents=True, exist_ok=True)
        _tf = _trail_dir / "decision_commits.jsonl"
        with open(_tf, "a", encoding="utf-8") as f:
            f.write(json.dumps(
                {"hash": _hash, "ts": __import__("datetime").datetime.now().isoformat(), "msg": _msg},
                ensure_ascii=False,
            ) + "\n")
        print(f"  📜 decision-trail: {_hash} appended")
except Exception as _e:
    print(f"  ⚠️ decision-trail skip: {_e}")

# 2026-12-04 事故防線：含程式檔的 commit 若沒落審查紀錄，pre-push 閘門會擋下整段 range，
# 當晚 22:00 晚報、22:38 收尾提交、22:45 收工檢查全部連帶失敗（實例已發生）。
# hook 不能改變 commit 結果，只在大聲提醒，讓「留在本機的程式 commit」當場被看見。
try:
    _CODE_EXT = {
        ".py", ".sh", ".bat", ".ps1", ".cmd", ".toml",
        ".yml", ".yaml", ".js", ".ts", ".sql",
    }
    _head = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=BASE
    ).stdout.strip()
    _files = subprocess.run(
        ["git", "show", "--pretty=format:", "--name-only", "HEAD"],
        capture_output=True, text=True, cwd=BASE,
    ).stdout.splitlines()
    _code = sorted({f for f in _files if Path(f).suffix.lower() in _CODE_EXT})
    _rec = ""
    _rf = BASE / ".git" / "CIO_APPROVED"
    if _rf.exists():
        try:
            _rec = _rf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            _rec = ""
    if _code and _head and _head[:12] not in _rec and _head[:8] not in _rec:
        print("  ⛔ 本 commit 含程式檔但尚無審查紀錄：" + "、".join(_code[:5]))
        print("     → 立刻送審＋推送，否則 22:00 晚報／22:38 收尾提交／22:45 收工檢查會整串失敗：")
        print("       python cio_gemini_review.py --range origin/clean-main..HEAD")
        print("       git push origin HEAD:clean-main")
except Exception as _e:  # noqa: BLE001
    print(f"  ⚠️ code-review guard skip: {_e}")
