import json
import os
import re
import sqlite3
import time
from datetime import date, datetime, timezone
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup


REPO_DB_PATH = "databases/mods.db"

# How many mod pages to enrich per GitHub Actions run.
DETAIL_LIMIT = int(os.getenv("DETAIL_LIMIT", "50"))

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


def parse_datetime_text(text):
    """Parse XenForo dates like 'Nov 13, 2026 at 8:14 PM'."""
    if not text:
        return None

    text = re.sub(r"\s+at\s+", " ", text.strip())
    formats = [
        "%b %d, %Y %I:%M %p",
        "%B %d, %Y %I:%M %p",
        "%b %d, %Y",
        "%B %d, %Y",
    ]

    for fmt in formats:
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed.replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            continue

    return None


def get_stat_value(soup, label_fragment):
    """
    Extract a stat from the resource sidebar/facts list.
    Example HTML pattern:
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


def extract_current_version(soup):
    """
    Best-effort extraction of the current/latest version block.
    This will likely need tuning once we see real page HTML.
    """
    version_name = None
    released_at = None
    downloads = None
    rating_average = None
    rating_count = None

    # Try common version headings/tabs.
    version_heading = soup.select_one(
        ".block--resourceVersions h3, "
        ".resourceVersion .dataList-row .dataList-cell a, "
        ".tabularTabs--versions .tabs-tab.is-active"
    )
    if version_heading:
        version_name = version_heading.get_text(" ", strip=True)

    # If there is a versions list/table, attempt to pull the first row.
    version_row = soup.select_one(
        ".block--resourceVersions .dataList-row, "
        ".resourceVersions .dataList-row"
    )
    if version_row:
        cells = [c.get_text(" ", strip=True) for c in version_row.select(".dataList-cell")]
        if cells:
            version_name = version_name or cells[0]

        raw_downloads = get_stat_value(version_row, "downloads")
        downloads = parse_int(raw_downloads)

        raw_released = get_stat_value(version_row, "released")
        released_at = parse_datetime_text(raw_released)

        rating_text = version_row.get_text(" ", strip=True)
        rating_match = re.search(
            r"(\d+(?:\.\d+)?)\s*/\s*5(?:\.0)?[^\d]*(\d+)\s*ratings?",
            rating_text,
            flags=re.IGNORECASE,
        )
        if rating_match:
            rating_average = float(rating_match.group(1))
            rating_count = int(rating_match.group(2))

    return {
        "name": version_name,
        "released_at": released_at,
        "downloads": downloads,
        "rating_average": rating_average,
        "rating_count": rating_count,
    }


def extract_screenshots(soup, page_url):
    urls = []

    # Common XenForo attachment/lightbox image selectors.
    candidates = soup.select(
        ".bbImage img, "
        ".lbContainer img, "
        ".message-body .bbWrapper img, "
        ".attachment.image .bbImage img, "
        ".resourceOverview .bbImage img"
    )

    seen = set()
    for img in candidates:
        src = img.get("data-src") or img.get("src")
        if not src:
            continue

        absolute = normalize_url(page_url, src)
        if not absolute:
            continue

        # Skip icons/smilies/placeholders.
        if any(skip in absolute.lower() for skip in ["smiley", "placeholder", "resource_icon"]):
            continue

        if absolute not in seen:
            seen.add(absolute)
            urls.append(absolute)

    return urls


def extract_videos(soup, page_url):
    videos = []
    seen = set()

    # Embedded YouTube/Vimeo links from bbMedia or plain anchors.
    for iframe in soup.select("iframe[src]"):
        src = iframe.get("src")
        if not src:
            continue

        absolute = normalize_url(page_url, src)
        if absolute and absolute not in seen:
            seen.add(absolute)
            videos.append({"type": "embed", "url": absolute})

    for a in soup.select("a[href]"):
        href = a.get("href")
        if not href:
            continue

        lower = href.lower()
        if not any(site in lower for site in ["youtube.com", "youtu.be", "vimeo.com"]):
            continue

        absolute = normalize_url(page_url, href)
        if absolute and absolute not in seen:
            seen.add(absolute)
            videos.append({"type": "link", "url": absolute})

    return videos


def extract_tags(soup):
    tags = []
    for a in soup.select(".tagItem, .inlineModTags a, a[href*='/tags/']"):
        text = a.get_text(strip=True)
        if text and text not in tags:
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
    Prioritize mods that have never been enriched, then oldest scraped.
    """
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT m.id, m.mod_url
        FROM mods AS m
        LEFT JOIN mod_details AS d ON d.id = m.id
        WHERE m.mod_url IS NOT NULL AND m.mod_url != ''
        ORDER BY
            CASE WHEN d.scraped_at IS NULL THEN 0 ELSE 1 END,
            d.scraped_at ASC,
            m.downloads DESC
        LIMIT ?
        """,
        (limit,),
    )
    return cursor.fetchall()


def main():
    if not os.path.exists(REPO_DB_PATH):
        print(f"Database not found at {REPO_DB_PATH}. Run the listing scraper first.")
        return

    conn = sqlite3.connect(REPO_DB_PATH)
    init_detail_table(conn)

    pending = get_pending_mod_ids(conn, DETAIL_LIMIT)
    print(f"Found {len(pending)} mods to enrich.")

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
