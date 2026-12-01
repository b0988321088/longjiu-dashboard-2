#!/usr/bin/env python3
"""儀表板同步檢查（2026-09-01 建立）：產出 index.html 後驗證無舊值/佔位符/月份寫死。
整合進 regenerate_report.py（產出後自動跑）；也可獨立執行：
  python check_dashboard_sync.py              # 預設：靜態檢查（含連結『本機存在＋已版控』）
  python check_dashboard_sync.py --post-push  # 推送後：index.html 全部本機連結驗線上 Pages 200
失敗 exit 1（regenerate 會印警告），全過 exit 0。

2026-09-23（INC-240）兩段制：第 12 條「未進版控」在 commit 前必然成立（今天的檔還沒 commit）
→ 晨間班會自我誤報。故 commit 前用環境變數 LJ_PREPUSH=1（regenerate 的 9c2/9c3 呼叫）只驗
本機存在、未版控者列 ℹ️；真正的「連結指向沒上線的檔 → Pages 404」改由推送後 --post-push 驗。"""
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
POST_PUSH = "--post-push" in sys.argv
PREPUSH = os.environ.get("LJ_PREPUSH") == "1"
html = (BASE / "index.html").read_text(encoding="utf-8")
fails = []


def _is_pending_this_commit(path, today):
    """PREPUSH 豁免判準（2026-10-22 治本）：只有「今天產生」的檔才算待本次 commit。

    INC-240 的豁免原意是「commit 前，今天的檔必然還沒入版控」；但舊寫法把所有未入版控的
    連結檔一律降成 ℹ️，跨日漏登（10/12、10/16、10/21 三次 21:30 美股應變報告）因此天天
    被放行 → 線上按鈕 404。現在：mtime 不是今天的舊檔不給豁免，一律 FAIL。
    """
    try:
        return datetime.date.fromtimestamp(path.stat().st_mtime) == today
    except OSError:
        return False

# 1. 佔位符殘留（build_dashboard 未注入）
# 2026-09-16 INC-166 補修：純子字串比對會把「檢討紀錄散文裡提到的佔位符」當成殘留
# （例：工作日誌寫「四個段落全改動態注入（__RISK_FUNDS__/__RISK_RULES__/…）」）→ 每天假警報。
# 只擋「真的留在語法位置」的：①佔位符清單 run（A__/__B__/__C__）②前後緊鄰中日韓字元＝散文。
_PH = r"__[A-Z_]+__"
_CJK = re.compile(r"[\u3400-\u9fff\u3000-\u303f\uff00-\uffef]")


def _is_prose_list(m):
    """佔位符被 / 、 , 串成一串（多半是散文列舉）"""
    return bool(re.match(rf"(?:{_PH}\s*[/、,]\s*)+{_PH}", m.group(0))) and "/" in m.group(0)


def _adjacent_cjk(s, i, j):
    return bool((i > 0 and _CJK.match(s[i - 1])) or (j < len(s) and _CJK.match(s[j])))


_prose_spans = [m.span() for m in re.finditer(rf"(?:{_PH}\s*[/、,]\s*){{2,}}{_PH}", html)]
_bad = []
for m in re.finditer(_PH, html):
    if any(a <= m.start() and m.end() <= b for a, b in _prose_spans):
        continue
    if _adjacent_cjk(html, m.start(), m.end()):
        continue
    # 2026-10-15（合法 JS 變數誤判，本檔恆紅）：build_dashboard 會把即時列資料寫成
    #   `window.__LJ_LIVE_ROWS__ = [...]`，並由同檔 JS 讀回（`window.__LJ_LIVE_ROWS__ && ...`）
    #   —— 那是**已注入的 JS 變數**，不是未注入的版型佔位符，卻被本規則當成殘留 → 每天假 FAIL。
    # 判準：緊接在 `window.` 之後者＝JS 命名空間存取；版型佔位符（__DR_*__／__RISK_*__ …）
    #   永遠不會以 `window.` 形式出現 → 排除，其餘位置照擋（負向自測見
    #   tools/test_dashboard_sync_placeholder.py：位置型佔位符注入仍必須被抓到）。
    if html[max(0, m.start() - 7):m.start()] == "window.":
        continue
    _bad.append(m.group(0))
phs = sorted(set(_bad))
if phs:
    fails.append(f"佔位符殘留: {phs}")

# 2. JS 月份寫死（讀 dividend_records/rent_received 的 key 寫死某月）
if re.search(r"\['2026-0\d'\]", html):
    fails.append("JS 月份寫死 (['2026-0X'] 殘留)")

