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
