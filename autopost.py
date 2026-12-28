#!/usr/bin/env python3
"""
দেশচিত্র পেজের অটো নিউজ পোস্টার (আপগ্রেডেড ভার্সন)
বাংলাদেশের 16টি সংবাদপত্র (RSS + Scraping) -> Gemini (রিরাইট) -> ছবিসহ Facebook Page

Secrets (GitHub Actions থেকে আসে):
  FB_PAGE_ID, FB_PAGE_TOKEN, AI_API_KEY
"""
import html as html_lib
import io
import itertools
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

# ইমেজ ভ্যালিডেশন ও WebP -> JPEG কনভার্সনের জন্য Pillow (থাকলে স্বয়ংক্রিয়ভাবে চালু হবে)
try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# Cloudflare / 403 এড়াতে Chrome TLS ইমপার্সোনেশনের জন্য curl_cffi (থাকলে স্বয়ংক্রিয়ভাবে চালু হবে)
try:
    from curl_cffi import requests as cffi_requests
    HAS_CFFI = True
except ImportError:
    HAS_CFFI = False

# Google News RSS ফলব্যাক লিংক থেকে আসল পত্রিকার URL বের করার জন্য googlenewsdecoder
try:
    from googlenewsdecoder import gnewsdecoder
    HAS_GNDECODER = True
except ImportError:
    HAS_GNDECODER = False

