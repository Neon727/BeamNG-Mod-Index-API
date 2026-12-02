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
            scraped_at TEXT NOT NULL
        )
        """
    )
    conn.commit()


def normalize_url(base_url, href):
    if not href:
        return None
    return urljoin(base_url, href)


def parse_int(value):
    if value is None:
        return None
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else None


def parse_float(value):
    if value is None:
        return None
    match = re.search(r"\d+(?:\.\d+)?", str(value))
    return float(match.group(0)) if match else None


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

    Returns an ISO timestamp when a real time exists, otherwise YYYY-MM-DD.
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


def get_stat_value(soup, label_fragment):
    """
    Extract a stat from the resource details list.
    Example pattern:
      <dt>Downloads</dt><dd>86,393</dd>
    """
    label_fragment = label_fragment.lower()

    for dt in soup.select("dt"):
        label = dt.get_text(" ", strip=True).lower()
        if label_fragment in label:
            dd = dt.find_next_sibling("dd")
            if dd:
                return dd.get_text(" ", strip=True)

    return None


def extract_unique_id(soup, page_url):
    # Prefer the explicit Unique ID field shown on the page.
    raw = get_stat_value(soup, "unique id")
    if raw:
        cleaned = re.sub(r"[^A-Za-z0-9]", "", raw)
        if cleaned:
            return cleaned.upper()

    # Fallback: some URLs or metadata may contain the short ID.
    match = re.search(r"/resources/[^/]+\.(\d+)/", page_url)
    if match:
        return match.group(1)

    return None


def extract_featured(soup):
    # BeamNG/XenForo commonly marks featured resources with these classes.
    if soup.select_one(".resourceInfo .label--featured"):
        return 1
    if soup.select_one("a[href*='featured']"):
        return 1
    return 0


def extract_first_release_and_last_update(soup):
    first_release = None
    last_update = None

    # Pattern A: separate dt/dd rows
    raw_first = get_stat_value(soup, "first release")
    raw_updated = get_stat_value(soup, "last update")

    if raw_first:
        first_release = parse_datetime_text(raw_first)
    if raw_updated:
        last_update = parse_datetime_text(raw_updated)

    # Pattern B: inline text such as
    # "First release: Aug 17, 2026 Last update: Nov 13, 2026"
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
    """
    Returns (average, count).
    Handles patterns like:
      All-time ratings: 4.8 (56)
      Rating: 4.8 / 5.0 · 56 ratings
    """
    text = soup.get_text(" ", strip=True)

    all_time_match = re.search(
        r"all-time ratings?\s*:?\s*(\d+(?:\.\d+)?)\s*(?:/\s*5(?:\.0)?)?\s*\((\d+)\)",
        text,
        flags=re.IGNORECASE,
    )
    if all_time_match:
        return float(all_time_match.group(1)), int(all_time_match.group(2))

    generic_match = re.search(
        r"rating[s]?\s*:?\s*(\d+(?:\.\d+)?)\s*/\s*5(?:\.0)?[^\d]*(\d+)\s*ratings?",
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

    # Match things like:
    # v1.1, Version 1.1, 1.1, Beta 3
    match = re.search(
        r"(?:version\s*)?[vV]?\s*(\d+(?:\.\d+){0,3}(?:[-_][A-Za-z0-9]+)?)",
        text,
    )
    if match:
        return match.group(1)

    return text


def extract_current_version(soup):
    version_name = None
    released_at = None
    downloads = None
    rating_average = None
    rating_count = None

    # Look for a visible version heading/tab.
    version_candidates = soup.select(
        ".tabs-tab.is-active, "
        ".block--resourceVersions .block-container h3, "
        ".resourceVersionHeader, "
        ".dataList-row:first-child .dataList-cell:first-child"
    )

    for candidate in version_candidates:
        parsed = parse_version_name(candidate.get_text(" ", strip=True))
        if parsed and len(parsed) <= 80:
            version_name = parsed
            break

    # Try structured version rows.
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

    # Fallback: scan the whole sidebar/page for a version block.
    if not version_name:
        text = soup.get_text(" ", strip=True)

        version_match = re.search(
            r"(?:current|latest)\s+version\s*:?\s*([^\n\r•]+)",
            text,
            flags=re.IGNORECASE,
        )
        if version_match:
            version_name = parse_version_name(version_match.group(1))

        released_match = re.search(
            r"version\s+released\s*:?\s*(.*?)(?:downloads|rating|$)",
            text,
            flags=re.IGNORECASE,
        )
        if released_match and not released_at:
            released_at = parse_datetime_text(released_match.group(1))

        download_match = re.search(
            r"downloads\s*:?\s*([\d,]+)",
            text,
            flags=re.IGNORECASE,
        )
        if download_match and downloads is None:
            downloads = parse_int(download_match.group(1))

    return {
        "name": version_name,
        "released_at": released_at,
        "downloads": downloads,
        "rating_average": rating_average,
        "rating_count": rating_count,
    }


def extract_screenshots(soup, page_url):
    urls = []
    seen = set()

    # XenForo image attachments often use .lbLink or bbImage wrappers.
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
        # Prefer full-size source from data-src or lazy-load attributes.
        src = (
            img.get("data-src")
            or img.get("data-full-url")
            or img.get("src")
        )

        if not src:
            continue

        absolute = normalize_url(page_url, src)
        if not absolute:
            continue

        lowered = absolute.lower()

        skip_markers = [
            "smiley",
            "emoji",
            "placeholder",
            "resource_icon",
            "avatar",
            "user_banner",
            "badge",
            "icon.png",
            "logo",
        ]

        if any(marker in lowered for marker in skip_markers):
            continue

        if absolute not in seen:
            seen.add(absolute)
            urls.append(absolute)

    return urls


def extract_videos(soup, page_url):
    videos = []
    seen = set()

    def is_video_url(url):
        if not url:
            return False

        lowered = url.lower()

        # Exclude channels/users/playlists unless they are actual watch/embed URLs.
        excluded_fragments = [
            "youtube.com/user/",
            "youtube.com/channel/",
            "youtube.com/c/",
            "youtube.com/@",
            "youtube.com/playlist",
            "vimeo.com/channels/",
            "vimeo.com/groups/",
        ]

        if any(fragment in lowered for fragment in excluded_fragments):
            return False

        return any(
            marker in lowered
            for marker in [
                "youtube.com/watch",
                "youtu.be/",
                "youtube.com/embed/",
                "player.vimeo.com/video/",
                "vimeo.com/",
            ]
        )

    def normalize_youtube_embed(url):
        """Convert common YouTube formats into a consistent embed URL."""
        watch_match = re.search(
            r"(?:youtube\.com/watch\?v=|youtu\.be/)([A-Za-z0-9_-]{6,})",
            url,
        )
        if watch_match:
            return f"https://www.youtube.com/embed/{watch_match.group(1)}"

        return url

    for iframe in soup.select("iframe[src]"):
        src = iframe.get("src")
        absolute = normalize_url(page_url, src)

        if not is_video_url(absolute):
            continue

        normalized = normalize_youtube_embed(absolute)

        if normalized not in seen:
            seen.add(normalized)
            videos.append({
                "type": "embed",
                "url": normalized,
                "original_url": absolute,
            })

    for anchor in soup.select("a[href]"):
        href = anchor.get("href")
        absolute = normalize_url(page_url, href)

        if not is_video_url(absolute):
            continue

        normalized = normalize_youtube_embed(absolute)

        if normalized not in seen:
            seen.add(normalized)
            videos.append({
                "type": "link",
                "url": normalized,
                "original_url": absolute,
            })

    return videos


def extract_tags(soup):
    tags = []

    selectors = [
        ".tagItem",
        ".inlineModTags a",
        ".block--tags a",
        "a[href*='/tags/']",
        ".resourceDetails a[href*='tags']",
    ]

    for selector in selectors:
        for anchor in soup.select(selector):
            text = anchor.get_text(strip=True)
            if text and text.lower() not in {"all tags", "view all"}:
                if text not in tags:
                    tags.append(text)

    return tags


def scrape_detail_page(client, mod_url):
    response = client.get(mod_url)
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
        "scraped_at": datetime.now(timezone.utc).isoformat(),
    }


def get_pending_mod_ids(conn, limit):
    """
    Select mods for enrichment or re-verification.

    Priority:
      1. Never scraped
      2. Existing records with incomplete/suspicious data
      3. Oldest detail scrape
    """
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
                d.scraped_at IS NULL
                OR julianday('now') - julianday(d.scraped_at) >= ?
                OR d.first_release_date IS NULL
                OR d.last_update_date IS NULL
                OR d.rating_average IS NULL
                OR d.subscriptions = 0
            )
        ORDER BY
            CASE WHEN d.scraped_at IS NULL THEN 0 ELSE 1 END,
            CASE
                WHEN d.first_release_date IS NULL
                  OR d.last_update_date IS NULL
                  OR d.rating_average IS NULL
                  OR d.subscriptions = 0
                THEN 0
                ELSE 1
            END,
            d.scraped_at ASC,
            m.downloads DESC
        LIMIT ?
        """,
        (float(DETAIL_REFRESH_DAYS), limit),
    )
    return cursor.fetchall()


def main():
    if not os.path.exists(REPO_DB_PATH):
        print(f"Database not found at {REPO_DB_PATH}. Run the listing scraper first.")
        return

    conn = sqlite3.connect(REPO_DB_PATH)
    conn.execute("PRAGMA busy_timeout = 30000")
    init_detail_table(conn)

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
                        screenshots_json, videos_json, tags_json, scraped_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        details["scraped_at"],
                    ),
                )
                conn.commit()
                success += 1
            except Exception as exc:
                failed += 1
                print(f"Failed to enrich {resource_id}: {exc}")

            time.sleep(REQUEST_DELAY_SECONDS)

    conn.close()
    print(f"Detail scraper finished. Success={success}, Failed={failed}")


if __name__ == "__main__":
    main()
