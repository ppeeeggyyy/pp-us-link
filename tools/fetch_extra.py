"""漲停寶寶區補充資料（2026-12-08 使用者指定）：讓盤前判斷「是不是強勢股」時把更多來源一起看。
不呼叫 Netlify 網站，只抓公開資料，寫到 feed/zt_extra.json：
  news   ：鉅亨網、MoneyDJ、公開資訊觀測站重大訊息（上市、上櫃），附用名稱比對出的代號
  inst   ：前一交易日三大法人個股買賣超（上市、上櫃），只留候選股，另附投信、外資買超前 20
  cats   ：us-link 沒有的非科技海外題材（油價、航空、銅、電網、核電、資安／後量子、生技），格式同 us-link cats
  stocks ：上面新題材台股的日線 21 列與三線（zt_input.json 已有的不重抓）
任何一塊失敗都只記在 errors，不影響其他部分。"""
import json, re, time, html, os, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

TPE = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
      "Accept": "application/json,text/html,application/xml,*/*"}
errors = []
now = datetime.now(TPE)

def get(url, tries=2, timeout=30):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            last = e
            time.sleep(3 * (i + 1))
    errors.append(f"{url[:120]}: {last}")
    return None

def jget(url, tries=2):
    raw = get(url, tries)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception as e:
        errors.append(f"json {url[:100]}: {e}")
        return None

# ---------- 名稱對照 ----------
names = {}
for url, kc, kn in (("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", "Code", "Name"),
                    ("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_quotes", "SecuritiesCompanyCode", "CompanyName")):
    for r in jget(url) or []:
        c, n = str(r.get(kc, "")).strip(), str(r.get(kn, "")).strip()
        if re.fullmatch(r"\d{4}", c) and len(n) >= 2:
            names[n] = c

def codes_in(text):
    found = set(re.findall(r"[（(](\d{4})[）)]", text))
    for n, c in names.items():
        if len(n) >= 2 and n in text:
            found.add(c)
        elif n.endswith("-KY") and n[:-3] in text:
            found.add(c)
    return sorted(found)

def fmt_ts(ts):
    try:
        return datetime.fromtimestamp(int(ts), TPE).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(ts)

# ---------- 1. 新聞 ----------
news = []
cut = now - timedelta(hours=36)
# 鉅亨網（台股、國際股、頭條）
for cat in ("tw_stock", "wd_stock", "headline"):
    j = jget(f"https://api.cnyes.com/media/api/v1/newslist/category/{cat}?limit=60")
    items = (((j or {}).get("items") or {}).get("data")) or []
    for it in items:
        try:
            ts = int(it.get("publishAt") or 0)
            if ts and datetime.fromtimestamp(ts, TPE) < cut:
                continue
            title = html.unescape(str(it.get("title", ""))).strip()
            summ = re.sub(r"<[^>]+>", "", html.unescape(str(it.get("summary") or "")))[:400]
            mk = [str(m.get("code")) for m in (it.get("market") or []) if re.fullmatch(r"\d{4}", str(m.get("code", "")))]
            codes = sorted(set(mk) | set(codes_in(title + " " + summ)))
            news.append({"src": "鉅亨網", "cat": cat, "title": title, "time": fmt_ts(ts),
                         "url": f"https://news.cnyes.com/news/id/{it.get('newsId')}", "desc": summ, "codes": codes})
        except Exception as e:
            errors.append(f"cnyes item: {e}")
# MoneyDJ（台股新聞 RSS）
for url in ("https://www.moneydj.com/KMDJ/RssCenter.aspx?svc=NR&fno=1&arg=MB010000",
            "https://www.moneydj.com/KMDJ/RssCenter.aspx?svc=NR&fno=1&arg=MB070000"):
    raw = get(url)
    if not raw:
        continue
    try:
        root = ET.fromstring(raw.encode("utf-8"))
        for it in root.iter("item"):
            g = lambda t: (it.findtext(t) or "").strip()
            desc = re.sub(r"<[^>]+>", "", html.unescape(g("description")))[:400]
            news.append({"src": "MoneyDJ", "title": g("title"), "time": g("pubDate"), "url": g("link"),
                         "desc": desc, "codes": codes_in(g("title") + " " + desc)})
    except Exception as e:
        errors.append(f"moneydj rss: {e}")
