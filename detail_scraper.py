import json
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup


REPO_DB_PATH = "databases/mods.db"

# How many mod pages to enrich per GitHub Actions run.
DETAIL_LIMIT = int(os.getenv("DETAIL_LIMIT", "50"))

# Re-verify existing detail rows after this many days.
DETAIL_REFRESH_DAYS = int(os.getenv("DETAIL_REFRESH_DAYS", "30"))

# Delay between requests in seconds. Keep this polite.
REQUEST_DELAY_SECONDS = float(os.getenv("REQUEST_DELAY_SECONDS", "2.0"))

# Set RESCRAPE_ALL=1 (workflow_dispatch input or env) to force a full
# rebuild of every detail row with the current extraction logic.
RESCRAPE_ALL = os.getenv("RESCRAPE_ALL", "").strip().lower() in {"1", "true", "yes"}

# Sentinel timestamp meaning "definitely stale" for the pending query.
STALE_SENTINEL = "1970-01-01T00:00:00+00:00"

BEAMNG_BASE = "https://www.beamng.com/"
BEAMNG_ORIGIN = "https://www.beamng.com"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def init_detail_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS scraper_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS mod_details (
            id INTEGER PRIMARY KEY,
            unique_id TEXT,
            featured INTEGER DEFAULT 0,
            subscriptions INTEGER DEFAULT 0,
            first_release_date TEXT,
            last_update_date TEXT,
            rating_average REAL,
            rating_count INTEGER,
            current_version_name TEXT,
            current_version_released_at TEXT,
            current_version_downloads INTEGER,
            current_version_rating_average REAL,
            current_version_rating_count INTEGER,
            screenshots_json TEXT,
            videos_json TEXT,
            tags_json TEXT,
            download_url TEXT,
            scraped_at TEXT
        )
        """
    )
    conn.commit()

    # Safe schema migration for existing DBs: add download_url if missing
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(mod_details)")
    columns = [info[1] for info in cursor.fetchall()]
    
    if "download_url" not in columns:
        print("Migrating mod_details schema: adding download_url column...")
        conn.execute("ALTER TABLE mod_details ADD COLUMN download_url TEXT")
        conn.commit()

    # Migrate legacy schema: older versions created scraped_at NOT NULL,
    # which breaks staleness resets. SQLite can't ALTER a column, so we
    # rebuild the table once if needed.
    schema = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='mod_details'"
    ).fetchone()

    if schema and "NOT NULL" in schema[0].split("scraped_at")[-1]:
        print("Migrating mod_details schema (dropping NOT NULL on scraped_at)...")
        conn.executescript(
            """
            PRAGMA foreign_keys=OFF;
            BEGIN;
            CREATE TABLE mod_details_new (
                id INTEGER PRIMARY KEY,
                unique_id TEXT,
                featured INTEGER DEFAULT 0,
                subscriptions INTEGER DEFAULT 0,
                first_release_date TEXT,
                last_update_date TEXT,
                rating_average REAL,
                rating_count INTEGER,
                current_version_name TEXT,
                current_version_released_at TEXT,
                current_version_downloads INTEGER,
                current_version_rating_average REAL,
                current_version_rating_count INTEGER,
                screenshots_json TEXT,
                videos_json TEXT,
                tags_json TEXT,
                download_url TEXT,
                scraped_at TEXT
            );
            INSERT INTO mod_details_new SELECT * FROM mod_details;
            DROP TABLE mod_details;
            ALTER TABLE mod_details_new RENAME TO mod_details;
            COMMIT;
            PRAGMA foreign_keys=ON;
            """
        )
        conn.commit()
        print("Schema migrated.")


def apply_rescrape_flag(conn):
    """
    If RESCRAPE_ALL=1 was passed and hasn't been applied yet, mark every
    detail row as stale so the pending query re-scrapes everything.
    """
    if not RESCRAPE_ALL:
        return

    row = conn.execute(
        "SELECT value FROM scraper_meta WHERE key = 'last_full_rescrape'"
    ).fetchone()

    already_done = row and row[0] == "applied"
    if already_done:
        print("Full re-scrape already applied previously; skipping.")
        return

    conn.execute(
        "UPDATE mod_details SET scraped_at = ?", (STALE_SENTINEL,)
    )
    conn.commit()

    conn.execute("DELETE FROM scraper_meta WHERE key = 'last_full_rescrape'")
    conn.commit()

    print("Applied full re-scrape flag (all rows marked stale).")


def normalize_mod_url(href):
    if not href:
        return None

    href = str(href).strip()

    if href.startswith("//"):
        href = "https:" + href

    if not href.lower().startswith(("http://", "https://")):
        href = urljoin(BEAMNG_BASE, href)

    return href


def absolutize_from_origin(base_url, href):
    """Resolve against the site origin so '/data/...' style paths don't
    get glued onto /resources/xxx/ URLs."""
    if not href:
        return None

    href = str(href).strip().replace("\\/", "/")

    # Protocol-relative
    if href.startswith("//"):
        return "https:" + href

    # NEW: Force relative 'attachments/' links to the root domain
    if href.startswith("attachments/") or href.startswith("data/attachments/"):
        return f"{BEAMNG_ORIGIN}/{href}"

    # Force anything containing data/attachments/ to be origin-rooted
    attach = re.search(r"(?:^|[^a-z])/?(?:data/attachments/)", href, flags=re.IGNORECASE)
    if attach and "beamng.com" not in href.lower():
        path = href[attach.start():].lstrip("/")
        return f"{BEAMNG_ORIGIN}/{path}"

    # Root-relative -> anchor to origin
    if href.startswith("/"):
        return BEAMNG_ORIGIN + href

    # Already absolute
    if re.match(r"^https?://", href, flags=re.IGNORECASE):
        return href

    # Genuinely relative to the page
    return urljoin(base_url, href)


def parse_int(value):
    if value is None:
        return None
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else None


def clean_text(value):
    if value is None:
        return None

    value = str(value).strip()
    value = re.sub(r"\s+", " ", value)
    return value or None


def parse_datetime_text(text):
    """
    Parse XenForo dates like:
      Nov 13, 2026 at 8:14 PM
      Nov 13, 2026
    """
    if not text:
        return None

    original = text.strip()
    normalized = re.sub(r"\s+at\s+", " ", original)

    datetime_formats = [
        "%b %d, %Y %I:%M %p",
        "%B %d, %Y %I:%M %p",
    ]

    for fmt in datetime_formats:
        try:
            parsed = datetime.strptime(normalized, fmt)
            return parsed.replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            pass

    date_formats = [
        "%b %d, %Y",
        "%B %d, %Y",
    ]

    for fmt in date_formats:
        try:
            parsed = datetime.strptime(original, fmt)
            return parsed.strftime("%Y-%m-%d")
        except ValueError:
            continue

    return None


def get_stat_value(scope, label_fragment):
    label_fragment = label_fragment.lower().rstrip(":")

    for dt in scope.select("dt"):
        label = dt.get_text(" ", strip=True).lower().rstrip(":")
        if label_fragment in label:
            dd = dt.find_next_sibling("dd")
            if dd:
                return dd.get_text(" ", strip=True)

    for el in scope.find_all(["div", "span", "p", "li", "th", "td"]):
        own = "".join(
            child for child in el.find_all(string=True, recursive=False)
        ).strip().lower().rstrip(":")
        if not own or len(own) > 40:
            continue
        if label_fragment in own:
            sib = el.find_next_sibling()
            if sib:
                val = sib.get_text(" ", strip=True)
                if val and label_fragment not in val.lower():
                    return val

    text = scope.get_text(" ", strip=True)
    m = re.search(
        re.escape(label_fragment.title())
        + r"\s*:?\s*([^:]{1,60}?)(?=\s+[A-Z][a-z]+:?|\s*$)",
        text,
    )
    if m:
        return m.group(1).strip()

    return None


def extract_unique_id(soup, page_url):
    raw = get_stat_value(soup, "unique id")
    if raw:
        cleaned = re.sub(r"[^A-Za-z0-9]", "", raw)
        if cleaned:
            return cleaned.upper()

    match = re.search(r"/resources/[^/]+\.(\d+)/", page_url)
    if match:
        return match.group(1)

    return None


def extract_featured(soup):
    marker = soup.select_one(".your-real-selector")
    if marker is not None:
        return True
    if soup.select_one(".resourceInfo") is not None:
        return False  # page parsed, no marker
    return None  # page didn't parse as expected


def extract_first_release_and_last_update(soup):
    first_release = None
    last_update = None

    raw_first = get_stat_value(soup, "first release")
    raw_updated = get_stat_value(soup, "last update")

    if raw_first:
        first_release = parse_datetime_text(raw_first)
    if raw_updated:
        last_update = parse_datetime_text(raw_updated)

    if not first_release or not last_update:
        text = soup.get_text(" ", strip=True)

        first_match = re.search(
            r"first release:\s*(.*?)(?:last update:|$)",
            text,
            flags=re.IGNORECASE,
        )
        update_match = re.search(
            r"last update:\s*(.*?)(?:category:|all stats|$)",
            text,
            flags=re.IGNORECASE,
        )

        if first_match and not first_release:
            first_release = parse_datetime_text(first_match.group(1))
        if update_match and not last_update:
            last_update = parse_datetime_text(update_match.group(1))

    return first_release, last_update


def extract_overall_rating(soup):
    text = soup.get_text(" ", strip=True)

    all_time_match = re.search(
        r"all-time ratings?\s*:?\s*(?:\d\s*)*?(\d+(?:\.\d+)?)\s*/\s*5(?:\.0)?[^\d]*(\d+)\s*ratings?",
        text,
        flags=re.IGNORECASE,
    )
    if all_time_match:
        return float(all_time_match.group(1)), int(all_time_match.group(2))

    generic_match = re.search(
        r"(\d+(?:\.\d+)?)\s*/\s*5(?:\.0)?\s*,\s*(\d+)\s*ratings?",
        text,
        flags=re.IGNORECASE,
    )
    if generic_match:
        return float(generic_match.group(1)), int(generic_match.group(2))

    return None, None


def parse_version_name(text):
    if not text:
        return None

    text = clean_text(text)

    match = re.search(
        r"(?:version\s*)?[vV]?\s*(\d+(?:\.\d+){0,3}(?:[-_][A-Za-z0-9]+)?)",
        text,
    )
    if match:
        version = match.group(1)

        suffix_match = re.search(
            r"(\d+(?:\.\d+){0,3})\s+([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)?)\s*$",
            text,
        )
        if suffix_match and len(suffix_match.group(2)) <= 30:
            candidate = f"{suffix_match.group(1)} {suffix_match.group(2)}"
            if candidate.lower() not in {"released", "download now"}:
                return candidate

        return version

    return text


def extract_current_version(soup):
    version_name = None
    released_at = None
    downloads = None
    rating_average = None
    rating_count = None

    version_candidates = soup.select(
        ".tabs-tab.is-active, "
        ".block--resourceVersions .block-container h3, "
        ".resourceVersionHeader, "
        "h2, h3, h4"
    )

    for candidate in version_candidates:
        text = candidate.get_text(" ", strip=True)
        if re.match(r"^\s*(?:current\s+|latest\s+)?version\b", text, flags=re.IGNORECASE):
            parsed = parse_version_name(text)
            if parsed and len(parsed) <= 80:
                version_name = parsed
                break

    version_rows = soup.select(
        ".block--resourceVersions .dataList-row, "
        ".resourceVersions .dataList-row, "
        "[data-template='xf-resource-version']"
    )

    target_row = None
    if version_rows:
        target_row = version_rows[0]

    if target_row:
        raw_released = get_stat_value(target_row, "released")
        if not raw_released:
            raw_released = get_stat_value(target_row, "date")
        released_at = parse_datetime_text(raw_released)

        raw_downloads = get_stat_value(target_row, "downloads")
        downloads = parse_int(raw_downloads)

        row_text = target_row.get_text(" ", strip=True)
        rating_match = re.search(
            r"(\d+(?:\.\d+)?)\s*/\s*5(?:\.0)?[^\d]*(\d+)\s*ratings?",
            row_text,
            flags=re.IGNORECASE,
        )
        if rating_match:
            rating_average = float(rating_match.group(1))
            rating_count = int(rating_match.group(2))

    text = soup.get_text(" ", strip=True)

    if not version_name:
        version_match = re.search(
            r"(?:current|latest)\s+version\s*:?\s*([^\n\r•]+)",
            text,
            flags=re.IGNORECASE,
        )
        if version_match:
            version_name = parse_version_name(version_match.group(1))

    if not released_at:
        released_match = re.search(
            r"released\s*:?\s*([A-Z][a-z]{2,8}\s+\d{1,2},\s*\d{4})",
            text,
            flags=re.IGNORECASE,
        )
        if released_match:
            released_at = parse_datetime_text(released_match.group(1))

    if downloads is None:
        download_match = re.search(
            r"released\s*:?\s*[A-Z][a-z]{2,8}\s+\d{1,2},\s*\d{4}\s*downloads\s*:?\s*([\d,]+)",
            text,
            flags=re.IGNORECASE,
        )
        if download_match:
            downloads = parse_int(download_match.group(1))

    if rating_average is None or rating_count is None:
        vr_match = re.search(
            r"version\s+rating\s*:?\s*(?:\d\s*)*?(\d+(?:\.\d+)?)\s*/\s*5(?:\.0)?\s*,?\s*(\d+)\s*ratings?",
            text,
            flags=re.IGNORECASE,
        )
        if vr_match:
            rating_average = float(vr_match.group(1))
            rating_count = int(vr_match.group(2))

    return {
        "name": version_name,
        "released_at": released_at,
        "downloads": downloads,
        "rating_average": rating_average,
        "rating_count": rating_count,
    }


def extract_download_url(soup, page_url):
    for a in soup.select('a[href*="/download"]'):
        href = a.get("href", "").strip()
        
        if href.startswith("resources/"):
            href = "/" + href
            
        if "Download" in a.get_text() or "button--cta" in a.get("class", []):
            return absolutize_from_origin(page_url, href)
            
    first_download = soup.select_one('a[href*="/download"]')
    if first_download:
        href = first_download.get("href", "").strip()
        if href.startswith("resources/"):
            href = "/" + href
        return absolutize_from_origin(page_url, href)
        
    return None


IMAGE_EXT_RE = re.compile(r"\.(jpe?g|png|webp|gif|bmp)(\?|$)", re.IGNORECASE)

SKIP_MARKERS = [
    "smiley",
    "emoji",
    "placeholder",
    "resource_icon",
    "avatar",
    "user_banner",
    "badge",
    "logo",
    "/styles/",
]


def _looks_like_screenshot(url):
    lowered = url.lower()

    # 1. Block obvious non-screenshots (avatars, emojis, etc.)
    if any(marker in lowered for marker in SKIP_MARKERS):
        return False

    # 2. XenForo Quirk: Allow any URL with /attachments/
    if "/attachments/" in lowered:
        return True
        
    # 3. Allow standard image extensions if it's a proxy or uploads link
    if ("/proxy/" in lowered or "/uploads/" in lowered) and IMAGE_EXT_RE.search(lowered):
        return True

    return False


def extract_screenshots(soup, page_url):
    urls = []
    seen = set()

    def add(candidate):
        absolute = absolutize_from_origin(page_url, candidate)
        if not absolute:
            return
        if not _looks_like_screenshot(absolute):
            return
        key = absolute.split("?")[0]
        if key not in seen:
            seen.add(key)
            urls.append(absolute)

    # 1. Target the specific Lightbox triggers identified via inspect element
    for anchor in soup.select(".imageCollection a[href], a.LbTrigger[href], a.lbLink[href], a[href*='/attachments/']"):
        add(anchor.get("href"))

    # 2. Standard images fallback
    candidates = soup.select(
        ".bbImage img, "
        "a.lbLink img, "
        ".attachment.image img, "
        ".message-body .bbWrapper img, "
        ".resourceSidebar img, "
        ".block-body img, "
        "article img"
    )
    for img in candidates:
        for attr in ("data-src", "data-full-url", "data-url", "src"):
            value = img.get(attr)
            if value:
                add(value)

    # 3. Regex fallback scanning raw HTML for any /attachments/ path
    html = str(soup).replace("\\/", "/")
    
    for match in re.finditer(
        r"(?:https?://[^\"'\s<>\\]*?)?/?attachments/[^\s\"'<>\\]+",
        html,
        flags=re.IGNORECASE,
    ):
        lowered = match.group(0).lower()
        if not any(x in lowered for x in ["avatar", "smiley", "emoji", "placeholder"]):
            add(match.group(0))

    return urls[:30]


def extract_videos(soup, page_url):
    videos = []
    seen = set()

    def add(url, kind):
        if not url:
            return

        yt = re.search(
            r"(?:youtube\.com/watch\?(?:[^\"'&\s]*&)??v=|youtu\.be/|youtube\.com/embed/|youtube\.com/v/)([A-Za-z0-9_-]{6,})",
            url,
        )
        vimeo = re.search(
            r"(?:player\.vimeo\.com/video/|vimeo\.com/)(\d{6,})",
            url,
        )

        if yt:
            canonical = f"https://www.youtube.com/embed/{yt.group(1)}"
        elif vimeo:
            canonical = f"https://player.vimeo.com/video/{vimeo.group(1)}"
        else:
            return

        if canonical not in seen:
            seen.add(canonical)
            videos.append({"type": kind, "url": canonical})

    for iframe in soup.select("iframe[src], iframe[data-src]"):
        src = iframe.get("src") or iframe.get("data-src")
        add(absolutize_from_origin(page_url, src), "embed")

    for anchor in soup.select("a[href]"):
        href = anchor.get("href") or ""
        lowered = href.lower()
        if any(x in lowered for x in ("user/", "/channel/", "/c/", "playlist")):
            continue
        add(href, "link")

    html = str(soup)

    for match in re.finditer(
        r"(?:youtube\.com/(?:watch\?(?:[^\"'&\\\s]*&)?)?v=|youtu\.be/|youtube\.com/embed/|youtube\.com/v/)([A-Za-z0-9_-]{6,})",
        html,
        flags=re.IGNORECASE,
    ):
        add(f"https://www.youtube.com/watch?v={match.group(1)}", "embed")

    for match in re.finditer(
        r"(?:player\.vimeo\.com/video/|vimeo\.com/)(\d{6,})",
        html,
    ):
        add(f"https://player.vimeo.com/video/{match.group(1)}", "embed")

    return videos


TAG_STOPWORDS = {
    "tags", "all tags", "view all", "watch this resource",
    "subscribe", "view ingame", "overview", "updates", "reviews",
    "discussion", "version history", "information", "read more",
    "report", "share this resource", "discuss this resource",
}


def _add_tag(tags, anchor):
    text = clean_text(anchor.get_text(strip=True))
    if not text:
        return
    if len(text) > 40 or len(text.split()) > 3:
        return
    if text.lower() in TAG_STOPWORDS:
        return

    href = (anchor.get("href") or "").lower().replace("\\/", "/")
    if "tag" not in href:
        return

    if text not in tags:
        tags.append(text)


def extract_tags(soup):
    tags = []

    label = None
    for el in soup.find_all(string=re.compile(r"^\s*Tags\s*:?\s*$", re.IGNORECASE)):
        label = el.parent
        break

    if label is not None:
        container = (
            label.find_parent(["div", "ul", "span", "section", "aside", "p", "li"])
            or label.parent
        )
        if container is not None:
            for anchor in container.select("a[href]"):
                _add_tag(tags, anchor)

    if not tags:
        selectors = [
            ".tagItem",
            "a.tagItem",
            ".block--tags a",
            ".block--resourceTags a",
            "a[href*='tags']",
            "a[href*='tag=']",
        ]
        for selector in selectors:
            for anchor in soup.select(selector):
                _add_tag(tags, anchor)

    return tags


def scrape_detail_page(client, mod_url):
    normalized_url = normalize_mod_url(mod_url)
    if not normalized_url:
        raise ValueError(f"Invalid mod URL: {mod_url!r}")

    response = client.get(normalized_url)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    page_url = str(response.url)

    unique_id = extract_unique_id(soup, page_url)
    featured = extract_featured(soup)
    subscriptions = parse_int(get_stat_value(soup, "subscriptions"))
    first_release, last_update = extract_first_release_and_last_update(soup)
    rating_average, rating_count = extract_overall_rating(soup)
    version_info = extract_current_version(soup)
    screenshots = extract_screenshots(soup, page_url)
    videos = extract_videos(soup, page_url)
    tags = extract_tags(soup)
    
    download_url = extract_download_url(soup, page_url)

    return {
        "unique_id": unique_id,
        "featured": featured,
        "subscriptions": subscriptions or 0,
        "first_release_date": first_release,
        "last_update_date": last_update,
        "rating_average": rating_average,
        "rating_count": rating_count,
        "current_version_name": version_info["name"],
        "current_version_released_at": version_info["released_at"],
        "current_version_downloads": version_info["downloads"],
        "current_version_rating_average": version_info["rating_average"],
        "current_version_rating_count": version_info["rating_count"],
        "screenshots_json": json.dumps(screenshots),
        "videos_json": json.dumps(videos),
        "tags_json": json.dumps(tags),
        "download_url": download_url,
        "scraped_at": datetime.now(timezone.utc).isoformat(),
    }


def get_pending_mod_ids(conn, limit):
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT m.id, m.mod_url
        FROM mods AS m
        LEFT JOIN mod_details AS d ON d.id = m.id
        WHERE
            m.mod_url IS NOT NULL
            AND m.mod_url != ''
            AND (
                m.mod_url LIKE 'https://www.beamng.com/resources/%'
                OR m.mod_url LIKE 'https://beamng.com/resources/%'
            )
            AND (
                d.scraped_at IS NULL
                OR d.scraped_at = ?
                OR julianday('now') - julianday(d.scraped_at) >= ?
                OR d.first_release_date IS NULL
                OR d.last_update_date IS NULL
                OR d.rating_average IS NULL
                OR d.subscriptions = 0
                OR d.tags_json IS NULL
                OR d.tags_json IN ('[]', 'null')
                OR d.current_version_name IS NULL
                OR d.download_url IS NULL 
            )
        ORDER BY
            CASE
                WHEN d.scraped_at IS NULL OR d.scraped_at = ?
                THEN 0 ELSE 1
            END,
            CASE
                WHEN d.first_release_date IS NULL
                  OR d.last_update_date IS NULL
                  OR d.rating_average IS NULL
                  OR d.subscriptions = 0
                  OR d.tags_json IS NULL
                  OR d.tags_json IN ('[]', 'null')
                  OR d.current_version_name IS NULL
                  OR d.download_url IS NULL
                THEN 0
                ELSE 1
            END,
            d.scraped_at ASC,
            m.downloads DESC
        LIMIT ?
        """,
        (STALE_SENTINEL, float(DETAIL_REFRESH_DAYS), STALE_SENTINEL, limit),
    )
    return cursor.fetchall()


