
import json
from pathlib import Path
B = Path(r"C:\Users\bot\Desktop\longjiu_system")
S = B/"snapshot.json"
s = json.loads(S.read_text(encoding="utf-8"))
cp = s["cathay_pledge_0911"]
tr = cp["擔保池_來源追溯"]
tr["_provenance"] = {
  "截圖日": "2026-12-18",
  "淨值日": "2026-12-17",
  "來源": "國泰 App「基金」庫存頁",
  "說明": ("2026-12-18 01:13 截圖（國泰直購 11,357,756、富達 5,536,584／貝萊德 B11 4,857,545／聯博 AD 963,627，"
        "淨值日 2026-12-17）。金額由 funds_cathay_breakdown 派生，本區塊只保留來源與淨值日。"),
}
cp["擔保池_來源追溯"] = tr
pool = sum(v for k,v in s["funds_cathay_breakdown"].items() if isinstance(v,(int,float)))
ltv = round(5_900_000/pool*100, 2)
cp["LTV"] = f"{ltv}%（借款 5,900,000 / 池市值 {pool:,}，2026-12-18 逐檔核算；淨值日 2026-12-17）"
s["cathay_pledge_0911"] = cp
S.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
print("pool", pool, "LTV", ltv)
