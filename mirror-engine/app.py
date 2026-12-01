import json
import os
from pathlib import Path

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from crawler import sync_site

DATA_DIR = Path(os.getenv("MIRROR_DIR", "/var/data"))
SITE_DIR = DATA_DIR / "site"
STATUS_FILE = DATA_DIR / "status.json"
SOURCE_URL = os.getenv("SOURCE_URL", "https://sites.google.com/view/cosmicenglishlearning/")
INTERVAL = max(60, int(os.getenv("SYNC_INTERVAL_SECONDS", "60")))

app = FastAPI(title="Cosmic English Learning Mirror")
scheduler = BackgroundScheduler(timezone="UTC")


def status_data():
    if STATUS_FILE.exists():
        try:
            return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"state": "starting", "source": SOURCE_URL, "message": "The first mirror scan is pending."}


def scheduled_sync():
    try:
        sync_site(SOURCE_URL, DATA_DIR)
    except Exception as exc:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        STATUS_FILE.write_text(
            json.dumps({"state": "error", "source": SOURCE_URL, "error": str(exc)}, indent=2),
            encoding="utf-8",
        )


@app.on_event("startup")
def startup():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SITE_DIR.mkdir(parents=True, exist_ok=True)
    scheduler.add_job(scheduled_sync, "interval", seconds=INTERVAL, id="mirror-sync",
                      max_instances=1, coalesce=True)
    scheduler.add_job(scheduled_sync, "date", id="initial-sync")
    scheduler.start()


@app.on_event("shutdown")
def shutdown():
    if scheduler.running:
        scheduler.shutdown(wait=False)


@app.get("/api/status")
def api_status():
    return JSONResponse(status_data())


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/robots.txt")
def robots():
    return PlainTextResponse("User-agent: *\nDisallow: /api/\n")


app.mount("/", StaticFiles(directory=str(SITE_DIR), html=True, check_dir=False), name="mirror")
