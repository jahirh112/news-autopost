#!/usr/bin/env python3
"""
ইউটিউব শর্টস -> Gemini (ক্যাপশন) -> ফেসবুক পেজ রিলস অটো পোস্টার

Secrets (GitHub Actions থেকে আসে):
  FB_PAGE_ID, FB_PAGE_TOKEN, AI_API_KEY
  YT_COOKIES (ঐচ্ছিক: ইউটিউব GitHub IP ব্লক করলে cookies.txt-এর লেখা এখানে দেবেন)
"""
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests


def _env_int(name, default):
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return max(0, int(raw))
    except ValueError:
        print(f"  ⚠ {name} এর মান সঠিক সংখ্যা নয় ({raw}), ডিফল্ট {default} ব্যবহার করছি।")
        return default


# ------------------------- সেটিংস (এখানে বদলাতে পারবেন) -------------------------
YOUTUBE_CHANNELS = [
    {
        "id": "ekattor_tv",
        "name": "একাত্তর টিভি",
        "url": "https://www.youtube.com/@EkattorTelevision",
    },
    {
        "id": "somoy_bulletin",
        "name": "সময় টিভি বুলেটিন",
        "url": "https://www.youtube.com/@SOMOYTVBulletin",
    },
    {
        "id": "jamuna_tv",
        "name": "যমুনা টিভি",
        "url": "https://www.youtube.com/@jamunatvbd",
    },
    {
        "id": "channel_24",
        "name": "চ্যানেল ২৪",
        "url": "https://www.youtube.com/@channel24digital",
    },
    {
        "id": "independent_tv",
        "name": "ইন্ডিপেন্ডেন্ট টিভি",
        "url": "https://www.youtube.com/@independenttelevision",
    },
    {
        "id": "atn_bangla",
        "name": "এটি এন",
        "url": "https://www.youtube.com/@atnbanglanews",
    },
]

# ক্যাপশনের শেষে "ভিডিও সূত্র: ..." যোগ করতে চাইলে True, না চাইলে False রাখুন
INCLUDE_SOURCE = True

# রিলস-এর দৈর্ঘ্য ও সীমা (ফেসবুক রিলস সাধারণত ৩ থেকে ৯০ সেকেন্ডের মধ্যে রাখা নিরাপদ)
MIN_DURATION_SEC = 3
MAX_DURATION_SEC = 90
MAX_POSTS_PER_RUN = _env_int("MAX_REELS_PER_RUN", 1)
MAX_POSTS_PER_DAY = _env_int("MAX_REELS_PER_DAY", 50)

SKIP_WORDS = []
AVOID_WORDS = {}

DEFAULT_MODEL = "gemini-3.1-flash-lite"
FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite"]
GRAPH_VERSION = "v27.0"
# --------------------------------------------------------------------------------

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
STATE_FILE = Path("posted_reels.json")
FB_STOP_CODES = {10, 102, 190, 200, 368}

CLIENT_STRATEGIES = [
    None,
    ["--extractor-args", "youtube:player_client=tv,web_safari"],
    ["--extractor-args", "youtube:player_client=mweb"],
]

PROMPT = """তুমি একটি বাংলা নিউজ ফেসবুক পেজের রিলস সম্পাদক। নিচের ইউটিউব শর্টস-এর শিরোনাম ও বিবরণ দেখে ফেসবুক রিলসের জন্য আকর্ষণীয় ও তথ্যভিত্তিক ক্যাপশন লেখো।
নিয়ম:
- ১-২টি ছোট, সহজ ও স্বাভাবিক বাংলা বাক্যে লিখবে। শিরোনামের অপ্রয়োজনীয় ইংরেজি হ্যাশট্যাগ বা চ্যানেলের নাম বাদ দিয়ে মূল বিষয়টা সুন্দরভাবে লিখবে।
- শুধু নিচের তথ্যের ওপর ভিত্তি করে লিখবে, নিজে কোনো বানানো তথ্য যোগ করবে না।
- ফেসবুকের কমিউনিটি স্ট্যান্ডার্ড মেনে শান্ত ও শালীন ভাষায় লিখবে। রক্তাক্ত বা বীভৎস বিবরণ, আত্মহত্যা, যৌন সহিংসতা বা ঘৃণামূলক ভাষা লিখবে না।{avoid}
- ভিডিওর বিষয় যদি বীভৎস সহিংসতা, আত্মহত্যা বা যৌন সহিংসতার হয়, তাহলে শুধু SKIP লিখবে।
- শেষে ২-৪টি প্রাসঙ্গিক বাংলা হ্যাশট্যাগ (#) দিতে পারো।
- ক্যাপশন লেখা সম্ভব না হলে শুধু SKIP লিখবে।
শুধু ক্যাপশনটাই আউটপুট দেবে।

শিরোনাম: {title}
বিবরণ: {desc}"""


