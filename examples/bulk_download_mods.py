from pathlib import Path
from beamng_api import BeamNGClient

# 1. Define and create the target download folder
save_dir = Path("./downloaded_mods")
save_dir.mkdir(parents=True, exist_ok=True)

# 2. Initialize the client (defaults to https://beamng-api.neondoesstuff.com)
client = BeamNGClient()

# 3. Search for "civetta" and grab the top 3 results
results = client.search("civetta")[:3]

if not results:
    print("No mods found for 'civetta'.")
else:
    print(f"Found {len(results)} mods to download:\n")
    for mod in results:
        print(f"- [{mod.id}] {mod.title} by {mod.author} ({mod.downloads:,} downloads)")

    # 4. Bulk-download all 3 mods into ./downloaded_mods
    mod_ids = [mod.id for mod in results]
    print(f"\nDownloading {len(mod_ids)} mods to '{save_dir}'...")
    client.download_multiple_mods(mod_ids=mod_ids, save_directory=str(save_dir))
    print("Download complete!")
