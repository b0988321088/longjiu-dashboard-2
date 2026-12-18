#!/usr/bin/env python3
"""CIO 18:30 戰略審計復盤 → 寫入 Notion ops_logs（週五復盤底稿）"""
import json, os, sys, requests
import argparse as _ap_mod
from pathlib import Path

BASE = Path(__file__).resolve().parent
try:
    DB_ID = json.loads((BASE / "notion_db_ids.json").read_text(encoding="utf-8")).get("ops_logs", "")
except Exception:
    DB_ID = ""

def _find_token():
    # 1) env
    t = os.environ.get("NOTION_TOKEN", "")
    if t:
        return t
    # 2) hermes .env
    for p in [Path.home() / "AppData/Local/hermes/.env", BASE / ".env"]:
        if p.exists():
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("NOTION_TOKEN="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""

_ap = _ap_mod.ArgumentParser(description="寫入 Notion ops_logs（CIO 復盤底稿／審計事件共用）")
_ap.add_argument("summary", nargs="?", default="")
_ap.add_argument("name", nargs="?", default="CIO 18:30 戰略審計與決策復盤 2026-09-02")
_ap.add_argument("--source", default="CIO Adversarial Review", help="來源系統（select）；審計事件填 Hermes")
_ap.add_argument("--category", default="戰略審計", help="事件分類（select）；審計事件填 審計")
_ap.add_argument("--status", default="完成")
_ap.add_argument("--link", default="", help="關聯頁面 URL（選填，空值不寫入）")
_ap.add_argument("--dry-run", action="store_true", help="只列印將寫入的 properties，不呼叫 Notion API（INC-217）")
_args = _ap.parse_args()
summary = _args.summary
name = _args.name

headers = None  # 需 token，於 dry-run 之後才建立
# 分段寫入（Notion rich_text 單段上限 2000 字元）
chunks = [summary[i:i + 1900] for i in range(0, len(summary), 1900)] or [""]
props = {
    "事件名稱": {"title": [{"text": {"content": name}}]},
    "來源系統": {"select": {"name": _args.source}},
    "執行狀態": {"select": {"name": _args.status}},
    "事件分類": {"select": {"name": _args.category}},
    "CIO摘要": {"rich_text": [{"text": {"content": c}} for c in chunks]},
}
if _args.link:
    props["關聯頁面"] = {"url": _args.link}
if _args.dry_run:
    print(json.dumps({"parent": {"database_id": DB_ID or "<MISSING>"}, "properties": props}, ensure_ascii=False)[:1500])
    print("[DRY-RUN] 未呼叫 Notion API，未寫入任何頁面")
    sys.exit(0)

token = _find_token()
if not token or not DB_ID:
    print("NO_TOKEN_OR_DBID")
    sys.exit(2)
headers = {
    "Authorization": f"Bearer {token}",
    "Content-Type": "application/json",
    "Notion-Version": "2022-06-28",
}


def _append_local(reason: str) -> None:
    """Notion 停用（403 欠費）時的正式落點：data/ops_logs.jsonl（本機閉環真值）。"""
    from datetime import datetime
    rec = {
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "date": datetime.now().strftime("%Y-%m-%d"),
        "name": name,
        "source": _args.source,
        "status": _args.status,
        "category": _args.category,
        "summary": summary,
        "link": _args.link,
        "store": "local",
        "note": reason,
    }
    p = BASE / "data" / "ops_logs.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"📝 Notion 停用（{reason}）→ 已寫入本機 data/ops_logs.jsonl（本機閉環）")
    sys.exit(0)


url = "https://api.notion.com/v1/pages"
r = requests.post(url, headers=headers, json={"parent": {"database_id": DB_ID}, "properties": props}, timeout=15)
print(f"HTTP {r.status_code}")
if r.status_code == 403 and "restricted_resource" in r.text:
    # Notion 工作區欠費停用（12/14 起）→ 依裁決走本機閉環，不再當成缺陷每週重報
    _append_local("403 restricted_resource（工作區欠費停用）")
if r.status_code != 200:
    print(r.text[:500])
    sys.exit(1)
sys.exit(0)
