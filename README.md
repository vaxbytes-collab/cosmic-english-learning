# Cosmic English Learning — Recovery Mirror

A self-hosted recovery mirror for the published Google Sites website:

https://sites.google.com/view/cosmicenglishlearning/

The service uses a real Chromium browser to render public pages, discover same-site navigation, save rendered HTML, capture publicly delivered images/styles/scripts/fonts, and download direct public document links when the origin provides the actual file without authentication.

## What is included

- Chromium-based page rendering for JavaScript-heavy Google Sites pages.
- Recursive discovery of same-site links, with a configurable page limit.
- Local copies of rendered HTML and captured public assets.
- Rewritten internal navigation so pages open from this mirror.
- Direct public document downloads when available.
- Previous HTML versions saved under the persistent history directory.
- JSON status and manifest endpoints.
- Automatic re-scan every 60 seconds.
- Minimal recovery dashboard at /__mirror.

## Important recovery limits

This can only recover content that the published site currently makes available to visitors. It cannot restore deleted pages, private Drive files, unpublished drafts, account data, or assets that Google no longer serves. Some Google Sites widgets and third-party embeds may continue to depend on Google, YouTube, or other original providers. This is a best-effort public-site recovery tool, not a guarantee of a pixel-perfect export of every proprietary Google Sites feature.

The original site's materials identify a CC BY-NC-SA 3.0 license. Preserve attribution, respect the non-commercial condition, and share adaptations under the same license unless the rights holder grants different permission.

## Run locally on Windows

Use PowerShell from the repository folder:

~~~~powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
$env:SOURCE_URL="https://sites.google.com/view/cosmicenglishlearning/"
$env:MIRROR_DIR="./data"
$env:SYNC_INTERVAL_SECONDS="60"
uvicorn app:app --reload
~~~~

Open http://127.0.0.1:8000. The recovered website is served at / and the recovery dashboard is at /__mirror. Scan status is available at /api/status.

## Deploy on Render

1. Open the Render Dashboard and choose New, then Blueprint.
2. Connect this GitHub repository.
3. Render reads the root render.yaml and builds the Dockerfile.
4. Review the service plan and persistent disk size before confirming.
5. After deployment, open the service URL and visit /api/status.

The service writes all recovered pages and history beneath /var/data, which is the attached persistent disk. Render Free web services do not support persistent disks and can spin down while idle, so this always-on one-minute mirror requires a paid web-service instance and separately billed disk storage.

## Configuration

- SOURCE_URL: published Google Sites URL.
- MIRROR_DIR: persistent data directory; Render uses /var/data.
- SYNC_INTERVAL_SECONDS: polling interval; the app enforces at least 60 seconds.
- MAX_PAGES: maximum pages crawled per scan (default 200).
- MAX_RESOURCE_MB: maximum size of a captured image/style/script/font (default 20 MB).
- PAGE_WAIT_MS: extra wait after page load (default 1800 ms).
- PAGE_TIMEOUT_MS: page navigation timeout (default 45000 ms).

## Endpoints

- / — recovered website.
- /__mirror — recovery status dashboard.
- /api/status — latest scan status.
- /api/manifest — pages and resources recorded in the latest manifest.
- /health — Render health check.
