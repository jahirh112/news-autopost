#!/usr/bin/env python3
"""
দেশচিত্র পেজের অটো নিউজ পোস্টার
dailysangram.com  ->  Gemini (রিরাইট)  ->  Facebook Page

Secrets (GitHub Actions থেকে আসে):
  1518062634713902, EAGnTBmKHke8BTC984scFspeZCnDIBmZCfSlBzBVqzl3foRA4H86BHC0Pa4UPg9BNJpaZAR40QTR0kSdOZAZCJSqeZCjUZAd0eyPfqZAMscgoD0YZAsaseSEh51pW7EZAsEeftUdUOEI8UHF3UR5Vt2jHUyInLAxhJMex8mLfLHjjKt2gwgiZADsja53zewwLB5nDGA9wPtf, AQ.Ab8RN6KEs_RY533tE1uSZEt0SiXVRNNthZlnopjWURiPBCRXeA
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
BASE = "https://dailysangram.com"
# bangladesh = দেশ, international = আন্তর্জাতিক, sports = খেলা, economy = অর্থনীতি
CATEGORIES = ["bangladesh", "international", "sports", "economy"]
# এই পথের খবর পোস্ট হবে না। রাজনীতির খবরও পোস্ট করতে চাইলে লাইনটা [] করে দিন।
SKIP_PATHS = ["/bangladesh/politics/"]
MAX_POSTS_PER_RUN = 2      # প্রতি রানে সর্বোচ্চ কয়টা পোস্ট
MAX_POSTS_PER_DAY = 25     # ২৪ ঘণ্টায় সর্বোচ্চ কয়টা পোস্ট
DEFAULT_MODEL = "gemini-3.1-flash-lite"
FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite"]
GRAPH_VERSION = "v27.0"
SOURCE_NAME = "দৈনিক সংগ্রাম"
# --------------------------------------------------------------------------------

UA = "Mozilla/5.0 (compatible; DeshchitraBot/1.0)"
STATE_FILE = Path("posted.json")
ID_PART = r"[A-Za-z0-9]{12,16}"
LINK_RE = re.compile(
    r"https://dailysangram\.com/(?:%s)(?:/[a-z0-9\-]+)*/%s/" % ("|".join(CATEGORIES), ID_PART)
)
# এই কোডগুলো এলে বুঝতে হবে টোকেন/পারমিশনে সমস্যা, তাই আর পোস্টের চেষ্টা হবে না
FB_STOP_CODES = {10, 102, 190, 200, 368}

PROMPT = """তুমি একটি বাংলা নিউজ ফেসবুক পেজের সম্পাদক। নিচের খবর পড়ে ফেসবুক পোস্টের ক্যাপশন লেখো।
নিয়ম:
- ২-৩টি ছোট বাক্য, সহজ ও স্বাভাবিক বাংলায়, নিজের ভাষায় লিখবে। মূল লেখার বাক্য হুবহু তুলবে না।
- শুধু নিচের লেখায় থাকা তথ্য ব্যবহার করবে। নিজে কোনো তথ্য, সংখ্যা, নাম বা মন্তব্য যোগ করবে না।
- কারও বক্তব্য বা অভিযোগ হলে স্পষ্ট করবে কে বলেছেন (যেমন "... বলেছেন", "... দাবি করেছেন"); সেটাকে নিশ্চিত তথ্যের মতো লিখবে না।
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


def article_links(category):
    """একটি ক্যাটাগরি পেজ থেকে খবরের লিংক বের করে (পেজে যে ক্রমে আছে সেই ক্রমে)।"""
    soup = BeautifulSoup(get(f"{BASE}/{category}/").text, "html.parser")
    links = []
    for a in soup.find_all("a", href=True):
        u = urljoin(BASE + "/", a["href"]).split("#")[0].split("?")[0]
        if not u.endswith("/"):
            u += "/"
        if LINK_RE.fullmatch(u) and u not in links:
            links.append(u)
    return links


