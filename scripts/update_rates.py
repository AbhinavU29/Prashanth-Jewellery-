#!/usr/bin/env python3
"""Fetch Kerala 22K gold, silver and the IBJA benchmark and merge them into data/*.json.

Hardening: https only, host allow-list (also after redirects), size cap, timeouts, value bounds,
15% jump guard, majority/median across sources for the newest two days, writes only on change.
Exit code 1 (red run, e-mail from GitHub) when no gold rate could be read at all."""
import html, json, os, re, sys, urllib.parse, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ALLOWED = {"www.livegoldkerala.com", "livegoldkerala.com", "keralagoldrates.com", "www.goodreturns.in", "goodreturns.in", "www.bankbazaar.com", "bankbazaar.com", "groww.in", "bullionworld.in", "ibjarates.com", "www.ibjarates.com"}
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-IN,en;q=0.9",
      "Cache-Control": "no-cache, no-store, max-age=0", "Pragma": "no-cache"}
MAX_BYTES = 4_000_000
GOLD_OK, SILVER_OK = (3000, 60000), (30, 1500)
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
MON = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
mnum = lambda m: [x[:3] for x in MONTHS].index(m.lower()[:3]) + 1
num = lambda x: float(x.replace(",", ""))
ymd = lambda y, m, d: f"{int(y):04d}-{m:02d}-{int(d):02d}"
REPORT = []

def raw(url):
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or u.hostname not in ALLOWED: raise ValueError("blocked url " + url)
    last = None
    for _ in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=25) as r:
                if urllib.parse.urlparse(r.geturl()).hostname not in ALLOWED: raise ValueError("redirected off the allow-list")
                return r.read(MAX_BYTES).decode("utf-8", "ignore")
        except Exception as e: last = e
    raise last

def text(url):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(raw(url))))

def attempt(name, url, fn, *a):
    try: rows = fn(text(url), *a)
    except Exception as e: REPORT.append((name, f"failed: {str(e)[:70]}", 0)); return {}
    REPORT.append((name, "ok" if rows else "no rows found (layout changed?)", len(rows))); return rows

def parse_kgr_revisions(raw_html):
    matches = re.findall(r'data-22k="?(\d+)"?\s+data-24k="?(\d+)"?\s+data-date="?([\d-]+)"?\s+data-datetime="?([\d\-T:+Z]+)"?', raw_html)
    by_date = {}
    for g22, g24, d, dt in matches:
        v22, v24 = int(g22), int(g24)
        if not (GOLD_OK[0] <= v22 <= GOLD_OK[1]): continue
        try:
            dt_obj = datetime.fromisoformat(dt.replace("Z", "+00:00"))
            dt_ist = dt_obj.replace(tzinfo=IST) if dt_obj.tzinfo is None else dt_obj.astimezone(IST)
        except Exception:
            dt_ist = datetime.fromisoformat(f"{d}T09:30:00").replace(tzinfo=IST)
        d_ist = dt_ist.strftime("%Y-%m-%d")
        hr, mn = dt_ist.hour, dt_ist.minute
        period = "AM" if hr < 12 else "PM"
        hr12 = hr % 12 or 12
        time_str = f"{hr12}:{mn:02d} {period}"
        session = "Morning" if hr < 12 else ("Afternoon" if hr < 16 else "Evening")
        by_date.setdefault(d_ist, []).append({
            "dt": dt_ist.isoformat(), "time": time_str, "session": session, "g22": v22, "g24": v24
        })
    revs = {}
    for d, items in by_date.items():
        items.sort(key=lambda x: x["dt"])
        clean = []
        for it in items:
            if not clean or clean[-1]["g22"] != it["g22"]: clean.append(it)
        for it in clean:
            it.pop("dt", None)
        revs[d] = clean
    return revs

