#!/usr/bin/env python3
"""Builds news.json (news tabs + geospatial jobs/demand) for the Morning Brief site. Standard library only."""
import json, re, html, os, urllib.request, urllib.parse, xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

def gn(q, gl="AU"):  # Google News RSS search: free, no key
    return "https://news.google.com/rss/search?q=%s&hl=%s&gl=%s&ceid=%s:en" % (
        urllib.parse.quote(q), "en-AU" if gl == "AU" else "en", gl, gl)

# tab -> [(source name, [main URL, backup URLs...], label, optional keyword filter)]
FEEDS = {
 "melbourne": [
  ("The Age", ["https://www.theage.com.au/rss/national/victoria.xml"], "Melbourne", None),
  ("The Age (Melbourne mentions)", ["https://www.theage.com.au/rss/feed.xml"], "Melbourne", r"Melbourne|Victoria|Victorian"),
  ("ABC News", [gn("site:abc.net.au Melbourne when:1d")], "Melbourne", None)],
 "cambodia": [
  ("Khmer Times", ["https://www.khmertimeskh.com/feed/", gn("site:khmertimeskh.com when:2d", "KH")], "Cambodia", None),
  ("CamboJA News", ["https://cambojanews.com/feed/", gn("site:cambojanews.com when:3d", "KH")], "Cambodia", None),
  ("Phnom Penh Post", [gn("site:phnompenhpost.com when:2d", "KH")], "Cambodia", None)],
 "asean": [
  ("CNA Asia", ["https://www.channelnewsasia.com/rssfeeds/8395744", gn("site:channelnewsasia.com Asia when:1d")], "Asia", None),
  ("The Straits Times", ["https://www.straitstimes.com/news/asia/rss.xml", gn("site:straitstimes.com Asia when:1d")], "Asia", None),
  ("The Diplomat", ["https://thediplomat.com/regions/southeast-asia/feed/"], "Southeast Asia", None)],
 "world": [
  ("BBC News", ["https://feeds.bbci.co.uk/news/world/rss.xml"], "Politics", None),
  ("Al Jazeera", ["https://www.aljazeera.com/xml/rss/all.xml"], "Politics", None),
  ("BBC Business", ["https://feeds.bbci.co.uk/news/business/rss.xml"], "Economy", None),
  ("BBC Technology", ["https://feeds.bbci.co.uk/news/technology/rss.xml"], "Breakthrough", None),
  ("BBC Science", ["https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"], "Breakthrough", None)],
}

# (location, source name, [URLs]) - Google News is the dependable one; job boards are best-effort (many block bots)
JOBS = [
 ("Melbourne", "Google News", [gn('("GIS analyst" OR geospatial OR "remote sensing" OR "spatial data" OR surveyor) (Melbourne OR Victoria) (hiring OR jobs OR vacancy OR careers) when:7d')]),
 ("Melbourne", "Google News (Australia)", [gn('(geospatial OR "GIS analyst" OR "remote sensing") Australia (hiring OR jobs OR graduate) when:7d')]),
 ("Cambodia", "Google News", [gn('(GIS OR "remote sensing" OR geospatial OR "spatial data" OR mapping) (Cambodia OR "Phnom Penh") (hiring OR jobs OR vacancy OR recruit) when:7d', "KH")]),
 ("Melbourne", "Indeed Australia", ["https://au.indeed.com/rss?q=GIS+analyst&l=Melbourne+VIC&sort=date"]),
 ("Cambodia", "ReliefWeb", ["https://reliefweb.int/jobs/rss.xml?search=GIS%20Cambodia"]),
]
GEO = re.compile(r"\b(GIS|geospatial|geo-spatial|remote sensing|spatial|mapping|surveyor|LiDAR|cartograph\w*|earth observation)\b", re.I)
HIRING = re.compile(r"\b(hiring|vacanc\w*|jobs?|careers?|recruit\w*|position|opening|graduate)\b", re.I)
SKILLS = {"QGIS": r"\bQGIS\b", "ArcGIS": r"\b(ArcGIS|Esri)\b", "Python": r"\bPython\b", "Google Earth Engine": r"Earth Engine",
          "SQL": r"\b(SQL|PostGIS)\b", "LiDAR": r"\bLiDAR\b", "Remote sensing": r"remote sensing", "Drones": r"\b(drones?|UAV)\b",
          "GDAL": r"\bGDAL\b", "Power BI": r"Power ?BI"}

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
        isimg = (e.get("type") or "").startswith("image") or e.get("medium") == "image" or re.search(r"\.(jpe?g|png|webp)(\?|$)", u, re.I)
        if tag == "thumbnail" or (tag in ("content", "enclosure") and isimg):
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
        title, origin = clean(ktext(it, "title"), 200), ktext(it, "source")
        if origin and title.endswith(" - " + origin):  # Google News adds the publisher to titles
            title = title[:-len(origin) - 3]
        if not title or not url.strip().startswith("https://"):
            continue
        parts = [ktext(it, n) for n in ("description", "summary", "encoded", "content")]
        body = next((x for x in parts if x), "")
        out.append({"title": title, "url": url.strip(), "summary": clean(body) if not origin else "", "origin": origin,
                    "image": image(it, " ".join(parts)), "published": when(ktext(it, "pubDate", "published", "updated", "date"))})
    return out

