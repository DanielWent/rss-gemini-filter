import sys
print("[BOOT] Starting script execution...", flush=True)

import os
import re
import json
import time
import math
import socket
import hashlib
import tempfile
import html as html_lib
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime, timedelta, timezone
try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None

from dateutil import parser as date_parser
import feedparser
from feedgen.feed import FeedGenerator
from bs4 import BeautifulSoup
try:
    import trafilatura
except ImportError:
    trafilatura = None
from google import genai
from google.genai import types
from pydantic import BaseModel

print("[BOOT] All modules imported successfully.", flush=True)
if trafilatura is None:
    print("[WARN] trafilatura is not installed; falling back to BeautifulSoup extraction.", flush=True)

socket.setdefaulttimeout(30)

# =========================================================================
# SYSTEM CONFIGURATION
# =========================================================================
CRITERIA_DIR = "criteria"
BROAD_CRITERIA_FILE = os.path.join(CRITERIA_DIR, "bbc_interests_broad.txt")
SPORTS_TECH_CRITERIA_FILE = os.path.join(CRITERIA_DIR, "sports_tech.txt")
ARCHIVE_FILE = "archive.json"
PROXY_DB_FILE = "proxy_db.json"
KEY_USAGE_FILE = "key_usage.json"
PENDING_QUEUE_FILE = "pending_queue.json"
FEED_HEALTH_FILE = "feed_health.json"
OUTPUT_DIR = "public"

BATCH_SIZE = 8
STAGE1_BATCH_SIZE = 16
STAGE1_MIN_BATCH = 8
PENDING_MIN_BATCH = 5
PENDING_MAX_WAIT_SECONDS = 3 * 3600  # 3 Hours Maximum Buffer Wait
MAX_PROMPT_CONTENT_CHARS = 4000
MIN_SCRAPED_CHARS = 250
EMBEDDED_FULLTEXT_MIN_CHARS = 1000
MAX_SCRAPE_RETRIES = 3
DEDUP_EXCERPT_CHARS = 400
DEDUP_WINDOW_HOURS = 72
MAX_DEDUP_ARTICLES = 30
MAX_REFERENCE_DEDUP_ARTICLES = 15
ARCHIVE_TTL_SECONDS = 60 * 86400  # 60 Days Rolling Retention
MIN_ARCHIVE_TITLE_LEN = 25

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

UK_TZINFOS = {
    "GMT": timezone.utc,
    "UTC": timezone.utc,
    "BST": timezone(timedelta(hours=1)),
}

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

# Local West of Scotland regex for RunABC Scotland (evaluated against Title + Scraped Full Text)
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
    r"twechar|uddingston|uplawmoor|viewpark|wishaw|bearsden|westerton|anniesland|mugdock|pollok|kelvingrove|"
    r"strathclyde park|loch lomond|west highland|campsie|garscube|bellahouston|victoria park|great scottish|"
    r"shettleston|maryhill|rouken glen|chatelherault|calderglen|linn park|springburn|knightswood|yoker|drumchapel|scotstoun"
    r")\b",
    re.IGNORECASE
)

# Zero-cost pre-filter for high-noise Glasgow tabloids (URL path & unambiguous off-topic title markers)
GLASGOW_REJECT_URL_PATTERN = re.compile(
    r"/(sport/football|football|rangers|celtic|showbiz|celebs|tv|whats-on/film|whats-on/music|shopping|affiliate|deals|horoscopes|puzzles|schools-education|education|sponsored)/",
    re.IGNORECASE
)

GLASGOW_REJECT_TITLE_PATTERN = re.compile(
    r"\b("
    r"celtic fc|rangers fc|old firm|spfl|premiership transfer|transfer news|transfer gossip|"
    r"love island|strictly come dancing|big brother|coronation street|eastenders|emmerdale|"
    r"im a celeb|i'm a celeb|x factor|britain's got talent|kardashian|martin lewis|"
    r"amazon prime day|black friday deal|shein|primark shoppers|b&m shoppers|home bargains shoppers|"
    r"aldi shoppers|lidl shoppers|dunelm shoppers|christmas markets?"
    r")\b",
    re.IGNORECASE
)

SPONSORED_PATTERN = re.compile(
    r"\b(sponsored|advertorial|paid post|paid content|partner content|promoted post|brand studio)\b",
    re.IGNORECASE
)

# Zero-cost pre-filter for Science & History Magazines (Knowable bio/health/mind sections & non-article formats)
MAGAZINE_REJECT_URL_PATTERN = re.compile(
    r"(/content/article/(living-world|health-disease|mind)/"
    r"|/(podcast|podcasts|quiz|quizzes|puzzle|puzzles|crossword|crosswords|competition|competitions|subscribe|membership|shop|offers)/"
    r"|-(podcast|quiz)/?$)",
    re.IGNORECASE
)

MAGAZINE_REJECT_TITLE_PATTERN = re.compile(
    r"(\b(quiz|quizzes|crossword|puzzles?\s+advent|history\s+puzzles?|podcast\s+episode|listen\s+now|best\s+nature\s+photos)\b"
    r"|^(quiz|puzzle|podcast|watch|listen)\s*:)",
    re.IGNORECASE
)

# =========================================================================
# PROMPT TEMPLATES
# =========================================================================
READER_COMPLEXITY_PROFILE = """READER KNOWLEDGE, TOPIC SCOPE & COMPLEXITY CALIBRATION:
Evaluate whether the article's subject matter and depth match this reader:
- Astrophysics, space/plasma physics, core physics, undergraduate mathematics: Strong conceptual and quantitative fluency. Substantive conceptual/quantitative coverage (e.g. solar wind, cosmology, exoplanets, major physics reviews) is welcome, but REJECT narrow specialist research papers, niche sub-field formalisms (e.g. specialist condensed-matter/particle theory or lab instrumentation), or articles requiring active domain research background to follow.
- Physical & Earth sciences (A-Level / technically literate depth): Welcome planetary-scale geology, tectonics, major Earth/climate systems (e.g. El Niño, global temperature records, ice sheets), and physical/materials chemistry.
- STRICT SCIENCE EXCLUSIONS (REJECT ALL OF THESE):
  1. Biomedical, human biology, physiological, nutritional, weight-loss/dieting (e.g. yo-yo dieting, GLP-1s, metabolism), neuroscience/brain-mapping, virology, or cellular/molecular biology studies—even when framed "at the molecular level".
  2. Narrow single-study ecology, wildlife behaviour, or insect/marine-food-web curiosities (e.g. offshore wind turbine hum affecting plankton, mosquitoes attracted to beer/beds, household germ spread).
  3. Routine taxonomic or fossil announcements naming newly discovered extinct species (e.g. "two new species of crocodilians/dinosaurs discovered in [location]").
  4. Pop-psychology, self-help habits (e.g. brain and budgeting), and pop-linguistics/digital-etiquette essays (e.g. emoticons/emojis).
- History, archaeology, philosophy of science: Educated layperson depth. Rigorous, concrete narrative and conceptual explanation of human history, major archaeological discoveries, and philosophy of science are welcome; REJECT dense academic historiography or specialist technical reports.
- AI, Home Assistant, smart home, wearables, EVs: Practical capability, user-facing features, real-world integration workflows, and clear conceptual explanations are welcome; REJECT low-level programming syntax tutorials, ML architecture mathematics, or developer-only API/SDK internals.
- Education, schools & sponsored content: The reader has NO personal interest in education (strictly their day job) and NEVER wants sponsored/advertorial posts or lifestyle/shopping/market guides. REJECT general education/schools/exams articles and any sponsored, promotional, or lifestyle roundup content.
"""

BROAD_PROMPT_TEMPLATE = """You are a fast first-pass triage filter evaluating ONLY the headline and URL path of each article (full text has not been scraped yet).

USER'S BROAD INTERESTS:
{broad_interests_text}

INSTRUCTIONS FOR STAGE 1 TITLE + URL TRIAGE:
1. You only see the Source, Title, and URL Path. Do NOT guess missing details.
2. REJECT (`matches_broad_interest: false`) ONLY if the title and URL path are unmistakably outside scope (e.g. competitive team sports/football, celebrity gossip, TV/entertainment, shopping/market guides, sponsored/advertorial posts, routine party politics, education/schools/exams, dieting/nutrition/biomedical/brain/hygiene studies, routine new-fossil-species announcements, pop-psychology/self-help, or wildlife/insect curiosities).
3. PASS (`matches_broad_interest: true`) if the title/URL matches a broad interest, bridges multiple interests (e.g. AI + wearables/Strava/Garmin, AI + smart home/Home Assistant/Google Home), OR is genuinely ambiguous/vaguely worded so full text should be inspected in Stage 2.
4. Set `article_index` to the exact integer from `--- Article N ---`, write your brief justification FIRST in `reason`, then set `matches_broad_interest`.

Return exactly {batch_len} evaluations, one for every article_index from 1 to {batch_len}.
"""

STRICT_PROMPT_TEMPLATE = """You are an expert content curator. Review the following full-text articles against the user's criteria and knowledge calibration.

USER CRITERIA:
{interests_text}

""" + READER_COMPLEXITY_PROFILE + """
INSTRUCTIONS FOR EVIDENCE-FIRST EVALUATION (STRICT MODE):
Evaluate each article independently by completing the fields in this exact order:

1. article_index:
   Exact integer matching `--- Article N ---`.

2. exclusion_reason & triggers_exclusion:
   Be strictly objective. Check whether the article triggers ANY "REJECT" rule (within a specific category OR within MACRO-EXCLUSIONS), or falls into any excluded category above (sponsored/advertorial/lifestyle guides, education/schools/exams, biomedical/dieting/neuroscience/molecular-biology studies, narrow single-study ecology/wildlife curiosities, routine new-fossil-species announcements, or pop-psychology/linguistics trivia). Write your reasoning FIRST in `exclusion_reason` (quoting the exact REJECT rule matched, or "None"), then set `triggers_exclusion` (true/false).

3. match_reason & primary_subject_match:
   Check whether the CORE SUBJECT of the article satisfies at least ONE explicit "INCLUDE" rule.
   - CROSS-INTEREST OVERLAPS: Explicitly value articles bridging multiple user interests—such as AI tools connecting LLMs to Strava, Garmin, or biometric data, smart home AI integrations (Home Assistant, Google Home, Matter), or substantive functional updates in those ecosystems.
   - FEATURES & EXPLAINERS: Well-researched feature articles and accessible scientific/historical explainers within an included domain qualify even without a breaking news peg, provided the underlying subject is genuinely within the reader's core domains (physics, astronomy/space, planetary-scale Earth/climate/geology, human history/archaeology, philosophy of science, AI/smart-home/wearables/EVs).
   Write your reasoning FIRST in `match_reason` (quoting the exact INCLUDE category and rule matched, or "None"), then set `primary_subject_match` (true/false).

4. complexity_reason & appropriate_complexity:
   Check the article against READER KNOWLEDGE, TOPIC SCOPE & COMPLEXITY CALIBRATION above. Reject articles that are either too specialist/academic/developer-heavy for the reader's stated level in that topic, or trivial pop-sci/lifestyle fluff. Write your reasoning FIRST in `complexity_reason`, then set `appropriate_complexity` (true/false).

5. substance_reason & substance_score (1 to 10):
   Write your reasoning FIRST in `substance_reason`, then assign `substance_score` (integer 1 to 10) based on the SIGNIFICANCE and real-world or intellectual weight of the underlying subject—NOT how well-written, detailed, or long a magazine essay is. A well-written essay explaining a minor niche study (such as dieting biology, turbine hum on plankton, or a new fossil crocodile species) must score 3-5, NEVER 6+:
   - 1-3: Clickbait, sponsored/advertorial content, lifestyle/market guides, trivial novelty/gamified apps, affiliate deals, quizzes, listicles, routine local crime/roadworks, or pop-sci/everyday-habit trivia.
   - 4-5: Brief news blurb, minor routine update, surface-level summary, or well-written magazine essay on a narrow/minor biological, ecological, or taxonomic study.
   - 6-7: Solid, significant report with concrete facts, practical user value, major conceptual insight in a core domain, or a direct disruption/amenity in the user's immediate home neighbourhood.
   - 8-10: High-impact real-world development, major user-facing product/model milestone, official legislative/regulatory action, major city/council policy & infrastructure shift, or an exceptional big-picture feature/discovery in a core interest area.

Return exactly {batch_len} evaluations, one for every article_index from 1 to {batch_len}.
"""