# ------------------------- সেটিংস (এখানে বদলাতে পারবেন) -------------------------
SOURCES = [
    {
        "id": "dailysangram",
        "name": "দৈনিক সংগ্রাম",
        "type": "scrape",
        "trailing_slash": True,
        "pages": [
            "https://dailysangram.com/bangladesh/",
            "https://dailysangram.com/international/",
            "https://dailysangram.com/sports/",
            "https://dailysangram.com/economy/",
        ],
        "link_re": "https://dailysangram\\.com/(?:bangladesh|international|sports|economy)(?:/[a-z0-9\\-]+)*/[A-Za-z0-9]{12,16}/",
        "skip_paths": [
            "/bangladesh/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*দৈনিক সংগ্রাম\\s*$",
    },
    {
        "id": "mzamin",
        "name": "মানবজমিন",
        "type": "scrape",
        "trailing_slash": False,
        "pages": [
            "https://www.mzamin.com/category/দেশ-বিদেশ",
            "https://www.mzamin.com/category/বাংলারজমিন",
            "https://www.mzamin.com/category/বিশ্বজমিন",
            "https://www.mzamin.com/category/খেলা",
            "https://www.mzamin.com/category/অর্থ-বাণিজ্য",
        ],
        "link_re": "https://www\\.mzamin\\.com/article/\\d+",
        "skip_paths": [],
        "title_strip_re": "\\s*[|\\-]\\s*(?:মানবজমিন|Manab\\s*Zamin)\\s*$",
    },
    {
        "id": "prothomalo",
        "name": "প্রথম আলো",
        "type": "rss",
        "feeds": [
            "https://www.prothomalo.com/feed/",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*প্রথম আলো\\s*$",
    },
    {
        "id": "jugantor",
        "name": "যুগান্তর",
        "type": "rss",
        "feeds": [
            "https://www.jugantor.com/feed/rss.xml",
            "https://www.jugantor.com/rss.xml",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*যুগান্তর\\s*$",
        "google_news_domain": "jugantor.com",
    },
    {
        "id": "kalerkantho",
        "name": "কালের কণ্ঠ",
        "type": "rss",
        "feeds": [
            "https://www.kalerkantho.com/rss.xml",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*কালের কণ্ঠ\\s*$",
        "google_news_domain": "kalerkantho.com",
    },
    {
        "id": "ittefaq",
        "name": "দৈনিক ইত্তেফাক",
        "type": "rss",
        "feeds": [
            "https://www.ittefaq.com.bd/feed/",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*(?:দৈনিক\\s*)?ইত্তেফাক\\s*$",
        "google_news_domain": "ittefaq.com.bd",
    },
    {
        "id": "samakal",
        "name": "সমকাল",
        "type": "rss",
        "feeds": [
            "https://samakal.com/rss.xml",
            "https://samakal.com/feed",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*সমকাল\\s*$",
        "google_news_domain": "samakal.com",
    },
    {
        "id": "dailynayadiganta",
        "name": "দৈনিক নয়া দিগন্ত",
        "type": "rss",
        "feeds": [
            "https://dailynayadiganta.com/rss.xml",
            "https://www.dailynayadiganta.com/rss.xml",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*(?:দৈনিক\\s*)?নয়া\\s*দিগন্ত\\s*$",
        "google_news_domain": "dailynayadiganta.com",
    },
    {
        "id": "dailystar_bn",
        "name": "দ্য ডেইলি স্টার বাংলা",
        "type": "rss",
        "feeds": [
            "https://bangla.thedailystar.net/rss.xml",
            "https://bangla.thedailystar.net/bangladesh/rss.xml",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*The Daily Star\\s*$",
        "google_news_domain": "bangla.thedailystar.net",
    },
    {
        "id": "bbc_bn",
        "name": "বিবিসি বাংলা",
        "type": "rss",
        "feeds": [
            "https://feeds.bbci.co.uk/bengali/rss.xml",
        ],
        "skip_paths": [],
        "title_strip_re": "\\s*[|\\-]\\s*BBC News বাংলা\\s*$",
    },
    {
        "id": "bdnews24",
        "name": "বিডিনিউজ২৪",
        "type": "rss",
        "feeds": [
            "https://bdnews24.com/?widgetName=rssfeed&widgetId=1150&getXmlFeed=true",
            "https://bdnews24.com/rss/",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*bdnews24\\.com\\s*$",
        "google_news_domain": "bangla.bdnews24.com",
    },
    {
        "id": "jagonews24",
        "name": "জাগোনিউজ২৪",
        "type": "rss",
        "feeds": [
            "https://www.jagonews24.com/rss/rss.xml",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*Jago\\s*News\\s*24\\s*$",
    },
    {
        "id": "banglatribune",
        "name": "বাংলা ট্রিবিউন",
        "type": "rss",
        "feeds": [
            "https://www.banglatribune.com/feed",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*Bangla\\s*Tribune\\s*$",
        "google_news_domain": "banglatribune.com",
    },
    {
        "id": "banglanews24",
        "name": "বাংলানিউজ২৪",
        "type": "rss",
        "feeds": [
            "https://www.banglanews24.com/rss/rss.xml",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*Banglanews24\\s*$",
        "google_news_domain": "banglanews24.com",
    },
    {
        "id": "dhakapost",
        "name": "ঢাকা পোস্ট",
        "type": "rss",
        "feeds": [
            "https://www.dhakapost.com/rss/rss.xml",
            "https://www.dhakapost.com/rss",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*ঢাকা পোস্ট\\s*$",
        "google_news_domain": "dhakapost.com",
    },
    {
        "id": "ntvbd",
        "name": "এনটিভি অনলাইন",
        "type": "rss",
        "feeds": [
            "https://www.ntvbd.com/rssfeeds/rss.xml",
        ],
        "skip_paths": [
            "/politics/",
        ],
        "title_strip_re": "\\s*[|\\-]\\s*NTV\\s*(?:Online|News)?\\s*$",
        "google_news_domain": "ntvbd.com",
    },
]

# ---- ফেসবুক কমিউনিটি স্ট্যান্ডার্ডের জন্য শব্দ-নিয়ন্ত্রণ ----
SKIP_WORDS = []
AVOID_WORDS = {}

# ---- ছবি ও ফেসবুক পোস্টের নিয়ম ----
# "photo" = ছবি ডাউনলোড করে সরাসরি /{page_id}/photos এ আপলোড (মানবজমিনসহ সব সাইটে ছবি নিশ্চিত)
# "feed"  = সাধারণ লিংক কার্ড পোস্ট (ফেসবুকের স্ক্র্যাপারের ওপর নির্ভর করে)
POST_MODE = "photo"
REQUIRE_IMAGE = True          # ছবি না পাওয়া গেলে পোস্ট বাদ দেবে
PUT_LINK_IN_COMMENT = False   # True হলে খবরের লিংক প্রথম কমেন্টে বসবে
SEED_NEW_SOURCES = True      # নতুন যুক্ত পত্রিকার পুরোনো খবর প্রথম রানে বাদ দেবে
SKIP_POLITICS = True         # RSS লিংকে রাজনীতির পথ থাকলে বাদ দেবে
USE_CURL_CFFI = True            # True হলে 403 এড়াতে Chrome TLS ব্যবহার করবে
USE_GOOGLE_NEWS_FALLBACK = True  # সরাসরি RSS 403 হলে Google News বাংলা RSS ব্যবহার করবে

# সীমা: ফেসবুক ঘনঘন বেশি পোস্টকে স্প্যাম ধরতে পারে
MAX_POSTS_PER_RUN = int(os.getenv("MAX_POSTS_PER_RUN") or 10)
MAX_POSTS_PER_DAY = int(os.getenv("MAX_POSTS_PER_DAY") or 300)
DEFAULT_MODEL = "gemini-3.1-flash-lite"
FALLBACK_MODELS = ["gemini-3.5-flash-lite","gemini-2.5-flash-lite"]
GRAPH_VERSION = "v27.0"
# --------------------------------------------------------------------------------

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
STATE_FILE = Path("posted.json")
FB_STOP_CODES = {10, 102, 190, 200, 368}

# ইমেজ URL ফিল্টার — লোগো, আইকন, অ্যাড, স্পেসার ইত্যাদি বাদ দেওয়ার জন্য
BAD_IMAGE_HINTS = (
    "logo", "favicon", "icon", "sprite", "avatar", "placeholder", "default-img",
    "default_image", "no-image", "no_image", "blank", "spacer", "pixel", "1x1",
    "ads/", "/ad/", "banner", "widget", "emoji", "button", "loader", "spinner",
    "share-icon", "facebook.com/tr", "doubleclick", "googlesyndication",
)
VALID_IMAGE_EXT_HINTS = (".jpg", ".jpeg", ".png", ".webp", ".gif")
MIN_IMAGE_BYTES = 5 * 1024        # ৫ কেবি-র কম হলে সাধারণত আইকন/থাম্বনেইল
MAX_IMAGE_BYTES = 9 * 1024 * 1024 # ফেসবুকের আপলোড সীমার মধ্যে রাখতে ৯ এমবি
MIN_IMAGE_WIDTH = 200
MIN_IMAGE_HEIGHT = 150

POLITICS_KEYWORDS = (
    "/politics/", "/rajniti/", "/political/", "/election/",
    "/রাজনীতি/", "/নির্বাচন/",
)

PROMPT = """তুমি একটি বাংলা নিউজ ফেসবুক পেজের সম্পাদক। নিচের খবর পড়ে ফেসবুক পোস্টের ক্যাপশন লেখো।
নিয়ম:
- ২-৩টি ছোট বাক্য, সহজ ও স্বাভাবিক বাংলায়, নিজের ভাষায় লিখবে। মূল লেখার বাক্য হুবহু তুলবে না।
- শুধু নিচের লেখায় থাকা তথ্য ব্যবহার করবে। নিজে কোনো তথ্য, সংখ্যা, নাম বা মন্তব্য যোগ করবে না।
- কারও বক্তব্য বা অভিযোগ হলে স্পষ্ট করবে কে বলেছেন (যেমন "... বলেছেন", "... দাবি করেছেন"); সেটাকে নিশ্চিত তথ্যের মতো লিখবে না।
- ফেসবুকের কমিউনিটি স্ট্যান্ডার্ড মেনে শান্ত ও তথ্যভিত্তিক ভাষায় লিখবে। রক্তাক্ত বা বীভৎস বিবরণ, আত্মহত্যার পদ্ধতি, যৌন সহিংসতার খুঁটিনাটি, শিশু বা নির্যাতিত ব্যক্তির পরিচয়, ঘৃণা বা উসকানিমূলক ভাষা এবং গালি লিখবে না।{avoid}
- খবরের মূল বিষয়ই যদি বীভৎস সহিংসতা, আত্মহত্যা বা যৌন সহিংসতার বিবরণ হয়, তাহলে শুধু SKIP লিখবে।
- হ্যাশট্যাগ, ইমোজি বা সূত্রের নাম লিখবে না।
- লেখা থেকে নির্ভরযোগ্যভাবে ক্যাপশন লেখা না গেলে শুধু SKIP লিখবে।
শুধু ক্যাপশনটাই আউটপুট দেবে।

শিরোনাম: {title}
সারসংক্ষেপ: {desc}
খবর: {body}"""


# ----------------------------------- নেটওয়ার্ক -----------------------------------
def make_session():
    if USE_CURL_CFFI and HAS_CFFI:
        s = cffi_requests.Session(impersonate="chrome")
    else:
        s = requests.Session()
    s.headers.update({
        "User-Agent": BROWSER_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "bn-BD,bn;q=0.9,en-US;q=0.8,en;q=0.7",
    })
    return s


SESSION = make_session()


def get(url, referer=None, accept=None, timeout=25, use_plain=False):
    headers = {}
    if referer:
        headers["Referer"] = referer
    if accept:
        headers["Accept"] = accept
    if use_plain:
        r = requests.get(url, headers={"User-Agent": BROWSER_UA, **headers}, timeout=timeout, allow_redirects=True)
    else:
        r = SESSION.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    r.raise_for_status()
    return r


def get_text(url, timeout=25):
    r = get(url, timeout=timeout)
    enc = (getattr(r, "encoding", None) or "").lower()
    if not enc or enc in ("iso-8859-1", "latin-1"):
        apparent = getattr(r, "apparent_encoding", None) or "utf-8"
        try:
            r.encoding = apparent
        except Exception:
            return r.content.decode("utf-8", errors="replace")
    try:
        return r.text
    except Exception:
        return r.content.decode("utf-8", errors="replace")


def decode_google_news_url(url):
    """news.google.com/rss/articles/... থেকে আসল পত্রিকার লিংক বের করে।"""
    if "news.google.com/" not in url:
        return url
    if HAS_GNDECODER:
        try:
            res = gnewsdecoder(url, interval=1, timeout=15)
            decoded = res.get("decoded_url") if isinstance(res, dict) else None
            if (res.get("status") or res.get("success")) and decoded and decoded.startswith("http"):
                return decoded
        except Exception as e:
            print(f"  ! Google News লিংক ডিকোড ব্যর্থ: {e}")
    return None


def canon(u, src=None):
    u = (u or "").strip().split("#")[0].split("?")[0]
    if src and src.get("type") == "scrape":
        return (u.rstrip("/") + "/") if src.get("trailing_slash") else u.rstrip("/")
    return u.rstrip("/") if u.count("/") > 3 else u


def is_skipped_url(url, src):
    lower = url.lower()
    if any(p.lower() in lower for p in src.get("skip_paths", [])):
        return True
    if SKIP_POLITICS and any(k in lower for k in POLITICS_KEYWORDS):
        return True
    return False


# ------------------------------- RSS + Scraping -------------------------------
def _local_tag(tag):
    return tag.split("}", 1)[1].lower() if "}" in tag else tag.lower()


def _extract_rss_image(item, base_url):
    """RSS/Atom আইটেম থেকে ছবির URL বের করে।"""
    # ১) media:content / media:thumbnail / enclosure
    for el in item.iter():
        t = _local_tag(el.tag)
        if t in ("content", "thumbnail"):
            url = (el.attrib.get("url") or "").strip()
            media_type = (el.attrib.get("type") or "").lower()
            medium = (el.attrib.get("medium") or "").lower()
            if url and (medium == "image" or media_type.startswith("image/") or any(ext in url.lower() for ext in VALID_IMAGE_EXT_HINTS)):
                return urljoin(base_url, url)
        elif t == "enclosure":
            url = (el.attrib.get("url") or "").strip()
            enc_type = (el.attrib.get("type") or "").lower()
            if url and (enc_type.startswith("image/") or any(ext in url.lower() for ext in VALID_IMAGE_EXT_HINTS)):
                return urljoin(base_url, url)

    # ২) description / content:encoded / summary এর ভেতরের <img>
    for child in item:
        t = _local_tag(child.tag)
        if t in ("description", "encoded", "summary", "content") and child.text:
            if "<img" in child.text.lower():
                soup = BeautifulSoup(html_lib.unescape(child.text), "html.parser")
                img = soup.find("img")
                if img:
                    src = img.get("src") or img.get("data-src") or ""
                    if src and not _is_bad_image_url(src):
                        return urljoin(base_url, src)
    return None


def parse_rss_feed(xml_bytes, feed_url):
    """RSS 2.0 ও Atom — দুই ফরম্যাটের ফিড থেকেই (url, meta_dict) তালিকা ফেরত দেয়।"""
    root = ET.fromstring(xml_bytes)
    items = []
    for node in root.iter():
        if _local_tag(node.tag) not in ("item", "entry"):
            continue
        link, title, desc = "", "", ""
        for child in node:
            t = _local_tag(child.tag)
            if t == "link":
                href = (child.attrib.get("href") or "").strip()
                text = (child.text or "").strip()
                rel = (child.attrib.get("rel") or "alternate").lower()
                if href and rel == "alternate":
                    link = href
                elif text and not link:
                    link = text
            elif t == "title" and child.text:
                title = html_lib.unescape(child.text).strip()
            elif t in ("description", "summary", "encoded") and child.text and not desc:
                plain = BeautifulSoup(html_lib.unescape(child.text), "html.parser").get_text(" ", strip=True)
                desc = plain[:600]
        if not link or not link.startswith("http"):
            continue
        link = canon(urljoin(feed_url, link))
        rss_img = _extract_rss_image(node, link)
        items.append((link, {"title": title, "desc": desc, "rss_image": rss_img}))
    return items


def collect_from_google_news(src):
    domain = src.get("google_news_domain")
    if not domain or not USE_GOOGLE_NEWS_FALLBACK:
        return [], {}
    gnews_url = (
        f"https://news.google.com/rss/search?q=site:{domain}&hl=bn&gl=BD&ceid=BD:bn"
    )
    rss_meta = {}
    try:
        r = get(
            gnews_url,
            accept="application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
            timeout=20,
            use_plain=True,
        )
        parsed = parse_rss_feed(r.content, gnews_url)
        links = []
        for u, meta in parsed[:40]:
            if u not in rss_meta:
                meta["from_gnews"] = True
                rss_meta[u] = meta
                links.append(u)
        if links:
            print(f"  Google News ফলব্যাক ({domain}): {len(links)}টি খবর")
            return links, rss_meta
    except Exception as e:
        print(f"  ✘ Google News ফলব্যাক ({domain}) ব্যর্থ: {e}")
    return [], rss_meta


def collect_from_rss(src):
    rss_meta = {}
    for feed_url in src.get("feeds", []):
        try:
            r = get(
                feed_url,
                accept="application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
                timeout=20,
            )
            parsed = parse_rss_feed(r.content, feed_url)
            links = []
            for u, meta in parsed:
                if u not in rss_meta:
                    rss_meta[u] = meta
                    links.append(u)
            if links:
                print(f"  RSS {feed_url}: {len(links)}টি খবর")
                return [links], rss_meta
            print(f"  RSS {feed_url}: ০টি খবর, পরের ফিড দেখছি")
        except Exception as e:
            print(f"  ✘ RSS {feed_url} আনা যায়নি: {e}")

    # সরাসরি RSS ব্যর্থ হলে Google News বাংলা RSS ফলব্যাক চেষ্টা
    g_links, g_meta = collect_from_google_news(src)
    if g_links:
        rss_meta.update(g_meta)
        return [g_links], rss_meta

    print(f"  ← {src['name']}: কোনো RSS ফিড কাজ করেনি")
    return [[]], rss_meta


def collect_from_scrape(src):
    """সাইটের প্রতিটা পেজ থেকে খবরের লিংক বের করে।"""
    pattern = re.compile(src["link_re"])
    result = []
    for page in src.get("pages", []):
        links = []
        try:
            soup = BeautifulSoup(get_text(page), "html.parser")
            for a in soup.find_all("a", href=True):
                u = canon(urljoin(page, a["href"]), src)
                if pattern.fullmatch(u) and u not in links:
                    links.append(u)
        except Exception as e:
            print(f"  ✘ {page} আনা যায়নি: {e}")
        else:
            warn = "  ← ০টি! সাইট ব্লক করছে বা কাঠামো বদলেছে?" if not links else ""
            print(f"  {page}: {len(links)}টি লিংক{warn}")
        result.append(links)
    return result, {}


def collect_links(src):
    if src.get("type") == "rss":
        return collect_from_rss(src)
    return collect_from_scrape(src)


def interleave(lists):
    """সব পেজ/পত্রিকা থেকে পালা করে লিংক নেয়, যাতে কোনো একটা পত্রিকা বাকিদের চাপা না দেয়।"""
    result, seen = [], set()
    for group in itertools.zip_longest(*lists):
        for u in group:
            if u and u not in seen:
                seen.add(u)
                result.append(u)
    return result


# ------------------------------- ডুপ্লিকেট যাচাই -------------------------------
def _words(text):
    return {w for w in re.findall(r"[\u0980-\u09FFa-zA-Z0-9]+", text) if len(w) >= 3}


def is_duplicate(title, recent_titles):
    wa = _words(title)
    if len(wa) < 3:
        return False
    for other in recent_titles:
        wb = _words(other)
        common = len(wa & wb)
        if common >= 3 and common / min(len(wa), len(wb)) >= 0.5:
            return True
    return False


# ------------------------- ছবি খোঁজা ও ডাউনলোড (মূল ফিক্স) -------------------------
def _is_bad_image_url(url):
    if not url:
        return True
    u = url.strip().lower()
    if u.startswith("data:") or u.endswith(".svg") or ".svg?" in u:
        return True
    return any(hint in u for hint in BAD_IMAGE_HINTS)


def _normalize_img_url(raw_url, page_url):
    if not raw_url:
        return None
    u = raw_url.strip()
    if u.startswith("//"):
        u = "https:" + u
    u = urljoin(page_url, u)
    parsed = urlparse(u)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return u


def _best_from_srcset(srcset):
    best_url, best_w = None, 0
    for part in (srcset or "").split(","):
        tokens = part.strip().split()
        if not tokens:
            continue
        candidate = tokens[0]
        width = 0
        if len(tokens) > 1 and tokens[1].endswith("w"):
            try:
                width = int(tokens[1][:-1])
            except ValueError:
                width = 0
        if width >= best_w:
            best_w, best_url = width, candidate
    return best_url


def _extract_jsonld_images(soup):
    urls = []
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            obj = stack.pop(0)
            if isinstance(obj, dict):
                if "@graph" in obj and isinstance(obj["@graph"], list):
                    stack.extend(obj["@graph"])
                img = obj.get("image")
                if isinstance(img, str):
                    urls.append(img)
                elif isinstance(img, dict) and isinstance(img.get("url"), str):
                    urls.append(img["url"])
                elif isinstance(img, list):
                    for item in img:
                        if isinstance(item, str):
                            urls.append(item)
                        elif isinstance(item, dict) and isinstance(item.get("url"), str):
                            urls.append(item["url"])
    return urls


def extract_image_urls(soup, page_url, rss_image=None):
    """একাধিক স্তরে খবরের আসল ছবির URL তালিকা বের করে (অগ্রাধিকার অনুযায়ী)।"""
    raw_candidates = []

    # ১) Open Graph ও Twitter Meta ট্যাগ (সবচেয়ে নির্ভরযোগ্য)
    meta_checks = [
        ("property", "og:image:secure_url"),
        ("property", "og:image"),
        ("name", "og:image"),
        ("name", "twitter:image"),
        ("property", "twitter:image"),
        ("name", "twitter:image:src"),
        ("property", "twitter:image:src"),
        ("itemprop", "image"),
    ]
    for attr, val in meta_checks:
        for tag in soup.find_all("meta", attrs={attr: val}):
            if tag.get("content"):
                raw_candidates.append(tag["content"])

    # ২) RSS ফিডের ছবি
    if rss_image:
        raw_candidates.append(rss_image)

    # ৩) <link rel="image_src">
    link_img = soup.find("link", rel=lambda r: r and "image_src" in (r if isinstance(r, list) else [r]))
    if link_img and link_img.get("href"):
        raw_candidates.append(link_img["href"])

    # ৪) JSON-LD স্ট্রাকচার্ড ডেটা
    raw_candidates.extend(_extract_jsonld_images(soup))

    # ৫) আর্টিকেল/মেইন কনটেইনারের ভেতরের <img> ট্যাগ (মানবজমিনের মতো সাইটের জন্য খুবই কার্যকর)
    containers = [
        soup.find("article"),
        soup.find("main"),
        soup.find(class_=re.compile(r"(article|news|story|detail|content|entry|featured|single)[_-]?(img|image|photo|body|content|wrap)?", re.I)),
    ]
    for box in containers:
        if not box:
            continue
        for img in box.find_all("img", limit=12):
            for attr in ("data-src", "data-lazy-src", "data-original", "data-hi-res-src"):
                if img.get(attr):
                    raw_candidates.append(img[attr])
            if img.get("srcset"):
                best = _best_from_srcset(img["srcset"])
                if best:
                    raw_candidates.append(best)
            if img.get("src"):
                raw_candidates.append(img["src"])

    # ডি-ডুপ্লিকেট ও ক্লিনআপ
    result, seen = [], set()
    for raw in raw_candidates:
        norm = _normalize_img_url(raw, page_url)
        if not norm or _is_bad_image_url(norm):
            continue
        if norm not in seen:
            seen.add(norm)
            result.append(norm)
        # কোনো কোনো সাইট http দিলে https ভার্সনও আগে চেষ্টা করি
        if norm.startswith("http://"):
            https_ver = "https://" + norm[7:]
            if https_ver not in seen:
                seen.add(https_ver)
                result.insert(max(0, len(result) - 1), https_ver)
    return result[:8]


def _detect_image_mime(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", "png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", "gif"
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", "webp"
    return None, None


def download_image(img_urls, referer_url):
    """ছবি ডাউনলোড, ভ্যালিডেট ও প্রয়োজনে JPEG তে কনভার্ট করে (bytes, mime, filename, url) ফেরত দেয়।"""
    for url in img_urls:
        try:
            r = get(
                url,
                referer=referer_url,
                accept="image/avif,image/webp,image/apng,image/jpeg,image/png,image/*,*/*;q=0.8",
                timeout=20,
            )
            data = r.content
            if len(data) < MIN_IMAGE_BYTES or len(data) > MAX_IMAGE_BYTES:
                continue

            mime, ext = _detect_image_mime(data)
            if not mime:
                ct = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                if not ct.startswith("image/") or "svg" in ct:
                    continue
                mime = ct
                ext = "jpg" if "jpeg" in ct else ct.split("/")[-1]

            if HAS_PIL:
                try:
                    with Image.open(io.BytesIO(data)) as im:
                        w, h = im.size
                        if w < MIN_IMAGE_WIDTH or h < MIN_IMAGE_HEIGHT:
                            continue
                        # ফেসবুকের সাথে সর্বোচ্চ সামঞ্জস্যের জন্য WebP/RGBA কে পরিষ্কার RGB JPEG বানানো
                        if mime != "image/jpeg" or im.mode not in ("RGB", "L"):
                            if im.mode in ("RGBA", "LA", "P"):
                                bg = Image.new("RGB", im.size, (255, 255, 255))
                                rgba = im.convert("RGBA")
                                bg.paste(rgba, mask=rgba.split()[-1])
                                im = bg
                            else:
                                im = im.convert("RGB")
                            buf = io.BytesIO()
                            im.save(buf, format="JPEG", quality=88, optimize=True)
                            data = buf.getvalue()
                            mime, ext = "image/jpeg", "jpg"
                except Exception:
                    continue

            return data, mime, f"news_image.{ext}", url
        except Exception:
            continue
    return None


# -------------------------------- আর্টিকেল পড়া --------------------------------
def read_article(url, src, rss_meta=None):
    rss_meta = rss_meta or {}
    soup = BeautifulSoup(get_text(url), "html.parser")

    def meta(name):
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        return (tag.get("content") or "").strip() if tag else ""

    title = (
        meta("og:title")
        or rss_meta.get("title")
        or (soup.title.string.strip() if soup.title and soup.title.string else "")
    )
    suffix_re = src.get("title_strip_re")
    if suffix_re:
        title = re.sub(suffix_re, "", title).strip()

    desc = meta("og:description") or meta("description") or rss_meta.get("desc") or ""
    root = soup.find("article") or soup.find("main") or soup
    paras = [p.get_text(" ", strip=True) for p in root.find_all("p")]
    body = "\n".join(p for p in paras if len(p) >= 40)[:2500]
    if not body and rss_meta.get("desc"):
        body = rss_meta["desc"]

    img_candidates = extract_image_urls(soup, url, rss_image=rss_meta.get("rss_image"))
    return title, desc, body, img_candidates


# ------------------------------------- Gemini -------------------------------------
class GeminiLimit(Exception):
    """Gemini-র ফ্রি সীমা শেষ বা মডেল পাওয়া যাচ্ছে না।"""


def gemini(prompt, api_key):
    models = [os.getenv("GEMINI_MODEL") or DEFAULT_MODEL] + FALLBACK_MODELS
    for i, model in enumerate(dict.fromkeys(models)):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        waits = (8, 20) if i == 0 else ()
        for attempt in range(len(waits) + 1):
            r = requests.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.4},
                },
                timeout=60,
            )
            if r.status_code in (429, 500, 502, 503, 504):
                if attempt < len(waits):
                    time.sleep(waits[attempt])
                    continue
                print(f"  {model}: সাড়া পাওয়া যায়নি ({r.status_code}), পরের মডেলে যাচ্ছি")
                break
            if r.status_code == 404:
                print(f"  মডেল পাওয়া যায়নি: {model}")
                break
            r.raise_for_status()
            try:
                return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            except (KeyError, IndexError):
                return None
    raise GeminiLimit("কোনো Gemini মডেল এখন সাড়া দিচ্ছে না (সীমা শেষ, সার্ভার ব্যস্ত বা মডেলের নাম বদলেছে)")


def contains_skip_word(text):
    return next((w for w in SKIP_WORDS if w and w in text), None)


def rewrite(title, desc, body, api_key):
    avoid = ""
    if AVOID_WORDS:
        avoid = "\n- এই শব্দগুলো ব্যবহার করবে না, বিকল্প ভাষায় বলবে: " + ", ".join(AVOID_WORDS)
    text = gemini(PROMPT.format(title=title, desc=desc, body=body, avoid=avoid), api_key)
    if not text or text.upper().startswith("SKIP") or len(text) < 30 or len(text) > 1500:
        return None
    for word, replacement in AVOID_WORDS.items():
        text = text.replace(word, replacement)
    return text.strip()


# ------------------------------------ Facebook ------------------------------------
def graph_get(path, **params):
    r = requests.get(f"https://graph.facebook.com/{GRAPH_VERSION}/{path}", params=params, timeout=30)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


def resolve_page_token(page_id, token):
    code, data = graph_get(page_id, fields="access_token", access_token=token)
    if code == 200 and data.get("access_token"):
        return data["access_token"]
    return token


def diagnose_token(token):
    def ts(v):
        return "Never" if not v else datetime.fromtimestamp(v, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    _, data = graph_get("debug_token", input_token=token, access_token=token)
    d = data.get("data") or {}
    if not d:
        print("  টোকেন যাচাই: ফেসবুক টোকেনটাকেই অচল বলছে:", (data.get("error") or {}).get("message"))
        return
    print("  টোকেন যাচাই → type:", d.get("type"), "| valid:", d.get("is_valid"),
          "| expires:", ts(d.get("expires_at")), "| data_access_expires:", ts(d.get("data_access_expires_at")))
    print("  scopes:", ", ".join(d.get("scopes", [])))
    if d.get("error"):
        print("  কারণ:", d["error"].get("message"))


def check_token_matches_page(page_id, token):
    code, me = graph_get("me", fields="id,name", access_token=token)
    if code != 200:
        print("✘ টোকেন কাজ করছে না:", (me.get("error") or {}).get("message"))
        diagnose_token(token)
        sys.exit("টোকেন ঠিক না করা পর্যন্ত থামছি।")
    if str(me.get("id")) != str(page_id):
        sys.exit(
            f"✘ টোকেনটা এই পেজের নয়। টোকেনের মালিক: {me.get('name')} (আইডি {me.get('id')}), "
            f"কিন্তু FB_PAGE_ID = {page_id}। পেজের সঠিক টোকেন বসান।"
        )
    print(f"✔ টোকেন ঠিক আছে, পেজ: {me.get('name')}")


def _handle_fb_error(r, token):
    try:
        err = r.json().get("error", {})
    except ValueError:
        err = {}
    print("  ✘ ফেসবুক এরর:", err.get("code"), err.get("message") or r.text[:300])
    if err.get("code") in FB_STOP_CODES:
        diagnose_token(token)
        sys.exit("টোকেন বা পারমিশনে সমস্যা, আজকের মতো থামছি।")


def _post_first_comment(object_id, link, token):
    r = requests.post(
        f"https://graph.facebook.com/{GRAPH_VERSION}/{object_id}/comments",
        data={"message": f"বিস্তারিত পড়ুন: {link}", "access_token": token},
        timeout=30,
    )
    if r.ok:
        print("  ✔ প্রথম কমেন্টে লিংক যুক্ত হয়েছে")
    else:
        print("  ! কমেন্টে লিংক দেওয়া যায়নি:", r.text[:180])


def post_to_facebook(message, link, page_id, token, image_data=None):
    # ১) ছবিসহ সরাসরি আপলোড (মানবজমিনসহ সব পত্রিকায় ছবি নিশ্চিত করে)
    if POST_MODE == "photo" and image_data is not None:
        img_bytes, mime, filename, _ = image_data
        caption = message if PUT_LINK_IN_COMMENT else f"{message}\n\nবিস্তারিত: {link}"
        r = requests.post(
            f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/photos",
            data={"caption": caption, "published": "true", "access_token": token},
            files={"source": (filename, img_bytes, mime)},
            timeout=45,
        )
        if r.ok:
            data = r.json()
            post_id = data.get("post_id") or data.get("id")
            print("  ✔ ছবিসহ পোস্ট হয়েছে, আইডি:", post_id)
            if PUT_LINK_IN_COMMENT and post_id:
                time.sleep(2)
                _post_first_comment(post_id, link, token)
            return True
        _handle_fb_error(r, token)
        return False

    # ২) ফলব্যাক: সাধারণ লিংক কার্ড পোস্ট
    r = requests.post(
        f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/feed",
        data={"message": message, "link": link, "access_token": token},
        timeout=30,
    )
    if r.ok:
        print("  ✔ লিংক পোস্ট হয়েছে, আইডি:", r.json().get("id"))
        return True
    _handle_fb_error(r, token)
    return False


# -------------------------------------- স্টেট --------------------------------------
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8")), False
    return {"seen": [], "posts": [], "titles": [], "seeded": []}, True


def save_state(state):
    state["seen"] = state["seen"][-5000:]
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    state["posts"] = [p for p in state["posts"] if datetime.fromisoformat(p["time"]) > cutoff]
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


# --------------------------------------- মেইন ---------------------------------------
def main():
    dry = os.getenv("DRY_RUN") == "1"
    api_key = os.environ["AI_API_KEY"]
    page_id = os.getenv("FB_PAGE_ID")
    token = os.getenv("FB_PAGE_TOKEN")
    if not dry and not (page_id and token):
        sys.exit("FB_PAGE_ID বা FB_PAGE_TOKEN secret পাওয়া যায়নি।")
    if not dry:
        token = resolve_page_token(page_id, token)
        check_token_matches_page(page_id, token)

    print(
        f"পোস্ট মোড: {POST_MODE} | ছবি বাধ্যতামূলক: {REQUIRE_IMAGE} | "
        f"Pillow: {HAS_PIL} | curl_cffi: {HAS_CFFI and USE_CURL_CFFI} | "
        f"GoogleNewsDecoder: {HAS_GNDECODER}"
    )
    state, first_run = load_state()
    state.setdefault("titles", [])
    seen = set(state["seen"])
    now = datetime.now(timezone.utc)

    seeded = set(state.get("seeded", []))
    if not first_run and "seeded" not in state:
        seeded = {"dailysangram"}
    new_sources = (
        []
        if (first_run or not SEED_NEW_SOURCES)
        else [s["id"] for s in SOURCES if s["id"] not in seeded]
    )

    per_source, src_of, rss_meta_map = [], {}, {}
    working_sources = set()
    for src in SOURCES:
        print(f"\n{src['name']} ({src['type']}):")
        page_lists, meta_map = collect_links(src)
        rss_meta_map.update(meta_map)
        count = 0
        for links in page_lists:
            for u in links:
                src_of.setdefault(u, src)
                count += 1
        if count > 0:
            working_sources.add(src["id"])
        per_source.append(interleave(page_lists))

    # সব পত্রিকা থেকে পালা করে বাছাই: প্রতিটি পত্রিকা সমান সুযোগ পাবে
    candidates = [u for u in interleave(per_source) if u not in seen]
    seed_urls = [u for u in candidates if src_of[u]["id"] in new_sources]
    postable = [
        u for u in candidates
        if src_of[u]["id"] not in new_sources and not is_skipped_url(u, src_of[u])
    ]
    print(f"\nমোট নতুন লিংক: {len(candidates)}, পোস্টযোগ্য: {len(postable)}, ড্রাই রান: {dry}")
    if new_sources:
        active_new = [sid for sid in new_sources if sid in working_sources]
        if active_new:
            print(f"নতুন সক্রিয় পত্রিকা {active_new}: এই রানে শুধু দেখা হিসেবে সেভ হবে ({len(seed_urls)}টি লিংক), পরের রান থেকেই পোস্ট শুরু হবে।")

    if first_run and not candidates:
        print("কোনো লিংক পাওয়া যায়নি, স্টেট তৈরি করছি না।")
        return

    recent = [p for p in state["posts"] if datetime.fromisoformat(p["time"]) > now - timedelta(hours=24)]
    quota = max(0, MAX_POSTS_PER_DAY - len(recent))
    limit = min(1 if first_run else MAX_POSTS_PER_RUN, quota)
    if first_run:
        print("প্রথম রান: সবচেয়ে ওপরের ১টা খবর টেস্ট পোস্ট হবে, বাকিগুলো দেখা হয়েছে ধরা হবে।")

    recent_titles = list(state["titles"])
    posted = 0
    handled = set()
    fail_streak = 0

    for raw_url in postable:
        if posted >= limit:
            break
        handled.add(raw_url)
        src = src_of[raw_url]
        meta = rss_meta_map.get(raw_url)

        # Google News ফলব্যাক লিংক হলে আসল পত্রিকার URL বের করি
        url = raw_url
        if "news.google.com/" in raw_url:
            decoded = decode_google_news_url(raw_url)
            if not decoded:
                print(f"\n→ [{src['name']}] Google News লিংক ডিকোড করা যায়নি, বাদ")
                continue
            if decoded in seen or is_skipped_url(decoded, src):
                print(f"\n→ [{src['name']}] ডিকোডেড লিংক আগেই দেখা বা বাদ: {decoded}")
                continue
            url = decoded

        print(f"\n→ [{src['name']}] {url}")
        try:
            title, desc, body, img_candidates = read_article(url, src, meta)
            if len(desc) + len(body) < 80:
                print("  খবরের লেখা খুব কম, বাদ")
                continue
            hit = contains_skip_word(f"{title} {desc} {body}")
            if hit:
                print(f"  নিষিদ্ধ শব্দ ({hit}) আছে, বাদ")
                continue
            if is_duplicate(title, recent_titles):
                print("  একই খবর আগেই পোস্ট হয়েছে মনে হচ্ছে, বাদ:", title)
                continue

            image_data = None
            if POST_MODE == "photo":
                if img_candidates:
                    image_data = download_image(img_candidates, referer_url=url)
                if image_data:
                    print(f"  ✔ ছবি প্রস্তুত ({len(image_data[0]) // 1024} KB, {image_data[1]}): {image_data[3][:90]}")
                elif REQUIRE_IMAGE:
                    print(f"  ✘ বৈধ ছবি পাওয়া যায়নি ({len(img_candidates)}টি চেষ্টা), REQUIRE_IMAGE=True হওয়ায় বাদ")
                    continue
                else:
                    print("  ! ছবি পাওয়া যায়নি, লিংক কার্ড হিসেবে পোস্ট হবে")

            caption = rewrite(title, desc, body, api_key)
        except GeminiLimit as e:
            print("  Gemini:", e, "\n  এই রানে আর চেষ্টা করছি না।")
            break
        except Exception as e:
            print("  পড়া/রিরাইট ব্যর্থ:", e)
            fail_streak += 1
            if fail_streak >= 3:
                print("  পরপর ৩টা ব্যর্থ, এই রানে আর চেষ্টা করছি না।")
                break
            continue

        fail_streak = 0
        if not caption:
            print("  ক্যাপশন তৈরি হয়নি (SKIP), বাদ")
            continue

        hit = contains_skip_word(caption)
        if hit:
            print(f"  ক্যাপশনে নিষিদ্ধ শব্দ ({hit}) এসেছে, বাদ")
            continue

        message = f"{caption}\n\nসূত্র: {src['name']}"
        print("  ক্যাপশন:\n" + "\n".join("    " + line for line in message.splitlines()))
        if dry:
            posted += 1
            recent_titles.append(title)
            continue
        if post_to_facebook(message, url, page_id, token, image_data=image_data):
            posted += 1
            recent_titles.append(title)
            state["titles"] = recent_titles[-300:]
            state["posts"].append({"url": url, "source": src["id"], "time": datetime.now(timezone.utc).isoformat()})
            state["seen"].append(raw_url)
            if url != raw_url:
                state["seen"].append(url)
            save_state(state)
            time.sleep(5)

    if not dry:
        keep_for_next = set() if (first_run or quota == 0) else set(postable) - handled
        for u in candidates:
            if u not in keep_for_next and u not in state["seen"]:
                state["seen"].append(u)
        # শুধু যেসব সোর্স থেকে সত্যিই অন্তত ১টি লিংক পাওয়া গেছে সেগুলোই seeded হবে!
        state["seeded"] = sorted(
            working_sources if first_run else (seeded | (set(new_sources) & working_sources))
        )
        save_state(state)
    print(f"\nশেষ। এই রানে পোস্ট: {posted}")


if __name__ == "__main__":
    main()
