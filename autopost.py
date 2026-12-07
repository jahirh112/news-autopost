#!/usr/bin/env python3
"""
দেশচিত্র পেজের অটো নিউজ পোস্টার
dailysangram.com  ->  Gemini (রিরাইট)  ->  Facebook Page

Secrets (GitHub Actions থেকে আসে):
  FB_PAGE_ID, FB_PAGE_TOKEN, AI_API_KEY
"""
import itertools
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

# ------------------------- সেটিংস (এখানে বদলাতে পারবেন) -------------------------
# প্রতিটা সাইটের জন্য একটা করে ব্লক। নতুন সাইট যোগ করতে নিচের ব্লক কপি করে বদলে নিন।
#   id           : ছোট ইংরেজি নাম (একবার দিলে আর বদলাবেন না)
#   name         : ক্যাপশনের শেষে "সূত্র: ..." এ যে নাম বসবে
#   pages        : যেসব পেজে খবরের লিংকের তালিকা আছে
#   link_re      : খবরের লিংক চেনার নিয়ম (regex)
#   skip_paths   : লিংকে এই অংশ থাকলে পোস্ট হবে না (যেমন রাজনীতির পথ)
SOURCES = [
    {
        "id": "dailysangram",
        "name": "দৈনিক সংগ্রাম",
        "trailing_slash": True,
        # bangladesh = দেশ, international = আন্তর্জাতিক, sports = খেলা, economy = অর্থনীতি
        "pages": [f"https://dailysangram.com/{c}/" for c in ("bangladesh", "international", "sports", "economy")],
        "link_re": r"https://dailysangram\.com/(?:bangladesh|international|sports|economy)(?:/[a-z0-9\-]+)*/[A-Za-z0-9]{12,16}/",
        "skip_paths": ["/bangladesh/politics/"],  # রাজনীতিও চাইলে [] করে দিন
    },
    {
        "id": "mzamin",
        "name": "মানবজমিন",
        "trailing_slash": False,
        # দেশ-বিদেশ, বাংলারজমিন (দেশ), বিশ্বজমিন (আন্তর্জাতিক), খেলা, অর্থ-বাণিজ্য। রাজনীতি পেজ ইচ্ছা করেই বাদ।
        "pages": ["https://www.mzamin.com/category/" + c
                  for c in ("দেশ-বিদেশ", "বাংলারজমিন", "বিশ্বজমিন", "খেলা", "অর্থ-বাণিজ্য")],
        "link_re": r"https://www\.mzamin\.com/article/\d+",
        "skip_paths": [],
    },
]
# ---- ফেসবুক কমিউনিটি স্ট্যান্ডার্ডের জন্য শব্দ-নিয়ন্ত্রণ ----
# SKIP_WORDS : খবরে (বা তৈরি ক্যাপশনে) এই শব্দ থাকলে খবরটা পোস্টই হবে না।   যেমন: ["শব্দ১", "শব্দ২"]
# AVOID_WORDS: ক্যাপশনে এই শব্দ এলে বদলে বিকল্প বসবে। বিকল্প "" দিলে শব্দটা মুছে যাবে।   যেমন: {"শব্দ": "বিকল্প"}
# শব্দগুলো আপনার পেজের অভিজ্ঞতা থেকে (কোন পোস্ট ফেসবুক আটকাল) ঠিক করুন।
SKIP_WORDS = []
AVOID_WORDS = {}

# সীমা: ফেসবুক ঘনঘন বেশি পোস্টকে স্প্যাম ধরতে পারে, তাই এগুলো একটা নিরাপত্তা-বেড়া।
# বাড়াতে বা কমাতে নিচের সংখ্যা বদলান (অথবা workflow-তে MAX_POSTS_PER_RUN / MAX_POSTS_PER_DAY দিন)।
MAX_POSTS_PER_RUN = int(os.getenv("MAX_POSTS_PER_RUN") or 10)    # প্রতি রানে সর্বোচ্চ কয়টা পোস্ট
MAX_POSTS_PER_DAY = int(os.getenv("MAX_POSTS_PER_DAY") or 300)   # ২৪ ঘণ্টায় সর্বোচ্চ কয়টা পোস্ট
DEFAULT_MODEL = "gemini-3.1-flash-lite"
FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite"]
GRAPH_VERSION = "v27.0"
# --------------------------------------------------------------------------------

