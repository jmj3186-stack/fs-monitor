"""GitHub Actions에서 10분마다 실행되는 수집 스크립트.

1) 각 사이트 수집 → 2) 새 글 판별 → 3) 텔레그램 발송 → 4) docs/data/*.json 저장
   (docs 폴더는 GitHub Pages 대시보드로 공개됨)
"""
import os
import re
import sys
import json
import time
import hashlib
import datetime as dt
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import collectors as C  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "docs" / "data"
DATA.mkdir(parents=True, exist_ok=True)
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
KST = dt.timezone(dt.timedelta(hours=9))
NOW = dt.datetime.now(KST)
TS = NOW.strftime("%Y-%m-%d %H:%M:%S")

TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
LAW_OC = os.environ.get("LAW_OC", "").strip()
MAX_FEED = 600
_owner, _, _repo = os.environ.get("GITHUB_REPOSITORY", "jmj3186-stack/fs-monitor").partition("/")
DASHBOARD = f"https://{_owner}.github.io/{_repo}/"


def load(name, default):
    p = DATA / name
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa
        return default


def save(name, obj):
    (DATA / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


state = load("state.json", {"seeded": {}, "smp_sent": ""})
feed = load("feed.json", [])
feed = [i for i in feed if "작성일 " not in i.get("title", "")]  # 예전 형식 제목 정리
seen = {i["id"] for i in feed} | set(state.get("old_ids", []))


# ───────────── 공통 ─────────────
def is_important(title):
    t = (title or "").replace(" ", "").lower()
    return any(k.replace(" ", "").lower() in t for k in CFG["alert_keywords"])


def item_id(it):
    key = ("news|" + it["title"]) if it["category"] == "news" else (it["source"] + "|" + it["url"] + "|" + it["title"])
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def esc(s):
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def tg_send(text):
    if not (TG_TOKEN and TG_CHAT):
        return False
    try:
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", json={
            "chat_id": TG_CHAT, "text": text, "parse_mode": "HTML",
            "disable_web_page_preview": True}, timeout=15)
        if not r.ok:
            print("[텔레그램] 실패:", r.text[:200])
        return r.ok
    except Exception as e:  # noqa
        print("[텔레그램] 오류:", e)
        return False


CAT_LABEL = {"notice": "📢 공고·공지", "law": "⚖️ 법령·고시", "news": "📰 뉴스", "bid": "📝 KPX 입찰"}


def should_notify(it):
    t = CFG["telegram"]
    cat = it["category"]
    if cat == "notice":
        return t.get("notify_notices", True)
    if cat == "law":
        return t.get("notify_laws", True)
    if cat == "bid":
        return t.get("notify_kpx_bids", False)
    if cat == "news":
        mode = t.get("notify_news", "alert_keywords_only")
        return mode == "all" or (mode == "alert_keywords_only" and it.get("important"))
    return False


CAT_ORDER = ["notice", "law", "bid", "news"]


def arrow(p):
    return f"▲{p:.1f}%" if p > 0 else (f"▼{abs(p):.1f}%" if p < 0 else "보합")


def market_lines(market):
    """SMP·유가 요약 블록."""
    out = []
    smp = market.get("smp") or []
    if smp:
        d = smp[-1]
        p = smp[-2] if len(smp) > 1 else None
        diff = f" (전일 {d['avg'] - p['avg']:+.2f})" if p else ""
        out += ["", f"⚡ <b>SMP</b> (전력거래소 · {esc(d['day'])} 기준)",
                f"육지 평균 <b>{d['avg']:.2f}</b>원/kWh{diff} · 최고 {d['max']:.2f} · 최저 {d['min']:.2f}"]
    mk = {x["name"]: x for x in market.get("markets") or []}
    if mk:
        out += ["", f"🛢 <b>국제유가·가스 선물</b> (Yahoo Finance · {esc((market.get('market_updated') or '')[:10])} 기준)"]
        oil = [f"{n} ${mk[n]['price']:.2f}/bbl ({arrow(mk[n]['change_pct'])})" for n in ("Brent", "WTI") if n in mk]
        if oil:
            out.append(" · ".join(oil))
        etc = []
        if "Henry Hub" in mk:
            etc.append(f"Henry Hub ${mk['Henry Hub']['price']:.2f}/MMBtu")
        if "TTF 가스" in mk:
            etc.append(f"TTF €{mk['TTF 가스']['price']:.2f}/MWh")
        if "원/달러" in mk:
            etc.append(f"원/달러 {mk['원/달러']['price']:,.1f}")
        if etc:
            out.append(" · ".join(etc))
    return out


