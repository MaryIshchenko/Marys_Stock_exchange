"""Public information the cloud runs can't reach, fetched on Mary's Mac and pushed to the repo.

Writes data/local/public_watch.json. Each part fails on its own ({"ok": false, "error": ...}).
  sec_insiders  Official SEC Form 4 filings: CEOs/directors/10% owners buying or selling Mary's US stocks (last 30 days)
  funds_13f     Big-name investors' latest quarterly holdings (13F) and what changed vs the quarter before
  yahoo         For holdings + ideas: latest headlines, analyst upgrades/downgrades, short interest
  reddit        How much retail investors on Reddit talk about each stock (ApeWisdom)
  polymarket    Prediction-market odds on US-Iran / Hormuz questions (for the oil radar)
  eia_gas       EIA weekly natural gas storage report text (Thursdays, for the El Nino radar)
Read-only: no logins, no trading. SEC asks every script to identify itself: set SEC_CONTACT="Your Name you@email.com".
"""
import json, os, re, sys, time, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
from outside_data import page_text, part  # shared helpers

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "local" / "public_watch.json"
CACHE = Path(__file__).resolve().parent / ".cache"          # git-ignored
NY = ZoneInfo("America/New_York")
SEC_UA = os.environ.get("SEC_CONTACT", "Marys Stock Exchange personal research contact@example.com")
WEB_UA = "Mozilla/5.0 (Macintosh; personal research script)"
FUNDS = {"Berkshire Hathaway (Buffett)": 1067983, "Pershing Square (Ackman)": 1336528,
         "Scion (Burry)": 1649339, "Bridgewater (Dalio)": 1350694, "Duquesne (Druckenmiller)": 1536411}


