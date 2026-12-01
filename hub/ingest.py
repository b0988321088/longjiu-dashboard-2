#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ingest.py — 資料更新入口：手動輸入 / CSV / Excel，先預覽再寫入

流程（不得跳步）
--------------
讀表 → 欄位與幣別驗證 → 與上一個 committed 快照比對（預覽新增／修改／刪除／異常）
→ 使用者確認 → 寫入 **draft** 快照 → 提交（committed，之後不可改）。

任何一筆驗證失敗都不會部分寫入：驗證全過才寫，寫入過程失敗則整批 rollback。
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from hub import CATEGORIES, CURRENCIES, UNITS, HubError, validate_record

REQUIRED_COLS = ("category", "key", "value", "as_of", "source")

# R-6：preview 專用的臨時 snapshot_id。必須符合正式 schema 的 pattern
# ^snap-[0-9]{8}T[0-9]{6}-[0-9a-f]{4}$，但刻意選用不可能出現的 00000000 日期，
# 讓人一眼看出「這不是真快照」。它不會被寫入 snapshots 表。
PROVISIONAL_SNAPSHOT_ID = "snap-00000000T000000-0000"
OPTIONAL_COLS = ("currency", "unit", "verification_status", "note")

# ── 讀表 ────────────────────────────────────────────────────
def _norm_header(h: str) -> str:
    h = (h or "").strip().lower()
    alias = {"類別": "category", "資產類別": "category", "鍵": "key", "項目": "key",
             "金額": "value", "數值": "value", "資料日期": "as_of", "日期": "as_of",
             "來源": "source", "幣別": "currency", "單位": "unit", "備註": "note",
             "狀態": "verification_status"}
    return alias.get(h, h)


XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def read_xlsx(path: str | Path) -> list[dict]:
    """最小 xlsx 解析（stdlib）。只讀第一個工作表，支援 sharedStrings 與 inlineStr。"""
    rows: list[list[str]] = []
    with zipfile.ZipFile(path) as z:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.findall(f"{XLSX_NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{XLSX_NS}t")))
        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in z.namelist():
            cands = [n for n in z.namelist() if n.startswith("xl/worksheets/sheet")]
            if not cands:
                raise HubError("xlsx 內找不到工作表")
            sheet_name = sorted(cands)[0]
        root = ET.fromstring(z.read(sheet_name))
        for row in root.iter(f"{XLSX_NS}row"):
            cells: dict[int, str] = {}
            for c in row.findall(f"{XLSX_NS}c"):
                ref = c.get("r") or ""
                col = 0
                for ch in re.match(r"([A-Z]+)", ref).group(1):
                    col = col * 26 + (ord(ch) - 64)
                t = c.get("t")
                if t == "s":
                    v = c.find(f"{XLSX_NS}v")
                    val = shared[int(v.text)] if v is not None and v.text else ""
                elif t == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(f"{XLSX_NS}t"))
                else:
                    v = c.find(f"{XLSX_NS}v")
                    val = v.text if v is not None and v.text else ""
                cells[col] = val
            if cells:
                rows.append([cells.get(i, "") for i in range(1, max(cells) + 1)])
    if not rows:
        return []
    head = [_norm_header(h) for h in rows[0]]
    out = []
    for r in rows[1:]:
        if not any(x.strip() for x in r):
            continue
        out.append({head[i]: (r[i] if i < len(r) else "") for i in range(len(head))})
    return out