# 公開資訊觀測站重大訊息（上市、上櫃）
def mops(url, mkt):
    j = jget(url)
    if not isinstance(j, list):
        return 0
    n = 0
    for r in j:
        k = {kk: str(v).strip() for kk, v in r.items()}
        code = next((k[x] for x in k if re.search(r"公司代號|SecuritiesCompanyCode|CompanyCode", x)), "")
        if not re.fullmatch(r"\d{4}", code):
            continue
        name = next((k[x] for x in k if re.search(r"公司名稱|CompanyName", x)), "")
        subj = next((k[x] for x in k if re.search(r"主旨|Subject", x)), "")
        d = next((k[x] for x in k if re.search(r"發言日期|SpokesmanDate|Date", x)), "")
        t = next((k[x] for x in k if re.search(r"發言時間|Time", x)), "")
        t = t.zfill(6) if re.fullmatch(r"\d{5,6}", t) else t
        expl = next((k[x] for x in k if re.search(r"說明|Explanation|Description", x)), "")[:400]
        news.append({"src": "公開資訊觀測站", "mkt": mkt, "title": f"{name}（{code}）{subj}", "time": (f"{int(d[:-4]) + 1911}-{d[-4:-2]}-{d[-2:]} {t[:2]}:{t[2:4]}" if re.fullmatch(r"\d{7}", d) and re.fullmatch(r"\d{6}", t) else f"{d} {t}".strip()),
                     "url": "https://mops.twse.com.tw/mops/#/web/t05sr01_1", "desc": expl, "codes": [code]})
        n += 1
    return n
mops("https://openapi.twse.com.tw/v1/opendata/t187ap04_L", "上市")
if not any(x for x in news if x.get("mkt") == "上櫃"):
    for u in ("https://www.tpex.org.tw/openapi/v1/t187ap04_O", "https://www.tpex.org.tw/openapi/v1/mopsfe_t187ap04_O"):
        if mops(u, "上櫃"):
            break

# ---------- 2. 非科技海外題材（格式同 us-link cats） ----------
US2 = [["CL=F", "WTI 原油期貨", "美"], ["BZ=F", "布蘭特原油期貨", "歐"], ["XOM", "埃克森美孚", "美"], ["CVX", "雪佛龍", "美"],
       ["DAL", "達美航空", "美"], ["UAL", "聯合航空", "美"], ["JETS", "航空 ETF", "美"],
       ["HG=F", "銅期貨", "美"], ["FCX", "自由港麥克墨蘭", "美"], ["SCCO", "南方銅業", "美"],
       ["GEV", "GE Vernova", "美"], ["PWR", "Quanta Services", "美"], ["HUBB", "Hubbell", "美"], ["ETN", "伊頓", "美"],
       ["CEG", "Constellation Energy", "美"], ["CCJ", "Cameco", "美"], ["SMR", "NuScale", "美"], ["OKLO", "Oklo", "美"],
       ["CRWD", "CrowdStrike", "美"], ["PANW", "Palo Alto", "美"], ["FTNT", "Fortinet", "美"], ["ZS", "Zscaler", "美"],
       ["XBI", "生技 ETF", "美"], ["IBB", "那斯達克生技 ETF", "美"]]
TW2 = {"6505": "台塑化", "2610": "華航", "2618": "長榮航", "1609": "大亞", "8358": "金居", "2009": "第一銅",
       "1519": "華城", "1513": "中興電", "1503": "士電", "9933": "中鼎",
       "6245": "立端", "6590": "普鴻", "7765": "中華資安", "3529": "力旺", "4919": "新唐", "6690": "安碁資訊",
       "6446": "藥華藥", "4174": "浩鼎", "6472": "保瑞"}