def interleave(lists):
    """চার ক্যাটাগরি থেকে পালা করে লিংক নেয়, যাতে পেজে সব বিষয় মিশে থাকে।"""
    result, seen = [], set()
    for group in itertools.zip_longest(*lists):
        for u in group:
            if u and u not in seen:
                seen.add(u)
                result.append(u)
    return result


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
def gemini(prompt, api_key):
    models = [os.getenv("GEMINI_MODEL") or DEFAULT_MODEL] + FALLBACK_MODELS
    for model in dict.fromkeys(models):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(3):
            r = requests.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.4},
                },
                timeout=60,
            )
            if r.status_code == 429:  # প্রতি মিনিটের সীমা, একটু অপেক্ষা করে আবার
                time.sleep(20 * (attempt + 1))
                continue
            if r.status_code == 404:  # মডেলের নাম বদলে গেছে, পরের মডেলে যাও
                print(f"  মডেল পাওয়া যায়নি: {model}")
                break
            r.raise_for_status()
            try:
                return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            except (KeyError, IndexError):
                return None  # Gemini উত্তর দেয়নি (সেফটি ব্লক ইত্যাদি)
    raise RuntimeError("কোনো Gemini মডেলে উত্তর পাওয়া যায়নি (লিমিট বা মডেলের নাম দেখুন)")


def rewrite(title, desc, body, api_key):
    text = gemini(PROMPT.format(title=title, desc=desc, body=body), api_key)
    if not text or text.upper().startswith("SKIP") or len(text) < 30 or len(text) > 1500:
        return None
    return text


# ------------------------------------ Facebook ------------------------------------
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

    state, first_run = load_state()
    seen = set(state["seen"])
    now = datetime.now(timezone.utc)

    lists = []
    for cat in CATEGORIES:
        try:
            lists.append(article_links(cat))
        except Exception as e:  # একটা ক্যাটাগরি ফেল করলে বাকিগুলো চলবে
            print(f"{cat} পেজ আনা যায়নি: {e}")
    candidates = [u for u in interleave(lists) if u not in seen]
    postable = [u for u in candidates if not any(p in u for p in SKIP_PATHS)]
    print(f"নতুন লিংক: {len(candidates)}, পোস্টযোগ্য: {len(postable)}, ড্রাই রান: {dry}")

    if first_run and not candidates:
        print("কোনো লিংক পাওয়া যায়নি, স্টেট তৈরি করছি না।")
        return

    recent = [p for p in state["posts"] if datetime.fromisoformat(p["time"]) > now - timedelta(hours=24)]
    quota = max(0, MAX_POSTS_PER_DAY - len(recent))
    # প্রথম রানে শুধু ১টা টেস্ট পোস্ট, বাকি পুরোনো খবর "দেখা হয়েছে" ধরা হবে
    limit = min(1 if first_run else MAX_POSTS_PER_RUN, quota)
    if first_run:
        print("প্রথম রান: সবচেয়ে ওপরের ১টা খবর পোস্ট হবে, বাকিগুলো দেখা হয়েছে ধরা হবে।")

    posted = 0
    for url in postable:
        if posted >= limit:
            break
        print(f"\n→ {url}")
        try:
            title, desc, body = read_article(url)
            if len(desc) + len(body) < 80:
                print("  খবরের লেখা খুব কম, বাদ")
                continue
            caption = rewrite(title, desc, body, api_key)
        except Exception as e:
            print("  পড়া/রিরাইট ব্যর্থ:", e)
            continue
        if not caption:
            print("  ক্যাপশন তৈরি হয়নি (SKIP), বাদ")
            continue

        message = f"{caption}\n\nসূত্র: {SOURCE_NAME}"
        print("  ক্যাপশন:\n" + "\n".join("    " + line for line in message.splitlines()))
        if dry:
            posted += 1
            continue
        if post_to_facebook(message, url, page_id, token):
            posted += 1
            state["posts"].append({"url": url, "time": datetime.now(timezone.utc).isoformat()})
            state["seen"].append(url)
            save_state(state)  # প্রতিটা সফল পোস্টের পরেই সেভ, যাতে ডুপ্লিকেট না হয়
            time.sleep(5)

    if not dry:
        for u in candidates:  # এই রানে যা দেখা হলো, পরের রানে আর ধরা হবে না
            if u not in state["seen"]:
                state["seen"].append(u)
        save_state(state)
    print(f"\nশেষ। এই রানে পোস্ট: {posted}")


if __name__ == "__main__":
    main()