UA = "Mozilla/5.0 (compatible; DeshchitraBot/1.0)"
STATE_FILE = Path("posted.json")
# এই কোডগুলো এলে বুঝতে হবে টোকেন/পারমিশনে সমস্যা, তাই আর পোস্টের চেষ্টা হবে না
FB_STOP_CODES = {10, 102, 190, 200, 368}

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
def get(url):
    r = requests.get(url, headers={"User-Agent": UA}, timeout=25)
    r.raise_for_status()
    r.encoding = "utf-8"
    return r


def canon(u, src):
    u = u.split("#")[0].split("?")[0]
    return (u.rstrip("/") + "/") if src.get("trailing_slash") else u.rstrip("/")


def collect_links(src):
    """সাইটের প্রতিটা পেজ থেকে খবরের লিংক বের করে। পেজ অনুযায়ী আলাদা তালিকা ফেরত দেয়।"""
    pattern = re.compile(src["link_re"])
    result = []
    for page in src["pages"]:
        links = []
        try:
            soup = BeautifulSoup(get(page).text, "html.parser")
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
    return result


def interleave(lists):
    """সব পেজ থেকে পালা করে লিংক নেয়, যাতে সাইট ও বিষয় মিশে থাকে।"""
    result, seen = [], set()
    for group in itertools.zip_longest(*lists):
        for u in group:
            if u and u not in seen:
                seen.add(u)
                result.append(u)
    return result


def _words(text):
    return {w for w in re.findall(r"[\u0980-\u09FFa-zA-Z0-9]+", text) if len(w) >= 3}


def is_duplicate(title, recent_titles):
    """একই খবর অন্য সাইট থেকে আগেই পোস্ট হয়েছে কি না, শিরোনামের শব্দ মিলিয়ে আন্দাজ করে।
    কমপক্ষে ৩টা শব্দ মিলতে হবে এবং ছোট শিরোনামের অর্ধেক বা বেশি শব্দ মিলতে হবে। নিখুঁত নয়।"""
    wa = _words(title)
    if len(wa) < 3:
        return False
    for other in recent_titles:
        wb = _words(other)
        common = len(wa & wb)
        if common >= 3 and common / min(len(wa), len(wb)) >= 0.5:
            return True
    return False


def read_article(url):
    soup = BeautifulSoup(get(url).text, "html.parser")

    def meta(name):
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        return (tag.get("content") or "").strip() if tag else ""

    title = meta("og:title") or (soup.title.string.strip() if soup.title and soup.title.string else "")
    title = re.sub(r"\s*[|\-]\s*দৈনিক সংগ্রাম\s*$", "", title)
    desc = meta("og:description") or meta("description")
    root = soup.find("article") or soup
    paras = [p.get_text(" ", strip=True) for p in root.find_all("p")]
    body = "\n".join(p for p in paras if len(p) >= 50)[:2500]
    return title, desc, body


# ------------------------------------- Gemini -------------------------------------
class GeminiLimit(Exception):
    """Gemini-র ফ্রি সীমা শেষ বা মডেল পাওয়া যাচ্ছে না।"""


def gemini(prompt, api_key):
    models = [os.getenv("GEMINI_MODEL") or DEFAULT_MODEL] + FALLBACK_MODELS
    for i, model in enumerate(dict.fromkeys(models)):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        waits = (8, 20) if i == 0 else ()  # শুধু প্রথম মডেলে অল্প অপেক্ষা, বাকিগুলোতে সরাসরি পরের মডেল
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
            if r.status_code in (429, 500, 502, 503, 504):  # সীমা শেষ বা গুগলের সার্ভার সাময়িকভাবে ব্যস্ত
                if attempt < len(waits):
                    time.sleep(waits[attempt])
                    continue
                print(f"  {model}: সাড়া পাওয়া যায়নি ({r.status_code}), পরের মডেলে যাচ্ছি")
                break
            if r.status_code == 404:  # মডেলের নাম বদলে গেছে, পরের মডেলে যাও
                print(f"  মডেল পাওয়া যায়নি: {model}")
                break
            r.raise_for_status()
            try:
                return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            except (KeyError, IndexError):
                return None  # Gemini উত্তর দেয়নি (সেফটি ব্লক ইত্যাদি)
    raise GeminiLimit("কোনো Gemini মডেল এখন সাড়া দিচ্ছে না (সীমা শেষ, গুগলের সার্ভার ব্যস্ত বা মডেলের নাম বদলেছে)")


