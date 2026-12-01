# Cosmic English Learning — Mirror Engine

A best-effort recovery mirror for the published Google Sites page:

https://sites.google.com/view/cosmicenglishlearning/

## What it does

- Crawls pages under the published site's own URL path.
- Rewrites internal navigation links to local mirror paths.
- Downloads publicly served images, CSS, JavaScript, fonts and PDFs when the origin returns the actual file without authentication.
- Keeps previous HTML page versions when a page changes.
- Rechecks the source every 60 seconds.
- Serves the recovered copy and exposes scan status at `/api/status`.

## Important limitations

This only recovers content that the published site currently makes publicly available. It cannot restore deleted pages, private Drive files, unpublished drafts, account data, or resources that Google no longer serves. Some Google Sites components are dynamically rendered, and external embeds (for example YouTube or Google Drive previews) may continue to depend on their original providers. This first version is a recovery baseline, not a guarantee of a pixel-perfect offline clone.

The original site's educational materials identify a CC BY-NC-SA 3.0 license. Preserve attribution, respect the non-commercial condition, and share adaptations under the same license unless the rights holder grants other permission.

## Run locally on Windows

From this directory, in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SOURCE_URL="https://sites.google.com/view/cosmicenglishlearning/"
$env:MIRROR_DIR="./data"
$env:SYNC_INTERVAL_SECONDS="60"
uvicorn app:app --reload
```

Open `http://127.0.0.1:8000`. Scan status: `http://127.0.0.1:8000/api/status`.

## Deploy to Render

1. In Render, choose **New → Blueprint** and connect this GitHub repository.
2. Select `mirror-engine/render.yaml` as the Blueprint file if Render asks for its location.
3. Review the paid web service and its 2 GB persistent disk before creating it.
4. After deployment, open the service URL and check `/api/status`.

Render's ordinary filesystem is ephemeral. The persistent disk is mounted at `/var/data`, so the crawler stores the mirror and its history there. A disk-backed Render service requires a paid plan and runs as a single instance.

## Configuration

- `SOURCE_URL`: published Google Sites URL.
- `SYNC_INTERVAL_SECONDS`: polling interval; the app enforces a minimum of 60 seconds.
- `MIRROR_DIR`: persistent storage directory.
- `MAX_PAGES`: maximum pages per scan (default 250).
- `REQUEST_TIMEOUT`: HTTP timeout in seconds (default 25).
