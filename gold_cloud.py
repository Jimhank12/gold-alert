#!/usr/bin/env python3
"""Gold (XAUUSD) news alerts, cloud version. Runs ONCE per call (GitHub Actions
calls it every 5 minutes). Remembers what it already sent in seen.json."""
import json, os, re, sys, urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
STATE = "seen.json"
MIN_SCORE = 2
WARN_MINUTES = 15
MAX_AGE_HOURS = 3

FEEDS = {
    "FXStreet": "https://www.fxstreet.com/rss/news",
    "Investing": "https://www.investing.com/rss/news_11.rss",
    "Fed": "https://www.federalreserve.gov/feeds/press_all.xml",
}
CALENDAR = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

BULLISH = {
    "rate cut": 2, "rate cuts": 2, "cuts rates": 2, "dovish": 2, "weaker dollar": 2,
    "dollar falls": 2, "dollar slips": 2, "dollar weakens": 2, "yields fall": 2,
    "yields drop": 2, "safe haven": 2, "safe-haven": 2, "war": 1, "missile": 1,
    "escalat": 1, "geopolitical": 1, "tensions": 1, "sanctions": 1,
    "central bank buying": 2, "gold demand": 1, "gold rises": 2, "gold rallies": 2,
    "gold jumps": 2, "gold surges": 2, "recession": 1, "banking crisis": 2,
    "unemployment rises": 2, "jobless claims rise": 2, "inflation rises": 1,
    "weak jobs": 2, "weak payrolls": 2, "shutdown": 1,
}
BEARISH = {
    "rate hike": 2, "hawkish": 2, "stronger dollar": 2, "dollar rises": 2,
    "dollar surges": 2, "dollar gains": 2, "yields rise": 2, "yields jump": 2,
    "yields surge": 2, "higher for longer": 2, "gold falls": 2, "gold drops": 2,
    "gold slips": 2, "gold slides": 2, "gold tumbles": 2, "ceasefire": 1,
    "peace deal": 1, "risk-on": 1, "strong jobs": 2, "strong payrolls": 2,
    "jobless claims fall": 2, "unemployment falls": 2, "profit-taking": 1,
    "etf outflows": 1, "no rate cut": 2, "fewer rate cuts": 2,
}
INVERSE = ("unemployment", "jobless", "claims")
UA = {"User-Agent": "Mozilla/5.0 gold-news-alert"}


def log(msg):
    print(msg, flush=True)


def get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def notify(title, body, priority="default", tags=""):
    try:
        req = urllib.request.Request(
            "https://ntfy.sh/" + NTFY_TOPIC,
            data=body.encode("utf-8"),
            headers={"Title": title.encode("ascii", "ignore").decode(),
                     "Priority": priority, "Tags": tags},
        )
        urllib.request.urlopen(req, timeout=20)
        log("ALERT: " + title)
    except Exception as e:
        log("ntfy failed: %s" % e)


def score_text(text):
    t = text.lower()
    s = 0
    for k, w in BULLISH.items():
        if k in t:
            s += w
    for k, w in BEARISH.items():
        if k in t:
            s -= w
    return s


def label(s):
    if s > 0:
        return "BULLISH gold", "green_circle", "high" if s >= 3 else "default"
    return "BEARISH gold", "red_circle", "high" if s <= -3 else "default"


def check_feeds(seen, first_run):
    now = datetime.now(timezone.utc)
    for name, url in FEEDS.items():
        try:
            root = ET.fromstring(get(url))
        except Exception as e:
            log("feed skipped (%s): %s" % (name, e))
            continue
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            key = link or title
            if not key or key in seen:
                continue
            seen.add(key)
            if first_run:
                continue
            try:
                pub = parsedate_to_datetime(item.findtext("pubDate"))
                if pub.tzinfo is None:
                    pub = pub.replace(tzinfo=timezone.utc)
                if now - pub > timedelta(hours=MAX_AGE_HOURS):
                    continue
            except Exception:
                pass
            desc = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
            s = score_text(title + " " + desc[:300])
            if abs(s) >= MIN_SCORE or name == "Fed":
                if name == "Fed" and abs(s) < MIN_SCORE:
                    lab, tag, pr = "Fed release (check)", "bank", "default"
                else:
                    lab, tag, pr = label(s)
                notify("%s | %s" % (lab, name), title, pr, tag)


def num(x):
    if x is None:
        return None
    m = re.search(r"-?\d+\.?\d*", str(x).replace(",", ""))
    return float(m.group()) if m else None


def check_calendar(seen, first_run):
    try:
        events = json.loads(get(CALENDAR))
    except Exception as e:
        log("calendar skipped: %s" % e)
        return
    now = datetime.now(timezone.utc)
    for ev in events:
        if ev.get("country") != "USD" or ev.get("impact") != "High":
            continue
        try:
            when = datetime.fromisoformat(ev["date"]).astimezone(timezone.utc)
        except Exception:
            continue
        mins = (when - now).total_seconds() / 60
        title = ev.get("title", "")
        k1 = "warn|" + title + ev["date"]
        if 0 < mins <= WARN_MINUTES and k1 not in seen:
            seen.add(k1)
            if not first_run:
                notify("USD news in %d min" % mins,
                       "%s | forecast %s | previous %s. Expect volatility." %
                       (title, ev.get("forecast") or "-", ev.get("previous") or "-"),
                       "high", "warning")
        a, f = num(ev.get("actual")), num(ev.get("forecast"))
        k2 = "res|" + title + ev["date"]
        if a is not None and f is not None and k2 not in seen:
            seen.add(k2)
            if first_run or a == f:
                continue
            usd_up = a > f
            if any(w in title.lower() for w in INVERSE):
                usd_up = not usd_up
            lab, tag, pr = label(-1 if usd_up else 1)
            notify("%s | %s" % (lab, title),
                   "Actual %s vs forecast %s (USD %s)" %
                   (ev["actual"], ev["forecast"], "stronger" if usd_up else "weaker"),
                   "urgent", tag)


def main():
    if not NTFY_TOPIC:
        log("NTFY_TOPIC secret is missing")
        sys.exit(1)
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        notify("Gold alert test", "Cloud ntfy works.", "default", "white_check_mark")
        return
    first_run = not os.path.exists(STATE)
    seen = set()
    if not first_run:
        try:
            seen = set(json.load(open(STATE)))
        except Exception:
            pass
    check_feeds(seen, first_run)
    check_calendar(seen, first_run)
    with open(STATE, "w") as f:
        json.dump(sorted(seen)[-1500:], f)
    log("done, tracked %d items" % len(seen))


if __name__ == "__main__":
    main()