# ----------------------------------- ইউটিউব -----------------------------------
def ytdlp_base_cmd(cookies_path=None, extra_args=None):
    cmd = ["yt-dlp", "--no-playlist", "--no-warnings", "--remote-components", "ejs:github"]
    for rt in ("deno", "node"):
        if shutil.which(rt):
            cmd += ["--js-runtimes", rt]
    if cookies_path:
        cmd += ["--cookies", str(cookies_path)]
    if extra_args:
        cmd += list(extra_args)
    return cmd


def is_youtube_short(video_id):
    try:
        r = requests.head(
            f"https://www.youtube.com/shorts/{video_id}",
            headers={"User-Agent": UA},
            allow_redirects=False,
            timeout=15,
        )
        return r.status_code == 200
    except Exception:
        return False


def resolve_channel_id(channel_url):
    r = requests.get(
        channel_url,
        headers={"User-Agent": UA},
        cookies={"CONSENT": "YES+cb.20210328-17-p0.en+FX+678"},
        timeout=20,
    )
    r.raise_for_status()
    m = re.search(r'"externalId":"(UC[A-Za-z0-9_-]{20,})"', r.text) or re.search(
        r"youtube\.com/channel/(UC[A-Za-z0-9_-]{20,})", r.text
    )
    return m.group(1) if m else None


def fetch_channel_rss_fallback(channel):
    try:
        cid = resolve_channel_id(channel["url"])
        if not cid:
            print(f"  ✘ [{channel['name']}] Channel ID পাওয়া যায়নি")
            return []
        r = requests.get(
            f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
            headers={"User-Agent": UA},
            timeout=25,
        )
        r.raise_for_status()
        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "yt": "http://www.youtube.com/xml/schemas/2015",
        }
        root = ET.fromstring(r.text)
        items = []
        for entry in root.findall("atom:entry", ns):
            vid = entry.findtext("yt:videoId", default="", namespaces=ns).strip()
            title = entry.findtext("atom:title", default="", namespaces=ns).strip()
            if vid and is_youtube_short(vid):
                items.append({
                    "video_id": vid,
                    "url": f"https://www.youtube.com/shorts/{vid}",
                    "title": title,
                    "channel": channel,
                })
        print(f"  [{channel['name']}] RSS থেকে {len(items)}টি শর্টস পাওয়া গেছে")
        return items
    except Exception as e:
        print(f"  ✘ [{channel['name']}] RSS ব্যর্থ: {e}")
        return []


def fetch_channel_shorts(channel, cookies_path=None):
    shorts_url = channel["url"].rstrip("/") + "/shorts"
    cmd = ytdlp_base_cmd(cookies_path, ["--flat-playlist", "--playlist-end", "10", "--dump-single-json"]) + [shorts_url]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            items = []
            for e in data.get("entries") or []:
                vid = e.get("id")
                if vid:
                    items.append({
                        "video_id": vid,
                        "url": f"https://www.youtube.com/shorts/{vid}",
                        "title": (e.get("title") or "").strip(),
                        "channel": channel,
                    })
            print(f"  [{channel['name']}] Shorts ট্যাব থেকে {len(items)}টি পাওয়া গেছে")
            return items
        err = (proc.stderr or proc.stdout).strip().splitlines()[-1:] or ["Error"]
        print(f"  ⚠ [{channel['name']}] Shorts ট্যাব পড়া যায়নি ({err[0]}), RSS চেষ্টা করছি...")
    except Exception as e:
        print(f"  ⚠ [{channel['name']}] yt-dlp ব্যর্থ ({e}), RSS চেষ্টা করছি...")

    return fetch_channel_rss_fallback(channel)


def interleave(lists):
    result, seen = [], set()
    for group in itertools.zip_longest(*lists):
        for item in group:
            if item and item["video_id"] not in seen:
                seen.add(item["video_id"])
                result.append(item)
    return result


