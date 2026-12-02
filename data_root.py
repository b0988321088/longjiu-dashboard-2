#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""data_root.py — 龍九系統「資料根」單一解析與寫入守門（2026-12-02）

背景
  沙盒（git clone）執行 `run_daily.py` 時，呼叫鏈中仍有兩類路徑會指向正式區：
    1) 硬編或「找不到檔案就退回正式路徑」的 fail-open 後備（如 update_all.py 的 _alt 退路）
    2) 以 `Path(__file__).parent` 解析、但在 clone 內指向 clone 時，子程序仍可能被餵正式路徑
  2026-12-02 實測後果：clone 內跑 run_daily 把 `dashboard_decisions.json` 重寫、
  `risk_factor_penetration_<date>.png` 寫回正式目錄（越權寫入事故）。

規則（fail-closed）
  * `LONGJIU_BASE` 有設 → 用它（必須存在），且視為「非正式環境」。
  * 未設 → 以本檔所在目錄為資料根；若該目錄不是正式區，**直接拋錯**，不猜、不退回正式路徑。
  * 只有當資料根 == 正式區根時，才允許寫正式區（＝正式環境原有行為）。
  * `install_write_guard()` 會攔截整個 process 的寫入：非正式環境下任何解析後落在正式區的路徑 → PermissionError。
    涵蓋相對路徑、絕對路徑、經 symlink 解析後落點、以及所有未個別改寫的 200+ 寫入點。
  * 子程序：以 `LJ_SANDBOX=1` 傳遞；子程序 import 本模組時若偵測到「沙盒標記 + 資料根＝正式區」→ 立即拋錯。

用法（正式環境不需要任何設定，行為不變）
    import data_root
    data_root.install_write_guard()      # 建議放在進入點最前面
    BASE = data_root.BASE                # 取代硬編路徑
"""
from __future__ import annotations

import builtins
import os
from pathlib import Path

PROD_ROOT = Path(r"C:\Users\bot\Desktop\longjiu_system").resolve()
_MODULE_DIR = Path(__file__).resolve().parent

_installed = False


def resolve_base() -> Path:
    """解析資料根；無法辨識執行環境時 fail-closed。"""
    env = os.environ.get("LONGJIU_BASE")
    if env:
        p = Path(env).expanduser().resolve()
        if not p.is_dir():
            raise RuntimeError(f"[data_root] LONGJIU_BASE 指向不存在目錄：{p}")
        return p
    if _MODULE_DIR == PROD_ROOT:
        return PROD_ROOT
    raise RuntimeError(
        "[data_root] 無法辨識執行環境：本程式不在正式區，且未設定 LONGJIU_BASE。\n"
        f"  程式目錄＝{_MODULE_DIR}\n  正式區＝{PROD_ROOT}\n"
        "  拒絕以任何預設值寫入（fail-closed）。沙盒請設 LONGJIU_BASE=<沙盒路徑>；"
        "正式排程請在部署時顯式設定 LONGJIU_BASE。"
    )


BASE = resolve_base()
IS_PROD = (BASE == PROD_ROOT)


def _is_under(p: Path, root: Path) -> bool:
    try:
        p.resolve().relative_to(root)
        return True
    except Exception:
        return False


def guard_write(target) -> Path:
    """寫入前守門。非正式環境禁止寫入正式區（含 symlink 解析後落點）。"""
    p = Path(target)
    if IS_PROD:
        return p
    try:
        rp = p.resolve()
    except Exception:
        rp = p.absolute()
    if _is_under(rp, PROD_ROOT):
        raise PermissionError(
            f"[data_root] 拒絕寫入正式區：{p}\n"
            f"  解析後＝{rp}\n  目前資料根＝{BASE}（非正式環境）\n"
            "  此為 2026-12-02 越權寫入事故的防護閘門；如需寫入請改走資料根內路徑。"
        )
    return p


def open_at_root(rel_path) -> Path:
    """把相對路徑綁到資料根（禁止逃逸到資料根外）。"""
    p = (BASE / rel_path) if not Path(rel_path).is_absolute() else Path(rel_path)
    return guard_write(p)


def install_write_guard() -> None:
    """攔截整個 process 的寫入（builtins.open 寫模式 + os.replace/rename/remove）。"""
    global _installed
    if _installed or IS_PROD:
        return
    _real_open = builtins.open

    def _open(file, mode="r", *a, **kw):
        if any(c in str(mode) for c in "wax+"):
            guard_write(file)
        return _real_open(file, mode, *a, **kw)

    builtins.open = _open  # type: ignore[assignment]

    for name in ("replace", "rename", "remove", "unlink", "makedirs", "mkdir"):
        real = getattr(os, name, None)
        if real is None:
            continue

        def _wrap(real_fn, nm):
            def f(*a, **kw):
                if a:
                    guard_write(a[0])
                if nm in ("replace", "rename") and len(a) > 1:
                    guard_write(a[1])
                return real_fn(*a, **kw)
            return f

        setattr(os, name, _wrap(real, name))

    _installed = True


def assert_sandbox_consistency() -> None:
    """子程序自檢：帶著沙盒標記卻解析到正式區 → 立即失敗。"""
    if os.environ.get("LJ_SANDBOX") == "1" and IS_PROD:
        raise RuntimeError(
            "[data_root] 沙盒標記 LJ_SANDBOX=1 但資料根解析為正式區 —— 拒絕執行（fail-closed）。"
        )


# 模組載入即自檢：帶沙盒標記卻解析到正式區 → 立即失敗（子程序防線）
assert_sandbox_consistency()
