import httpx
import time
from typing import Optional, Generator, Any

class BeamNGClient:
    """
    A Python SDK for the BeamNG Mod Index API.
    Docs: https://beamng-api.neondoesstuff.com/docs
    """
    def __init__(self, api_key: Optional[str] = None):
        self.base_url = "https://beamng-api.neondoesstuff.com"
        self.headers = {"User-Agent": "BeamNG-Python-SDK/1.0.0"}
        if api_key:
            self.headers["X-API-Key"] = api_key
        
        self.client = httpx.Client(base_url=self.base_url, headers=self.headers, timeout=15.0)

    def _request(self, endpoint: str, params: dict = None) -> dict:
        """Helper to handle requests and 429 Rate Limits automatically."""
        try:
            response = self.client.get(endpoint, params=params)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 429:
                # Read the reset time from your API headers
                reset_time = int(e.response.headers.get("X-RateLimit-Reset", time.time() + 60))
                sleep_time = max(1, reset_time - int(time.time()))
                print(f"Rate limit hit! Sleeping for {sleep_time} seconds...")
                time.sleep(sleep_time)
                # Retry once after sleeping
                response = self.client.get(endpoint, params=params)
                response.raise_for_status()
                return response.json()
            raise

    def get_mods(self, page: int = 1, limit: int = 10, category: Optional[str] = None, 
                 exclude_category: Optional[str] = None, author: Optional[str] = None, 
                 sort: str = "newest") -> dict:
        """Fetch a paginated list of mods."""
        params = {
            "page": page, "limit": limit, "sort": sort,
            "category": category, "exclude_category": exclude_category, "author": author
        }
        params = {k: v for k, v in params.items() if v is not None}
        return self._request("/mods", params=params)

    # ... (keep get_mod, search, get_categories, get_stats the same) ...

    def iter_all_mods(self, category: Optional[str] = None, limit: int = 50, delay: float = 1.0) -> Generator[dict, None, None]:
        """
        Generator that automatically paginates. 
        Includes a built-in delay to prevent rate-limiting.
        """
        page = 1
        while True:
            data = self.get_mods(page=page, limit=limit, category=category)
            mods = data.get("data", [])
            
            if not mods:
                break
                
            for mod in mods:
                yield mod
                
            total_pages = (data.get("total", 0) + limit - 1) // limit
            if page >= total_pages:
                break
                
            page += 1
            
            # THROTTLE: Sleep between pages to respect rate limits
            time.sleep(delay)
