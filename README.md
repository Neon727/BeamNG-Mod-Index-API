# BeamNG Mod Index API 🚗💨

[![PyPI version](https://badge.fury.io/py/beamng-mod-api-wrapper.svg)](https://badge.fury.io/py/beamng-mod-api-wrapper)

A fully automated, serverless API that indexes mods from the BeamNG.drive community repository. 

This project uses a Python web scraper to automatically pull mod data every 6 hours, commits the updated SQLite database to GitHub, and serves the data globally via a FastAPI backend hosted on Vercel.

**[TOS](TOS.md)**

## 🏗️ Architecture

This project uses a unique, zero-cost serverless architecture:
1. **Scraper (Python)**: Runs on a **GitHub Actions** cron job every 6 hours. It scrapes 10 pages per category, updates the SQLite database (`mods.db`), and pushes the updated DB back to the repository.
2. **Database**: A lightweight SQLite database stored directly in the GitHub repository.
3. **API (FastAPI)**: Hosted on **Vercel**. When the API is queried, it fetches the latest `mods.db` from GitHub into a `/tmp` directory and serves the data as JSON.

## 🛣️ API Endpoints

The API is live at: `https://beamng-api.neondoesstuff.com`

*   **`GET /`**: Health check and list of available endpoints.
*   **`GET /docs`**: Interactive Swagger UI documentation (FastAPI built-in).
*   **`GET /mods`**: Get a paginated list of mods.
    *   Query Params: `page` (default 1), `limit` (default 10, max 50), `category` (optional).
*   **`GET /mods/{mod_id}`**: Get a single mod by its database ID.
*   **`GET /mods/search`**: Search mods by title.
    *   Query Params: `q` (required).
*   **`GET /categories`**: Get a list of all categories and their total mod counts.
*   **`GET /stats`**: Get global statistics (total mods, total downloads).
*   **`GET /mods/all`**: Get all mods in the entire database in one response

## Widget
embed this link on your website `https://beamng-api.neondoesstuff.com/widget.js` for an auto-updating widget straight from the API!

example [here](https://beamng-api.neondoesstuff.com/widget)

## 💡 SDK Examples

Check out the `examples/` folder for fully working scripts you can copy-paste!
For local setup and component checks, see [DEVELOPMENT.md](DEVELOPMENT.md). For contribution expectations, see [CONTRIBUTING.md](CONTRIBUTING.md).

## 🚀 Local Development

1. **Clone the repository**:
   ```bash
   git clone https://github.com/Neon727/BeamNG-Mod-Index-API
   cd BeamNG-Mod-Index-API
   ```

2. **Install dependencies**:
   ```bash
   python -m pip install -r api/requirements.txt
   ```

3. **Run the API locally**:
   ```bash
   cd api
   uvicorn main:app --reload
   ```

4. **Run the Scraper locally**:
   ```bash
   python scraper.py
   ```

## ⚙️ Environment Variables

To run the API on Vercel or locally, you need the following environment variables (defined in a `.env` file locally, or in Vercel Project Settings):

*   `GITHUB_REPO`: Required. The repo path used to download `database/mods.db`, e.g. `Neon727/BeamNG-Mod-Index-API`.
*   `DATABASE_URL`: Required for API startup and for API-key/rate-limit storage. Use a PostgreSQL connection string.
*   `ADMIN_SECRET`: Optional admin-dashboard password (default: `supersecretpassword`; set a private value outside local-only testing).
*   `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`: Optional Cloudflare Turnstile settings for API-key creation.

## Mermaid diagram
```mermaid
flowchart LR
    subgraph Scraping["Scheduled ingestion — GitHub Actions"]
        Trigger["Cron every 6 hours<br/>or manual dispatch"] --> Workflow["scraper.yml"]
        Workflow --> Listing["scraper.py<br/>scrapes mod listings"]
        Listing <--> BeamNG["BeamNG community resource pages"]
        Listing --> Mods[("databases/mods.db<br/>mods table")]

        Workflow --> Details["detail_scraper.py<br/>enriches pending/stale mods"]
        Details <--> BeamNG
        Mods --> Details
        Details --> DetailRows[("mod_details table")]
        DetailRows --> Mods
        Workflow --> Backup["Upload database backup artifact"]
        Workflow --> Commit["Commit and push updated database"]
        Mods --> Commit
    end

    Commit --> GitHub[("GitHub repository<br/>databases/mods.db")]

    subgraph Serving["API — Vercel"]
        GitHub -->|"Fetch raw DB when cache expires"| Cache["/tmp/mods.db<br/>1-hour cache"]
        Cache --> FastAPI["FastAPI service"]
        FastAPI --> Routes["REST endpoints<br/>/mods · /mods/{id} · /mods/search<br/>/categories · /stats · /mods/all"]
        FastAPI <--> Neon[("Neon PostgreSQL<br/>API keys and rate limits")]
        Routes -->|"Single-mod endpoint includes<br/>matching detail data when available"| Cache
    end

    subgraph Client["Python SDK"]
        SDK["BeamNGClient<br/>optional X-API-Key"] -->|"HTTPS requests"| FastAPI
        SDK --> ModsCall["get_mods()"]
        SDK --> Iterate["iter_all_mods()<br/>fetches pages with a delay"]
        Iterate --> ModsCall
        ModsCall -->|"GET /mods"| Routes
    end
```

## 📜 License
MIT License

This is an unofficial, community-built API. It is not affiliated with, endorsed by, or sponsored by BeamNG GmbH. All mod data and files belong to their respective creators and BeamNG.
