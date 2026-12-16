# Terms of Service & Usage Policy

**Last updated:** December 16, 2026

## 1. Unofficial Community Project
BeamNG Mod Index API is an unofficial, community-built, open-source project. It is **not affiliated with, endorsed by, or sponsored by BeamNG GmbH**.

"BeamNG", "BeamNG.drive", and related marks, assets, and mod content are the property of BeamNG GmbH and their respective mod authors.

## 2. What This Service Is (and Isn't)
- This API provides a **read-only metadata index** of publicly available mod listings (titles, authors, categories, versions, download counts, tags, and media URLs).
- **No mod files are hosted or proxied.** All links returned by the API—including download links, mod page URLs, screenshots, and video links—point directly to their original sources (`beamng.com`).
- The index is refreshed periodically (currently every 6 hours) from public repository pages.
- A public SQLite snapshot of the database is available in the `database` branch of this repository.

## 3. Acceptable Use
Please be respectful of the service and its upstream source:
- **Respect rate limits:** 15 requests/min anonymous, 120 requests/min with an API key.
- **Honor `429` / `Retry-After` responses.** Do not attempt to bypass rate limits, rotate IPs to evade limits, or flood the API.
- **Do not scrape the entire API page-by-page** when the full SQLite database or a free API key is available.
- **Do not use the service for DDoS, credential scanning, injection, or any illegal/abusive activity.**
- Do not misrepresent this API as an official BeamNG service.

## 4. API Keys
- API keys are free and issued through the key flow (`/keys`).
- Keep your API key private. You are responsible for requests made with your key.
- Keys may be revoked or rate-limited if used for abuse or excessive scraping.

## 5. Intellectual Property & Data
- The SDK code in this repository is open source under the repository's `LICENSE` (MIT).
- All mod metadata, images, screenshots, descriptions, and files belong to their original authors and BeamNG GmbH.
- This project claims no ownership over BeamNG content or mod files.

## 6. Availability & "As-Is" Disclaimer
- The API and SDK are provided **"as-is"** and **"as-available"**, without warranties of any kind, express or implied.
- There is **no uptime guarantee or SLA**. The API may be modified, rate-limited, or taken offline at any time.
- The maintainer is not responsible for third-party links, external websites, or downloads initiated from returned URLs.
- **If BeamNG GmbH or a mod author requests changes, restrictions, or removal**, the project will comply promptly.

## 7. Enforcement
Abusive traffic (full-index page scraping, vulnerability scanning, DDoS attempts, or bypassing rate limits) may be blocked automatically or manually at the edge (Vercel Firewall / IP deny rules).

## 8. Removal / Takedown Requests
If you are a BeamNG developer or mod author and would like a specific item removed or the scraper adjusted/slowed down, open an issue or contact the maintainer and it will be handled.

## 9. Changes
These terms may be updated at any time. Continued use of the API after changes means you accept the updated terms.

## 10. Contact
- GitHub: [Neon727/BeamNG-Mod-Index-API](https://github.com/Neon727/BeamNG-Mod-Index-API)
- Developer: [neondoesstuff.com](https://neondoesstuff.com)
