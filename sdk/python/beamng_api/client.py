import httpx
import time
import asyncio
import random
import os
import csv
import sys
import threading
from typing import Optional, Generator, AsyncGenerator, List, Dict, Callable
from tqdm import tqdm
from concurrent.futures import ThreadPoolExecutor

from .models import (
    Mod,
    ModListResponse,
    StatsResponse,
    CategoriesResponse,
    Categories,
)
from .exceptions import (
    BeamNGError,
    BeamNGRateLimitError,
    BeamNGNotFoundError,
    parse_retry_after,
)

# ==========================================
# 🟢 SYNCHRONOUS CLIENT
# ==========================================
class BeamNGClient:
    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.base_url = (base_url or "https://beamng-api.neondoesstuff.com").rstrip("/")
        self.headers = {"User-Agent": "BeamNG-Python-SDK/1.6.1"}
        if api_key:
            self.headers["X-API-Key"] = api_key

        self.client = httpx.Client(
            base_url=self.base_url,
            headers=self.headers,
            timeout=20.0,
            follow_redirects=True,
        )
        self._cache: Dict[int, Mod] = {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.client.close()

    def _request(self, endpoint: str, params: dict = None) -> dict:
        retries = 3
        rl_retries = 3
        for attempt in range(retries):
            try:
                response = self.client.get(endpoint, params=params)
            except httpx.RequestError as e:
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)
                    continue
                raise BeamNGError(f"API request failed: {e}")

            rl_attempt = 0
            while response.status_code == 429 and rl_attempt < rl_retries:
                time.sleep(min(parse_retry_after(response.headers.get("Retry-After")), 60.0))
                try:
                    response = self.client.get(endpoint, params=params)
                except httpx.RequestError as e:
                    raise BeamNGError(f"API request failed: {e}")
                rl_attempt += 1

            if response.status_code == 404:
                raise BeamNGNotFoundError("The requested resource was not found.")
            if response.status_code == 429:
                raise BeamNGRateLimitError(
                    "Rate limit exceeded. Please slow down.",
                    retry_after_seconds=parse_retry_after(response.headers.get("Retry-After")),
                )
            if response.status_code >= 500 and attempt < retries - 1:
                time.sleep(2 ** attempt)
                continue

            try:
                response.raise_for_status()
            except httpx.HTTPStatusError:
                raise BeamNGError(f"API request failed with status {response.status_code}")

            return response.json()

        raise BeamNGError("API request failed after retries")

    def get_mods(
        self,
        page: int = 1,
        limit: int = 10,
        category: Optional[str] = None,
        exclude_category: Optional[str] = None,
        author: Optional[str] = None,
        sort: str = "newest",
    ) -> ModListResponse:
        params = {
            "page": page,
            "limit": limit,
            "sort": sort,
            "category": category,
            "exclude_category": exclude_category,
            "author": author,
        }
        params = {k: v for k, v in params.items() if v is not None}
        return ModListResponse(**self._request("/mods", params=params))

    def get_mod(self, mod_id: int, bypass_cache: bool = False) -> Mod:
        if not bypass_cache and mod_id in self._cache:
            return self._cache[mod_id]
        mod = Mod(**self._request(f"/mods/{mod_id}"))
        self._cache[mod_id] = mod
        return mod

    def get_multiple_mods(self, mod_ids: List[int]) -> List[Mod]:
        """Fetches multiple mods concurrently using ThreadPoolExecutor."""
        results = []
        with ThreadPoolExecutor(max_workers=10) as executor:
            for mod in executor.map(self.get_mod, mod_ids):
                results.append(mod)
        return results

    def sync_mods(
        self,
        local_mods: Dict[int, str],
        delay: float = 0.1,
        max_concurrency: int = 4,
        on_progress: Optional[Callable[[int, int], None]] = None,
        bypass_cache: bool = True,
    ) -> List[Mod]:
        """
        Given a dictionary of {mod_id: local_version}, returns a list of Mods that are outdated.
        Perfect for mod managers.

        delay: seconds between request submissions (pacing)
        max_concurrency: max worker threads
        on_progress: optional callback(done, total)
        bypass_cache: default True so version checks are fresh
        """
        print(f"Checking {len(local_mods)} local mods for updates...")
        outdated_mods: List[Mod] = []
        total = len(local_mods)
        done = 0
        lock = threading.Lock()

        def check_mod(mod_id: int, local_version: str):
            nonlocal done
            outdated = None
            for attempt in range(3):
                try:
                    mod = self.get_mod(mod_id, bypass_cache=bypass_cache)
                    if mod.details and mod.details.current_version_name:
                        if mod.details.current_version_name != local_version:
                            outdated = mod
                    break
                except BeamNGNotFoundError:
                    break  # Mod was deleted from the repo
                except BeamNGRateLimitError as e:
                    if attempt == 2:
                        break
                    time.sleep(min(getattr(e, "retry_after_seconds", 1.0), 60.0))
                except BeamNGError:
                    break

            with lock:
                if outdated is not None:
                    outdated_mods.append(outdated)
                done += 1
                current = done

            if on_progress:
                on_progress(current, total)

        with ThreadPoolExecutor(max_workers=max_concurrency) as executor:
            futures = []
            for idx, (mod_id, local_version) in enumerate(local_mods.items()):
                if delay > 0 and idx > 0:
                    time.sleep(delay)
                futures.append(executor.submit(check_mod, mod_id, local_version))
            for future in futures:
                future.result()

        return outdated_mods

    def search(self, query: str, include_details: bool = False) -> List[Mod]:
        res = self._request("/mods/search", params={"q": query})
        mods = [Mod(**m) for m in res.get("data", [])]

        if include_details:
            with ThreadPoolExecutor(max_workers=10) as executor:
                mods = list(executor.map(lambda m: self.get_mod(m.id), mods))
        return mods

    def find_mods(
        self,
        query: Optional[str] = None,
        category: Optional[str] = None,
        exclude_category: Optional[str] = None,
        min_downloads: Optional[int] = None,
        sort: str = "downloads",
        page: int = 1,
        limit: int = 50,
    ) -> List[Mod]:
        """One-call search + filter + sort.

        - With `query`: /mods/search, then client-side category + min_downloads filter
          and client-side sort (search endpoint doesn't sort).
        - Without `query`: /mods with server-side sort, category, exclude_category,
          then client-side min_downloads.
        """
        canonical_include = Categories.require(category) if category else None
        canonical_exclude = Categories.require(exclude_category) if exclude_category else None

        if query:
            mods = self.search(query)
            if canonical_include:
                mods = [m for m in mods if (m.category or "").lower() == canonical_include]
            if canonical_exclude:
                mods = [m for m in mods if (m.category or "").lower() != canonical_exclude]
        else:
            res = self.get_mods(
                page=page,
                limit=limit,
                category=canonical_include,
                exclude_category=canonical_exclude,
                sort=sort,
            )
            mods = res.data

        if min_downloads is not None:
            mods = [m for m in mods if (m.downloads or 0) >= min_downloads]

        if query:
            if sort == "downloads":
                mods.sort(key=lambda m: m.downloads or 0, reverse=True)
            elif sort == "newest":
                mods.sort(key=lambda m: m.indexed_at or "", reverse=True)
            elif sort == "title":
                mods.sort(key=lambda m: (m.title or "").lower())

        return mods

    def get_stats(self) -> StatsResponse:
        return StatsResponse(**self._request("/stats"))

    def get_top_mods(self, limit: int = 10) -> ModListResponse:
        return self.get_mods(sort="downloads", limit=limit)

    def get_random_mod(self) -> Mod:
        stats = self.get_stats()
        if stats.total_mods <= 0:
            raise BeamNGError("No mods available.")
        random_page = random.randint(1, stats.total_mods)
        res = self.get_mods(page=random_page, limit=1)
        if res.data:
            return res.data[0]
        return self.get_random_mod()

    def get_categories(self) -> CategoriesResponse:
        """Wrap /categories. Returns counts per category."""
        return CategoriesResponse(**self._request("/categories"))

    def get_category_counts(self) -> Dict[str, int]:
        """Convenience: {category: count}."""
        return {c.category: c.count for c in self.get_categories().categories}

    def is_mod_outdated(self, mod_id: int, local_version: str) -> bool:
        mod = self.get_mod(mod_id)
        if mod.details and mod.details.current_version_name:
            return mod.details.current_version_name != local_version
        return False

    def export_to_csv(self, mods: List[Mod], filename: str):
        if not mods:
            return
        headers = ["id", "title", "author", "category", "downloads", "download_url", "current_version_name"]
        with open(filename, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            for mod in mods:
                writer.writerow({
                    "id": mod.id,
                    "title": mod.title,
                    "author": mod.author,
                    "category": mod.category,
                    "downloads": mod.downloads,
                    "download_url": mod.details.download_url if mod.details else None,
                    "current_version_name": mod.details.current_version_name if mod.details else None,
                })
        print(f"Exported {len(mods)} mods to {filename}")

    def iter_all_mods(self, category: Optional[str] = None, limit: int = 50, delay: float = 1.0) -> Generator[Mod, None, None]:
        page = 1
        while True:
            data = self.get_mods(page=page, limit=limit, category=category)
            if not data.data:
                break
            for mod in data.data:
                yield mod
            if page >= (data.total + limit - 1) // limit:
                break
            page += 1
            time.sleep(delay)

    def download_mod(
        self,
        mod_id: int,
        save_directory: str = ".",
        progress_callback: Optional[Callable[[int, int, float], None]] = None,
    ) -> str:
        mod = self.get_mod(mod_id)
        if not mod.details or not mod.details.download_url:
            raise BeamNGError("No download URL available.")

        os.makedirs(save_directory, exist_ok=True)
        safe_title = "".join([c for c in mod.title if c.isalpha() or c.isdigit() or c in ' -_']).strip() or str(mod.id)
        filepath = os.path.join(save_directory, f"{safe_title}.zip")

        use_tqdm = sys.stderr is not None and progress_callback is None
        bar = tqdm(desc=safe_title, total=None, unit='iB', unit_scale=True, unit_divisor=1024) if use_tqdm else None

        dl_headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "*/*",
        }
        timeout = httpx.Timeout(connect=15.0, read=30.0, write=15.0, pool=15.0)

        try:
            with httpx.Client(headers=dl_headers, follow_redirects=True, timeout=timeout) as dl_client:
                with dl_client.stream("GET", mod.details.download_url) as response:
                    response.raise_for_status()

                    ctype = (response.headers.get("content-type") or "").lower()
                    if "text/html" in ctype:
                        raise BeamNGError("Download URL returned HTML instead of a zip.")

                    total_size = int(response.headers.get("content-length") or 0)
                    if bar:
                        bar.total = total_size or None

                    downloaded = 0
                    with open(filepath, "wb") as f:
                        for data in response.iter_raw():
                            if not data:
                                continue
                            size = f.write(data)
                            downloaded += size
                            if bar:
                                bar.update(size)
                            if progress_callback:
                                percent = (downloaded / total_size * 100) if total_size > 0 else 0
                                progress_callback(downloaded, total_size, percent)
        except httpx.TimeoutException as e:
            raise BeamNGError(f"Download timed out: {e}") from e
        except httpx.RequestError as e:
            raise BeamNGError(f"Download request failed: {e}") from e
        finally:
            if bar:
                bar.close()

        return filepath
        
    def get_mods_by_category(
        self,
        category: str,
        page: int = 1,
        limit: int = 50,
        sort: str = "newest",
    ) -> ModListResponse:
        canonical = Categories.require(category)  # raises on typos
        return self.get_mods(page=page, limit=limit, category=canonical, sort=sort)

    def download_multiple_mods(self, mod_ids: List[int], save_directory: str = "."):
        """Downloads multiple mods concurrently with a single master progress bar."""
        os.makedirs(save_directory, exist_ok=True)
        print(f"Starting bulk download of {len(mod_ids)} mods...")

        def worker(mid):
            try:
                self.download_mod(mid, save_directory)
            except Exception as e:
                print(f"Failed to download mod {mid}: {e}")

        with ThreadPoolExecutor(max_workers=5) as executor:
            list(tqdm(executor.map(worker, mod_ids), total=len(mod_ids), desc="Total Download Progress"))

        print("Bulk download complete!")

    def download_screenshots(self, mod_id: int, save_directory: str = "screenshots"):
        mod = self.get_mod(mod_id)
        if not mod.details or not mod.details.screenshots:
            raise BeamNGError("No screenshots available for this mod.")
        os.makedirs(save_directory, exist_ok=True)
        for i, url in enumerate(mod.details.screenshots):
            response = self.client.get(url)
            response.raise_for_status()
            filepath = os.path.join(save_directory, f"{mod.id}_{i+1}.jpg")
            with open(filepath, "wb") as f:
                f.write(response.content)
        print(f"Saved {len(mod.details.screenshots)} screenshots to {save_directory}/")


