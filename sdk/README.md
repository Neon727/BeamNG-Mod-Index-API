# BeamNG API Python SDK

A simple, unofficial Python wrapper for the [BeamNG Mod Index API](https://beamng-api.neondoesstuff.com).

## Installation
```bash
pip install beamng-mod-api-wrapper
```

## Quick Start
```python
from beamng_api import BeamNGClient

# Initialize (API key is optional, but gives you higher rate limits)
client = BeamNGClient()

# Search for a mod
results = client.search("Honda")
print(results['data'][0]['title'])

# Get details for a specific mod (includes direct download URL!)
mod = client.get_mod(12846)
print(mod['details']['download_url'])
```

## Auto-Pagination
You don't have to manually loop through pages. The SDK does it for you!
```python
for mod in client.iter_all_mods(category="scenarios"):
    print(mod['title'])
```
## 🚀 Advanced Usage

### Type-Safe Models
The SDK returns Pydantic models, meaning you get full autocomplete in VS Code.
```python
mod = client.get_mod(12846)
print(mod.title) # Autocomplete works!
print(mod.details.download_url)
```

### Auto-Pagination
```python
for mod in client.iter_all_mods(category="vehicles"):
    print(mod.title)
```

### Random Mod & Direct Downloading
Download a random mod directly to your PC with a built-in progress bar!
```python
random_mod = client.get_random_mod()
client.download_mod(random_mod.id, save_directory="./mods")
```

### Async Support (Discord.py / FastAPI)
```python
from beamng_api import AsyncBeamNGClient

async def main():
    async with AsyncBeamNGClient() as client:
        top = await client.get_top_mods(limit=3)
        for mod in top.data:
            print(mod.title)
```


## 🛠️ Advanced Utilities

### Export to CSV
Exporting to JSON is unnecessary because the models are already Pydantic objects (you can just call `mod.model_dump_json()`). However, exporting a flattened CSV is useful for spreadsheets. We handle the nested `details` flattening for you:
```python
mods = client.get_top_mods(limit=50).data
client.export_to_csv(mods, "top_mods.csv")
```

### Update Checking
Perfect for mod managers. Check if a local mod is outdated:
```python
if client.is_mod_outdated(mod_id=12846, local_version="2.9"):
    print("Time to update this mod!")
```

### Filtering by Author or Category
```python
# Get the top 20 mods by a specific author
author_mods = client.get_mods_by_author("BIGGBOBBY", limit=20)

# Get the newest vehicles
vehicles = client.get_mods_by_category("vehicles", limit=10)
```

### Native JSON Dumping
Because the SDK returns Pydantic models, you can natively dump any mod to JSON without a helper function:
```python
mod = client.get_random_mod()
print(mod.model_dump_json(indent=2))
```

## 💻 Command Line Interface (CLI)
The SDK comes with a built-in command-line tool so you can search, inspect, and download mods directly from your terminal.

### Usage
```bash
# Search for mods
beamng-mod search "honda"

# Get details for a specific mod ID
beamng-mod get 12846

# Download a mod directly to your mods directory
beamng-mod download 12846 --dir ./mods
