#!/usr/bin/env python3
"""intel_sync_wrapper.py — 合併 Hunter情報 + Notion戰略手稿同步"""
import subprocess, sys, time
from pathlib import Path
from self_publish import commit_own   # 必須在「開始做事之前」import：T0 才等於本輪起跑（模組契約）
from logging_config import get_logger
logger = get_logger("intel_sync_wrapper")

BASE = Path(__file__).resolve().parent

scripts = [
    ("hunter_intel.py", 5),
    ("notion_bridge.py", 5),
]

failed: list[str] = []
notion_disabled = False
for name, wait in scripts:
    path = BASE / name
    if not path.exists():
        logger.warning(f"⚠️ 跳過 {name}：不存在")
        continue
    print(f"▶ 執行 {name}...")
    r = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=120)
    if r.returncode == 0:
        print(f"  ✅ {name} 成功")
        if name == "notion_bridge.py" and "停用中" in (r.stdout or ""):
            notion_disabled = True
    else:
        failed.append(name)
        print(f"  ❌ {name} 失敗：{r.stderr[:200]}")
    time.sleep(wait)

if failed:
    # 2026-12-20：以前 wrapper 不看子程序 rc、exit 只看 commit_own → 子步驟壞掉也顯示 ok。
    # 改為把失敗帶回 producer_rc（commit_own 契約），讓 07:30 排程健康摘要看得見。
    print(f"⚠️ 情報同步：{len(failed)} 支子程序失敗 → {', '.join(failed)}")

logger.info("✅ 情報同步完成")

# 2026-10-12 TD-20261012-25 延伸：notion_bridge 的戰術手稿（notion_bridge/<日期>_strategy_handbook.md）
# 過去只留工作區 → 每晚被判「已追蹤未提交」。跑完就地提交自家產物（純資料），走 auto_push 唯一出口。
# 2026-12-20：Notion 停用中時本輪不會產出手稿 → 不進提交出口，免得每小時印「不認領」噪音。
own = [] if notion_disabled else ["notion_bridge/*.md"]
producer_rc = 1 if failed else 0
if not own:
    print("⏭️ intel_sync_wrapper：本輪無可提交產物（Notion 停用中，不 commit／不 push）")
    sys.exit(producer_rc)
sys.exit(commit_own("intel_sync_wrapper.py", own, producer_rc=producer_rc))