def link_text(it):
    if it["category"] == "news":
        return f"{esc(it['source'])} 기사 보기"
    host = it["url"].split("/")[2] if it["url"].count("/") >= 2 else ""
    return f"{esc(host.replace('www.', ''))} 원문 보기"


def item_lines(group_items):
    out = []
    for cat in CAT_ORDER:
        group = [i for i in group_items if i["category"] == cat]
        if not group:
            continue
        group.sort(key=lambda i: i.get("date", ""), reverse=True)          # 최신순
        group.sort(key=lambda i: -int(i.get("important", 0)))            # 핵심 먼저
        out += ([""] if not out or out[-1] else []) + [f"{CAT_LABEL[cat]} ({len(group)})"]
        for it in group:
            star = "⭐ " if it.get("important") else ""
            meta = " · ".join(x for x in [esc(it.get("source", "")),
                                         esc(it.get("org", "")) if it["category"] != "news" else "",
                                         esc(it.get("date", ""))] if x)
            out += [f"{star}<b>{esc(it['title'])}</b>", meta,
                    f"출처: <a href=\"{esc(it['url'])}\">{link_text(it)}</a>", ""]
    return out


def notify(items, market, daily=False, recent=None):
    """핵심 → SMP·유가 → 그 밖의 소식 순서의 브리핑을 텔레그램 한 통으로 보낸다."""
    items = [i for i in items if should_notify(i)]
    if not items and not daily:
        return
    new_ids = {i["id"] for i in items}
    pool = items + [i for i in (recent or []) if i["id"] not in new_ids]
    rank = {"notice": 0, "law": 1, "bid": 2, "news": 3}
    imp = sorted([i for i in pool if i.get("important")], key=lambda i: i.get("date", ""), reverse=True)
    imp.sort(key=lambda i: (i["id"] not in new_ids, rank.get(i["category"], 9)))   # 새 글·공고 먼저
    oth = [i for i in pool if not i.get("important")]

    tag = "수동 브리핑" if os.environ.get("MANUAL_RUN") == "1" else ("아침 브리핑" if daily else "새 글 알림")
    lines = [f"🔔 <b>[{tag}] 집단에너지 FS 에너지 브리핑</b>",
             f"조회 시각: {NOW.strftime('%Y.%m.%d %H:%M')} KST"]
    if imp:
        lines += ["", f"⭐ <b>핵심 {len(imp)}건</b>", ""]
        for it in imp:
            icon = CAT_LABEL.get(it["category"], "🔔").split()[0]
            new_tag = "🆕 " if daily and it["id"] in new_ids else ""
            meta = " · ".join(x for x in [esc(it.get("source", "")),
                                         esc(it.get("org", "")) if it["category"] != "news" else "",
                                         esc(it.get("date", ""))] if x)
            lines += [f"{new_tag}{icon} <b>{esc(it['title'])}</b>", meta,
                      f"출처: <a href=\"{esc(it['url'])}\">{link_text(it)}</a>", ""]
    while lines and not lines[-1]:
        lines.pop()
    lines += market_lines(market)
    if oth:
        lines += ["", f"📋 <b>그 밖의 소식 {len(oth)}건</b>"] + item_lines(oth)
    if not pool:
        lines += ["", "새로 올라온 공고·고시는 없습니다."]
    while lines and not lines[-1]:
        lines.pop()
    lines += ["", f"📊 <a href=\"{DASHBOARD}\">대시보드에서 전체 보기</a>"]
    # 텔레그램 한 통 최대 4096자 → 넘칠 때만 빈 줄(항목 경계)에서 나눠 보냄
    blocks, cur = [], []
    for ln in lines:
        cur.append(ln)
        if not ln:
            blocks.append("\n".join(cur) + "\n")
            cur = []
    if cur:
        blocks.append("\n".join(cur))
    msg = ""
    for b in blocks:
        if msg and len(re.sub(r"<[^>]+>", "", msg + b)) > 3900:   # 텔레그램은 보이는 글자 수 기준
            tg_send(msg)
            time.sleep(1.1)
            msg = ""
        msg += b
    if msg.strip():
        tg_send(msg)


# ───────────── 실행 ─────────────
status = {"updated": TS, "jobs": [], "telegram": bool(TG_TOKEN and TG_CHAT), "law_api": bool(LAW_OC)}