LENIENT_PROMPT_TEMPLATE = """You are an expert content curator. Review the following full-text articles from a mainstream news feed against the user's criteria and knowledge calibration.

USER CRITERIA:
{interests_text}

""" + READER_COMPLEXITY_PROFILE + """
INSTRUCTIONS FOR EVIDENCE-FIRST EVALUATION (MAINSTREAM NEWS MODE):
Mainstream outlets often report on scientific, environmental, technological, and sporting events through general public-interest framing. Evaluate the underlying concrete event or policy action, NOT sensational headlines or anecdotal human-interest warnings.

Complete the fields for each article in this exact order:

1. article_index:
   Exact integer matching `--- Article N ---`.

2. exclusion_reason & triggers_exclusion:
   Be strictly objective. Check whether the article triggers ANY "REJECT" rule (within a specific category OR within MACRO-EXCLUSIONS), or falls into any excluded category above (sponsored/advertorial/lifestyle guides, education/schools/exams, biomedical/dieting/neuroscience/molecular-biology studies, narrow single-study ecology/wildlife curiosities, routine new-fossil-species announcements, or pop-psychology/linguistics trivia). Write your reasoning FIRST in `exclusion_reason` (quoting the exact REJECT rule matched, or "None"), then set `triggers_exclusion` (true/false).

3. match_reason & primary_subject_match:
   Check whether the underlying event or core subject satisfies at least ONE explicit "INCLUDE" rule, including cross-interest overlaps (e.g. AI integrations for smart home automation or fitness/wearable apps) and substantive accessible features in included topics. Write your reasoning FIRST in `match_reason` (quoting the exact INCLUDE category and rule matched, or "None"), then set `primary_subject_match` (true/false).

4. complexity_reason & appropriate_complexity:
   Check the article against READER KNOWLEDGE, TOPIC SCOPE & COMPLEXITY CALIBRATION above. Reject pieces that are impenetrable specialist/developer jargon, trivial pop-sci/lifestyle fluff, or shallow summaries without real explanation. Write your reasoning FIRST in `complexity_reason`, then set `appropriate_complexity` (true/false).

5. substance_reason & substance_score (1 to 10):
   Write your reasoning FIRST in `substance_reason`, then assign `substance_score` (integer 1 to 10) based on the SIGNIFICANCE and real-world or intellectual weight of the underlying subject (NOT raw technical density or essay word count):
   - 1-3: Anecdotal fearmongering, individual warnings/opinions without official action, clickbait, sponsored content, listicles, or trivial consumer/lifestyle fluff.
   - 4-5: Thin news summary, routine coverage, or narrow/minor biological, ecological, or taxonomic study with minimal broad impact.
   - 6-7: Substantive report on a confirmed event, major scientific finding in a core domain, official warning, or strong accessible feature.
   - 8-10: Major official policy/legislative decision, significant user-facing technological breakthrough, major scientific/archaeological discovery, or high-impact regional event.

Return exactly {batch_len} evaluations, one for every article_index from 1 to {batch_len}.
"""

GOOGLE_BLOG_PROMPT_TEMPLATE = STRICT_PROMPT_TEMPLATE.replace(
    "Return exactly {batch_len} evaluations, one for every article_index from 1 to {batch_len}.",
    """6. sports_health_reason & is_sports_health:
   In addition to the primary evaluation above, determine whether this Google Blog post ALSO qualifies for the dedicated Sports, Wearables & Health Metrics feed under the secondary criteria below. Write your brief reasoning FIRST in `sports_health_reason`, then set `is_sports_health` (true/false).

SECONDARY CRITERIA (SPORTS, WEARABLES & HEALTH METRICS):
{sports_tech_criteria_text}

Return exactly {batch_len} evaluations, one for every article_index from 1 to {batch_len}."""
)

