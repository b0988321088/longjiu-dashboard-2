"""Fed 流動性三態：正向＋負向測試（2026-12-10 建立）。

驗收重點：
1) 序列不足 → 必須回「無資料」且 color=⚪（不得以 0 代入、不得沿用舊值）
2) 擴表／縮表 → 三態方向正確
3) 對外 payload 不得含絕對水位（2026-10-12 公開面規則）
4) 基準檔寫到 repo 外的 ~/.lj_local/（不得進 git）

執行：python tools/test_fed_liquidity.py   （全部通過印 PASS，任一失敗 exit 1）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import institutional_flow as f  # noqa: E402

FAILS: list[str] = []


def _fake(series: dict):
    """回傳假的 fetch_fred_series。"""
    def _f(series_id: str, start: str = "2025-01-01"):
        return list(series.get(series_id, []))
    return _f


def _mk(vals: list[float], start_day: int = 1, step: int = 7) -> list:
    return [(f"2026-{1 + (start_day + i * step) // 28:02d}-{1 + (start_day + i * step) % 28:02d}", v)
            for i, v in enumerate(vals)]


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}{'' if cond else '  ← ' + detail}")
    if not cond:
        FAILS.append(name)


def run() -> int:
    orig = f.fetch_fred_series

    # ① 負向：WALCL 只有 2 筆（不足 5 筆）→ 無資料
    f.fetch_fred_series = _fake({"WALCL": _mk([100.0, 101.0])})
    r = f.refresh_fed_liquidity({})
    check("序列不足→無資料", r["regime"] == "無資料" and r["color"] == "⚪", str(r))
    check("無資料不得填 0", r["walcl_4w_pct"] is None, str(r.get("walcl_4w_pct")))

    # ② 負向：完全抓不到（空 dict）→ 仍須無資料，不丟例外
    f.fetch_fred_series = _fake({})
    r2 = f.refresh_fed_liquidity({})
    check("全空→無資料不例外", r2["regime"] == "無資料", str(r2))

    # ③ 正向：擴表 4 週 → 寬鬆
    f.fetch_fred_series = _fake({
        "WALCL": _mk([100.0, 100.0, 100.0, 100.0, 100.0, 102.0]),
        "RRPONTSYD": _mk([100.0] * 25 + [50.0]),
        "WTREGEN": _mk([100.0, 100.0, 100.0, 100.0, 100.0, 90.0]),
    })
    r3 = f.refresh_fed_liquidity({})
    check("擴表＋RRP 釋放＋TGA 下降→寬鬆", r3["regime"] == "寬鬆" and r3["color"] == "🟢",
          f"{r3['regime']} {r3['note']}")

    # ④ 正向：縮表 4 週 → 緊縮
    f.fetch_fred_series = _fake({
        "WALCL": _mk([100.0, 100.0, 100.0, 100.0, 100.0, 98.0]),
        "RRPONTSYD": _mk([10.0] * 20 + [50.0] * 6),
        "WTREGEN": _mk([100.0, 100.0, 100.0, 100.0, 100.0, 120.0]),
    })
    r4 = f.refresh_fed_liquidity({})
    check("縮表＋RRP 吸收＋TGA 上升→緊縮", r4["regime"] == "緊縮" and r4["color"] == "🔴",
          f"{r4['regime']} {r4['note']}")

    # ⑤ 資安：payload 不得含絕對水位
    blob = json.dumps(r4, ensure_ascii=False).lower()
    banned = ("total_assets", "walcl\":", "9" * 6)
    check("payload 無絕對水位", not any(b in blob for b in banned), blob[:180])

    # ⑥ 基準檔在 repo 外
    f.fetch_fred_series = _fake({
        "WALCL": _mk([100.0, 100.0, 100.0, 100.0, 100.0, 101.0]),
        "RRPONTSYD": _mk([10.0] * 26),
        "WTREGEN": _mk([100.0] * 6),
    })
    f.refresh_fed_liquidity({})
    bp = Path.home() / ".lj_local" / "fed_liquidity_baseline.json"
    check("基準檔寫入 repo 外", bp.exists() and "longjiu_system" not in str(bp), str(bp))
    repo = Path(__file__).resolve().parents[1]
    check("基準檔未落在 repo", not (repo / ".lj_local").exists(), str(repo / ".lj_local"))

    f.fetch_fred_series = orig
    print("-" * 50)
    total = 8
    print(f"{'✅ 全部通過' if not FAILS else '❌ 失敗：' + '、'.join(FAILS)}（{total - len(FAILS)}/{total}）")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(run())
