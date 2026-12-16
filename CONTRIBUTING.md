# Contributing

Thanks for helping improve the BeamNG Mod Index API.

## Before You Start

- Read `DEVELOPMENT.md` for setup and architecture.
- Keep changes scoped to one component: API, scraper, workflow, or SDK.
- Do not commit secrets or local databases.
- Follow existing Python style and public SDK method behavior.

## Making a Change

1. Create a focused branch.
2. Add or update tests when behavior changes.
3. Update the relevant README or developer documentation.
4. Run the smallest checks that cover the changed component.
5. Review the diff for unrelated files and generated artifacts.

Useful checks:

```bash
# API and scraper syntax
python -m py_compile api/main.py scraper.py detail_scraper.py

# Python SDK
python -m py_compile sdk/python/beamng_api/*.py
pytest -q sdk/python

# Node SDK
cd sdk/node && npm run build

# Go SDK
cd sdk/go/beamng_api && go test ./...
```

## Pull Requests

Describe the user-visible behavior or developer workflow that changed, list the checks you ran, and call out environment or database migrations. For scraper or API changes, include a sample request or command and the relevant result.

This project is unofficial and community-built. Preserve its terms and attribution, and do not send API keys or credentials to external download or mod hosts.
