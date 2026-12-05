const fs = require("fs");
const path = require("path");

const UA = {
  "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
  "Accept": "text/html,application/xhtml+xml",
  "Accept-Language": "en-IN,en;q=0.9",
  "Cache-Control": "no-cache, no-store, max-age=0",
  "Pragma": "no-cache"
};

const MONTHS = ["january","february","march","april","may","june","july","august","september","october","november","december"];
const MON_MAP = Object.fromEntries(MONTHS.map((m, i) => [m.slice(0, 3), i + 1]));
const ymd = (y, m, d) => `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
const num = (s) => parseFloat(String(s).replace(/,/g, ""));

function istNow() {
  const d = new Date();
  const parts = {};
  new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false
  }).formatToParts(d).forEach((p) => { parts[p.type] = p.value; });
  const y = +parts.year, m = +parts.month, day = +parts.day;
  const hr = +parts.hour % 24, mn = +parts.minute;
  return {
    y, m, day, hr, mn,
    today: `${parts.year}-${parts.month}-${parts.day}`,
    iso: `${parts.year}-${parts.month}-${parts.day}T${String(hr).padStart(2, "0")}:${parts.minute}:${parts.second}+05:30`
  };
}

async function fetchHtml(url) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 7000);
  try {
    const res = await fetch(url, { headers: UA, signal: ctrl.signal });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.text();
  } finally {
    clearTimeout(timer);
  }
}

const stripHtml = (h) => h.replace(/<[^>]+>/g, " ").replace(/&#x20b9;/gi, "₹").replace(/&amp;/g, "&").replace(/\s+/g, " ");

function parseKgrRevs(raw) {
  const re = /data-22k="?(\d+)"?\s+data-24k="?(\d+)"?\s+data-date="?([\d-]+)"?\s+data-datetime="?([\d\-T:+Z]+)"?/g;
  const byDate = {};
  let m;
  while ((m = re.exec(raw))) {
    const v22 = +m[1], v24 = +m[2], dtRaw = m[4];
    if (v22 < 3000 || v22 > 60000) continue;
    const dt = new Date(dtRaw);
    if (isNaN(dt.getTime())) continue;
    const parts = {};
    new Intl.DateTimeFormat("en-GB", {
      timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hour12: false
    }).formatToParts(dt).forEach((p) => { parts[p.type] = p.value; });
    const dIst = `${parts.year}-${parts.month}-${parts.day}`;
    const hr = +parts.hour % 24, mn = +parts.minute;
    const timeStr = `${hr % 12 || 12}:${String(mn).padStart(2, "0")} ${hr < 12 ? "AM" : "PM"}`;
    const session = hr < 12 ? "Morning" : hr < 16 ? "Afternoon" : "Evening";
    (byDate[dIst] ||= []).push({ ts: dt.getTime(), time: timeStr, session, g22: v22, g24: v24 });
  }
  const revs = {};
  for (const [d, items] of Object.entries(byDate)) {
    items.sort((a, b) => a.ts - b.ts);
    const clean = [];
    for (const it of items) {
      if (!clean.length || clean[clean.length - 1].g22 !== it.g22) clean.push(it);
    }
    revs[d] = clean.map(({ time, session, g22, g24 }) => ({ time, session, g22, g24 }));
  }
  return revs;
}

module.exports = async (req, res) => {
  res.setHeader("Cache-Control", "no-store, no-cache, must-revalidate, proxy-revalidate");
  res.setHeader("Pragma", "no-cache");
  res.setHeader("Expires", "0");
  res.setHeader("Surrogate-Control", "no-store");

  try {
    const base = JSON.parse(fs.readFileSync(path.join(process.cwd(), "data", "rates.json"), "utf8"));
    const now = istNow();
    const monName = MONTHS[now.m - 1];
    const [kgrRes, grRes, bbRes] = await Promise.allSettled([
      fetchHtml(`https://keralagoldrates.com/daily-gold-prices-${monName}-${now.y}/`),
      fetchHtml("https://www.goodreturns.in/gold-rates/kerala.html"),
      fetchHtml("https://www.bankbazaar.com/gold-rate-kerala.html")
    ]);

    const found = {};
    if (grRes.status === "fulfilled") {
      const txt = stripHtml(grRes.value);
      const re = /\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{1,2}),\s*(\d{4})\s*₹?\s*[\d,]+\s*\([^)]*\)\s*₹?\s*([\d,]+)/g;
      let m;
      while ((m = re.exec(txt))) {
        const d = ymd(m[3], MON_MAP[m[1].toLowerCase()], m[2]), v = Math.round(num(m[4]));
        if (v >= 3000 && v <= 60000) found[d] = v;
      }
    }
    if (bbRes.status === "fulfilled") {
      const txt = stripHtml(bbRes.value);
      const re = /\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(\d{4})\s+UPDATED DAILY\s+Gold Rate,\s*Kerala\s*₹?\s*([\d,]+)\s*\/\s*1\s*gram\s*\(22K\)/g;
      let m;
      while ((m = re.exec(txt))) {
        const d = ymd(m[3], MON_MAP[m[2].toLowerCase()], m[1]), v = Math.round(num(m[4]));
        if (v >= 3000 && v <= 60000) found[d] = v;
      }
    }
    if (kgrRes.status === "fulfilled") {
      const revs = parseKgrRevs(kgrRes.value);
      Object.assign(base.revisions, revs);
      for (const [d, list] of Object.entries(revs)) {
        if (list.length) found[d] = list[list.length - 1].g22;
      }
    }

    const beforeOpen = now.hr < 9 || (now.hr === 9 && now.mn < 15);
    if (beforeOpen && !base.revisions[now.today]) delete found[now.today];

    const ydayDt = new Date(Date.now() - 86400000);
    const yday = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(ydayDt);
    const map = new Map(base.g22);
    for (const [d, v] of Object.entries(found)) {
      if (d > now.today) continue;
      if (!map.has(d) || d >= yday) map.set(d, v);
    }
    base.g22 = Array.from(map.entries()).sort((a, b) => a[0].localeCompare(b[0]));
    if (found[now.today] || found[yday]) base.updated = now.iso;

    res.status(200).json(base);
  } catch (e) {
    res.status(500).json({ error: "Unable to load live rates" });
  }
};