SCIENCE_MAGAZINES_PROMPT_TEMPLATE = """You are a highly selective science and history magazine curator reviewing articles and news briefs from Nautilus, HistoryExtra, and Knowable Magazine.

USER CRITERIA:
{interests_text}

""" + READER_COMPLEXITY_PROFILE + """
INSTRUCTIONS FOR STRICT DISCIPLINE-FIRST EVALUATION (MAGAZINE MODE):
Magazines publish polished essays on almost every topic—including many biology, ecology, neuroscience, taxonomy, and "everyday life" historical trivia pieces the reader strictly does NOT want. Classify the true underlying discipline FIRST and NEVER reward essay length on an excluded or trivial topic. Conversely, do NOT penalize a genuine discovery or major observatory/mission milestone in Physics, Astronomy/Space, or Planetary Earth Science merely for being a concise magazine news brief.

Evaluate each article independently by completing the fields in this exact order:

1. article_index:
   Exact integer matching `--- Article N ---`.

2. primary_discipline & is_excluded_life_science_or_psych:
   State the article's TRUE underlying academic/scientific discipline in `primary_discipline` (e.g. "astrophysics", "plate tectonics", "Roman Britain history", "cellular biology", "wildlife ecology", "neuroscience", "dinosaur paleontology"). Ignore surface framing such as "the physics of...", "at the molecular level", or "climate change impact on..." if the real subject is an organism, disease, brain, ecosystem, or fossil species.
   Then set `is_excluded_life_science_or_psych` to `true` if the core subject belongs to ANY of:
   - Biology, biomedicine, medicine, human health, physiology, nutrition/dieting, immunology, virology, microbiology, cellular/molecular biology, biochemistry, genetics/genomics, or forensic DNA;
   - Ecology, wildlife, zoology, animal behaviour, insects, birds, mammals, marine life, botany, plants, agriculture, ecosystems, biodiversity, or conservation;
   - Neuroscience, brain mapping, cognitive science, sensory perception, mental health, psychology, behavioural science, or self-help habits;
   - Taxonomy, naming/profiling extinct animal/plant species, dinosaur/fossil anatomy, or non-human evolutionary trait histories.
   Otherwise set `is_excluded_life_science_or_psych` to `false`.

3. exclusion_reason & triggers_exclusion:
   Check whether the article triggers ANY HARD REJECT rule above—including excluded disciplines, "everyday/domestic life" history trivia ("what was daily life like in a Tudor manor / ancient Egypt", "how did the Romans wash their clothes", fashion/food/hygiene/marital trivia), literary/arts appreciation or book/TV/film tie-ins, low-substance formats (quizzes, podcasts, single-image photo captions/galleries, listicles, royal gossip), or impenetrable specialist/academic scope. Write your reasoning FIRST in `exclusion_reason` (quoting the exact REJECT rule matched, or "None"), then set `triggers_exclusion` (true/false).

4. match_reason & primary_subject_match:
   Check whether the CORE SUBJECT satisfies at least ONE explicit INCLUDE rule in Physics/Astronomy/Space/Math, Planetary-Scale Earth Science/Geology/Physical Climatology, Human History/Archaeology/Anthropology/Philosophy of Science (core eras/archaeology, OR wider history offering a fresh perspective on a major event or explaining impact on modern life/environment), or substantive AI/computing breakthroughs. If `is_excluded_life_science_or_psych` is true, `primary_subject_match` MUST be `false`. Write your reasoning FIRST in `match_reason` (quoting the exact INCLUDE category matched, or "None"), then set `primary_subject_match` (true/false).

5. complexity_reason & appropriate_complexity:
   Check the article against READER KNOWLEDGE, TOPIC SCOPE & COMPLEXITY CALIBRATION above. Reject dense specialist research papers, niche sub-field formalisms, academic historiography, or shallow pop-sci/photo-caption trivia. Concise, well-reported astronomy/physics discovery briefs ARE appropriate complexity as long as they explain a real scientific finding or engineering milestone rather than elementary textbook facts. Write your reasoning FIRST in `complexity_reason`, then set `appropriate_complexity` (true/false).

6. substance_reason & substance_score (1 to 10):
   Write your reasoning FIRST in `substance_reason`, then assign `substance_score` (integer 1 to 10) based on the genuine scientific, conceptual, or historical weight of the underlying subject—NOT raw essay word count:
   - 1-4: Any excluded biology/ecology/neuroscience/taxonomy topic, "everyday/domestic life" history trivia, elementary photo-caption blurbs (e.g. basic axial-tilt/APOD captions), photo galleries, quizzes, podcast promos, listicles, or book/TV/film reviews.
   - 5-6: Minor isolated curiosities/anecdotes (e.g. a single preserved fruit or minor routine update), incremental findings with little broad significance, or familiar surface-level historical summaries lacking a fresh perspective or modern-impact angle.
   - 7-8: Notable discoveries, astronomical observations, or major observatory/space-mission milestones in Physics, Astronomy/Space, or Planetary Earth Science (e.g. Hubble/JWST/ELT observations or milestones, exoplanet atmospheric stripping, major seismic/climate findings)—even when written as a concise magazine news brief—OR strong, substantive features, conceptual syntheses, and fresh-perspective/modern-impact historical deep dives in an included core domain.
   - 9-10: Landmark discovery, paradigm-shifting synthesis, or exceptional big-picture feature in a core interest area.

Return exactly {batch_len} evaluations, one for every article_index from 1 to {batch_len}.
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
        "output_file": "BBC_News_AI_Filtered.xml",
        "dedup_mode": "self",
        "dedup_models": STAGE2_MODELS
    },
    "google_blog_ai_filtered": {
        "title": "The Keyword | Google",
        "link": "https://blog.google",
        "description": "AI Filtered Google Blog Updates.",
        "image_url": "https://blog.google/static/blogv2/images/google-logo.png",
        "icon_url": "https://blog.google/favicon.ico",
        "output_file": "Google_Blog_AI_Filtered.xml",
        "dedup_mode": "none"
    },
    "google_blog_sports_filtered": {
        "title": "The Keyword | Google Sports & Health",
        "link": "https://blog.google",
        "description": "AI Filtered Google Blog Sports, Wearables & Health Metrics.",
        "image_url": "https://blog.google/static/blogv2/images/google-logo.png",
        "icon_url": "https://blog.google/favicon.ico",
        "output_file": "Google_Blog_Sports_Filtered.xml",
        "dedup_mode": "none"
    },
    "dcrainmaker_ai_filtered": {
        "title": "DC Rainmaker",
        "link": "https://www.dcrainmaker.com",
        "description": "AI Filtered DC Rainmaker Sports Tech & Wearable Updates.",
        "icon_url": "https://www.dcrainmaker.com/favicon.ico",
        "output_file": "DCRainmaker_AI_Filtered.xml",
        "dedup_mode": "none"
    },
    "the5krunner_ai_filtered": {
        "title": "the5krunner",
        "link": "https://the5krunner.com",
        "description": "AI Filtered The 5k Runner Sports Tech Updates.",
        "icon_url": "https://the5krunner.com/favicon.ico",
        "output_file": "The5KRunner_AI_Filtered.xml",
        "dedup_mode": "none"
    },
    "grassroots_running_ai_filtered": {
        "title": "Grassroots & Niche Running",
        "link": "https://lincoln149.alwaysdata.net/freshrss/",
        "description": "AI Filtered Niche, Grassroots, Ultra, and Non-Mainstream Distance Running News.",
        "icon_url": "https://lincoln149.alwaysdata.net/favicon.ico",
        "output_file": "Grassroots_Running_AI_Filtered.xml",
        "dedup_mode": "self",
        "dedup_models": STAGE1_MODELS
    },
    "glasgow_times_ai_filtered": {
        "title": "Glasgow Times",
        "link": "https://www.glasgowtimes.co.uk",
        "description": "AI Filtered Glasgow Times Local News, Running, and Science.",
        "icon_url": "https://www.glasgowtimes.co.uk/favicon.ico",
        "output_file": "Glasgow_Times_AI_Filtered.xml",
        "dedup_mode": "group",
        "dedup_group": "glasgow_local",
        "dedup_priority": 1,
        "dedup_reference_feeds": ["bbc_news_ai_filtered"],
        "dedup_models": STAGE2_MODELS
    },
    "glasgow_world_ai_filtered": {
        "title": "Glasgow World",
        "link": "https://www.glasgowworld.com",
        "description": "AI Filtered Glasgow World Local News, Running, and Science.",
        "icon_url": "https://www.glasgowworld.com/favicon.ico",
        "output_file": "Glasgow_World_AI_Filtered.xml",
        "dedup_mode": "group",
        "dedup_group": "glasgow_local",
        "dedup_priority": 2,
        "dedup_reference_feeds": ["bbc_news_ai_filtered"],
        "dedup_models": STAGE2_MODELS
    },
    "glasgow_live_ai_filtered": {
        "title": "Glasgow Live",
        "link": "https://www.glasgowlive.co.uk",
        "description": "AI Filtered Glasgow Live Local News, Running, and Science.",
        "icon_url": "https://www.glasgowlive.co.uk/favicon.ico",
        "output_file": "Glasgow_Live_AI_Filtered.xml",
        "dedup_mode": "group",
        "dedup_group": "glasgow_local",
        "dedup_priority": 3,
        "dedup_reference_feeds": ["bbc_news_ai_filtered"],
        "dedup_models": STAGE2_MODELS
    },
    "runabc_scotland_ai_filtered": {
        "title": "runABC Scotland News",
        "link": "https://runabc.co.uk",
        "description": "AI Filtered RunABC Scotland Local Events & Regional Athletics News.",
        "icon_url": "https://runabc.co.uk/favicon.ico",
        "output_file": "RunABC_Scotland_AI_Filtered.xml",
        "dedup_mode": "none"
    },
    "nautilus_ai_filtered": {
        "title": "Nautilus",
        "link": "https://nautil.us",
        "description": "AI Filtered Nautilus Physical Sciences, History & Philosophy Features.",
        "icon_url": "https://nautil.us/favicon.ico",
        "output_file": "Nautilus_AI_Filtered.xml",
        "dedup_mode": "none"
    },
    "historyextra_ai_filtered": {
        "title": "HistoryExtra",
        "link": "https://www.historyextra.com",
        "description": "AI Filtered HistoryExtra Deep-Dive History & Archaeology.",
        "icon_url": "https://www.historyextra.com/favicon.ico",
        "output_file": "HistoryExtra_AI_Filtered.xml",
        "dedup_mode": "none"
    },
    "knowable_ai_filtered": {
        "title": "Knowable Magazine",
        "link": "https://knowablemagazine.org",
        "description": "AI Filtered Knowable Magazine Physical Sciences, Earth Science & History.",
        "icon_url": "https://knowablemagazine.org/favicon.ico",
        "output_file": "Knowable_AI_Filtered.xml",
        "dedup_mode": "none"
    }
}

FRESHRSS_STRICT_URL = (
    (os.environ.get("FRESHRSS_STRICT_URL") or "").strip()
    or "https://lincoln149.alwaysdata.net/freshrss/api/query.php?user=lincoln149&t=3yPwwxjIWkQrUzb9j75NA3&f=rss"
)
FRESHRSS_RUNNING_URL = (
    (os.environ.get("FRESHRSS_RUNNING_URL") or "").strip()
    or "https://lincoln149.alwaysdata.net/freshrss/api/query.php?user=lincoln149&t=6TrLU045QITQgoovjyIbJW&f=rss"
)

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
        "urls": [FRESHRSS_STRICT_URL],
        "criteria_file": os.path.join(CRITERIA_DIR, "bbc_interests_strict.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "min_score": 7,
        "lookback_days": 1,
        "stage2_models": HIGH_REASONING_MODELS
    },
    {
        "name": "Grassroots Running Queue",
        "archive_key": "grassroots_running",
        "target_feed_id": "grassroots_running_ai_filtered",
        "urls": [FRESHRSS_RUNNING_URL],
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
            "https://www.glasgowtimes.co.uk/news/councils-politics/rss/",
            "https://www.glasgowtimes.co.uk/news/traffic-and-travel/rss/",
            "https://www.glasgowtimes.co.uk/news/glasgow-crime/rss/",
            "https://www.glasgowtimes.co.uk/your-area/rss/"
        ],
        "criteria_file": os.path.join(CRITERIA_DIR, "local_news.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": True,
        "reject_url_regex": GLASGOW_REJECT_URL_PATTERN,
        "reject_title_regex": GLASGOW_REJECT_TITLE_PATTERN,
        "min_score": 6,
        "batch_size": 6,
        "lookback_days": 1,
        "stage2_models": STAGE2_MODELS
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
        "requires_stage1": True,
        "reject_url_regex": GLASGOW_REJECT_URL_PATTERN,
        "reject_title_regex": GLASGOW_REJECT_TITLE_PATTERN,
        "min_score": 7,
        "batch_size": 6,
        "lookback_days": 1,
        "stage2_models": STAGE2_MODELS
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
        "requires_stage1": True,
        "reject_url_regex": GLASGOW_REJECT_URL_PATTERN,
        "reject_title_regex": GLASGOW_REJECT_TITLE_PATTERN,
        "min_score": 7,
        "batch_size": 6,
        "lookback_days": 1,
        "stage2_models": STAGE2_MODELS
    },
    {
        "name": "RunABC Scotland Queue",
        "archive_key": "runabc_scotland",
        "target_feed_id": "runabc_scotland_ai_filtered",
        "urls": ["https://runabc.co.uk/feeds/scotland-news"],
        "criteria_file": os.path.join(CRITERIA_DIR, "runabc_scotland.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "fulltext_prefilter_regex": RUNABC_LOCAL_PATTERN,
        "pending_min_batch": 1,
        "min_score": 5,
        "lookback_days": 1,
        "stage2_models": STAGE1_MODELS
    },
    {
        "name": "Google Blog Primary Queue",
        "archive_key": "google",
        "target_feed_id": "google_blog_ai_filtered",
        "secondary_sports_feed_id": "google_blog_sports_filtered",
        "urls": [
            "https://blog.google/products-and-platforms/products/google-health/rss/",
            "https://blog.google/innovation-and-ai/models-and-research/gemini-models/rss/",
            "https://blog.google/innovation-and-ai/products/gemini-app/rss/",
            "https://blog.google/products-and-platforms/platforms/android/rss/",
            "https://blog.google/products-and-platforms/devices/pixel/rss/",
            "https://blog.google/products-and-platforms/devices/google-nest/rss/"
        ],
        "criteria_file": os.path.join(CRITERIA_DIR, "google_blog.txt"),
        "template": GOOGLE_BLOG_PROMPT_TEMPLATE,
        "schema_class": "google_blog",
        "requires_stage1": False,
        "min_score": 6,
        "lookback_days": 1,
        "stage2_models": STAGE2_MODELS
    },
    {
        "name": "DC Rainmaker Queue",
        "archive_key": "dcrainmaker",
        "target_feed_id": "dcrainmaker_ai_filtered",
        "urls": ["https://www.dcrainmaker.com/feed"],
        "criteria_file": os.path.join(CRITERIA_DIR, "sports_tech.txt"),
        "template": STRICT_PROMPT_TEMPLATE,
        "requires_stage1": False,
        "pending_min_batch": 1,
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
        "pending_min_batch": 1,
        "min_score": 7,
        "lookback_days": 7,
        "stage2_models": STAGE2_MODELS
    },
    {
        "name": "Nautilus Magazine Queue",
        "archive_key": "nautilus",
        "target_feed_id": "nautilus_ai_filtered",
        "urls": ["https://nautil.us/feed/"],
        "criteria_file": os.path.join(CRITERIA_DIR, "science_magazines.txt"),
        "template": SCIENCE_MAGAZINES_PROMPT_TEMPLATE,
        "schema_class": "science_magazine",
        "requires_stage1": False,
        "reject_url_regex": MAGAZINE_REJECT_URL_PATTERN,
        "reject_title_regex": MAGAZINE_REJECT_TITLE_PATTERN,
        "pending_min_batch": 1,
        "batch_size": 6,
        "min_score": 7,
        "lookback_days": 7,
        "stage2_models": HIGH_REASONING_MODELS
    },
    {
        "name": "HistoryExtra Magazine Queue",
        "archive_key": "historyextra",
        "target_feed_id": "historyextra_ai_filtered",
        "urls": ["https://www.historyextra.com/feed/"],
        "criteria_file": os.path.join(CRITERIA_DIR, "science_magazines.txt"),
        "template": SCIENCE_MAGAZINES_PROMPT_TEMPLATE,
        "schema_class": "science_magazine",
        "requires_stage1": False,
        "reject_url_regex": MAGAZINE_REJECT_URL_PATTERN,
        "reject_title_regex": MAGAZINE_REJECT_TITLE_PATTERN,
        "pending_min_batch": 1,
        "batch_size": 6,
        "min_score": 7,
        "lookback_days": 7,
        "stage2_models": HIGH_REASONING_MODELS
    },
    {
        "name": "Knowable Magazine Queue",
        "archive_key": "knowable",
        "target_feed_id": "knowable_ai_filtered",
        "urls": ["https://knowablemagazine.org/rss"],
        "criteria_file": os.path.join(CRITERIA_DIR, "science_magazines.txt"),
        "template": SCIENCE_MAGAZINES_PROMPT_TEMPLATE,
        "schema_class": "science_magazine",
        "requires_stage1": False,
        "reject_url_regex": MAGAZINE_REJECT_URL_PATTERN,
        "reject_title_regex": MAGAZINE_REJECT_TITLE_PATTERN,
        "pending_min_batch": 1,
        "batch_size": 6,
        "min_score": 7,
        "lookback_days": 7,
        "stage2_models": HIGH_REASONING_MODELS
    }
]

# =========================================================================
# SCHEMA DEFINITIONS (EVIDENCE-FIRST & INDEX-BOUND)
# =========================================================================

class BroadArticleEvaluation(BaseModel):
    article_index: int
    reason: str
    matches_broad_interest: bool

class BroadBatchEvaluation(BaseModel):
    results: list[BroadArticleEvaluation]

class ArticleEvaluation(BaseModel):
    article_index: int
    exclusion_reason: str
    triggers_exclusion: bool
    match_reason: str
    primary_subject_match: bool
    complexity_reason: str
    appropriate_complexity: bool
    substance_reason: str
    substance_score: int

class BatchEvaluation(BaseModel):
    results: list[ArticleEvaluation]

class GoogleBlogArticleEvaluation(ArticleEvaluation):
    sports_health_reason: str
    is_sports_health: bool

class GoogleBlogBatchEvaluation(BaseModel):
    results: list[GoogleBlogArticleEvaluation]

class MagazineArticleEvaluation(BaseModel):
    article_index: int
    primary_discipline: str
    is_excluded_life_science_or_psych: bool
    exclusion_reason: str
    triggers_exclusion: bool
    match_reason: str
    primary_subject_match: bool
    complexity_reason: str
    appropriate_complexity: bool
    substance_reason: str
    substance_score: int

class MagazineBatchEvaluation(BaseModel):
    results: list[MagazineArticleEvaluation]

STAGE2_SCHEMA_CLASSES = {
    "google_blog": GoogleBlogBatchEvaluation,
    "science_magazine": MagazineBatchEvaluation,
}

class DuplicateGroup(BaseModel):
    reason: str
    duplicate_ids: list[str]

class DeduplicationResult(BaseModel):
    duplicate_groups: list[DuplicateGroup]

# =========================================================================
# GLOBAL STATE
# =========================================================================

key_states = {}
api_keys_list = []
persistent_key_usage = {}
scraped_url_cache = {}
unavailable_models = set()

# =========================================================================
# UTILITIES & ATOMIC PERSISTENCE
# =========================================================================

def get_key_fingerprint(key: str) -> str:
    """Returns a deterministic 16-character SHA-256 hash so raw secrets never touch disk."""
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
        with open(filepath, "r", encoding="utf-8") as f:
            return json.load(f)
    return default

def atomic_save_json(filepath, data):
    """Writes JSON to a temp file in the same directory and atomically replaces the target."""
    abs_path = os.path.abspath(filepath)
    parent_dir = os.path.dirname(abs_path) or "."
    os.makedirs(parent_dir, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=parent_dir, delete=False, suffix=".tmp"
        ) as tmp:
            json.dump(data, tmp, indent=2)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp_path = tmp.name
        os.replace(tmp_path, abs_path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise

def load_text(filepath):
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"Missing required criteria file: {filepath}")
    with open(filepath, "r", encoding="utf-8") as f:
        return f.read()

def strip_html_text(raw_html: str) -> str:
    if not raw_html:
        return ""
    unescaped = html_lib.unescape(str(raw_html))
    text = BeautifulSoup(unescaped, "html.parser").get_text(separator=" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()

def extract_embedded_full_text(entry) -> str:
    """Extracts cleaned multi-paragraph prose from RSS content/summary fields when embedded."""
    raw_chunks = []
    content_val = entry.get("content")
    if content_val:
        if isinstance(content_val, list):
            for c in content_val:
                if isinstance(c, dict) and c.get("value"):
                    raw_chunks.append(str(c["value"]))
                elif isinstance(c, str):
                    raw_chunks.append(c)
        elif isinstance(content_val, dict) and content_val.get("value"):
            raw_chunks.append(str(content_val["value"]))
        elif isinstance(content_val, str):
            raw_chunks.append(content_val)

    if not raw_chunks:
        fallback_val = entry.get("summary") or entry.get("description") or ""
        if isinstance(fallback_val, dict):
            fallback_val = fallback_val.get("value", "")
        if fallback_val:
            raw_chunks.append(str(fallback_val))

    if not raw_chunks:
        return ""

    combined_html = html_lib.unescape("\n".join(raw_chunks))
    soup = BeautifulSoup(combined_html, "html.parser")
    for tag in soup(["script", "style", "figure", "svg", "noscript", "iframe"]):
        tag.decompose()
    text = soup.get_text(separator="\n\n", strip=True)
    return re.sub(r"\n{3,}", "\n\n", text).strip()

def clean_article_url(url: str) -> str:
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url.strip())
    strip_params = {
        "fbclid", "gclid", "ref", "mc_cid", "mc_eid",
        "at_medium", "at_campaign", "ns_mchannel", "ns_source",
        "int_source", "ocid", "cmpid", "ito"
    }
    query_params = urllib.parse.parse_qsl(parsed.query)
    filtered = [
        (k, v) for k, v in query_params
        if not k.lower().startswith("utm_") and k.lower() not in strip_params
    ]
    clean_query = urllib.parse.urlencode(filtered)
    clean_path = parsed.path.rstrip("/") if parsed.path not in ("", "/") else parsed.path
    return urllib.parse.urlunparse((
        parsed.scheme.lower(),
        parsed.netloc.lower(),
        clean_path,
        parsed.params,
        clean_query,
        ""
    ))

def parse_entry_datetime(entry) -> datetime | None:
    """Parses RSS entry publication date safely, preferring feedparser's UTC struct_time and UK BST fallback."""
    for struct_key in ("published_parsed", "updated_parsed"):
        st = entry.get(struct_key)
        if st:
            try:
                return datetime(*st[:6], tzinfo=timezone.utc)
            except Exception:
                pass
    pub_str = entry.get("published") or entry.get("updated")
    return parse_date_string(pub_str)

