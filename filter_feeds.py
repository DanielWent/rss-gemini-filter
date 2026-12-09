import sys
print("[BOOT] Starting script execution...", flush=True)

import os
import re
import json
import time
import math
import socket
import hashlib
import html as html_lib
import urllib.request
import urllib.parse
from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

from dateutil import parser as date_parser
import feedparser
from feedgen.feed import FeedGenerator
from bs4 import BeautifulSoup
from google import genai
from google.genai import types
from pydantic import BaseModel

print("[BOOT] All modules imported successfully.", flush=True)

socket.setdefaulttimeout(30)

# =========================================================================
# SYSTEM CONFIGURATION
# =========================================================================
CRITERIA_DIR = "criteria"
BROAD_CRITERIA_FILE = os.path.join(CRITERIA_DIR, "bbc_interests_broad.txt")
ARCHIVE_FILE = "archive.json"
PROXY_DB_FILE = "proxy_db.json"
KEY_USAGE_FILE = "key_usage.json"
PENDING_QUEUE_FILE = "pending_queue.json"
OUTPUT_DIR = "public"
BATCH_SIZE = 8
PENDING_MIN_BATCH = 5
PENDING_MAX_WAIT_SECONDS = 3 * 3600  # 3 Hours Maximum Buffer Wait
MAX_PROMPT_CONTENT_CHARS = 4000
MAX_DEDUP_ARTICLES = 30
ARCHIVE_TTL_SECONDS = 60 * 86400  # 60 Days Rolling Retention

# Replace "gemini-4-hydrogen" below with the exact model ID string from your working scripts if different
HYDROGEN_MODEL_ID = "gemini-4-hydrogen"

# Rate Limiting & Quota Management Models
STAGE1_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite"
]

STAGE2_MODELS = [
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    HYDROGEN_MODEL_ID,
    "gemini-2.5-flash"
]

HIGH_REASONING_MODELS = [
    HYDROGEN_MODEL_ID,
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-2.5-flash"
]

MODEL_LIMITS = {
    HYDROGEN_MODEL_ID: {"rpm": 10, "tpm": 240000},
    "gemini-3.8-flash": {"rpm": 14, "tpm": 240000},
    "gemini-3.7-flash": {"rpm": 14, "tpm": 240000},
    "gemini-3.6-flash": {"rpm": 14, "tpm": 240000},
    "gemini-3.5-flash-lite": {"rpm": 14, "tpm": 240000},
    "gemini-3.1-flash-lite": {"rpm": 14, "tpm": 240000},
    "gemini-2.5-flash-lite": {"rpm": 14, "tpm": 240000},
    "gemini-3.5-flash": {"rpm": 14, "tpm": 240000},
    "gemini-2.5-flash": {"rpm": 14, "tpm": 240000}
}

# Pre-filter regex for RunABC Scotland so out-of-area Scottish races use 0 API calls
RUNABC_LOCAL_PATTERN = re.compile(
    r"\b("
    r"argyll|bute|dunbartonshire|renfrewshire|falkirk|glasgow|inverclyde|ayrshire|lanarkshire|stirling|stirlingshire|"
    r"aberfoyle|airdrie|alexandria|balfron|balloch|balmaha|banknock|bannockburn|barrhead|beith|bellshill|bishopbriggs|"
    r"bishopton|blanefield|blantyre|bonhill|bonnybridge|bothwell|bowling|bridge of weir|buchlyvie|busby|cambuslang|"
    r"cardross|chryston|clarkston|clydebank|coatbridge|croftamie|cumbernauld|denny|drymen|dumbarton|duntocher|"
    r"eaglesham|east kilbride|elderslie|erskine|faifley|fintry|garelochhead|gargunnock|giffnock|gourock|greenock|"
    r"haggs|hamilton|hardgate|helensburgh|houston|inchinnan|inverkip|jamestown|johnstone|kilbarchan|kilbirnie|"
    r"killearn|kilmacolm|kilsyth|kippen|kirkintilloch|langbank|larbert|lennoxtown|lenzie|linwood|lochwinnoch|luss|"
    r"milngavie|milton of campsie|moodiesburn|motherwell|neilston|newton mearns|old kilpatrick|paisley|port glasgow|"
    r"renfrew|renton|rhu|rutherglen|shandon|stepps|stenhousemuir|strathaven|strathblane|tarbet|thornliebank|torrance|"
    r"twechar|uddingston|uplawmoor|viewpark|wishaw|bearsden|westerton|anniesland|mugdock|pollok|kelvingrove|strathclyde park"
    r")\b",
    re.IGNORECASE
)

# =========================================================================
# PROMPT TEMPLATES
# =========================================================================
BROAD_PROMPT_TEMPLATE = """You are a first-pass content filter. Review the following articles against the user's broad interests.

USER'S BROAD INTERESTS:
{broad_interests_text}

INSTRUCTIONS FOR STAGE 1 EVALUATION:
1. Determine if each article has genuine relevance to at least one of the listed broad interests, OR represents a substantive overlap between them (for example: AI integrations for fitness/wearable apps like Strava or Garmin, AI integrations for smart home automation like Home Assistant or Google Home, or substantive updates to apps in those domains).
2. Reject articles that are clearly outside scope (such as wildlife/animal behaviour conflicts, celebrity gossip, general politics, or generic health/diet advice). If genuinely borderline within an included topic, allow it through to Stage 2.
3. Write your brief justification FIRST in `reason`, then set `matches_broad_interest` (true/false).

Return exactly {batch_len} evaluations in the exact order of the articles provided.
"""

STRICT_PROMPT_TEMPLATE = """You are an expert content curator. Review the following articles against the user's criteria.

USER CRITERIA:
{interests_text}

INSTRUCTIONS FOR EVIDENCE-FIRST EVALUATION (STRICT MODE):
Evaluate each article independently by completing the fields in this exact order:

1. exclusion_reason & triggers_exclusion:
   Be strictly objective. Check whether the article triggers ANY "REJECT" rule (within a specific category OR within MACRO-EXCLUSIONS). Write your reasoning FIRST in `exclusion_reason` (quoting the exact REJECT rule matched, or "None"), then set `triggers_exclusion` (true/false).

2. match_reason & primary_subject_match:
   Check whether the CORE SUBJECT of the article satisfies at least ONE explicit "INCLUDE" rule.
- CROSS-INTEREST OVERLAPS: Explicitly value articles that bridge multiple user interests—such as third-party AI apps/tools connecting LLMs to Strava, Garmin, or biometric data, smart home AI integrations (Home Assistant, Google Home, Matter), or substantive functional updates to apps in those ecosystems.
- DEPTH & FEATURES: In-depth feature articles, historical/scientific explainers, and technical deep dives within an included domain qualify even if they do not announce a brand-new study or product launch.
   Write your reasoning FIRST in `match_reason` (quoting the exact INCLUDE category and rule matched, or "None"), then set `primary_subject_match` (true/false).

3. substance_score (1 to 10) & substance_reason:
   Rate the editorial, technical, practical, or official policy substance of the article from 1 to 10:
- 1-3: Clickbait, trivial novelty/gamified apps, affiliate deals, quizzes, podcast promos, listicles, routine local crime/roadworks, or anecdotal human-interest warnings lacking technical, practical, or official policy depth.
- 4-5: Brief news blurb, minor routine update, or surface-level local/product summary.
- 6-7: Solid news report with concrete technical/policy details, a well-researched historical/scientific feature, or a direct disruption/amenity in the user's immediate home neighbourhood.
- 8-10: In-depth technical breakdown, comprehensive feature/deep dive, major model/hardware development, official legislative/regulatory action, or major city/council policy & infrastructure shift.

Return exactly {batch_len} evaluations in the exact order of the articles provided.
"""