OG = re.compile(r"<meta\b[^>]*(?:property|name)=[\"'](?:og:image(?::secure_url)?|twitter:image)[\"'][^>]*>", re.I)

def og_image(url):
    """Fallback: read the article page's og:image tag (short timeout, first 250 KB only)."""
    if "news.google.com" in url:  # redirect pages only show Google's own logo
        return ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (personal news page)"})
        with urllib.request.urlopen(req, timeout=6) as r:
            head = r.read(250000).decode("utf-8", "ignore")
        for m in OG.finditer(head):
            c = re.search(r"content=[\"']([^\"']+)[\"']", m.group(0), re.I)
            if c:
                u = html.unescape(c.group(1)).strip()
                u = "https:" + u if u.startswith("//") else u
                if u.startswith("https://"):
                    return u
    except Exception:
        pass
    return ""

def fill_images(items):
    need = [g for g in items if not g["image"]]
    if need:
        with ThreadPoolExecutor(max_workers=8) as ex:
            for g, u in zip(need, ex.map(lambda g: og_image(g["url"]), need)):
                g["image"] = u

def fetch(urls, pat=None):
    status = "no stories"
    for i, u in enumerate(urls):
        try:
            got = parse(get(u))
            if pat:
                got = [g for g in got if re.search(pat, g["title"] + " " + g["summary"], re.I)]
            if got:
                return got, "ok" if i == 0 else "ok (backup)"
        except Exception as e:
            status = "failed: " + type(e).__name__
    return [], status

def write_json(obj):
    s = json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=1)
    json.loads(s)  # validate before replacing the live file
    with open("news.json.tmp", "w", encoding="utf-8") as f:
        f.write(s)
    os.replace("news.json.tmp", "news.json")

def main():
    try:
        old = json.load(open("news.json", encoding="utf-8"))
    except Exception:
        old = {}
    now = datetime.now(timezone.utc)
    res = {"generated": now.isoformat(), "tabs": {}, "jobs": {}, "status": {}}
    for tab, feeds in FEEDS.items():
        items, seen_u = [], set()
        for name, urls, label, pat in feeds:
            got, res["status"][name] = fetch(urls, pat)
            for g in got[:8]:
                g["source"], g["tag"] = g.pop("origin") or name, label
                items.append(g)
        uniq = []
        for g in sorted(items, key=lambda g: g["published"], reverse=True):
            if g["url"] not in seen_u:
                seen_u.add(g["url"])
                uniq.append(g)
        uniq = uniq[:20]
        fill_images(uniq)
        cnt = Counter(g["image"] for g in uniq if g["image"])
        for g in uniq:
            if cnt[g["image"]] > 1:  # same picture on several stories = a site logo, so drop it
                g["image"] = ""
        res["tabs"][tab] = uniq or old.get("tabs", {}).get(tab, [])
    jobs, seen = [], set()
    for loc, name, urls in JOBS:
        got, res["status"]["Jobs: %s (%s)" % (name, loc)] = fetch(urls)
        for g in got:
            text = g["title"] + " " + g["summary"]
            if g["url"] in seen or not GEO.search(text):
                continue
            seen.add(g["url"])
            tags = [k for k, p in SKILLS.items() if re.search(p, text, re.I)] or sorted({m.lower() for m in GEO.findall(text)})[:3]
            jobs.append({"title": g["title"], "org": g["origin"] or name, "location": loc, "published": g["published"], "url": g["url"],
                         "tags": tags, "kind": "Listing" if HIRING.search(text) else "Demand news", "skills": [k for k, p in SKILLS.items() if re.search(p, text, re.I)]})
    jobs.sort(key=lambda j: j["published"], reverse=True)
    cut = (now - timedelta(days=7)).isoformat()
    recent = [j for j in jobs if not j["published"] or j["published"] >= cut]
    if jobs:
        skills = {}
        for j in recent:
            for k in j["skills"]:
                skills[k] = skills.get(k, 0) + 1
        res["jobs"] = {"items": jobs[:60], "demand": {
            "melbourne": sum(j["location"] == "Melbourne" for j in recent), "cambodia": sum(j["location"] == "Cambodia" for j in recent),
            "skills": sorted(skills.items(), key=lambda kv: -kv[1])[:8]}}
    else:
        res["jobs"] = old.get("jobs", {"items": [], "demand": {"melbourne": 0, "cambodia": 0, "skills": []}})
    write_json(res)

if __name__ == "__main__":
    main()