# 3. 已知舊值殘留（非 data-k fallback 的裸舊值 = build 沒跑或 rep 漏）
#    2026-09-16（INC-208）：排除**審查者原文引用**，避免固定誤報（例：審查者「現況錨點」寫
#    「可動用 772,607」命中此清單 → 每次重產都 ❌，誤報會蓋掉真問題）。
#    精準切法（INC-208b，取代第一版「切到檔尾」）：只排除
#      (a) panel-6 區段（CIO 戰略審查頁，78908..</main>）
#      (b) <script> 區塊（JS 內嵌同一份引用文字）
#    → footer／再平衡備忘等 build 產出的區塊仍照掃，不犧牲覆蓋率。
_p6 = html.find('id="panel-6"')
_m2 = html.find("</main>")


def _visible_text(s: str) -> str:
    """只取「使用者真的看得到」的文字：剔除 <script>／<style>／註解／panel-6（審查者原文）。

    2026-11-11 實踩：舊做法用 `re.sub(r"<script\\b.*?</script>")` 非貪婪移除 JS，但頁面某段
    JS 字串裡出現 `</script>` 字樣 → 提早收束，剩下一大段 JS 仍被當成 HTML 掃；那段又剛好
    含「註解掉的舊版審查卡」與審查者原文（引用已廢棄欄位 cash_available_status 的舊金額），
    於是每次重產都報「舊值殘留」，把真問題蓋掉（INC-208 同型復發）。
    修法：用 HTMLParser 依真實結構取資料，不再用正則切 script；panel-6 以 id 判定而非位置。
    """
    from html.parser import HTMLParser

    class _P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.buf, self.skip, self.stack = [], 0, []

        def handle_starttag(self, tag, attrs):
            if tag in ("script", "style"):
                self.stack.append(tag)
                self.skip += 1
                return
            if self.skip:
                return
            if dict(attrs).get("id") == "panel-6":
                self.stack.append("panel-6")
                self.skip += 1
                return
            if self.stack and self.stack[-1] == "panel-6":
                self.stack.append(tag)

        def handle_endtag(self, tag):
            if tag in ("script", "style"):
                if self.stack and self.stack[-1] == tag:
                    self.stack.pop()
                    self.skip = max(0, self.skip - 1)
                return
            if self.stack and self.stack[-1] == "panel-6":
                # panel-6 內：只有在對應的 </div> 收掉時才結束
                if tag == "main" or tag == "body":
                    self.stack.pop()
                    self.skip = max(0, self.skip - 1)
                return
            if self.stack and self.stack[-1] == tag:
                self.stack.pop()

        def handle_data(self, data):
            if not self.skip:
                self.buf.append(data)

        def handle_comment(self, data):
            return

    _p = _P()
    _p.feed(s)
    return "\n".join(_p.buf)


_scan = _visible_text(html)
OLD = [
    "753,388", "138,627", "123,607", "243,434",
    "225,918", "799,612", "20260829", "20260821_1", "772,607",
    "08月現金流入", "系統時間：2026-08",
]
for v in OLD:
    for m in re.finditer(re.escape(v), _scan):
        ctx = _scan[max(0, m.start() - 80):m.start() + 80]
        if "data-k=" in ctx or "/*" in ctx or "--" in ctx:
            continue  # data-k fallback / 註解可接受
        fails.append(f"舊值殘留: {v} @ {m.start()}")
        break

# 4. 月度流入標題 = 當月
_ym = datetime.date.today().strftime("%Y-%m")
if f"{int(_ym[5:])}月現金流入檢對核實" not in html:
    fails.append("月度流入標題非當月")

# 5. 戰略區塊已注入（健康度/雷達/交易計畫/P0）
# 2026-10-02 裁示：首頁以「CEO 決定卡（Gate＋今日動作）」為第一層；健康度分數退場
for kw in ["CEO 決定卡", "留停 Gate", "雷達更新", "本週交易計畫（動態）", "P0 戰略任務"]:
    if kw not in html:
        fails.append(f"戰略區塊缺失: {kw}")

# 6. 系統時間 JS 動態（非寫死日期）
if "sys-date" not in html:
    fails.append("系統時間非 JS 動態")

