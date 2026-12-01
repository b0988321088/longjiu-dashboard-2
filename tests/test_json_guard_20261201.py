#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_json_guard_20261201.py — json_guard 整檔重排守門的回歸測試

背景（2026-12-01 實際事故）：
22:38 收尾提交被 commit-msg hook 擋下，理由是
`data/drawdown_2026-12.json: +370/-368 行（檔案僅 699 行）→ 疑似整檔重排`。
但那是**真實資料更新**（總資產 25,739,419→25,918,135，517 個葉節點有 390 個變動
＝75.4%），不是格式重排。舊守門只看文字 churn 比例，無法區分兩者 → 產線卡死。

修法：churn 超標後改用「語意差異比例」判定
  · 語意變動 ≤ semantic_threshold（預設 0.2）→ 確為重排 → 擋
  · 語意變動 > 門檻 → 實質更新 → 放行
  · 無法解析 JSON → 保守擋（不確定就不放行）

本測試在**獨立臨時 repo** 內跑，不動真實 repo（json_guard.REPO 以 monkeypatch 換掉）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import json_guard as JG  # noqa: E402

PASS = FAILL = 0
FAILS: list[str] = []


def ok(cond: bool, name: str, detail: str = "") -> None:
    global PASS, FAILL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAILL += 1
        FAILS.append(name)
        print(f"  ❌ {name}{('  ' + detail) if detail else ''}")


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True)


def new_repo() -> Path:
    d = Path(tempfile.mkdtemp(prefix="jg_"))
    git(d, "init", "-q")
    git(d, "config", "user.email", "t@example.com")
    git(d, "config", "user.name", "t")
    git(d, "config", "core.autocrlf", "false")
    return d


def write_json(repo: Path, name: str, obj, indent: int) -> None:
    p = repo / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8", newline="\n")


def baseline(repo: Path, name: str, obj, indent: int = 1) -> None:
    write_json(repo, name, obj, indent)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", "base")


def big_obj(n: int = 220) -> dict:
    """產生 > min_lines(200) 行的 JSON，且欄位數足以計算語意比例。"""
    return {f"key_{i:03d}": {"value": i * 1.5, "label": f"列{i}", "ratio": i / 1000.0}
            for i in range(n)}


def bump_all(obj, factor: float = 1.5):
    """把每個數值放大 → 模擬「整批資料真的更新」。"""
    if isinstance(obj, dict):
        return {k: bump_all(v, factor) for k, v in obj.items()}
    if isinstance(obj, list):
        return [bump_all(v, factor) for v in obj]
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, (int, float)):
        return round(obj * factor, 4)
    return obj


