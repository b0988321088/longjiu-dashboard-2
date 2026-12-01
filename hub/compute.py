#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""compute.py — 分析轉換層：由中樞資料重算財務指標（唯一計算點）

鐵則（政策，不得因資料更新而改變）
--------------------------------
1. 指定用途款 900,000 只扣一次：restricted 只在「總現金 → 可動用」扣一次，
   不得在乾粉、壓力測試、LTV 再各扣一次。
2. 生活底線 700,000 **含在可動用現金內**：可動用 = 總現金 − 指定用途款；
   乾粉 = 可動用 − 生活底線。生活底線不是另一筆現金。
3. 房地產與金融資產分開呈現，分母（配置比例）只用金融資產。
4. 資產／負債／淨值必須帶估值日期；估值日不一致時明確標記，不得混算成同日。
5. 投資凍結與買賣授權不因資料更新自動解除（compute 只讀，不寫任何授權狀態）。

差異分析鐵則
------------
與前一快照比較時，必須分成三類呈現，不得合成一個「賺賠」數字：
  market     市價變動（持有部位的價格變化）
  flow       實際現金流（外部資金流入／流出，如配息、房租、支出、借款撥入）
  correction 帳務修正（匯率口徑、錯誤重分類、補登）
"""
from __future__ import annotations

from typing import Any

# ── 政策常數（與 sot_targets 對齊；變更須走政策裁決，不得由匯入覆寫）──
RESTRICTED_DEBT_RESERVE_DEFAULT = 900_000.0
CASH_FLOOR_DEFAULT = 700_000.0

# 視為「金融資產」（配置分母）的類別鍵前綴
FINANCIAL_PREFIXES = ("asset.tw_stock", "asset.us_stock", "asset.fund", "asset.bond",
                      "asset.insurance", "asset.cash", "asset.gold")
# 房地產（不進金融資產分母）
REALESTATE_PREFIXES = ("asset.realestate",)
# 非現金金融類（金融資產 = 這裡的和 + 現金；分開是為了避免現金被算兩次）
FINANCIAL_PREFIXES_NON_CASH = ("asset.tw_stock", "asset.us_stock", "asset.fund",
                               "asset.bond", "asset.insurance", "asset.gold")


def _level_of(r: dict) -> int | None:
    """資料角色：0=明細、1=子小計、2=總計。None=未標。"""
    lv = r.get("level")
    return int(lv) if lv is not None else None


def _is_subtotal_key(key: str) -> bool:
    tail = key.rsplit(".", 1)[-1].lower()
    return "subtotal" in tail or "小計" in key


def _is_totalish_key(key: str) -> bool:
    """疑似總計鍵：subtotal／total／total_amount／grand_total 等命名。

    只用來偵測「無法判定歸屬」的情況，**不得**靠它猜誰包含誰。
    """
    tail = key.rsplit(".", 1)[-1].lower()
    return ("subtotal" in tail or "total" in tail or "grand" in tail
            or "小計" in key or "合計" in key)


def aggregate(recs: list[dict], prefix: str,
              total_key: str | None = None) -> tuple[float | None, str]:
    """把某前綴下的金額聚合成一個數字，並回傳無法計算的原因。

    B3 封閉式驗證（不確定即拒絕，絕不推定）：
      1. 非 TWD 幣別不得與 TWD 相加（無可靠匯率與換算日期時拒絕）。
      2. parent_key 指向不存在的節點 → 父子關係不完整 → 拒絕。
      3. 父子關係成環 → 拒絕。
      4. 只要有一個節點標了 level，就視為分層資料：全部節點都必須標 level；
         且每個 level=0 明細都必須被某個 level>=1 容器明確收養，
         否則歸屬不明 → 拒絕（避免小計與明細重複加總）。
      5. 容器節點必須等於其直接子項之和（遞迴對帳，容差 2 元）。
      6. 指定總計鍵存在時，它就是權威值；但未收養明細之和不得超過它。
         指定了卻找不到，而存在其他疑似總計鍵 → 拒絕（不猜）。
      7. 加總所有根節點；找不到根節點 → 回 None（不得回 0）。
    B1：完全沒有此類紀錄 → 回 None，**不得當 0**。
    """
    items = [r for r in recs
             if r["key"].startswith(prefix) and r.get("value_num") is not None]
    if not items:
        return None, f"無 {prefix}* 紀錄（缺資料，不得視為 0）"

    # 1) 幣別閘門
    bad_ccy = [r["key"] for r in items
               if (r.get("currency") or "").strip().upper() != "TWD"]
    if bad_ccy:
        return None, (f"{prefix} 含非 TWD 幣別（{', '.join(bad_ccy[:3])}）："
                      "無可靠匯率與換算日期，不得與 TWD 直接相加")

    keys = {r["key"] for r in items}
    val = {r["key"]: float(r["value_num"]) for r in items}
    lvl = {r["key"]: _level_of(r) for r in items}
    par = {r["key"]: r.get("parent_key") for r in items}

    # 2) 孤兒父節點
    for k in sorted(keys):
        p = par[k]
        if p and p not in keys:
            return None, (f"{k} 的 parent_key={p} 不在同一前綴內："
                          "父子關係不完整，拒絕計算")

    # 3) 成環偵測
    for k in sorted(keys):
        seen, cur = set(), k
        while cur:
            if cur in seen:
                return None, f"{k} 的 parent_key 鏈成環：父子關係不合法，拒絕計算"
            seen.add(cur)
            cur = par.get(cur)

    children: dict[str, list[str]] = {}
    for k in sorted(keys):
        p = par[k]
        if p:
            children.setdefault(p, []).append(k)
    containers = [k for k in keys if lvl[k] is not None and lvl[k] >= 1]
    hier = any(lvl[k] is not None for k in keys)

    # 4) 分層封閉驗證
    if hier:
        unlabeled = [k for k in keys if lvl[k] is None]
        if unlabeled:
            return None, (f"{prefix} 有節點標了 level 卻仍有 {len(unlabeled)} 筆未標"
                          f"（{', '.join(unlabeled[:3])}）：層級不明，拒絕計算")
        if containers:
            # 「歸屬不明」只在**同一個直接父路徑**下才有歧義：
            #   asset.cash.yushan 之於 asset.cash.banks_subtotal → 同層，無法判定是否被涵蓋 → 拒絕
            #   liability.pledge.loan 之於 liability.mortgage.total → 不同子樹，是獨立根 → 允許
            orphans: list[str] = []
            for k in sorted(keys):
                if lvl[k] != 0 or par[k]:
                    continue
                parent_path = k.rsplit(".", 1)[0]
                if any(c.rsplit(".", 1)[0] == parent_path for c in containers):
                    orphans.append(k)
            if orphans:
                return None, (f"{prefix} 有分層容器卻有 {len(orphans)} 筆同層明細未指定"
                              f"父節點（{', '.join(orphans[:3])}）：歸屬不明，"
                              "拒絕計算（避免小計與明細重複加總）")
    else:
        subs = [k for k in keys if _is_subtotal_key(k)]
        if subs:
            return None, (f"{prefix} 有小計命名卻全未標 level（{subs[0]}）："
                          "層級不明，拒絕計算")

    # 5) 遞迴對帳：容器 = 直接子項之和
    def _check(node: str, depth: int = 0) -> tuple[bool, str]:
        if depth > 20:
            return False, f"{node} 巢狀過深（>20 層）：拒絕計算"
        kids = children.get(node, [])
        if not kids:
            return True, ""
        s = sum(val[k] for k in kids)
        if abs(s - val[node]) > 2:
            return False, (f"{node} 宣告 {val[node]:,.0f} 與直接子項和 {s:,.0f} 不符："
                           "對帳失敗，拒絕計算")
        for k in kids:
            if lvl[k] is not None and lvl[k] >= 1:
                ok, why = _check(k, depth + 1)
                if not ok:
                    return False, why
        return True, ""

    for c in sorted(containers):
        ok, why = _check(c)
        if not ok:
            return None, why

    # 6) 指定總計鍵
    if total_key:
        if total_key in keys:
            tot = val[total_key]
            detail = sum(val[k] for k in keys
                         if k != total_key and lvl[k] == 0 and not children.get(k))
            if detail > tot + 2:
                return None, (f"{total_key} 宣告 {tot:,.0f} 小於未收養明細之和 "
                              f"{detail:,.0f}：明細未被總計涵蓋，拒絕計算")
            return tot, ""
        # 只有「同層且未被收養」的疑似總計鍵才算無法判定。
        # 子樹總計（如 liability.mortgage.total）在別的總計鍵不存在時可正常參與加總，
        # 但若同層有一筆沒掛父節點的明細，就無法確定它是否已含在該總計內 → 拒絕。
        suspicious = sorted(
            k for k in keys if _is_totalish_key(k)
            and any(other != k and not par[other]
                    and other.rsplit(".", 1)[0] == k.rsplit(".", 1)[0]
                    for other in keys))
        if suspicious:
            return None, (f"找不到指定總計鍵 {total_key}，而同層存在疑似總計鍵與未掛父的明細"
                          f"（{', '.join(suspicious[:3])}）：無法判定，拒絕計算")
    elif not hier:
        totalish = sorted(k for k in keys if _is_totalish_key(k))
        if totalish and len(keys) > 1:
            return None, (f"存在疑似總計鍵（{totalish[0]}）但有多筆未標層級："
                          "無法判定歸屬，拒絕計算")

    # 7) 根節點加總
    roots = [k for k in sorted(keys) if not par[k]]
    if not roots:
        return None, (f"{prefix} 找不到根節點（父子關係成環或全部被收養）："
                      "無法判定總額，拒絕計算（不得回 0）")
    return sum(val[k] for k in roots), ""


def _sum_ex(recs: list[dict], prefixes: tuple[str, ...]) -> tuple[float | None, list[str]]:
    """多前綴相加，**逐前綴獨立驗證**後才合併（不得把不同前綴混在一起加）。

    任一個前綴「有紀錄但拒絕計算」→ 整體回 None 並附原因（fail-closed）。
    全無資料 → None（不是 0）。
    """
    vals: list[float] = []
    whys: list[str] = []
    for p in prefixes:
        v, why = aggregate(recs, p)
        if v is None:
            if "無 " in why and "紀錄" in why:
                continue                      # 該前綴完全沒資料：跳過
            whys.append(why)                  # 有資料但拒絕：整體失敗
        else:
            vals.append(v)
    if whys:
        return None, whys
    if not vals:
        return None, []
    return sum(vals), []


def _sum(recs: list[dict], prefixes: tuple[str, ...]) -> float | None:
    """多前綴相加。全無資料回 None（不是 0）；有資料但拒絕計算亦回 None。"""
    return _sum_ex(recs, prefixes)[0]


def total_or_detail(recs: list[dict], prefix: str, total_key: str) -> tuple[float | None, str]:
    """總額優先加總（回傳 (值, 原因)）。缺資料回 None，不得回 0。"""
    return aggregate(recs, prefix, total_key)


def _by_prefix(recs: list[dict], prefixes: tuple[str, ...]) -> list[dict]:
    return [r for r in recs if any(r["key"].startswith(p) for p in prefixes)]


def cash_amount_ex(recs: list[dict]) -> tuple[float | None, str]:
    """現金總額唯一實作。回傳 (值, 原因)；缺資料回 None。

    規則：有 asset.cash.total 用它；否則以 aggregate 規則加明細，
    且**排除 restricted 子鍵**（restricted 是總額的一部分，不是額外一筆）。
    """
    cash = _by_prefix(recs, ("asset.cash",))
    if not cash:
        return None, "無 asset.cash* 紀錄（缺現金資料，不得視為 0）"
    total = next((r for r in cash if r["key"] == "asset.cash.total"), None)
    filtered = [r for r in cash if "restricted" not in r["key"]]
    if not filtered:
        return None, "現金只有 restricted（指定用途款）紀錄，無可計算的現金總額"
    # 一律走 aggregate：即使有 total 也要跟子項對帳（B3 對帳失敗必須拒絕）
    return aggregate(filtered, "asset.cash", "asset.cash.total")


def cash_amount(recs: list[dict]) -> float | None:
    return cash_amount_ex(recs)[0]


PEN_BUCKETS = [
    ("台股市值型", "allocation.bucket.tw_stock_penetrated"),
    ("美股市值型", "allocation.bucket.us_stock_penetrated"),
    ("防守型配息", "allocation.bucket.defensive_penetrated"),
    ("債券", "allocation.bucket.bond_penetrated"),
    ("現金", "allocation.bucket.cash_penetrated"),
    ("黃金", "allocation.bucket.gold_penetrated"),
]


def compute_penetrated(hub, snapshot_id: str) -> dict:
    """穿透口徑配置：與儀表板／滲透報表同口徑（含基金底層成分）。

    分母固定用 penetration.pct_denominator（total_assets 基準），不得改用
    direct 金融資產（兩者對「基金」的歸屬不同，換分母會讓六桶加總 ≠ 100%）。
    """
    denom = hub.value(snapshot_id, "allocation", "allocation.penetration_denominator")
    out: dict[str, dict] = {}
    total = 0.0
    for name, key in PEN_BUCKETS:
        v = hub.value(snapshot_id, "allocation", key)
        if v is None:
            out[name] = {"金額": None, "pct": None, "missing": True}
            continue
        v = float(v)
        total += v
        out[name] = {"金額": v, "pct": round(v / float(denom) * 100, 2) if denom else None}
    if denom:
        drift = round(total - float(denom))
        check = {"sum_buckets": round(total), "denominator": round(float(denom)),
                 "drift": drift, "ok": abs(drift) <= 2,
                 "note": "六桶加總應等於穿透分母（容差 2 元為四捨五入）"}
    else:
        check = {"sum_buckets": round(total), "denominator": None, "drift": None,
                 "ok": False, "note": "缺 penetration.pct_denominator，無法驗算"}
    return {"buckets": out, "denominator": round(float(denom)) if denom else None, "check": check}


def _r(v, nd: int = 0):
    """四捨五入；None 保持 None（缺資料不得變成 0）。"""
    return None if v is None else round(v, nd)


# 金融資產「必要類別」：缺任一即視為金融資產不完整，不得產出完整淨值
REQUIRED_ASSET_CLASSES = {
    "現金": ("asset.cash",),
    "證券": ("asset.tw_stock", "asset.us_stock"),
    "基金": ("asset.fund",),
    "保單": ("asset.insurance",),
}


def compute(hub, snapshot_id: str,
            restricted_default: float | None = None,
            floor_default: float = CASH_FLOOR_DEFAULT) -> dict:
    """由快照重算全部指標。

    B1：任何必要輸入缺失 → 對應指標回 None 並列 blockers，不得以 0 或預設值冒充。
    """
    snap = hub.get_snapshot(snapshot_id)
    all_recs = hub.load_records(snapshot_id)
    recs = [r for r in all_recs if r.get("value_num") is not None]
    missing: list[str] = []
    blockers: list[str] = []

    # B3 補強：分層資訊整體缺失（level 全 NULL）＝無法確認父子完整性。
    # 舊交付 DB 正是這個狀態，卻仍產生完整淨值與全綠規則（CIO blocking-4 的根因）。
    # 這裡不否決仍可確認的 total 值，但 blocker 必須出現，R7 不得亮綠。
    n_null = sum(1 for r in recs if _level_of(r) is None)
    if recs and n_null == len(recs):
        blockers.append(
            f"資料無分層資訊：{len(recs)} 筆紀錄 level 全為 NULL，"
            "無法確認父子完整性（此快照不得視為已驗證的分層資料）")

    # ── 現金分層 ─────────────────────────────────────────
    cash_total, cash_why = cash_amount_ex(recs)
    if cash_total is None:
        blockers.append(f"現金總額無法計算：{cash_why}")

    restricted_rec = next((r for r in recs
                           if r["key"].startswith("asset.cash") and "restricted" in r["key"]), None)
    if restricted_rec is not None:
        restricted = float(restricted_rec["value_num"])
    else:
        restricted = None
        blockers.append("缺指定用途款（asset.cash.restricted_*）："
                        "不得以 0 或呼叫端預設值代入（呼叫端預設不得冒充資料）")

    floor_rec = next((r for r in recs
                      if r["key"].startswith(("risk_policy", "asset.cash"))
                      and ("cash_floor" in r["key"] or "生活底線" in r["key"])), None)
    floor = float(floor_rec["value_num"]) if floor_rec else floor_default
    if floor_rec is None:
        missing.append(f"risk_policy.cash_floor（政策預設 {floor_default:,.0f}；生活底線屬政策值）")

    # 鐵則 1／2：restricted 只扣一次；floor 含在可動用內
    if cash_total is not None and restricted is not None:
        unrestricted = cash_total - restricted
        dry_powder = unrestricted - floor
        if dry_powder < 0:
            missing.append(f"乾粉為負（{dry_powder:,.0f}）：可動用低於生活底線")
    else:
        unrestricted = dry_powder = None

    # ── 金融資產 vs 房地產（鐵則 3）─────────────────────
    present = {name: bool(_by_prefix(recs, pref))
               for name, pref in REQUIRED_ASSET_CLASSES.items()}
    lacking = [k for k, v in present.items() if not v]
    financial_complete = not lacking
    if lacking:
        blockers.append(f"金融資產缺必要類別：{', '.join(lacking)}（不得產出完整金融資產與淨值）")

    non_cash, nc_why = _sum_ex(recs, FINANCIAL_PREFIXES_NON_CASH)
    if nc_why:
        blockers.extend(f"金融資產無法計算：{w}" for w in nc_why)
    if non_cash is None and cash_total is None:
        financial = None
    else:
        financial = (non_cash or 0.0) + (cash_total or 0.0)

    realestate, re_why = _sum_ex(recs, REALESTATE_PREFIXES)
    if re_why:
        blockers.extend(f"房地產無法計算：{w}" for w in re_why)
    if realestate is None:
        missing.append("asset.realestate*（無房地產紀錄；不影響金融資產淨值）")

    liabilities, liab_why = total_or_detail(recs, "liability.", "liability.total")
    if liabilities is None:
        blockers.append(f"負債無法計算：{liab_why}")

    # 淨值：必要輸入缺 → None（B1 核心）
    can_net = (financial is not None and financial_complete and liabilities is not None)
    net_worth_financial = (financial - liabilities) if can_net else None
    net_worth_total = (financial + realestate - liabilities) if (can_net and realestate is not None) else None
    net_worth = net_worth_total

    denom = financial if (financial and financial_complete) else None

    # ── 配置比例（分母＝金融資產）────────────────────────
    alloc_keys = [
        ("台股市值型", ("asset.tw_stock",)),
        ("美股市值型", ("asset.us_stock",)),
        ("基金", ("asset.fund",)),
        ("債券", ("asset.bond",)),
        ("保單", ("asset.insurance",)),
        ("現金", ("asset.cash",)),
        ("黃金", ("asset.gold",)),
    ]
    alloc = {}
    for name, pref in alloc_keys:
        if pref == ("asset.cash",):
            v = cash_total
            has = v is not None
        else:
            matched = _by_prefix(recs, pref)
            has = bool(matched)
            v = _sum(recs, pref)
        if has and v is not None:
            alloc[name] = {"金額": _r(v), "pct": _r(v / denom * 100, 2) if denom else None}
        else:
            alloc[name] = {"金額": None, "pct": None, "missing": True}
            missing.append(f"配置桶「{name}」無資料來源")

    # ── 質押 LTV ────────────────────────────────────────
    pledge_loan = _sum(recs, ("liability.pledge",))
    pledge_pool = hub.value(snapshot_id, "allocation", "pledge_pool_value", None)
    pledge_pool = float(pledge_pool) if pledge_pool is not None else None
    ltv = round(pledge_loan / pledge_pool * 100, 2) if (pledge_loan and pledge_pool) else None
    if pledge_pool is None:
        missing.append("allocation.pledge_pool_value（質押池值缺資料；LTV 不推估）")

    income = _sum(recs, ("cashflow.income",))
    expense = _sum(recs, ("cashflow.expense",))

    as_ofs = sorted({r["as_of"] for r in recs})
    if len(as_ofs) > 1:
        missing.append(f"快照內存在 {len(as_ofs)} 個不同 as_of（{', '.join(as_ofs[:4])}）："
                       "比例與淨值屬跨日混算，解讀時須標記")

    pen = compute_penetrated(hub, snapshot_id)

    return {
        "snapshot_id": snapshot_id,
        "as_of": snap["as_of"],
        "status": snap["status"],
        "record_count": len(recs),
        "cash": {
            "總現金": _r(cash_total),
            "指定用途款": _r(restricted),
            "可動用": _r(unrestricted),
            "生活底線": _r(floor),
            "乾粉": _r(dry_powder),
            "_derivation": "可動用＝總現金−指定用途款；乾粉＝可動用−生活底線（指定款只扣一次）",
            "_null_means": "None＝該輸入缺資料，不是 0",
        },
        "assets": {
            "金融資產": _r(financial),
            "房地產": _r(realestate),
            "合計": _r((financial + realestate) if (financial is not None and realestate is not None) else None),
            "complete": financial_complete,
            "lacking_classes": lacking,
        },
        "liabilities": _r(liabilities),
        "net_worth": _r(net_worth),
        "net_worth_caliber": "含房地產（＝金融資產＋房地產−負債）",
        "net_worth_financial": _r(net_worth_financial),
        "net_worth_financial_caliber": "金融資產淨值（＝金融資產−負債；不含房地產，可為負）",
        "net_worth_total": _r(net_worth_total),
        "net_worth_note": ("兩個口徑不得混用；任一為 None 表示必要輸入缺資料，"
                           "不得解讀為 0 或沿用舊值"),
        "allocation": alloc,
        "allocation_caliber": "direct（只算直接持有；與報表的穿透口徑不同，勿混用）",
        "allocation_penetrated": pen["buckets"],
        "allocation_penetrated_denominator": pen["denominator"],
        "allocation_penetrated_check": pen["check"],
        "allocation_denominator": _r(denom),
        "pledge": {"借款": _r(pledge_loan), "池值": _r(pledge_pool), "LTV_pct": ltv},
        "cashflow": {"收入": _r(income), "支出": _r(expense),
                     "淨流": _r((income - expense) if (income is not None and expense is not None) else None)},
        "as_of_span": as_ofs,
        "missing": missing,
        "blockers": blockers,
        "computable": not blockers,
        "policy": {"restricted": restricted, "floor": floor,
                   "frozen_state_readonly": True,
                   "note": "本函式只讀；投資凍結與買賣授權不因資料更新改變"},
    }


MARKET_PREFIX = ("asset.tw_stock", "asset.us_stock", "asset.fund", "asset.bond",
                 "asset.insurance", "asset.gold", "asset.realestate")
FLOW_PREFIX = ("cashflow.",)
LIABILITY_PREFIX = ("liability.",)


def _classify(key: str, raw: dict | None) -> str:
    """三分類：market / flow / correction。raw.kind 可人工覆寫。"""
    if raw and raw.get("kind") in ("market", "flow", "correction"):
        return raw["kind"]
    if key.startswith(FLOW_PREFIX):
        return "flow"
    if key.startswith(LIABILITY_PREFIX):
        return "flow"          # 借款增減屬資金流入，不是賺賠
    if key.startswith(MARKET_PREFIX):
        return "market"
    return "correction"


def diff(hub, prev_id: str, cur_id: str) -> dict:
    """兩快照差異，強制三分解。不得合成單一損益數字。"""
    a = {f"{r['category']}.{r['key']}": r for r in hub.load_records(prev_id)}
    b = {f"{r['category']}.{r['key']}": r for r in hub.load_records(cur_id)}
    buckets = {"market": [], "flow": [], "correction": []}
    for k in sorted(set(a) | set(b)):
        ra, rb = a.get(k), b.get(k)
        if ra and rb and ra.get("value_num") is not None and rb.get("value_num") is not None:
            d = float(rb["value_num"]) - float(ra["value_num"])
        elif ra and not rb:
            d = -float(ra["value_num"] or 0)
        elif rb and not ra:
            d = float(rb["value_num"] or 0)
        else:
            continue
        if abs(d) < 0.5:
            continue
        # 用 record 原始 key 判斷類別（k 帶 category 前綴，會讓 startswith 全部失配）
        kind = _classify((rb or ra)["key"], (rb or ra).get("raw"))
        buckets[kind].append({"key": k, "delta": round(d),
                              "from": ra.get("value") if ra else None,
                              "to": rb.get("value") if rb else None,
                              "as_of_prev": ra["as_of"] if ra else None,
                              "as_of_cur": rb["as_of"] if rb else None,
                              "source": (rb or ra)["source"]})
    totals = {k: round(sum(x["delta"] for x in v)) for k, v in buckets.items()}
    return {
        "prev": prev_id, "cur": cur_id,
        "market": {"total": totals["market"], "items": buckets["market"]},
        "flow": {"total": totals["flow"], "items": buckets["flow"]},
        "correction": {"total": totals["correction"], "items": buckets["correction"]},
        "net_change": round(sum(totals.values())),
        "rule": "三類分開呈現：市價變動／實際現金流／帳務修正。不得相加成單一損益。",
    }


def check_rules(metrics: dict) -> list[dict]:
    """以政策規則檢查計算結果。

    B1：必要輸入為 None 時一律 NOT_VERIFIED（不得因為「無法比較」而回 ok=True）。
    """
    out: list[dict] = []

    def rec(rid, state, msg):
        out.append({"id": rid, "ok": state == "PASS", "state": state, "msg": msg})

    c = metrics["cash"]
    need_cash = (c.get("可動用"), c.get("指定用途款"), c.get("總現金"))
    if any(v is None for v in need_cash):
        rec("R1", "NOT_VERIFIED", "現金三數有一為 None（缺資料），無法驗證指定款是否只扣一次")
    elif abs((c["可動用"] + c["指定用途款"]) - c["總現金"]) > 1:
        rec("R1", "FAIL", "可動用＋指定用途款 ≠ 總現金（指定款重複扣除或漏扣）")
    else:
        rec("R1", "PASS", "指定用途款只扣一次")

    if c.get("可動用") is None or c.get("乾粉") is None:
        rec("R2", "NOT_VERIFIED", "可動用或乾粉為 None（缺資料）")
    elif abs((c["可動用"] - c["生活底線"]) - c["乾粉"]) > 1:
        rec("R2", "FAIL", "乾粉 ≠ 可動用−生活底線")
    else:
        rec("R2", "PASS", "乾粉＝可動用−生活底線（底線含在可動用內）")

    fin = metrics["assets"].get("金融資產")
    denom = metrics.get("allocation_denominator")
    if fin is None or denom is None:
        rec("R3", "NOT_VERIFIED", "金融資產或配置分母為 None，無法驗證房地產是否混入")
    elif abs(fin - denom) > 1:
        rec("R3", "FAIL", "配置分母 ≠ 金融資產（房產被混入）")
    else:
        rec("R3", "PASS", "房地產未混入配置分母")

    if len(metrics["as_of_span"]) > 1:
        rec("R4", "FAIL", f"估值日不一致（{len(metrics['as_of_span'])} 個）")
    else:
        rec("R4", "PASS", f"估值日一致（{metrics['as_of_span'][0] if metrics['as_of_span'] else '無'}）")

    rec("R5", "PASS", "凍結／授權未由本次計算變更（compute 為唯讀）")

    nwf, nwt = metrics.get("net_worth_financial"), metrics.get("net_worth_total")
    if nwf is None or nwt is None:
        rec("R6", "NOT_VERIFIED",
            "淨值口徑為 None（必要輸入缺資料）：不得對外呈現單一淨值")
    else:
        rec("R6", "PASS", f"淨值雙口徑併列（金融資產淨值 {nwf:,}／含房地產淨值 {nwt:,}）")

    # R7（新增）：必要輸入完整性 — 缺資料時不得視為通過
    blockers = metrics.get("blockers") or []
    if blockers:
        rec("R7", "FAIL", f"必要輸入缺 {len(blockers)} 項：" + "；".join(blockers[:3]))
    elif not metrics["assets"].get("complete", False):
        rec("R7", "FAIL", "金融資產類別不完整")
    else:
        rec("R7", "PASS", "必要輸入完整（現金／證券／基金／保單／負債齊備）")
    return out