CATS2 = [
    {"id": "oil", "name": "原油／煉油", "hint": "看國際油價與美國油公司；油價跌對煉油庫存偏空", "us": ["CL=F", "BZ=F", "XOM", "CVX"],
     "tw": [["6505", "peer", "煉油同業，油價跌可能有庫存損失"]]},
    {"id": "air", "name": "航空", "hint": "看美國航空股；油價跌對航空燃油成本偏多（與原油反向）", "us": ["DAL", "UAL", "JETS"],
     "tw": [["2610", "peer", "航空同業"], ["2618", "peer", "航空同業"]]},
    {"id": "copper", "name": "銅／線纜銅箔", "hint": "看銅價與銅礦公司；原料漲價能否轉嫁才是關鍵", "us": ["HG=F", "FCX", "SCCO"],
     "tw": [["2009", "theme", "銅材，隨銅價波動"], ["1609", "theme", "電線電纜，銅價題材"], ["8358", "theme", "銅箔，銅價題材"]]},
    {"id": "grid", "name": "電網／重電", "hint": "看美國電網設備與工程公司；台廠要看北美接單", "us": ["GEV", "PWR", "HUBB", "ETN"],
     "tw": [["1519", "peer", "變壓器同業"], ["1513", "peer", "高壓開關、變壓器同業"], ["1503", "peer", "重電設備同業"]]},
    {"id": "nuclear", "name": "核電", "hint": "看美國核電營運、鈾礦與小型核電公司", "us": ["CEG", "CCJ", "SMR", "OKLO"],
     "tw": [["9933", "theme", "核電工程題材"]], "none": "台股沒有核電設備直接對應：未確認"},
    {"id": "security", "name": "資安／後量子密碼", "hint": "看美國資安軟體公司；台廠要看客戶實際採購", "us": ["CRWD", "PANW", "FTNT", "ZS"],
     "tw": [["7765", "peer", "資安服務同業"], ["6690", "peer", "資安服務同業"], ["6245", "theme", "資安網通設備題材"],
            ["6590", "theme", "後量子密碼方案題材"], ["3529", "theme", "安全 IP 題材"], ["4919", "theme", "安全微控制器題材"]]},
    {"id": "biotech", "name": "生技", "hint": "看美國生技 ETF；個股仍看自己的藥證與營收", "us": ["XBI", "IBB"],
     "tw": [["6446", "theme", "生技族群氣氛"], ["6472", "theme", "生技族群氣氛"], ["4174", "theme", "生技族群氣氛"]]},
]

