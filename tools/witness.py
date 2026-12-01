#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""witness.py — hub.db 的離線見證（B-2／R-6／R-10）

為什麼要放在資料庫外面
--------------------
SQLite trigger 只能阻止「透過本程式或一般 SQL 連線」的竄改。具備檔案權限的人
可以直接 DROP TRIGGER、改 DB 檔、或用 sqlite3 CLI 繞過。因此不可變性需要
**資料庫之外的獨立見證**。

B-2 重構後的三種摘要（舊版只有一種，CIO 實測可被穿透）
--------------------------------------------------
1. **data_digest**：所有業務表的全部列，以 canonical JSON 序列化
   （`sort_keys` + `separators` + 欄位名陣列），不再用 `|` 拼接。
   舊版 `note='abc|def', raw=None` 與 `note='abc', raw='def|'` 撞同一個 digest。
2. **protection_digest**：`sqlite_master` 中所有 table／index／trigger／view 的
   型別、名稱、所屬表與 **完整 SQL**，加上 `PRAGMA schema_version`。
   舊版完全不看 schema → 拆掉六支 trigger 與 UNIQUE index 後 digest 一字不變。
3. **combined_digest**：schema_version + 前兩者，作為對外單一身分。

一致性：三者都在**同一個 BEGIN 讀取交易**內取得，不會出現「認證一個從未同時
存在的狀態」。WAL 中已提交但未 checkpoint 的交易由同一條連線讀到，因此主 DB
檔案 hash 不變也照樣反映內容變動。

R-6：DB 路徑與見證檔路徑改為**參數注入**，不再依賴 import 時固定的全域常數。
測試改路徑不會再污染真實見證鏈。

誠實聲明（不宣稱做不到的事）
--------------------------
- 同一台機器上的檔案權限仍可被具備管理員權限者改寫，包括見證檔本身。
- 真正防管理者的做法是把見證送到外部（另一台主機／雲端物件鎖定／紙本列印）。
- 本工具的定位是「**可偵測**」，不是「**不可竄改**」。請勿對外宣稱後者。

用法
----
    python tools/witness.py --record      # 記錄一筆見證
    python tools/witness.py --verify      # 比對目前 DB 與最近一筆見證＋鏈完整性
    python tools/witness.py --history     # 列出見證歷史
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "hub.db"
# 專案外、與 DB 不同目錄（預設家目錄下）
WITNESS_DIR = Path.home() / "lj_hub_witness"
WITNESS_FILE = WITNESS_DIR / "witness.jsonl"
TPE = timezone(timedelta(hours=8))


def default_witness_file() -> Path:
    """CLI 預設見證檔。函式化，避免模組載入時就把路徑釘死（R-6）。"""
    return WITNESS_DIR / "witness.jsonl"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _file_hashes(db: Path) -> dict:
    """DB 三件套（db／-wal／-shm）各自的 hash 與大小。"""
    out: dict = {}
    for label, suffix in (("db", ""), ("wal", "-wal"), ("shm", "-shm")):
        p = Path(str(db) + suffix)
        out[label] = {
            "path": str(p),
            "exists": p.exists(),
            "bytes": p.stat().st_size if p.exists() else 0,
            "sha256": _sha256(p) if p.exists() else None,
        }
    return out


def _canon(obj) -> bytes:
    """無歧義的 canonical 編碼：鍵排序、緊湊分隔、保留非 ASCII。"""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _norm(v):
    """把 SQLite 回傳值轉成可穩定序列化的形式（bytes→hex、非有限浮點→標記）。"""
    if isinstance(v, (bytes, bytearray, memoryview)):
        return {"__bytes__": bytes(v).hex()}
    if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
        return {"__float__": repr(v)}
    return v