def read_csv(path: str | Path) -> list[dict]:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "cp950", "big5"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise HubError("CSV 編碼無法辨識（試過 utf-8/cp950/big5）")
    # B7：整批嚴格解析。重複表頭會讓後欄靜默覆蓋前欄（實測 1 被改成 999），
    # 多餘欄位（Excel 尾端逗號）會 IndexError 崩潰 —— 兩者都必須明確拒絕。
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        raise HubError("CSV 是空檔案")
    raw_head = [h.strip() for h in rows[0]]
    if not any(raw_head):
        raise HubError("CSV 沒有表頭")
    head = [_norm_header(h) for h in raw_head]
    dups = sorted({h for h in head if head.count(h) > 1 and h})
    if dups:
        raise HubError(f"CSV 表頭重複：{dups}（重複欄位會靜默覆蓋前欄，整批拒絕）")
    ncol = len(head)
    out = []
    for lineno, cells in enumerate(rows[1:], start=2):
        if not any((c or "").strip() for c in cells):
            continue                                    # 全空列：跳過（不是錯誤）
        if len(cells) > ncol:
            raise HubError(f"第 {lineno} 列有 {len(cells)} 欄，表頭只有 {ncol} 欄"
                           f"（多餘欄位或尾端逗號），整批拒絕")
        if len(cells) < ncol:
            # B7：欄位不足必須整批拒絕。舊版補空後由下游才擋，等於「假裝完整」
            raise HubError(f"第 {lineno} 列只有 {len(cells)} 欄，表頭有 {ncol} 欄"
                           f"（欄位不足），整批拒絕（不得補空）")
        out.append({head[i]: cells[i] for i in range(ncol)})
    return out


