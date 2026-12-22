#!/usr/bin/env python3
"""Reads news RSS feeds and writes news.json for the Morning Brief site.
Uses only the Python standard library. Edit FEEDS to add or remove sources."""
import json, re, html, os, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

# (source name, feed URL, label shown on the story, optional keyword filter)
FEEDS = {
 "melbourne": [
  ("The Age", "https://www.theage.com.au/rss/national/victoria.xml", "Melbourne", None),
  ("The Age (Melbourne mentions)", "https://www.theage.com.au/rss/feed.xml", "Melbourne", r"Melbourne|Victoria|Victorian"),
 ],
 "cambodia": [
  ("Khmer Times", "https://www.khmertimeskh.com/feed/", "Cambodia", None),
  ("CamboJA News", "https://cambojanews.com/feed/", "Cambodia", None),
 ],
 "asean": [
  ("CNA Asia", "https://www.channelnewsasia.com/rssfeeds/8395744", "Asia", None),
  ("The Straits Times", "https://www.straitstimes.com/news/asia/rss.xml", "Asia", None),
  ("The Diplomat", "https://thediplomat.com/regions/southeast-asia/feed/", "Southeast Asia", None),
 ],
 "world": [
  ("BBC News", "https://feeds.bbci.co.uk/news/world/rss.xml", "Politics", None),
  ("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml", "Politics", None),
  ("BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", "Economy", None),
  ("BBC Technology", "https://feeds.bbci.co.uk/news/technology/rss.xml", "Breakthrough", None),
  ("BBC Science", "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml", "Breakthrough", None),
 ],
}

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (personal news page)"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()

def kid(el, name):
    for c in el:
        if c.tag.split("}")[-1] == name:
            return c

def ktext(el, *names):
    for n in names:
        c = kid(el, n)
        if c is not None and (c.text or "").strip():
            return c.text.strip()
    return ""

def clean(s, n=240):
    s = re.sub(r"<[^>]+>", " ", html.unescape(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "…"

def when(s):
    try:
        d = parsedate_to_datetime(s)
    except Exception:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return ""
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).isoformat()

def image(it, body):
    for e in it.iter():
        tag, u = e.tag.split("}")[-1], e.get("url") or ""
        if not u.startswith("https://"):
            continue
        if tag == "thumbnail":
            return u
        if tag == "content" and (e.get("medium") == "image" or (e.get("type") or "").startswith("image")):
            return u
        if tag == "enclosure" and (e.get("type") or "").startswith("image"):
            return u
    m = re.search(r'<img[^>]+src="(https://[^"]+)"', html.unescape(body))
    return m.group(1) if m else ""

def parse(xml_bytes):
    out = []
    for it in ET.fromstring(xml_bytes).iter():
        if it.tag.split("}")[-1] not in ("item", "entry"):
            continue
        link = kid(it, "link")
        url = ((link.get("href") or link.text) if link is not None else "") or ""
        title = clean(ktext(it, "title"), 200)
        if not title or not url.strip().startswith("https://"):
            continue
        body = ktext(it, "description", "summary", "encoded", "content")
        out.append({"title": title, "url": url.strip(), "summary": clean(body),
                    "image": image(it, body), "published": when(ktext(it, "pubDate", "published", "updated", "date"))})
    return out

def main():
    old = {}
    if os.path.exists("news.json"):
        try:
            old = json.load(open("news.json", encoding="utf-8")).get("tabs", {})
        except Exception:
            pass
    res = {"generated": datetime.now(timezone.utc).isoformat(), "tabs": {}, "status": {}}
    for tab, feeds in FEEDS.items():
        items = []
        for name, url, label, pat in feeds:
            try:
                got = parse(get(url))
                if pat:
                    got = [g for g in got if re.search(pat, g["title"] + " " + g["summary"], re.I)]
                for g in got[:8]:
                    g["source"], g["tag"] = name, label
                    items.append(g)
                res["status"][name] = "ok" if got else "no stories"
            except Exception as e:
                res["status"][name] = "failed: " + type(e).__name__
        seen, uniq = set(), []
        for g in sorted(items, key=lambda g: g["published"], reverse=True):
            if g["url"] not in seen:
                seen.add(g["url"])
                uniq.append(g)
        res["tabs"][tab] = uniq[:14] or old.get(tab, [])
    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
