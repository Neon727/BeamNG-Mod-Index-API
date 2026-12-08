import asyncio
from pathlib import Path
from beamng_api import AsyncBeamNGClient

SAVE_DIR = Path("./downloaded_mods")
SAVE_DIR.mkdir(parents=True, exist_ok=True)


async def search_and_download_concurrently(queries: list[str], top_n: int = 2) -> None:
    async with AsyncBeamNGClient() as client:
        # 1. Run multiple search queries concurrently
        search_tasks = [client.search(q) for q in queries]
        search_results = await asyncio.gather(*search_tasks)

        # Deduplicate mod IDs across all search results
        mods_to_download = {}
        for query, results in zip(queries, search_results):
            print(f"Query '{query}' returned {len(results)} mods.")
            for mod in results[:top_n]:
                mods_to_download[mod.id] = mod

        if not mods_to_download:
            print("No matching mods found.")
            return

        # 2. Download unique mods concurrently (throttled to 3 at a time to stay under rate limits)
        semaphore = asyncio.Semaphore(3)

        async def download_one(mod_id: int, title: str) -> None:
            async with semaphore:
                print(f"Downloading [{mod_id}] {title}...")
                await client.download_mod(mod_id, str(SAVE_DIR))
                print(f"Finished [{mod_id}] {title}")

        await asyncio.gather(
            *(download_one(mod.id, mod.title) for mod in mods_to_download.values())
        )
        print("All concurrent downloads finished!")


if __name__ == "__main__":
    asyncio.run(search_and_download_concurrently(["civetta", "etk", "pessima"], top_n=2))