def get_video_info(video_id, cookies_path=None):
    """ডাউনলোডের আগেই ভিডিওর মেটাডাটা আনে (একাধিক ক্লায়েন্ট ফলব্যাকসহ)।"""
    url = f"https://www.youtube.com/shorts/{video_id}"
    last_err = "Unknown error"
    for strategy in CLIENT_STRATEGIES:
        cmd = ytdlp_base_cmd(cookies_path, ["--skip-download", "--dump-single-json"] + (strategy or [])) + [url]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode == 0 and proc.stdout.strip():
            return json.loads(proc.stdout), strategy
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        last_err = lines[-1] if lines else "Unknown error"
    raise RuntimeError(f"yt-dlp মেটাডাটা এরর: {last_err}")


def download_video(video_id, out_dir, cookies_path=None, extra_args=None):
    """ফেসবুক রিলসের জন্য MP4 (H.264 + AAC) ফরম্যাটে ডাউনলোড করে।"""
    url = f"https://www.youtube.com/shorts/{video_id}"
    out_tmpl = str(Path(out_dir) / f"{video_id}.%(ext)s")
    args = [
        "-S", "vcodec:h264,acodec:aac,ext:mp4",
        "-f", "bv*[vcodec^=avc1]+ba[acodec^=mp4a]/b[ext=mp4]/bv*+ba/b",
        "--merge-output-format", "mp4",
        "-o", out_tmpl,
    ] + (extra_args or [])
    cmd = ytdlp_base_cmd(cookies_path, args) + [url]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        lines = (proc.stderr or proc.stdout).strip().splitlines()
        err = lines[-1] if lines else "Download failed"
        raise RuntimeError(f"ডাউনলোড ব্যর্থ: {err}")

    mp4_path = Path(out_dir) / f"{video_id}.mp4"
    if not mp4_path.exists():
        files = list(Path(out_dir).glob(f"{video_id}.*"))
        if not files:
            raise RuntimeError("ডাউনলোডের পর ভিডিও ফাইল পাওয়া যায়নি")
        mp4_path = files[0]
    return mp4_path


# ------------------------------------- Gemini -------------------------------------
class GeminiLimit(Exception):
    pass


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
    raise GeminiLimit("কোনো Gemini মডেল এখন সাড়া দিচ্ছে না")


def contains_skip_word(text):
    return next((w for w in SKIP_WORDS if w and w in text), None)


def make_caption(title, desc, api_key):
    avoid = ""
    if AVOID_WORDS:
        avoid = "\n- এই শব্দগুলো ব্যবহার করবে না, বিকল্প ভাষায় বলবে: " + ", ".join(AVOID_WORDS)
    text = gemini(PROMPT.format(title=title, desc=desc, avoid=avoid), api_key)
    if not text or text.upper().startswith("SKIP") or len(text) < 10 or len(text) > 1500:
        return None
    for word, replacement in AVOID_WORDS.items():
        text = text.replace(word, replacement)
    return text.strip()


# ----------------------------------- Facebook Reels -----------------------------------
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


def check_token_matches_page(page_id, token):
    code, me = graph_get("me", fields="id,name", access_token=token)
    if code != 200:
        sys.exit(f"✘ টোকেন কাজ করছে না: {(me.get('error') or {}).get('message')}")
    if str(me.get("id")) != str(page_id):
        sys.exit(f"✘ টোকেনটি এই পেজের নয়। মালিক: {me.get('name')} ({me.get('id')})")
    print(f"✔ টোকেন ঠিক আছে, পেজ: {me.get('name')}")


def _check_fb_error(resp):
    try:
        err = resp.json().get("error", {})
    except ValueError:
        err = {}
    code = err.get("code")
    msg = err.get("message") or resp.text[:300]
    print(f"  ✘ ফেসবুক এরর ({resp.status_code}): {code} {msg}")
    if code in FB_STOP_CODES:
        sys.exit("টোকেন বা পারমিশনে সমস্যা, থামছি।")


