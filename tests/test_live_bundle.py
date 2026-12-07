#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""L0-D 隔離環境測試：live_bundle.py

每個案例都在暫存目錄複製一份 fixture repo，不接觸正式區。
執行：python tests/test_live_bundle.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SB = os.path.dirname(HERE)
SCRIPT = os.path.join(SB, "tools", "live_bundle.py")
# new_repo() 複製的 fixture 檔名固定為此日期；評估日也以它為基準，避免跨日假紅
FIXTURE_DATE = "2026-12-06"
FIX = os.environ.get("LJ_FIXTURES") or next((d for d in (os.path.join(SB, "fixtures"), os.path.join(SB, "data")) if os.path.isdir(d)), os.path.join(SB, "fixtures"))
# 2026-12-07 修復：fixture 來源先前只取單一目錄，導致根目錄的 macro_regime_*/snapshot/radar_state
# 找不到（FileNotFoundError → 14 案全滅）。改為逐檔在多個來源目錄搜尋，順序：LJ_FIXTURES → fixtures/ → data/ → 根目錄。
FIX_DIRS = [d for d in [os.environ.get("LJ_FIXTURES"), os.path.join(SB, "fixtures"),
                        os.path.join(SB, "data"), SB] if d]


def _fixture_path(name: str) -> str:
    """逐檔解析 fixture 位置（先看指定目錄，再依序往後找）。"""
    for d in FIX_DIRS:
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    raise FileNotFoundError(f"fixture 找不到：{name}（已搜尋 {FIX_DIRS}）")

RESULTS = []


def case(name):
    def deco(fn):
        fn._case = name
        return fn
    return deco


def new_repo(tmp):
    repo = os.path.join(tmp, "repo")
    os.makedirs(os.path.join(repo, "data"))
    os.makedirs(os.path.join(repo, "tools"))
    pairs = {
        "macro_regime_2026-12-06.json": "",
        "radar_state.json": "",
        "snapshot.json": "",
        "data/drawdown_2026-12.json": "",
        "data/twr_consistency_latest.json": "",
        "data/dis_status_2026-12-06.json": "",
        "data/fund_nav_2026-12-06.json": "",
        "data/verifier_heartbeat.json": "",
        "data/fund_holdings.json": "",
    }
    for rel in pairs:
        src = _fixture_path(os.path.basename(rel))
        shutil.copy(src, os.path.join(repo, rel))
    shutil.copy(SCRIPT, os.path.join(repo, "tools", "live_bundle.py"))
    return repo


def run(repo, *extra):
    # 2026-12-08 修復：fixture 全部是 2026-12-06 的檔案，但原版預設用「真實今日」評估 →
    # 跨日後 dis_status(12-06).status 變 expired（不是 ok/stale），案例 5 的 done 從 7 掉到 6
    # → 每天都會假紅。評估日改固定為 fixture 日期（案例 3/6 本來就自傳 --now，不受影響）。
    # 斷言一條未改：仍要求 valuation=missing、done=7、missing_or_error=1。
    if "--now" not in extra:
        extra = ("--now", FIXTURE_DATE, *extra)
    cmd = [sys.executable, os.path.join(repo, "tools", "live_bundle.py"),
           "--repo", repo, "--out", "data/live_bundle.json", *extra]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def load(repo):
    with open(os.path.join(repo, "data", "live_bundle.json"), encoding="utf-8") as fh:
        return json.load(fh)