def contains_skip_word(text):
    return next((w for w in SKIP_WORDS if w and w in text), None)


def rewrite(title, desc, body, api_key):
    avoid = ""
    if AVOID_WORDS:
        avoid = "\n- এই শব্দগুলো ব্যবহার করবে না, বিকল্প ভাষায় বলবে: " + ", ".join(AVOID_WORDS)
    text = gemini(PROMPT.format(title=title, desc=desc, body=body, avoid=avoid), api_key)
    if not text or text.upper().startswith("SKIP") or len(text) < 30 or len(text) > 1500:
        return None
    for word, replacement in AVOID_WORDS.items():  # মডেল ভুলে ব্যবহার করলেও এখানে বদলে যাবে
        text = text.replace(word, replacement)
    return text.strip()


def graph_get(path, **params):
    r = requests.get(f"https://graph.facebook.com/{GRAPH_VERSION}/{path}", params=params, timeout=30)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


def resolve_page_token(page_id, token):
    """User বা System User টোকেন দিলে তা থেকে পেজ টোকেন বের করে নেয়। পেজ টোকেন হলে যেমন আছে তেমনই রাখে।"""
    code, data = graph_get(page_id, fields="access_token", access_token=token)
    if code == 200 and data.get("access_token"):
        return data["access_token"]
    return token


def diagnose_token(token):
    """টোকেন নষ্ট হলে লগে কারণ দেখায়। টোকেনের মান কখনো প্রিন্ট হয় না।"""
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
    """পোস্টের আগেই যাচাই: টোকেনটা কি সত্যিই এই পেজের? না হলে কারণ দেখিয়ে থামে (Gemini/সাইটে আর কিছু করে না)।"""
    code, me = graph_get("me", fields="id,name", access_token=token)
    if code != 200:
        print("✘ টোকেন কাজ করছে না:", (me.get("error") or {}).get("message"))
        diagnose_token(token)
        sys.exit("টোকেন ঠিক না করা পর্যন্ত থামছি।")
    if str(me.get("id")) != str(page_id):
        sys.exit(
            f"✘ টোকেনটা এই পেজের নয়। টোকেনের মালিক: {me.get('name')} (আইডি {me.get('id')}), "
            f"কিন্তু FB_PAGE_ID = {page_id}। দেশচিত্রের পেজ-টোকেন বসান।"
        )
    print(f"✔ টোকেন ঠিক আছে, পেজ: {me.get('name')}")


def post_to_facebook(message, link, page_id, token):
    r = requests.post(
        f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/feed",
        data={"message": message, "link": link, "access_token": token},
        timeout=30,
    )
    if r.ok:
        print("  ✔ পোস্ট হয়েছে, আইডি:", r.json().get("id"))
        return True
    try:
        err = r.json().get("error", {})
    except ValueError:
        err = {}
    print("  ✘ ফেসবুক এরর:", err.get("code"), err.get("message") or r.text[:300])
    if err.get("code") in FB_STOP_CODES:
        diagnose_token(token)
        sys.exit("টোকেন বা পারমিশনে সমস্যা, আজকের মতো থামছি। টোকেন ও অ্যাপের পারমিশন দেখুন।")
    return False


# -------------------------------------- স্টেট --------------------------------------
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8")), False
    return {"seen": [], "posts": []}, True


