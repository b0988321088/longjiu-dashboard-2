"""monthly_tracker.py — 薄轉發器（2026-11-01 建立；2026-12-03 改 rc 契約）

cron 固定從 HERMES_HOME/scripts/ 執行；本檔轉發到正式 repo（唯一真值）。
**repo 內的這份是來源**，由 data_closeout_commit 的 wrapper deploy 同步到 HERMES_HOME。

每月 1 日流程（單一 job、兩步）
  1) mb_monthly_expense.py --month <上月>  → 實際支出（rc 0=成功／3=HOLD／4=資料未到）
  2) monthly_tracker.py                    → 月度追蹤（缺 mb 資料時明示「未匯入」，不偽造）

rc 契約（2026-12-03 修）
  · 追蹤本體失敗（tr_rc≠0）→ 回傳 tr_rc，這才是真故障
  · mb 程式錯誤（rc 1／2／其他）→ 回傳該 rc
  · mb rc=3（HOLD 待分類）或 rc=4（CSV 未到／該月無明細）→ **不算故障**：
    追蹤已產出且口徑已明示，stdout 帶 ⚠️，exit 0。

為什麼要改：2026-12-01 09:00 的 job 因為「上月 CSV 尚未匯入」被判 error，
Hub 上顯示「月度追蹤●故障」——但那是資料時程問題（12/02 才匯入），不是系統壞掉。
把資料未到誤報成故障，會讓所有監控警報一起失去可信度。
"""
import datetime as dt
import os
import subprocess
import sys

REPO_DIR = r"C:\Users\bot\Desktop\longjiu_system"

WARN = {3: "⚠️ Moneybook 分類待補（HOLD）：追蹤已產出，支出為暫定值，待補分類後重跑。",
        4: "⚠️ 上月 Moneybook 明細未到：追蹤已產出但「實際支出」欄位標未匯入，補匯入後重跑本 job。"}


def run(script, args):
    path = os.path.join(REPO_DIR, script)
    if not os.path.exists(path):
        sys.stderr.write("ERROR: repo script not found: " + path + "\n")
        return 1, ""
    r = subprocess.run([sys.executable, path] + args, cwd=REPO_DIR,
                       capture_output=True, text=True, timeout=900)
    if r.stderr:
        sys.stderr.write(r.stderr)
    if r.stdout:
        sys.stdout.write(r.stdout)
    return r.returncode, r.stdout


def main():
    today = dt.date.today()
    prev = (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")

    mb_rc, _ = run("mb_monthly_expense.py", ["--month", prev])
    tr_rc, _ = run("monthly_tracker.py", [])

    if tr_rc != 0:
        sys.stderr.write(f"❌ 月度追蹤本體失敗 rc={tr_rc}\n")
        sys.exit(tr_rc)
    if mb_rc in WARN:
        sys.stdout.write(WARN[mb_rc] + "\n")
        sys.exit(0)
    sys.exit(mb_rc)


if __name__ == "__main__":
    main()