def run(key, label, fn):
    t0 = time.time()
    try:
        res = fn()
        n = len(res) if isinstance(res, list) else None
        ok = bool(res) or key == "law"
        status["jobs"].append({"key": key, "label": label, "ok": ok, "count": n,
                               "secs": round(time.time() - t0, 1),
                               "error": "" if ok else "가져온 항목 0건 (사이트 접속 차단 가능성)"})
        return res
    except Exception as e:  # noqa
        print(f"[{label}] 오류: {e}")
        status["jobs"].append({"key": key, "label": label, "ok": False, "error": str(e)[:160],
                               "secs": round(time.time() - t0, 1)})
        return None


new_items = []


def ingest(collector, items):
    if items is None:
        return
    first = not state["seeded"].get(collector)
    for it in items:
        if not it.get("title"):
            continue
        it["id"] = item_id(it)
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        it["important"] = 1 if is_important(it["title"]) else 0
        it["first_seen"] = TS
        feed.append(it)
        if not first:
            new_items.append(it)
    if items:
        state["seeded"][collector] = True


ingest("kpx", run("kpx", "전력거래소", C.kpx_boards))
ingest("mcee", run("mcee", "기후에너지환경부", lambda: C.mcee_boards(CFG["energy_keywords"])))
ingest("news", run("news", "뉴스", lambda: C.google_news(CFG["news_queries"])))
if LAW_OC and (NOW.minute < 10 or not state["seeded"].get("law")):   # 법령은 1시간에 한 번
    ingest("law", run("law", "국가법령정보", lambda: C.law_search(LAW_OC, CFG["law_queries"])))

market = load("market.json", {})
m = run("market", "국제 유가·가스", C.market_prices)
if m:
    market["markets"], market["market_updated"] = m, NOW.strftime("%Y-%m-%d %H:%M")
smp = run("smp", "SMP", C.kpx_smp)
if smp:
    market["smp"], market["smp_updated"] = smp, NOW.strftime("%Y-%m-%d %H:%M")

# 하루 한 번(오전 7시 이후 첫 수집) 새 글이 없어도 SMP·유가 브리핑 발송
# Actions 탭에서 직접 'Run workflow' 하면 바로 브리핑을 받아볼 수 있음
daily = (CFG["telegram"].get("daily_smp_summary") and TG_TOKEN and TG_CHAT
         and NOW.hour >= 7 and state.get("smp_sent") != NOW.strftime("%Y-%m-%d"))
daily = bool(daily or (TG_TOKEN and TG_CHAT and os.environ.get("MANUAL_RUN") == "1"))
if daily:
    state["smp_sent"] = NOW.strftime("%Y-%m-%d")
recent = []
if daily:   # 브리핑 때는 최근 소식을 정리해서 함께 보냄
    d3 = (NOW - dt.timedelta(days=3)).strftime("%Y-%m-%d")
    h24 = (NOW - dt.timedelta(hours=24)).strftime("%Y-%m-%d %H:%M")
    # 공고·고시: 최근 3일치 전부 / 뉴스: 최근 24시간 핵심 키워드 기사 중 비슷한 제목은 하나만
    docs_ = [i for i in feed if i["category"] in ("notice", "law") and should_notify(i) and i.get("date", "") >= d3]
    news_, seen_sh = [], []
    for i in sorted(feed, key=lambda x: x.get("date", ""), reverse=True):
        if i["category"] != "news" or not i.get("important") or i.get("date", "") < h24:
            continue
        t = "".join(ch for ch in i["title"] if ch.isalnum())
        sh = {t[k:k + 2] for k in range(len(t) - 1)}
        if any(len(sh & o) / max(1, len(sh | o)) > 0.3 for o in seen_sh):
            continue
        seen_sh.append(sh)
        news_.append(i)
    recent = docs_[:10] + news_[:6]
notify(new_items, market, daily, recent)

# 최신순 정렬, 오래된 건 잘라내되 id는 기억(재알림 방지)
feed.sort(key=lambda i: (i.get("first_seen", ""), i.get("date", "")), reverse=True)
if len(feed) > MAX_FEED:
    state["old_ids"] = list(dict.fromkeys(state.get("old_ids", []) + [i["id"] for i in feed[MAX_FEED:]]))[-5000:]
    del feed[MAX_FEED:]

save("feed.json", feed)
save("market.json", market)
save("status.json", status)
save("state.json", state)
print(f"완료: 새 항목 {len(new_items)}건, 전체 {len(feed)}건")
