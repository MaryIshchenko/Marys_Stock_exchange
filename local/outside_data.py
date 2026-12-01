"""Fetch outside data that the cloud runs can't reach, on Mary's Mac, and push it to the repo.

Runs once each weekday morning (before the 7:41 report). Uses no Claude usage and no account access.
Writes data/local/outside.json:
  {"fetched_at": ISO, "date": YYYY-MM-DD,
   "noaa_814": {"ok", "text", "url"},          # CPC 6-10 / 8-14 day outlook discussion
   "enso": {"ok", "text", "url"},              # CPC ENSO discussion (2nd Thursday of the month only)
   "insiders": {"ok", "rows": [{date, sym, insiders, value, own_chg}], "url"},   # market-wide cluster buys
   "insiders_holdings": {"ok", "by_symbol": {SYM: [{date, s, who, title, side, value}]}}}  # Mary's stocks
Each part fails on its own: a site that doesn't answer gives {"ok": false, "error": ...}.
"""
import html, json, re, sys, time, urllib.request
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "local" / "outside.json"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; personal research script)"}
NOAA_814 = "https://www.cpc.ncep.noaa.gov/products/predictions/814day/fxus06.html"
ENSO = "https://www.cpc.ncep.noaa.gov/products/analysis_monitoring/enso_advisory/ensodisc.shtml"
INSIDER = "http://openinsider.com/latest-cluster-buys"


def get(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def page_text(raw, limit=12000):
    """Plain text of a page: prefer <pre> blocks (NOAA discussions), else strip tags."""
    pres = re.findall(r"<pre[^>]*>(.*?)</pre>", raw, re.S | re.I)
    body = "\n".join(pres) if pres else re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    txt = html.unescape(re.sub(r"<[^>]+>", " ", body))
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\n\s*\n+", "\n\n", txt).strip()
    return txt[:limit]


class Table(HTMLParser):
    """Collects the rows of the first <table class="tinytable"> (openinsider's results table)."""
    def __init__(self):
        super().__init__(); self.on = False; self.done = False; self.rows = []; self.row = None; self.cell = None
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table" and "tinytable" in (a.get("class") or "") and not self.done: self.on = True
        elif self.on and tag == "tr": self.row = []
        elif self.on and tag in ("td", "th") and self.row is not None: self.cell = []
    def handle_endtag(self, tag):
        if not self.on: return
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split())); self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.row: self.rows.append(self.row)
            self.row = None
        elif tag == "table": self.on = False; self.done = True
    def handle_data(self, d):
        if self.cell is not None: self.cell.append(d)


def money(s):
    s = s.replace("$", "").replace(",", "").replace("+", "").strip()
    try: return float(s)
    except ValueError: return None


def frac(s):
    s = s.replace("%", "").replace("+", "").replace(",", "").strip()
    if not s or s.startswith(">") or s.lower() == "new": return None
    try: return float(s) / 100
    except ValueError: return None


def insider_rows(raw):
    t = Table(); t.feed(raw)
    if len(t.rows) < 2: raise ValueError("insider table not found")
    head = [re.sub(r"[^a-z]", "", h.lower()) for h in t.rows[0]]  # "ΔOwn" -> "own", "Filing Date" -> "filingdate"
    def col(*names):
        for n in names:
            if n in head: return head.index(n)
        raise ValueError(f"column {names} missing; got {head}")
    i_date, i_sym = col("filingdate"), col("ticker")
    i_ins, i_val, i_own = col("ins", "insiders"), col("value"), col("own")
    out = []
    for r in t.rows[1:]:
        if len(r) <= max(i_date, i_sym, i_ins, i_val, i_own): continue
        d = r[i_date][:10]
        if not re.match(r"\d{4}-\d{2}-\d{2}$", d): continue
        try: n = int(r[i_ins])
        except ValueError: n = None
        out.append({"date": d, "sym": r[i_sym].strip().upper(), "insiders": n,
                    "value": money(r[i_val]), "own_chg": frac(r[i_own])})
    return out


def holding_insiders(raw, sym):
    """Insider trades in one stock (openinsider screener page) -> [{date, who, title, side, value}]."""
    t = Table(); t.feed(raw)
    if len(t.rows) < 2: return []
    head = [re.sub(r"[^a-z]", "", h.lower()) for h in t.rows[0]]
    need = ("filingdate", "insidername", "title", "tradetype", "value")
    if not all(n in head for n in need): raise ValueError(f"columns missing; got {head}")
    i = {n: head.index(n) for n in need}
    out = []
    for r in t.rows[1:]:
        if len(r) <= max(i.values()): continue
        kind = r[i["tradetype"]].strip().upper()
        side = "BUY" if kind.startswith("P") else "SELL" if kind.startswith("S") else None
        d = r[i["filingdate"]][:10]
        if side and re.match(r"\d{4}-\d{2}-\d{2}$", d):
            out.append({"date": d, "s": sym, "who": r[i["insidername"]], "title": r[i["title"]],
                        "side": side, "value": abs(money(r[i["value"]]) or 0)})
    return out


def all_holding_insiders():
    hold = ROOT / "data" / "holdings_latest.json"
    syms = [x["s"] for x in json.loads(hold.read_text()).get("items", [])] if hold.exists() else []
    by, errors = {}, []
    for s in syms:
        try:
            rows = holding_insiders(get(f"http://openinsider.com/screener?s={s.replace('.', '-')}"), s)
            if rows: by[s] = rows[:25]
        except Exception as e:
            errors.append(f"{s}: {type(e).__name__}")
        time.sleep(1)   # be polite to the site
    return {"ok": len(errors) < len(syms) or not syms, "by_symbol": by, "errors": errors[:10]}


def second_thursday(d):
    return d.weekday() == 3 and 8 <= d.day <= 14


def part(fn):
    try: return fn()
    except Exception as e:  # one site failing must not stop the others
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}


def main(push=True):
    now = datetime.now(ZoneInfo("America/New_York"))
    doc = {"fetched_at": now.isoformat(timespec="seconds"), "date": now.date().isoformat()}
    doc["noaa_814"] = part(lambda: {"ok": True, "url": NOAA_814, "text": page_text(get(NOAA_814))})
    doc["enso"] = (part(lambda: {"ok": True, "url": ENSO, "text": page_text(get(ENSO))})
                   if second_thursday(now.date()) else {"ok": False, "error": "only fetched on the 2nd Thursday"})
    doc["insiders"] = part(lambda: {"ok": True, "url": INSIDER, "rows": insider_rows(get(INSIDER))})
    doc["insiders_holdings"] = part(all_holding_insiders)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, indent=1))
    print("outside data:", {k: (v.get("ok") if isinstance(v, dict) else v) for k, v in doc.items()})
    if push:
        from gitsync import commit_push
        commit_push([OUT], f"Local data {doc['date']}: NOAA outlook, insider trades")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main(push="--no-push" not in sys.argv)
