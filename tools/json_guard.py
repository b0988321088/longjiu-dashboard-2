#!/usr/bin/env python3
"""JSON 安全寫入（沿用原格式）＋ staged 整檔重排守門。

為什麼要這支（2026-11-17 實踩兩次）：
    snapshot.json 的原格式是 indent=1、檔尾無換行。被人用 json.dump(indent=2) 寫回，
    結果 9,749/9,746 行整檔重排 —— 真正的改動只有 3 個值，審查看不出來，13 段審查白花，
    diff 噪音也讓「有沒有改錯」無法人工複核。

用法：
    from json_guard import safe_json_write
    safe_json_write("snapshot.json", data)      # 自動偵測 indent／尾換行／中文轉義

    python tools/json_guard.py --check-staged    # pre-commit 用：偵測 staged 的整檔重排
    python tools/json_guard.py --probe <file>    # 印出偵測到的格式

守門規則（保守，避免誤擋產線）：
    1. 只看 *.json（含 .jsonl 不看，逐行 append 型）
    2. 只看「已存在於 HEAD」的檔案（新檔 removed=0 → 跳過）
    3. 只在 added+removed > 檔案行數 × 0.8 且檔案行數 ≥ 200 時才進入判定
    4. 進入判定後**再看語意**：比較 HEAD 與 staged 的 JSON 葉節點
       - 語意變動比例低（預設 ≤20%）→ 確認為整檔重排 → 擋
       - 語意變動比例高 → 實質更新（例如月度總結每個衍生欄位都改）→ 放行
       2026-12-01 事故：data/drawdown_2026-12.json 因總資產更新，連帶改變
       每個資產類別的 end/chg/pct，文字 738/699 行被誤判重排 → 整條收尾提交卡死。
       只靠行數無法區分「格式重排」與「結構性更新」，必須加入語意比對。
    5. commit message 含 [json-reflow-ok] 時放行（明確例外，留痕）
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def detect_format(text: str) -> dict:
    """從既有 JSON 文字推回寫入格式。找不到就退回 indent=1、無尾換行、不轉義中文。"""
    indent = None
    m = re.search(r"\n( +)\S", text)
    if m:
        indent = len(m.group(1))
    elif re.search(r"\n\t\S", text):
        indent = "\t"
    ascii_escaped = "\\u" in text and not re.search(r"[\u4e00-\u9fff]", text)
    return {
        "indent": indent if indent is not None else 1,
        "trailing_newline": text.endswith("\n"),
        "ensure_ascii": ascii_escaped,
    }


def safe_json_write(path: str | Path, obj, *, create_format: dict | None = None) -> dict:
    """以原檔格式寫回；檔案不存在時用 create_format（預設 indent=1、無尾換行）。

    回傳實際使用的格式，方便呼叫端回報「格式沿用/新建」。
    """
    p = Path(path)
    if not p.is_absolute():
        p = REPO / p
    if p.exists():
        fmt = detect_format(p.read_text(encoding="utf-8", errors="replace"))
    else:
        fmt = dict(create_format or {"indent": 1, "trailing_newline": False, "ensure_ascii": False})

    text = json.dumps(obj, ensure_ascii=fmt["ensure_ascii"], indent=fmt["indent"])
    if fmt["trailing_newline"]:
        text += "\n"
    p.write_text(text, encoding="utf-8", newline="\n")
    return fmt


def _git(*args: str) -> str:
    r = subprocess.run(["git", *args], cwd=str(REPO), capture_output=True)
    return r.stdout.decode("utf-8", errors="replace")


def _flatten(obj, prefix: str = "") -> dict:
    """把 JSON 攤平成 {路徑: 值}，用來計算「真正的語意差異」有幾個欄位。"""
    out: dict = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(_flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(_flatten(v, f"{prefix}[{i}]"))
    else:
        out[prefix] = obj
    return out


def semantic_delta(path: str) -> tuple[int, int] | None:
    """回傳 (葉節點總數, 相異葉節點數)。無法判定（非 JSON／讀不到）回 None。"""
    old_txt = _git("show", f"HEAD:{path}")
    new_txt = _git("show", f":{path}")
    if not old_txt.strip() or not new_txt.strip():
        return None
    try:
        a = _flatten(json.loads(old_txt))
        b = _flatten(json.loads(new_txt))
    except (json.JSONDecodeError, ValueError, RecursionError):
        return None
    keys = set(a) | set(b)
    if not keys:
        return (0, 0)
    sentinel = object()
    diff = sum(1 for k in keys if a.get(k, sentinel) != b.get(k, sentinel))
    return (len(keys), diff)


def check_staged(threshold: float = 0.8, min_lines: int = 200,
                message_file: str | None = None,
                semantic_threshold: float = 0.2) -> tuple[int, list[str]]:
    """回傳 (rc, 違規清單)。rc=1 代表疑似整檔重排。

    2026-11-22 修正：原本用 `git log -1` 讀「上一顆 commit」的 message 判斷放行，
    在 pre-commit 階段新 message 尚未成為 commit → [json-reflow-ok] 永遠無效（結構性死路）。
    改由 commit-msg hook 傳入 --message-file（git 已寫好本次 message）。
    """
    numstat = _git("diff", "--cached", "--numstat", "--", "*.json")
    if message_file:
        try:
            msg = Path(message_file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            msg = ""
    else:
        msg = _git("log", "-1", "--format=%B")
    allow = "[json-reflow-ok]" in msg

    bad: list[str] = []
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added, removed, path = parts[0], parts[1], parts[2]
        if added == "-" or removed == "-":      # 二進位
            continue
        if removed == "0":                      # 新檔
            continue
        total_txt = _git("show", f":{path}")
        total = max(1, total_txt.count("\n"))
        if total < min_lines:
            continue
        churn = int(added) + int(removed)
        if churn > total * threshold:
            sd = semantic_delta(path)
            if sd is None:
                bad.append(f"{path}: +{added}/-{removed} 行（檔案僅 {total} 行）"
                           "→ 疑似整檔重排（無法解析 JSON 內容，保守擋下）")
                continue
            n_keys, n_diff = sd
            ratio = (n_diff / n_keys) if n_keys else 0.0
            if ratio <= semantic_threshold:
                bad.append(f"{path}: +{added}/-{removed} 行（檔案僅 {total} 行），"
                           f"但語意只有 {n_diff}/{n_keys} 個欄位不同（{ratio:.1%}）"
                           "→ 疑似整檔重排")
            else:
                print(f"   ℹ️ {path}: 文字 +{added}/-{removed} 行，"
                      f"語意 {n_diff}/{n_keys} 欄位變動（{ratio:.1%}）"
                      "→ 實質更新，放行", file=sys.stderr)

    if bad:
        print("❌ 偵測到 JSON 整檔重排（真正的改動會被 diff 噪音淹沒）：", file=sys.stderr)
        for b in bad:
            print(f"   · {b}", file=sys.stderr)
        print("   修正：改用 tools/json_guard.py 的 safe_json_write() 重寫，"
              "或確認整檔重排是刻意的（commit message 加 [json-reflow-ok]）。", file=sys.stderr)
        if allow:
            print("   ⚠️ 已偵測 [json-reflow-ok] → 放行（留痕於 commit message）", file=sys.stderr)
            return 0, bad
        return 1, bad
    return 0, bad


def main() -> int:
    ap = argparse.ArgumentParser(description="JSON 安全寫入與整檔重排守門")
    ap.add_argument("--check-staged", action="store_true", help="pre-commit/commit-msg 用：檢查 staged 的 *.json")
    ap.add_argument("--message-file", metavar="FILE",
                    help="commit-msg hook 傳入的 message 檔（判斷 [json-reflow-ok]）")
    ap.add_argument("--probe", metavar="FILE", help="印出該檔偵測到的格式（不寫入）")
    ap.add_argument("--threshold", type=float, default=0.8, help="改動行數占比門檻（預設 0.8）")
    ap.add_argument("--min-lines", type=int, default=200, help="小於此行數的檔不判（預設 200）")
    ap.add_argument("--semantic-threshold", type=float, default=0.2,
                    help="語意變動比例低於此值即判整檔重排（預設 0.2）")
    a = ap.parse_args()

    if a.probe:
        p = Path(a.probe)
        if not p.is_absolute():
            p = REPO / p
        print(f"{p.name}: {detect_format(p.read_text(encoding='utf-8', errors='replace'))}")
        return 0

    if a.check_staged:
        rc, bad = check_staged(a.threshold, a.min_lines, a.message_file, a.semantic_threshold)
        if rc == 0 and not bad:
            pass  # 靜默：pre-commit 無事不打字
        return rc

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
