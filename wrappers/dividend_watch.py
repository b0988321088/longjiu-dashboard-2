"""dividend_watch.py — 薄轉發器（2026-12-08 建立）
cron 固定從 HERMES_HOME/scripts/ 執行；本檔轉發到正式 repo（唯一真值）。

腳本設計：無新配息公告時完全無輸出 → no_agent 模式不推送（watchdog 模式）。
"""
import os
import subprocess
import sys

REPO_DIR = r"C:\Users\bot\Desktop\longjiu_system"
REPO_SCRIPT = os.path.join(REPO_DIR, "dividend_watch.py")


def main():
    if not os.path.exists(REPO_SCRIPT):
        sys.stderr.write("ERROR: repo script not found: " + REPO_SCRIPT + "\n")
        return 1
    r = subprocess.run([sys.executable, REPO_SCRIPT], cwd=REPO_DIR,
                       capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.stdout:
        sys.stdout.write(r.stdout)
    if r.stderr:
        sys.stderr.write(r.stderr)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
