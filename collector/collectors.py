"""각 사이트에서 공고·고시·뉴스·가격을 가져오는 수집기 모음.

각 수집기는 dict 목록을 돌려준다.
  item: {source, category, title, url, date, org}
  category: notice(공고·공지) / law(법령·고시) / news(뉴스)
"""
import re
import html
import datetime as dt
import xml.etree.ElementTree as ET
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
TIMEOUT = (8, 25)  # (접속, 응답) 초

DATE_RE = re.compile(r"(20\d{2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{1,2})")


def norm_date(text):
    m = DATE_RE.search(text or "")
    if not m:
        return ""
    y, mo, d = m.groups()
    return f"{y}-{int(mo):02d}-{int(d):02d}"


def clean(t):
    return re.sub(r"\s+", " ", html.unescape(t or "")).strip()


def get(url, **kw):
    r = S.get(url, timeout=TIMEOUT, **kw)
    r.raise_for_status()
    if not r.encoding or r.encoding.lower() == "iso-8859-1":
        r.encoding = r.apparent_encoding
    return r


# ─────────────────────────── 전력거래소(KPX) ───────────────────────────
KPX = "https://www.kpx.or.kr"
KPX_BOARDS = [
    # (표시명, 목록 URL, 카테고리)
    ("KPX 공지사항", "/board.es?mid=a11201000000&bid=0042", "notice"),
    ("KPX 시장개선", "/board.es?mid=a11203000000&bid=0209", "notice"),
    ("KPX 종합자료실", "/board.es?mid=a11204000000&bid=0045", "notice"),
    ("KPX 보도자료", "/gallery.es?mid=a11205000000&bid=0022", "notice"),
    ("KPX 입찰공고", "/board.es?mid=a11101020000&bid=0235", "bid"),
]


def kpx_boards():
    out = []
    for name, path, cat in KPX_BOARDS:
        try:
            soup = BeautifulSoup(get(KPX + path).text, "html.parser")
        except Exception as e:  # noqa
            print(f"[KPX] {name} 실패: {e}")
            continue
        links = soup.select("tbody tr") or soup.select("li")
        for row in links:
            a = row.find("a", href=re.compile(r"list_no="))
            if not a:
                continue
            title = clean(a.get_text(" "))
            title = re.sub(r"^새글\s*", "", title)
            title = re.sub(r"\s*작성일\s*\d{4}[/.-]\d{1,2}[/.-]\d{1,2}.*$", "", title)
            date_td = row.find(attrs={"aria-label": "등록일"})
            date = norm_date(date_td.get_text() if date_td else row.get_text(" "))
            writer = row.find(attrs={"aria-label": "작성자"})
            out.append({
                "source": name, "category": cat, "title": title,
                "url": urljoin(KPX, a["href"].split("&tag=")[0]),
                "date": date, "org": clean(writer.get_text()) if writer else "전력거래소",
            })
    return out


def kpx_smp():
    """KPX 육지 SMP – 최근 7일 x 24시간 표."""
    soup = BeautifulSoup(get(KPX + "/menu.es?mid=a10404080100").text, "html.parser")
    table = None
    for t in soup.select("table"):
        cap = t.find("caption")
        if cap and "육지" in cap.get_text():
            table = t
            break
    table = table or soup.select_one("table.conTable")
    if not table:
        raise RuntimeError("SMP 표를 찾지 못함")
    days = [clean(th.get_text(" ")) for th in table.select("thead th")][1:]
    hours = {}
    for tr in table.select("tbody tr"):
        tds = [clean(td.get_text()) for td in tr.find_all("td")]
        if not tds or not re.match(r"^\d+h$", tds[0]):
            continue
        hours[tds[0]] = [float(v) if re.match(r"^[\d.]+$", v) else None for v in tds[1:]]
    series = []
    for i, d in enumerate(days):
        vals = [hours[h][i] for h in sorted(hours, key=lambda x: int(x[:-1])) if i < len(hours[h])]
        vals = [v for v in vals if v is not None]
        if not vals:
            continue
        series.append({
            "day": d, "hourly": vals,
            "avg": round(sum(vals) / len(vals), 2), "max": max(vals), "min": min(vals),
        })
    if not series:
        raise RuntimeError("SMP 데이터 없음")
    return series


# ─────────────────────────── 기후에너지환경부 ───────────────────────────
MCEE = "https://www.mcee.go.kr"
MCEE_BOARDS = [
    ("기후부 공지·공고", "/home/web/index.do?menuId=10524", "notice"),
    ("기후부 보도자료", "/home/web/index.do?menuId=10598", "notice"),
    ("기후부 고시·훈령", "/home/web/index.do?menuId=71", "law"),
    ("기후부 입법예고", "/home/web/index.do?menuId=68", "law"),
]