def save_state(state):
    state["seen"] = state["seen"][-3000:]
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

    state, first_run = load_state()
    state.setdefault("titles", [])
    seen = set(state["seen"])
    now = datetime.now(timezone.utc)

    # যেসব সাইট আগে কখনো চালানো হয়নি, প্রথম রানে সেগুলোর পুরোনো খবর শুধু "দেখা হয়েছে" ধরা হয়
    seeded = set(state.get("seeded", []))
    if not first_run and "seeded" not in state:
        seeded = {"dailysangram"}  # আগের সংস্করণের স্টেট
    new_sources = [] if first_run else [s["id"] for s in SOURCES if s["id"] not in seeded]

    per_source, src_of = [], {}
    for src in SOURCES:
        print(f"\n{src['name']}:")
        page_lists = collect_links(src)
        for links in page_lists:
            for u in links:
                src_of.setdefault(u, src)
        per_source.append(interleave(page_lists))

    # সাইট ধরে পালা করে: ১ম সাইটের ১ম, ২য় সাইটের ১ম, ১ম সাইটের ২য়... যাতে একটা সাইট বাকিদের ঠেলে না দেয়
    candidates = [u for u in interleave(per_source) if u not in seen]
    seed_urls = [u for u in candidates if src_of[u]["id"] in new_sources]
    postable = [
        u for u in candidates
        if src_of[u]["id"] not in new_sources
        and not any(p in u for p in src_of[u].get("skip_paths", []))
    ]
    print(f"\nনতুন লিংক: {len(candidates)}, পোস্টযোগ্য: {len(postable)}, ড্রাই রান: {dry}")
    if new_sources:
        print(f"নতুন সাইট {new_sources}: এই রানে শুধু দেখা হবে, পোস্ট হবে না ({len(seed_urls)}টি লিংক)।")

    if first_run and not candidates:
        print("কোনো লিংক পাওয়া যায়নি, স্টেট তৈরি করছি না।")
        return

    recent = [p for p in state["posts"] if datetime.fromisoformat(p["time"]) > now - timedelta(hours=24)]
    quota = max(0, MAX_POSTS_PER_DAY - len(recent))
    # প্রথম রানে শুধু ১টা টেস্ট পোস্ট, বাকি পুরোনো খবর "দেখা হয়েছে" ধরা হবে
    limit = min(1 if first_run else MAX_POSTS_PER_RUN, quota)
    if first_run:
        print("প্রথম রান: সবচেয়ে ওপরের ১টা খবর পোস্ট হবে, বাকিগুলো দেখা হয়েছে ধরা হবে।")

    recent_titles = list(state["titles"])
    posted = 0
    handled = set()
    fail_streak = 0
    for url in postable:
        if posted >= limit:
            break
        handled.add(url)
        src = src_of[url]
        print(f"\n→ [{src['name']}] {url}")
        try:
            title, desc, body = read_article(url)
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
        if post_to_facebook(message, url, page_id, token):
            posted += 1
            recent_titles.append(title)
            state["titles"] = recent_titles[-300:]
            state["posts"].append({"url": url, "time": datetime.now(timezone.utc).isoformat()})
            state["seen"].append(url)
            save_state(state)  # প্রতিটা সফল পোস্টের পরেই সেভ, যাতে ডুপ্লিকেট না হয়
            time.sleep(5)

    if not dry:
        # যা দেখা হলো তা পরের রানে আর ধরা হবে না। সীমার কারণে যেগুলোয় পৌঁছানো যায়নি, সেগুলো পরের রানের জন্য থাকবে
        # (তবে প্রথম রান বা দৈনিক সীমা শেষ হলে বাকিগুলো বাদ, যাতে পুরোনো খবরের স্তূপ না জমে)
        keep_for_next = set() if (first_run or quota == 0) else set(postable) - handled
        for u in candidates:
            if u not in keep_for_next and u not in state["seen"]:
                state["seen"].append(u)
        state["seeded"] = sorted({s["id"] for s in SOURCES} if first_run else seeded | set(new_sources))
        save_state(state)
    print(f"\nশেষ। এই রানে পোস্ট: {posted}")


if __name__ == "__main__":
    main()
