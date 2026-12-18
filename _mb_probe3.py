
import csv, os, glob, json
d = r"C:\Users\bot\Desktop\longjiu_system\tmp_mb_extract"
det = glob.glob(os.path.join(d,"**","*明細*.csv"), recursive=True)[0]
with open(det, encoding="utf-8-sig") as fh:
    rows = list(csv.DictReader(fh))
print("=== 12月 含 安聯人壽 / 第一金人壽 / 保單 ===")
for r in rows:
    if (r["消費日"] or "") < "2026/12/01": continue
    desc = r["明細描述"] or ""
    if "安聯人壽" in desc or "第一金人壽" in desc or "保單" in desc:
        print(f'{r["消費日"]} |入{r["入帳日"]} | {r["機構名稱"]} | {r["分類"]} | {desc} | {r["金額"]} | {r["帳戶名稱"]}')
print()
print("=== 區間統計 ===")
ds = [r["消費日"] for r in rows if r["消費日"]]
print("明細日期範圍", min(ds), max(ds), "筆數", len(rows))
print()
print("=== 分類彙總全區間 ===")
from collections import defaultdict
agg=defaultdict(float); cnt=defaultdict(int)
for r in rows:
    try: a=float(r["金額"] or 0)
    except: a=0
    agg[r["分類"]]+=a; cnt[r["分類"]]+=1
for k,v in sorted(agg.items(), key=lambda x:x[1]): print(f"{k}: {v:,.0f} ({cnt[k]}筆)")
print()
print("=== 期間總收支 ===")
print("收入合計", sum(float(r["金額"] or 0) for r in rows if (float(r["金額"] or 0))>0))
print("支出合計", sum(float(r["金額"] or 0) for r in rows if (float(r["金額"] or 0))<0))