def post_reel_to_facebook(video_path, description, page_id, token):
    """ফেসবুক পেজে ৩ ধাপে Reels আপলোড ও পাবলিশ করে।"""
    base = f"https://graph.facebook.com/{GRAPH_VERSION}/{page_id}/video_reels"

    # ধাপ ১: আপলোড সেশন শুরু
    r1 = requests.post(base, data={"upload_phase": "start", "access_token": token}, timeout=30)
    if not r1.ok:
        _check_fb_error(r1)
        return False
    start_data = r1.json()
    video_id = start_data.get("video_id")
    upload_url = start_data.get("upload_url")
    if not (video_id and upload_url):
        print("  ✘ ফেসবুক upload_url দেয়নি:", start_data)
        return False

    # ধাপ ২: ভিডিও ফাইল আপলোড
    file_size = video_path.stat().st_size
    print(f"  আপলোড হচ্ছে ({file_size / (1024 * 1024):.2f} MB)...")
    with open(video_path, "rb") as f:
        r2 = requests.post(
            upload_url,
            headers={
                "Authorization": f"OAuth {token}",
                "offset": "0",
                "file_size": str(file_size),
            },
            data=f,
            timeout=300,
        )
    try:
        r2_data = r2.json()
    except ValueError:
        r2_data = {}
    if not r2.ok or not r2_data.get("success"):
        print("  ✘ ভিডিও ফাইল আপলোড ব্যর্থ:", r2.status_code, r2.text[:300])
        return False

    # ধাপ ৩: পাবলিশ
    r3 = requests.post(
        base,
        data={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": description,
            "access_token": token,
        },
        timeout=60,
    )
    if not r3.ok:
        _check_fb_error(r3)
        return False
    print(f"  ✔ রিলস পাবলিশ হয়েছে! Video ID: {video_id}")
    return True


# -------------------------------------- স্টেট --------------------------------------
def parse_iso_utc(ts):
    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8")), False
    return {"seen": [], "posts": [], "seeded": []}, True


def save_state(state):
    state["seen"] = state["seen"][-2000:]
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    valid_posts = []
    for p in state.get("posts", []):
        try:
            if parse_iso_utc(p["time"]) > cutoff:
                valid_posts.append(p)
        except Exception:
            continue
    state["posts"] = valid_posts
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


