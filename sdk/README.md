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
