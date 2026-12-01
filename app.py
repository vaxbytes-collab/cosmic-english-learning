import json
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from crawler import sync_site

DATA_DIR = Path(os.getenv("MIRROR_DIR", "/var/data"))
SITE_DIR = DATA_DIR / "site"
STATUS_FILE = DATA_DIR / "status.json"
STATIC_DIR = Path(__file__).parent / "static"
DASHBOARD_FILE = STATIC_DIR / "dashboard.html"
DASHBOARD_CSS = STATIC_DIR / "dashboard.css"
SOURCE_URL = os.getenv(
    "SOURCE_URL",
    "https://sites.google.com/view/cosmicenglishlearning/",
)
SYNC_INTERVAL = max(60, int(os.getenv("SYNC_INTERVAL_SECONDS", "60")))

DATA_DIR.mkdir(parents=True, exist_ok=True)
SITE_DIR.mkdir(parents=True, exist_ok=True)
scheduler = AsyncIOScheduler(timezone="UTC")


def load_status() -> dict:
    if not STATUS_FILE.exists():
        return {
            "state": "waiting",
            "source": SOURCE_URL,
            "message": "The first recovery scan has not finished yet.",
        }
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"state": "unknown", "message": "The status file could not be read."}


async def scheduled_sync() -> None:
    await sync_site(SOURCE_URL, DATA_DIR)


@asynccontextmanager
async def lifespan(_: FastAPI):
    scheduler.add_job(
        scheduled_sync,
        "interval",
        seconds=SYNC_INTERVAL,
        id="cosmic-site-sync",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        scheduled_sync,
        "date",
        run_date=datetime.now(timezone.utc),
        id="initial-recovery-scan",
    )
    scheduler.start()
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title="Cosmic English Learning Mirror",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/api/status")
async def api_status():
    return JSONResponse(load_status())


@app.get("/api/manifest")
async def api_manifest():
    manifest_file = SITE_DIR / "mirror-manifest.json"
    if not manifest_file.exists():
        return JSONResponse({"pages": [], "page_count": 0, "state": "waiting"})
    try:
        return JSONResponse(json.loads(manifest_file.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return JSONResponse({"pages": [], "page_count": 0, "state": "unavailable"})


@app.get("/__mirror")
async def mirror_dashboard():
    return FileResponse(DASHBOARD_FILE)


@app.get("/__mirror-assets/dashboard.css")
async def mirror_dashboard_css():
    return FileResponse(DASHBOARD_CSS, media_type="text/css")


@app.get("/")
async def home():
    index_file = SITE_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return RedirectResponse(url="/__mirror", status_code=307)


# The recovered site is served from the persistent disk. API and dashboard
# routes are registered above this mount so they remain reachable.
app.mount("/", StaticFiles(directory=str(SITE_DIR), html=True, check_dir=False), name="recovered-site")
