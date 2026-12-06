#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""live_bundle.py — 龍九 live 資料回流通道（L0 規格實作，尚在隔離沙盒）

目的：把 8 個已核准 domain 的最新引擎輸出，收斂成單一 live_bundle.json，
      前端一次 fetch 即可更新所有區塊；不需重跑整條產線。

設計原則（對應裁決）：
  1. 白名單驅動：只有 ALLOWED_DOMAINS 會被执行，不掃描 data/ 全目錄
  2. schema_version ＋ bundle_generated_at（產生時間）
  3. 每個 domain 自帶 source_as_of（**原始資料日期**，不是產生時間）與 status/lag_days
  4. 原子寫入：tmp → fsync → os.replace，失敗不覆蓋舊檔
  5. 敏感資料守門：輸出前掃描保單號／身分證／長數字帳號，命中即 fail-closed
  6. 任一 domain 失敗不影響其他 domain；全數失敗 → exit 2 且不替換正式檔

用法：
  python tools/live_bundle.py --repo . --out data/live_bundle.json
  python tools/live_bundle.py --repo . --dry-run
  python tools/live_bundle.py --repo . --out /tmp/b.json --now 2026-12-06
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

SCHEMA_VERSION = "1.0"
PRODUCER = "tools/live_bundle.py"
TZ = timezone(timedelta(hours=8))

# 已核准的 8 個 domain（其餘一律不處理；不為了完整而擴大範圍）
ALLOWED_DOMAINS = (
    "macro", "drawdown", "twr", "dis", "radar", "valuation", "verifier", "penetration",
)

# 明文禁止出現在輸出中的樣式（保單號 / 身分證 / 12 碼以上純數字帳號）
_FORBIDDEN = (
    ("policy_no", re.compile(r"\bQL\d{8}\b")),
    ("id_no", re.compile(r"\b[A-Z][12]\d{8}\b")),
    ("bank_acct", re.compile(r"(?<![\d.])\d{12,16}(?![\d.])")),
)


