#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""孤兒授權回歸測試（2026-12-08 incident）。

事故：`pre-push` 的 PUSH_HOLD 段在「無 HOLD」時整段跳過，因此開放推送期簽發的
`.git/RELEASE_AUTH` 永遠不會被 consume。推送成功後授權檔仍有效 → 一次性授權可重複使用。
修法：新增 `release_auth.revoke()`；`pre-push` 在無 HOLD 且存在授權時作廢（fail-closed）。

測試不碰正式 repo：全部在 tempfile 建一個獨立 git repo。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import release_auth as ra                                     # noqa: E402

RESULTS: list[tuple[bool, str, str]] = []


def chk(ok: bool, name: str, detail=None) -> None:
    RESULTS.append((bool(ok), name, "" if detail is None else str(detail)[:90]))
    print(("✅ PASS  " if ok else "❌ FAIL  ") + name + ("" if detail is None else f"　[{detail}]"))


def _tmp_repo() -> Path:
    d = Path(tempfile.mkdtemp(prefix="orphan_auth_"))
    subprocess.run(["git", "init", "-q"], cwd=d, check=True)
    subprocess.run(["git", "remote", "add", "origin",
                    "https://example.invalid/x.git"], cwd=d, check=True)
    return d


def main() -> int:
    print("=" * 78)
    print("孤兒授權回歸測試（無 PUSH_HOLD 時的一次性授權必須作廢）")
    print("=" * 78)

    repo = _tmp_repo()
    try:
        auth = repo / ".git" / "RELEASE_AUTH"
        # ── T1 正常作廢：搬走 + 留稽核（且與「已使用」分開存放）──────────────
        auth.write_text(json.dumps({"id": "abc123def456", "commits": ["deadbeef"],
                                    "branch": "clean-main"}, ensure_ascii=False),
                        encoding="utf-8")
        out = ra.revoke(repo, "no-hold-orphan")
        chk(out is not None and Path(out).exists(), "T1 作廢後產生 .revoked-<id> 檔", out)
        chk(not auth.exists(), "T1 原授權檔已消失（不可再被 verify 接受）", None)
        rec = repo / ".git" / "RELEASE_AUTH_REVOKED" / "abc123def456.json"
        chk(rec.exists(), "T1 稽核紀錄落在 RELEASE_AUTH_REVOKED/", rec.name if rec.exists() else "缺")
        if rec.exists():
            obj = json.loads(rec.read_text(encoding="utf-8"))
            chk(obj.get("revoked_reason") == "no-hold-orphan", "T1 稽核含原因", obj.get("revoked_reason"))
            chk(bool(obj.get("revoked_at")), "T1 稽核含時間", obj.get("revoked_at"))
        used = repo / ".git" / "RELEASE_AUTH_USED" / "abc123def456.json"
        chk(not used.exists(), "T1 作廢不得寫入「已使用」目錄（避免稽核誤讀）", None)

        # ── T2 重複作廢：冪等，不抛錯、不偽造紀錄 ─────────────────────────
        chk(ra.revoke(repo, "again") is None, "T2 重複作廢回 None（冪等）", None)

        # ── T3 作廢後 verify 一律拒絕（fail-closed）────────────────────────
        ok, msg, _fp = ra.verify(repo=repo)
        chk(ok is False, "T3 作廢後 verify 拒絕", msg)

        # ── T4 無授權時作廢：回 None，不建空紀錄 ──────────────────────────
        chk(ra.revoke(repo, "none") is None, "T4 無授權可作廢 → None", None)
        extra = list((repo / ".git" / "RELEASE_AUTH_REVOKED").glob("*.json"))
        chk(len(extra) == 1, "T4 未產生多餘紀錄", len(extra))

        # ── T5 hook 靜態契約：孤兒清理段存在且 fail-closed ─────────────────
        hook = (ROOT / ".githooks" / "pre-push")
        if hook.exists():
            txt = hook.read_text(encoding="utf-8")
            chk("no-hold-orphan" in txt, "T5 pre-push 含孤兒授權清理段", None)
            seg = txt.split("no-hold-orphan", 1)
            chk(len(seg) == 2 and "exit 1" in seg[1][:400],
                "T5 作廢失敗時 fail-closed（exit 1）", None)
            chk('! -f "$GIT_DIR_HOLD/PUSH_HOLD"' in txt,
                "T5 清理條件限定「無 PUSH_HOLD」", None)
        else:
            chk(False, "T5 找不到 .githooks/pre-push", None)

        # ── T6 有 HOLD 時不得被此段清掉（避免誤刪合法授權）────────────────
        if hook.exists():
            txt = hook.read_text(encoding="utf-8")
            i_h = txt.find("PUSH_HOLD")
            i_o = txt.find("no-hold-orphan")
            chk(0 <= i_h < i_o, "T6 清理段位於 HOLD 段之後（不干擾 HOLD 放行）", f"{i_h}<{i_o}")
    finally:
        shutil.rmtree(repo, ignore_errors=True)

    print("=" * 78)
    ok = sum(1 for r in RESULTS if r[0])
    print(f"合計 {len(RESULTS)} 項｜PASS {ok}｜FAIL {len(RESULTS) - ok}")
    print("=" * 78)
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