def mcee_boards(energy_keywords):
    out = []
    for name, path, cat in MCEE_BOARDS:
        try:
            soup = BeautifulSoup(get(MCEE + path).text, "html.parser")
        except Exception as e:  # noqa
            print(f"[기후부] {name} 실패: {e}")
            if isinstance(e, requests.exceptions.ConnectionError):
                break  # 사이트 접속 자체가 안 되면 나머지 게시판도 건너뜀
            continue
        for row in soup.select("tbody tr"):
            a = row.find("a", href=True)
            if not a:
                continue
            title = clean(a.get("title") or a.get_text(" "))
            title = re.sub(r"\s*새창으로 연결$", "", title)
            test = title.replace("기후에너지환경부", "").lower()
            if not any(k.lower() in test for k in energy_keywords):
                continue  # 환경 분야 글은 제외, 에너지 관련만
            tds = [clean(td.get_text(" ")) for td in row.find_all("td")]
            org = ""
            if cat == "notice" and len(tds) >= 3:
                org = tds[2]
            href = re.sub(r";jsessionid=[^?]+", "", a["href"])
            out.append({
                "source": name, "category": cat, "title": title,
                "url": urljoin(MCEE, href), "date": norm_date(row.get_text(" ")),
                "org": org or "기후에너지환경부",
            })
    return out


# ─────────────────────────── 국가법령정보센터 (선택) ───────────────────────────
def _ymd(v):
    s = re.sub(r"\D", "", str(v))
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if len(s) >= 8 else ""


def law_search(oc, queries):
    """국가법령정보 Open API. OC(가입 이메일 @ 앞부분)가 있어야 동작."""
    if not oc:
        return []
    out = []
    for q in queries:
        for target, root, node, name_key, date_key, kind in [
            ("admrul", "AdmRulSearch", "admrul", "행정규칙명", "발령일자", "행정규칙"),
            ("law", "LawSearch", "law", "법령명한글", "공포일자", "법령"),
        ]:
            url = (f"https://www.law.go.kr/DRF/lawSearch.do?OC={quote(oc)}&target={target}"
                   f"&type=JSON&query={quote(q)}&display=10&sort=ddes")
            try:
                data = get(url).json()
            except Exception as e:  # noqa
                print(f"[법령] {q}/{target} 실패: {e}")
                continue
            rows = (data.get(root) or {}).get(node) or []
            if isinstance(rows, dict):
                rows = [rows]
            for r in rows:
                title = clean(r.get(name_key, ""))
                link = r.get("행정규칙상세링크") or r.get("법령상세링크") or ""
                kind_txt = r.get("행정규칙종류") or r.get("법령구분명") or kind
                out.append({
                    "source": f"법령정보 · {kind_txt}", "category": "law",
                    "title": title, "url": urljoin("https://www.law.go.kr", link),
                    "date": _ymd(r.get(date_key, "")),
                    "org": clean(r.get("소관부처명", "")),
                })
    return out


# ─────────────────────────── 뉴스 (Google News RSS) ───────────────────────────
def google_news(queries):
    out = []
    for q in queries:
        url = (f"https://news.google.com/rss/search?q={quote(q + ' when:2d')}"
               f"&hl=ko&gl=KR&ceid=KR:ko")
        try:
            root = ET.fromstring(get(url).content)
        except Exception as e:  # noqa
            print(f"[뉴스] {q} 실패: {e}")
            continue
        for it in root.iter("item"):
            title = clean(it.findtext("title"))
            press = clean(it.findtext("source")) or ""
            if press and title.endswith(" - " + press):
                title = title[: -len(press) - 3]
            pub = it.findtext("pubDate") or ""
            try:
                d = dt.datetime.strptime(pub[:25], "%a, %d %b %Y %H:%M:%S")
                d = d + dt.timedelta(hours=9)  # GMT → KST
                date = d.strftime("%Y-%m-%d %H:%M")
            except Exception:  # noqa
                date = ""
            out.append({
                "source": press or "뉴스", "category": "news", "title": title,
                "url": it.findtext("link") or "", "date": date, "org": q,
            })
    return out


# ─────────────────────────── 국제 유가·가스·환율 ───────────────────────────
MARKET_SYMBOLS = [
    ("WTI", "CL=F", "$/bbl"),
    ("Brent", "BZ=F", "$/bbl"),
    ("Henry Hub", "NG=F", "$/MMBtu"),
    ("TTF 가스", "TTF=F", "€/MWh"),
    ("원/달러", "KRW=X", "원"),
]


def market_prices():
    out = []
    for name, sym, unit in MARKET_SYMBOLS:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym)}?range=1mo&interval=1d"
        try:
            j = get(url).json()["chart"]["result"][0]
            meta = j["meta"]
            closes = [c for c in j["indicators"]["quote"][0]["close"] if c is not None]
            price = meta.get("regularMarketPrice") or closes[-1]
            prev = closes[-2] if len(closes) >= 2 else meta.get("chartPreviousClose")
            chg = (price - prev) / prev * 100 if prev else 0
            out.append({"name": name, "symbol": sym, "unit": unit,
                        "price": round(price, 2), "change_pct": round(chg, 2),
                        "spark": [round(c, 2) for c in closes[-22:]],
                        "time": meta.get("regularMarketTime")})
        except Exception as e:  # noqa
            print(f"[시세] {name} 실패: {e}")
    return out
