#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""atomic_io.py — 原子寫檔（tmp → os.replace，Windows 分享違規自動重試）

為什麼需要（2026-12-11 事故）：
    09:10 usd_fx_monitor 與盤前 digest 同分鐘執行。舊版用 write_text 直接截斷寫入，
    digest 的質押檢查撞上半寫入 → json 解析失敗 → 印「讀不到 snapshot.json」rc=1。

為什麼不能只用 os.replace：
    Windows 上若目的地檔案正被其他程序開啟（哪怕只是讀），os.replace 會拋
    PermissionError: [WinError 5]。故需要短重試；仍失敗才退回直接覆寫（並回報）。

用法：
    from atomic_io import write_json
    write_json(Path("snapshot.json"), snap, indent=1)
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

REPLACE_RETRIES = 40      # 40 × 0.05s ≈ 2 秒
REPLACE_WAIT = 0.05


def write_text(path: str | Path, text: str, *, encoding: str = "utf-8",
               retries: int = REPLACE_RETRIES, wait: float = REPLACE_WAIT) -> bool:
    """先寫 tmp 再 os.replace。回傳 True=原子成功、False=退回直接覆寫。"""
    p = Path(path)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding=encoding, newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    for i in range(max(1, retries)):
        try:
            os.replace(tmp, p)
            return True
        except PermissionError:
            if i + 1 < retries:
                time.sleep(wait)
    # 最後手段：直接覆寫（可能被讀方看到半截，但至少不讓寫方崩潰）
    with open(p, "w", encoding=encoding, newline="\n") as f:
        f.write(text)
    try:
        os.unlink(tmp)
    except OSError:
        pass
    return False


def write_json(path: str | Path, obj, *, indent: int = 1, ensure_ascii: bool = False,
               retries: int = REPLACE_RETRIES, wait: float = REPLACE_WAIT) -> bool:
    return write_text(path, json.dumps(obj, ensure_ascii=ensure_ascii, indent=indent),
                      retries=retries, wait=wait)


def load_json(path: str | Path, default=None, retries: int = 3, wait: float = 0.25):
    """讀 JSON；失敗重試（容忍其他程序正在寫檔的瞬間）。"""
    for i in range(max(1, retries)):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception:
            if i + 1 < retries:
                time.sleep(wait)
    return default
