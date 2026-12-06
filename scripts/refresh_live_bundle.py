#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""refresh_live_bundle.py — 產線用的 Bundle 刷新器（候選檔 → 驗證 → 原子替換）

設計原則（對應發布前審查的三項要求）
    1. **永不 force**：本檔不涉及 git；推送由發布批次以一般 `git push` 執行。
    2. **fail-open 但不得讓舊資料看起來像新資料**：
       - 先產生「候選檔」`<dir>/.live_bundle.candidate.json`，**不直接碰正式 bundle**
       - 候選檔通過驗證（JSON、8 domain、必要欄位、schema）才 `os.replace` 原子替換
       - 任何一步失敗：候選檔刪除、正式 bundle 原封不動、寫入日誌、`exit 0`（不擋日報）
       - 舊 bundle 的 `bundle_generated_at` 不會被更新 → 前端據 `source_as_of`／`lag_days` 顯示過期
    3. **失敗可追蹤、下次自動重試**：每次執行都 append 一行到 `logs/live_bundle.log`
    4. 不新增排程：由既有 07:00／22:38 tick 呼叫。

用法（固定參數）
    python scripts/refresh_live_bundle.py --repo <repo 根> --out data/live_bundle.json
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

DOMAINS = {"macro", "drawdown", "twr", "dis", "radar", "valuation", "verifier", "penetration"}
REQUIRED_DOMAIN_KEYS = {"status", "source_as_of", "payload_origin", "payload"}


def log(repo: Path, level: str, msg: str) -> None:
    line = f"{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\t{level}\t{msg}\n"
    p = repo / "logs" / "live_bundle.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(line)
    print(("⚠️  " if level != "OK" else "✅ ") + msg)


def validate(path: Path) -> tuple[bool, str]:
    try:
        b = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return False, f"JSON 解析失敗：{type(e).__name__}"
    if not isinstance(b, dict):
        return False, "不是物件"
    dom = b.get("domains")
    if not isinstance(dom, dict):
        return False, "缺 domains"
    if set(dom) != DOMAINS:
        return False, f"domain 集合不符：{sorted(set(dom) ^ DOMAINS)}"
    for name, d in dom.items():
        if not isinstance(d, dict) or not REQUIRED_DOMAIN_KEYS <= set(d):
            return False, f"{name} 欄位不足"
        if d.get("status") not in {"ok", "stale", "expired", "missing", "error"}:
            return False, f"{name} status 非法：{d.get('status')}"
        if d.get("status") in {"ok", "stale", "expired"} and d.get("payload") is None:
            return False, f"{name} 有 status 但 payload 為空"
    if not b.get("bundle_generated_at") or not b.get("schema_version"):
        return False, "缺 bundle_generated_at／schema_version"
    # schema 驗證（有 jsonschema 才做，沒有則以上述結構檢查為準）
    schema_path = path.parent.parent / "spec" / "live_bundle.schema.json"
    try:
        import jsonschema  # type: ignore
        if schema_path.exists():
            jsonschema.validate(b, json.loads(schema_path.read_text(encoding="utf-8")))
    except ImportError:
        pass
    except Exception as e:
        return False, f"schema 不符：{str(e)[:120]}"
    return True, f"ok={b['summary'].get('ok')}/{b['summary'].get('domains_total')} alert={b['summary'].get('alert_count')}"


def main() -> int:
    ap = argparse.ArgumentParser()
    here = Path(__file__).resolve().parent.parent
    ap.add_argument("--repo", default=str(here))
    ap.add_argument("--out", default="data/live_bundle.json")
    a = ap.parse_args()

    repo = Path(a.repo).resolve()
    out = (repo / a.out).resolve()
    cand = out.parent / ".live_bundle.candidate.json"

    if not (repo / "tools" / "live_bundle.py").exists():
        log(repo, "ERROR", f"找不到 tools/live_bundle.py（repo={repo}）")
        return 0  # fail-open

    cmd = [sys.executable, str(repo / "tools" / "live_bundle.py"),
           "--repo", str(repo), "--out", str(cand)]
    t0 = dt.datetime.now()
    p = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    tail = ((p.stdout or "") + (p.stderr or "")).strip().splitlines()[-1:] or [""]

    if p.returncode in (2, 3, 4) or not cand.exists():
        # 2=全失敗不替換 3=敏感守門 4=路徑錯誤 → 正式 bundle 不動
        if cand.exists():
            cand.unlink()
        log(repo, "ERROR", f"產生失敗 rc={p.returncode}｜{tail[0][:160]}")
        return 0

    ok, detail = validate(cand)
    if not ok:
        cand.unlink(missing_ok=True)
        log(repo, "ERROR", f"候選檔驗證失敗（{detail}）→ 保留舊 bundle")
        return 0

    os.replace(cand, out)          # 原子替換：驗證通過才生效
    ms = int((dt.datetime.now() - t0).total_seconds() * 1000)
    log(repo, "OK", f"bundle 已更新 {detail}｜rc={p.returncode}｜{ms}ms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
