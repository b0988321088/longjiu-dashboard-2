#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重建測試 fixture（去識別化）。

為什麼需要這支：
原本測試以 `data/hub.db` 為基準，而那份檔案是 2026-12-01 的真實穿透快照；
本專案的遠端儲存庫是公開的（Pages 來源），真實財務資料不得進入公開儲存庫。
因此測試基準改成本檔生成的合成 fixture —— 與原檔「同構」：
  * 同一個 legacy schema（有 seq、無 commit_digest → 舊 DB 遷移路徑照樣被測到）
  * 同樣 20 個 key、level=2、currency=TWD、parent_key=NULL
  * 數值全部人造，但保留原檔的算術關係（見下）
  * source 改為 fixture:synthetic（不含真實來源鍵）

用法：python tests/fixtures/build_fixture.py
產出：tests/fixtures/hub_sample.db
"""
from __future__ import annotations

import hashlib
import sqlite3
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "hub_sample.db"
AS_OF = "2026-01-15"            # 人造資料日，不得使用真實真值日
CREATED = "2026-01-15T09:00:00+08:00"
SNAPSHOT_ID = "snap-fixture-0001"
SOURCE = "fixture:synthetic"

# 合成數值：全部人造整數，但保留原檔關係 ——
#   ① us_stock = us_stock_tech + us_stock_nontech
#   ② penetration_denominator = 各互斥桶之和
#   ③ allocation.bucket.cash_penetrated == asset.cash.total
CASH = 1_500_000
DEBT = 4_200_000
DEFENSIVE = 3_100_000
GOLD = 250_000
TW_STOCK = 2_400_000
US_TECH = 2_600_000
US_NONTECH = 3_900_000
US_STOCK = US_TECH + US_NONTECH                        # 6,500,000
DENOM = CASH + DEBT + DEFENSIVE + GOLD + TW_STOCK + US_STOCK    # 17,950,000

RECORDS: list[tuple[str, str, float]] = [
    ("allocation", "allocation.bucket.bond_penetrated", DEBT),
    ("allocation", "allocation.bucket.cash_penetrated", CASH),
    ("allocation", "allocation.bucket.defensive_penetrated", DEFENSIVE),
    ("allocation", "allocation.bucket.gold_penetrated", GOLD),
    ("allocation", "allocation.bucket.tw_stock_penetrated", TW_STOCK),
    ("allocation", "allocation.bucket.us_stock_nontech_penetrated", US_NONTECH),
    ("allocation", "allocation.bucket.us_stock_penetrated", US_STOCK),
    ("allocation", "allocation.bucket.us_stock_tech_penetrated", US_TECH),
    ("allocation", "allocation.penetration_denominator", DENOM),
    ("asset", "asset.cash.restricted_debt_reserve", 600_000),
    ("asset", "asset.cash.total", CASH),
    ("asset", "asset.fund.total", 8_000_000),
    ("asset", "asset.insurance.total", 5_000_000),
    ("asset", "asset.realestate.total", 20_000_000),
    ("asset", "asset.tw_stock.total", 1_900_000),
    ("cashflow", "cashflow.expense.monthly_expense", 120_000),
    ("cashflow", "cashflow.income.monthly_income", 180_000),
    ("liability", "liability.pledge.loan", DEBT),
    ("liability", "liability.total", 18_000_000),
    ("risk_policy", "risk_policy.cash_floor", 500_000),
]

# 與原檔同構的 legacy schema：有 seq、無 commit_digest、無 trigger
DDL = """
CREATE TABLE snapshots (
    snapshot_id        TEXT PRIMARY KEY,
    as_of              TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    status             TEXT NOT NULL CHECK (status IN ('draft','committed','abandoned')),
    parent_snapshot_id TEXT,
    note               TEXT,
    source             TEXT
, seq INTEGER);
CREATE TABLE records (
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
    raw_json            TEXT, level INTEGER, parent_key TEXT,
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
);
CREATE UNIQUE INDEX ux_rec ON records(snapshot_id, category, key);
CREATE INDEX ix_rec_cat ON records(snapshot_id, category);
CREATE TABLE integrity_events (
    event_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    at        TEXT NOT NULL,
    kind      TEXT NOT NULL,
    detail    TEXT
);
CREATE UNIQUE INDEX ux_snapshots_seq ON snapshots(seq);
"""


def build() -> Path:
    if OUT.exists():
        OUT.unlink()
    c = sqlite3.connect(str(OUT))
    c.execute("PRAGMA journal_mode=WAL")        # 與原檔一致（A5 測 WAL 分歧時需要）
    c.executescript(DDL)
    c.execute("INSERT INTO snapshots(snapshot_id, as_of, created_at, status,"
              " parent_snapshot_id, note, source, seq) VALUES (?,?,?,'committed',"
              "NULL,'synthetic fixture（去識別化）',?,1)",
              (SNAPSHOT_ID, AS_OF, CREATED, SOURCE))
    for i, (cat, key, val) in enumerate(RECORDS):
        c.execute("INSERT INTO records(record_id, snapshot_id, category, key, value_text,"
                  " value_num, currency, unit, as_of, updated_at, source,"
                  " verification_status, schema_version, note, raw_json, level, parent_key)"
                  " VALUES (?,?,?,?,?,?,'TWD','TWD',?,?,?,'confirmed','hub-v1',?,?,2,NULL)",
                  (f"rec-fixture-{i:02d}", SNAPSHOT_ID, cat, key, str(val), float(val),
                   AS_OF, CREATED, SOURCE, "synthetic", '{"origin": "fixture"}'))
    c.commit()
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.close()
    for suffix in ("-wal", "-shm"):          # 只留主檔，避免 WAL 殘檔被誤納入版控
        stray = OUT.with_name(OUT.name + suffix)
        if stray.exists():
            stray.unlink()
    return OUT


def main() -> int:
    p = build()
    digest = hashlib.sha256(p.read_bytes()).hexdigest()
    c = sqlite3.connect(str(p))
    n = c.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    st, as_of = c.execute("SELECT status, as_of FROM snapshots").fetchone()
    lv = c.execute("SELECT COUNT(*) FROM records WHERE level IS NULL").fetchone()[0]
    c.close()
    print(f"✅ fixture 已生成：{p}")
    print(f"   sha256={digest[:32]}…  bytes={p.stat().st_size}  紀錄={n}  status={st}  as_of={as_of}  level NULL={lv}")
    print(f"   關係：us_stock {US_STOCK:,} = tech {US_TECH:,} + nontech {US_NONTECH:,}；"
          f"denominator {DENOM:,} = 互斥桶之和；cash_penetrated = asset.cash.total = {CASH:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
