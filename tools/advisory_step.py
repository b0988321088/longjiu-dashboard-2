#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""advisory_step.py — 顧問式（非阻斷）步驟執行器

2026-12-02 使用者裁決（TWR Consistency Advisory Mode）：
  估值時點一致性這類「一般資料品質／顯示」問題只回報、不阻斷產線；
  只有 P0（核心真值讀不到／計算無法執行）才允許中斷。

契約：
  · 步驟回傳 rc=0            → 視為通過（或顧問式 WARN 自行 exit 0），產線繼續。
  · 步驟回傳其他 rc（非 P0） → 記錄 + 印出，**產線繼續**（不設 ok=False）。
  · 步驟回傳 rc=P0_RC(3)     → P0，回報 p0=True，呼叫端應中止產線。

本模組只依賴標準庫，方便被 sync_all 與測試同時引用。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

P0_RC = 3          # 子步驟以此 exit code 宣告「我是 P0，請中斷」
_TAIL_LINES = 4


def run(label: str, cmd: str, base=None, timeout: int = 300) -> dict:
    """執行一個顧問式步驟。永不因一般失敗拋例外。"""
    cwd = str(base or Path.cwd())
    print(f"\n=== {label}（顧問式：不阻斷）===")
    try:
        r = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True,
                           text=True, timeout=timeout)
        rc = r.returncode
        out = (r.stdout or "").strip()
        err = (r.stderr or "").strip()
    except subprocess.TimeoutExpired:
        rc, out, err = 124, "", f"timeout {timeout}s"
    except Exception as e:                        # noqa: BLE001
        rc, out, err = 125, "", f"{type(e).__name__}: {e}"

    for line in out.splitlines()[-_TAIL_LINES:]:
        if line.strip():
            print("  " + line.strip()[:160])
    if rc != 0:
        tail = (err or out).splitlines()[-2:]
        for line in tail:
            print("  ⚠️ " + line.strip()[:160])

    p0 = rc == P0_RC
    if p0:
        print("  ⛔ P0（核心真值／計算無法執行）→ 依 P0 程序處理")
    elif rc != 0:
        print("  ℹ️ 顧問式告警：已記錄，產線繼續")
    return {"label": label, "rc": rc, "p0": p0, "stdout": out, "stderr": err}


if __name__ == "__main__":                        # 手動試跑：python tools/advisory_step.py "<cmd>"
    _cmd = " ".join(sys.argv[1:]) or "echo ok"
    _res = run("advisory 手動執行", _cmd)
    sys.exit(P0_RC if _res["p0"] else 0)