def read_table(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        raise HubError(f"檔案不存在：{p}")
    ext = p.suffix.lower()
    if ext in (".csv", ".txt"):
        return read_csv(p)
    if ext in (".xlsx", ".xlsm"):
        return read_xlsx(p)
    raise HubError(f"不支援的格式 {ext}（支援 .csv／.xlsx）")


# ── 驗證與正規化 ─────────────────────────────────────────────
def _to_num(v: Any) -> Any:
    if isinstance(v, (int, float)):
        return v
    s = str(v).replace(",", "").replace("$", "").strip()
    if not s:
        return None
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return str(v)


def normalize_rows(rows: list[dict],
                   snapshot_id: str = PROVISIONAL_SNAPSHOT_ID) -> tuple[list[dict], list[dict]]:
    """回傳 (可寫入的 records, 錯誤清單)。任一錯誤都不寫入。

    R-6：preview 階段必須使用**符合正式 schema 格式**的臨時 snapshot_id。
    不得為了讓 preview 過關而放寬 schema（那會產生一條未受保護的入口）；
    也不得在 preview 階段跳過 snapshot_id 驗證。
    此 ID 不會寫入任何資料表，因此不污染 seq 或 latest_committed。
    """
    ok: list[dict] = []
    errs: list[dict] = []
    seen: dict[tuple, int] = {}
    for i, r in enumerate(rows, start=2):     # 2 = 表頭後的 Excel/CSV 行號
        missing = [c for c in REQUIRED_COLS if not str(r.get(c, "") or "").strip()]
        if missing:
            errs.append({"row": i, "error": f"缺欄位 {missing}", "raw": r})
            continue
        cat = str(r["category"]).strip()
        cur_raw = str(r.get("currency") or "").strip().upper()
        unit_raw = str(r.get("unit") or "").strip()
        # R-1：幣別必須顯式。預設 TWD 會讓 USD 資產被當台幣相加（實測 1,000,000+100,000）
        if not cur_raw:
            if cat in ("risk_policy", "decision"):
                cur_raw = "NA"
            else:
                errs.append({"row": i, "error": "缺 currency：金額必須顯式標示幣別（不得預設 TWD）", "raw": r})
                continue
        # R-3：政策／決策類的文字值必須用 unit=text（原程式先給 TWD，使 text 判斷成死碼）
        if not unit_raw:
            unit_raw = "text" if cat in ("risk_policy", "decision") else cur_raw
        if cat in ("risk_policy", "decision") and unit_raw != "text" and cur_raw not in ("NA",):
            pass                                        # 明確指定就尊重
        # level=0 是合法的「明細層」，不可用 `or ""` 判定（0 會被當成空值 → 明細被誤判為未標）
        _lv = r.get("level")
        lv_raw = "" if _lv is None or _lv == "" else str(_lv).strip()
        try:
            level = int(lv_raw) if lv_raw else None
        except ValueError:
            errs.append({"row": i, "error": f"level={lv_raw!r} 必須是整數 0/1/2", "raw": r})
            continue
        rec = {
            "category": cat,
            "key": str(r["key"]).strip(),
            "value": _to_num(r["value"]),
            "as_of": str(r["as_of"]).strip(),
            "source": str(r["source"]).strip(),
            "currency": cur_raw,
            "unit": unit_raw,
            "level": level,
            "parent_key": (str(r.get("parent_key") or "").strip() or None),
            "verification_status": (str(r.get("verification_status") or "unverified").strip()),
            "note": r.get("note") or None,
            "raw": {"origin": "import", "row": i},
        }
        try:
            validate_record(rec, snapshot_id)
        except HubError as e:
            errs.append({"row": i, "error": str(e), "raw": r})
            continue
        dup = (rec["category"], rec["key"])
        if dup in seen:
            errs.append({"row": i, "error": f"重複資料：{dup[0]}.{dup[1]} 已出現在第 {seen[dup]} 行", "raw": r})
            continue
        seen[dup] = i
        ok.append(rec)
    return ok, errs


def preview(hub, base_snapshot_id: str | None, rows: list[dict],
            deletes: list[str] | None = None) -> dict:
    """比對上一個 committed 快照 → 新增／修改／刪除／異常。不寫入任何資料。"""
    ok, errs = normalize_rows(rows)
    base: dict[str, dict] = {}
    if base_snapshot_id:
        for r in hub.load_records(base_snapshot_id):
            base[r["key"]] = r          # key 本身已含 category 前綴，不可再串一次
    new = {r["key"]: r for r in ok}

    def _num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    added = [k for k in new if k not in base]
    changed = []
    for k in new:
        if k not in base:
            continue
        a, b = _num(base[k]["value"]), _num(new[k]["value"])
        # 文字值（政策／決策）不得用 float 比較，否則 preview 直接 ValueError 崩潰
        differs = (a != b) if (a is not None and b is not None) else (str(new[k]["value"]) != str(base[k]["value"]))
        if differs:
            changed.append({"key": k, "from": base[k]["value"], "to": new[k]["value"],
                            "as_of_from": base[k]["as_of"], "as_of_to": new[k]["as_of"]})
    # B-1：合併語意下的四類計數。CSV 缺少某個 key **不等於**刪除，
    # 那些 key 會被原樣保留（preserved），只有 deletes 明確列出才會消失。
    preserved = [k for k in base if k not in new]
    delete_list = list(deletes or [])
    unknown_delete = [k for k in delete_list if k not in base]
    deleted = [k for k in delete_list if k in base]

    return {
        "base_snapshot": base_snapshot_id,
        "provisional_snapshot_id": PROVISIONAL_SNAPSHOT_ID,
        "note_preview": ("preview 只做驗證，不寫入資料庫、不佔用 seq、"
                         "不影響 latest_committed；"
                         "commit 時以真實快照 ID 重新驗證一次"),
        "mode": "merge",
        "incoming": len(rows),
        "valid": len(ok),
        "counts": {
            "added": len(added),          # base 沒有的新 key
            "modified": len(changed),     # 同 key，值改變
            "preserved": len(preserved),  # CSV 沒有但 base 有 → 保留原值
            "deleted": len(deleted),      # 由 deletes 明確指定
        },
        "added": added,
        "changed": changed,
        "preserved": preserved,
        "deleted": deleted,
        "unknown_delete": unknown_delete,
        "resulting_records": len(base) - len(deleted) + len(added),
        "errors": errs,
        "can_commit": (len(errs) == 0 and not unknown_delete
                       and (len(ok) > 0 or len(deleted) > 0)),
        "note": ("合併模式：未出現在本次匯入的 key 一律保留原值；"
                 "要刪除必須用 deletes 明確指定（不得用缺漏推斷）"),
        "_records": ok,
    }


def _record_to_input(r: dict) -> dict:
    """把已儲存的 record 轉回 validate_record 的輸入形狀（合併時鋪底用）。

    直接沿用 DB 列會夾帶 record_id／snapshot_id 等衍生欄位，重新驗證時會與
    新快照的識別衝突，因此只取語意欄位。
    """
    val = r.get("value_num")
    if val is None:
        val = r.get("value_text")
    return {
        "category": r["category"],
        "key": r["key"],
        "value": val,
        "as_of": r["as_of"],
        "source": r.get("source") or "",
        "currency": r.get("currency") or "TWD",
        "unit": r.get("unit") or "TWD",
        "verification_status": r.get("verification_status") or "unverified",
        "level": r.get("level"),
        "parent_key": r.get("parent_key"),
        "note": r.get("note"),
    }


def commit_preview(hub, pv: dict, as_of: str, source: str, note: str = "") -> dict:
    """把通過驗證的預覽內容寫入新 draft → 提交為 committed。

    任何錯誤都不會留下半套資料：呼叫端應先檢查 pv['can_commit']。

    R-5 TOCTOU：預覽與提交之間若有人先 commit，舊版會直接以過期 base 為父，
    形成「靜默分支」且無任何警告。現採兩段 fail-closed 驗證：
      1) 在同一 BEGIN IMMEDIATE 內「確認 base 仍是最新」＋建立快照（原子）。
      2) 提交前再確認一次；若已被超越，放棄本快照並報錯。
    殘餘窗口僅剩「寫入 records 的瞬間」，已於 docs 揭露，不宣稱絕對隔離。
    """
    if not pv.get("can_commit"):
        raise HubError("預覽未通過（有錯誤或無有效資料），不得寫入")
    base = pv.get("base_snapshot")

    own_tx = not hub.conn.in_transaction
    if own_tx:
        hub.conn.execute("BEGIN IMMEDIATE")
    try:
        latest = hub.latest_committed()
        latest_id = latest["snapshot_id"] if latest else None
        if base != latest_id:
            raise HubError(
                "預覽基準與目前最新 committed 不一致："
                f"預覽 base={base!r}，目前最新={latest_id!r}。"
                "請重新執行 preview（不得以過期基準建立分支）")
        sid = hub.create_snapshot(as_of, source=source, note=note,
                                  parent_snapshot_id=base)
        if own_tx:
            hub.conn.commit()
    except Exception:
        if own_tx:
            hub.conn.rollback()
        raise

    try:
        # B-1：合併寫入。base 先鋪底 → incoming 逐鍵覆蓋 → 最後才套用明確刪除。
        # 舊版只寫 pv["_records"]，於是「單筆金額修正」會把其餘 19 筆從生效快照消滅。
        merged: dict[str, dict] = {}
        if base:
            for r in hub.load_records(base):
                merged[r["key"]] = _record_to_input(r)
        for r in pv["_records"]:
            k = r["key"]
            prev = merged.get(k)
            if prev and r.get("level") is None and prev.get("level") is not None:
                # 本次匯入未宣告層級 → 沿用既有分層語意（不得把已標的明細退回「未標」）
                r = {**r, "level": prev["level"]}
                if r.get("parent_key") is None and prev.get("parent_key"):
                    r["parent_key"] = prev["parent_key"]
            merged[k] = r
        for k in pv.get("deleted") or []:
            merged.pop(k, None)
        if not merged:
            hub.abandon_snapshot(sid)
            raise HubError("合併後沒有任何資料：拒絕建立空快照")
        ids = hub.add_records(sid, list(merged.values()))
        # 提交前再確認：期間若有人 commit，本快照即成靜默分支 → 放棄
        now = hub.latest_committed()
        now_id = now["snapshot_id"] if now else None
        if now_id != base:
            hub.abandon_snapshot(sid)
            raise HubError(
                f"提交前偵測到基準變動：最新 committed 已改為 {now_id!r}"
                f"（本快照基準 {base!r}）；已放棄 {sid}，未留下分支")
        # B-3：財務規則必須在不可逆提交之前通過。
        # 舊版是「commit 後才算」，規則 FAIL 時資料已永久化、metrics 已被覆寫。
        from compute import check_rules, compute as _compute   # lazy：避免循環匯入
        m = _compute(hub, sid)
        failed = [r["id"] for r in check_rules(m) if not r["ok"]]
        if failed:
            hub.abandon_snapshot(sid)
            raise HubError(
                f"財務規則未通過（{'、'.join(failed)}）：已放棄 {sid}，"
                f"未提交、latest_committed 未變、metrics 未寫。"
                f"blockers={m.get('blockers', [])[:3]}")
        n = hub.commit_snapshot(sid)
    except HubError:
        raise
    except Exception as e:
        try:
            hub.abandon_snapshot(sid)
        except HubError:
            pass
        raise HubError(f"寫入失敗，已放棄快照 {sid}（未留下半套資料）：{e}") from e
    return {"snapshot_id": sid, "records": n, "created": len(ids)}
