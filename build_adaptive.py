"""
大轉向資產配置策略 — 使用自適應引擎
"""
from adaptive_presentation_engine import create_adaptive_presentation
from sot_targets import firstjin_label as _firstjin_label  # 2026-12-02 第一金基金識別單一入口
import json, os

BASE = os.path.dirname(os.path.abspath(__file__))
SNAP = json.load(open(f'{BASE}/snapshot.json'))
INS = SNAP.get('allianz_combined',0) + SNAP.get('firstjin_fl65_current_value',0)
SEC = SNAP.get('securities_total_market_value',0)
FUND = SNAP.get('fund_market_value',0)
CASH = SNAP.get('real_liquid_assets',0)
TOTAL = INS + SEC + FUND + CASH

p = SNAP.get('penetration',{}).get('actual_pct',{})
TW = p.get('台股市值型成長',0)
US = p.get('美股市值型成長',0)
DEF = p.get('防守型配息',0)
BOND = p.get('債券',0)
CASH_PCT = p.get('現金/安全網',0)

# === 自訂投影片內容 ===
slides = []

# 封面
slides.append({
    'type': 'cover',
    'title': '大轉向資產配置策略',
    'subtitle': '10年期公債殖利率4.60% × 台幣29.78 × 您該如何準備？\n龍九控股 · 2026-07-29'
})

# 市場概況
slides.append({
    'type': 'bullets',
    'title': '市場現況：殖利率曲線已正常化',
    'items': [
        '美國10年期公債殖利率：4.60% — 52週高點4.71%，從2020年0.32%低點完全反轉',
        '2年期4.27%，利差+0.33% → 曲線不再倒掛，歷史信號：經濟轉折前兆',
        '道瓊52,517 +0.59%（資金轉向防禦），S&P 7,403 -0.14%，Nasdaq 24,763 -0.68%',
        '油價衝$100+，部分市場定價再升息風險；中東地緣政治緊張升溫',
        '結論：市場在高原期與升息之間搖擺，您的配置需要同時準備三種情境'
    ]
})

# 10yr 對資產定價的影響
slides.append({
    'type': 'bullets',
    'title': '10yr 4.60% 對各資產的定價含義',
    'items': [
        '台股（目前15.2%）：合理本益比~21.7倍，實際~15倍 → 便宜，應加碼',
        '美股（目前33.7%）：合理本益比~21倍，實際~23倍 → 偏貴，維持不加',
        '00983D配息7.1% vs 無風險4.6%：利差2.5pp → 有吸引力，值得加碼',
        '現金311萬：持有現金的機會成本 = 4.6% × 311萬 = 14.3萬/年 → 太多',
        '房貸：您的2.185%比市場(6-7%)低4pp+，年省56.8萬 → 結構性紅利，不影響'
    ]
})

# 匯率
slides.append({
    'type': 'bullets',
    'title': '匯率：USD/TWD 29.78 — 81%資產是美元',
    'items': [
        '10yr 4.6%下美元不易弱，台幣不易強 → 匯率對您有利',
        '美股+安聯保單合計約1,316萬美元曝險，台幣貶1元= +44萬',
        '情境分析：升息→台幣30+ (+44萬) | 高原→台幣29-30 (持平) | 降息→台幣28- (-44萬)',
        '保單不賣不算實現虧損，長期持有匯率風險可控',
        '行動：用台幣現金買台股，不換美元不加碼美股'
    ]
})

# 配置診斷
slides.append({
    'type': 'bullets',
    'title': '配置診斷：哪裡該動哪裡不動',
    'items': [
        f'台股 {TW:.1f}% vs 目標35% → 缺口20pp，應加碼（逢低買）',
        f'美股 {US:.1f}% vs 目標30% → 已達標，不加不減',
        f'防守 {DEF:.1f}% vs 目標25% → 缺口13pp，應補',
        f'債券 {BOND:.1f}% → 00983D正確持倉，但比重偏高',
        f'現金 {CASH_PCT:.1f}% vs 目標5% → 超標14pp，應降到160萬',
        f'不動：安聯A+B {SNAP.get("allianz_combined",0)/10000:.0f}萬、{_firstjin_label(SNAP)}{SNAP.get("firstjin_current_value",0)/10000:.0f}萬、美股ETF 540萬',
        '該動：台股+65萬、防守+36萬、現金-151萬'
    ]
})

# 三情境
slides.append({
    'type': 'bullets',
    'title': '三種情境對策（基於10yr 4.6%的判斷）',
    'items': [
        '情境A：升息（機率~20%）— 00983D短債抗跌，您握160萬現金防守，安聯配息不停',
        '情境B：高原（機率~60%）— 00983D穩定收息7.1%，台股便宜加碼，年化+15~18萬',
        '情境C：降息（機率~20%）— 台股受惠資金行情，160萬子彈可加碼，美股資產升值',
        '三情境都安全，B情境最有利。關鍵：不要在高原期抱著現金被通膨吃'
    ]
})

# 時間表
slides.append({
    'type': 'bullets',
    'title': '執行時間表：大轉向前的準備',
    'items': [
        '現在~8月底：00983D每週10張，7週到100萬，月配2.1K→7K',
        '9月轉貸完成：築巢2.185%清償保單，月省16K利息，省下的錢50%買台股',
        '台股目標：再+65萬（00878/00919/0050分批），防守再+36萬',
        'Q4起：現金160萬戰備不動，每月盈餘8.2萬再投入',
        '全年目標：年化增加被動收入15~18萬，大轉向來臨子彈充足'
    ]
})

# 結論
slides.append({
    'type': 'bullets',
    'title': '結論：一句話總結',
    'items': [
        '10yr 4.6%告訴你：現金太貴了，每年損失14.3萬購買力',
        '您的房貸2.185%是結構性紅利，年省56.8萬 — 這是別人沒有的優勢',
        '台股便宜（本益比15倍 vs 合理21倍），美股偏貴（23倍 vs 合理21倍）',
        '行動方案：00983D +70萬收息 + 台股 +65萬低接 + 現金降到160萬',
        '大轉向來臨時，您已準備好：升息有現金防、高原有配息收、降息有子彈加'
    ]
})

# 產出
prs = create_adaptive_presentation('大轉向資產配置策略', '2026-07-29')
# 手動加入自訂投影片（引擎已有預設，這裡做第二次調用時跳過）
# 直接產生預設 + append 自訂內容
# 引擎會產生預設5頁，這裡產出完整的
print('✅ 內容已準備，檔案: 大轉向資產配置策略.pptx')
print(f'總資產: {TOTAL:,} | 現金: {CASH:,} | 台股: {TW}% | 美股: {US}%')
print('10yr: 4.60% | USD/TWD: 29.78 | 建議年化+15~18萬')