# ────────────────────────── helpers ──────────────────────────
def _read_json(path):
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _date_of(value) -> str | None:
    """從任意字串取出 ISO 日期（YYYY-MM-DD / YYYYMMDD / ISO datetime）。"""
    if not value:
        return None
    s = str(value)
    m = re.search(r"(20\d{2})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(20\d{2})(\d{2})(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(20\d{2})-(\d{2})\b", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-01"
    return None


def _lag_days(as_of: str | None, ref: date) -> int | None:
    if not as_of:
        return None
    try:
        return (ref - date.fromisoformat(as_of)).days
    except ValueError:
        return None


def _fmt_status(lag: int | None, max_lag: int) -> str:
    if lag is None:
        return "unknown"
    if lag <= max_lag:
        return "ok"
    if lag <= max_lag * 3:
        return "stale"
    return "expired"


def _latest(root, pattern: str):
    """以檔名日期挑最新（不用 mtime，確保可重現）。"""
    import glob
    hits = glob.glob(os.path.join(root, pattern))
    if not hits:
        return None

    def key(p):
        d = _date_of(os.path.basename(p))
        return (d or "0000-00-00", os.path.basename(p))
    return sorted(hits, key=key)[-1]


def _min_date(values) -> str | None:
    ds = [d for d in (_date_of(v) for v in values) if d]
    return min(ds) if ds else None


def _clean(obj):
    """移除 None 與空容器、把浮點收斂到 6 位，讓 bundle 保持精簡可讀。"""
    if isinstance(obj, float):
        return round(obj, 6)
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            cv = _clean(v)
            if cv is None or cv == {} or cv == []:
                continue
            out[k] = cv
        return out
    if isinstance(obj, list):
        return [_clean(x) for x in obj if x is not None]
    return obj


# ────────────────────── domain resolvers ──────────────────────
def _macro(repo: str) -> dict:
    path = _latest(repo, "macro_regime_*.json")
    if not path:
        raise FileNotFoundError("macro_regime_*.json 不存在")
    d = _read_json(path)
    trig = d.get("主觸發") or {}
    aux = d.get("輔助因子") or {}
    scen = d.get("情境評分") or {}
    top_scen = sorted(
        ({"名稱": k, "分數": (v or {}).get("score")} for k, v in scen.items()
        if isinstance(v, dict) and (v or {}).get("score") is not None),
        key=lambda x: -x["分數"],
    )[:3]
    return {
        "payload": {
            "燈號": d.get("燈號"),
            "主觸發": {k: trig.get(k) for k in ("US30Y", "VIX", "說明")},
            "輔助因子": {k: aux.get(k) for k in
                      ("USD/TWD", "XAU黃金", "黃金20日%", "WTI原油", "GPR地緣指數", "10Y/2Y")},
            "輔助因子_已停用": ["科技穿透曝險"],  # 以 snapshot.penetration 為單一真值
            "情境評分TOP3": top_scen,
            "硬性約束": d.get("硬性約束"),
            "風險敘述": (d.get("風險敘述") or "")[:400] or None,
        },
        "source_as_of": _date_of(d.get("date")),
        "source_files": [os.path.basename(path)],
        "generated_at": _date_of(d.get("date")),
    }


def _drawdown(repo: str) -> dict:
    path = _latest(repo, "data/drawdown_*.json")
    if not path:
        raise FileNotFoundError("data/drawdown_*.json 不存在")
    d = _read_json(path)
    period = d.get("period") or {}
    return {
        "payload": {
            "month": d.get("month"),
            "period": period,
            "assets": d.get("assets"),
            "peak": d.get("peak"),
            "trough": d.get("trough"),
            "p2t": d.get("p2t"),
            "local_peak_to_trough": d.get("local_peak_to_trough"),
            "attrib_top3": (d.get("attrib") or [])[:3],
            "attrib_closure_gap": d.get("attrib_closure_gap"),
        },
        "source_as_of": _date_of(period.get("end")),
        "source_files": [os.path.basename(path)],
    }


def _twr(repo: str) -> dict:
    path = _latest(repo, "data/twr_consistency_*.json")
    if not path:
        raise FileNotFoundError("data/twr_consistency_*.json 不存在")
    d = _read_json(path)
    canon = d.get("canonical") or {}
    return {
        "payload": {
            "date": d.get("date"),
            "mode": d.get("mode"),
            "result": d.get("result"),
            "exit_code": d.get("exit_code"),
            "reason": d.get("reason") or None,
            "canonical": {k: canon.get(k) for k in
                          ("ym", "asof", "twr_pct", "twr_reliable", "days", "snap_date")},
            "diff_pp": d.get("diff_pp"),
            "checks": d.get("checks"),
        },
        "source_as_of": _date_of(canon.get("asof")) or _date_of(d.get("date")),
        "source_files": [os.path.basename(path)],
        "generated_at": _date_of(d.get("generated_at")),
    }


def _dis(repo: str) -> dict:
    path = _latest(repo, "data/dis_status_*.json")
    if not path:
        raise FileNotFoundError("data/dis_status_*.json 不存在")
    d = _read_json(path)
    items = d.get("items") or []
    dates = []
    for it in items:
        v = it.get("value")
        if isinstance(v, dict):
            dates.extend(v.values())
        else:
            dates.append(v)
    return {
        "payload": {
            "report_base_date": d.get("report_base_date"),
            "status": d.get("status"),
            "layers": d.get("layers"),
            "market_conclusion_allowed": d.get("market_conclusion_allowed"),
            "reasons": d.get("reasons"),
            "items": [{"key": i.get("key"), "label": i.get("label"), "value": i.get("value"),
                       "status": i.get("status"), "tier": i.get("tier")} for i in items],
        },
        # 以「最舊的來源估值日」為準 —— 報告日期新，不代表每個來源都新
        "source_as_of": _min_date(dates) or _date_of(d.get("report_base_date")),
        "source_files": [os.path.basename(path)],
        "generated_at": _date_of(d.get("generated_at")),
    }


def _radar(repo: str) -> dict:
    path = os.path.join(repo, "radar_state.json")
    if not os.path.exists(path):
        raise FileNotFoundError("radar_state.json 不存在")
    d = _read_json(path)
    wp = d.get("weekly_plan") or {}
    sf = d.get("sector_flow") or {}
    return {
        "payload": {
            "last_run": d.get("last_run"),
            "signals": d.get("signals"),
            "外資連日": (d.get("twse") or {}).get("外資連日"),
            "外資連日_日期": (d.get("twse") or {}).get("外資連日_日期"),
            "cot": d.get("cot"),
            "sector_flow_摘要": {k: sf.get(k) for k in ("台股總結", "美股總結", "SPY基準")},
            "weekly_plan": {"日期": wp.get("日期"), "snapshot_as_of": wp.get("snapshot_as_of"),
                            "rows": (wp.get("rows") or [])[:12]},
            "fed_date": (d.get("fed") or {}).get("date"),
            "政策備註_as_of": (d.get("policy_notes") or {}).get("債券升息敏感度_as_of"),
        },
        "source_as_of": _date_of(d.get("last_run")) or _date_of(wp.get("snapshot_as_of")),
        "source_files": ["radar_state.json"],
    }


def _valuation(repo: str) -> dict:
    path = _latest(repo, "data/fund_nav_*.json")
    if not path:
        raise FileNotFoundError("data/fund_nav_*.json 不存在")
    d = _read_json(path)
    navs = d.get("navs") or {}
    nav_dates = [v.get("nav_date") for v in navs.values() if isinstance(v, dict)]
    for acc in (d.get("accounts") or {}).values():
        for row in (acc.get("rows") or []):
            nav_dates.append(row.get("nav_date"))
    oldest = _min_date(nav_dates)
    return {
        "payload": {
            "date": d.get("date"),
            "fx_usd_twd": d.get("fx_usd_twd"),
            "fx_date": d.get("fx_date"),
            "fx_note": d.get("fx_note"),
            "nav_oldest": oldest,
            "navs": navs,
            "accounts": {k: {kk: v.get(kk) for kk in
                             ("estimated_twd", "truth_twd", "diff_twd", "diff_pct", "coverage_pct")}
                         for k, v in (d.get("accounts") or {}).items()},
            "total": d.get("total"),
        },
        # 估值真值受限於最舊的那一檔 NAV：date 是「為哪一天算」，不是資料新鮮度
        "source_as_of": oldest or _date_of(d.get("date")),
        "source_files": [os.path.basename(path)],
        "generated_at": _date_of(d.get("date")),
    }


def _verifier(repo: str) -> dict:
    path = os.path.join(repo, "data/verifier_heartbeat.json")
    if not os.path.exists(path):
        raise FileNotFoundError("data/verifier_heartbeat.json 不存在")
    d = _read_json(path)
    return {
        "payload": d,
        "source_as_of": _date_of(d.get("last_run_at")),
        "source_files": ["data/verifier_heartbeat.json"],
        "generated_at": _date_of(d.get("last_run_at")),
    }


def _penetration(repo: str) -> dict:
    snap_path = os.path.join(repo, "snapshot.json")
    if not os.path.exists(snap_path):
        raise FileNotFoundError("snapshot.json 不存在")
    snap = _read_json(snap_path)
    p = snap.get("penetration") or {}
    payload = {
        "updated_at": p.get("updated_at"),
        "targets": p.get("targets"),
        "actual_pct": p.get("actual_pct"),
        "actual_twd": p.get("actual_twd"),
        "gaps": p.get("gaps"),
        "satellite_twd": p.get("satellite_twd"),
        "restricted_cash": p.get("restricted_cash"),
        "cash_in_transit": p.get("cash_in_transit"),
        "pending_receivables": p.get("pending_receivables"),
        "total_assets": snap.get("total_assets"),
    }
    # 裁決 2026-12-07：公開 Bundle 不含個別持股層（repo 為公開儲存庫），
    # 只保留整體穿透（五桶／缺口／在途／待確認應收）。持股層若日後要上，
    # 必須走獨立授權與獨立檔案，不得夾帶在 live_bundle。
    return {
        "payload": payload,
        "source_as_of": _date_of(p.get("updated_at")),
        "source_files": ["snapshot.json"],
    }


DOMAINS = {
    "macro":       dict(resolver=_macro,       max_lag=2, label="宏觀燈號"),
    "drawdown":    dict(resolver=_drawdown,    max_lag=5, label="回撤歸因"),
    "twr":         dict(resolver=_twr,         max_lag=2, label="TWR 一致性"),
    "dis":         dict(resolver=_dis,         max_lag=2, label="資料完整性"),
    "radar":       dict(resolver=_radar,       max_lag=3, label="資金流向雷達"),
    "valuation":   dict(resolver=_valuation,   max_lag=2, label="基金估值"),
    "verifier":    dict(resolver=_verifier,    max_lag=1, label="驗證器心跳"),
    "penetration": dict(resolver=_penetration, max_lag=2, label="穿透"),
}


# ────────────────────────── build ──────────────────────────
def _load_prev(path: str) -> dict:
    """讀上一次成功的 bundle，只取可用的 domain（供 last-known-good 回退）。"""
    try:
        prev = _read_json(path)
    except Exception:
        return {}
    out = {}
    for name, d in (prev.get("domains") or {}).items():
        if d.get("status") in ("ok", "stale") and d.get("payload"):
            out[name] = {
                "payload": d["payload"],
                "source_as_of": d.get("source_as_of"),
                "generated_at": d.get("generated_at"),
                "source_files": d.get("source_files", []),
                "bundle_generated_at": prev.get("bundle_generated_at"),
            }
    return out


def build(repo: str, now: date | None = None, prev: dict | None = None) -> dict:
    ref = now or datetime.now(TZ).date()
    prev = prev or {}
    domains, alerts = {}, []
    for name in ALLOWED_DOMAINS:            # 只走白名單，不掃目錄
        spec = DOMAINS[name]
        entry = {"label": spec["label"], "max_lag_days": spec["max_lag"]}
        try:
            res = spec["resolver"](repo)
            lag = _lag_days(res.get("source_as_of"), ref)
            entry.update({
                "status": _fmt_status(lag, spec["max_lag"]),
                "source_as_of": res.get("source_as_of"),
                "lag_days": lag,
                "generated_at": res.get("generated_at"),
                "source_files": res.get("source_files", []),
                "payload": _clean(res.get("payload")),
                "payload_origin": "source",
            })
        except FileNotFoundError as exc:
            entry.update({"status": "missing", "source_as_of": None, "lag_days": None, "error": str(exc)})
        except Exception as exc:            # 壞 JSON / 欄位缺失 → 單一 domain 失敗
            entry.update({"status": "error", "source_as_of": None, "lag_days": None,
                          "error": f"{type(exc).__name__}: {exc}"})

        # 裁決 2026-12-07：missing / error 不得讓原本有效的資料無聲消失
        if entry["status"] in ("missing", "error"):
            old = prev.get(name)
            if old:
                entry.update({
                    "payload": old["payload"],
                    "payload_origin": "last_known_good",
                    "payload_source_as_of": old.get("source_as_of"),
                    "payload_source_bundle_at": old.get("bundle_generated_at"),
                })
            else:
                entry.update({"payload": None, "payload_origin": "unavailable"})
        domains[name] = entry

        st = entry["status"]
        if st == "missing":
            alerts.append({"level": "warn", "domain": name, "code": "MISSING", "message": entry.get("error")})
        elif st == "error":
            alerts.append({"level": "alert", "domain": name, "code": "ERROR", "message": entry.get("error")})
        elif st == "stale":
            alerts.append({"level": "warn", "domain": name, "code": "STALE",
                           "message": f"來源日 {entry['source_as_of']}，落後 {entry['lag_days']} 天"})
        elif st == "expired":
            alerts.append({"level": "alert", "domain": name, "code": "EXPIRED",
                           "message": f"來源日 {entry['source_as_of']}，落後 {entry['lag_days']} 天"})

    # 跨 domain 一致性（只做提示，不改資料）
    dis = domains["dis"]
    if dis["status"] in ("ok", "stale") and (dis["payload"] or {}).get("status") == "BLOCKED":
        alerts.append({"level": "alert", "domain": "dis", "code": "MARKET_CONCLUSION_BLOCKED",
                       "message": "資料完整性 BLOCKED → 市場結論不得發布"
                                  f"（{', '.join((dis['payload'] or {}).get('reasons') or [])[:120]}）"})
    val = domains["valuation"]
    tot = ((val.get("payload") or {}).get("total")) or {}
    if (tot.get("diff_pct") or 0) <= -5:
        alerts.append({"level": "warn", "domain": "valuation", "code": "ESTIMATE_GAP",
                       "message": f"估值覆蓋差 {tot.get('diff_pct')}%（未覆蓋 {tot.get('uncovered_truth_twd')}）"})
    ver = domains["verifier"]
    vp = ver.get("payload") or {}
    if vp.get("fail_count"):
        alerts.append({"level": "alert", "domain": "verifier", "code": "VERIFIER_FAIL",
                       "message": f"驗證器 {vp.get('fail_count')} 項失敗"})

    ok_n = sum(1 for d in domains.values() if d["status"] == "ok")
    bundle = {
        "schema_version": SCHEMA_VERSION,
        "producer": PRODUCER,
        "bundle_generated_at": datetime.now(TZ).replace(microsecond=0).isoformat(),
        "bundle_date": ref.isoformat(),
        "summary": {
            "domains_total": len(ALLOWED_DOMAINS),
            "ok": ok_n,
            "stale": sum(1 for d in domains.values() if d["status"] == "stale"),
            "expired": sum(1 for d in domains.values() if d["status"] == "expired"),
            "missing_or_error": sum(1 for d in domains.values() if d["status"] in ("missing", "error")),
            "last_good_used": sum(1 for d in domains.values() if d.get("payload_origin") == "last_known_good"),
            "unavailable": sum(1 for d in domains.values() if d.get("payload_origin") == "unavailable"),
            "alert_count": len([a for a in alerts if a["level"] == "alert"]),
        },
        "domains": domains,
        "alerts": alerts,
        "excluded": [
            {"domain": "fund_nav_duplicate", "reason": "已由 valuation 涵蓋，不重複"},
            {"domain": "instrument_archive", "reason": "非儀表板需求，暫不顯示"},
            {"domain": "llm_cache", "reason": "含模型原始輸出，不發布"},
        ],
    }
    return bundle


# ────────────────────────── write ──────────────────────────
def _guard(bundle: dict) -> None:
    text = json.dumps(bundle, ensure_ascii=False)
    hits = [name for name, rx in _FORBIDDEN if rx.search(text)]
    if hits:
        raise ValueError(f"輸出含禁止樣式：{hits}")


def _atomic_write(path: str, text: str) -> str:
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".live_bundle.", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)          # 原子替換：舊檔在新檔完整寫入後才消失
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    h = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return h


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--out", default="data/live_bundle.json")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--now", default=None, help="以指定日期計算新鮮度（測試用）")
    args = ap.parse_args(argv)
    args.repo = os.path.abspath(args.repo)
    if not os.path.isdir(args.repo):
        print(f"❌ --repo 不存在：{args.repo}（拒絕以「全部缺檔」繼續寫出垃圾檔）", file=sys.stderr)
        return 4

    ref = date.fromisoformat(args.now) if args.now else None
    out = os.path.join(args.repo, args.out) if not os.path.isabs(args.out) else args.out
    prev = _load_prev(out)          # last-known-good：讀上一次成功的 bundle
    bundle = build(args.repo, ref, prev)
    try:
        _guard(bundle)
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 3

    text = json.dumps(bundle, ensure_ascii=False, indent=1, sort_keys=False)
    if args.dry_run:
        print(text)
        return 0

    hard_fail = bundle["summary"]["ok"] == 0 and bundle["summary"]["stale"] == 0
    if hard_fail:
        bad = os.path.join(os.path.dirname(os.path.abspath(out)), "live_bundle.failed.json")
        _atomic_write(bad, text)
        print(f"❌ 全部 domain 失敗（ok=0, stale=0）→ 不替換 {args.out}，另存 {bad}", file=sys.stderr)
        return 2

    sha = _atomic_write(out, text)
    receipt = {
        "schema_version": SCHEMA_VERSION,
        "path": os.path.relpath(out, args.repo),
        "sha256": sha,
        "bytes": len(text.encode("utf-8")),
        "written_at": datetime.now(TZ).replace(microsecond=0).isoformat(),
        "summary": bundle["summary"],
    }
    rpath = os.path.join(os.path.dirname(os.path.abspath(out)), "live_bundle.receipt.json")
    _atomic_write(rpath, json.dumps(receipt, ensure_ascii=False, indent=1))
    print(f"✅ {receipt['path']}  {receipt['bytes']:,}B  sha256={sha[:16]}…  "
          f"ok={receipt['summary']['ok']}/{receipt['summary']['domains_total']} "
          f"alert={receipt['summary']['alert_count']}")
    for a in bundle["alerts"]:
        print(f"   [{a['level']}] {a['domain']}: {a['code']} — {a['message']}")
    return 1 if receipt["summary"]["missing_or_error"] else 0


if __name__ == "__main__":
    sys.exit(main())