# ---- parsers -> {date: value}
def g_livegold(b, y):  return {ymd(y, mnum(m), d): num(g) for _, d, m, g in re.findall(r"(\w{3}),\s*(\d{1,2})\s+([A-Za-z]{3,9})\s+₹\s*([\d,]+)\s+₹\s*[\d,]+\s+₹\s*[\d,]+", b)}
def g_kgr(b, y):       return {ymd(y, mnum(m), d): num(g) for m, d, g in re.findall(r"\b" + MON + r"\s+(\d{1,2})\s+₹\s*([\d,]+)\s+₹", b)}
def g_goodreturns(b, _): return {ymd(y, mnum(m), d): num(g) for m, d, y, g in re.findall(r"\b" + MON + r"\s+(\d{1,2}),\s*(\d{4})\s*(?:₹|&#x20b9;)?\s*[\d,]+\s*\([^)]*\)\s*(?:₹|&#x20b9;)?\s*([\d,]+)", b)}
def g_bankbazaar(b, _):
    out = {ymd(y, mnum(m), d): round(num(g) / 8) for d, m, y, g in re.findall(r"\b(\d{1,2})\s+" + MON + r"\s+(\d{4})\s*(?:₹|&#x20b9;)?\s*([\d,]+)\s*\([^)]*\)\s*(?:₹|&#x20b9;)?\s*[\d,]+", b)}
    for d, m, y, g in re.findall(r"\b(\d{1,2})\s+" + MON + r"\s+(\d{4})\s+UPDATED DAILY\s+Gold Rate,\s*Kerala\s*(?:₹|&#x20b9;)?\s*([\d,]+)\s*/\s*1\s*gram\s*\(22K\)", b):
        out[ymd(y, mnum(m), d)] = num(g)
    return out
def s_goodreturns(b, _): return {ymd(y, mnum(m), d): num(g) / 10 for m, d, y, g in re.findall(r"\b" + MON + r"\s+(\d{1,2}),\s*(\d{4})\s*(?:₹|&#x20b9;)?\s*([\d,]+)\s*(?:₹|&#x20b9;)?\s*[\d,]+\s*(?:₹|&#x20b9;)?\s*[\d,]+", b)}
def s_groww(b, _):
    per_10g = bool(re.search(r"Silver\s*/\s*10\s*gm", b, re.I))
    out = {}
    for d, m, y, g in re.findall(r"\b(\d{1,2})\s+" + MON + r"\s+'(\d{2})\s*(?:₹|&#x20b9;)?\s*([\d,.]+)", b):
        v = num(g)
        if per_10g or v >= 500:
            v = v / 10
        out[ymd(2000 + int(y), mnum(m), d)] = v
    m1 = re.search(r"Silver Rate Today in India\s*\((\d{1,2})\s+" + MON + r"\s+(\d{4})\).*?stands at\s*(?:₹|&#x20b9;)?\s*([\d,.]+)\s*per gram", b, re.I)
    if m1:
        d, mn, y, g = m1.groups()
        out[ymd(y, mnum(mn), d)] = num(g)
    return out
def ibja(b, _):        return {f"{y}-{m}-{d}": [int(a), int(p)] for d, m, y, a, p in re.findall(r"(\d{2})/(\d{2})/(\d{4})\s+Gold\s+999\s+(\d{5,6})\s+(\d{5,6})\s+10 Gms", b)}