def main():
    if not os.path.exists(REPO_DB_PATH):
        print(f"Database not found at {REPO_DB_PATH}. Run the listing scraper first.")
        return

    conn = sqlite3.connect(REPO_DB_PATH)
    conn.execute("PRAGMA busy_timeout = 30000")
    init_detail_table(conn)
    apply_rescrape_flag(conn)

    pending = get_pending_mod_ids(conn, DETAIL_LIMIT)
    print(f"Found {len(pending)} mods to enrich or re-verify.")

    success = 0
    failed = 0

    with httpx.Client(headers=HEADERS, follow_redirects=True, timeout=30.0) as client:
        for resource_id, mod_url in pending:
            try:
                print(f"Enriching #{resource_id}: {mod_url}")
                details = scrape_detail_page(client, mod_url)

                conn.execute(
                    """
                    INSERT INTO mod_details (
                        id, unique_id, featured, subscriptions,
                        first_release_date, last_update_date,
                        rating_average, rating_count,
                        current_version_name, current_version_released_at,
                        current_version_downloads, current_version_rating_average,
                        current_version_rating_count,
                        screenshots_json, videos_json, tags_json, download_url, scraped_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        unique_id = excluded.unique_id,
                        featured = excluded.featured,
                        subscriptions = excluded.subscriptions,
                        first_release_date = excluded.first_release_date,
                        last_update_date = excluded.last_update_date,
                        rating_average = excluded.rating_average,
                        rating_count = excluded.rating_count,
                        current_version_name = excluded.current_version_name,
                        current_version_released_at = excluded.current_version_released_at,
                        current_version_downloads = excluded.current_version_downloads,
                        current_version_rating_average = excluded.current_version_rating_average,
                        current_version_rating_count = excluded.current_version_rating_count,
                        screenshots_json = excluded.screenshots_json,
                        videos_json = excluded.videos_json,
                        tags_json = excluded.tags_json,
                        download_url = excluded.download_url,
                        scraped_at = excluded.scraped_at
                    """,
                    (
                        resource_id,
                        details["unique_id"],
                        details["featured"],
                        details["subscriptions"],
                        details["first_release_date"],
                        details["last_update_date"],
                        details["rating_average"],
                        details["rating_count"],
                        details["current_version_name"],
                        details["current_version_released_at"],
                        details["current_version_downloads"],
                        details["current_version_rating_average"],
                        details["current_version_rating_count"],
                        details["screenshots_json"],
                        details["videos_json"],
                        details["tags_json"],
                        details["download_url"],
                        details["scraped_at"],
                    ),
                )
                conn.commit()
                conn.execute("VACUUM")
                success += 1
            except Exception as exc:
                failed += 1
                print(f"Failed to enrich {resource_id}: {exc}")

            time.sleep(REQUEST_DELAY_SECONDS)

    conn.close()
    print(f"Detail scraper finished. Success={success}, Failed={failed}")


if __name__ == "__main__":
    main()