def yahoo(sym, rng="3mo", quiet=False):
    n0 = len(errors)
    j = jget(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval=1d")
    if quiet:
        del errors[n0:]
    try:
        res = j["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        rows = []
        for i, ts in enumerate(res["timestamp"]):
            o, h, l, c, v = q["open"][i], q["high"][i], q["low"][i], q["close"][i], q["volume"][i]
            if c is None or o is None:
                continue
            tz = res["meta"].get("gmtoffset", 0)
            d = datetime.fromtimestamp(ts + tz, timezone.utc).strftime("%Y-%m-%d")
            if rows and rows[-1]["d"] == d:
                rows.pop()
            rows.append({"d": d, "o": o, "h": h, "l": l, "c": c, "v": v or 0})
        return rows, res["meta"].get("marketState", "")
    except Exception:
        return None, ""

STATE = {"REGULAR": "盤中", "PRE": "盤前", "PREPRE": "盤前", "POST": "盤後", "POSTPOST": "盤後", "CLOSED": "收盤"}
us2 = {}
for t, n, reg in US2:
    rows, st = yahoo(t, "1mo")
    if not rows or len(rows) < 6:
        us2[t] = {"t": t, "name": n, "reg": reg, "ok": False}
        continue
    L, P, F = rows[-1], rows[-2], rows[-6]
    us2[t] = {"t": t, "name": n, "reg": reg, "ok": True, "date": L["d"], "last": round(L["c"], 2),
              "chg": round((L["c"] / P["c"] - 1) * 100, 2), "chg5": round((L["c"] / F["c"] - 1) * 100, 2),
              "stateTxt": STATE.get(st, "收盤")}
    time.sleep(0.3)

stocks = {}
try:
    have = set(json.load(open("feed/zt_input.json")).get("stocks", {}).keys())
except Exception:
    have = set()

def tw_rows(code):
    for suf in (".TW", ".TWO"):
        rows, _ = yahoo(code + suf, "3mo", quiet=True)
        if rows and len(rows) >= 21:
            return rows
    return None

twq = {}
for code in TW2:
    rows = tw_rows(code)
    if not rows:
        errors.append(f"yahoo tw {code}: 無資料")
        continue
    twq[code] = rows
    if code not in have:
        rr = rows[::-1][:21]
        closes = [r["c"] for r in rr]
        ma = lambda k: round(sum(closes[:k]) / k, 2)
        m5, m10, m20 = ma(5), ma(10), ma(20)
        top, close = max(m5, m10, m20), round(closes[0], 2)
        line = "站上三線" if close > top else ("待突破" if top <= close * 1.08 else "離三線太遠")
        fr = lambda r: f"{r['d'][2:].replace('-', '/')} {r['o']:g} {r['h']:g} {r['l']:g} {r['c']:g} {round(r['v'] / 1000)}"
        stocks[code] = {"date": rr[0]["d"][2:].replace("-", "/"), "close": close, "chg": round((closes[0] / closes[1] - 1) * 100, 2),
                        "ma": {"ma5": m5, "ma10": m10, "ma20": m20}, "top": top, "gapPct": round((top / close - 1) * 100, 2),
                        "line": line, "rows": [fr(r) for r in rr], "src": "Yahoo（未經網站 stock 函式核對）"}
    time.sleep(0.3)

cats = []
for c in CATS2:
    okk = [us2[t] for t in c["us"] if us2.get(t, {}).get("ok")]
    avg = round(sum(x["chg"] for x in okk) / len(okk), 2) if okk else None
    tw = []
    for code, rel, note in c["tw"]:
        rows = twq.get(code)
        row = {"code": code, "name": TW2[code], "rel": rel, "note": note, "ok": bool(rows), "stat": None}
        if rows and len(rows) >= 2:
            row.update({"date": rows[-1]["d"], "last": round(rows[-1]["c"], 2), "chg": round((rows[-1]["c"] / rows[-2]["c"] - 1) * 100, 2)})
        tw.append(row)
    cats.append({"id": c["id"], "name": c["name"], "hint": c["hint"], "us": c["us"], "avg": avg,
                 "usUp": sum(1 for x in okk if x["chg"] > 0), "usN": len(okk), "tw": tw, "none": c.get("none")})

# ---------- 3. 三大法人（前一交易日） ----------
cand = set(have) | set(TW2)
for it in news:
    cand.update(it["codes"])
inst = {"date": None, "rows": {}, "topTrustBuy": [], "topForeignBuy": [], "topTrustSell": [], "topForeignSell": []}
allrows = []

def num(s):
    try:
        return int(str(s).replace(",", "").strip() or 0)
    except Exception:
        return 0

def pick(fields, row, pats):
    for i, f in enumerate(fields):
        if all(re.search(p, f) for p in pats):
            return num(row[i])
    return None

for back in range(0, 8):
    d = now - timedelta(days=back)
    if back == 0 and now.hour < 16:
        continue
    if d.weekday() >= 5:
        continue
    j = jget(f"https://www.twse.com.tw/rwd/zh/fund/T86?date={d:%Y%m%d}&selectType=ALLBUT0999&response=json", tries=1)
    if not j or j.get("stat") != "OK" or not j.get("data"):
        continue
    F = j.get("fields", [])
    for r in j["data"]:
        code = str(r[0]).strip()
        if not re.fullmatch(r"\d{4}", code):
            continue
        allrows.append({"code": code, "name": str(r[1]).strip(), "mkt": "上市",
                        "foreign": pick(F, r, [r"外陸資買賣超", r"不含"]), "trust": pick(F, r, [r"投信買賣超"]),
                        "dealer": pick(F, r, [r"^自營商買賣超股數$"]), "total": pick(F, r, [r"三大法人買賣超"])})
    inst["date"] = f"{d:%Y-%m-%d}"
    # 上櫃同一天
    roc = f"{d.year - 1911}/{d:%m/%d}"
    tj = jget(f"https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade?type=Daily&sect=EW&date={d:%Y/%m/%d}&response=json", tries=1)
    tabs = (tj or {}).get("tables") or []
    if tabs and tabs[0].get("data"):
        F2, rows2 = tabs[0].get("fields", []), tabs[0]["data"]
    else:
        oj = jget(f"https://www.tpex.org.tw/web/stock/3insti/daily_trade/3itrade_hedge_result.php?l=zh-tw&o=json&se=EW&t=D&d={roc}", tries=1)
        F2, rows2 = [], (oj or {}).get("aaData") or []
    inst["tpexFields"] = F2
    for r in rows2:
        code = str(r[0]).strip()
        if not re.fullmatch(r"\d{4}", code):
            continue
        if F2 and any("外資" in f for f in F2):
            fo = pick(F2, r, [r"外資及陸資", r"不含", r"買賣超"]); tr = pick(F2, r, [r"投信", r"買賣超"])
            de = pick(F2, r, [r"^自營商", r"買賣超"]); to = pick(F2, r, [r"三大法人", r"買賣超"])
        else:  # 欄位名稱只有「買進股數／賣出股數／買賣超股數」時依位置：：外資(不含自營)買賣超=4、投信買賣超=13、自營商買賣超=22、合計=23
            fo, tr, de, to = (num(r[i]) if len(r) > i else None for i in (4, 13, 22, 23))
        allrows.append({"code": code, "name": str(r[1]).strip(), "mkt": "上櫃", "foreign": fo, "trust": tr, "dealer": de, "total": to})
    if not rows2:
        errors.append(f"上櫃三大法人 {d:%Y-%m-%d} 未取得")
    break
if not inst["date"]:
    errors.append("三大法人未取得")
lots = lambda v: None if v is None else round(v / 1000)
for r in allrows:
    for k in ("foreign", "trust", "dealer", "total"):
        r[k] = lots(r[k])  # 股 → 張
    if r["code"] in cand:
        inst["rows"][r["code"]] = r
key = lambda k: [x for x in allrows if x.get(k) is not None]
inst["topTrustBuy"] = sorted(key("trust"), key=lambda x: -x["trust"])[:20]
inst["topForeignBuy"] = sorted(key("foreign"), key=lambda x: -x["foreign"])[:20]
inst["topTrustSell"] = sorted(key("trust"), key=lambda x: x["trust"])[:10]
inst["topForeignSell"] = sorted(key("foreign"), key=lambda x: x["foreign"])[:10]
inst["unit"] = "張"

# ---------- 4. 主篩選（2026-12-09 使用者指定：二筒漲停寶寶條件全部吻合） ----------
# 必要：前一日收盤漲停、收盤站上 5／10／20 日線。加分：月營收連續三個月創高、單月營收月增、收盤創近 20 日新高、最新累計 EPS > 0。
# 母體＝tong.limitUp（網站 zt-extra：漲 ≥ 9.4%、成交 ≥ 0.5 億，成交額前 30）。營收與 EPS 來自 FinMind 公開資料（月營收自 2024-01 起算「收錄期間」）。
def tick(p):
    return 0.01 if p < 10 else 0.05 if p < 50 else 0.1 if p < 100 else 0.5 if p < 500 else 1 if p < 1000 else 5

def limit_price(prev):
    x = prev * 1.1
    t = tick(x)
    return round(int(x / t + 1e-9) * t, 2)

main = {"rule": "必要：收盤漲停＋站上三線；加分：營收連三月創高、營收月增、20 日新高、累計 EPS>0", "date": None, "rows": [], "full": []}
try:
    zin = json.load(open("feed/zt_input.json"))
except Exception:
    zin = {}
tong = zin.get("tong") or {}
main["date"] = tong.get("date")
zst = zin.get("stocks") or {}

def fm(dataset, code, start):
    j = jget(f"https://api.finmindtrade.com/api/v4/data?dataset={dataset}&data_id={code}&start_date={start}", tries=2)
    return (j or {}).get("data") or []

for r in tong.get("limitUp") or []:
    code = str(r.get("c"))
    row = {"code": code, "name": r.get("n"), "close": r.get("close"), "chg": r.get("chg"), "amt": r.get("amt")}
    s = zst.get(code) or stocks.get(code)
    rows = None
    if s and s.get("rows"):
        rows = [x.split() for x in s["rows"]]
    else:
        yr = tw_rows(code)
        if yr:
            rows = [[x["d"][2:].replace("-", "/"), x["o"], x["h"], x["l"], x["c"], round(x["v"] / 1000)] for x in yr[::-1][:21]]
    if not rows or len(rows) < 21:
        row["error"] = "日線不足"
        main["rows"].append(row)
        continue
    closes = [float(x[4]) for x in rows]
    ma = {k: round(sum(closes[:n]) / n, 2) for k, n in (("ma5", 5), ("ma10", 10), ("ma20", 20))}
    close, prev = closes[0], closes[1]
    row.update({"date": rows[0][0], "close": close, "chg": round((close / prev - 1) * 100, 2), "ma": ma,
                "limit": limit_price(prev)})
    row["isLimit"] = close >= row["limit"] - 1e-9
    row["above3"] = close > max(ma.values())
    row["hi20"] = close >= max(closes[:20]) - 1e-9
    # 月營收
    rv = fm("TaiwanStockMonthRevenue", code, "2024-01-01")
    seq = sorted(((int(x.get("revenue_year", 0)), int(x.get("revenue_month", 0)), float(x.get("revenue") or 0)) for x in rv if x.get("revenue")))
    if len(seq) >= 4:
        revs = [x[2] for x in seq]
        row["revLatest"] = f"{seq[-1][0]}-{seq[-1][1]:02d}"
        row["rev3High"] = all(revs[i] > max(revs[:i]) for i in (len(revs) - 3, len(revs) - 2, len(revs) - 1))
        row["revMoM"] = revs[-1] > revs[-2]
        row["revMoMPct"] = round((revs[-1] / revs[-2] - 1) * 100, 2) if revs[-2] else None
    else:
        row["rev3High"] = row["revMoM"] = None
    # 累計 EPS（最新一年已公布各季加總）
    fs = [x for x in fm("TaiwanStockFinancialStatements", code, f"{now.year - 1}-01-01") if x.get("type") == "EPS"]
    if fs:
        yr = max(x["date"][:4] for x in fs)
        qs = sorted(x["date"] for x in fs if x["date"][:4] == yr)
        row["eps"] = round(sum(float(x["value"]) for x in fs if x["date"][:4] == yr), 2)
        row["epsNote"] = f"{yr} 年前 {len(qs)} 季累計"
        row["epsPos"] = row["eps"] > 0
    else:
        row["eps"], row["epsPos"], row["epsNote"] = None, None, "無累計 EPS，無法判定"
    row["need"] = bool(row["isLimit"] and row["above3"])
    row["bonus"] = sum(1 for k in ("rev3High", "revMoM", "hi20", "epsPos") if row.get(k) is True)
    row["full"] = row["need"] and row["bonus"] == 4
    lv = (tong.get("levels") or {}).get(code) or {}
    for k in ("s1", "s2", "r1", "r2"):
        row[k] = (lv.get(k) or {}).get("v")
    main["rows"].append(row)
    time.sleep(0.5)
main["rows"].sort(key=lambda x: (not x.get("full"), not x.get("need"), -(x.get("bonus") or 0), -(x.get("amt") or 0)))
main["full"] = [x["code"] for x in main["rows"] if x.get("full")]

out = {"generated": now.strftime("%Y-%m-%dT%H:%M"), "news": news, "inst": inst, "us": list(us2.values()), "cats": cats,
       "stocks": stocks, "main": main, "errors": errors}
os.makedirs("feed", exist_ok=True)
json.dump(out, open("feed/zt_extra.json", "w"), ensure_ascii=False, indent=1)
cnt = {s: sum(1 for x in news if x["src"] == s) for s in ("鉅亨網", "MoneyDJ", "公開資訊觀測站")}
print(f"main {main['date']} 全符合 {main['full']} / 母體 {len(main['rows'])}")
print(f"news {cnt} | inst {inst['date']} rows {len(inst['rows'])}/{len(allrows)} | us2 ok {sum(1 for x in us2.values() if x.get('ok'))}/{len(us2)} | cats {len(cats)} | stocks {len(stocks)} | errors {len(errors)}")
for e in errors[:15]:
    print("ERR", e)