# --------------------------------------- মেইন ---------------------------------------
def main():
    dry = os.getenv("DRY_RUN") == "1"
    api_key = os.getenv("AI_API_KEY")
    page_id = os.getenv("FB_PAGE_ID")
    token = os.getenv("FB_PAGE_TOKEN")
    yt_cookies_raw = os.getenv("YT_COOKIES", "").strip()

    if not api_key:
        sys.exit("AI_API_KEY secret পাওয়া যায়নি।")
    if not dry and not (page_id and token):
        sys.exit("FB_PAGE_ID বা FB_PAGE_TOKEN secret পাওয়া যায়নি।")
    if not dry:
        token = resolve_page_token(page_id, token)
        check_token_matches_page(page_id, token)

    state, first_run = load_state()
    seen = set(state.get("seen", []))
    seeded = set(state.get("seeded", []))
    now = datetime.now(timezone.utc)

    new_channels = [] if first_run else [c["id"] for c in YOUTUBE_CHANNELS if c["id"] not in seeded]

    posted = 0
    with tempfile.TemporaryDirectory() as tmp_dir:
        cookies_path = None
        if yt_cookies_raw:
            cookies_path = Path(tmp_dir) / "cookies.txt"
            cookies_path.write_text(yt_cookies_raw.replace("\r\n", "\n") + "\n", encoding="utf-8")

        per_channel = [fetch_channel_shorts(ch, cookies_path) for ch in YOUTUBE_CHANNELS]
        candidates = [item for item in interleave(per_channel) if item["video_id"] not in seen]
        postable = [item for item in candidates if item["channel"]["id"] not in new_channels]
        print(f"\nনতুন শর্টস: {len(candidates)}, পোস্টযোগ্য: {len(postable)}, ড্রাই রান: {dry}")

        if first_run and not candidates:
            print("কোনো শর্টস পাওয়া যায়নি, স্টেট তৈরি করছি না।")
            return

        recent = []
        for p in state.get("posts", []):
            try:
                if parse_iso_utc(p["time"]) > now - timedelta(hours=24):
                    recent.append(p)
            except Exception:
                continue

        quota = max(0, MAX_POSTS_PER_DAY - len(recent))
        limit = min(1 if first_run else MAX_POSTS_PER_RUN, quota)
        print(
            f"গত ২৪ ঘণ্টায় পোস্ট: {len(recent)}/{MAX_POSTS_PER_DAY}, "
            f"বাকি কোটা: {quota}, প্রতি রানে সর্বোচ্চ: {MAX_POSTS_PER_RUN}, এই রানে লিমিট: {limit}"
        )

        if first_run:
            print("প্রথম রান: সবচেয়ে ওপরের ১টি শর্ট রিলস হিসেবে পোস্ট হবে, বাকিগুলো seen হিসেবে সেভ হবে।")

        if limit == 0:
            print("দৈনিক কোটা বা প্রতি রানের লিমিট ০ হওয়ায় এই রানে পোস্ট করা হচ্ছে না। (নতুন ভিডিওগুলো পরের রানের জন্য রাখা হলো)")
            return

        handled = set()
        fail_streak = 0
        for item in postable:
            if posted >= limit:
                break
            vid = item["video_id"]
            ch = item["channel"]
            print(f"\n→ [{ch['name']}] {item['url']} | {item['title']}")

            if contains_skip_word(item["title"]):
                print("  নিষিদ্ধ শব্দ পাওয়া গেছে, বাদ")
                handled.add(vid)
                continue

            try:
                info, used_strategy = get_video_info(vid, cookies_path)
                fail_streak = 0
            except Exception as e:
                print("  ✘ মেটাডাটা পাওয়া যায়নি:", e)
                fail_streak += 1
                if fail_streak >= 3:
                    print("  পরপর ৩টি ব্যর্থ, এই রানে আর চেষ্টা করছি না।")
                    break
                continue

            handled.add(vid)

            if info.get("is_live"):
                print("  লাইভ স্ট্রিম, বাদ")
                continue

            duration = info.get("duration") or 0
            width = info.get("width") or 0
            height = info.get("height") or 0
            if not (MIN_DURATION_SEC <= duration <= MAX_DURATION_SEC):
                print(f"  দৈর্ঘ্য {duration}s (সীমা {MIN_DURATION_SEC}-{MAX_DURATION_SEC}s), বাদ")
                continue
            if width and height and width > height:
                print(f"  ভিডিওটি ল্যান্ডস্কেপ ({width}x{height}), বাদ")
                continue

            full_title = (info.get("title") or item["title"]).strip()
            full_desc = (info.get("description") or "")[:1000].strip()

            if contains_skip_word(f"{full_title} {full_desc}"):
                print("  নিষিদ্ধ শব্দ পাওয়া গেছে, বাদ")
                continue

            try:
                caption = make_caption(full_title, full_desc, api_key)
            except GeminiLimit as e:
                print("  Gemini:", e)
                break
            except Exception as e:
                print("  Gemini এরর:", e)
                continue

            if not caption:
                print("  ক্যাপশন SKIP হয়েছে, বাদ")
                continue

            if contains_skip_word(caption):
                print("  ক্যাপশনে নিষিদ্ধ শব্দ এসেছে, বাদ")
                continue

            final_caption = f"{caption}\n\nভিডিও সূত্র: {ch['name']}" if (INCLUDE_SOURCE and ch["name"]) else caption
            print("  ক্যাপশন:\n" + "\n".join("    " + l for l in final_caption.splitlines()))

            try:
                mp4_path = download_video(vid, tmp_dir, cookies_path, used_strategy)
            except Exception as e:
                print("  ✘ ডাউনলোড এরর:", e)
                handled.discard(vid)
                continue

            if dry:
                print(f"  ✔ [DRY RUN] সফল, ফাইল: {mp4_path.name}")
                posted += 1
                continue

            try:
                if post_reel_to_facebook(mp4_path, final_caption, page_id, token):
                    posted += 1
                    state["posts"].append({"video_id": vid, "time": datetime.now(timezone.utc).isoformat()})
                    state["seen"].append(vid)
                    save_state(state)
                    time.sleep(5)
                else:
                    handled.discard(vid)
            except Exception as e:
                print("  ✘ আপলোড এরর:", e)
                handled.discard(vid)
                continue

        if not dry and (posted > 0 or not fail_streak):
            keep_for_next = set() if first_run else {i["video_id"] for i in postable} - handled
            for item in candidates:
                vid = item["video_id"]
                if vid not in keep_for_next and vid not in state["seen"]:
                    state["seen"].append(vid)
            state["seeded"] = sorted({c["id"] for c in YOUTUBE_CHANNELS} if first_run else seeded | set(new_channels))
            save_state(state)

    print(f"\nশেষ। এই রানে রিলস পোস্ট: {posted}")


if __name__ == "__main__":
    main()