LENIENT_PROMPT_TEMPLATE = """You are an expert content curator. Review the following articles from a mainstream news feed against the user's criteria.

USER CRITERIA:
{interests_text}

INSTRUCTIONS FOR EVIDENCE-FIRST EVALUATION (MAINSTREAM NEWS MODE):
Mainstream outlets often report on scientific, environmental, technological, and sporting events through general public-interest framing. Evaluate the underlying concrete event or policy action, NOT sensational headlines or anecdotal human-interest warnings.

Complete the fields for each article in this exact order:

1. exclusion_reason & triggers_exclusion:
   Be strictly objective. Check whether the article triggers ANY "REJECT" rule (within a specific category OR within MACRO-EXCLUSIONS). Write your reasoning FIRST in `exclusion_reason` (quoting the exact REJECT rule matched, or "None"), then set `triggers_exclusion` (true/false).

2. match_reason & primary_subject_match:
   Check whether the underlying event or core subject satisfies at least ONE explicit "INCLUDE" rule, including cross-interest overlaps (e.g., AI integrations for smart home automation or fitness/wearable apps) and substantive features in included topics. Write your reasoning FIRST in `match_reason` (quoting the exact INCLUDE category and rule matched, or "None"), then set `primary_subject_match` (true/false).

3. substance_score (1 to 10) & substance_reason:
   Rate the editorial, technical, or official policy substance of the article from 1 to 10:
- 1-3: Anecdotal fearmongering, individual warnings/opinions without official action, clickbait, listicles, or trivial consumer fluff.
- 4-5: Thin news summary or routine coverage with minimal technical or policy detail.
- 6-7: Substantive report on a confirmed event, scientific finding, official warning, or major feature.
- 8-10: Major official policy/legislative decision, significant model/technological breakthrough, major scientific/archaeological discovery, or high-impact regional event.

Return exactly {batch_len} evaluations in the exact order of the articles provided.
"""

# =========================================================================
# UNIFIED OUTPUT FEEDS & CONFIGURATION REGISTRY
# =========================================================================
OUTPUT_FEEDS = {
    "bbc_news_ai_filtered": {
        "title": "BBC News",
        "link": "https://www.bbc.co.uk/news",
        "description": "AI Filtered BBC News.",
        "image_url": "https://news.bbcimg.co.uk/nol/shared/img/bbc_news_120x60.gif",
        "icon_url": "https://www.bbc.co.uk/favicon.ico",
        "output_file": "BBC_News_AI_Filtered.xml"
    },
    "google_blog_ai_filtered": {
        "title": "The Keyword | Google",
        "link": "https://blog.google",
        "description": "AI Filtered Google Blog Updates.",
        "image_url": "https://blog.google/static/blogv2/images/google-logo.png",
        "icon_url": "https://blog.google/favicon.ico",
        "output_file": "Google_Blog_AI_Filtered.xml"
    },
    "google_blog_sports_filtered": {
        "title": "The Keyword | Google Sports & Health",
        "link": "https://blog.google",
        "description": "AI Filtered Google Blog Sports, Wearables & Health Metrics.",
        "image_url": "https://blog.google/static/blogv2/images/google-logo.png",
        "icon_url": "https://blog.google/favicon.ico",
        "output_file": "Google_Blog_Sports_Filtered.xml"
    },
    "dcrainmaker_ai_filtered": {
        "title": "DC Rainmaker",
        "link": "https://www.dcrainmaker.com",
        "description": "AI Filtered DC Rainmaker Sports Tech & Wearable Updates.",
        "icon_url": "https://www.dcrainmaker.com/favicon.ico",
        "output_file": "DCRainmaker_AI_Filtered.xml"
    },
    "the5krunner_ai_filtered": {
        "title": "the5krunner",
        "link": "https://the5krunner.com",
        "description": "AI Filtered The 5k Runner Sports Tech Updates.",
        "icon_url": "https://the5krunner.com/favicon.ico",
        "output_file": "The5KRunner_AI_Filtered.xml"
    },
    "grassroots_running_ai_filtered": {
        "title": "Grassroots & Niche Running",
        "link": "https://lincoln149.alwaysdata.net/freshrss/",
        "description": "AI Filtered Niche, Grassroots, Ultra, and Non-Mainstream Distance Running News.",
        "icon_url": "https://lincoln149.alwaysdata.net/favicon.ico",
        "output_file": "Grassroots_Running_AI_Filtered.xml"
    },
    "glasgow_times_ai_filtered": {
        "title": "Glasgow Times",
        "link": "https://www.glasgowtimes.co.uk",
        "description": "AI Filtered Glasgow Times Local News, Running, Education, and Science.",
        "icon_url": "https://www.glasgowtimes.co.uk/favicon.ico",
        "output_file": "Glasgow_Times_AI_Filtered.xml"
    },
    "glasgow_live_ai_filtered": {
        "title": "Glasgow Live",
        "link": "https://www.glasgowlive.co.uk",
        "description": "AI Filtered Glasgow Live Local News, Running, Education, and Science.",
        "icon_url": "https://www.glasgowlive.co.uk/favicon.ico",
        "output_file": "Glasgow_Live_AI_Filtered.xml"
    },
    "glasgow_world_ai_filtered": {
        "title": "Glasgow World",
        "link": "https://www.glasgowworld.com",
        "description": "AI Filtered Glasgow World Local News, Running, Education, and Science.",
        "icon_url": "https://www.glasgowworld.com/favicon.ico",
        "output_file": "Glasgow_World_AI_Filtered.xml"
    },
    "runabc_scotland_ai_filtered": {
        "title": "runABC Scotland News",
        "link": "https://runabc.co.uk",
        "description": "AI Filtered RunABC Scotland Local Events & Regional Athletics News.",
        "icon_url": "https://runabc.co.uk/favicon.ico",
        "output_file": "RunABC_Scotland_AI_Filtered.xml"
    }
}