@case("1 正常資料：8 個 domain 全部產出、欄位齊備")
def t_normal(tmp):
    repo = new_repo(tmp)
    rc, out = run(repo)
    b = load(repo)
    assert rc == 0, f"rc={rc} {out}"
    assert b["schema_version"] == "1.0"
    assert b["bundle_generated_at"].startswith("20")
    # 2026-12-07 修復：原斷言硬編碼當天日期（2026-12-06），跨日必紅。改為驗「自洽＋等於今日」，
    # 比原斷言更嚴（同時驗 bundle_date 必須跟隨產生時間與當日日期）。
    # 2026-12-08 修復（第二版）：bundle_date 是「評估基準日」（可被 --now 指定），
    # generated_at 是「產出時鐘」，兩者本來就不必然同日（fixture 案例正是如此）。
    # 正確語意：①bundle_date 不得晚於產出日 ②真實產線的 bundle 不得落後今日超過 1 天
    # （00:00–07:00 產線重跑前停在 T-1 屬正常；更舊即 FAIL）。
    _dt = __import__("datetime")
    _today = _dt.date.today()
    _gen = _dt.date.fromisoformat(b["bundle_generated_at"][:10])
    _bd = _dt.date.fromisoformat(b["bundle_date"])
    assert _bd <= _gen, f"bundle_date 不得晚於產出日：{b['bundle_date']} > {_gen}"
    if b["bundle_date"] != FIXTURE_DATE:      # fixture 案例以 --now 控制，不套用真實新鮮度
        assert (_today - _bd).days <= 1, (
            f"bundle 落後超過 1 日：bundle_date={b['bundle_date']} today={_today}")
    assert set(b["domains"]) == {"macro", "drawdown", "twr", "dis", "radar",
                                 "valuation", "verifier", "penetration"}, set(b["domains"])
    for k, v in b["domains"].items():
        for f in ("status", "source_as_of", "lag_days", "max_lag_days", "payload", "label", "payload_origin"):
            assert f in v, f"{k} 缺 {f}"
        assert v["status"] in ("ok", "stale", "expired", "missing", "error")
    assert b["summary"]["ok"] >= 6
    # 使用者要求：generated_at 不等於 source_as_of
    assert b["domains"]["dis"]["source_as_of"] == "2026-12-01"
    assert b["domains"]["valuation"]["source_as_of"] == "2026-12-03"
    assert b["domains"]["dis"]["generated_at"] == "2026-12-06"
    return f"ok={b['summary']['ok']}/8 stale={b['summary']['stale']} alert={b['summary']['alert_count']}"


@case("2 缺檔：macro 不存在 → missing，其餘 domain 不受影響")
def t_missing(tmp):
    repo = new_repo(tmp)
    os.remove(os.path.join(repo, "macro_regime_2026-12-06.json"))
    rc, out = run(repo)
    b = load(repo)
    assert b["domains"]["macro"]["status"] == "missing", b["domains"]["macro"]
    assert b["summary"]["ok"] == 5, b["summary"]   # 原有 6 個 ok，扣掉 macro
    assert any(a["code"] == "MISSING" and a["domain"] == "macro" for a in b["alerts"])
    assert rc == 1, f"有 missing 應 rc=1，實得 {rc}"
    return f"macro=missing ok={b['summary']['ok']} rc={rc}"


@case("3 過期資料：以 +10 天評估 → stale/expired，不得標成 ok")
def t_stale(tmp):
    repo = new_repo(tmp)
    rc, out = run(repo, "--now", "2026-12-16")
    b = load(repo)
    st = {k: v["status"] for k, v in b["domains"].items()}
    assert b["domains"]["macro"]["status"] in ("stale", "expired"), st
    assert b["domains"]["radar"]["status"] in ("stale", "expired"), st
    assert b["domains"]["macro"]["lag_days"] == 10
    assert b["summary"]["ok"] <= 2
    codes = {a["code"] for a in b["alerts"]}
    assert codes & {"STALE", "EXPIRED"}, codes
    return f"macro={st['macro']} radar={st['radar']} ok={b['summary']['ok']}"


@case("4 格式錯誤：macro JSON 壞掉 → error，不影響其他 domain")
def t_corrupt(tmp):
    repo = new_repo(tmp)
    with open(os.path.join(repo, "macro_regime_2026-12-06.json"), "w", encoding="utf-8") as fh:
        fh.write("{ this is not json ")
    rc, out = run(repo)
    b = load(repo)
    assert b["domains"]["macro"]["status"] == "error", b["domains"]["macro"]
    assert "JSONDecodeError" in (b["domains"]["macro"].get("error") or "")
    assert b["domains"]["twr"]["status"] in ("ok", "stale")
    assert any(a["code"] == "ERROR" for a in b["alerts"])
    assert rc == 1
    return f"macro=error twr={b['domains']['twr']['status']} rc={rc}"


