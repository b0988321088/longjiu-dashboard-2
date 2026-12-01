#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hub.py — Longjiu 統一資料中樞（第一階段，隔離區）

設計原則
--------
1. **快照不可覆蓋**：snapshot 一旦 committed，任何 record 的 UPDATE／DELETE 都被
   SQLite trigger 擋下（不是只靠程式自律）。「回復」＝以舊快照為父建立新快照，
   不是刪資料。
2. **資料日期 ≠ 更新時間**：as_of（該數字對應的日期）與 updated_at（寫入時間）
   是兩個獨立欄位，匯入 11/30 報表不得把 as_of 寫成今天。
3. **保留原始輸入**：每筆 record 可帶 raw（CSV 列／Excel 儲存格／截圖檔名），
   不得只留彙總數字。
4. **不淘汰現有來源**：第一階段透過 adapters 讀既有 snapshot.json，不搬移、不改寫。

本檔只負責「存與取」，不含財務計算（見 compute.py）。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "hub-v1"
CATEGORIES = ("asset", "liability", "cashflow", "allocation", "risk_policy", "decision")
CURRENCIES = ("TWD", "USD", "JPY", "CNY", "EUR", "NA")
UNITS = ("TWD", "USD", "JPY", "CNY", "EUR", "pct", "count", "text", "month")
VERIFY = ("confirmed", "unverified", "estimated", "stale")
# B4：不可變性所需的 trigger 全集。開檔時逐項驗證，缺一即報（不得靜默）
REQUIRED_TRIGGERS = ("trg_rec_no_update", "trg_rec_no_delete", "trg_rec_no_insert",
                     "trg_snap_lock", "trg_snap_no_delete", "trg_snap_no_edit_v2",
                     "trg_snap_no_fake_commit", "trg_snap_commit_digest_v2")
# R-2：commit_digest 的格式版本。cd2 = 綁定「快照身分＋內容」，
# cd1（舊）只摘要 records，可被移植到別的快照而不被發現。
COMMIT_DIGEST_FORMAT = "cd2"
# B3：資料角色。0=明細、1=子小計、2=總計。None=未標（僅扁平結構可接受）
LEVELS = (0, 1, 2)

# B2：金額量級上限。1e30 這類數值一旦入庫，後續任何加總都不再可信
MAX_ABS_AMOUNT = 1e12

def _split_statements(script: str) -> list[str]:
    """把 DDL 切成單一語句（CREATE TRIGGER 的 body 內含分號，不能按 ";" 硬切）。

    `executescript()` 會在執行前隱式 COMMIT，等於讓「欄位遷移 + trigger 建立」
    無法包在同一個交易裡。改用 sqlite3.complete_statement() 逐句切分後單獨 execute，
    才能整批 rollback（R-3 不得留下半套 schema）。
    """
    stmts: list[str] = []
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            s = buf.strip()
            if s and not s.upper().startswith("PRAGMA JOURNAL_MODE"):
                stmts.append(s)
            buf = ""
    if buf.strip():
        stmts.append(buf.strip())
    return stmts