def parse_date_string(date_str: str) -> datetime | None:
    if not date_str:
        return None
    try:
        dt = date_parser.parse(date_str, tzinfos=UK_TZINFOS)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None

def archive_article(archive_set: dict, art_id: str, clean_link: str, title: str, ts: float):
    if art_id:
        archive_set[str(art_id)] = ts
    if clean_link:
        archive_set[clean_link] = ts
    clean_title = (title or "").strip()
    if len(clean_title) >= MIN_ARCHIVE_TITLE_LEN:
        archive_set[clean_title] = ts

def is_archived(archive_set: dict, art_id: str, clean_link: str, title: str) -> bool:
    if art_id and str(art_id) in archive_set:
        return True
    if clean_link and clean_link in archive_set:
        return True
    clean_title = (title or "").strip()
    if len(clean_title) >= MIN_ARCHIVE_TITLE_LEN and clean_title in archive_set:
        return True
    return False

def format_article_for_stage1(idx: int, art: dict) -> str:
    """Formats an article for Title + URL-path Stage 1 triage (zero RSS summary reliance)."""
    link = art.get("clean_link") or art.get("link", "")
    domain = "Unknown"
    url_path = ""
    if link:
        try:
            parsed = urllib.parse.urlparse(link)
            netloc = parsed.netloc.lower()
            if netloc.startswith("www."):
                netloc = netloc[4:]
            if netloc:
                domain = netloc
            url_path = parsed.path or "/"
        except Exception:
            pass

    return (
        f"--- Article {idx + 1} ---\n"
        f"Source: {domain}\n"
        f"URL Path: {url_path}\n"
        f"Title: {art.get('title', 'No Title')}\n"
        f"Published: {art.get('published', 'Unknown')}\n\n"
    )