def main() -> int:
    print("=" * 66)
    print("json_guard 整檔重排守門 — 回歸測試")
    print("=" * 66)
    original_repo = JG.REPO

    # ── 1. 純格式重排：語意相同、文字全變 → 必須擋 ──────────────────────
    print("\n【1】純格式重排（indent 1→2，語意 0% 變動）→ 應擋")
    repo = new_repo()
    JG.REPO = repo
    obj = big_obj()
    baseline(repo, "data/x.json", obj, indent=1)
    write_json(repo, "data/x.json", obj, indent=2)
    git(repo, "add", "data/x.json")
    rc, bad = JG.check_staged()
    ok(rc == 1, "rc=1（擋下）", f"實際 rc={rc}")
    ok(bool(bad), "有違規訊息", f"{bad}")

    # ── 2. 真實大更新：語意 ~100% 變動 → 必須放行 ──────────────────────
    print("\n【2】實質更新（語意 100% 欄位變動）→ 應放行")
    repo = new_repo()
    JG.REPO = repo
    obj = big_obj()
    baseline(repo, "data/x.json", obj, indent=1)
    write_json(repo, "data/x.json", bump_all(obj), indent=1)
    git(repo, "add", "data/x.json")
    rc, bad = JG.check_staged()
    ok(rc == 0, "rc=0（放行）", f"實際 rc={rc} {bad}")
    delta = JG.semantic_delta("data/x.json")
    ok(delta is not None and delta[1] / max(delta[0], 1) > 0.2,
       "語意變動率 > 20%", f"delta={delta}")

    # ── 3. 邊界：語意變動極小但文字 churn 大（典型「3 個值變 + 整檔重排」）──
    print("\n【3】邊界：只改 2 個值但整檔重排（語意 ~1%）→ 應擋")
    repo = new_repo()
    JG.REPO = repo
    obj = big_obj()
    baseline(repo, "data/x.json", obj, indent=1)
    mod = json.loads(json.dumps(obj))
    mod["key_000"]["value"] = 999.0
    mod["key_001"]["value"] = 998.0
    write_json(repo, "data/x.json", mod, indent=2)
    git(repo, "add", "data/x.json")
    rc, bad = JG.check_staged()
    ok(rc == 1, "rc=1（擋下，避免真改動被噪音淹沒）", f"實際 rc={rc}")

    # ── 4. 無法解析 JSON → 保守擋 ────────────────────────────────────
    print("\n【4】staged 內容不是合法 JSON → 保守擋（不放行）")
    repo = new_repo()
    JG.REPO = repo
    baseline(repo, "data/x.json", big_obj(), indent=1)
    p = repo / "data/x.json"
    p.write_text("{\"broken\": " + "\n".join(["1,"] * 400) + "}", encoding="utf-8")
    git(repo, "add", "data/x.json")
    rc, bad = JG.check_staged()
    ok(rc == 1, "rc=1（無法判定時擋下）", f"實際 rc={rc}")

    # ── 5. [json-reflow-ok] 明確留痕 → 放行 ─────────────────────────
    print("\n【5】commit message 含 [json-reflow-ok] → 放行")
    repo = new_repo()
    JG.REPO = repo
    obj = big_obj()
    baseline(repo, "data/x.json", obj, indent=1)
    write_json(repo, "data/x.json", obj, indent=2)
    git(repo, "add", "data/x.json")
    msg = repo / "msg.txt"
    msg.write_text("chore: 刻意重排\n\n[json-reflow-ok]\n", encoding="utf-8")
    rc, bad = JG.check_staged(message_file=str(msg))
    ok(rc == 0, "rc=0（留痕放行）", f"實際 rc={rc} {bad}")

    # ── 6. 小檔案不檢查（min_lines）──────────────────────────────────
    print("\n【6】檔案小於 min_lines → 不觸發檢查")
    repo = new_repo()
    JG.REPO = repo
    small = {"a": 1, "b": 2}
    baseline(repo, "data/s.json", small, indent=1)
    write_json(repo, "data/s.json", small, indent=2)
    git(repo, "add", "data/s.json")
    rc, bad = JG.check_staged()
    ok(rc == 0, "rc=0（小檔略過）", f"實際 rc={rc} {bad}")

    # ── 7. safe_json_write 沿用原格式 ────────────────────────────────
    print("\n【7】safe_json_write 沿用原檔格式（indent 與尾換行）")
    repo = new_repo()
    JG.REPO = repo
    p = repo / "data/f.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"a": 1}, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
    fmt = JG.safe_json_write("data/f.json", {"a": 2, "b": [1, 2]})
    text = p.read_text(encoding="utf-8")
    ok(fmt["indent"] == 4, "偵測到 indent=4", str(fmt))
    ok(text.endswith("\n"), "保留尾換行")
    ok('"b"' in text and "\n" in text, "內容已寫入且為多行")

    # ── 8. 語意比較不得把「鍵消失」判成相同 ─────────────────────────
    print("\n【8】鍵被刪除 / 新增 → 必須算語意差異")
    repo = new_repo()
    JG.REPO = repo
    obj = big_obj()
    baseline(repo, "data/x.json", obj, indent=1)
    mod = json.loads(json.dumps(obj))
    for k in list(mod)[:60]:
        del mod[k]
    write_json(repo, "data/x.json", mod, indent=1)
    git(repo, "add", "data/x.json")
    delta = JG.semantic_delta("data/x.json")
    ok(delta is not None and delta[1] >= 60, "刪除的 60 個鍵被計入差異", f"delta={delta}")

    JG.REPO = original_repo
    print("\n" + "=" * 66)
    print(f"結果：通過 {PASS} 項／失敗 {FAILL} 項")
    if FAILS:
        print("失敗項：" + "、".join(FAILS))
    print("=" * 66)
    return 0 if FAILL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