def consensus(sources, lo_hi, recent_from):
    """sources: ordered list of {date: value}. Newest days: median across sources; older days: first source wins."""
    dates = sorted({d for s in sources for d in s}); out = {}
    for d in dates:
        vals = [s[d] for s in sources if d in s and lo_hi[0] <= s[d] <= lo_hi[1]]
        if not vals: continue
        vals.sort(); out[d] = vals[len(vals) // 2] if d >= recent_from else vals[0] if len(vals) == 1 else next(s[d] for s in sources if d in s and lo_hi[0] <= s[d] <= lo_hi[1])
    return out

def merge(rows, found, today, yday):
    have = {d: i for i, (d, _) in enumerate(rows)}
    for d, v in sorted(found.items()):
        if d > today: continue
        prev = [r[1] for r in rows if r[0] < d]
        if prev and abs(v - prev[-1]) / prev[-1] > 0.15: print(f"skip {d}: {v} is >15% from {prev[-1]}", file=sys.stderr); continue
        if d not in have: rows.append([d, round(v)])
        elif d >= yday and rows[have[d]][1] != round(v): rows[have[d]][1] = round(v)
    rows.sort()

def main():
    now = datetime.now(IST); today = now.strftime("%Y-%m-%d"); yday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    path = "data/rates.json"; data = json.load(open(path, encoding="utf-8"))
    revisions = data.get("revisions", {})
    before = json.dumps([data.get("g22", []), data.get("silver", []), data.get("revisions", {})], sort_keys=True)
    months = [(now.year, now.month)] + ([(now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)] if now.day <= 3 else [])
    lg, kg = {}, {}
    for y, m in months:
        n = MONTHS[m - 1]
        kgr_url = f"https://keralagoldrates.com/daily-gold-prices-{n}-{y}/"
        try:
            kgr_raw = raw(kgr_url)
            m_revs = parse_kgr_revisions(kgr_raw)
            revisions.update(m_revs)
            kgr_txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(kgr_raw)))
            kg_rows = g_kgr(kgr_txt, y)
            for rd, ritems in m_revs.items():
                if ritems: kg_rows[rd] = ritems[-1]["g22"]
            kg.update(kg_rows)
            REPORT.append((f"keralagoldrates {n}", "ok", len(kg_rows)))
        except Exception as e:
            REPORT.append((f"keralagoldrates {n}", f"failed: {str(e)[:70]}", 0))
        lg.update(attempt(f"livegoldkerala {n}", f"https://www.livegoldkerala.com/gold-rate-history/{y}/{n}", g_livegold, y))
    gr = attempt("goodreturns gold", "https://www.goodreturns.in/gold-rates/kerala.html", g_goodreturns, now.year)
    bb = attempt("bankbazaar gold", "https://www.bankbazaar.com/gold-rate-kerala.html", g_bankbazaar, now.year)
    gold = consensus([kg, gr, bb, lg], GOLD_OK, yday)
    # Prefer timestamped live intraday revisions from keralagoldrates for newest 2 days
    for rd in sorted(revisions):
        if rd >= yday and revisions[rd]:
            rv = revisions[rd][-1]["g22"]
            if GOLD_OK[0] <= rv <= GOLD_OK[1]:
                gold[rd] = rv
    sg = attempt("goodreturns silver", "https://www.goodreturns.in/silver-rates/kerala.html", s_goodreturns, now.year)
    sw = attempt("groww silver", "https://groww.in/silver-rates", s_groww, now.year)
    silver = consensus([sg, sw], SILVER_OK, yday)
    # Guard against midnight rollover carry-over rates before Kerala market opens (9:15 AM IST)
    before_open = (now.hour, now.minute) < (9, 15)
    if before_open and not revisions.get(today):
        gold.pop(today, None)
        silver.pop(today, None)
    ib = attempt("IBJA benchmark", "https://bullionworld.in/ibja-gold-price.php", ibja, now.year)
    lines = ["### Kerala rate update " + now.strftime("%d %b %Y %H:%M IST"), "| Source | Result | Rows |", "|---|---|---|"] + [f"| {a} | {b} | {c} |" for a, b, c in REPORT]
    if not gold:
        lines.append("**No gold rate could be read from any source. Data left unchanged.**")
    else:
        merge(data["g22"], gold, today, yday)
        if silver: merge(data["silver"], silver, today, yday)
        data["revisions"] = revisions
        if json.dumps([data["g22"], data["silver"], data["revisions"]], sort_keys=True) != before:
            data["updated"] = now.isoformat(timespec="seconds")
            json.dump(data, open(path, "w", encoding="utf-8"), indent=0, ensure_ascii=False)
            lines.append(f"**Saved:** 22K {data['g22'][-1]}, silver {data['silver'][-1]}, revisions: {len(data['revisions'])}")
        else:
            lines.append(f"No change: 22K {data['g22'][-1]}, silver {data['silver'][-1]}")
        if data["g22"][-1][0] < yday: lines.append(f"::warning::Newest saved rate is {data['g22'][-1][0]} - sources have nothing newer yet")
    try:
        mp = "data/market.json"; mk = json.load(open(mp, encoding="utf-8")); old = json.dumps(mk.get("ibja"), sort_keys=True); mk.setdefault("ibja", {}).update(ib)
        if json.dumps(mk["ibja"], sort_keys=True) != old: json.dump(mk, open(mp, "w", encoding="utf-8"), indent=0, ensure_ascii=False)
    except Exception as e: print("IBJA merge skipped:", e, file=sys.stderr)
    out = "\n".join(lines); print(out)
    if os.environ.get("GITHUB_STEP_SUMMARY"): open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(out + "\n")
    return 0 if gold else 1

if __name__ == "__main__": sys.exit(main())