# 7. 分頁結構（2026-09-01 血淚：改 template 少閉合 → 全分頁失效 → 必驗）
for i in range(1, 7):
    if f'id="tab-r{i}"' not in html:
        fails.append(f"radio tab-r{i} 缺失")
    if f'id="panel-{i}"' not in html:
        fails.append(f"panel-{i} 缺失")
    if f"#tab-r{i}:checked ~ main #panel-{i}" not in html:
        fails.append(f"CSS 切換規則 tab-r{i} 缺失")
if not (0 < html.find('id="tab-r1"') < html.find("<main")):
    fails.append("radio 不在 main 前（CSS ~ 選擇器失效）")
_p4, _p5, _p6, _m2 = html.find('id="panel-4"'), html.find('id="panel-5"'), html.find('id="panel-6"'), html.find("</main>")
if not (0 < _m2 and _p4 > 0 and _p5 > 0 and _p6 > 0 and _p4 < _m2 and _p5 < _m2 and _p6 < _m2):
    fails.append("panel-4/5/6 不在 main 內（分頁打不開）")

# 8. 收入核對清單兩段制（2026-09-01：✅已收 + ⏳待收 + 各自合計）
if "✅ 已收（" not in html:
    fails.append("收入清單缺「✅ 已收（合計）」段")
if "⏳ 待收（" not in html:
    fails.append("收入清單缺「⏳ 待收（合計）」段")

# 9. 穿透卡非載入中（2026-09-01：build 靜態渲染，不依賴 JS）
_i_pen = html.find('id="pen-card"')
if _i_pen < 0 or "資產穿透" not in html[_i_pen:_i_pen + 300]:
    fails.append("穿透卡未靜態渲染（資產穿透缺失）")

# 10. 債物流出含沙鹿（2026-09-01：snapshot debt_schedule）
try:
    _snap_now = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    if not any("沙鹿" in str(d.get("項目", "")) for d in _snap_now.get("debt_schedule", [])):
        fails.append("debt_schedule 缺沙鹿租屋")
except Exception:
    pass

# 11. 「重要連結」區的每個佔位符都必須存在於 links_config.py（單一來源）
#     2026-09-22 改版：原本是「兩份清單跨檔一致性」檢查（update_dashboard_links._LINK_PATTERNS
#     ↔ build_dashboard._link_map）。現在兩者都從 links_config 生成 → 不變式簡化為
#     「模板用到的佔位符，設定表裡一定要有」，否則 build_dashboard 注入不到 → 按鈕壞掉／佔位符殘留。
_PREFIX_EXEMPT = set()
try:
    import sys as _sys2
    _sys2.path.insert(0, str(BASE))
    import links_config as _links_cfg
    _tpl = (BASE / "index_template.html").read_text(encoding="utf-8")
    _s = _tpl.find("<!-- 🔗 重要連結")
    # 2026-11-01 修：原本用 "<!-- 🚨"（風險提示）當結束邊界，但 10/31 之後 mio／投資績效卡
    # 插在「重要連結」與「🚨」之間 → 它們的 __MIO_*／__PERF_* 被誤判為連結佔位符 →
    # 07:00 產線必擋。改取下一個頂層區塊註解的**最小值**，讓邊界跟著實際結構走。
    _ends = [p for p in (_tpl.find("<!-- 📡 即時資料", _s), _tpl.find("<!-- 🚨", _s)) if p != -1]
    _e = min(_ends) if _ends else -1
    if _s == -1 or _e == -1:
        fails.append("找不到 index_template.html 的「重要連結」區塊（區塊註解被改動？）")
    else:
        _phs = set(re.findall(r"__[A-Z_]+__", _tpl[_s:_e]))
        _known = _links_cfg.all_placeholder_keys()
        _miss = sorted(_phs - _known)
        if _miss:
            fails.append("重要連結區有佔位符未納入 links_config（不會被注入／會殘留，按鈕會壞）: "
                         + ", ".join(_miss))
        _orphan = sorted(_known - _phs)
        if _orphan:
            print(f"  ℹ️ links_config 有 {len(_orphan)} 個佔位符模板未使用（非故障）: " + ", ".join(_orphan))
        # 2026-09-22 審查補強：佔位符的前綴必須都能在 PREFIX_RULES 查到副檔名，
        # 否則 build_link_map 會 raise（或舊版會靜默回退成 .html → .md/.png 連結靜默壞掉）
        _p_missing = sorted({p for p in _links_cfg.PLACEHOLDER_PREFIX.values()
                             if p not in _links_cfg.PREFIX_RULES})
        if _p_missing:
            fails.append("links_config: PLACEHOLDER_PREFIX 的前綴未定義於 PREFIX_RULES"
                         "（glob 會錯、連結會壞）: " + ", ".join(_p_missing))
