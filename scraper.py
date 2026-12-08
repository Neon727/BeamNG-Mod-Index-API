import os
import re
import sqlite3
import time
from datetime import date
from urllib.parse import parse_qs, urlparse

import httpx
from bs4 import BeautifulSoup


REPO_DB_PATH = "databases/mods.db"

CATEGORIES = {
    "vehicles": "https://www.beamng.com/resources/categories/vehicles.2/",
    "scenarios": "https://www.beamng.com/resources/categories/scenarios.8/",
    "maps": "https://www.beamng.com/resources/categories/terrains-levels-maps.9/",
    "ui_apps": "https://www.beamng.com/resources/categories/user-interface-apps.10/",
    "license_plates": "https://www.beamng.com/resources/categories/license-plates.15/",
    "sounds": "https://www.beamng.com/resources/categories/sounds.13/",
    "track_builder": "https://www.beamng.com/resources/categories/track-builder.17/",
    "mods_of_mods": "https://www.beamng.com/resources/categories/mods-of-mods.7/",
    "skins": "https://www.beamng.com/resources/categories/skins.12/",
    "automation": "https://www.beamng.com/resources/categories/automation.16/",
}


def save_last_page(cursor, conn, category_name, page):
    """Insert or update the saved page for a category."""
    cursor.execute(
        """
        INSERT INTO scraper_state (category, last_page)
        VALUES (?, ?)
        ON CONFLICT(category) DO UPDATE SET last_page = excluded.last_page
        """,
        (category_name, page),
    )
    conn.commit()


def page_number_from_url(url):
    """Return the ?page= number, or 1 if there is no page parameter."""
    query = parse_qs(urlparse(str(url)).query)
    try:
        return int(query.get("page", ["1"])[0])
    except (TypeError, ValueError):
        return 1