def digests(db: Path | str | None = None) -> dict:
    """在單一讀取交易內取得一致快照，算出 data／protection／combined 三種摘要。"""
    db = Path(db or DB)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.isolation_level = None          # 手動控制交易，確保取樣一致性
    try:
        con.execute("BEGIN")
        schema_version = con.execute("PRAGMA schema_version").fetchone()[0]
        masters = [
            {"type": r[0], "name": r[1], "tbl": r[2], "sql": (r[3] or "").strip()}
            for r in con.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name")
        ]
        data: dict[str, dict] = {}
        for m in masters:
            if m["type"] != "table":
                continue
            t = m["name"]
            cols = [d[1] for d in con.execute(f'PRAGMA table_info("{t}")')]
            rows = con.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall()
            data[t] = {"cols": cols,
                       "rows": [[_norm(v) for v in row] for row in rows]}
        con.execute("COMMIT")
    finally:
        con.close()

    d_data = hashlib.sha256(_canon(data)).hexdigest()
    d_prot = hashlib.sha256(_canon({"schema_version": schema_version,
                                    "masters": masters})).hexdigest()
    d_all = hashlib.sha256(_canon({"schema_version": schema_version,
                                   "protection": d_prot,
                                   "data": d_data})).hexdigest()
    kinds: dict[str, list] = {"table": [], "index": [], "trigger": [], "view": []}
    for m in masters:
        kinds.setdefault(m["type"], []).append(m["name"])
    return {
        "data_digest": d_data,
        "protection_digest": d_prot,
        "combined_digest": d_all,
        "schema_version": schema_version,
        "objects": {k: sorted(v) for k, v in kinds.items()},
        "tables": {t: len(v["rows"]) for t, v in data.items()},
        "rows": sum(len(v["rows"]) for v in data.values()),
    }


COMMIT_DIGEST_FORMAT = "cd2"


def _commit_digest_report(db: Path) -> dict:
    """獨立重算每張 committed 快照的 commit_digest（刻意不 import hub，重寫一次公式）。

    為什麼重寫：見證工具的價值在於「不共用被驗對象的程式」。若兩邊算錯同一個地方，
    交叉核對（tests/test_r1_r2_r3.py）會立刻發現。

    狀態分類（信任鏈）：
      ok        = 與 cd2 重算相符
      legacy    = 等於舊版 cd1（只摘要 records），尚未升級 → 警告，不算失敗
      missing   = 從未算過 → 警告
      mismatch  = 既非 cd2 也非 cd1 → 偽造／移植 → 失敗
    """
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT snapshot_id, as_of, created_at, seq, parent_snapshot_id, commit_digest "
            "FROM snapshots WHERE status='committed' ORDER BY seq").fetchall()
        out = []
        for sid, as_of, created_at, seq, parent, stored in rows:
            recs = con.execute(
                "SELECT category, key, value_num, value_text, currency, unit, as_of,"
                "       level, parent_key FROM records WHERE snapshot_id=? ORDER BY key",
                (sid,)).fetchall()
            payload = [[_norm(v) for v in r] for r in recs]
            rec_digest = hashlib.sha256(_canon(payload)).hexdigest()
            cd2 = hashlib.sha256(_canon({
                "format": COMMIT_DIGEST_FORMAT, "snapshot_id": sid, "as_of": as_of,
                "created_at": created_at, "seq": seq, "parent_snapshot_id": parent,
                "record_count": len(payload), "records_digest": rec_digest})).hexdigest()
            if stored == cd2:
                st = "ok"
            elif stored is None:
                st = "missing"
            elif stored == rec_digest:
                st = "legacy"
            else:
                st = "mismatch"
            out.append({"snapshot_id": sid, "seq": seq, "status": st,
                        "stored": stored, "expected": cd2})
    except sqlite3.OperationalError:
        out = []                      # 不是 hub DB（沒有 snapshots／commit_digest）
    finally:
        con.close()
    counts: dict[str, int] = {}
    for x in out:
        counts[x["status"]] = counts.get(x["status"], 0) + 1
    return {"checked": len(out), "counts": counts,
            "ok": counts.get("mismatch", 0) == 0,
            "mismatches": [x for x in out if x["status"] == "mismatch"]}


def _snapshot_digest(db: Path) -> dict:
    """快照層摘要：每張快照的 id/as_of/狀態/seq/紀錄數，讓「少了一張」可被偵測。"""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT s.snapshot_id, s.as_of, s.status, s.seq, COUNT(r.record_id) "
            "FROM snapshots s LEFT JOIN records r ON r.snapshot_id = s.snapshot_id "
            "GROUP BY s.snapshot_id ORDER BY s.seq").fetchall()
    except sqlite3.OperationalError:
        # 不是 hub DB（沒有 snapshots 表）：回空摘要，不讓見證工具本身崩潰
        rows = []
    finally:
        con.close()
    items = [{"id": r[0], "as_of": r[1], "status": r[2], "seq": r[3], "records": r[4]}
             for r in rows]
    return {"count": len(items), "digest": hashlib.sha256(_canon(items)).hexdigest(),
            "committed": sum(1 for i in items if i["status"] == "committed"),
            "items": items}