except Exception as _e:
    fails.append(f"連結設定一致性檢查無法執行: {_e}")

# 12. 連結可達性（2026-09-22 實踩：連結刷新後指向今天的新檔，但該檔未進版控 → Pages 404）
#     條件：①本機存在 ②在 git HEAD 樹中（未追蹤＝push 不會帶上去＝線上 404）
#     2026-09-23（INC-240）：②只在「非 commit 前」成立 —— LJ_PREPUSH=1 時今天的檔必然還沒 commit，
#     拿它當失敗＝每天自我誤報；此時只驗①，未版控者改成 ℹ️ 待本次 commit（真 404 由 --post-push 驗）。
_pending_untracked = []
try:
    _tracked = set(subprocess.run(["git", "ls-files"], cwd=str(BASE), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace").stdout.split())
    _rel = {u for u in re.findall(r'href="([^"]+)"', html)
            if not u.startswith(("http", "#", "mailto")) and "/" not in u}
    for _u in sorted(_rel):
        if not (BASE / _u).exists():
            fails.append(f"連結目標本機不存在: {_u}")
        elif _u not in _tracked and not PREPUSH:
            fails.append(f"連結目標未進版控（Pages 會 404）: {_u}")
        elif _u not in _tracked and _is_pending_this_commit(BASE / _u, datetime.date.today()):
            _pending_untracked.append(_u)
        elif _u not in _tracked:
            # 跨日仍未入版控＝漏登（2026-10-22 治本；豁免只給今天產出的檔）
            fails.append(f"連結目標跨日仍未進版控（Pages 會 404）: {_u}")
    if _pending_untracked:
        print(f"  ℹ️ 待本次 commit 進版控 {len(_pending_untracked)} 檔（commit 前必然狀態，非故障；"
              f"上線後由 --post-push 驗線上 200）")
except Exception as _e:
    fails.append(f"連結可達性檢查無法執行: {_e}")

# 14. 房租待收口徑（2026-09-23 INC-241）
#     實踩：逐項待收用「常態 rent_breakdown」比對實收 → 一次性折讓（2026-09 洲際W 維修費 3,000）
#     變成幽靈待收 26,100（真值 23,100），差異分析還宣告「全數實收」（當月只收到 54,000）。
#     閘門：儀表板 ⏳ 待收清單內「房租」類項目的合計必須 == snapshot.rent_monthly_gap；
#     且 gap>0 時不得出現「全數實收」字樣。
try:
    _snap14 = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    _gap14 = float(_snap14.get("rent_monthly_gap") or 0)
    _pend14 = 0.0
    for _m14 in re.finditer(
            r"⏳ 待收</span><span class=\"text-slate-300\">([^<]+)</span></div><span[^>]*>([\d,]+) TWD", html):
        if "房租" in _m14.group(1):
            _pend14 += float(_m14.group(2).replace(",", ""))
    if abs(_pend14 - _gap14) > 0.5:
        fails.append(f"房租待收合計 {_pend14:,.0f} ≠ snapshot.rent_monthly_gap {_gap14:,.0f}"
                     f"（逐項應收須用 rent_receivable_by_month 當月口徑，勿用常態 rent_breakdown）")
    if _gap14 > 0 and "全數實收" in html:
        fails.append("房租尚有未收（rent_monthly_gap>0）卻出現「全數實收」字樣")
except Exception as _e14:
    fails.append(f"房租待收口徑檢查無法執行: {_e14}")

# 15. 日報房租待收口徑（2026-09-23 INC-241b）
#     日報「房租金流」段落由 scripts/components/report_utils._fmt_rent_status 產生；
#     原本拿常態 80,100 相減 → 一次性折讓（2026-09 洲際W 3,000）變幽靈待收（26,100 vs 23,100）。
#     閘門：若有當日日報，「｜待收 N」必須等於 snapshot.rent_monthly_gap。
try:
    _dr15 = BASE / f"daily_report_v2_{datetime.date.today().isoformat()}.html"
    if _dr15.exists():
        _txt15 = _dr15.read_text(encoding="utf-8")
        _gap15 = float(json.loads((BASE / "snapshot.json").read_text(encoding="utf-8")).get("rent_monthly_gap") or 0)
        _ms15 = re.findall(r"[｜、]待收\s*([\d,]+)", _txt15)
        _bad15 = sorted({m for m in _ms15 if abs(float(m.replace(",", "")) - _gap15) > 0.5})
        if _bad15:
            fails.append(f"日報房租待收 {'/'.join(_bad15)} ≠ snapshot.rent_monthly_gap {_gap15:,.0f}")
        elif not _ms15:
            fails.append("日報找不到「待收 N」房租待收字樣（｜或、皆可；_fmt_rent_status 輸出格式變了？）")
except Exception as _e15:
    fails.append(f"日報房租待收口徑檢查無法執行: {_e15}")

# 16. 月報類連結不得指向「未滿月」（2026-10-02）
#     實踩：monthly_report_2026-10.html 是 10/1 測試時產生的空報表（月報＝月初 vs 月末，1 天資料全 0），
#     但檔名最新 → _link_map glob 取最新 → 儀表板「📄 彙整月報」按鈕指向沒有參考價值的當月檔。
#     閘門：連結區內 monthly_report_／dynamic_monthly_review_ 的目標月份必須 < 當月。
try:
    _today16 = datetime.date.today()
    _bad16 = []
    for _m16 in re.finditer(r'href="((?:monthly_report_|dynamic_monthly_review_)(\d{4})-(\d{2})[^"]*\.html)"', html):
        if (int(_m16.group(2)), int(_m16.group(3))) >= (_today16.year, _today16.month):
            _bad16.append(_m16.group(1))
    if _bad16:
        fails.append("月報連結指向未滿月（月報＝完整月份彙整，應指向已結束月份）: "
                     + ", ".join(sorted(set(_bad16))))
except Exception as _e16:
    fails.append(f"月報連結月份檢查無法執行: {_e16}")

# 13. --post-push：推送後對「線上 Pages」逐連結驗 200（2026-09-23 INC-240 新增）
#     為什麼要拆出來：第 12 條的「未進版控」只能判斷 commit 前的狀態，而 commit 前今天的檔必然
#     還沒進版控 → 晨間班每天自我誤報。真風險（連結指向沒上線／被 push 漏掉的檔 ＝ 線上 404）
#     只有推送後才驗得準。原本只驗 4 個檔（日報/差異/index/穿透），現在驗 index.html 全部連結。
#     ⚠️ 2026-09-23 CIO 審查 REJECT 後的修正（INC-240 補記）：
#       ①網路異常（ERR）原本只印警告、不進 fails → 22 條全 ERR 也會印「✅ 全過（22 條 200）」＋rc=0
#         ＝假成功（正是本顆要消滅的病徵）。現在：ERR 與「總預算用盡未驗」都算失敗 → rc≠0。
#       ②成功訊息原本用 len(_links)（連結數）冒充已驗證數 → 改印實得 200 的條數。
#       ③總預算由 420s 收到 240s 且**硬停**（逾時後剩下的連結不再嘗試，直接算未驗），
#         最壞 ≈240s＋最後一條的 10s，不再有 ~630s 的長尾打爆 emergency_1330.py 的 300s 呼叫端。
import time as _t13
import urllib.error as _ue13
import urllib.request as _ur13

_POSTPUSH_BUDGET = int(os.environ.get("LJ_POSTPUSH_BUDGET", "240"))  # 秒；測試可用環境變數縮短
# 2026-10-21（使用者授權「針對根因處理」，實踩 07:00 rc=1）：
#   舊寫法把「逐條重試」與「總預算」綁在一起 → 一條落後（Pages 建置中）就吃掉其他人的探測機會，
#   於是同時出現「3 條 404」與「17 條未驗」，但檔案在建置完成後（同一批 push）其實全部 200。
#   新語意①首輪每條各探一次，任何人都不會被別人的重試餓死（未驗＝0）
#          ②非 200 者再進獨立的重試段（_RETRY_CAP，預設 0＝沿用舊行為）
#          ③仍 fail-closed：重試後非 200／ERR 一律進 fails，rc≠0。
_RETRY_CAP = int(os.environ.get("LJ_POSTPUSH_RETRY_CAP", "0"))
_WAIT_PAGES = int(os.environ.get("LJ_POSTPUSH_WAIT", "0"))
if "--wait-pages" in sys.argv:
    try:
        _WAIT_PAGES = int(sys.argv[sys.argv.index("--wait-pages") + 1])
    except (IndexError, ValueError):
        _WAIT_PAGES = 0
if POST_PUSH:
    _t0 = _t13.time()
    if _WAIT_PAGES > 0:
        print(f"  ⏳ 推送後先等 Pages 建置 {_WAIT_PAGES}s 再驗（立即驗新檔必假 404）")
        _t13.sleep(_WAIT_PAGES)
    _BASE_URL = "https://b0988321088.github.io/longjiu-dashboard-2"
    _links = sorted({u for u in re.findall(r'href="([^"]+)"', html)
                     if not u.startswith(("http", "#", "mailto")) and "/" not in u})
    _deadline = _t0 + _WAIT_PAGES + _POSTPUSH_BUDGET

    def _probe(_u: str) -> str:
        try:
            _rq = _ur13.Request(f"{_BASE_URL}/{_u}", headers={"User-Agent": "longjiu-postpush"})
            with _ur13.urlopen(_rq, timeout=10) as _rs:
                return str(_rs.status)
        except _ue13.HTTPError as _he:
            return str(_he.code)
        except Exception:
            return "ERR"

    _code_by: dict[str, str] = {}
    _skipped: list[str] = []
    # ① 首輪：每條各探一次（不吃重試預算）
    for _u in _links:
        if _t13.time() > _deadline:
            _skipped.append(_u)  # 硬停：逾時後不再嘗試（未驗證 ≠ 通過）
            continue
        _code_by[_u] = _probe(_u)
    # ② 重試段：只針對非 200（Pages 建置落後用獨立預算等它）
    if _RETRY_CAP > 0:
        _rdeadline = _t13.time() + _RETRY_CAP
        _pending = [u for u in _links if _code_by.get(u) not in (None, "200")]
        while _pending and _t13.time() < _rdeadline:
            _t13.sleep(20)
            for _u in list(_pending):
                _code_by[_u] = _probe(_u)
                if _code_by[_u] == "200":
                    _pending.remove(_u)
    _bad_codes, _unknown = [], []
    _n200 = 0
    for _u in _links:
        if _u in _skipped:
            _mark = "⚠️"
            print(f"  {_mark} 線上 {_u} → 未驗（總預算用盡）")
            continue
        _code = _code_by.get(_u, "ERR")
        _mark = "✅" if _code == "200" else ("⚠️" if _code == "ERR" else "❌")
        print(f"  {_mark} 線上 {_u} → {_code}")
        if _code == "200":
            _n200 += 1
        elif _code == "ERR":
            _unknown.append(_u)
        else:
            _bad_codes.append(f"{_u} → {_code}")
    if _unknown:
        print(f"  ⚠️ 線上無法判定 {len(_unknown)} 條（網路異常，非 404）: " + ", ".join(_unknown[:8]))
        fails.append(f"線上連結無法判定（網路異常，非 404）{len(_unknown)} 條（未驗證不視為通過）: "
                     + ", ".join(_unknown[:8]))
    if _skipped:
        print(f"  ⚠️ 總預算 {_POSTPUSH_BUDGET}s 用盡，{len(_skipped)} 條未驗")
        fails.append(f"線上連結未驗（總預算 {_POSTPUSH_BUDGET}s 用盡）{len(_skipped)} 條: "
                     + ", ".join(_skipped[:8]))
    if _bad_codes:
        fails.append(f"線上連結非 200（Pages 404/未上線）{len(_bad_codes)} 個: " + ", ".join(_bad_codes[:8]))
    _elapsed = int(_t13.time() - _t0)

# 2026-12-01：資料新鮮度一致性（金額進去了、匯入日沒進去 → 卡片永遠顯示落後）
try:
    import sys as _sys2
    _sys2.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
    import stamp_import as _si  # noqa: E402
    _snap_f = json.loads((Path(__file__).resolve().parent / "snapshot.json")
                         .read_text(encoding="utf-8"))
    _fresh_bad = _si.violations(_snap_f)
    if _fresh_bad:
        for _b in _fresh_bad:
            fails.append(f"資料新鮮度不一致：{_b}")
    else:
        print("✅ 資料新鮮度日期一致（匯入日 ≥ as-of，六源齊備）")
except Exception as _fx:
    fails.append(f"資料新鮮度檢查無法執行：{type(_fx).__name__}: {_fx}")

if fails:
    print("❌ 儀表板同步檢查失敗:")
    for f in fails:
        print("  -", f)
    sys.exit(1)
if POST_PUSH:
    print(f"✅ 線上連結驗證全過（實得 {_n200}/{len(_links)} 條 200，耗時 {_elapsed}s）"
          f"＋ 靜態檢查全過（無佔位符 / 月份寫死 / 舊值）")
else:
    print("✅ 儀表板同步檢查全過（無佔位符 / 月份寫死 / 舊值，戰略區塊已注入）")
