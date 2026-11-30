# BeamNG Mod Index API 🚗💨

A fully automated, serverless API that indexes mods from the BeamNG.drive community repository. 

This project uses a Python web scraper to automatically pull mod data every 6 hours, commits the updated SQLite database to GitHub, and serves the data globally via a FastAPI backend hosted on Vercel.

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
*   **`POST /mods`**: Manually upload a new mod with an image (requires GitHub token env vars).

## 🚀 Local Development

1. **Clone the repository**:
   ```bash
   git clone https://github.com/Neon727/BeamNG-Mod-Index-API
   cd BeamNG-Mod-Index-API