def format_article_for_stage2(idx: int, art: dict, max_chars: int = MAX_PROMPT_CONTENT_CHARS) -> str:
    """Formats an article for Stage 2 evaluation using verified full text only."""
    link = art.get("clean_link") or art.get("link", "")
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

    content = art.get("cached_full_text", "").strip()
    if len(content) > max_chars:
        content = content[:max_chars] + "\n...[truncated]..."

    return (
        f"--- Article {idx + 1} ---\n"
        f"Source: {domain}\n"
        f"Title: {art.get('title', 'No Title')}\n"
        f"Published: {art.get('published', 'Unknown')}\n"
        f"Full Text:\n{content}\n\n"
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
    atomic_save_json(filepath, pruned)

def save_pending_queues(filepath, pending_queues):
    """Persists buffered articles to disk without bloating git with scraped full-page bodies."""
    cleaned = {}
    cutoff_ts = time.time() - ARCHIVE_TTL_SECONDS
    for key, items in pending_queues.items():
        cleaned_items = []
        for art in items:
            if art.get("first_seen_ts", time.time()) <= cutoff_ts:
                continue
            item_copy = {}
            for k, v in art.items():
                if k == "cached_full_text":
                    if art.get("from_embedded_feed") and v:
                        item_copy[k] = v[:MAX_PROMPT_CONTENT_CHARS]
                else:
                    item_copy[k] = v
            cleaned_items.append(item_copy)
        cleaned[key] = cleaned_items
    atomic_save_json(filepath, cleaned)

def persist_all_state(archive_data, proxy_db, pending_queues, feed_health):
    """Atomic checkpoint called after every pipeline so mid-run crashes never lose progress."""
    save_and_prune_archive(ARCHIVE_FILE, archive_data)
    atomic_save_json(PROXY_DB_FILE, proxy_db)
    save_pending_queues(PENDING_QUEUE_FILE, pending_queues)
    atomic_save_json(FEED_HEALTH_FILE, feed_health)

def select_pending_batch(queue, batch_size, min_batch, max_wait_seconds, now_ts):
    """
    Splits a pending queue (oldest first) into:
    - to_process: articles ready to evaluate now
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
        atomic_save_json(KEY_USAGE_FILE, persistent_key_usage)
    else:
        persistent_key_usage = raw

def record_key_success(key: str, model: str):
    global persistent_key_usage
    today_pt = get_pacific_date()
    if persistent_key_usage.get("date") != today_pt:
        persistent_key_usage = {"date": today_pt, "keys": {}}

    key_fp = get_key_fingerprint(key)
    k_data = persistent_key_usage["keys"].setdefault(key_fp, {})
    m_data = k_data.setdefault(model, {"daily_requests": 0, "exhausted": False})
    m_data["daily_requests"] += 1
    atomic_save_json(KEY_USAGE_FILE, persistent_key_usage)

def mark_key_daily_exhausted(key: str, model: str):
    global persistent_key_usage
    today_pt = get_pacific_date()
    if persistent_key_usage.get("date") != today_pt:
        persistent_key_usage = {"date": today_pt, "keys": {}}

    key_fp = get_key_fingerprint(key)
    k_data = persistent_key_usage["keys"].setdefault(key_fp, {})
    m_data = k_data.setdefault(model, {"daily_requests": 0, "exhausted": False})
    m_data["exhausted"] = True
    atomic_save_json(KEY_USAGE_FILE, persistent_key_usage)

def mark_model_globally_unavailable(model: str):
    """Marks a 404/retired model unavailable across all keys immediately to prevent wasted retries."""
    unavailable_models.add(model)
    for k in api_keys_list:
        state_id = f"{model}_{k}"
        if state_id in key_states:
            key_states[state_id]["status"] = "exhausted"
        mark_key_daily_exhausted(k, model)

def is_valid_article_item(entry):
    link = entry.get("link", "").lower()
    title = entry.get("title", "").lower().strip()

    if any(media in link for media in ["/sounds/play/", "/videos/", "/iplayer/", "/podcasts/", "/quiz/", "/sponsored/"]):
        return False
    if title.startswith(("watch:", "video:", "podcast:", "audio:", "quiz:", "sponsored:")):
        return False

    tags = [
        str(t.get("term", "")).lower().strip()
        for t in entry.get("tags", [])
        if isinstance(t, dict) and t.get("term")
    ]
    if any(tag in {"deals", "deal", "discount", "watch faces", "watchface", "sponsored", "advertorial"} for tag in tags):
        return False

    summary_text = strip_html_text(entry.get("summary") or entry.get("description") or "")
    if SPONSORED_PATTERN.search(title) or SPONSORED_PATTERN.search(summary_text[:300]):
        return False

    return True

def extract_image_from_entry(entry):
    """Extracts thumbnail or featured image from standard RSS/Atom tags or embedded HTML."""
    if "media_thumbnail" in entry and entry.media_thumbnail:
        for thumb in entry.media_thumbnail:
            if isinstance(thumb, dict) and (thumb.get("url") or thumb.get("href")):
                return thumb.get("url") or thumb.get("href")

    if "media_content" in entry and entry.media_content:
        for media in entry.media_content:
            if isinstance(media, dict):
                url = media.get("url") or media.get("href")
                if url:
                    return url

    if "enclosures" in entry and entry.enclosures:
        for enc in entry.enclosures:
            if isinstance(enc, dict):
                url = enc.get("href") or enc.get("url")
                if url:
                    return url

    if "links" in entry and entry.links:
        for lk in entry.links:
            if isinstance(lk, dict):
                url = lk.get("href") or lk.get("url")
                rel = lk.get("rel", "").lower()
                lk_type = lk.get("type", "").lower()
                if url and (
                    rel == "enclosure"
                    or "image" in lk_type
                    or any(ext in url.lower() for ext in [".jpg", ".jpeg", ".png", ".webp", ".gif"])
                ):
                    return url

    if "image" in entry:
        img = entry.get("image")
        if isinstance(img, dict) and (img.get("href") or img.get("url")):
            return img.get("href") or img.get("url")
        elif isinstance(img, str) and img.startswith("http"):
            return img

    for field in ["summary", "description", "content"]:
        raw_val = entry.get(field)
        if raw_val:
            if isinstance(raw_val, list):
                raw_html = "".join([c.get("value", "") if isinstance(c, dict) else str(c) for c in raw_val])
            elif isinstance(raw_val, dict):
                raw_html = raw_val.get("value", "")
            else:
                raw_html = str(raw_val)

            unescaped = html_lib.unescape(raw_html)
            if "<img" in unescaped.lower():
                try:
                    soup = BeautifulSoup(unescaped, "html.parser")
                    img_tag = soup.find("img")
                    if img_tag:
                        src = img_tag.get("src") or img_tag.get("data-src") or img_tag.get("data-original")
                        if src and src.startswith("http"):
                            return src
                except Exception:
                    pass

    return ""

def fetch_rss_feed(url: str, feed_health: dict):
    """
    Fetches an RSS/Atom feed using conditional GET (ETag / Last-Modified),
    records health metrics, detects permanent redirects, and warns on malformed feeds.
    Returns (parsed_feed_or_None, status_str).
    """
    url = (url or "").strip()
    if not url:
        print("  [Feed Error] Skipping empty feed URL.", flush=True)
        return None, "error"

    meta = feed_health.setdefault(url, {
        "etag": None,
        "last_modified": None,
        "consecutive_failures": 0,
        "last_status": None,
        "last_ok_utc": None,
        "last_error": None
    })

    headers = {"User-Agent": USER_AGENT}
    if meta.get("etag"):
        headers["If-None-Match"] = meta["etag"]
    if meta.get("last_modified"):
        headers["If-Modified-Since"] = meta["last_modified"]

    now_iso = datetime.now(timezone.utc).isoformat()

    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as response:
            final_url = response.geturl()
            if final_url and clean_article_url(final_url) != clean_article_url(url):
                print(f"  [Feed Redirect] {url} -> {final_url}", flush=True)

            raw_bytes = response.read()
            etag = response.headers.get("ETag")
            last_mod = response.headers.get("Last-Modified")
            if etag:
                meta["etag"] = etag
            if last_mod:
                meta["last_modified"] = last_mod

            parsed = feedparser.parse(raw_bytes)
            if parsed.bozo and not parsed.entries:
                err_txt = str(getattr(parsed, "bozo_exception", "malformed XML or HTML challenge"))
                meta["consecutive_failures"] = meta.get("consecutive_failures", 0) + 1
                meta["last_status"] = "bozo_empty"
                meta["last_error"] = err_txt
                print(f"  [Feed Error] Malformed/empty feed from {url}: {err_txt}", flush=True)
                return None, "bozo_empty"

            meta["consecutive_failures"] = 0
            meta["last_status"] = 200
            meta["last_ok_utc"] = now_iso
            meta["last_error"] = None
            return parsed, "ok"

    except urllib.error.HTTPError as e:
        if e.code == 304:
            meta["consecutive_failures"] = 0
            meta["last_status"] = 304
            meta["last_ok_utc"] = now_iso
            meta["last_error"] = None
            print(f"  [Feed 304] Unchanged since last check: {url}", flush=True)
            return None, "not_modified"
        meta["consecutive_failures"] = meta.get("consecutive_failures", 0) + 1
        meta["last_status"] = e.code
        meta["last_error"] = f"HTTP {e.code}: {e.reason}"
        print(f"  [Feed Error] HTTP {e.code} fetching {url}: {e.reason}", flush=True)
        return None, "error"
    except Exception as e:
        meta["consecutive_failures"] = meta.get("consecutive_failures", 0) + 1
        meta["last_status"] = "exception"
        meta["last_error"] = str(e)
        print(f"  [Feed Error] Failed to fetch {url}: {e}", flush=True)
        return None, "error"

def extract_page_image(soup: BeautifulSoup, base_url: str) -> str:
    page_image = ""
    og_img = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "og:image"})
    if og_img and og_img.get("content"):
        page_image = og_img.get("content").strip()

    if not page_image:
        tw_img = soup.find("meta", attrs={"name": "twitter:image"}) or soup.find("meta", property="twitter:image")
        if tw_img and tw_img.get("content"):
            page_image = tw_img.get("content").strip()

    if not page_image:
        link_img = soup.find("link", rel="image_src")
        if link_img and link_img.get("href"):
            page_image = link_img.get("href").strip()

    if not page_image:
        for img in soup.find_all("img"):
            src = img.get("src") or img.get("data-src")
            if src and not any(skip in src.lower() for skip in ["logo", "icon", "spinner", "avatar", "ad", "pixel"]):
                page_image = src.strip()
                break

    if page_image:
        page_image = urllib.parse.urljoin(base_url, page_image)
    return page_image

def fetch_article_details(url: str) -> tuple[str, str, str]:
    """
    Fetches webpage, extracts clean main-article prose via trafilatura (with BeautifulSoup fallback),
    and extracts OpenGraph/Twitter thumbnail.
    Returns (text, page_image, status) where status is 'ok', 'transient_error', or 'permanent_error'.
    """
    url = (url or "").strip()
    if not url:
        return "", "", "permanent_error"
    if url in scraped_url_cache:
        return scraped_url_cache[url]

    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=12) as response:
            charset = response.headers.get_content_charset() or "utf-8"
            html_bytes = response.read()
            final_url = response.geturl() or url

        html_str = html_bytes.decode(charset, errors="replace")
        soup = BeautifulSoup(html_str, "html.parser")
        page_image = extract_page_image(soup, final_url)

        text = ""
        if trafilatura is not None:
            try:
                extracted = trafilatura.extract(
                    html_str,
                    url=final_url,
                    include_comments=False,
                    include_tables=False,
                    no_fallback=False,
                    favor_precision=True
                )
                if extracted:
                    text = extracted.strip()
            except Exception as te:
                print(f"  [Scrape Warn] trafilatura failed on {url}: {te}", flush=True)

        if len(text) < MIN_SCRAPED_CHARS:
            for tag in soup(["script", "style", "header", "footer", "nav", "aside", "form", "figure", "picture", "svg", "noscript"]):
                tag.decompose()
            main_content = soup.find("article") or soup.find("main") or soup.find("body")
            if main_content:
                fallback_text = main_content.get_text(separator="\n\n", strip=True)
                if len(fallback_text) > len(text):
                    text = fallback_text

        status = "ok" if len(text) >= MIN_SCRAPED_CHARS else "transient_error"
        scraped_url_cache[url] = (text, page_image, status)
        return text, page_image, status

    except urllib.error.HTTPError as e:
        status = "permanent_error" if e.code in (404, 410) else "transient_error"
        print(f"  [Scrape {status}] HTTP {e.code} for {url}", flush=True)
        scraped_url_cache[url] = ("", "", status)
        return "", "", status
    except Exception as e:
        print(f"  [Scrape transient_error] {url}: {e}", flush=True)
        scraped_url_cache[url] = ("", "", "transient_error")
        return "", "", "transient_error"

def make_dedup_excerpt(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    return clean[:DEDUP_EXCERPT_CHARS]

# =========================================================================
# GEMINI API EXECUTION ENGINE (PER-MODEL INDEPENDENT POOL)
# =========================================================================

def get_available_key(model, estimated_tokens):
    """Picks the least-used non-exhausted key for this specific model using hashed fingerprints."""
    global key_states, api_keys_list, persistent_key_usage
    if model in unavailable_models:
        return None, None, -1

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
                "requests": [],
                "tokens": [],
                "status": "exhausted" if is_exhausted else "active",
                "cooldown_until": 0,
                "consecutive_generic_429s": 0,
                "daily_requests": daily_reqs
            }

    sorted_keys = sorted(
        api_keys_list,
        key=lambda k: (
            key_states[f"{model}_{k}"]["status"] == "exhausted",
            key_states[f"{model}_{k}"]["daily_requests"]
        )
    )

    min_wait_time = float("inf")
    all_exhausted = True

    for key in sorted_keys:
        state_id = f"{model}_{key}"
        state = key_states[state_id]

        if state["status"] == "exhausted":
            continue

        all_exhausted = False

        state["requests"] = [ts for ts in state["requests"] if ts > minute_ago]
        state["tokens"] = [t for t in state["tokens"] if t["ts"] > minute_ago]

        if now < state["cooldown_until"]:
            wait = state["cooldown_until"] - now
            if wait < min_wait_time:
                min_wait_time = wait
            continue

        current_rpm = len(state["requests"])
        current_tpm = sum(t["count"] for t in state["tokens"])

        if current_rpm < limits["rpm"] and (current_tpm + estimated_tokens) < limits["tpm"]:
            return key, state, 0
        else:
            wait = 60000
            if current_rpm >= limits["rpm"] and len(state["requests"]) > 0:
                wait = (state["requests"][0] + 60000) - now
            elif len(state["tokens"]) > 0:
                wait = (state["tokens"][0]["ts"] + 60000) - now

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
            print(f"[Rate Limit Pause] Local limits reached for model {model}. Pausing for {int(wait_time / 1000)}s...", flush=True)
            time.sleep(wait_time / 1000.0)
            continue

        client = genai.Client(api_key=key)
        now_ms = time.time() * 1000
        state["requests"].append(now_ms)
        state["tokens"].append({"ts": now_ms, "count": estimated_tokens})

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
                state["consecutive_generic_429s"] = 0
                state["daily_requests"] += 1
                record_key_success(key, model)
                return response.parsed
            else:
                raise Exception("API_EMPTY_RESPONSE")

        except Exception as e:
            error_msg = str(e).lower()
            now_ms = time.time() * 1000
            key_fp = get_key_fingerprint(key)[:8]

            if "404" in error_msg or "not_found" in error_msg:
                mark_model_globally_unavailable(model)
                print(f"[Model Unavailable] 404 on model {model}. Disabled globally across all keys.", flush=True)
                continue

            if "429" in error_msg or "quota" in error_msg or "resource exhausted" in error_msg:
                if "perday" in error_msg or ("freetier" in error_msg and "day" in error_msg):
                    state["status"] = "exhausted"
                    mark_key_daily_exhausted(key, model)
                    print(f"[Quota Exhausted] Daily RPD limit reached for model {model} (Key {key_fp}). Disabled for this model.", flush=True)
                    continue
                elif "perminute" in error_msg or "rpm" in error_msg:
                    state["cooldown_until"] = now_ms + 20000
                    print(f"[Rate Limit] RPM exceeded on model {model} (Key {key_fp}). Cooldown 20s; rotating key.", flush=True)
                    continue
                else:
                    state["consecutive_generic_429s"] += 1
                    cooldown_ms = min(60000 * state["consecutive_generic_429s"], 300000)
                    state["cooldown_until"] = now_ms + cooldown_ms
                    print(f"[Rate Limit Hit] Generic 429 on model {model} (Key {key_fp}). Cooldown {cooldown_ms / 1000:.0f}s; rotating key.", flush=True)
                    continue

            if any(code in error_msg for code in ["500", "502", "503", "504"]):
                raise Exception("API_SERVER_ERROR")

            raise e

def evaluate_batch(prompt, expected_count, models_to_try, schema_class):
    """Calls Gemini and enforces strict 1..N article_index binding."""
    expected_indices = set(range(1, expected_count + 1))

    for model in models_to_try:
        attempts = 0
        max_attempts = 3

        while attempts < max_attempts:
            try:
                parsed = execute_with_retry(model, prompt, schema_class)
                items = getattr(parsed, "results", None) or []
                if len(items) != expected_count:
                    raise Exception(f"API_INDEX_MISMATCH: returned {len(items)} results, expected {expected_count}")

                by_index = {item.article_index: item for item in items}
                if set(by_index.keys()) != expected_indices:
                    raise Exception(
                        f"API_INDEX_MISMATCH: returned indices {sorted(by_index.keys())}, expected 1..{expected_count}"
                    )

                ordered = [by_index[i] for i in range(1, expected_count + 1)]
                for item in ordered:
                    if hasattr(item, "substance_score"):
                        item.substance_score = max(1, min(10, int(item.substance_score)))
                return ordered, model

            except Exception as err:
                err_msg = str(err)

                if err_msg == "ALL_KEYS_EXHAUSTED":
                    print(f"[Fallback] All keys exhausted for model {model}. Pivoting to next model.", flush=True)
                    break

                if any(tag in err_msg for tag in ("API_SERVER_ERROR", "API_EMPTY_RESPONSE", "API_INDEX_MISMATCH")):
                    attempts += 1
                    if attempts < max_attempts:
                        wait_time = 2000 * (2 ** attempts)
                        print(f"[Retry] Model {model} issue ({err_msg}). Backing off {wait_time}ms...", flush=True)
                        time.sleep(wait_time / 1000.0)
                else:
                    print(f"[Fatal] Model {model} unrecoverable error: {err_msg}. Skipping model.", flush=True)
                    break

    print("All models and keys exhausted for this batch.", flush=True)
    return None, None

# =========================================================================
# SHARED SEMANTIC DEDUPLICATION (WITH FRESHRSS PUBLISHED-ITEM LOCKING)
# =========================================================================

def get_pub_time(article: dict) -> datetime:
    dt = parse_date_string(article.get("published", ""))
    return dt if dt is not None else datetime.min.replace(tzinfo=timezone.utc)

def get_article_dedup_snippet(art: dict) -> str:
    excerpt = (art.get("dedup_excerpt") or "").strip()
    if excerpt:
        return excerpt[:DEDUP_EXCERPT_CHARS]
    return strip_html_text(art.get("description", ""))[:DEDUP_EXCERPT_CHARS]

def run_grouped_deduplication(
    group_label: str,
    member_feed_ids: list[str],
    reference_feed_ids: list[str],
    proxy_db: dict,
    eval_models: list[str],
    now_utc: datetime
):
    """
    Runs safe cluster-based semantic deduplication across one or more feeds.
    - Locked items (already delivered to FreshRSS in a prior run, or in read-only reference feeds)
      are NEVER removed.
    - If a new item duplicates a locked item, the new item is dropped before XML generation.
    - If multiple new items duplicate each other in the same run, the highest-priority feed
      (then highest substance_score, then earliest pub date) survives.
    - Items not placed in any duplicate cluster are kept automatically.
    """
    cutoff_utc = now_utc - timedelta(hours=DEDUP_WINDOW_HOURS)

    candidates = []
    for fid in member_feed_ids:
        priority = OUTPUT_FEEDS[fid].get("dedup_priority", 99)
        for art in proxy_db.get(fid, {}).get("articles", []):
            pub_dt = get_pub_time(art)
            is_new = not art.get("published_to_rss", True)
            if is_new or pub_dt >= cutoff_utc:
                candidates.append({
                    "feed_id": fid,
                    "article": art,
                    "is_locked": not is_new,
                    "is_reference": False,
                    "priority": priority,
                    "pub_dt": pub_dt
                })

    if len(candidates) <= 1 and not reference_feed_ids:
        return

    candidates.sort(key=lambda c: c["pub_dt"], reverse=True)
    candidates = candidates[:MAX_DEDUP_ARTICLES]

    ref_items = []
    for ref_fid in reference_feed_ids:
        for art in proxy_db.get(ref_fid, {}).get("articles", []):
            pub_dt = get_pub_time(art)
            if pub_dt >= cutoff_utc:
                ref_items.append({
                    "feed_id": ref_fid,
                    "article": art,
                    "is_locked": True,
                    "is_reference": True,
                    "priority": 0,
                    "pub_dt": pub_dt
                })
    ref_items.sort(key=lambda c: c["pub_dt"], reverse=True)
    ref_items = ref_items[:MAX_REFERENCE_DEDUP_ARTICLES]

    all_items = candidates + ref_items
    if len(all_items) <= 1 or not any(not item["is_locked"] for item in all_items):
        return

    print(
        f"--- Running Semantic Deduplication [{group_label}] on "
        f"{len(candidates)} group articles + {len(ref_items)} locked reference articles ---",
        flush=True
    )

    token_map = {}
    prompt = (
        "You are a strict news editor detecting duplicate coverage across news feeds.\n"
        "Review the articles below. ONLY group articles that report on the EXACT SAME underlying news event or story "
        "(even if headlines or outlets differ). Do NOT group distinct developments or separate stories on a broad theme.\n"
        "Return a JSON object containing `duplicate_groups`: a list of clusters, where each cluster has a brief `reason` "
        "and `duplicate_ids` (the list of 2 or more IDs like 'D1', 'D4' covering that identical story).\n"
        "If there are no duplicates, return an empty list for `duplicate_groups`.\n\n"
    )

    for idx, item in enumerate(all_items, start=1):
        token = f"D{idx}"
        token_map[token] = item
        art = item["article"]
        snippet = get_article_dedup_snippet(art)
        prompt += (
            f"[ID: {token}] Source: {item['feed_id']} | Title: {art.get('title', '')}\n"
            f"Excerpt: {snippet}\n\n"
        )

    result = None
    used_model = None
    for model in eval_models:
        try:
            result = execute_with_retry(model, prompt, DeduplicationResult)
            used_model = model
            break
        except Exception as e:
            print(f"[Deduplication] Model {model} failed: {e}. Trying next...", flush=True)

    if not result or not hasattr(result, "duplicate_groups"):
        print(f"[Deduplication] All models failed for [{group_label}]. Keeping all articles.", flush=True)
        return

    articles_to_drop_by_feed = {fid: set() for fid in member_feed_ids}
    dropped_tokens = set()

    for grp in result.duplicate_groups:
        valid_tokens = [t for t in grp.duplicate_ids if t in token_map]
        valid_tokens = list(dict.fromkeys(valid_tokens))
        if len(valid_tokens) < 2:
            continue

        locked_tokens = [t for t in valid_tokens if token_map[t]["is_locked"]]
        unlocked_tokens = [t for t in valid_tokens if not token_map[t]["is_locked"] and t not in dropped_tokens]

        if not unlocked_tokens:
            continue

        if locked_tokens:
            winner_token = locked_tokens[0]
            losers = unlocked_tokens
        else:
            surviving_pool = [t for t in valid_tokens if t not in dropped_tokens]
            if len(surviving_pool) < 2:
                continue
            surviving_pool.sort(
                key=lambda t: (
                    token_map[t]["priority"],
                    -int(token_map[t]["article"].get("substance_score", 0)),
                    token_map[t]["pub_dt"]
                )
            )
            winner_token = surviving_pool[0]
            losers = surviving_pool[1:]

        winner = token_map[winner_token]
        for lt in losers:
            loser = token_map[lt]
            if loser["is_locked"] or loser["is_reference"]:
                continue
            dropped_tokens.add(lt)
            articles_to_drop_by_feed[loser["feed_id"]].add(id(loser["article"]))
            print(
                f"  -> [Dedup DROP] [{loser['feed_id']}] \"{loser['article'].get('title')}\" "
                f"(duplicate of [{winner['feed_id']}] \"{winner['article'].get('title')}\" | {grp.reason})",
                flush=True
            )

    total_dropped = 0
    for fid, drop_obj_ids in articles_to_drop_by_feed.items():
        if drop_obj_ids:
            before = len(proxy_db[fid]["articles"])
            proxy_db[fid]["articles"] = [
                art for art in proxy_db[fid]["articles"] if id(art) not in drop_obj_ids
            ]
            total_dropped += before - len(proxy_db[fid]["articles"])

    print(
        f"[Deduplication] [{group_label}] Complete via {used_model}: dropped {total_dropped} duplicate article(s).",
        flush=True
    )

# =========================================================================
# STAGE 2 SCRAPING HELPER (WITH EMBEDDED FULL-TEXT & RE-QUEUEING FALLBACK)
# =========================================================================

def scrape_articles_for_stage2(articles: list[dict], archive_set: dict, now_ts: float, stats: dict):
    """
    Prepares full article text for Stage 2:
    - Uses full embedded RSS content immediately when >= EMBEDDED_FULLTEXT_MIN_CHARS.
    - Otherwise scrapes webpage via trafilatura, falling back to embedded RSS text (>= MIN_SCRAPED_CHARS)
      or re-queueing up to MAX_SCRAPE_RETRIES on transient scrape failures.
    """
    ready = []
    requeued = []

    for art in articles:
        link = art.get("clean_link") or art.get("link", "")
        art_title = art.get("title", "").strip()
        art_id = str(art.get("id", link))

        if art.get("cached_full_text") and len(art["cached_full_text"]) >= MIN_SCRAPED_CHARS:
            if art.get("from_embedded_feed"):
                stats["embedded_used"] += 1
            ready.append(art)
            continue

        text, page_img, status = fetch_article_details(link)
        if page_img and not art.get("image_url"):
            art["image_url"] = page_img

        if status == "ok":
            art["cached_full_text"] = text
            ready.append(art)
            continue

        fallback_text = (art.get("embedded_fallback_text") or "").strip()
        if len(fallback_text) >= MIN_SCRAPED_CHARS:
            art["cached_full_text"] = fallback_text
            stats["embedded_used"] += 1
            ready.append(art)
            print(f"  -> [Scrape Fallback -> Embedded RSS Text] {art_title}", flush=True)
            continue

        if status == "permanent_error":
            archive_article(archive_set, art_id, art.get("clean_link", ""), art_title, now_ts)
            stats["scrape_abandoned"] += 1
            print(f"  -> [Scrape Abandoned - Permanent] {art_title}", flush=True)
        else:
            attempts = int(art.get("scrape_attempts", 0)) + 1
            art["scrape_attempts"] = attempts
            if attempts < MAX_SCRAPE_RETRIES:
                requeued.append(art)
                stats["scrape_requeued"] += 1
                print(
                    f"  -> [Scrape Re-queued ({attempts}/{MAX_SCRAPE_RETRIES})] {art_title}",
                    flush=True
                )
            else:
                archive_article(archive_set, art_id, art.get("clean_link", ""), art_title, now_ts)
                stats["scrape_abandoned"] += 1
                print(
                    f"  -> [Scrape Abandoned after {attempts} attempts] {art_title}",
                    flush=True
                )

    return ready, requeued

def should_accept_evaluation(eval_result, min_score: int) -> bool:
    """Enforces Stage 2 acceptance gates, including the hard discipline reject for science/history magazines."""
    is_excluded_discipline = bool(getattr(eval_result, "is_excluded_life_science_or_psych", False))
    return (
        (not is_excluded_discipline)
        and (not eval_result.triggers_exclusion)
        and eval_result.primary_subject_match
        and eval_result.appropriate_complexity
        and (eval_result.substance_score >= min_score)
    )

# =========================================================================
# MAIN EXECUTION PIPELINE
# =========================================================================

def main():
    global api_keys_list
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    broad_interests_text = load_text(BROAD_CRITERIA_FILE)
    sports_tech_criteria_text = load_text(SPORTS_TECH_CRITERIA_FILE)

    keys_env = os.environ.get("GEMINI_API_KEY", "")
    api_keys_list = [k.strip() for k in keys_env.split(",") if k.strip()]
    if not api_keys_list:
        raise ValueError("No API keys found in the GEMINI_API_KEY environment variable.")

    init_key_usage_tracker()
    archive_data = load_and_migrate_archive(ARCHIVE_FILE)
    proxy_db = load_json(PROXY_DB_FILE, {})
    pending_queues = load_json(PENDING_QUEUE_FILE, {})
    feed_health = load_json(FEED_HEALTH_FILE, {})

    for feed_id, meta in OUTPUT_FEEDS.items():
        if feed_id not in proxy_db:
            proxy_db[feed_id] = {
                "title": meta["title"],
                "link": meta["link"],
                "description": meta["description"],
                "output_file": meta["output_file"],
                "articles": []
            }
            if "image_url" in meta:
                proxy_db[feed_id]["image_url"] = meta["image_url"]
            if "icon_url" in meta:
                proxy_db[feed_id]["icon_url"] = meta["icon_url"]
        else:
            for prop in ["title", "link", "description", "image_url", "icon_url", "output_file"]:
                if prop in meta:
                    proxy_db[feed_id][prop] = meta[prop]

        # Backfill published_to_rss=True on pre-existing articles so FreshRSS stability is preserved
        for art in proxy_db[feed_id].get("articles", []):
            if "published_to_rss" not in art:
                art["published_to_rss"] = True

    # Backfill missing thumbnails once per stored article
    print("--- Checking & Repairing Existing Feed Thumbnails ---", flush=True)
    for feed_id, feed_data in proxy_db.items():
        for art in feed_data.get("articles", []):
            if not art.get("image_url") and not art.get("thumbnail_checked"):
                art_link = art.get("clean_link") or art.get("link", "")
                if art_link:
                    text, page_img, status = fetch_article_details(art_link)
                    if page_img:
                        art["image_url"] = page_img
                        print(f"[Backfilled Thumbnail] [{feed_id}] -> {art.get('title')}", flush=True)
                    if status == "ok" and not art.get("dedup_excerpt"):
                        art["dedup_excerpt"] = make_dedup_excerpt(text)
                art["thumbnail_checked"] = True

    now_utc = datetime.now(timezone.utc)
    now_ts = time.time()
    new_articles_per_feed = {feed_id: 0 for feed_id in OUTPUT_FEEDS}
    pipeline_summaries = []

    print("--- Starting Pipeline Ingestion, Buffering & Filtering ---", flush=True)

    for pipeline in PIPELINES:
        archive_key = pipeline["archive_key"]
        target_feed_id = pipeline["target_feed_id"]
        secondary_sports_feed_id = pipeline.get("secondary_sports_feed_id")
        reject_url_regex = pipeline.get("reject_url_regex")
        reject_title_regex = pipeline.get("reject_title_regex")
        fulltext_prefilter_regex = pipeline.get("fulltext_prefilter_regex")
        batch_size = pipeline.get("batch_size", BATCH_SIZE)
        min_score = pipeline.get("min_score", 6)
        min_batch = pipeline.get("pending_min_batch", PENDING_MIN_BATCH)
        max_wait_seconds = pipeline.get("pending_max_wait_seconds", PENDING_MAX_WAIT_SECONDS)
        requires_stage1 = pipeline.get("requires_stage1", False)

        stats = {
            "name": pipeline["name"],
            "ingested": 0,
            "prefilter_rejected": 0,
            "s1_pass": 0,
            "s1_reject": 0,
            "embedded_used": 0,
            "scrape_requeued": 0,
            "scrape_abandoned": 0,
            "s2_accepted": 0,
            "s2_rejected": 0,
            "buffered_end": 0
        }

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
            if is_archived(archive_set, item_id, item_link, item_title):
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

        for url in pipeline["urls"]:
            print(f"Fetching [{pipeline['name']}]: {url}", flush=True)
            parsed, fetch_status = fetch_rss_feed(url, feed_health)
            if fetch_status != "ok" or parsed is None:
                continue

            if hasattr(parsed, "feed") and target_feed_id in proxy_db:
                if "image" in parsed.feed and isinstance(parsed.feed.image, dict) and parsed.feed.image.get("href"):
                    proxy_db[target_feed_id]["image_url"] = parsed.feed.image.href
                elif "icon" in parsed.feed:
                    proxy_db[target_feed_id]["icon_url"] = parsed.feed.icon

            for entry in parsed.entries:
                if not is_valid_article_item(entry):
                    continue

                raw_link = entry.get("link", "")
                clean_link = clean_article_url(raw_link)
                entry_id = str(entry.get("id", clean_link or str(time.time())))
                entry_title = entry.get("title", "").strip()

                if entry_title and entry_title in seen_titles_pipeline:
                    continue
                if clean_link and clean_link in pending_links:
                    continue
                if entry_id in pending_ids:
                    continue
                if is_archived(archive_set, entry_id, clean_link, entry_title):
                    continue

                if entry_title:
                    seen_titles_pipeline.add(entry_title)

                pub_dt = parse_entry_datetime(entry)
                if pub_dt is not None and pub_dt < lookback_cutoff:
                    continue

                # Zero-cost URL / Title noise rejection
                if (reject_url_regex and clean_link and reject_url_regex.search(clean_link)) or (
                    reject_title_regex and entry_title and reject_title_regex.search(entry_title)
                ):
                    archive_article(archive_set, entry_id, clean_link, entry_title, now_ts)
                    stats["prefilter_rejected"] += 1
                    print(f"  -> [Noise Pre-Filter REJECT] {entry_title}", flush=True)
                    continue

                embedded_text = extract_embedded_full_text(entry)
                has_full_embedded = len(embedded_text) >= EMBEDDED_FULLTEXT_MIN_CHARS
                has_fallback_embedded = (not has_full_embedded) and (len(embedded_text) >= MIN_SCRAPED_CHARS)

                queued_item = {
                    "id": entry_id,
                    "title": entry_title or "No Title",
                    "link": raw_link,
                    "clean_link": clean_link,
                    "summary": entry.get("summary", entry.get("description", "")),
                    "published": pub_dt.isoformat() if pub_dt else (entry.get("published") or entry.get("updated") or ""),
                    "image_url": extract_image_from_entry(entry),
                    "first_seen_ts": now_ts,
                    "stage1_passed": not requires_stage1,
                    "scrape_attempts": 0,
                    "from_embedded_feed": has_full_embedded
                }
                if has_full_embedded:
                    queued_item["cached_full_text"] = embedded_text
                elif has_fallback_embedded:
                    queued_item["embedded_fallback_text"] = embedded_text

                current_queue.append(queued_item)
                pending_ids.add(entry_id)
                if clean_link:
                    pending_links.add(clean_link)
                stats["ingested"] += 1

        if not current_queue:
            pending_queues[archive_key] = []
            print(f"--- No new or buffered articles for {pipeline['name']} ---", flush=True)
            pipeline_summaries.append(stats)
            persist_all_state(archive_data, proxy_db, pending_queues, feed_health)
            continue

        # -----------------------------------------------------------------
        # STAGE 1: TITLE + URL-PATH TRIAGE (ZERO SCRAPING, ZERO SUMMARIES)
        # -----------------------------------------------------------------
        s1_deferred = []
        ready_for_s2_pool = []

        if requires_stage1:
            needs_stage1 = [art for art in current_queue if not art.get("stage1_passed")]
            already_passed = [art for art in current_queue if art.get("stage1_passed")]
            ready_for_s2_pool.extend(already_passed)

            s1_to_process, s1_deferred = select_pending_batch(
                needs_stage1, STAGE1_BATCH_SIZE, STAGE1_MIN_BATCH, max_wait_seconds, now_ts
            )

            if s1_to_process:
                total_s1_batches = math.ceil(len(s1_to_process) / STAGE1_BATCH_SIZE)
                print(
                    f"--- [Stage 1 Flushing] {pipeline['name']}: triaging {len(s1_to_process)} headlines "
                    f"({len(s1_deferred)} deferred) ---",
                    flush=True
                )
                for i in range(0, len(s1_to_process), STAGE1_BATCH_SIZE):
                    batch = s1_to_process[i:i + STAGE1_BATCH_SIZE]
                    batch_number = (i // STAGE1_BATCH_SIZE) + 1

                    prompt = BROAD_PROMPT_TEMPLATE.format(
                        batch_len=len(batch),
                        broad_interests_text=broad_interests_text
                    )
                    for idx, art in enumerate(batch):
                        prompt += format_article_for_stage1(idx, art)

                    evaluations, used_model = evaluate_batch(prompt, len(batch), STAGE1_MODELS, BroadBatchEvaluation)
                    if evaluations:
                        for idx, eval_result in enumerate(evaluations):
                            art = batch[idx]
                            art_title = art.get("title", "").strip()
                            art_id = str(art.get("id", art.get("clean_link", art.get("link"))))

                            if eval_result.matches_broad_interest:
                                art["stage1_passed"] = True
                                ready_for_s2_pool.append(art)
                                stats["s1_pass"] += 1
                                print(f"  -> [S1 PASS] {art_title} | {eval_result.reason}", flush=True)
                            else:
                                archive_article(archive_set, art_id, art.get("clean_link", ""), art_title, now_ts)
                                stats["s1_reject"] += 1
                                print(f"  -> [S1 REJECT] {art_title} | {eval_result.reason}", flush=True)
                        print(f"[Stage 1 - Batch {batch_number}/{total_s1_batches}] Complete via {used_model}.", flush=True)
                    else:
                        print(f"[Stage 1 - Batch {batch_number}/{total_s1_batches}] FAILED. Re-queueing for next run.", flush=True)
                        s1_deferred.extend(batch)
            elif needs_stage1:
                oldest_age_mins = int((now_ts - s1_deferred[0].get("first_seen_ts", now_ts)) / 60)
                print(
                    f"--- [Stage 1 Buffered] {pipeline['name']}: {len(s1_deferred)}/{STAGE1_MIN_BATCH} headlines queued, "
                    f"oldest {oldest_age_mins} min. Waiting. ---",
                    flush=True
                )
        else:
            ready_for_s2_pool = current_queue

        # -----------------------------------------------------------------
        # STAGE 2: BUFFER PACKING, TRAFILATURA FULL-TEXT SCRAPING & SCORING
        # -----------------------------------------------------------------
        s2_to_process, s2_deferred = select_pending_batch(
            ready_for_s2_pool, batch_size, min_batch, max_wait_seconds, now_ts
        )

        if not s2_to_process:
            pending_queues[archive_key] = s1_deferred + s2_deferred
            stats["buffered_end"] = len(pending_queues[archive_key])
            if s2_deferred:
                oldest_age_mins = int((now_ts - s2_deferred[0].get("first_seen_ts", now_ts)) / 60)
                max_wait_mins = int(max_wait_seconds / 60)
                print(
                    f"--- [Stage 2 Buffered] {pipeline['name']}: {len(s2_deferred)}/{min(min_batch, batch_size)} ready, "
                    f"oldest {oldest_age_mins} min / {max_wait_mins} min max. Waiting. ---",
                    flush=True
                )
            pipeline_summaries.append(stats)
            persist_all_state(archive_data, proxy_db, pending_queues, feed_health)
            continue

        print(
            f"--- [Stage 2 Flushing] {pipeline['name']}: preparing {len(s2_to_process)} candidate articles "
            f"({len(s2_deferred)} deferred) ---",
            flush=True
        )

        scraped_ready, scrape_requeued = scrape_articles_for_stage2(s2_to_process, archive_set, now_ts, stats)
        remaining_s2 = list(s2_deferred) + scrape_requeued

        # Optional full-text regex pre-filter (used by RunABC Scotland so blank RSS summaries never miss local races)
        if fulltext_prefilter_regex is not None and scraped_ready:
            filtered_ready = []
            for art in scraped_ready:
                haystack = f"{art.get('title', '')}\n{art.get('cached_full_text', '')}"
                if fulltext_prefilter_regex.search(haystack):
                    filtered_ready.append(art)
                else:
                    art_title = art.get("title", "").strip()
                    art_id = str(art.get("id", art.get("clean_link", art.get("link"))))
                    archive_article(archive_set, art_id, art.get("clean_link", ""), art_title, now_ts)
                    stats["prefilter_rejected"] += 1
                    print(f"  -> [Full-Text Local Filter REJECT] {art_title}", flush=True)
            scraped_ready = filtered_ready

        if not scraped_ready:
            pending_queues[archive_key] = s1_deferred + remaining_s2
            stats["buffered_end"] = len(pending_queues[archive_key])
            pipeline_summaries.append(stats)
            persist_all_state(archive_data, proxy_db, pending_queues, feed_health)
            continue

        interests_text = load_text(pipeline["criteria_file"])
        schema_cls = STAGE2_SCHEMA_CLASSES.get(pipeline.get("schema_class"), BatchEvaluation)
        total_s2_batches = math.ceil(len(scraped_ready) / batch_size)

        for i in range(0, len(scraped_ready), batch_size):
            batch = scraped_ready[i:i + batch_size]
            batch_number = (i // batch_size) + 1

            if pipeline.get("schema_class") == "google_blog":
                prompt = pipeline["template"].format(
                    batch_len=len(batch),
                    interests_text=interests_text,
                    sports_tech_criteria_text=sports_tech_criteria_text
                )
            else:
                prompt = pipeline["template"].format(
                    batch_len=len(batch),
                    interests_text=interests_text
                )

            for idx, art in enumerate(batch):
                prompt += format_article_for_stage2(idx, art)

            evaluations, used_model = evaluate_batch(prompt, len(batch), pipeline["stage2_models"], schema_cls)
            if evaluations:
                included_count = 0
                for idx, eval_result in enumerate(evaluations):
                    art = batch[idx]
                    art_title = art.get("title", "").strip()
                    art_id = str(art.get("id", art.get("clean_link", art.get("link"))))

                    archive_article(archive_set, art_id, art.get("clean_link", ""), art_title, now_ts)

                    is_interesting = should_accept_evaluation(eval_result, min_score)

                    decision_str = "Accepted" if is_interesting else "Rejected"
                    print(f"  -> Title: {art_title}", flush=True)
                    if hasattr(eval_result, "primary_discipline"):
                        print(
                            f"     Pass 0 (Discipline):    {eval_result.primary_discipline} | "
                            f"excluded_bio_eco_neuro_tax={eval_result.is_excluded_life_science_or_psych}",
                            flush=True
                        )
                    print(f"     Pass 1 (Reject Match):  {eval_result.triggers_exclusion} | {eval_result.exclusion_reason}", flush=True)
                    print(f"     Pass 2 (Include Match): {eval_result.primary_subject_match} | {eval_result.match_reason}", flush=True)
                    print(f"     Pass 3 (Complexity):    {eval_result.appropriate_complexity} | {eval_result.complexity_reason}", flush=True)
                    print(f"     Pass 4 (Substance):     {eval_result.substance_score}/10 (min {min_score}) | {eval_result.substance_reason}", flush=True)
                    if secondary_sports_feed_id and hasattr(eval_result, "is_sports_health"):
                        print(f"     Secondary (Sports/Health): {eval_result.is_sports_health} | {eval_result.sports_health_reason}", flush=True)
                    print(f"     Final Decision: {decision_str}\n", flush=True)

                    if is_interesting:
                        included_count += 1
                        stats["s2_accepted"] += 1
                        new_articles_per_feed[target_feed_id] += 1

                        final_image_url = art.get("image_url") or extract_image_from_entry(art)
                        dedup_excerpt = make_dedup_excerpt(art.get("cached_full_text", ""))

                        stored_record = {
                            "id": art_id,
                            "title": art.get("title", "No Title"),
                            "link": art.get("clean_link") or art.get("link", ""),
                            "description": art.get("summary") or dedup_excerpt,
                            "dedup_excerpt": dedup_excerpt,
                            "published": art.get("published", ""),
                            "image_url": final_image_url,
                            "substance_score": int(eval_result.substance_score),
                            "thumbnail_checked": True,
                            "published_to_rss": False
                        }
                        proxy_db[target_feed_id]["articles"].append(stored_record)

                        # Direct zero-API-call routing into Google Blog Sports & Health feed
                        if (
                            secondary_sports_feed_id
                            and hasattr(eval_result, "is_sports_health")
                            and eval_result.is_sports_health
                        ):
                            proxy_db[secondary_sports_feed_id]["articles"].append(dict(stored_record))
                            new_articles_per_feed[secondary_sports_feed_id] += 1
                    else:
                        stats["s2_rejected"] += 1

                print(
                    f"[Stage 2 - Batch {batch_number}/{total_s2_batches}] Complete via {used_model}. "
                    f"Accepted {included_count}/{len(batch)}.",
                    flush=True
                )
            else:
                print(f"[Stage 2 - Batch {batch_number}/{total_s2_batches}] FAILED. Re-queueing for next run.", flush=True)
                remaining_s2.extend(batch)

        pending_queues[archive_key] = s1_deferred + remaining_s2
        stats["buffered_end"] = len(pending_queues[archive_key])
        pipeline_summaries.append(stats)

        # Atomic per-pipeline checkpoint so crashes never discard completed work
        persist_all_state(archive_data, proxy_db, pending_queues, feed_health)

    # =========================================================================
    # EXACT TITLE CLEANUP, SHARED SEMANTIC DEDUPLICATION & PRUNING
    # =========================================================================
    print("--- Running Database Maintenance & Shared Semantic Deduplication ---", flush=True)

    for feed_id, feed_data in proxy_db.items():
        articles_sorted = sorted(
            feed_data.get("articles", []),
            key=lambda a: (not a.get("published_to_rss", True), -get_pub_time(a).timestamp())
        )
        unique_articles = []
        seen_titles = set()
        for art in articles_sorted:
            title_key = art.get("title", "").strip().lower()
            if title_key and title_key in seen_titles:
                continue
            if title_key:
                seen_titles.add(title_key)
            unique_articles.append(art)
        unique_articles.sort(key=get_pub_time, reverse=True)
        feed_data["articles"] = unique_articles

    # 1. Standalone "self" deduplication (e.g. BBC News, Grassroots Running)
    for feed_id, meta in OUTPUT_FEEDS.items():
        if meta.get("dedup_mode") == "self" and new_articles_per_feed.get(feed_id, 0) > 0:
            run_grouped_deduplication(
                group_label=feed_id,
                member_feed_ids=[feed_id],
                reference_feed_ids=meta.get("dedup_reference_feeds", []),
                proxy_db=proxy_db,
                eval_models=meta.get("dedup_models", STAGE2_MODELS),
                now_utc=now_utc
            )

    # 2. Shared "group" deduplication across separate feeds (e.g. glasgow_local)
    dedup_groups = {}
    for feed_id, meta in OUTPUT_FEEDS.items():
        if meta.get("dedup_mode") == "group" and meta.get("dedup_group"):
            grp_name = meta["dedup_group"]
            dedup_groups.setdefault(grp_name, []).append(feed_id)

    for grp_name, member_fids in dedup_groups.items():
        if any(new_articles_per_feed.get(fid, 0) > 0 for fid in member_fids):
            ref_fids = []
            dedup_models = STAGE2_MODELS
            for fid in member_fids:
                for rf in OUTPUT_FEEDS[fid].get("dedup_reference_feeds", []):
                    if rf not in ref_fids:
                        ref_fids.append(rf)
                if OUTPUT_FEEDS[fid].get("dedup_models"):
                    dedup_models = OUTPUT_FEEDS[fid]["dedup_models"]

            run_grouped_deduplication(
                group_label=grp_name,
                member_feed_ids=member_fids,
                reference_feed_ids=ref_fids,
                proxy_db=proxy_db,
                eval_models=dedup_models,
                now_utc=now_utc
            )

    for feed_id, feed_data in proxy_db.items():
        feed_data["articles"].sort(key=get_pub_time, reverse=True)
        feed_data["articles"] = feed_data["articles"][:100]

    # =========================================================================
    # ATOMIC RSS GENERATION & PUBLISHED-ITEM LOCKING
    # =========================================================================
    print("--- Generating Output RSS XML Files ---", flush=True)

    for feed_id, meta in OUTPUT_FEEDS.items():
        feed_data = proxy_db.get(feed_id, {})
        output_filename = meta["output_file"]

        fg = FeedGenerator()
        try:
            fg.load_extension("media", atom=True, rss=True)
        except Exception as e:
            print(f"[Warning] Could not load media extension for FeedGenerator: {e}", flush=True)

        fg.id(feed_data.get("link", meta["link"]))
        fg.title(feed_data.get("title", meta["title"]))
        fg.link(href=feed_data.get("link", meta["link"]), rel="alternate")
        fg.description(feed_data.get("description", meta["description"]))

        if feed_data.get("image_url"):
            try:
                fg.image(url=feed_data["image_url"], title=feed_data["title"], link=feed_data["link"])
                fg.logo(feed_data["image_url"])
            except Exception:
                pass
        if feed_data.get("icon_url"):
            try:
                fg.icon(feed_data["icon_url"])
            except Exception:
                pass

        articles = feed_data.get("articles", [])
        for art in articles:
            fe = fg.add_entry()
            fe.id(art["id"])
            fe.title(art["title"])
            fe.link(href=art["link"])

            desc = art.get("description", "")
            img_url = art.get("image_url", "")

            if img_url:
                mime_type = "image/jpeg"
                lower_img = img_url.lower()
                if ".png" in lower_img:
                    mime_type = "image/png"
                elif ".webp" in lower_img:
                    mime_type = "image/webp"
                elif ".gif" in lower_img:
                    mime_type = "image/gif"

                fe.enclosure(url=img_url, length=0, type=mime_type)

                if hasattr(fe, "media"):
                    try:
                        fe.media.content(url=img_url, medium="image", type=mime_type)
                        fe.media.thumbnail(url=img_url)
                    except Exception:
                        pass

                safe_img_url = html_lib.escape(img_url, quote=True)
                if "<img" not in desc.lower():
                    fe.description(f'<p><img src="{safe_img_url}" alt="thumbnail" /></p>' + desc)
                else:
                    fe.description(desc)
            else:
                fe.description(desc)

            pub_dt = parse_date_string(art.get("published", ""))
            if pub_dt is not None:
                fe.pubDate(pub_dt)

        out_path = os.path.join(OUTPUT_DIR, output_filename)
        tmp_xml_path = out_path + ".tmp"
        fg.rss_file(tmp_xml_path)
        os.replace(tmp_xml_path, out_path)

        # Lock all written articles so FreshRSS stability is respected on future runs
        for art in articles:
            art["published_to_rss"] = True

        print(f"Generated {output_filename} with {len(articles)} articles.", flush=True)

    # Final atomic state save (including published_to_rss=True locks)
    persist_all_state(archive_data, proxy_db, pending_queues, feed_health)

    # =========================================================================
    # RUN TELEMETRY & FEED HEALTH SUMMARY
    # =========================================================================
    print("\n--- Run Telemetry Summary ---", flush=True)
    for s in pipeline_summaries:
        print(
            f"  {s['name']}: ingested={s['ingested']}, prefilter_rej={s['prefilter_rejected']}, "
            f"s1={s['s1_pass']} pass/{s['s1_reject']} rej, embedded={s['embedded_used']}, "
            f"scrape_requeue={s['scrape_requeued']}/abandoned={s['scrape_abandoned']}, "
            f"s2={s['s2_accepted']} acc/{s['s2_rejected']} rej, buffered={s['buffered_end']}",
            flush=True
        )

    unhealthy = [
        (u, m) for u, m in feed_health.items()
        if m.get("consecutive_failures", 0) >= 2
    ]
    if unhealthy:
        print("\n[FEED HEALTH WARNINGS]", flush=True)
        for u, m in unhealthy:
            print(
                f"  {u} -> {m['consecutive_failures']} consecutive failures "
                f"(last_status={m.get('last_status')}, error={m.get('last_error')})",
                flush=True
            )

    print("Run complete.", flush=True)

if __name__ == "__main__":
    main()
