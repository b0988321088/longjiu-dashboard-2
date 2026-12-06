#!/usr/bin/env python3
"""龍九資產統一更新入口。"""
import json, sys
from pathlib import Path
from datetime import date
from sot_targets import defensive_caliber  # INC-201：防守合併口徑（SoT 門檻）單一入口

# 2026-12-02：資料根改由 data_root 單一解析（fail-closed）。
# 舊行為「BASE 下找不到 snapshot.json 就退回正式路徑」會讓 clone／子目錄執行時把寫入導向正式區
# （2026-12-02 越權寫入事故根因之一）→ 已移除；未設 LONGJIU_BASE 且非正式區即直接失敗。
import data_root as _data_root  # noqa: E402
BASE = _data_root.BASE
SNAP = BASE / "snapshot.json"
DB = BASE / "dragon_assets.db"
HIST = BASE / "asset_diff_history.json"
# 確保 BASE 在 Python 路徑中（給 cron no_agent 用）
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
TODAY = date.today().isoformat()

def load_json(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))
def save_json(p, d):
    Path(p).write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

def _fv(v):
    """Extract numeric value from snapshot fund entry (may be int or dict)."""
    return v["value"] if isinstance(v, dict) else (v if isinstance(v, (int,float)) else 0)


def calc_penetration(cash, ins, sec, funds, bond_portion=None, fund_ratios=None, snap=None):
    _fj = int((snap or {}).get("firstjin_detail", {}).get("base_value_before_dividend")
              or (snap or {}).get("firstjin_current_value")
              or (snap or {}).get("firstjin_fl65_current_value") or 0)   # 2026-10-10：移除寫死退路 1,958,980
    _fjd = (snap or {}).get("firstjin_detail", {})
    _cf_ratios = (_fjd.get("current_fund") or {}).get("穿透比率", {}) or {}
    _fj_eq_r = float(_cf_ratios.get("股票", 0.55))
    _fj_br_r = float(_cf_ratios.get("債券", 0.40))
    _fj_bond = round(_fj * _fj_br_r)
    _fj_eqv = round(_fj * _fj_eq_r)

    _TECH = {"貝萊德世界科技": 1.0, "貝萊德科技": 1.0, "009824": 1.0, "00924": 1.0, "台新美日台半導體": 0.90,
             "富達全球動能多元": 0.35, "安聯AI收益成長": 0.35, "聯博美國成長": 0.40, "安聯收益成長": 0.20,
             "摩根JPM": 0.15, "摩根多重收益": 0.15, "PIMCO收益增長": 0.20, "M&G入息": 0.15, "聯博全球多元收益": 0.15,
             "貝萊德世界黃金基金A10美元(總報酬穩定配息)": 0, "貝萊德世界健康科學基金A10美元(總報酬穩定配息)": 0.30, "00646": 0.32, "009823": 0.32,
             # 2026-09-12 修正（使用者裁示「穿透要貼合實際」）：B11 科技比原為 0.65（未經證實，
             # 等效於把 B11 當科技基金，且與 65% 權益比重複相乘 → 科技曝險被高估約 130 萬）。
             # 改 0.25 = 對齊 MSCI World 資訊科技 ~26% 基準（暫用值，待國泰官方月報成分坐實）。
             "貝萊德智慧數據收益成長B11": 0.25}

    def _match_fund_key(_full_name, _lookup_dict):
        """模糊匹配基金名稱"""
        for _k in _lookup_dict:
            if _k in _full_name:
                return _k
        return None

    # ── 2026-12-06：科技比重改「有據優先」──────────────────────────────
    # 摩根多重收益／安聯收益成長／M&G 入息原用 _TECH 的假設值（0.15/0.20/0.15），
    # 使用者 2026-12-06 要求核對「摩根的輝達比例」→ 補入 MoneyDJ 持股明細。
    # 規則：data/fund_holdings.json 的 分類.科技比重 是證據來源，_TECH 降為退路；
    # 有證據就用證據，避免「假設值冒充真值」。
    def _load_tech_evidence() -> dict:
        try:
            _fh = json.loads((BASE / "data" / "fund_holdings.json").read_text(encoding="utf-8")).get("holdings") or {}
        except Exception:
            return {}
        _out = {}
        for _k, _v in _fh.items():
            _w = (_v.get("分類") or {}).get("科技比重")
            _keys = [(_v.get("match") or {}).get("key") or _k] + list(_v.get("別名") or [])
            if _w is None:
                continue
            for _kk in _keys:
                if not _kk:
                    continue
                try:
                    _out[str(_kk)] = float(_w)
                except (TypeError, ValueError):
                    pass
        return _out

    _TECH_EVID = _load_tech_evidence()

    def _tr(_fn):
        _ev = _match_fund_key(_fn, _TECH_EVID)
        if _ev:
            return _TECH_EVID[_ev]
        _matched_key = _match_fund_key(_fn, _TECH)
        return _TECH.get(_matched_key, 0.15) if _matched_key else 0.15

    # 新增黃金和健康基金的累積變數（衛星：避險桶，不屬美股主桶）
    _fund_gold = 0
    _fund_health = 0
    _sat_tech = 0
    # ── 2026-10-07 使用者裁示（元大台灣高股息分類修正）──────────────────────
    # 保單基金穿透原本只拆「債券比」，其餘權益部位一律灌進美股桶
    # （us = 證券美股 + ins_eq + 基金美股 − 衛星）→ 台幣計價、成分純台股的保單基金
    # （元大台灣高股息優質龍頭基金-新台幣(B)配息）被算成美股；且 _TECH 查不到名稱時
    # 吃 0.15 預設 → 美股科技被虛灌（實測 380,553 進美股桶、科技 +57,083）。
    # 官方真值（2026/08/31 MoneyDJ/投信揭露）：台灣 91.24%／國外 0.00%（北美 0）。
    # 修法：名稱對到台股／防守籃的保單基金，權益部位改記 _ins_def_eq／_ins_tw_eq，
    # 自 ins_eq（＝美股桶）移出，且科技貢獻 0。關鍵字表與 funds_breakdown 分支一致。
    _INS_EQ_DEF = ("元大台灣高股息", "台中銀台灣優息", "國泰台灣高股息", "高股息ETF連結")
    _INS_EQ_TW = ("0050連結", "統一奔騰", "路博邁台灣5G", "路博邁5G", "安聯台灣科技", "元大台灣卓越50")
    fv = {}        # 保單基金 {名稱: 市值}（各分支共用；供權益桶分流）
    _br_eff = {}   # 生效的債券比對照表（同上）

    if bond_portion is not None:
        ins_bonds = int(bond_portion)
        ins_eq = int(ins) - int(bond_portion) - _fj
    elif fund_ratios:
        # 從 snapshot 動態讀取保險基金市值
        if snap:
            _a = snap.get("insurance_breakdown", {}).get("policy_a_funds", {})
            _b = snap.get("insurance_breakdown", {}).get("policy_b_funds", {})
            fv = {}
            for k in list(dict.fromkeys(list(_a.keys()) + list(_b.keys()))):
                fv[k] = _fv(_a.get(k, 0)) + _fv(_b.get(k, 0))
        else:
            fv = {"安聯收益成長": 1_220_722, "M&G入息": 1_069_377, "安聯AI收益成長": 885_569, "貝萊德科技A10": 1_833_036, "PIMCO收益增長": 2_636_319}
        
        ins_bonds_calculated = 0
        ins_tech_calculated = 0
        
        for n in fv:
            _br_eff = fund_ratios
            _br_ratio = fund_ratios.get(_match_fund_key(n, fund_ratios), 0)
            ins_bonds_calculated += round(fv[n] * _br_ratio)

            # 2026-10-07：台股／防守籃保單基金（元大高股息…）不得計入美股科技
            _tech_ratio = 0 if any(_k in n for _k in _INS_EQ_DEF + _INS_EQ_TW) \
                else _tr(n)   # 2026-12-06：證據優先（fund_holdings 分類.科技比重），_TECH 僅退路
            ins_tech_calculated += round(fv[n] * _tech_ratio)

            if "黃金基金" in n or "黃金" in n:
                _fund_gold += fv[n]
                _sat_tech += round(fv[n] * _tech_ratio)
            elif "健康科學基金" in n or "健康科學" in n:
                _fund_health += fv[n]
                _sat_tech += round(fv[n] * _tech_ratio)
        
        ins_bonds = ins_bonds_calculated
        ins_tech = ins_tech_calculated
        ins_eq = int(ins) - ins_bonds - _fj
    else:
        # 從 snapshot 動態讀取 + 預設債券比率（安聯收益35%, M&G 55%, AI收益50%）
        if snap:
            _a = snap.get("insurance_breakdown", {}).get("policy_a_funds", {})
            _b = snap.get("insurance_breakdown", {}).get("policy_b_funds", {})
            fv = {}
            for k in list(dict.fromkeys(list(_a.keys()) + list(_b.keys()))):
                fv[k] = _fv(_a.get(k, 0)) + _fv(_b.get(k, 0))
            _br = {"安聯收益成長": 0.35, "M&G入息": 0.55, "安聯AI收益成長": 0.50, "PIMCO收益增長": 0.48, "摩根": 0.45,
                   "貝萊德世界黃金基金A10美元(總報酬穩定配息)": 0, "貝萊德世界健康科學基金A10美元(總報酬穩定配息)": 0,
                   "第一金FA81（聯博-全球多元收益基金 AD月配級別美元…）": 0.61}
            # ⚠️ 2026-09-15（INC-186）：原 key「摩根JPM多重收益」永不匹配 — 保單內實際基金名為
            # 「摩根投資基金 - 多重收益基金 - JPM多重收益(美元對沖) - A股(穩定月配)」，不含該字串
            # → 該檔（A+B 合計 2,296,489）債券比被算成 0，債券低估 103 萬、美股虛胖 103 萬。
            # 比率對齊 fund_components_09 真值：摩根多重收益 股 0.55 / 債 0.45（與第一金 FJXX 同口徑）。
            
            ins_bonds_calculated = 0
            ins_tech_calculated = 0

            for n in fv:
                _br_eff = _br
                _br_ratio = _br.get(_match_fund_key(n, _br), 0)
                ins_bonds_calculated += round(fv[n] * _br_ratio)

                # 2026-10-07：台股／防守籃保單基金（元大高股息…）不得計入美股科技
                _tech_ratio = 0 if any(_k in n for _k in _INS_EQ_DEF + _INS_EQ_TW) \
                    else _tr(n)   # 2026-12-06：證據優先（fund_holdings 分類.科技比重），_TECH 僅退路
                ins_tech_calculated += round(fv[n] * _tech_ratio)

                if "黃金基金" in n or "黃金" in n:
                    _fund_gold += fv[n]
                    _sat_tech += round(fv[n] * _tech_ratio)
                elif "健康科學基金" in n or "健康科學" in n:
                    _fund_health += fv[n]
                    _sat_tech += round(fv[n] * _tech_ratio)
            
            ins_bonds = ins_bonds_calculated
            ins_tech = ins_tech_calculated
        else:
            ins_bonds = round(2_780_466*0.35 + 3_136_436*0.55 + 902_679*0.50)
            ins_tech = round(2_780_466*0.16 + 3_136_436*0.07 + 902_679*0.35)
        ins_eq = int(ins) - ins_bonds - _fj
    # ── 保單權益桶分流（2026-10-07 裁示）：台股／防守籃的保單基金權益部位自美股桶移出 ──
    _ins_def_eq = 0
    _ins_tw_eq = 0
    for _n in fv:
        _r_ins = (float(_br_eff.get(_match_fund_key(_n, _br_eff), 0) or 0) if _br_eff else 0.0)
        _eq_ins = fv[_n] - round(fv[_n] * _r_ins)
        if any(_k in _n for _k in _INS_EQ_DEF):
            _ins_def_eq += _eq_ins
        elif any(_k in _n for _k in _INS_EQ_TW):
            _ins_tw_eq += _eq_ins
    if _ins_def_eq or _ins_tw_eq:
        print(f"  保單權益分流：防守 {_ins_def_eq:,}／台股 {_ins_tw_eq:,}（自美股桶移出，非美股部位）")
    # 分類基金（鉅亨基金帳戶）— 支援扁平 {name: val} 或嵌套 {群組: {name: val}}
    _fund_tw = _fund_us = _fund_def = _fund_us_tech = _fund_cash = _fund_bonds = 0
    _fb = (snap or {}).get("funds_breakdown", {})
    _fb_flat = {}
    for _fn, _fval in _fb.items():
        if isinstance(_fval, dict):
            for _sn, _sv in _fval.items():
                if _sn in ("小計", "匯率調整", "note") or not isinstance(_sv, (int, float)):
                    continue
                _fb_flat[_sn] = _sv
        elif isinstance(_fval, (int, float)):
            # 2026-10-18（使用者核准施工；台股桶對帳工單）：頂層「通路小計」列
            #   （例：一般申購_平台小計 389,525）是平台畫面的彙總，不是持股；舊寫法只跳過
            #   鍵名恰為「小計」者 → 小計被當成一檔基金走 else 分支進台股桶，同時其成分
            #   明細也在 → 基金分類合計超出 fund_market_value 388,937（>0.1%）→ 觸發
            #   全基金等比縮放 ×0.9703，五桶一起被扭曲（台股被虛增 360,330）。
            #   修法：鍵名含「小計」一律視為彙總列，不進展平表（不改任何真值欄位）。
            if "小計" in str(_fn):
                continue
            _fb_flat[_fn] = _fval
    for _fn, _fval in _fb_flat.items():
        # 2026-08-21 成分穿透：富達（股80.75/債14.03/現5.21，月報 2026/6/30）與
        # 聯博全球多元收益（股55/債40/現5，估計待月報）拆股債現，不再整筆丟單一桶
        if "富達全球動能多元" in _fn:
            # 成分穿透（月報 2026/6/30）：股 80.75 / 債 14.03 / 現 5.21
            # ⚠️ 2026-08-21：基金內部現金 5.21% 併入美股（85.96%），不進現金桶 — 避免污染「現金/安全網」
            _fund_us += round(_fval * 0.8075) + round(_fval * 0.0521)
            _fund_bonds += round(_fval * 0.1403)
            _fund_cash += 0
            _fund_us_tech += round(_fval * 0.8075 * _tr(_fn))
        elif "聯博全球多元收益" in _fn:
            # 8/24 月報真值（使用者提供 PDF）：股票 34.63% + 其他 4.00%（選擇權策略）= 38.63% 權益；債券 61.37%
            # 前5大持股全科技 8.03%（NVDA2.28+AAPL2.00+GOOGL1.60+AVGO1.15+MSFT1.00）→ 科技保守估 10%
            # ⚠️ AD 月配級別配息來源可能為本金；信評 BB+B = 46.7% 高收益債
            _fund_us += round(_fval * 0.3863)
            _fund_bonds += round(_fval * 0.6137)
            _fund_cash += 0
            _fund_us_tech += round(_fval * 0.10)
        elif "貝萊德智慧數據收益成長基金B11美元" in _fn or "貝萊德智慧數據收益成長" in _fn:
            # 2026-09-13 使用者核定（INC-165）：B11 = BlackRock BGF Systematic Global Income & Growth Fund B11 USD
            # 官方基本資料＝全球型／平衡型(balance)／RR3／月配／美元 → 不得當「美股市值型成長」部位計超配。
            # 成分單一口徑 = 官方月報 funds_breakdown 國泰直購 components.asset_class：股 62.58 / 債 32.65 / 現 4.77
            # 分類：權益部位＋內部現金 → 防守型配息桶（RR3 收益型）｜債券部位 → 債券桶
            # ⚠️ 內部現金不得進現金桶（8/21 裁示）；現金桶為餘數法 → 若丟進 _fund_cash 就會被算成現金
            _b11_eq, _b11_br, _b11_cs = 0.6258, 0.3265, 0.0477
            _fund_def += round(_fval * _b11_eq) + round(_fval * _b11_cs)
            _fund_bonds += round(_fval * _b11_br)
            _fund_cash += 0
            _fund_us_tech += round(_fval * _b11_eq * 0.25)  # 科技佔權益部位約 25%（對齊 MSCI World IT 基準）
            # ⚠️ 2026-09-15 移除幽靈扣減「_fund_us -= _fval」（INC-186）：
            # B11 已在本分支分派到 _fund_def/_fund_bonds，從未進入 _fund_us（本分支在「貝萊德」
            # 分支之前，elif 鏈不會再往下走）→ 扣減造成基金明細加總 764 萬 vs fund_market_value
            # 1,263 萬（差 498 萬）→ 觸發下方縮放防呆 ×1.652，台/美/防/債/金/健全部被灌大
            # （現金為餘數法不受影響）→ 債券假超標 199 萬、美股假低配 20pp（9/13 真值 44.8 vs 9/14 假 24.7）。
            # 回歸 INC-165 原意：B11 只要不進美股桶即達標，無需扣減。
        elif any(_k in _fn for _k in ["台中銀台灣優息", "國泰台灣高股息", "元大台灣高股息", "高股息ETF連結"]):
            _fund_def += _fval
        elif any(_k in _fn for _k in ["台新美日台", "貝萊德", "安聯AI", "聯博", "摩根", "M&G", "安聯收益成長", "投資型保單"]):
            _fund_us += _fval
            _fund_us_tech += _fval * _tr(_fn)
        elif any(_k in _fn for _k in ["0050連結", "統一奔騰", "安聯台灣科技", "路博邁台灣5G", "路博邁5G"]):
            _fund_tw += _fval
        elif "貨幣" in _fn:
            _fund_cash += _fval
        else:
            _fund_tw += _fval
    _SEC_TW = {"0050", "006208", "009816"}
    _SEC_US = {"00646", "009823", "009824", "00924"}
    _SEC_DEF = {"00713", "00878", "0056", "00919", "00918", "00888"}
    _SEC_BOND = {"00983D"}
    sec_tw = sec_us = sec_def = sec_bond = sec_us_tech = 0
    _sec_holdings = (snap or {}).get("securities", {}).get("holdings", [])
    if _sec_holdings:
        for h in _sec_holdings:
            _t = h.get("ticker", "")
            _v = h.get("shares", 0) * h.get("price", 30)
            if _t in _SEC_DEF:
                sec_def += _v
            elif _t in _SEC_BOND:
                sec_bond += _v
            elif _t in _SEC_US:
                sec_us += _v
                _SEC_TECH = {"00646": 0.32, "009823": 0.32, "009824": 1.0, "00924": 1.0}
                sec_us_tech = sec_us_tech + _v * _SEC_TECH.get(_t, 0.30)
            else:
                sec_tw += _v
        _sec_sum = sec_tw + sec_us + sec_def + sec_bond
        if _sec_sum > 0 and sec > 0 and abs(_sec_sum - sec) / sec > 0.02:
            _k = sec / _sec_sum
            sec_tw, sec_us, sec_def, sec_bond = (round(sec_tw * _k), round(sec_us * _k),
                                                 round(sec_def * _k), round(sec_bond * _k))
    else:
        sec_tw = sec
    ins_eq += _fj_eqv
    ins_bonds += _fj_bond
    # 2026-12-06：第一金已 100% 轉入摩根多重收益（FJXX），先前只計權益、未計科技，
    # 科技曝險少算約 18 萬 → 科技比照 fund_holdings 證據（找不到就不計，不猜）。
    _fj_tech_name = ((_fjd.get("current_fund") or {}).get("name") or "")
    if _fj_tech_name:
        ins_tech += round(_fj * _tr(_fj_tech_name))   # 科技比重以「基金規模」為分母，故乘 _fj 非權益部位
    # 衛星（黃金/健康基金）在保單內、債券比 0 → 落在 ins_eq（美股主桶）；但現金
    # 餘數法已排除衛星（見 c = total - (tw+us+def+bond+衛星)）→ 若不同步從美股
    # 扣回，衛星被雙重扣除（2026-09-03 實證：908,606 蒸發 → 五桶≠總資產、
    # 美股虛胖 48.0% / 現金虛瘦 19.5%）。衛星為獨立避險桶，不屬美股。
    _satellite = round(_fund_gold) + round(_fund_health)
    tw = sec_tw + _fund_tw + _ins_tw_eq
    us = sec_us + (ins_eq - _ins_def_eq - _ins_tw_eq) + _fund_us - _satellite
    # 2026-09-29 使用者核准（restricted 隔離）：指定用途現金（質押撥款待清償 590 萬）
    # 不屬配置資產 → 從「現金桶（餘數法）」與分母同步扣除，避免桶位假超標觸發自動減碼。
    # 真值來源＝snapshot.restricted_cash（禁寫死）；清償入帳後歸零即自動解除。
    from sot_targets import restricted_cash as _rst_fn   # 單一實作（CIO minor3）
    _rst = _rst_fn(snap)
    # 2026-12-01 使用者裁決（配置政策升級）：現金桶改總現金口徑「含」指定用途款 →
    # total 不再扣 _rst。若仍扣，餘數法會算出 c＝可動用、在途變成 -900,000，
    # 而 build_penetration_report 把在途加回分母 → 分母短少 900,000、全桶 % 被灌高
    # （實測台股 13.1／美股 38.3／現金 8.2，加總 103.6%）。
    total = cash + ins + sec + funds
    # 2026-09-29 CIO 審查必修1：百分比／缺口／alert 一律用「總資產」口徑（含指定用途款）為分母，
    # 與 build_penetration_report 同分母；只有現金桶本身扣掉指定用途款 → 僅現金 % 變動（2.6%），
    # 其餘四桶 6.4/32.2/14.1/23.4 不變。原寫法誤用扣款後分母 → alert 印出 7.8/39.5/28.7 的舊口徑。
    _total_pct = cash + ins + sec + funds
    def_v = sec_def + _fund_def + _ins_def_eq
    bond_v = sec_bond + ins_bonds + _fund_bonds
    _fund_sum = _fund_tw + _fund_us + _fund_def + _fund_cash + _fund_bonds
    if _fund_sum > 0 and funds > 0 and abs(_fund_sum - funds) / funds > 0.001:
        _fk = funds / _fund_sum
        _fund_tw, _fund_us, _fund_def, _fund_bonds = (round(_fund_tw * _fk), round(_fund_us * _fk),
                                         round(_fund_def * _fk), round(_fund_bonds * _fk))
        # 新增黃金和健康基金的獨立分類
        _fund_gold *= _fk
        _fund_health *= _fk
        _sat_tech = round(_sat_tech * _fk)
        _satellite = round(_fund_gold) + round(_fund_health)

        tw = sec_tw + _fund_tw + _ins_tw_eq
        us = sec_us + (ins_eq - _ins_def_eq - _ins_tw_eq) + _fund_us - _satellite
        def_v = sec_def + _fund_def + _ins_def_eq
        bond_v = sec_bond + ins_bonds + _fund_bonds
    # 2026-10-15（使用者裁決「修 calc_penetration 的餘數法」）：
    #   原版在「未取整的浮點桶值」上相減求餘數，再各自 round 成現金桶與在途差額 →
    #   兩次獨立四捨五入可差 ±1；下游 build_penetration_report 以「已存的桶值」重算分母時
    #   實測得 27,047,284，與 snapshot 總資產 27,047,285 差 1 元 →
    #   check_penetration_consistency 判「穿透報告 缺少：總資產」並阻擋推送（本批實踩）。
    #   修法：參與不變量的桶位**先取整**（與儲存／回報口徑一致），再以整數相減求餘數與在途差額
    #   →「五桶＋在途＋衛星＋指定用途款 = 總資產」在整數層精確成立，且百分比變動 <0.05pp。
    tw, us, def_v, bond_v = round(tw), round(us), round(def_v), round(bond_v)
    _fund_gold_r, _fund_health_r = round(_fund_gold), round(_fund_health)
    c = round(total) - (tw + us + def_v + bond_v + _fund_gold_r + _fund_health_r)  # 餘數法（整數）
    # 2026-10-02 使用者裁示（統一現金口徑）：穿透桶「現金/安全網」一律讀可動用現金真值
    # （sot_targets.allowable_cash ＝ cash_layers.available／unrestricted_cash）。
    # 為什麼：餘數法會把「在途／未對帳」零錢（實測差 589）悄悄併進桶內，導致同一份報告
    # 同時出現 853,675（可動用）與 854,264（桶位）兩個「現金」，誰是真的看不出來。
    # 差額另記 _meta.cash_in_transit 供追溯，不參與桶位／缺口／百分比（僅揭露，不當真值）。
    _cash_in_transit = 0
    try:
        # 2026-12-01 使用者裁決（配置政策升級）：現金桶改「總現金口徑」＝含指定用途款。
        # 原讀 allowable_cash（可動用）會讓 90 萬指定款落在桶外 → 六類加總不足 100%，
        # 且報表同時出現「總現金 2,049,789」與「現金桶 4.4%」兩個口徑。改讀 total_cash 後
        # 六桶（台/美/高股息/債券/現金/黃金）＋在途＋待確認應收＝總資產，加總回到 100%。
        from sot_targets import total_cash as _total_cash_fn
        _cash_bucket = round(float(_total_cash_fn(snap or {})))
        _cash_in_transit = c - _cash_bucket      # 整數相減（2026-10-15 口徑保留）
        c = _cash_bucket
    except Exception as _e:  # 真值缺漏 → 保留餘數法並留痕，不得靜默
        print(f"⚠️ 穿透桶現金真值不可得（{type(_e).__name__}: {_e}）→ 沿用餘數法 {c:,}")
    us_tech = round(_fund_us_tech + ins_tech + sec_us_tech - round(_sat_tech))
    us_non_tech = us - us_tech          # us 已取整（2026-10-15）→ 兩者相加回到 us，桶和精確
    _sot_bt = (snap.get("thresholds_2026_0915") or {}).get("桶目標_pct") or {}
    _targets = {
        "台股市值型": _sot_bt.get("台股市值型", 10),
        "美股市值型": _sot_bt.get("美股市值型", 30),
        "配息型": _sot_bt.get("防守型配息", _sot_bt.get("配息型", 30)),   # INC-201：SoT 鍵是「防守型配息」
        "債券型": _sot_bt.get("債券", _sot_bt.get("債券型", 25)),          # INC-201：SoT 鍵是「債券」
        "現金": _sot_bt.get("現金", 5),
        "科技曝險目標": _sot_bt.get("科技", 20),
    }
    _actual_pct = {
        "台股市值型成長": round(tw / _total_pct * 100, 1),
        "美股市值型成長": round(us / _total_pct * 100, 1),
        "防守型配息": round(def_v / _total_pct * 100, 1),
        "債券": round(bond_v / _total_pct * 100, 1),
        "現金/安全網": round(c / _total_pct * 100, 1),
        # 2026-12-01：黃金由「衛星」升為正式配置桶（目標 1%），使六類加總＝100%
        "黃金": round(_fund_gold_r / _total_pct * 100, 1),
        "美股市值型成長_科技": round(us_tech / _total_pct * 100, 1),
        "美股市值型成長_非科技": round(us_non_tech / _total_pct * 100, 1),
    }
    _gaps = {
        "台股市值型成長": round(_actual_pct["台股市值型成長"] - _targets["台股市值型"], 1),
        "美股市值型成長": round(_actual_pct["美股市值型成長"] - _targets["美股市值型"], 1),
        "防守型配息": round(_actual_pct["防守型配息"] - _targets["配息型"], 1),
        "債券": round(_actual_pct["債券"] - _targets["債券型"], 1),
        "債券及安全現金": round(_actual_pct["債券"] + _actual_pct["現金/安全網"] - _targets["債券型"] - _targets["現金"], 1),
        "科技曝險": round(_actual_pct.get("美股市值型成長_科技", 0) - _targets["科技曝險目標"], 1),
    }
    # INC-201：防守「是否足夠」＝合併口徑（8/21 裁示；門檻讀 SoT 凍結承接），
    # 單桶「防守型配息」目標 30% 僅結構參考 → 不再列入 alert 當行動缺口。
    _dcx = defensive_caliber(snap)
    if _dcx.get("門檻") is not None:
        if _dcx.get("已足"):
            _def_txt = (f"防守合併口徑 {_dcx['佔比']}%（≥{_dcx['門檻']} 承接凍結 ✅；"
                        f"單桶 {_actual_pct['防守型配息']}% 僅結構參考）")
        else:
            _def_txt = (f"防守合併口徑 {_dcx['佔比']}% 不足 {round(_dcx['門檻'] - _dcx['佔比'], 1)}pp"
                        f"（<{_dcx['門檻']} 承接解凍）")
    else:
        _def_txt = f"防守型配息 {'超標' if _gaps['防守型配息'] > 0 else '不足'}{abs(_gaps['防守型配息'])}pp"
    # 2026-12-03 使用者裁決（裁示②落實到資料層）：落在可接受範圍（snapshot.可接受範圍_pct）內者
    #   一律不進 alert。原本只比「與目標差 ≥1.5pp」→ 目標 35、實際 36.7 會吐「超標1.7pp」，
    #   但 32–38 是明示可接受範圍 → 顯示層 band_filter 會蓋掉、alert 本身不會，下游直接讀 alert 就復活。
    _bands_cfg = (snap or {}).get("可接受範圍_pct") or {}
    _silent_keys = set()
    for _bk, _bn in (("台股市值型成長", "台股市值型成長"), ("美股市值型成長", "美股市值型成長"),
                     ("債券", "債券"), ("科技曝險", "科技")):
        _cfgb = _bands_cfg.get(_bn) or {}
        _lo, _hi = _cfgb.get("下限"), _cfgb.get("上限")
        _nowv = _actual_pct.get(_cfgb.get("現值鍵") or _bk)
        if (isinstance(_lo, (int, float)) and isinstance(_hi, (int, float))
                and isinstance(_nowv, (int, float)) and _lo <= _nowv <= _hi):
            _silent_keys.add(_bk)
    _alert = "；".join(
        [f"{_k} {'超標' if _v > 0 else '不足'}{abs(_v)}pp" for _k, _v in _gaps.items()
         if abs(_v) >= 1.5 and _k != "防守型配息" and _k not in _silent_keys] + [_def_txt]) or "各桶均在容忍範圍"

    return {"台股市值型成長": tw, "美股市值型成長": us, "防守型配息": def_v, "債券": bond_v, "現金/安全網": c,
            "指定用途款": round(_rst), "restricted_cash": round(_rst),
            "黃金": _fund_gold_r, "健康": _fund_health_r,
            "美股市值型成長_科技": round(us_tech), "美股市值型成長_非科技": round(us_non_tech),
            "alert": _alert,
            "_meta": {"ins_eq": ins_eq, "ins_bonds": ins_bonds, "ins_def_eq": _ins_def_eq,
                      "ins_tw_eq": _ins_tw_eq,
                      "fund_us": _fund_us, "fund_def": _fund_def, "fund_tw": round(_fund_tw),
                      "sec_tw": sec_tw, "sec_us": sec_us, "sec_def": sec_def, "sec_bond": sec_bond,
                      "us_tech": round(us_tech), "us_non_tech": round(us_non_tech),
                      # 2026-10-02：餘數法 − 可動用真值的差額（在途／未對帳零錢）。
                      # 桶位已改讀真值，此值僅供追溯與稽核，不參與任何判斷。
                      "cash_in_transit": _cash_in_transit}}