# ==========================================
# 🔵 ASYNCHRONOUS CLIENT
# ==========================================
class AsyncBeamNGClient:
    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.base_url = (base_url or "https://beamng-api.neondoesstuff.com").rstrip("/")
        self.headers = {"User-Agent": "Async-BeamNG-Python-SDK/1.6.1"}
        if api_key:
            self.headers["X-API-Key"] = api_key
        self.client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=self.headers,
            timeout=20.0,
            follow_redirects=True,
        )
        self._cache: Dict[int, Mod] = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.client.aclose()

    async def _request(self, endpoint: str, params: dict = None) -> dict:
        retries = 3
        rl_retries = 3
        for attempt in range(retries):
            try:
                response = await self.client.get(endpoint, params=params)
            except httpx.RequestError as e:
                if attempt < retries - 1:
                    await asyncio.sleep(2 ** attempt)
                    continue
                raise BeamNGError(f"API request failed: {e}")

            rl_attempt = 0
            while response.status_code == 429 and rl_attempt < rl_retries:
                await asyncio.sleep(min(parse_retry_after(response.headers.get("Retry-After")), 60.0))
                try:
                    response = await self.client.get(endpoint, params=params)
                except httpx.RequestError as e:
                    raise BeamNGError(f"API request failed: {e}")
                rl_attempt += 1

            if response.status_code == 404:
                raise BeamNGNotFoundError("Not found.")
            if response.status_code == 429:
                raise BeamNGRateLimitError(
                    "Rate limit exceeded.",
                    retry_after_seconds=parse_retry_after(response.headers.get("Retry-After")),
                )
            if response.status_code >= 500 and attempt < retries - 1:
                await asyncio.sleep(2 ** attempt)
                continue

            try:
                response.raise_for_status()
            except httpx.HTTPStatusError:
                raise BeamNGError(f"API request failed: {response.status_code}")

            return response.json()

        raise BeamNGError("API request failed after retries")

    async def get_mods(
        self,
        page: int = 1,
        limit: int = 10,
        category: Optional[str] = None,
        exclude_category: Optional[str] = None,
        author: Optional[str] = None,
        sort: str = "newest",
    ) -> ModListResponse:
        params = {
            "page": page,
            "limit": limit,
            "sort": sort,
            "category": category,
            "exclude_category": exclude_category,
            "author": author,
        }
        params = {k: v for k, v in params.items() if v is not None}
        return ModListResponse(**await self._request("/mods", params=params))

    async def get_mod(self, mod_id: int, bypass_cache: bool = False) -> Mod:
        if not bypass_cache and mod_id in self._cache:
            return self._cache[mod_id]
        mod = Mod(**await self._request(f"/mods/{mod_id}"))
        self._cache[mod_id] = mod
        return mod

    async def get_multiple_mods(self, mod_ids: List[int]) -> List[Mod]:
        """Fetches multiple mods concurrently using asyncio.gather()."""
        tasks = [self.get_mod(mid) for mid in mod_ids]
        return await asyncio.gather(*tasks)

    async def sync_mods(
        self,
        local_mods: Dict[int, str],
        delay: float = 0.1,
        max_concurrency: int = 4,
        on_progress: Optional[Callable[[int, int], None]] = None,
        bypass_cache: bool = True,
    ) -> List[Mod]:
        """Async version of sync_mods with pacing and concurrency cap."""
        outdated_mods: List[Mod] = []
        total = len(local_mods)
        done = 0
        sem = asyncio.Semaphore(max_concurrency)
        pace_lock = asyncio.Lock()
        last_slot = 0.0
        loop = asyncio.get_running_loop()

        async def pace():
            nonlocal last_slot
            if delay <= 0:
                return
            async with pace_lock:
                now = loop.time()
                wait = last_slot + delay - now
                if wait > 0:
                    await asyncio.sleep(wait)
                last_slot = loop.time()

        async def check_mod(mod_id: int, local_version: str):
            nonlocal done
            async with sem:
                outdated = None
                for attempt in range(3):
                    await pace()
                    try:
                        mod = await self.get_mod(mod_id, bypass_cache=bypass_cache)
                        if mod.details and mod.details.current_version_name:
                            if mod.details.current_version_name != local_version:
                                outdated = mod
                        break
                    except BeamNGNotFoundError:
                        break
                    except BeamNGRateLimitError as e:
                        if attempt == 2:
                            break
                        await asyncio.sleep(min(getattr(e, "retry_after_seconds", 1.0), 60.0))
                    except BeamNGError:
                        break

                if outdated is not None:
                    outdated_mods.append(outdated)
                done += 1
                current = done

            if on_progress:
                on_progress(current, total)

        await asyncio.gather(*(check_mod(mid, lv) for mid, lv in local_mods.items()))
        return outdated_mods

    async def get_top_mods(self, limit: int = 10) -> ModListResponse:
        return await self.get_mods(sort="downloads", limit=limit)

    async def get_random_mod(self) -> Mod:
        stats = await self.get_stats()
        if stats.total_mods <= 0:
            raise BeamNGError("No mods available.")
        random_page = random.randint(1, stats.total_mods)
        res = await self.get_mods(page=random_page, limit=1)
        return res.data[0] if res.data else await self.get_random_mod()

    async def search(self, query: str, include_details: bool = False) -> List[Mod]:
        res = await self._request("/mods/search", params={"q": query})
        mods = [Mod(**m) for m in res.get("data", [])]

        if include_details:
            mods = await asyncio.gather(*(self.get_mod(m.id) for m in mods))
        return mods

    async def get_stats(self) -> StatsResponse:
        return StatsResponse(**await self._request("/stats"))

    async def get_categories(self) -> CategoriesResponse:
        return CategoriesResponse(**await self._request("/categories"))

    async def get_category_counts(self) -> Dict[str, int]:
        resp = await self.get_categories()
        return {c.category: c.count for c in resp.categories}

    async def get_mods_by_category(
        self,
        category: str,
        page: int = 1,
        limit: int = 50,
        sort: str = "newest",
    ) -> ModListResponse:
        canonical = Categories.require(category)
        return await self.get_mods(page=page, limit=limit, category=canonical, sort=sort)

    async def find_mods(
        self,
        query: Optional[str] = None,
        category: Optional[str] = None,
        exclude_category: Optional[str] = None,
        min_downloads: Optional[int] = None,
        sort: str = "downloads",
        page: int = 1,
        limit: int = 50,
    ) -> List[Mod]:
        canonical_include = Categories.require(category) if category else None
        canonical_exclude = Categories.require(exclude_category) if exclude_category else None

        if query:
            mods = await self.search(query)
            if canonical_include:
                mods = [m for m in mods if (m.category or "").lower() == canonical_include]
            if canonical_exclude:
                mods = [m for m in mods if (m.category or "").lower() != canonical_exclude]
        else:
            res = await self.get_mods(
                page=page,
                limit=limit,
                category=canonical_include,
                exclude_category=canonical_exclude,
                sort=sort,
            )
            mods = res.data

        if min_downloads is not None:
            mods = [m for m in mods if (m.downloads or 0) >= min_downloads]

        if query:
            if sort == "downloads":
                mods.sort(key=lambda m: m.downloads or 0, reverse=True)
            elif sort == "newest":
                mods.sort(key=lambda m: m.indexed_at or "", reverse=True)
            elif sort == "title":
                mods.sort(key=lambda m: (m.title or "").lower())

        return mods

    async def is_mod_outdated(self, mod_id: int, local_version: str) -> bool:
        mod = await self.get_mod(mod_id)
        if mod.details and mod.details.current_version_name:
            return mod.details.current_version_name != local_version
        return False

    async def export_to_csv(self, mods: List[Mod], filename: str):
        if not mods:
            return

        def _write():
            headers = ["id", "title", "author", "category", "downloads", "download_url", "current_version_name"]
            with open(filename, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=headers)
                writer.writeheader()
                for mod in mods:
                    writer.writerow({
                        "id": mod.id,
                        "title": mod.title,
                        "author": mod.author,
                        "category": mod.category,
                        "downloads": mod.downloads,
                        "download_url": mod.details.download_url if mod.details else None,
                        "current_version_name": mod.details.current_version_name if mod.details else None,
                    })

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, _write)
        print(f"Exported {len(mods)} mods to {filename}")

    async def iter_all_mods(
        self,
        category: Optional[str] = None,
        limit: int = 50,
        delay: float = 1.0,
    ) -> AsyncGenerator[Mod, None]:
        page = 1
        while True:
            data = await self.get_mods(page=page, limit=limit, category=category)
            if not data.data:
                break
            for mod in data.data:
                yield mod
            if page >= (data.total + limit - 1) // limit:
                break
            page += 1
            if delay > 0:
                await asyncio.sleep(delay)

    async def download_mod(
        self,
        mod_id: int,
        save_directory: str = ".",
        progress_callback: Optional[Callable[[int, int, float], None]] = None,
    ) -> str:
        mod = await self.get_mod(mod_id)
        if not mod.details or not mod.details.download_url:
            raise BeamNGError("No download URL available for this mod.")

        os.makedirs(save_directory, exist_ok=True)
        safe_title = "".join([c for c in mod.title if c.isalpha() or c.isdigit() or c in ' -_']).strip() or str(mod.id)
        filepath = os.path.join(save_directory, f"{safe_title}.zip")

        use_tqdm = sys.stderr is not None and progress_callback is None
        bar = tqdm(desc=safe_title, total=None, unit='iB', unit_scale=True, unit_divisor=1024) if use_tqdm else None

        dl_headers = {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "*/*",
        }
        timeout = httpx.Timeout(connect=15.0, read=30.0, write=15.0, pool=15.0)

        try:
            async with httpx.AsyncClient(headers=dl_headers, follow_redirects=True, timeout=timeout) as dl_client:
                async with dl_client.stream("GET", mod.details.download_url) as response:
                    response.raise_for_status()

                    ctype = (response.headers.get("content-type") or "").lower()
                    if "text/html" in ctype:
                        raise BeamNGError("Download URL returned HTML instead of a zip.")

                    total_size = int(response.headers.get("content-length") or 0)
                    if bar:
                        bar.total = total_size or None

                    downloaded = 0
                    with open(filepath, "wb") as f:
                        async for data in response.aiter_raw():
                            if not data:
                                continue
                            size = f.write(data)
                            downloaded += size
                            if bar:
                                bar.update(size)
                            if progress_callback:
                                percent = (downloaded / total_size * 100) if total_size > 0 else 0
                                progress_callback(downloaded, total_size, percent)
        except httpx.TimeoutException as e:
            raise BeamNGError(f"Download timed out: {e}") from e
        except httpx.RequestError as e:
            raise BeamNGError(f"Download request failed: {e}") from e
        finally:
            if bar:
                bar.close()

        return filepath
    async def download_multiple_mods(self, mod_ids: List[int], save_directory: str = ".", max_concurrency: int = 5):
        """Downloads multiple mods concurrently with a master progress bar."""
        os.makedirs(save_directory, exist_ok=True)
        print(f"Starting bulk download of {len(mod_ids)} mods...")
        sem = asyncio.Semaphore(max_concurrency)
        bar = tqdm(total=len(mod_ids), desc="Total Download Progress")

        async def worker(mid):
            async with sem:
                try:
                    await self.download_mod(mid, save_directory)
                except Exception as e:
                    print(f"Failed to download mod {mid}: {e}")
                finally:
                    bar.update(1)

        try:
            await asyncio.gather(*(worker(mid) for mid in mod_ids))
        finally:
            bar.close()
        print("Bulk download complete!")

    async def download_screenshots(self, mod_id: int, save_directory: str = "screenshots"):
        mod = await self.get_mod(mod_id)
        if not mod.details or not mod.details.screenshots:
            raise BeamNGError("No screenshots available for this mod.")
        os.makedirs(save_directory, exist_ok=True)
        for i, url in enumerate(mod.details.screenshots):
            response = await self.client.get(url)
            response.raise_for_status()
            filepath = os.path.join(save_directory, f"{mod.id}_{i+1}.jpg")
            with open(filepath, "wb") as f:
                f.write(response.content)
        print(f"Saved {len(mod.details.screenshots)} screenshots to {save_directory}/")
