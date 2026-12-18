
import csv, os, glob, json
d = r"C:\Users\bot\Desktop\longjiu_system\tmp_mb_extract"
det = glob.glob(os.path.join(d,"**","*明細*.csv"), recursive=True)[0]
with open(det, encoding="utf-8-sig") as fh:
    rows = list(csv.DictReader(fh))
def k(r): return (r["消費日"] or "")[:10]
rows.sort(key=lambda r: (r["入帳日"] or r["消費日"] or ""))
kw = ["配息","撥回","股息","股利","利息"]
print("=== 12月 配息/股利/撥回/利息相關 ===")
for r in rows:
    ds = (r["消費日"] or "")
    if ds < "2026/12/01": continue
    desc = r["明細描述"] or ""
    cat = r["分類"] or ""
    if any(w in desc or w in cat for w in kw):
        print(f'{r["消費日"]} |入{r["入帳日"]} | {r["機構名稱"]} | {r["分類"]} | {desc} | {r["金額"]} | {r["帳戶名稱"]}')
print()
print("=== 全部交易 消費日>=2026/12/15 ===")
for r in rows:
    if (r["消費日"] or "") < "2026/12/15": continue
    print(f'{r["消費日"]} |入{r["入帳日"]} | {r["機構名稱"]} | {r["分類"]} | {r["明細描述"]} | {r["金額"]}')
