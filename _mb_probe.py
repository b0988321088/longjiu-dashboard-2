
import csv, os, glob, json
d = r"C:\Users\bot\Desktop\longjiu_system\tmp_mb_extract"
files = glob.glob(os.path.join(d, "**", "*.csv"), recursive=True)
for f in files: print(os.path.basename(f))
acc = [f for f in files if "帳戶" in f][0]
det = [f for f in files if "明細" in f][0]
bil = [f for f in files if "帳單" in f][0]
def rows(p):
    with open(p, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))
A, D, B = rows(acc), rows(det), rows(bil)
print("== 帳戶表頭", list(A[0].keys()))
print("== 明細表頭", list(D[0].keys()))
print("== 帳單表頭", list(B[0].keys()))
print("筆數", len(A), len(D), len(B))
print("--- 帳戶（餘額 != 0 或信用卡）")
for r in A:
    print(r.get("機構名稱"), "|", r.get("帳戶名稱"), "|", r.get("幣別"), "|amt=", r.get("帳戶金額"), "|額度=", r.get("信用額度"), "|停用=", r.get("帳戶停用時間"))