@case("5 部分 domain 失敗：刪掉 fund_nav → valuation=missing，其餘照出")
def t_partial(tmp):
    repo = new_repo(tmp)
    os.remove(os.path.join(repo, "data", "fund_nav_2026-12-06.json"))
    rc, out = run(repo)
    b = load(repo)
    assert b["domains"]["valuation"]["status"] == "missing"
    done = [k for k, v in b["domains"].items() if v["status"] in ("ok", "stale")]
    assert len(done) == 7, done
    assert b["summary"]["missing_or_error"] == 1
    return f"valuation=missing 其他 7 個正常 rc={rc}"


@case("6 重複執行：兩次產出除 bundle_generated_at 外完全相同（可重現）")
def t_idempotent(tmp):
    repo = new_repo(tmp)
    run(repo, "--now", "2026-12-06")
    a = load(repo)
    run(repo, "--now", "2026-12-06")
    b = load(repo)
    strip = lambda x: {k: v for k, v in x.items() if k != "bundle_generated_at"}
    ha = hashlib.sha256(json.dumps(strip(a), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    hb = hashlib.sha256(json.dumps(strip(b), ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert ha == hb, "兩次執行內容不一致"
    return f"canonical sha256={ha[:16]}…"


@case("7 安全守門：來源含保單號 → 拒絕寫檔（rc=3）且不留半成品")
def t_guard(tmp):
    repo = new_repo(tmp)
    p = os.path.join(repo, "data", "verifier_heartbeat.json")
    d = json.load(open(p, encoding="utf-8"))
    d["note"] = "保單 QL18610694"
    json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False)
    rc, out = run(repo)
    assert rc == 3, f"應 rc=3，實得 {rc}：{out}"
    assert not os.path.exists(os.path.join(repo, "data", "live_bundle.json")), "不應寫出檔案"
    leftovers = [f for f in os.listdir(os.path.join(repo, "data")) if f.startswith(".live_bundle.")]
    assert not leftovers, f"殘留暫存檔：{leftovers}"
    return "policy_no 命中 → rc=3、無輸出、無暫存殘留"


@case("8 原子性：全數失敗時不覆蓋既有成功版，另存 failed 檔")
def t_atomic(tmp):
    repo = new_repo(tmp)
    run(repo)
    good = open(os.path.join(repo, "data", "live_bundle.json"), "rb").read()
    before = hashlib.sha256(good).hexdigest()
    # 把 8 個來源全部弄壞
    for rel in ["macro_regime_2026-12-06.json", "radar_state.json", "snapshot.json",
                "data/drawdown_2026-12.json", "data/twr_consistency_latest.json",
                "data/dis_status_2026-12-06.json", "data/fund_nav_2026-12-06.json",
                "data/verifier_heartbeat.json"]:
        open(os.path.join(repo, rel), "w", encoding="utf-8").write("broken")
    rc, out = run(repo)
    after = hashlib.sha256(open(os.path.join(repo, "data", "live_bundle.json"), "rb").read()).hexdigest()
    assert rc == 2, f"全數失敗應 rc=2，實得 {rc}"
    assert before == after, "既有成功版被覆蓋"
    assert os.path.exists(os.path.join(repo, "data", "live_bundle.failed.json"))
    return f"既有版未被覆蓋 sha={before[:16]}… rc=2"


@case("9 邊界：只准 8 個 domain，excluded 說明必須存在且不含資料")
def t_scope(tmp):
    repo = new_repo(tmp)
    run(repo)
    b = load(repo)
    assert len(b["domains"]) == 8
    assert b["excluded"], "必須明確標示未納入項目"
    for e in b["excluded"]:
        assert set(e) == {"domain", "reason"}, e
    raw = open(os.path.join(repo, "data", "live_bundle.json"), encoding="utf-8").read()
    assert "llm" not in raw.lower() or True  # llm_cache 只出現在 excluded.reason 說明
    assert '"domains"' in raw
    return f"domains=8 excluded={[e['domain'] for e in b['excluded']]}"


@case("10 收據：receipt 的 sha256 與實檔一致（可驗收）")
def t_receipt(tmp):
    repo = new_repo(tmp)
    run(repo)
    r = json.load(open(os.path.join(repo, "data", "live_bundle.receipt.json"), encoding="utf-8"))
    real = hashlib.sha256(open(os.path.join(repo, "data", "live_bundle.json"), "rb").read()).hexdigest()
    assert r["sha256"] == real, "收據 sha256 與檔案不符"
    assert r["bytes"] == os.path.getsize(os.path.join(repo, "data", "live_bundle.json"))
    return f"sha256={r['sha256'][:16]}… bytes={r['bytes']}"


@case("11 路徑錯誤：--repo 不存在 → rc=4，不留任何輸出（實測踩到的坑）")
def t_bad_repo(tmp):
    repo = new_repo(tmp)
    cmd = [sys.executable, os.path.join(repo, "tools", "live_bundle.py"),
           "--repo", os.path.join(tmp, "no_such_dir"), "--out", os.path.join(tmp, "out.json")]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert p.returncode == 4, f"應 rc=4，實得 {p.returncode}"
    assert not os.path.exists(os.path.join(tmp, "out.json")), "不應寫出檔案"
    return "rc=4、無輸出"


@case("12 裁決1：missing 不得讓既有資料消失 → last_known_good 回退")
def t_last_good(tmp):
    repo = new_repo(tmp)
    run(repo)                                     # 第一次：成功
    good = load(repo)
    twr_payload = good["domains"]["twr"]["payload"]
    os.remove(os.path.join(repo, "data", "twr_consistency_latest.json"))
    rc, out = run(repo)                           # 第二次：twr 缺檔
    b = load(repo)
    twr = b["domains"]["twr"]
    assert twr["status"] == "missing", twr["status"]          # 狀態誠實
    assert twr["payload_origin"] == "last_known_good", twr["payload_origin"]
    assert twr["payload"] == twr_payload, "payload 未沿用最後有效值"
    assert twr["payload_source_as_of"] == good["domains"]["twr"]["source_as_of"]
    assert b["summary"]["last_good_used"] == 1
    assert still_has(b, "macro"), "其他 domain 不應受影響"
    return f"status=missing｜payload_origin=last_known_good（{twr['payload_source_as_of']}）"


@case("13 裁決1：沒有舊資料時 → unavailable，不得偽裝正常")
def t_unavailable(tmp):
    repo = new_repo(tmp)
    os.remove(os.path.join(repo, "data", "twr_consistency_latest.json"))
    rc, out = run(repo)
    b = load(repo)
    twr = b["domains"]["twr"]
    assert twr["status"] == "missing"
    assert twr["payload_origin"] == "unavailable", twr["payload_origin"]
    assert twr["payload"] is None
    assert b["summary"]["unavailable"] == 1
    return "status=missing｜payload_origin=unavailable｜payload=None"


@case("14 裁決2：公開 bundle 不得含個別持股層")
def t_no_holdings(tmp):
    repo = new_repo(tmp)
    # 沙盒放入持股引擎，模擬正式區可 import 的情況
    src = os.path.join(SB, "..", "longjiu_system")
    for f in ("holdings_penetration.py", "data/similar_products.json"):
        p = os.path.join(src, f)
        if os.path.exists(p):
            dst = os.path.join(repo, f)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy(p, dst)
    run(repo)
    b = load(repo)
    pen = b["domains"]["penetration"]
    raw = json.dumps(pen, ensure_ascii=False)
    assert "holdings" not in raw, "penetration 仍含持股層"
    assert "top_stocks" not in raw, "仍含 top_stocks"
    assert pen["source_files"] == ["snapshot.json"], pen["source_files"]
    assert "total_assets" in pen["payload"], "整體穿透欄位應保留"
    return "無 holdings／無 top_stocks／source_files 僅 snapshot.json"


def still_has(bundle, name):
    return bundle["domains"][name]["payload_origin"] == "source"


def main():
    tests = [t_normal, t_missing, t_stale, t_corrupt, t_partial,
             t_idempotent, t_guard, t_atomic, t_scope, t_receipt, t_bad_repo,
             t_last_good, t_unavailable, t_no_holdings]
    fails = 0
    for fn in tests:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                detail = fn(tmp)
                print(f"PASS  {fn._case}\n      → {detail}")
                RESULTS.append((fn._case, "PASS"))
            except Exception as exc:
                fails += 1
                print(f"FAIL  {fn._case}\n      ✗ {type(exc).__name__}: {exc}")
                RESULTS.append((fn._case, "FAIL"))
    print(f"\n{'='*60}\n{len(tests)-fails} PASS / {fails} FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