DDL = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id        TEXT PRIMARY KEY,
    as_of              TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    status             TEXT NOT NULL CHECK (status IN ('draft','committed','abandoned')),
    parent_snapshot_id TEXT,
    note               TEXT,
    source             TEXT,
    commit_digest      TEXT,
    seq                INTEGER
);
CREATE TABLE IF NOT EXISTS records (
    record_id           TEXT PRIMARY KEY,
    snapshot_id         TEXT NOT NULL,
    category            TEXT NOT NULL,
    key                 TEXT NOT NULL,
    value_text          TEXT,
    value_num           REAL,
    currency            TEXT NOT NULL,
    unit                TEXT NOT NULL,
    as_of               TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    source              TEXT NOT NULL,
    verification_status TEXT NOT NULL,
    schema_version      TEXT NOT NULL,
    note                TEXT,
    raw_json            TEXT,
    level               INTEGER,
    parent_key          TEXT,
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_rec ON records(snapshot_id, category, key);
CREATE UNIQUE INDEX IF NOT EXISTS ux_snapshots_seq ON snapshots(seq);
CREATE INDEX IF NOT EXISTS ix_rec_cat ON records(snapshot_id, category);

-- 不可覆蓋：committed 快照的紀錄禁止改、禁止刪
CREATE TRIGGER IF NOT EXISTS trg_rec_no_update
BEFORE UPDATE ON records
WHEN (SELECT status FROM snapshots WHERE snapshot_id = OLD.snapshot_id) = 'committed'
BEGIN SELECT RAISE(ABORT, 'committed snapshot is immutable (update blocked)'); END;

CREATE TRIGGER IF NOT EXISTS trg_rec_no_delete
BEFORE DELETE ON records
WHEN (SELECT status FROM snapshots WHERE snapshot_id = OLD.snapshot_id) = 'committed'
BEGIN SELECT RAISE(ABORT, 'committed snapshot is immutable (delete blocked)'); END;

CREATE TRIGGER IF NOT EXISTS trg_snap_lock
BEFORE UPDATE ON snapshots
WHEN OLD.status = 'committed' AND NEW.status <> 'committed'
BEGIN SELECT RAISE(ABORT, 'committed snapshot status is locked'); END;

-- B4-2：committed 快照的 records 禁止「追加」（原本只擋 UPDATE/DELETE）
CREATE TRIGGER IF NOT EXISTS trg_rec_no_insert
BEFORE INSERT ON records
WHEN (SELECT status FROM snapshots WHERE snapshot_id = NEW.snapshot_id) = 'committed'
BEGIN SELECT RAISE(ABORT, 'committed snapshot is immutable (insert blocked)'); END;

-- B4-3：committed 快照本身禁止刪除（原本完全沒擋）
CREATE TRIGGER IF NOT EXISTS trg_snap_no_delete
BEFORE DELETE ON snapshots
WHEN OLD.status = 'committed'
BEGIN SELECT RAISE(ABORT, 'committed snapshot cannot be deleted'); END;

-- B4-4／R-2：committed 快照「所有」可變欄位禁止改寫（含 commit_digest）
-- R-3：採版本化遷移 —— 先建立 v2，再刪除舊名。任何時刻都有一套規則生效，
--      不會出現「舊的已 DROP、新的還沒 CREATE」的空窗被其他程序讀到。
CREATE TRIGGER IF NOT EXISTS trg_snap_no_edit_v2
BEFORE UPDATE ON snapshots
WHEN OLD.status = 'committed'
 AND (NEW.as_of              IS NOT OLD.as_of
   OR NEW.parent_snapshot_id IS NOT OLD.parent_snapshot_id
   OR NEW.seq                IS NOT OLD.seq
   OR NEW.created_at         IS NOT OLD.created_at
   OR NEW.note               IS NOT OLD.note
   OR NEW.source             IS NOT OLD.source
   OR NEW.snapshot_id        IS NOT OLD.snapshot_id
   OR NEW.commit_digest      IS NOT OLD.commit_digest)
BEGIN SELECT RAISE(ABORT, 'committed snapshot metadata is immutable'); END;
DROP TRIGGER IF EXISTS trg_snap_no_edit;

-- R-2：committed 快照只能由 commit_snapshot() 產生。
-- 舊版允許直接 INSERT status='committed'（手工 SQL 即可偽造一份「合法外觀」的生效版本）。
CREATE TRIGGER IF NOT EXISTS trg_snap_no_fake_commit
BEFORE INSERT ON snapshots
WHEN NEW.status = 'committed'
BEGIN SELECT RAISE(ABORT, 'committed snapshot must be created through commit_snapshot()'); END;

-- R-2：draft→committed 必須帶「格式合法」的 commit_digest（64 個小寫十六進位）。
-- SQLite 無法在 trigger 內重算 sha256，因此這道只保證「形狀合法」；
-- 「數值是否真的等於內容＋身分」由 Hub 開檔時的 verify_commit_digests() 驗證，
-- 兩層分工：SQL 擋手滑與格式錯誤，程式層擋偽造與移植。
DROP TRIGGER IF EXISTS trg_snap_commit_digest;
CREATE TRIGGER IF NOT EXISTS trg_snap_commit_digest_v2
BEFORE UPDATE ON snapshots
WHEN NEW.status = 'committed' AND OLD.status <> 'committed'
 AND (NEW.commit_digest IS NULL
   OR LENGTH(NEW.commit_digest) <> 64
   OR NEW.commit_digest GLOB '*[^0-9a-f]*')
BEGIN SELECT RAISE(ABORT, 'draft->committed requires a valid 64-hex commit_digest'); END;

-- 完整性事件帳：trigger 缺失、重建、孤兒紀錄等異常一律留痕（不得靜默）
CREATE TABLE IF NOT EXISTS integrity_events (
    event_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    kind      TEXT NOT NULL,
    detail    TEXT
);
"""


class HubError(Exception):
    """格式或狀態錯誤（呼叫端應顯示給使用者，不可靜默）。"""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_snapshot_id(when: datetime | None = None) -> str:
    when = when or datetime.now()
    return f"snap-{when:%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:4]}"


def new_record_id(payload: dict) -> str:
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return "rec-" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


_SCHEMA_CACHE: dict | None = None


def load_schema() -> dict:
    """載入 schema/hub_schema.json。找不到就拒絕（不得在無 schema 下寫入）。"""
    global _SCHEMA_CACHE
    if _SCHEMA_CACHE is None:
        p = Path(__file__).resolve().parent.parent / "schema" / "hub_schema.json"
        if not p.exists():
            raise HubError(f"找不到 schema：{p}（不得在沒有 schema 的情況下寫入）")
        _SCHEMA_CACHE = json.loads(p.read_text(encoding="utf-8"))
    return _SCHEMA_CACHE


def _schema_view(row: dict) -> dict:
    """把儲存形狀（value_num / value_text）轉成 schema 描述的邏輯形狀（value）。

    R-6：schema 的 required 寫的是 value，實際欄位是 value_num/value_text。
    這個映射讓「schema 真的被程式載入並驗證」，而不是只當文件。
    """
    v = row.get("value_num")
    if v is None:
        v = row.get("value_text")
    return {**row, "value": v}


def validate_against_schema(row: dict) -> list[str]:
    """以 schema 實體驗證（required／enum／pattern／maxLength／const）。

    只實作本 schema 實際用到的關鍵字，不引入外部相依。
    """
    sch = load_schema()
    rec = _schema_view(row)
    errs: list[str] = []
    for f in sch.get("required", []):
        if f not in rec or rec[f] in (None, ""):
            errs.append(f"schema 缺必要欄位 {f}")
    for f, spec in (sch.get("properties") or {}).items():
        if f not in rec or rec[f] is None:
            continue
        val = rec[f]
        en = spec.get("enum")
        if en is not None and val not in en:
            errs.append(f"schema：{f}={val!r} 不在允許值")
        pat = spec.get("pattern")
        if pat and isinstance(val, str) and not re.search(pat, val):
            errs.append(f"schema：{f}={val!r} 不符格式 {pat}")
        mx = spec.get("maxLength")
        if mx and isinstance(val, str) and len(val) > mx:
            errs.append(f"schema：{f} 長度 {len(val)} 超過 {mx}")
        cn = spec.get("const")
        if cn is not None and val != cn:
            errs.append(f"schema：{f} 必須為 {cn!r}")
    return errs


def validate_record(rec: dict, snapshot_id: str) -> dict:
    """驗證單筆 record。回傳正規化後的 dict；不合法 raise HubError（含欄位名）。

    刻意不用 jsonschema：這裡要能對使用者講清楚「哪一欄錯、錯在哪」。
    """
    errs: list[str] = []
    for f in ("category", "key", "value", "currency", "unit", "as_of", "source"):
        if f not in rec or rec[f] in (None, ""):
            errs.append(f"缺欄位 {f}")
    if errs:
        raise HubError("；".join(errs))

    # R-6：超長不得靜默截斷（舊版把 200 字 key 截成 120、500 字 source 截成 200）
    if len(str(rec["key"])) > 120:
        errs.append(f"key 長度 {len(str(rec['key']))} 超過 120：拒絕（不截斷）")
    if len(str(rec["source"])) > 200:
        errs.append(f"source 長度 {len(str(rec['source']))} 超過 200：拒絕（不截斷）")

    cat = rec["category"]
    if cat not in CATEGORIES:
        errs.append(f"category={cat!r} 不在 {CATEGORIES}")
    cur = rec["currency"]
    if cur not in CURRENCIES:
        errs.append(f"currency={cur!r} 不在 {CURRENCIES}")
    unit = rec["unit"]
    if unit not in UNITS:
        errs.append(f"unit={unit!r} 不在 {UNITS}")

    as_of = str(rec["as_of"])
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
        errs.append(f"as_of={as_of!r} 必須 YYYY-MM-DD")
    else:
        try:
            d = date.fromisoformat(as_of)
            if d > date.today():
                errs.append(f"as_of={as_of} 是未來日期（資料日期不得超過今天）")
        except ValueError:
            errs.append(f"as_of={as_of!r} 不是有效日期")

    val = rec["value"]
    if unit in ("pct", "count", "month", "TWD", "USD", "JPY", "CNY", "EUR"):
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            errs.append(f"unit={unit} 時 value 必須是數字（收到 {type(val).__name__}）")
        else:
            try:
                fval = float(val)      # B2：10**400 會在此拋 OverflowError（不得冒成 traceback）
            except (OverflowError, ValueError):
                errs.append(f"value={val!r} 超出可表示範圍：拒絕入庫")
                fval = None
            if fval is not None and not math.isfinite(fval):
                # B2：NaN 會被 SQLite 存成 NULL、Infinity 會在 round() 爆掉；一律拒絕
                errs.append(f"value 必須是有限數值（收到 {val!r}）")
            elif fval is not None and abs(fval) > MAX_ABS_AMOUNT:
                # B2：1e30 這種量級無上限會讓後續計算全錯，直接拒絕
                errs.append(f"value={val!r} 量級異常（|值| > {MAX_ABS_AMOUNT:,.0f}）：拒絕入庫")
            elif (fval is not None and fval < 0
                  and unit in ("TWD", "USD", "JPY", "CNY", "EUR")
                  and cat in ("asset", "allocation", "liability")):
                # R-2：負債為負會讓淨值虛增（實測 -30,000,000 → 淨值 +31,000,000）
                errs.append(f"{cat} 的金額不得為負（收到 {val}）")
    if cat == "asset" and unit not in ("TWD", "USD", "JPY", "CNY", "EUR"):
        errs.append(f"asset 的 unit 必須是幣別（收到 {unit}）")
    if cat == "liability" and unit not in ("TWD", "USD", "JPY", "CNY", "EUR"):
        errs.append(f"liability 的 unit 必須是幣別（收到 {unit}）")
    # R-1：currency 與 unit 都是幣別時必須一致（舊版接受了 USD 配 TWD）
    money = ("TWD", "USD", "JPY", "CNY", "EUR")
    if cur in money and unit in money and cur != unit:
        errs.append(f"currency={cur} 與 unit={unit} 矛盾：幣別必須一致，拒絕入庫")

    # B3：資料角色與父子關係（不靠命名猜測）
    level = rec.get("level")
    if level is not None:
        if isinstance(level, bool) or not isinstance(level, int) or level not in LEVELS:
            errs.append(f"level={level!r} 必須是 {LEVELS} 之一（0=明細 1=子小計 2=總計）")
    parent_key = rec.get("parent_key")
    if parent_key is not None and not isinstance(parent_key, str):
        errs.append(f"parent_key 必須是字串（收到 {type(parent_key).__name__}）")

    vs = rec.get("verification_status") or "unverified"
    if vs not in VERIFY:
        errs.append(f"verification_status={vs!r} 不在 {VERIFY}")

    if errs:
        raise HubError("；".join(errs))

    out = {
        "snapshot_id": snapshot_id,
        "category": cat,
        "key": str(rec["key"])[:120],
        "value_text": None if isinstance(val, (int, float)) and not isinstance(val, bool) else str(val),
        "value_num": float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None,
        "level": level,
        "parent_key": parent_key,
        "currency": cur,
        "unit": unit,
        "as_of": as_of,
        "updated_at": rec.get("updated_at") or _now(),
        "source": str(rec["source"])[:200],
        "verification_status": vs,
        "schema_version": SCHEMA_VERSION,
        "note": rec.get("note"),
        "raw_json": json.dumps(rec.get("raw"), ensure_ascii=False) if rec.get("raw") is not None else None,
    }
    out["record_id"] = new_record_id({k: v for k, v in out.items() if k != "updated_at"})
    # R-6：schema 由程式實際載入並驗證（不再只是文件）
    schema_errs = validate_against_schema(out)
    if schema_errs:
        raise HubError("；".join(schema_errs))
    return out


class Hub:
    def __init__(self, db_path: str | Path, strict_digest: bool = True):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        # B5：DDL 期間若其他程序同時初始化，SQLite 會回 SQLITE_BUSY。
        # busy_timeout 對部分 DDL 情境不生效，因此再加一層重試（見下方 _run_ddl）。
        self.conn.execute("PRAGMA busy_timeout=30000")
        # B4：每一條連線都必須真的開外鍵，開完立刻驗證（不能只寫在 DDL 裡）
        self.conn.execute("PRAGMA foreign_keys=ON")
        fk = self.conn.execute("PRAGMA foreign_keys").fetchone()[0]
        if not fk:
            raise HubError("PRAGMA foreign_keys 無法啟用：外鍵約束不生效，拒絕開啟")
        # B4：**先探測修復前的真實狀態**，再建 DDL。
        # 舊版先 executescript(DDL) 再檢查 → trigger 已被重建，missing 恆為空，
        # 「開檔驗 trigger、缺一即報」形同裝飾（CIO required）。
        self.pre_integrity = self._probe_integrity()
        self.digest_migration = {"count": 0, "from": {}, "unknown": []}
        # R-2／R-3：欄位遷移 + commit_digest 補算 + DDL 建立必須在**同一個交易**完成。
        # 分開做的話，「欄位已 commit、trigger 還沒建」的中間態會留在磁碟上，
        # 一旦 DDL 失敗就成了半套 schema。
        self._apply_schema()
        self._ensure_seq_unique()
        self.integrity = self._probe_integrity()
        if self.pre_integrity["table_exists"] and not self.pre_integrity["ok"]:
            # 曾遭 DROP TRIGGER 或關閉外鍵：修好了也必須留痕，不得靜默
            self._log_integrity(
                "triggers_repaired",
                f"missing={self.pre_integrity['triggers_missing']} "
                f"fk={self.pre_integrity['foreign_keys']}")
        if not self.integrity["ok"]:
            raise HubError(f"完整性防護不成立，拒絕開啟：{self.integrity}")
        # R-2：防護結構對了不代表資料可信 —— committed 快照的 commit_digest
        # 必須逐張重算相符，否則就是「偽造或移植」。偵測到即留痕並拒絕開檔
        # （fail-closed）；唯讀調查可傳 strict_digest=False，但仍會留痕。
        self.digest_check = self.verify_commit_digests()
        if not self.digest_check["ok"]:
            self._log_integrity(
                "commit_digest_mismatch",
                json.dumps(self.digest_check["mismatches"][:5], ensure_ascii=False))
            if strict_digest:
                raise HubError(
                    "commit_digest 與內容／身分不符（疑似偽造或移植）："
                    f"{[(m['snapshot_id'], (m['stored'] or '')[:12]) for m in self.digest_check['mismatches']]}；"
                    "拒絕以「已驗證」身分開啟（調查用可傳 strict_digest=False）")

    def close(self) -> None:
        self.conn.close()

    # ── 結構遷移（既有 DB 補欄位，不改既有資料）────────────
    def _migrate_columns(self, in_tx: bool = False) -> None:
        """補齊欄位（冪等）。**必須在 `_run_ddl()` 之前**執行。

        為何時序不能顛倒：新版 trigger 條件引用 `NEW.commit_digest`，舊 DB 的
        snapshots 沒有該欄位時 `CREATE TRIGGER` 直接失敗（no such column），
        Hub() 連開檔都做不到。

        一致性：所有 ALTER 包在同一個交易，任何一步失敗即整批回滾，
        不會留下「欄位有了但 trigger 沒建」的半套 schema。
        """
        tables = {r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if not tables & {"snapshots", "records"}:
            return                              # 全新 DB：DDL 直接建出完整 schema
        own_tx = (not in_tx) and (not self.conn.in_transaction)
        try:
            if own_tx:
                self.conn.execute("BEGIN IMMEDIATE")
            if "snapshots" in tables:
                cols = {r[1] for r in self.conn.execute("PRAGMA table_info(snapshots)")}
                if "seq" not in cols:               # B5：可靠排序鍵
                    self.conn.execute("ALTER TABLE snapshots ADD COLUMN seq INTEGER")
                if "commit_digest" not in cols:     # R-2：提交內容摘要
                    self.conn.execute("ALTER TABLE snapshots ADD COLUMN commit_digest TEXT")
                self.conn.execute("UPDATE snapshots SET seq = rowid WHERE seq IS NULL")
            if "records" in tables:
                cols = {r[1] for r in self.conn.execute("PRAGMA table_info(records)")}
                if "level" not in cols:             # B3：資料角色
                    self.conn.execute("ALTER TABLE records ADD COLUMN level INTEGER")
                if "parent_key" not in cols:        # B3：父子關係
                    self.conn.execute("ALTER TABLE records ADD COLUMN parent_key TEXT")
            if own_tx:
                self.conn.commit()
        except Exception:
            if own_tx:
                self.conn.rollback()
            raise

    def _digest_need(self) -> list[dict]:
        """列出「commit_digest 需要升級／補算」的 committed 快照，並分類來源。

        分類是信任鏈的核心：
          null          → 從未算過（舊版無此欄），補算並留痕
          records-only  → 等於舊公式（cd1）輸出，可驗證是舊版算的 → 升級成 cd2
          unknown       → 既不是 cd2 也不是 cd1 的輸出 → **疑似偽造／移植，拒絕**
        """
        try:
            rows = self.conn.execute(
                "SELECT snapshot_id, commit_digest FROM snapshots "
                "WHERE status='committed' ORDER BY seq").fetchall()
        except sqlite3.OperationalError:
            return []                            # 表不存在（全新 DB）
        need: list[dict] = []
        for r in rows:
            sid, cur = r["snapshot_id"], r["commit_digest"]
            if cur is None:
                need.append({"snapshot_id": sid, "from": "null"})
            elif cur == self.commit_digest(sid):
                continue                          # 已是 cd2 且內容相符
            elif cur == self.commit_records_digest(sid):
                need.append({"snapshot_id": sid, "from": "records-only(cd1)"})
            else:
                need.append({"snapshot_id": sid, "from": "unknown", "value": cur})
        return need

    def _apply_digest_migration(self, need: list[dict]) -> dict:
        """把 cd1/未算的 commit_digest 升級成 cd2（冪等）。

        必須在 DDL 重建防護之前執行：`trg_snap_no_edit_v2` 禁止改寫 committed 的
        commit_digest，所以先在同一交易內拆掉兩道閘門 → 改值 → 由後續 DDL 重建。
        整個過程在同一個 BEGIN IMMEDIATE 內，其他連線看不到中間態。
        """
        if not need:
            return {"count": 0, "from": {}, "unknown": []}
        # 無法解釋的摘要「不改寫」：把可疑值洗成合法值等於替竄改背書。
        # 這裡只跳過並回報，由 __init__ 的 verify_commit_digests() 判定並 fail-closed。
        unknown = [x["snapshot_id"] for x in need if x["from"] == "unknown"]
        upgradable = [x for x in need if x["from"] != "unknown"]
        if not upgradable:
            return {"count": 0, "from": {}, "unknown": unknown}
        for t in ("trg_snap_no_edit_v2", "trg_snap_commit_digest",
                  "trg_snap_commit_digest_v2"):
            self.conn.execute(f"DROP TRIGGER IF EXISTS {t}")
        kinds: dict[str, int] = {}
        for x in upgradable:
            self.conn.execute(
                "UPDATE snapshots SET commit_digest=? WHERE snapshot_id=?",
                (self.commit_digest(x["snapshot_id"]), x["snapshot_id"]))
            kinds[x["from"]] = kinds.get(x["from"], 0) + 1
        return {"count": len(upgradable), "from": kinds, "unknown": unknown}

    def _apply_schema(self, attempts: int = 8) -> None:
        """在**單一交易**內完成「欄位遷移 → commit_digest 補算 → DDL 建立」。

        原子性：任何一步失敗即整批回滾，磁碟上不會出現半套 schema
        （例如「有 commit_digest 欄位但沒有 trg_snap_no_edit_v2」）。

        併發：多程序同時初始化同一個 DB 會撞 SQLITE_BUSY 或 already exists，
        只對這兩類競態退避重試；語法錯、權限不足照樣往上拋，不吞錯。
        """
        stmts = _split_statements(DDL)
        last: Exception | None = None
        for i in range(attempts):
            try:
                # 併發：`PRAGMA journal_mode=WAL` 不適用 busy handler，其他程序持有鎖時
                # 會立刻回 SQLITE_BUSY（不是等 30 秒）。因此放到重試圈內，與 DDL 同批退避。
                self.conn.execute("PRAGMA journal_mode=WAL")   # 必須在交易之外
                self.conn.execute("BEGIN IMMEDIATE")
                self._migrate_columns(in_tx=True)
                migrated = self._apply_digest_migration(self._digest_need())
                for s in stmts:
                    self.conn.execute(s)
                self.digest_migration = migrated
                if migrated["count"]:
                    # 升級 commit_digest 會動到 committed 快照，必須留痕（不得靜默）
                    self.conn.execute(
                        "INSERT INTO integrity_events(at, kind, detail) VALUES (?,?,?)",
                        (_now(), "commit_digest_migrated",
                         json.dumps({"to": COMMIT_DIGEST_FORMAT,
                                     "count": migrated["count"],
                                     "from": migrated["from"]},
                                    ensure_ascii=False)))
                if migrated.get("unknown"):
                    self.conn.execute(
                        "INSERT INTO integrity_events(at, kind, detail) VALUES (?,?,?)",
                        (_now(), "commit_digest_unexplained",
                         json.dumps({"snapshots": migrated["unknown"][:20],
                                     "count": len(migrated["unknown"])},
                                    ensure_ascii=False)))
                self.conn.commit()
                return
            except sqlite3.OperationalError as e:
                self.conn.rollback()
                msg = str(e).lower()
                if not any(k in msg for k in ("locked", "busy", "already exists")):
                    raise
                last = e
                time.sleep(0.05 * (2 ** i))
            except Exception:
                self.conn.rollback()
                raise
        raise HubError(f"DDL 無法完成（{last}）：其他程序可能同時初始化資料庫，已重試 {attempts} 次")

    def _probe_integrity(self) -> dict:
        """探測目前 DB 的真實防護狀態（不修復、不建立任何東西）。

        B4：必須能在 DDL 之前呼叫，才測得到「原本缺什麼」。
        """
        tables = {r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        have = {r[0] for r in self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'")}
        missing = [x for x in REQUIRED_TRIGGERS if x not in have]
        fk = bool(self.conn.execute("PRAGMA foreign_keys").fetchone()[0])
        return {"table_exists": "snapshots" in tables,
                "foreign_keys": fk,
                "triggers_present": sorted(have & set(REQUIRED_TRIGGERS)),
                "triggers_missing": missing,
                "triggers_count": len(have & set(REQUIRED_TRIGGERS)),
                "ok": fk and not missing}

    def verify_integrity(self) -> dict:
        """向後相容的別名：等同探測目前狀態。"""
        return self._probe_integrity()

    def _log_integrity(self, kind: str, detail: str) -> None:
        """把完整性異常寫進事件帳。寫不進去就 raise（治理紀錄不得靜默丟失）。"""
        self.conn.execute(
            "INSERT INTO integrity_events(at, kind, detail) VALUES (?,?,?)",
            (_now(), kind, str(detail)[:500]))
        self.conn.commit()

    def _ensure_seq_unique(self) -> None:
        """B5：seq 必須唯一。有重複就拒絕開啟（不得自動改號掩蓋問題）。"""
        dup = self.conn.execute(
            "SELECT seq, COUNT(*) c FROM snapshots WHERE seq IS NOT NULL"
            " GROUP BY seq HAVING c > 1").fetchall()
        if dup:
            self._log_integrity("seq_duplicate", str([tuple(r) for r in dup]))
            raise HubError(f"快照 seq 有重複 {[tuple(r) for r in dup]}："
                           "排序鍵不唯一，拒絕開啟（不自動改號）")
        # 併發：多程序同時開檔時，建索引與 commit 會撞 SQLITE_BUSY（R-3 驗收項）。
        # 只對 locked/busy 退避重試，其他錯誤照樣往上拋（不吞錯）。
        for i in range(8):
            try:
                self.conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ux_snapshots_seq ON snapshots(seq)")
                self.conn.commit()
                return
            except sqlite3.OperationalError as e:
                msg = str(e).lower()
                if not any(k in msg for k in ("locked", "busy")):
                    raise
                if self.conn.in_transaction:
                    self.conn.rollback()
                time.sleep(0.05 * (2 ** i))
        raise HubError("建立 seq 唯一索引失敗：資料庫持續被鎖定（多程序同時開檔）")

    # ── 快照 ────────────────────────────────────────────────
    def create_snapshot(self, as_of: str, source: str, note: str = "",
                        parent_snapshot_id: str | None = None) -> str:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of or ""):
            raise HubError(f"as_of={as_of!r} 必須 YYYY-MM-DD")
        try:
            date.fromisoformat(as_of)       # R-4：regex 會放過 2026-99-99
        except ValueError:
            raise HubError(f"as_of={as_of!r} 不是有效日期") from None
        # R-1：未指定父快照時，預設接在目前 latest_committed 之後（維持單線歷史）
        if parent_snapshot_id is None:
            _latest = self.latest_committed()
            parent_snapshot_id = _latest["snapshot_id"] if _latest else None
        if parent_snapshot_id is not None:
            # R-4：父快照必須真實存在，不得寫入孤兒父節點
            self.get_snapshot(parent_snapshot_id)
        sid = new_snapshot_id()
        # B5：seq 必須**原子**分配且唯一。單靠 MAX(seq)+1 在並發下會撞號
        #（實測 3 程序 120 筆出現重複 seq），改以 BEGIN IMMEDIATE 取得寫鎖，
        #  UNIQUE 索引 ux_snapshots_seq 為最後一道防線。
        own_tx = not self.conn.in_transaction
        seq = None
        try:
            if own_tx:
                self.conn.execute("BEGIN IMMEDIATE")
            seq = self.conn.execute(
                "SELECT COALESCE(MAX(seq),0)+1 FROM snapshots").fetchone()[0]
            self.conn.execute(
                "INSERT INTO snapshots(snapshot_id, as_of, created_at, status, parent_snapshot_id, note, source, seq)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (sid, as_of, _now(), "draft", parent_snapshot_id, note, source, seq))
            if own_tx:
                self.conn.commit()
        except sqlite3.IntegrityError as e:
            if own_tx:
                self.conn.rollback()
            raise HubError(f"快照序號衝突（seq={seq}）：{e}；請重試") from e
        return sid

    def get_snapshot(self, snapshot_id: str) -> dict:
        r = self.conn.execute("SELECT * FROM snapshots WHERE snapshot_id=?", (snapshot_id,)).fetchone()
        if not r:
            raise HubError(f"找不到快照 {snapshot_id}")
        return dict(r)

    def list_snapshots(self, status: str | None = None) -> list[dict]:
        q = "SELECT * FROM snapshots"
        args: tuple = ()
        if status:
            q += " WHERE status=?"
            args = (status,)
        # B5：以 seq 排序（單調遞增），不靠秒級 created_at
        q += " ORDER BY seq DESC, created_at DESC"
        return [dict(r) for r in self.conn.execute(q, args)]

    def latest_committed(self) -> dict | None:
        """最新 committed 快照。B5：以 seq 判定，同秒建立也不會有歧義。"""
        r = self.conn.execute(
            "SELECT * FROM snapshots WHERE status='committed' ORDER BY seq DESC LIMIT 1").fetchone()
        return dict(r) if r else None

    def commit_records_digest(self, snapshot_id: str) -> str:
        """單一快照的內容摘要（R-2）。commit 時寫入 commit_digest，
        之後任何人比對都能發現「快照被換掉內容卻沿用舊身分」。"""
        rows = self.conn.execute(
            "SELECT category, key, value_num, value_text, currency, unit, as_of,"
            "       level, parent_key FROM records WHERE snapshot_id=? ORDER BY key",
            (snapshot_id,)).fetchall()
        payload = [[r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8]] for r in rows]
        canon = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(canon).hexdigest()

    def commit_digest_payload(self, snapshot_id: str) -> dict:
        """commit_digest 的完整計算內容（可外部重算核對）。

        與 data_digest 的關係：
          records_digest（= 舊 cd1）只摘要這一張快照的 records 內容，
          因而可以被「移植」到別的快照上而不被發現；
          commit_digest（cd2）再綁定 snapshot_id／seq／parent／as_of／created_at／
          筆數，於是「換一張快照用同一個 digest」必然不符，
          也能發現「內容沒動但身分欄位被改」。
        """
        s = self.get_snapshot(snapshot_id)
        n = self.conn.execute("SELECT COUNT(*) c FROM records WHERE snapshot_id=?",
                              (snapshot_id,)).fetchone()["c"]
        return {
            "format": COMMIT_DIGEST_FORMAT,
            "snapshot_id": s["snapshot_id"],
            "as_of": s["as_of"],
            "created_at": s["created_at"],
            "seq": s["seq"],
            "parent_snapshot_id": s["parent_snapshot_id"],
            "record_count": n,
            "records_digest": self.commit_records_digest(snapshot_id),
        }

    def commit_digest(self, snapshot_id: str) -> str:
        canon = json.dumps(self.commit_digest_payload(snapshot_id),
                           ensure_ascii=False, sort_keys=True,
                           separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(canon).hexdigest()

    def verify_commit_digests(self) -> dict:
        """逐一重算 committed 快照的 commit_digest 並比對（偵測偽造／移植）。

        SQLite 的 trigger 只能檢查格式（64 hex），無法重算 sha256；
        「值是否真的等於身分＋內容」只能在程式層驗，這是 R-2 的第二道。
        """
        rows = self.conn.execute(
            "SELECT snapshot_id, commit_digest FROM snapshots "
            "WHERE status='committed' ORDER BY seq").fetchall()
        bad = []
        for r in rows:
            exp = self.commit_digest(r["snapshot_id"])
            if r["commit_digest"] != exp:
                bad.append({"snapshot_id": r["snapshot_id"],
                            "stored": r["commit_digest"], "expected": exp})
        return {"ok": not bad, "checked": len(rows), "mismatches": bad,
                "format": COMMIT_DIGEST_FORMAT}

    def commit_snapshot(self, snapshot_id: str, allow_branch: bool = False) -> int:
        """R-1：parent 檢查與 commit 必須在同一個寫鎖交易內完成。

        舊版把「讀 latest → 比對 parent → UPDATE status」分成三個獨立動作，
        兩個程序可同時通過比對，各自提交同一 parent 的快照 → 歷史分叉。
        現在整段包在 `BEGIN IMMEDIATE`：取得寫鎖後 latest 不可能再被推進，
        落敗者拿到鎖時只會看到「已被超越」，依既有規則（重建／allow_branch）處理。

        交易邊界：僅在呼叫端沒有進行中交易時自行開／關；已在他人交易內時
        沿用外層交易（不重複 BEGIN、不自行 COMMIT）。重試只在「自己開的交易」
        且錯誤為 locked/busy 時進行，避免把已成功的提交再做一次（UPDATE 另有
        `status='draft'` 條件，重試也無法二次提交）。
        """
        own_tx = not self.conn.in_transaction
        tries = 12 if own_tx else 1
        last_err: Exception | None = None
        for i in range(tries):
            try:
                return self._commit_snapshot_atomic(snapshot_id, allow_branch, own_tx)
            except sqlite3.OperationalError as e:
                msg = str(e).lower()
                busy = ("locked" in msg) or ("busy" in msg)
                if (not own_tx) or (not busy):
                    raise
                last_err = e
                if self.conn.in_transaction:
                    self.conn.rollback()
                time.sleep(0.02 * (2 ** i))        # 指數退避，總額 < 2s（busy_timeout 另擋 30s）
        raise HubError(f"提交失敗：資料庫持續被鎖定，重試 {tries} 次仍無法取得寫鎖（{last_err}）")

    def _commit_snapshot_atomic(self, snapshot_id: str, allow_branch: bool,
                                own_tx: bool) -> int:
        try:
            if own_tx:
                self.conn.execute("BEGIN IMMEDIATE")
            # 鎖內重讀狀態：避免用進入鎖之前（可能已被別人提交）的過期結果
            s = self.get_snapshot(snapshot_id)
            if s["status"] == "committed":
                raise HubError(f"快照 {snapshot_id} 已是 committed（不可重複提交）")
            if s["status"] == "abandoned":
                raise HubError(f"快照 {snapshot_id} 已放棄，不可提交")
            n = self.conn.execute("SELECT COUNT(*) c FROM records WHERE snapshot_id=?",
                                  (snapshot_id,)).fetchone()["c"]
            if n == 0:
                raise HubError("空快照不得提交（避免產生無資料版本）")
            # R-1：parent 必須等於目前 latest_committed（同一寫鎖交易內判定）
            latest = self.latest_committed()
            latest_id = latest["snapshot_id"] if latest else None
            if not allow_branch and s["parent_snapshot_id"] != latest_id:
                raise HubError(
                    f"分支提交被拒：本快照 parent={s['parent_snapshot_id']!r}，"
                    f"目前 latest_committed={latest_id!r}；"
                    "請以最新版本為基準重建（確需分支請明確傳 allow_branch=True）")
            digest = self.commit_digest(snapshot_id)
            cur = self.conn.execute(
                "UPDATE snapshots SET status='committed', commit_digest=? "
                "WHERE snapshot_id=? AND status='draft'", (digest, snapshot_id))
            if cur.rowcount != 1:
                raise HubError(f"提交失敗：{snapshot_id} 狀態已被其他程序改變")
            if own_tx:
                self.conn.commit()
            return n
        except Exception:
            if own_tx and self.conn.in_transaction:
                self.conn.rollback()
            raise

    def abandon_snapshot(self, snapshot_id: str) -> None:
        s = self.get_snapshot(snapshot_id)
        if s["status"] == "committed":
            raise HubError("committed 快照不得放棄（請改以新快照回復）")
        self.conn.execute("UPDATE snapshots SET status='abandoned' WHERE snapshot_id=?", (snapshot_id,))
        self.conn.commit()

    # ── 紀錄 ────────────────────────────────────────────────
    def add_record(self, snapshot_id: str, rec: dict) -> str:
        s = self.get_snapshot(snapshot_id)
        if s["status"] != "draft":
            raise HubError(f"快照狀態為 {s['status']}，不可寫入（只有 draft 可寫）")
        row = validate_record(rec, snapshot_id)
        # B3：parent_key 必須存在（單筆寫入路徑；key 已含 category 前綴）
        p = row.get("parent_key")
        if p:
            exists = self.conn.execute(
                "SELECT 1 FROM records WHERE snapshot_id=? AND key=?",
                (snapshot_id, p)).fetchone()
            if not exists:
                raise HubError(f"{row['key']} 的 parent_key={p} 不存在於本快照："
                               "父子關係不完整，拒絕寫入")
        try:
            self.conn.execute(
                "INSERT INTO records(record_id, snapshot_id, category, key, value_text, value_num,"
                " currency, unit, as_of, updated_at, source, verification_status, schema_version,"
                " note, raw_json, level, parent_key)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (row["record_id"], row["snapshot_id"], row["category"], row["key"], row["value_text"],
                 row["value_num"], row["currency"], row["unit"], row["as_of"], row["updated_at"],
                 row["source"], row["verification_status"], row["schema_version"], row["note"],
                 row["raw_json"], row["level"], row["parent_key"]))
        except sqlite3.IntegrityError as e:
            raise HubError(f"同快照內 {row['category']}.{row['key']} 重複（{e}）") from e
        self.conn.commit()
        return row["record_id"]

    def add_records(self, snapshot_id: str, recs: list[dict]) -> list[str]:
        """整批寫入。R-11：單一交易，任何一筆失敗即全部回滾（不靠事後 DELETE 回收）。"""
        s = self.get_snapshot(snapshot_id)
        if s["status"] != "draft":
            raise HubError(f"快照狀態為 {s['status']}，不可寫入（只有 draft 可寫）")
        rows = [validate_record(r, snapshot_id) for r in recs]   # 先全部驗證，再全部寫
        # B3：parent_key 必須指向同批或本快照既有紀錄（舊版只驗型別，孤兒父節點照收）
        # 注意：record 的 key 本身已含 category 前綴（如 asset.cash.total），
        # 不可再串一次 category，否則 parent_key 永遠比對不到。
        batch_keys = {x["key"] for x in rows}
        existing = {r[0] for r in self.conn.execute(
            "SELECT key FROM records WHERE snapshot_id=?", (snapshot_id,))}
        for x in rows:
            p = x.get("parent_key")
            if p and p not in batch_keys and p not in existing:
                raise HubError(f"{x['key']} 的 parent_key={p} 不存在於本快照："
                               "父子關係不完整，整批拒絕")
        ids: list[str] = []
        try:
            self.conn.execute("BEGIN")
            for row in rows:
                self.conn.execute(
                    "INSERT INTO records(record_id, snapshot_id, category, key, value_text, value_num,"
                    " currency, unit, as_of, updated_at, source, verification_status, schema_version,"
                    " note, raw_json, level, parent_key)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (row["record_id"], row["snapshot_id"], row["category"], row["key"],
                     row["value_text"], row["value_num"], row["currency"], row["unit"], row["as_of"],
                     row["updated_at"], row["source"], row["verification_status"],
                     row["schema_version"], row["note"], row["raw_json"],
                     row["level"], row["parent_key"]))
                ids.append(row["record_id"])
            self.conn.commit()
        except sqlite3.IntegrityError as e:
            self.conn.rollback()
            raise HubError(f"整批匯入失敗（未寫入任何一筆）：{e}") from e
        except Exception:
            self.conn.rollback()
            raise
        return ids

    def load_records(self, snapshot_id: str, category: str | None = None) -> list[dict]:
        q = "SELECT * FROM records WHERE snapshot_id=?"
        args: tuple = (snapshot_id,)
        if category:
            q += " AND category=?"
            args = (snapshot_id, category)
        q += " ORDER BY category, key"
        out = []
        for r in self.conn.execute(q, args):
            d = dict(r)
            d["value"] = d["value_num"] if d["value_num"] is not None else d["value_text"]
            out.append(d)
        return out

    def value(self, snapshot_id: str, category: str, key: str, default: Any = None) -> Any:
        r = self.conn.execute(
            "SELECT value_num, value_text FROM records WHERE snapshot_id=? AND category=? AND key=?",
            (snapshot_id, category, key)).fetchone()
        if not r:
            return default
        return r["value_num"] if r["value_num"] is not None else r["value_text"]

    # ── 回復 ────────────────────────────────────────────────
    def rollback_to(self, snapshot_id: str, note: str = "") -> str:
        """回到某個已 committed 快照：以它為父建立**新** draft 並複製全部紀錄。

        不刪除、不改寫任何既有資料 —— 歷史永遠保留，時間軸只向前。

        B8：本函式只產生 **draft**，尚未生效。metrics 仍讀最新 committed，
        必須再呼叫 commit_snapshot() 才會改變任何對外數字。呼叫端不得回報「已回復」。
        """
        src = self.get_snapshot(snapshot_id)
        if src["status"] != "committed":
            raise HubError("只能回覆到 committed 快照")
        # R-1：回復也是一次「往前」的提交 —— 以目前 head 為父，內容複製自舊快照。
        # 若以舊快照為父，等於在歷史上分叉（R-1 禁止的分支），之後也無法直接 commit。
        head = self.latest_committed()
        parent = head["snapshot_id"] if head else snapshot_id
        new_id = self.create_snapshot(src["as_of"], source=f"rollback_to:{snapshot_id}",
                                      note=note or f"回復至 {snapshot_id}",
                                      parent_snapshot_id=parent)
        recs = self.load_records(snapshot_id)
        for r in recs:
            self.conn.execute(
                "INSERT INTO records(record_id, snapshot_id, category, key, value_text, value_num,"
                " currency, unit, as_of, updated_at, source, verification_status, schema_version,"
                " note, raw_json, level, parent_key)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (new_record_id({"s": new_id, "c": r["category"], "k": r["key"]}),
                 new_id, r["category"], r["key"], r["value_text"], r["value_num"], r["currency"],
                 r["unit"], r["as_of"], _now(), r["source"], r["verification_status"],
                 r["schema_version"], r["note"], r["raw_json"],
                 r.get("level"), r.get("parent_key")))
        self.conn.commit()
        return new_id

    # ── 追溯 ────────────────────────────────────────────────
    def trace(self, snapshot_id: str, category: str, key: str) -> dict:
        """回傳某個數字的完整來源（值、日期、更新時間、來源標記、原始輸入）。"""
        r = self.conn.execute(
            "SELECT * FROM records WHERE snapshot_id=? AND category=? AND key=?",
            (snapshot_id, category, key)).fetchone()
        if not r:
            raise HubError(f"{category}.{key} 不存在於 {snapshot_id}")
        d = dict(r)
        d["raw"] = json.loads(d["raw_json"]) if d["raw_json"] else None
        d["snapshot"] = self.get_snapshot(snapshot_id)
        return d