def _entry_hash(entry: dict) -> str:
    """entry 自身的 hash（不含 entry_hash 欄位），用來接鏈。"""
    payload = {k: v for k, v in entry.items() if k != "entry_hash"}
    return hashlib.sha256(_canon(payload)).hexdigest()


def _load(witness_file: Path) -> list[dict]:
    if not witness_file.exists():
        return []
    out = []
    for lineno, line in enumerate(
            witness_file.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            # 壞行不得靜默跳過：記錄成一筆「毀損」標記，讓 verify 能報出來
            out.append({"at": None, "corrupt_line": lineno})
    return out


def record(db: Path | str | None = None,
           witness_file: Path | str | None = None) -> int:
    db = Path(db or DB)
    wf = Path(witness_file or default_witness_file())
    if not db.exists():
        print(f"❌ 找不到 DB：{db}", file=sys.stderr)
        return 2
    wf.parent.mkdir(parents=True, exist_ok=True)
    hist = _load(wf)
    prev = None
    for e in reversed(hist):
        if e.get("entry_hash"):
            prev = e["entry_hash"]
            break
    dg = digests(db)
    snap = _snapshot_digest(db)
    entry = {
        "at": datetime.now(TPE).isoformat(timespec="seconds"),
        "db": str(db),
        "db_sha256": _sha256(db),
        "db_bytes": db.stat().st_size,
        "files": _file_hashes(db),
        "data_digest": dg["data_digest"],
        "protection_digest": dg["protection_digest"],
        "combined_digest": dg["combined_digest"],
        "logical_digest": dg["combined_digest"],      # 舊欄位：指向 combined，向後相容
        "schema_version": dg["schema_version"],
        "objects": dg["objects"],
        "logical_tables": dg["tables"],
        "snapshots": {"count": snap["count"], "committed": snap["committed"],
                      "digest": snap["digest"]},
        "chain_prev": prev,
    }
    entry["entry_hash"] = _entry_hash(entry)
    with wf.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    print(json.dumps({"ok": True, "witness_file": str(wf),
                      "data_digest": dg["data_digest"],
                      "protection_digest": dg["protection_digest"],
                      "combined_digest": dg["combined_digest"],
                      "entry": entry}, ensure_ascii=False, indent=2))
    return 0


def _chain_check(hist: list[dict]) -> dict:
    """逐筆驗證 hash chain。回傳斷點位置與舊格式筆數。"""
    prev = None
    legacy = 0
    for i, e in enumerate(hist):
        if e.get("corrupt_line"):
            return {"ok": False, "broken_at": i,
                    "reason": f"第 {e['corrupt_line']} 行無法解析"}
        if "entry_hash" not in e:
            legacy += 1
            prev = None          # 舊格式無法接鏈
            continue
        if e.get("chain_prev") != prev:
            return {"ok": False, "broken_at": i,
                    "reason": f"鏈斷：第 {i + 1} 筆的 chain_prev 與前一筆 hash 不符"}
        if e["entry_hash"] != _entry_hash(e):
            return {"ok": False, "broken_at": i,
                    "reason": f"內容被改：第 {i + 1} 筆的 entry_hash 與內容不符"}
        prev = e["entry_hash"]
    return {"ok": True, "broken_at": None, "reason": "", "legacy_entries": legacy}


def verify(db: Path | str | None = None,
           witness_file: Path | str | None = None) -> int:
    db = Path(db or DB)
    wf = Path(witness_file or default_witness_file())
    hist = _load(wf)
    if not hist:
        print(f"❌ 沒有任何見證紀錄（{wf}）；先跑 --record", file=sys.stderr)
        return 2
    last = hist[-1]
    if "entry_hash" not in last:
        print("❌ 最近一筆見證是舊格式（無 entry_hash），無法驗證；請先 --record 一筆",
              file=sys.stderr)
        return 2
    chain = _chain_check(hist)
    dg = digests(db)
    snap = _snapshot_digest(db)
    cdig = _commit_digest_report(db)
    now_sha = _sha256(db)

    data_same = dg["data_digest"] == last.get("data_digest")
    prot_same = dg["protection_digest"] == last.get("protection_digest")
    snap_same = snap["digest"] == last["snapshots"]["digest"]
    db_same = now_sha == last["db_sha256"]

    warnings: list[dict] = []
    if not prot_same:
        warnings.append({
            "保護結構": "protection_digest 不符",
            "meaning": "trigger／index／view／schema 與見證當時不同",
            "可能原因": "防護被拆除或變更（亦可能是合法遷移，需人工核對）",
            "witnessed_objects": last.get("objects"),
            "current_objects": dg["objects"],
        })
    if not db_same:
        warnings.append({
            "主檔位元組": "db_sha256 不符",
            "meaning": "WAL 模式下 checkpoint 會改變主 DB 位元組，本身不代表竄改",
            "判準": "以 data_digest／protection_digest／snapshot_digest 為準",
        })
    if not cdig["ok"]:
        warnings.append({
            "提交摘要": "commit_digest 與內容／身分不符",
            "meaning": "committed 快照的提交摘要不是由 commit_snapshot() 算出，"
                       "疑似直接 SQL 偽造或從別的快照移植",
            "mismatches": cdig["mismatches"][:5],
        })

    ok = bool(chain["ok"] and data_same and prot_same and snap_same and cdig["ok"])
    res = {
        "ok": ok,
        "witnessed_at": last["at"],
        "witness_file": str(wf),
        "db_path": str(db),
        "chain_ok": chain["ok"],
        "chain_reason": chain["reason"],
        "legacy_entries": chain.get("legacy_entries", 0),
        "data_digest_match": data_same,
        "protection_digest_match": prot_same,
        "snapshot_digest_match": snap_same,
        "commit_digest_ok": cdig["ok"],
        "commit_digest_counts": cdig["counts"],
        "commit_digest_mismatches": cdig["mismatches"][:5],
        "db_sha256_match": db_same,
        "combined_digest": dg["combined_digest"],
        "schema_version": dg["schema_version"],
        "tables": dg["tables"],
        "warnings": warnings,
        "current": {"data_digest": dg["data_digest"],
                    "protection_digest": dg["protection_digest"],
                    "logical_rows": dg["rows"],
                    "snapshots": snap["count"], "committed": snap["committed"],
                    "objects": dg["objects"]},
        "witnessed": {"data_digest": last.get("data_digest"),
                      "protection_digest": last.get("protection_digest"),
                      "snapshots": last["snapshots"]["count"],
                      "committed": last["snapshots"]["committed"],
                      "objects": last.get("objects")},
        "note": ("一致：資料內容、防護結構與快照結構自見證後皆未變動"
                 if ok else
                 "不一致：鏈斷、資料內容、防護結構或快照結構已改變。"
                 "必須人工核對；本工具只保證「可偵測」，不保證「不可竄改」。"),
    }
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def history(witness_file: Path | str | None = None) -> int:
    wf = Path(witness_file or default_witness_file())
    hist = _load(wf)
    print(json.dumps([{"at": h.get("at"),
                       "db_sha256": (h.get("db_sha256") or "")[:16] + "…",
                       "data": (h.get("data_digest") or "")[:16] + "…",
                       "protection": (h.get("protection_digest") or "")[:16] + "…",
                       "wal_bytes": ((h.get("files") or {}).get("wal") or {}).get("bytes"),
                       "snapshots": h.get("snapshots")} for h in hist],
                     ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="witness", description="hub.db 離線見證（可偵測，非不可竄改）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--record", action="store_true")
    g.add_argument("--verify", action="store_true")
    g.add_argument("--history", action="store_true")
    ap.add_argument("--db", default=None, help="DB 路徑（預設 data/hub.db）")
    ap.add_argument("--witness-file", default=None, help="見證檔路徑")
    a = ap.parse_args()
    kw = {"db": a.db, "witness_file": a.witness_file}
    if a.record:
        return record(**kw)
    if a.verify:
        return verify(**kw)
    return history(witness_file=a.witness_file)


if __name__ == "__main__":
    raise SystemExit(main())