PIPELINES = [
    {
        "name": "Lenient Mainstream Queue",
        "archive_key": "lenient",
        "target_feed_id": "bbc_news_ai_filtered",
        "urls": ["https://feeds.bbci.co.uk/news/rss.xml"],
        "criteria_file": os.path.join(CRITERIA_DIR, "bbc_interests_lenient.txt"),
        "template": LENIENT_PROMPT_TEMPLATE,
        "requires_stage1": True,
        "min_score": 7,
        "lookback_days": 1,
        "stage2_models": HIGH_REASONING_MODELS
    },
    {
        "name": "Strict Private Feed Queue",
        "archive_key": "strict",
        "target_feed_id": "bbc_news_ai_filtered",
        "urls": ["https://lincoln149.alwaysdata.net/freshrss/api/query.php?user=lincoln149&t=3yPwwxjIWkQrUzb9j75NA3&f=rss"],
        "criteria_file": os.path.join(CRITERIA_DIR, "bbc_interests_strict.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 6,
        "lookback_days": 1,
        "stage2_models": HIGH_REASONING_MODELS
    },
    {
        "name": "Grassroots Running Queue",
        "archive_key": "grassroots_running",
        "target_feed_id": "grassroots_running_ai_filtered",
        "urls": ["https://lincoln149.alwaysdata.net/freshrss/api/query.php?user=lincoln149&t=6TrLU045QITQgoovjyIbJW&f=rss"],
        "criteria_file": os.path.join(CRITERIA_DIR, "therunningweek.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 5,
        "lookback_days": 1,
        "stage2_models": STAGE1_MODELS
    },
    {
        "name": "Glasgow Times Queue",
        "archive_key": "glasgow_times",
        "target_feed_id": "glasgow_times_ai_filtered",
        "urls": [
            "https://www.glasgowtimes.co.uk/news/rss/",
            "https://www.glasgowtimes.co.uk/news/council/rss/",
            "https://www.glasgowtimes.co.uk/news/planning-development/rss/",
            "https://www.glasgowtimes.co.uk/news/schools-education/rss/",
            "https://www.glasgowtimes.co.uk/news/councils-politics/rss/",
            "https://www.glasgowtimes.co.uk/news/traffic-and-travel/rss/",
            "https://www.glasgowtimes.co.uk/news/glasgow-crime/rss/",
            "https://www.glasgowtimes.co.uk/your-area/rss/"
        ],
        "criteria_file": os.path.join(CRITERIA_DIR, "local_news.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 6,
        "batch_size": 6,
        "lookback_days": 1,
        "stage2_models": STAGE1_MODELS
    },
    {
        "name": "Glasgow Live Queue",
        "archive_key": "glasgow_live",
        "target_feed_id": "glasgow_live_ai_filtered",
        "urls": [
            "https://www.glasgowlive.co.uk/news/?service=rss"
        ],
        "criteria_file": os.path.join(CRITERIA_DIR, "local_news.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 7,
        "batch_size": 6,
        "lookback_days": 1,
        "stage2_models": STAGE1_MODELS
    },
    {
        "name": "Glasgow World Queue",
        "archive_key": "glasgow_world",
        "target_feed_id": "glasgow_world_ai_filtered",
        "urls": [
            "https://www.glasgowworld.com/rss"
        ],
        "criteria_file": os.path.join(CRITERIA_DIR, "local_news.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 7,
        "batch_size": 6,
        "lookback_days": 1,
        "stage2_models": STAGE1_MODELS
    },
    {
        "name": "RunABC Scotland Queue",
        "archive_key": "runabc_scotland",
        "target_feed_id": "runabc_scotland_ai_filtered",
        "urls": ["https://runabc.co.uk/feeds/scotland-news"],
        "criteria_file": os.path.join(CRITERIA_DIR, "runabc_scotland.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "prefilter_regex": RUNABC_LOCAL_PATTERN,
        "min_score": 5,
        "lookback_days": 1,
        "stage2_models": STAGE1_MODELS
    },
    {
        "name": "Google Blog Primary Queue",
        "archive_key": "google",
        "target_feed_id": "google_blog_ai_filtered",
        "urls": [
            "https://blog.google/products-and-platforms/products/google-health/rss/",
            "https://blog.google/innovation-and-ai/models-and-research/gemini-models/rss/",
            "https://blog.google/innovation-and-ai/products/gemini-app/rss/",
            "https://blog.google/products-and-platforms/platforms/android/rss/",
            "https://blog.google/products-and-platforms/devices/pixel/rss/",
            "https://blog.google/products-and-platforms/devices/google-nest/rss/"
        ],
        "criteria_file": os.path.join(CRITERIA_DIR, "google_blog.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 6,
        "lookback_days": 1,
        "stage2_models": STAGE2_MODELS
    },
    {
        "name": "Google Blog Sports Queue",
        "archive_key": "google_sports",
        "target_feed_id": "google_blog_sports_filtered",
        "urls": ["https://danielwent.github.io/rss-gemini-filter/Google_Blog_AI_Filtered.xml"],
        "criteria_file": os.path.join(CRITERIA_DIR, "sports_tech.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 5,
        "lookback_days": 1,
        "stage2_models": STAGE1_MODELS
    },
    {
        "name": "DC Rainmaker Queue",
        "archive_key": "dcrainmaker",
        "target_feed_id": "dcrainmaker_ai_filtered",
        "urls": ["https://www.dcrainmaker.com/feed"],
        "criteria_file": os.path.join(CRITERIA_DIR, "sports_tech.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 6,
        "lookback_days": 7,
        "stage2_models": STAGE2_MODELS
    },
    {
        "name": "The 5k Runner Queue",
        "archive_key": "the5krunner",
        "target_feed_id": "the5krunner_ai_filtered",
        "urls": ["https://the5krunner.com/feed/"],
        "criteria_file": os.path.join(CRITERIA_DIR, "sports_tech.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 7,
        "lookback_days": 7,
        "stage2_models": STAGE2_MODELS
    }
]

# --- SCHEMA DEFINITIONS ---

class BroadArticleEvaluation(BaseModel):
    reason: str
    matches_broad_interest: bool

class BroadBatchEvaluation(BaseModel):
    results: list[BroadArticleEvaluation]

class ArticleEvaluation(BaseModel):
    exclusion_reason: str
    triggers_exclusion: bool
    match_reason: str
    primary_subject_match: bool
    substance_score: int
    substance_reason: str

class BatchEvaluation(BaseModel):
    results: list[ArticleEvaluation]

class DeduplicationResult(BaseModel):
    unique_ids: list[str]

# =========================================================================
# UTILITIES & PERSISTENCE
# =========================================================================

key_states = {}
api_keys_list = []
persistent_key_usage = {}
scraped_url_cache = {}

def get_key_fingerprint(key: str) -> str:
    """Returns a deterministic 16-character SHA-256 hash to prevent raw secrets from persisting to git."""
    return hashlib.sha256(key.strip().encode("utf-8")).hexdigest()[:16]

def get_pacific_date() -> str:
    """Returns the current date formatted as YYYY-MM-DD in America/Los_Angeles."""
    if ZoneInfo is not None:
        try:
            return datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")
        except Exception:
            pass
    return datetime.now(timezone(timedelta(hours=-7))).strftime("%Y-%m-%d")

def load_json(filepath, default):
    if os.path.exists(filepath):
        with open(filepath, 'r', encoding='utf-8') as f:
            return json.load(f)
    return default

def save_json(filepath, data):
    with open(filepath, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)

def load_text(filepath):
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Missing required criteria file: {filepath}")
    with open(filepath, 'r', encoding='utf-8') as f:
        return f.read()

def clean_article_url(url: str) -> str:
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    query_params = urllib.parse.parse_qsl(parsed.query)
    filtered = [
        (k, v) for k, v in query_params
        if not k.lower().startswith("utm_") and k.lower() not in {"fbclid", "gclid", "ref", "mc_cid", "mc_eid"}
    ]
    clean_query = urllib.parse.urlencode(filtered)
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path, parsed.params, clean_query, ''))

def format_article_for_prompt(idx: int, art: dict, max_chars: int = MAX_PROMPT_CONTENT_CHARS) -> str:
    """Formats an article block with source domain metadata and bounded body length."""
    link = art.get('clean_link') or art.get('link', '')
    domain = "Unknown"
    if link:
        try:
            netloc = urllib.parse.urlparse(link).netloc.lower()
            if netloc.startswith("www."):
                netloc = netloc[4:]
            if netloc:
                domain = netloc
        except Exception:
            pass

    content = art.get('cached_full_text') or art.get('summary', '')
    if len(content) > max_chars:
        content = content[:max_chars] + "\n...[truncated]..."

    return (
        f"--- Article {idx+1} ---\n"
        f"Source: {domain}\n"
        f"Title: {art.get('title')}\n"
        f"Published: {art.get('published', 'Unknown')}\n"
        f"Content: {content}\n\n"
    )

def load_and_migrate_archive(filepath):
    raw = load_json(filepath, {})
    migrated = {}
    now_ts = time.time()

    if isinstance(raw, list):
        migrated["default"] = {k: now_ts for k in raw}
    elif isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(v, list):
                migrated[k] = {item: now_ts for item in v}
            elif isinstance(v, dict):
                migrated[k] = v
            else:
                migrated[k] = {}
    return migrated

def save_and_prune_archive(filepath, archive_data):
    cutoff_ts = time.time() - ARCHIVE_TTL_SECONDS
    pruned = {}
    for feed_key, items in archive_data.items():
        pruned[feed_key] = {
            item_id: ts for item_id, ts in items.items() if ts > cutoff_ts
        }
    save_json(filepath, pruned)

def save_pending_queues(filepath, pending_queues):
    """Persists buffered articles to disk without bloating git with scraped full-page bodies."""
    cleaned = {}
    cutoff_ts = time.time() - ARCHIVE_TTL_SECONDS
    for key, items in pending_queues.items():
        cleaned_items = []
        for art in items:
            if art.get("first_seen_ts", time.time()) <= cutoff_ts:
                continue
            item_copy = {k: v for k, v in art.items() if k != "cached_full_text"}
            cleaned_items.append(item_copy)
        cleaned[key] = cleaned_items
    save_json(filepath, cleaned)

def select_pending_batch(queue, batch_size, min_batch, max_wait_seconds, now_ts):
    """
    Splits a pipeline's pending queue (oldest first) into:
      - to_process: articles ready to send to Gemini now
      - deferred: fresh tail articles held for a future run

    Flushes whenever remaining count >= min(min_batch, batch_size)
    OR the oldest remaining article has waited >= max_wait_seconds.
    """
    if not queue:
        return [], []

    sorted_queue = sorted(queue, key=lambda x: x.get("first_seen_ts", now_ts))
    effective_min = min(min_batch, batch_size)
    to_process = []
    idx = 0
    total = len(sorted_queue)

    while idx < total:
        remaining = total - idx
        oldest_age = now_ts - sorted_queue[idx].get("first_seen_ts", now_ts)

        if remaining >= batch_size:
            to_process.extend(sorted_queue[idx:idx + batch_size])
            idx += batch_size
        elif remaining >= effective_min or oldest_age >= max_wait_seconds:
            to_process.extend(sorted_queue[idx:])
            idx = total
        else:
            break

    deferred = sorted_queue[idx:]
    return to_process, deferred

def init_key_usage_tracker():
    """Loads historical key usage from disk and resets records if a new Pacific day has started."""
    global persistent_key_usage
    today_pt = get_pacific_date()
    raw = load_json(KEY_USAGE_FILE, {"date": today_pt, "keys": {}})

    if raw.get("date") != today_pt:
        print(f"[Quota Tracker] New Pacific day detected ({today_pt}). Resetting daily RPD counters.", flush=True)
        persistent_key_usage = {"date": today_pt, "keys": {}}
        save_json(KEY_USAGE_FILE, persistent_key_usage)
    else:
        persistent_key_usage = raw

def record_key_success(key: str, model: str):
    """Increments the persistent daily counter specifically for this key and model pair using hashed fingerprint."""
    global persistent_key_usage
    today_pt = get_pacific_date()
    if persistent_key_usage.get("date") != today_pt:
        persistent_key_usage = {"date": today_pt, "keys": {}}

    key_fp = get_key_fingerprint(key)
    k_data = persistent_key_usage["keys"].setdefault(key_fp, {})
    m_data = k_data.setdefault(model, {"daily_requests": 0, "exhausted": False})
    m_data["daily_requests"] += 1
    save_json(KEY_USAGE_FILE, persistent_key_usage)

def mark_key_daily_exhausted(key: str, model: str):
    """Marks key as exhausted ONLY for this specific model on the current Pacific day using hashed fingerprint."""
    global persistent_key_usage
    today_pt = get_pacific_date()
    if persistent_key_usage.get("date") != today_pt:
        persistent_key_usage = {"date": today_pt, "keys": {}}

    key_fp = get_key_fingerprint(key)
    k_data = persistent_key_usage["keys"].setdefault(key_fp, {})
    m_data = k_data.setdefault(model, {"daily_requests": 0, "exhausted": False})
    m_data["exhausted"] = True
    save_json(KEY_USAGE_FILE, persistent_key_usage)

def is_valid_article_item(entry):
    link = entry.get('link', '').lower()
    title = entry.get('title', '').lower().strip()

    if any(media in link for media in ['/sounds/play/', '/videos/', '/iplayer/', '/podcasts/', '/quiz/']):
        return False
    if title.startswith(('watch:', 'video:', 'podcast:', 'audio:', 'quiz:')):
        return False

    tags = [
        str(t.get('term', '')).lower().strip()
        for t in entry.get('tags', [])
        if isinstance(t, dict) and t.get('term')
    ]
    if any(tag in {'deals', 'deal', 'discount', 'watch faces', 'watchface'} for tag in tags):
        return False

    return True

def extract_image_from_entry(entry):
    """Extracts thumbnail or featured image from standard RSS/Atom tags or embedded HTML."""
    if 'media_thumbnail' in entry and entry.media_thumbnail:
        for thumb in entry.media_thumbnail:
            if isinstance(thumb, dict) and (thumb.get('url') or thumb.get('href')):
                return thumb.get('url') or thumb.get('href')

    if 'media_content' in entry and entry.media_content:
        for media in entry.media_content:
            if isinstance(media, dict):
                url = media.get('url') or media.get('href')
                if url:
                    return url

    if 'enclosures' in entry and entry.enclosures:
        for enc in entry.enclosures:
            if isinstance(enc, dict):
                url = enc.get('href') or enc.get('url')
                if url:
                    return url

    if 'links' in entry and entry.links:
        for lk in entry.links:
            if isinstance(lk, dict):
                url = lk.get('href') or lk.get('url')
                rel = lk.get('rel', '').lower()
                lk_type = lk.get('type', '').lower()
                if url and (rel == 'enclosure' or 'image' in lk_type or any(ext in url.lower() for ext in ['.jpg', '.jpeg', '.png', '.webp', '.gif'])):
                    return url

    if 'image' in entry:
        img = entry.get('image')
        if isinstance(img, dict) and (img.get('href') or img.get('url')):
            return img.get('href') or img.get('url')
        elif isinstance(img, str) and img.startswith('http'):
            return img

    for field in ['summary', 'description', 'content']:
        raw_val = entry.get(field)
        if raw_val:
            if isinstance(raw_val, list):
                raw_html = "".join([c.get('value', '') if isinstance(c, dict) else str(c) for c in raw_val])
            elif isinstance(raw_val, dict):
                raw_html = raw_val.get('value', '')
            else:
                raw_html = str(raw_val)

            unescaped = html_lib.unescape(raw_html)
            if '<img' in unescaped.lower():
                try:
                    soup = BeautifulSoup(unescaped, 'html.parser')
                    img_tag = soup.find('img')
                    if img_tag:
                        src = img_tag.get('src') or img_tag.get('data-src') or img_tag.get('data-original')
                        if src and src.startswith('http'):
                            return src
                except Exception:
                    pass

    return ""

def fetch_article_details(url):
    """Fetches clean article text and extracts OpenGraph/Twitter thumbnail from the webpage, with in-run caching."""
    if not url:
        return "", ""
    if url in scraped_url_cache:
        return scraped_url_cache[url]
    try:
        req = urllib.request.Request(
            url,
            headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            html_bytes = response.read()

        soup = BeautifulSoup(html_bytes, 'html.parser')

        # Extract OpenGraph / Twitter metadata images
        page_image = ""
        og_img = soup.find('meta', property='og:image') or soup.find('meta', attrs={'name': 'og:image'})
        if og_img and og_img.get('content'):
            page_image = og_img.get('content').strip()

        if not page_image:
            tw_img = soup.find('meta', attrs={'name': 'twitter:image'}) or soup.find('meta', property='twitter:image')
            if tw_img and tw_img.get('content'):
                page_image = tw_img.get('content').strip()

        if not page_image:
            link_img = soup.find('link', rel='image_src')
            if link_img and link_img.get('href'):
                page_image = link_img.get('href').strip()

        if not page_image:
            for img in soup.find_all('img'):
                src = img.get('src') or img.get('data-src')
                if src and not any(skip in src.lower() for skip in ['logo', 'icon', 'spinner', 'avatar', 'ad']):
                    page_image = src.strip()
                    break

        if page_image:
            page_image = urllib.parse.urljoin(url, page_image)

        for tag in soup(['script', 'style', 'header', 'footer', 'nav', 'aside', 'form', 'figure', 'picture', 'svg']):
            tag.decompose()

        main_content = soup.find('article') or soup.find('main') or soup.find('body')
        text = ""
        if main_content:
            text = main_content.get_text(separator='\n\n', strip=True)

        scraped_url_cache[url] = (text, page_image)
        return text, page_image
    except Exception as e:
        print(f"Failed to fetch article details for {url}: {e}", flush=True)
        scraped_url_cache[url] = ("", "")
        return "", ""

# =========================================================================
# GEMINI API EXECUTION ENGINE (PER-MODEL INDEPENDENT POOL)
# =========================================================================

def get_available_key(model, estimated_tokens):
    """Picks the least-used non-exhausted key for this specific model using hashed fingerprints."""
    global key_states, api_keys_list, persistent_key_usage
    limits = MODEL_LIMITS.get(model, {"rpm": 14, "tpm": 240000})
    now = time.time() * 1000
    minute_ago = now - 60000

    if not api_keys_list:
        return None, None, -1

    for key in api_keys_list:
        state_id = f"{model}_{key}"
        if state_id not in key_states:
            key_fp = get_key_fingerprint(key)
            persisted_meta = persistent_key_usage.get("keys", {}).get(key_fp, {}).get(model, {})
            is_exhausted = persisted_meta.get("exhausted", False)
            daily_reqs = persisted_meta.get("daily_requests", 0)

            key_states[state_id] = {
                'requests': [],
                'tokens': [],
                'status': 'exhausted' if is_exhausted else 'active',
                'cooldown_until': 0,
                'consecutive_generic_429s': 0,
                'daily_requests': daily_reqs
            }

    sorted_keys = sorted(
        api_keys_list,
        key=lambda k: (
            key_states[f"{model}_{k}"]['status'] == 'exhausted',
            key_states[f"{model}_{k}"]['daily_requests']
        )
    )

    min_wait_time = float('inf')
    all_exhausted = True

    for key in sorted_keys:
        state_id = f"{model}_{key}"
        state = key_states[state_id]

        if state['status'] == 'exhausted':
            continue

        all_exhausted = False

        state['requests'] = [ts for ts in state['requests'] if ts > minute_ago]
        state['tokens'] = [t for t in state['tokens'] if t['ts'] > minute_ago]

        if now < state['cooldown_until']:
            wait = state['cooldown_until'] - now
            if wait < min_wait_time:
                min_wait_time = wait
            continue

        current_rpm = len(state['requests'])
        current_tpm = sum(t['count'] for t in state['tokens'])

        if current_rpm < limits['rpm'] and (current_tpm + estimated_tokens) < limits['tpm']:
            return key, state, 0
        else:
            wait = 60000
            if current_rpm >= limits['rpm'] and len(state['requests']) > 0:
                wait = (state['requests'][0] + 60000) - now
            elif len(state['tokens']) > 0:
                wait = (state['tokens'][0]['ts'] + 60000) - now

            if wait < min_wait_time:
                min_wait_time = wait

    if all_exhausted:
        return None, None, -1

    return None, None, max(1000.0, min_wait_time)

def execute_with_retry(model, prompt_text, schema_class):
    estimated_tokens = int(len(prompt_text) / 4) + 1024

    while True:
        key, state, wait_time = get_available_key(model, estimated_tokens)

        if wait_time == -1:
            raise Exception("ALL_KEYS_EXHAUSTED")

        if wait_time > 0:
            print(f"[Rate Limit Pause] Local limits reached for model {model}. Pausing for {int(wait_time/1000)}s...", flush=True)
            time.sleep(wait_time / 1000.0)
            continue

        client = genai.Client(api_key=key)
        now_ms = time.time() * 1000
        state['requests'].append(now_ms)
        state['tokens'].append({'ts': now_ms, 'count': estimated_tokens})

        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt_text,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema_class,
                    temperature=0.0
                )
            )

            if response.parsed:
                state['consecutive_generic_429s'] = 0
                state['daily_requests'] += 1
                record_key_success(key, model)
                return response.parsed
            else:
                raise Exception("API_EMPTY_RESPONSE")

        except Exception as e:
            error_msg = str(e).lower()
            now_ms = time.time() * 1000
            key_fp = get_key_fingerprint(key)[:8]

            if "404" in error_msg or "not_found" in error_msg:
                state['status'] = 'exhausted'
                mark_key_daily_exhausted(key, model)
                print(f"[Model Unavailable] 404 on model {model} (Key {key_fp}). Disabled for this model only.", flush=True)
                continue

            if "429" in error_msg or "quota" in error_msg or "resource exhausted" in error_msg:
                if "perday" in error_msg or ("freetier" in error_msg and "day" in error_msg):
                    state['status'] = 'exhausted'
                    mark_key_daily_exhausted(key, model)
                    print(f"[Quota Exhausted] Daily RPD limit reached for model {model} (Key {key_fp}). Disabled for this model only.", flush=True)
                    continue
                elif "perminute" in error_msg or "rpm" in error_msg:
                    state['cooldown_until'] = now_ms + 2000
                    print(f"[Rate Limit] RPM exceeded on model {model} (Key {key_fp}). Cooldown 2s.", flush=True)
                    continue
                else:
                    state['consecutive_generic_429s'] += 1
                    cooldown_ms = min(60000 * state['consecutive_generic_429s'], 300000)
                    state['cooldown_until'] = now_ms + cooldown_ms
                    print(f"[Rate Limit Hit] Generic 429 on model {model} (Key {key_fp}). Cooldown set for {cooldown_ms/1000}s.", flush=True)
                    time.sleep(5)
                    continue

            if any(code in error_msg for code in ["500", "502", "503", "504"]):
                raise Exception("API_SERVER_ERROR")

            raise e

def evaluate_batch(prompt, expected_count, models_to_try, schema_class):
    for model in models_to_try:
        attempts = 0
        max_attempts = 3

        while attempts < max_attempts:
            try:
                results = execute_with_retry(model, prompt, schema_class)
                if len(results.results) == expected_count:
                    return results.results, model
                else:
                    raise Exception(f"API returned {len(results.results)} results, expected {expected_count}")
            except Exception as err:
                err_msg = str(err)

                if err_msg == "ALL_KEYS_EXHAUSTED":
                    print(f"[Fallback] All keys exhausted for model {model}. Pivoting to next model in pipeline.", flush=True)
                    break

                if "API_SERVER_ERROR" in err_msg or "API_EMPTY_RESPONSE" in err_msg:
                    attempts += 1
                    if attempts < max_attempts:
                        wait_time = 2000 * (2 ** attempts)
                        print(f"[Retry] Model {model} returned transient error. Backing off {wait_time}ms...", flush=True)
                        time.sleep(wait_time / 1000.0)
                else:
                    print(f"[Fatal] Model {model} returned unrecoverable error: {err_msg}. Skipping model.", flush=True)
                    break

    print("All models and keys exhausted for this batch.", flush=True)
    return None, None

def semantic_deduplication(articles, eval_models):
    if len(articles) <= 1:
        return articles

    print(f"--- Running Semantic Deduplication on {len(articles)} recent articles ---", flush=True)

    prompt = "You are a strict editor. Review the following news articles. Group articles that cover the EXACT SAME news event or story. If multiple articles cover the same event (even if they have different headlines), select ONLY ONE ID to keep. Return a JSON list containing only the unique IDs.\n\n"

    for art in articles:
        prompt += f"[ID: {art['id']}] Title: {art['title']}\nSnippet: {art['description'][:500]}\n\n"

    for model in eval_models:
        try:
            result = execute_with_retry(model, prompt, DeduplicationResult)
            if result and hasattr(result, 'unique_ids'):
                unique_ids = set(result.unique_ids)
                deduped = [a for a in articles if str(a['id']) in unique_ids]
                print(f"[Deduplication] Reduced from {len(articles)} to {len(deduped)} articles using {model}.", flush=True)
                return deduped if deduped else articles
        except Exception as e:
            print(f"[Deduplication] Model {model} failed: {e}. Trying next...", flush=True)

    print("[Deduplication] All models failed. Returning original list.", flush=True)
    return articles

# =========================================================================
# MAIN EXECUTION PIPELINE
# =========================================================================

def main():
    global api_keys_list
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    broad_interests_text = load_text(BROAD_CRITERIA_FILE)

    keys_env = os.environ.get("GEMINI_API_KEY", "")
    api_keys_list = [k.strip() for k in keys_env.split(',') if k.strip()]
    if not api_keys_list:
        raise ValueError("No API keys found in the GEMINI_API_KEY environment variable.")

    init_key_usage_tracker()
    archive_data = load_and_migrate_archive(ARCHIVE_FILE)
    proxy_db = load_json(PROXY_DB_FILE, {})
    pending_queues = load_json(PENDING_QUEUE_FILE, {})

    for feed_id, meta in OUTPUT_FEEDS.items():
        if feed_id not in proxy_db:
            proxy_db[feed_id] = {**meta, "articles": []}
        else:
            for prop in ["title", "link", "description", "image_url", "icon_url"]:
                if prop in meta:
                    proxy_db[feed_id][prop] = meta[prop]

    # Backfill missing thumbnails once per stored article (avoids repeated scraping on frequent runs)
    print("--- Checking & Repairing Existing Feed Thumbnails ---", flush=True)
    for feed_id, feed_data in proxy_db.items():
        articles = feed_data.get('articles', [])
        for art in articles:
            if not art.get('image_url') and not art.get('thumbnail_checked'):
                art_link = art.get('clean_link') or art.get('link', '')
                if art_link:
                    _, page_img = fetch_article_details(art_link)
                    if page_img:
                        art['image_url'] = page_img
                        print(f"[Backfilled Thumbnail] [{feed_id}] -> {art.get('title')}", flush=True)
                art['thumbnail_checked'] = True

    now_utc = datetime.now(timezone.utc)
    now_ts = time.time()
    new_articles_per_feed = {feed_id: 0 for feed_id in OUTPUT_FEEDS}

    print("--- Starting Pipeline Ingestion, Buffering & Filtering ---", flush=True)

    for pipeline in PIPELINES:
        archive_key = pipeline["archive_key"]
        target_feed_id = pipeline["target_feed_id"]
        prefilter_regex = pipeline.get("prefilter_regex")
        batch_size = pipeline.get("batch_size", BATCH_SIZE)
        min_score = pipeline.get("min_score", 6)
        min_batch = pipeline.get("pending_min_batch", PENDING_MIN_BATCH)
        max_wait_seconds = pipeline.get("pending_max_wait_seconds", PENDING_MAX_WAIT_SECONDS)

        if archive_key not in archive_data:
            archive_data[archive_key] = {}
        archive_set = archive_data[archive_key]

        # Restore existing buffered items, dropping any already present in archive_set
        raw_pending = pending_queues.get(archive_key, [])
        current_queue = []
        pending_ids = set()
        pending_links = set()
        pending_titles = set()

        for item in raw_pending:
            item_id = str(item.get("id", ""))
            item_link = item.get("clean_link", "")
            item_title = item.get("title", "").strip()
            if (item_id and item_id in archive_set) or (item_link and item_link in archive_set) or (item_title and item_title in archive_set):
                continue
            current_queue.append(item)
            if item_id:
                pending_ids.add(item_id)
            if item_link:
                pending_links.add(item_link)
            if item_title:
                pending_titles.add(item_title)

        lookback_cutoff = now_utc - timedelta(days=pipeline["lookback_days"])
        seen_titles_pipeline = set(pending_titles)
        newly_queued_count = 0

        for url in pipeline["urls"]:
            print(f"Fetching [{pipeline['name']}]: {url}", flush=True)
            try:
                req = urllib.request.Request(
                    url,
                    headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'}
                )
                with urllib.request.urlopen(req, timeout=15) as response:
                    parsed = feedparser.parse(response.read())

                if hasattr(parsed, 'feed') and target_feed_id in proxy_db:
                    if 'image' in parsed.feed and isinstance(parsed.feed.image, dict) and parsed.feed.image.get('href'):
                        proxy_db[target_feed_id]['image_url'] = parsed.feed.image.href
                    elif 'icon' in parsed.feed:
                        proxy_db[target_feed_id]['icon_url'] = parsed.feed.icon

            except Exception as e:
                print(f"ERROR: Failed to fetch {url}. {e}", flush=True)
                continue

            for entry in parsed.entries:
                if not is_valid_article_item(entry):
                    continue

                raw_link = entry.get('link', '')
                clean_link = clean_article_url(raw_link)
                entry_id = str(entry.get('id', clean_link or str(time.time())))
                entry_title = entry.get('title', '').strip()

                if entry_title and entry_title in seen_titles_pipeline:
                    continue
                if clean_link and (clean_link in archive_set or clean_link in pending_links):
                    continue
                if entry_id in archive_set or entry_id in pending_ids:
                    continue
                if entry_title and entry_title in archive_set:
                    continue

                if entry_title:
                    seen_titles_pipeline.add(entry_title)

                pub_date = entry.get('published') or entry.get('updated')
                if pub_date:
                    try:
                        dt = date_parser.parse(pub_date)
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        if dt < lookback_cutoff:
                            continue
                    except Exception:
                        pass

                if prefilter_regex is not None:
                    haystack = f"{entry_title} {entry.get('summary', '')} {entry.get('description', '')}"
                    if not prefilter_regex.search(haystack):
                        archive_set[entry_id] = now_ts
                        if clean_link:
                            archive_set[clean_link] = now_ts
                        if entry_title:
                            archive_set[entry_title] = now_ts
                        print(f"  -> [Pre-Filter REJECT] {entry_title} (no local keyword match)", flush=True)
                        continue

                queued_item = {
                    "id": entry_id,
                    "title": entry_title or "No Title",
                    "link": raw_link,
                    "clean_link": clean_link,
                    "summary": entry.get("summary", entry.get("description", "")),
                    "published": entry.get("published", entry.get("updated", "")),
                    "image_url": extract_image_from_entry(entry),
                    "first_seen_ts": now_ts,
                    "stage1_passed": False
                }
                current_queue.append(queued_item)
                pending_ids.add(entry_id)
                if clean_link:
                    pending_links.add(clean_link)
                newly_queued_count += 1

        if not current_queue:
            pending_queues[archive_key] = []
            print(f"--- No new or buffered articles for {pipeline['name']} ---", flush=True)
            continue

        to_process, deferred = select_pending_batch(
            current_queue, batch_size, min_batch, max_wait_seconds, now_ts
        )

        if not to_process:
            pending_queues[archive_key] = deferred
            oldest_age_mins = int((now_ts - deferred[0].get("first_seen_ts", now_ts)) / 60)
            max_wait_mins = int(max_wait_seconds / 60)
            print(
                f"--- [Buffered] {pipeline['name']}: {len(deferred)}/{min(min_batch, batch_size)} queued "
                f"(+{newly_queued_count} new), oldest {oldest_age_mins} min / {max_wait_mins} min max. Waiting. ---",
                flush=True
            )
            continue

        print(
            f"--- [Flushing] {pipeline['name']}: processing {len(to_process)} articles "
            f"({len(deferred)} fresh tail deferred, +{newly_queued_count} newly ingested) ---",
            flush=True
        )

        interests_text = load_text(pipeline["criteria_file"])
        remaining_pending = list(deferred)
        passed_stage1 = []

        if pipeline.get("requires_stage1", False):
            needs_stage1 = [art for art in to_process if not art.get("stage1_passed")]
            already_passed = [art for art in to_process if art.get("stage1_passed")]
            passed_stage1.extend(already_passed)

            total_s1_batches = math.ceil(len(needs_stage1) / batch_size) if needs_stage1 else 0
            for i in range(0, len(needs_stage1), batch_size):
                batch = needs_stage1[i:i+batch_size]
                batch_number = (i // batch_size) + 1

                prompt = BROAD_PROMPT_TEMPLATE.format(
                    batch_len=len(batch),
                    broad_interests_text=broad_interests_text
                )

                for idx, art in enumerate(batch):
                    link = art.get('clean_link') or art.get('link', '')
                    if 'cached_full_text' not in art:
                        text, page_img = fetch_article_details(link) if link else ("", "")
                        art['cached_full_text'] = text
                        if page_img and not art.get('image_url'):
                            art['image_url'] = page_img
                    prompt += format_article_for_prompt(idx, art)

                evaluations, used_model = evaluate_batch(prompt, len(batch), STAGE1_MODELS, BroadBatchEvaluation)
                if evaluations:
                    for idx, eval_result in enumerate(evaluations):
                        art = batch[idx]
                        art_title = art.get('title', '').strip()
                        art_id = str(art.get('id', art.get('clean_link', art.get('link'))))

                        if eval_result.matches_broad_interest:
                            art['stage1_passed'] = True
                            passed_stage1.append(art)
                            print(f"  -> [S1 PASS] {art_title} | {eval_result.reason}", flush=True)
                        else:
                            print(f"  -> [S1 REJECT] {art_title} | {eval_result.reason}", flush=True)
                            archive_set[art_id] = now_ts
                            if art.get('clean_link'):
                                archive_set[art['clean_link']] = now_ts
                            if art_title:
                                archive_set[art_title] = now_ts
                    print(f"[Stage 1 - Batch {batch_number}/{total_s1_batches}] Complete via {used_model}.", flush=True)
                else:
                    print(f"[Stage 1 - Batch {batch_number}/{total_s1_batches}] FAILED. Re-queueing for next run.", flush=True)
                    remaining_pending.extend(batch)
        else:
            passed_stage1 = to_process

        for art in passed_stage1:
            link = art.get('clean_link') or art.get('link', '')
            if 'cached_full_text' not in art:
                text, page_img = fetch_article_details(link) if link else ("", "")
                art['cached_full_text'] = text
                if page_img and not art.get('image_url'):
                    art['image_url'] = page_img

        if not passed_stage1:
            pending_queues[archive_key] = remaining_pending
            print(f"--- All candidate articles rejected in Stage 1 for {pipeline['name']} ---", flush=True)
            continue

        total_s2_batches = math.ceil(len(passed_stage1) / batch_size)
        for i in range(0, len(passed_stage1), batch_size):
            batch = passed_stage1[i:i+batch_size]
            batch_number = (i // batch_size) + 1

            prompt = pipeline["template"].format(
                batch_len=len(batch),
                interests_text=interests_text
            )

            for idx, art in enumerate(batch):
                prompt += format_article_for_prompt(idx, art)

            evaluations, used_model = evaluate_batch(prompt, len(batch), pipeline["stage2_models"], BatchEvaluation)
            if evaluations:
                included_count = 0
                for idx, eval_result in enumerate(evaluations):
                    art = batch[idx]
                    art_title = art.get('title', '').strip()
                    art_id = str(art.get('id', art.get('clean_link', art.get('link'))))

                    archive_set[art_id] = now_ts
                    if art.get('clean_link'):
                        archive_set[art['clean_link']] = now_ts
                    if art_title:
                        archive_set[art_title] = now_ts

                    is_interesting = (
                        (not eval_result.triggers_exclusion)
                        and eval_result.primary_subject_match
                        and (eval_result.substance_score >= min_score)
                    )

                    decision_str = "Accepted" if is_interesting else "Rejected"
                    print(f"  -> Title: {art_title}", flush=True)
                    print(f"     Pass 1 (Reject Match):  {eval_result.triggers_exclusion} | {eval_result.exclusion_reason}", flush=True)
                    print(f"     Pass 2 (Include Match): {eval_result.primary_subject_match} | {eval_result.match_reason}", flush=True)
                    print(f"     Pass 3 (Substance):     {eval_result.substance_score}/10 (min {min_score}) | {eval_result.substance_reason}", flush=True)
                    print(f"     Final Decision: {decision_str}\n", flush=True)

                    if is_interesting:
                        included_count += 1
                        new_articles_per_feed[target_feed_id] += 1

                        final_image_url = art.get('image_url') or extract_image_from_entry(art)
                        if not final_image_url and (art.get('clean_link') or art.get('link')):
                            _, scraped_img = fetch_article_details(art.get('clean_link') or art.get('link'))
                            final_image_url = scraped_img

                        proxy_db[target_feed_id]['articles'].append({
                            'id': art_id,
                            'title': art.get('title', 'No Title'),
                            'link': art.get('clean_link') or art.get('link', ''),
                            'description': art.get('summary', art.get('description', '')),
                            'published': art.get('published', art.get('updated', '')),
                            'image_url': final_image_url,
                            'thumbnail_checked': True
                        })
                print(f"[Stage 2 - Batch {batch_number}/{total_s2_batches}] Complete via {used_model}. Accepted {included_count}/{len(batch)}.", flush=True)
            else:
                print(f"[Stage 2 - Batch {batch_number}/{total_s2_batches}] FAILED. Re-queueing for next run.", flush=True)
                remaining_pending.extend(batch)

        pending_queues[archive_key] = remaining_pending

    # =========================================================================
    # SORTING, CONDITIONAL DEDUPLICATION & PRUNING
    # =========================================================================
    print("--- Running Database Maintenance & Conditional Deduplication ---", flush=True)

    def get_pub_time(article):
        pub_str = article.get('published', '')
        if pub_str:
            try:
                dt = date_parser.parse(pub_str)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
            except Exception:
                pass
        return datetime.min.replace(tzinfo=timezone.utc)

    for feed_id, feed_data in proxy_db.items():
        unique_articles = []
        seen_titles = set()
        for art in feed_data['articles']:
            title = art.get('title', '').strip()
            if title not in seen_titles:
                seen_titles.add(title)
                unique_articles.append(art)

        unique_articles.sort(key=get_pub_time, reverse=True)

        if new_articles_per_feed.get(feed_id, 0) > 0 and len(unique_articles) > 1:
            dedup_models = STAGE1_MODELS if feed_id != "bbc_news_ai_filtered" else STAGE2_MODELS
            recent_window = unique_articles[:MAX_DEDUP_ARTICLES]
            older_window = unique_articles[MAX_DEDUP_ARTICLES:]
            deduped_recent = semantic_deduplication(recent_window, dedup_models)
            feed_data['articles'] = deduped_recent + older_window
        else:
            feed_data['articles'] = unique_articles

        feed_data['articles'].sort(key=get_pub_time, reverse=True)
        feed_data['articles'] = feed_data['articles'][:100]

    save_and_prune_archive(ARCHIVE_FILE, archive_data)
    save_json(PROXY_DB_FILE, proxy_db)
    save_pending_queues(PENDING_QUEUE_FILE, pending_queues)

    # =========================================================================
    # RSS GENERATION
    # =========================================================================
    print("--- Generating Output RSS XML Files ---", flush=True)

    for feed_id, meta in OUTPUT_FEEDS.items():
        feed_data = proxy_db.get(feed_id, {})
        output_filename = meta["output_file"]

        fg = FeedGenerator()
        # Enable Media RSS Extension for FreshRSS/SimplePie compatibility
        try:
            fg.load_extension('media', atom=True, rss=True)
        except Exception as e:
            print(f"[Warning] Could not load media extension for FeedGenerator: {e}", flush=True)

        fg.id(feed_data.get('link', meta['link']))
        fg.title(feed_data.get('title', meta['title']))
        fg.link(href=feed_data.get('link', meta['link']), rel='alternate')
        fg.description(feed_data.get('description', meta['description']))

        if feed_data.get('image_url'):
            try:
                fg.image(url=feed_data['image_url'], title=feed_data['title'], link=feed_data['link'])
                fg.logo(feed_data['image_url'])
            except Exception:
                pass
        if feed_data.get('icon_url'):
            try:
                fg.icon(feed_data['icon_url'])
            except Exception:
                pass

        articles = feed_data.get('articles', [])
        for art in articles:
            fe = fg.add_entry()
            fe.id(art['id'])
            fe.title(art['title'])
            fe.link(href=art['link'])

            desc = art.get('description', '')
            img_url = art.get('image_url', '')

            if img_url:
                mime_type = 'image/jpeg'
                if '.png' in img_url.lower():
                    mime_type = 'image/png'
                elif '.webp' in img_url.lower():
                    mime_type = 'image/webp'
                elif '.gif' in img_url.lower():
                    mime_type = 'image/gif'

                # 1. Standard RSS Enclosure
                fe.enclosure(url=img_url, length=0, type=mime_type)

                # 2. Media RSS tags (media:thumbnail and media:content for FreshRSS)
                if hasattr(fe, 'media'):
                    try:
                        fe.media.content(url=img_url, medium='image', type=mime_type)
                        fe.media.thumbnail(url=img_url)
                    except Exception:
                        pass

                # 3. HTML <img> inside description
                if '<img' not in desc.lower():
                    fe.description(f'<p><img src="{img_url}" alt="thumbnail" /></p>' + desc)
                else:
                    fe.description(desc)
            else:
                fe.description(desc)

            if art.get('published'):
                try:
                    dt = date_parser.parse(art['published'])
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    fe.pubDate(dt)
                except Exception:
                    pass

        fg.rss_file(os.path.join(OUTPUT_DIR, output_filename))
        print(f"Generated {output_filename} with {len(articles)} articles.", flush=True)

    print("Run complete.", flush=True)

if __name__ == "__main__":
    main()
