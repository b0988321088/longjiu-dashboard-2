#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""acebidx_cache.py — acebidx 詳情頁共用抓取＋快取（2026-12-28 建立）

為什麼（2026-12-28 盤前 digest 09:15 實況）：
    台電標案（300s）／中部設計監造小額案（240s）兩節「檢查失敗：逾時」。
    實測 acebidx 詳情頁 11 頁：0.1~0.3s 的 4 頁是「已進 CDN」，9~31s 與
    15s 逾時的是「伺服器端還在生成」；同一頁第二次請求就變 0.1s。
    原設計最壞情況：設計監造是序列抓（11 筆 × 3 次重試 × 40s 逾時）、
    台電是 64 筆詳情 ÷ 4 併發 × (25s × 2 次)。兩個都遠超 digest 預算。

規則（三條）：
    ① 短逾時（6s）＋多次重試：第一次逾時等於「幫 CDN 暖頁」，第二次通常 <1s。
    ② 詳情頁結果落盤快取（LOCALAPPDATA/hermes/cache/acebidx_detail_cache.json，
       TTL 6 小時）→ 同一輪的兩支腳本／同一天重跑不重複打 acebidx。
       快取刻意放在 repo 外：它是純暫存，不進版控、不製造 dirty。
    ③ 抓不到一律回 {}（不拋例外），由呼叫端標「金額未載／截止日未載」。
"""
from __future__ import annotations

import html as htmlmod
import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "Chrome/120 Safari/537.36")
DETAIL_URL = "https://acebidx.com/zh-TW/docs/tender/id/{}"

TTL_SEC = 6 * 3600      # 詳情頁快取有效期
TIMEOUT = 6.0           # 單次請求逾時（暖頁後第二次通常 <1s）
ATTEMPTS = 3            # 單頁最多嘗試次數
RETRY_SLEEP = 1.5       # 重試間隔（暖頁需要時間）
NEG_TTL = 600           # 本輪抓失敗的記憶（避免同一輪重複打壞頁）

BUDGET_RE = re.compile(r"預算金額\s*([0-9][0-9,]*)")


def _cache_path() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(root) / "hermes" / "cache" / "acebidx_detail_cache.json"


_LOCK = threading.Lock()
_MEM: dict[str, tuple[float, dict]] = {}


def _read_disk() -> dict:
    p = _cache_path()
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _write_disk(doc: dict) -> None:
    p = _cache_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)
    except Exception:  # noqa: BLE001
        pass                    # 快取寫不進去看不影響本輪結果


def parse_detail(raw: str) -> dict:
    """acebidx 詳情頁 → {budget, cat, deadline, place}（與 design_supervision_watch 同源）。"""
    meta = re.search(r"預算金額：([0-9.]+)萬", raw)
    budget = int(float(meta.group(1)) * 10000) if meta else None
    if budget is None:
        m2 = BUDGET_RE.search(raw)
        if m2:
            budget = int(m2.group(1).replace(",", ""))
    text = re.sub(r"<script.*?</script>", "", raw, flags=re.S)
    text = re.sub(r"<style.*?</style>", "", text, flags=re.S)
    text = re.sub(r"<[^>]+>", "\n", text)
    lines = [x.strip() for x in htmlmod.unescape(text).split("\n") if x.strip()]
    joined = "\n".join(lines)

    def grab(key: str, n: int = 60) -> str:
        i = joined.find(key)
        if i < 0:
            return ""
        return re.sub(r"\s+", " ", joined[i:i + n].replace("\n", " "))

    cat = ""
    cm = re.search(r"勞務類\s*—\s*(86\d\d)\s*—\s*([^\n]{0,12})", joined)
    if cm:
        cat = f"{cm.group(1)} {cm.group(2)}".strip()
    deadline = re.sub(r"\s+", " ", grab("截止投標", 30).replace("截止投標", "")).strip()[:16]
    place = grab("履約地點", 30).replace("履約地點", "").strip()
    place = re.sub(r"\(.*", "", place).replace("履約", "").strip()[:6]
    return {"budget": budget, "cat": cat, "deadline": deadline, "place": place}


def _fetch_raw(tid: str, timeout: float) -> str:
    req = urllib.request.Request(DETAIL_URL.format(tid), headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="ignore")


def get_detail(tid: str, ttl: float = TTL_SEC, timeout: float = TIMEOUT,
               attempts: int = ATTEMPTS) -> dict:
    """取一筆詳情（快取優先）。任何失敗回 {}，不拋例外。"""
    if not tid:
        return {}
    now = time.time()
    with _LOCK:
        hit = _MEM.get(tid)
        if hit and now - hit[0] < ttl:
            return dict(hit[1])
        doc = _read_disk()
        ent = doc.get(tid)
        if isinstance(ent, dict) and now - float(ent.get("fetched_at") or 0) < ttl:
            data = {k: ent.get(k) for k in ("budget", "cat", "deadline", "place")}
            _MEM[tid] = (float(ent.get("fetched_at") or now), data)
            return dict(data)

    for i in range(max(1, attempts)):
        try:
            raw = _fetch_raw(tid, timeout)
            data = parse_detail(raw)
            if data.get("budget") is None and not data.get("deadline") and not data.get("place"):
                raise ValueError("詳情頁解析為空（可能被限流或改版）")
            with _LOCK:
                doc = _read_disk()
                doc[tid] = {**data, "fetched_at": time.time()}
                # 只留 14 天內的條目，避免檔無限長大
                cutoff = time.time() - 14 * 86400
                doc = {k: v for k, v in doc.items()
                       if isinstance(v, dict) and float(v.get("fetched_at") or 0) >= cutoff}
                _write_disk(doc)
                _MEM[tid] = (time.time(), data)
            return dict(data)
        except Exception:  # noqa: BLE001
            if i < attempts - 1:
                time.sleep(RETRY_SLEEP)
    with _LOCK:
        _MEM[tid] = (time.time() - ttl + NEG_TTL, {})   # 短暫負快取
    return {}


def clear_mem() -> None:
    """測試用：清掉執行內記憶快取。"""
    with _LOCK:
        _MEM.clear()