def run_scraper():
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }

    os.makedirs(os.path.dirname(REPO_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(REPO_DB_PATH)
    cursor = conn.cursor()

    # UPDATED SCHEMA: id is now the BeamNG Resource ID (No AUTOINCREMENT)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS mods (
            id INTEGER PRIMARY KEY,
            title TEXT NOT NULL,
            author TEXT NOT NULL,
            category TEXT NOT NULL,
            mod_url TEXT,
            image_url TEXT,
            downloads INTEGER DEFAULT 0,
            indexed_at TEXT NOT NULL
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS scraper_state (
            category TEXT PRIMARY KEY,
            last_page INTEGER DEFAULT 1
        )
        """
    )
    conn.commit()

    total_added = 0
    total_updated = 0

    with httpx.Client(
        headers=headers,
        follow_redirects=True,
        timeout=30.0,
    ) as client:
        for category_name, base_url in CATEGORIES.items():
            category_added = 0
            category_updated = 0

            cursor.execute(
                "SELECT last_page FROM scraper_state WHERE category = ?",
                (category_name,),
            )
            row = cursor.fetchone()
            current_page = row[0] if row else 1

            pages_to_scrape = 20
            pages_scraped = 0

            while pages_scraped < pages_to_scrape:
                target_url = (
                    base_url
                    if current_page == 1
                    else f"{base_url}?page={current_page}"
                )

                try:
                    response = client.get(target_url)
                except httpx.HTTPError as exc:
                    print(f"[{category_name}] Request failed for {target_url}: {exc}")
                    break

                final_page = page_number_from_url(response.url)
                print(
                    f"[{category_name}] Requested page {current_page}; "
                    f"final URL is {response.url} (page {final_page})"
                )

                if final_page < current_page:
                    print(
                        f"[{category_name}] Redirected from page {current_page} "
                        f"to page {final_page}; resetting to page 1."
                    )
                    save_last_page(cursor, conn, category_name, 1)
                    break

                if response.status_code == 404:
                    print(
                        f"[{category_name}] Got 404 on page {current_page}; "
                        "resetting to page 1."
                    )
                    save_last_page(cursor, conn, category_name, 1)
                    break

                response.raise_for_status()
                soup = BeautifulSoup(response.text, "html.parser")
                items = soup.select(".resourceListItem")

                print(
                    f"[{category_name}] Page {current_page}: "
                    f"Found {len(items)} items."
                )

                if not items:
                    print(
                        f"[{category_name}] No items found on page "
                        f"{current_page}; resetting to page 1."
                    )
                    save_last_page(cursor, conn, category_name, 1)
                    break

                page_new = 0
                page_updated = 0

                for item in items:
                    title_links = item.select("h3.title a")
                    if not title_links:
                        continue

                    title_link = title_links[-1]
                    title = title_link.get_text(strip=True)
                    mod_link = title_link.get("href", "")

                    # --- Extract BeamNG Resource ID ---
                    id_match = re.search(r"\.(\d+)", mod_link)
                    if not id_match:
                        continue  # Skip if no ID found in URL
                    resource_id = int(id_match.group(1))

                    if mod_link.startswith("http"):
                        mod_url = mod_link
                    else:
                        mod_url = f"https://www.beamng.com/{mod_link.lstrip('/')}"

                    author_tag = (
                        item.select_one(".resourceDetails .username")
                        or item.select_one(".resourceDetails a")
                    )
                    author = author_tag.get_text(strip=True) if author_tag else "Unknown"

                    downloads = 0
                    stats_block = item.select_one(".resourceStats")
                    if stats_block:
                        for dt in stats_block.select("dt"):
                            if "download" in dt.get_text(" ", strip=True).lower():
                                dd = dt.find_next_sibling("dd")
                                if dd:
                                    digits = re.sub(
                                        r"[^\d]",
                                        "",
                                        dd.get_text(" ", strip=True),
                                    )
                                    if digits:
                                        downloads = int(digits)
                                break

                    image_url = ""
                    img_tag = item.select_one(".resourceIcon img")
                    if img_tag:
                        img_src = img_tag.get("data-src") or img_tag.get("src", "")
                        if img_src and "resource_icon.png" not in img_src:
                            if img_src.startswith("http"):
                                image_url = img_src
                            else:
                                image_url = (
                                    f"https://www.beamng.com/"
                                    f"{img_src.lstrip('/')}"
                                )

                    # Use the extracted resource_id for the fallback image URL
                    if not image_url:
                        folder = str(resource_id // 1000)
                        image_url = (
                            "https://www.beamng.com/data/resource_icons/"
                            f"{folder}/{resource_id}.jpg"
                        )

                    # --- Database Logic: UPSERT using BeamNG ID ---
                    # Check if it exists for accurate "new" vs "updated" counting
                    cursor.execute("SELECT id FROM mods WHERE id = ?", (resource_id,))
                    exists = cursor.fetchone()

                    cursor.execute(
                        """
                        INSERT INTO mods (
                            id, title, author, category, mod_url,
                            image_url, downloads, indexed_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            title = excluded.title,
                            author = excluded.author,
                            downloads = excluded.downloads,
                            image_url = excluded.image_url,
                            mod_url = excluded.mod_url
                        """,
                        (
                            resource_id,
                            title,
                            author,
                            category_name,
                            mod_url,
                            image_url,
                            downloads,
                            str(date.today()),
                        ),
                    )

                    if exists:
                        page_updated += 1
                        category_updated += 1
                    else:
                        page_new += 1
                        category_added += 1

                conn.commit()
                conn.execute("VACUUM")
                print(
                    f"  -> Added {page_new} new | "
                    f"Updated {page_updated} stats."
                )

                current_page += 1
                pages_scraped += 1
                save_last_page(cursor, conn, category_name, current_page)

                time.sleep(0.5)

            total_added += category_added
            total_updated += category_updated
            print(
                f"Finished '{category_name}': "
                f"{category_added} new, {category_updated} updated.\n"
            )

    conn.close()
    print(
        f"Scraper finished! Added {total_added} new mods, "
        f"updated stats for {total_updated} mods."
    )


if __name__ == "__main__":
    run_scraper()