def fetch(url, sec=False, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": SEC_UA if sec else WEB_UA, "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    if sec: time.sleep(0.15)   # SEC allows 10 requests/second; stay well under
    return data.decode("utf-8", "replace")


def symbols():
    """Holdings from the morning sell plan + today's BUY ideas from the latest calls file if present."""
    hold = ROOT / "data" / "holdings_latest.json"
    own = [x["s"] for x in json.loads(hold.read_text()).get("items", [])] if hold.exists() else []
    ideas = []
    f = ROOT / "data" / "ideas_latest.json"
    if f.exists(): ideas = json.loads(f.read_text()).get("buys", [])
    return own, [s for s in ideas if s not in own]


# ---------- SEC Form 4 (company insiders) ----------
def sec_cik_map():
    CACHE.mkdir(exist_ok=True); f = CACHE / "sec_tickers.json"
    if not f.exists() or time.time() - f.stat().st_mtime > 7 * 86400:
        f.write_text(fetch("https://www.sec.gov/files/company_tickers.json", sec=True))
    return {v["ticker"].upper(): int(v["cik_str"]) for v in json.loads(f.read_text()).values()}


def parse_form4(xml, sym):
    """Open-market buys (P) and sells (S) from one Form 4 XML."""
    root = ET.fromstring(xml)
    t = lambda node, path: (node.findtext(path) or "").strip()
    who = t(root, "reportingOwner/reportingOwnerId/rptOwnerName")
    rel = root.find("reportingOwner/reportingOwnerRelationship")
    title = ""
    if rel is not None:
        title = t(rel, "officerTitle") or ("Director" if t(rel, "isDirector") in ("1", "true") else "") \
            or ("10% owner" if t(rel, "isTenPercentOwner") in ("1", "true") else "")
    out = []
    for tr in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = t(tr, "transactionCoding/transactionCode")
        if code not in ("P", "S"): continue   # skip grants, option exercises, tax withholding
        try:
            sh = float(t(tr, "transactionAmounts/transactionShares/value") or 0)
            px = float(t(tr, "transactionAmounts/transactionPricePerShare/value") or 0)
        except ValueError:
            continue
        out.append({"s": sym, "who": who.title(), "title": title, "side": "BUY" if code == "P" else "SELL",
                    "shares": sh, "price": px, "value": round(sh * px), "date": t(tr, "transactionDate/value")[:10]})
    return out


def sec_insiders(syms, days=30):
    ciks = sec_cik_map(); since = (datetime.now(NY) - timedelta(days=days)).date().isoformat()
    by, skipped = {}, []
    for s in syms:
        cik = ciks.get(s.replace(".", "-")) or ciks.get(s.split(".")[0])
        if not cik: skipped.append(s); continue
        sub = json.loads(fetch(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", sec=True))["filings"]["recent"]
        rows = []
        for form, acc, doc, fd in zip(sub["form"], sub["accessionNumber"], sub["primaryDocument"], sub["filingDate"]):
            if fd < since: break
            if form != "4": continue
            raw = doc.split("/")[-1]   # primaryDocument may point at the styled HTML; the raw XML has the same name
            try:
                rows += parse_form4(fetch(f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{raw}", sec=True), s)
            except Exception as e:
                print("form 4 skipped", s, acc, type(e).__name__)
        if rows: by[s] = sorted(rows, key=lambda r: r["date"], reverse=True)[:25]
    return {"ok": True, "by_symbol": by, "no_sec_filer": skipped,
            "note": "Foreign companies (ADRs like PBR.A, SONY, NU, XP) don't file Form 4, so they never show here."}


# ---------- 13F (big-name investors) ----------
def holdings_13f(cik, acc):
    idx = json.loads(fetch(f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/index.json", sec=True))
    names = [i["name"] for i in idx["directory"]["item"] if i["name"].lower().endswith(".xml") and "primary" not in i["name"].lower()]
    if not names: return {}
    xml = fetch(f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{names[0]}", sec=True)
    xml = re.sub(r'\sxmlns(:\w+)?="[^"]+"', "", xml); xml = re.sub(r"<(/?)\w+:", r"<\1", xml)   # drop namespaces
    pos = {}
    for it in ET.fromstring(xml).iter("infoTable"):
        name = (it.findtext("nameOfIssuer") or "").strip().upper()
        if (it.findtext("putCall") or "").strip(): continue
        v = float(it.findtext("value") or 0); sh = float(it.findtext("shrsOrPrnAmt/sshPrnamt") or 0)
        p = pos.setdefault(name, [0.0, 0.0]); p[0] += v; p[1] += sh
    return pos


def funds_13f():
    out = {}
    for fund, cik in FUNDS.items():
        try:
            sub = json.loads(fetch(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", sec=True))["filings"]["recent"]
            accs = [(a, d) for f, a, d in zip(sub["form"], sub["accessionNumber"], sub["filingDate"]) if f == "13F-HR"][:2]
            if not accs: continue
            cf = CACHE / f"13f_{cik}.json"
            cached = json.loads(cf.read_text()) if cf.exists() else {}
            if cached.get("acc") == accs[0][0]: out[fund] = cached["summary"]; continue
            now = holdings_13f(cik, accs[0][0]); prev = holdings_13f(cik, accs[1][0]) if len(accs) > 1 else {}
            tot = sum(v for v, _ in now.values()) or 1
            top = sorted(now.items(), key=lambda kv: -kv[1][0])[:10]
            def chg(n):
                a, b = now.get(n, [0, 0])[1], prev.get(n, [0, 0])[1]
                return None if not b else round((a / b - 1) * 100, 1)
            summary = {"filed": accs[0][1],
                       "top": [{"name": n, "pct": round(v / tot * 100, 1), "chg_shares_pct": chg(n)} for n, (v, _) in top],
                       "new": sorted(set(now) - set(prev))[:10], "sold_out": sorted(set(prev) - set(now))[:10]}
            CACHE.mkdir(exist_ok=True); cf.write_text(json.dumps({"acc": accs[0][0], "summary": summary}))
            out[fund] = summary
        except Exception as e:
            out[fund] = {"error": f"{type(e).__name__}: {e}"[:200]}
    return {"ok": True, "funds": out, "note": "13F filings come out quarterly, up to 45 days after the quarter ends. Stocks only (options left out)."}


# ---------- Yahoo: headlines, analyst changes, short interest ----------
def yahoo(syms):
    import yfinance as yf
    since = datetime.now(NY) - timedelta(days=7); out = {}
    for s in syms:
        t = yf.Ticker(s.replace(".", "-")); d = {}
        try:
            news = []
            for n in (t.news or [])[:8]:
                c = n.get("content", n)
                title = c.get("title"); when = c.get("pubDate") or c.get("providerPublishTime")
                prov = (c.get("provider") or {}).get("displayName") if isinstance(c.get("provider"), dict) else c.get("publisher")
                url = ((c.get("canonicalUrl") or {}).get("url") if isinstance(c.get("canonicalUrl"), dict) else c.get("link"))
                if isinstance(when, (int, float)): when = datetime.fromtimestamp(when, NY).isoformat()
                if title: news.append({"title": title, "when": str(when)[:16], "by": prov, "url": url})
            d["news"] = news[:5]
        except Exception as e: d["news_error"] = type(e).__name__
        try:
            ud = t.upgrades_downgrades
            if ud is not None and len(ud):
                ud = ud.reset_index(); col = ud.columns[0]
                rec = ud[ud[col] >= since.replace(tzinfo=None)] if hasattr(ud[col], "dt") else ud.head(0)
                d["analyst_changes"] = [{"date": str(r[col])[:10], "firm": r.get("Firm"), "action": r.get("Action"),
                                         "from": r.get("FromGrade"), "to": r.get("ToGrade")} for _, r in rec.head(5).iterrows()]
        except Exception as e: d["analyst_error"] = type(e).__name__
        try:
            info = t.info or {}
            if info.get("shortPercentOfFloat") is not None: d["short_pct_float"] = round(info["shortPercentOfFloat"] * 100, 1)
            if info.get("shortRatio") is not None: d["days_to_cover"] = info["shortRatio"]
        except Exception as e: d["info_error"] = type(e).__name__
        out[s] = d; time.sleep(0.5)
    return {"ok": True, "by_symbol": out}


# ---------- Reddit buzz, prediction markets, EIA ----------
def reddit(syms):
    rows = json.loads(fetch("https://apewisdom.io/api/v1.0/filter/all-stocks/page/1"))["results"]
    keep = [{"s": r["ticker"], "rank": r.get("rank"), "mentions": r.get("mentions"), "mentions_24h_ago": r.get("mentions_24h_ago")}
            for r in rows if r.get("ticker") in syms or (r.get("rank") or 999) <= 10]
    return {"ok": True, "rows": keep, "note": "Top-100 most-mentioned stocks on Reddit investing forums in the last 24h. Hype, not a signal."}


def polymarket():
    rows = json.loads(fetch("https://gamma-api.polymarket.com/markets?active=true&closed=false&limit=500&order=volume24hr&ascending=false"))
    hit = []
    for m in rows:
        q = m.get("question") or ""
        if re.search(r"\b(Iran|Hormuz|Israel)\b", q, re.I):
            try: odds = json.loads(m.get("outcomePrices") or "[]"); outs = json.loads(m.get("outcomes") or "[]")
            except ValueError: odds, outs = [], []
            hit.append({"q": q, "odds": dict(zip(outs, [round(float(o) * 100) for o in odds])), "ends": (m.get("endDate") or "")[:10],
                        "volume_24h": round(float(m.get("volume24hr") or 0)), "url": f"https://polymarket.com/event/{m.get('slug', '')}"})
    return {"ok": True, "markets": hit[:8]}


def eia_gas():
    if datetime.now(NY).weekday() != 3: return {"ok": False, "error": "only fetched on Thursdays"}
    return {"ok": True, "url": "https://ir.eia.gov/ngs/ngs.html", "text": page_text(fetch("https://ir.eia.gov/ngs/ngs.html"), 4000)}


def main(push=True):
    own, ideas = symbols(); us = own + ideas
    doc = {"fetched_at": datetime.now(NY).isoformat(timespec="seconds"), "date": datetime.now(NY).date().isoformat(),
           "owned": own, "ideas": ideas}
    doc["sec_insiders"] = part(lambda: sec_insiders(us))
    doc["funds_13f"] = part(funds_13f)
    doc["yahoo"] = part(lambda: yahoo(us))
    doc["reddit"] = part(lambda: reddit(set(us)))
    doc["polymarket"] = part(polymarket)
    doc["eia_gas"] = part(eia_gas)
    OUT.parent.mkdir(parents=True, exist_ok=True); OUT.write_text(json.dumps(doc, indent=1))
    print("public watch:", {k: v.get("ok") for k, v in doc.items() if isinstance(v, dict)})
    if push:
        from gitsync import commit_push
        commit_push([OUT], f"Local public data {doc['date']}: SEC insiders, 13F, headlines, odds")
    return doc


if __name__ == "__main__":
    main(push="--no-push" not in sys.argv)
