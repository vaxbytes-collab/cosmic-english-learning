import hashlib
import json
import mimetypes
import os
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse, urldefrag

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

MAX_PAGES = int(os.getenv("MAX_PAGES", "250"))
TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "25"))
LOCK = threading.Lock()

session = requests.Session()
session.headers.update({
    "User-Agent": "CosmicEnglishLearningMirror/1.0 (public-site recovery; contact: site owner)"
})
retry = Retry(total=3, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504],
              allowed_methods=["GET", "HEAD"])
session.mount("https://", HTTPAdapter(max_retries=retry))
session.mount("http://", HTTPAdapter(max_retries=retry))

ASSET_HOSTS = {
    "lh3.googleusercontent.com", "lh4.googleusercontent.com",
    "lh5.googleusercontent.com", "lh6.googleusercontent.com",
    "lh7.googleusercontent.com", "lh8.googleusercontent.com",
    "lh9.googleusercontent.com", "fonts.googleapis.com",
    "fonts.gstatic.com", "www.gstatic.com", "ssl.gstatic.com",
    "drive.google.com", "docs.google.com",
}


def write_status(data, status_file):
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    status_file.parent.mkdir(parents=True, exist_ok=True)
    status_file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def safe_path(parts):
    cleaned = []
    for part in parts:
        part = re.sub(r"[^a-zA-Z0-9._-]", "-", part)
        if part in ("", ".", ".."):
            continue
        cleaned.append(part[:120])
    return Path(*cleaned)


def page_path(url, prefix):
    path = urlparse(url).path
    relative = path[len(prefix):].strip("/")
    if not relative:
        return Path("index.html")
    parts = [p for p in relative.split("/") if p]
    last = parts[-1]
    if "." in last:
        return safe_path(parts)
    return safe_path(parts) / "index.html"


def relpath(source_file, target_file):
    return os.path.relpath(target_file, start=source_file.parent).replace(os.sep, "/")


def sync_site(source_url, data_dir):
    if not LOCK.acquire(blocking=False):
        return

    started = datetime.now(timezone.utc)
    site_dir = data_dir / "site"
    history_dir = data_dir / "history"
    status_file = data_dir / "status.json"
    try:
        source_url = source_url.rstrip("/") + "/"
        source = urlparse(source_url)
        prefix = source.path.rstrip("/")
        site_dir.mkdir(parents=True, exist_ok=True)
        history_dir.mkdir(parents=True, exist_ok=True)

        def normalize(url):
            url = urldefrag(urljoin(source_url, url))[0]
            p = urlparse(url)
            return p._replace(query="").geturl().rstrip("/") or source_url

        def internal_page(url):
            p = urlparse(url)
            return p.scheme in ("http", "https") and p.netloc.lower() == source.netloc.lower() and (
                p.path == prefix or p.path.startswith(prefix + "/")
            )

        def allowed_asset(url):
            p = urlparse(url)
            return p.scheme in ("http", "https") and (
                p.netloc.lower() == source.netloc.lower() or p.hostname in ASSET_HOSTS
            )

        def download(url, allow_document=False):
            if not allowed_asset(url):
                return None
            try:
                response = session.get(url, timeout=TIMEOUT, allow_redirects=True)
                response.raise_for_status()
                mime = response.headers.get("content-type", "").split(";")[0].lower()
                is_asset = mime.startswith(("image/", "font/")) or mime in (
                    "text/css", "application/javascript", "text/javascript",
                    "application/pdf", "application/x-pdf"
                )
                if not is_asset and not allow_document:
                    return None
                if mime in ("text/html", "application/xhtml+xml"):
                    return None

                suffix = Path(urlparse(response.url).path).suffix[:12]
                if not suffix:
                    suffix = mimetypes.guess_extension(mime) or ".bin"
                digest = hashlib.sha256(response.content).hexdigest()[:24]
                relative = Path("assets") / (digest + suffix)
                target = site_dir / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists():
                    content = response.content
                    if mime == "text/css":
                        css = content.decode("utf-8", errors="replace")
                        def css_replace(match):
                            raw = match.group(2).strip(" \'\"")
                            if raw.startswith(("data:", "#", "http://", "https://")):
                                return match.group(0)
                            local = download(urljoin(response.url, raw))
                            return f"url({relpath(relative, local)})" if local else match.group(0)
                        css = re.sub(r"url\((.*?)\)", css_replace, css, flags=re.I)
                        content = css.encode("utf-8")
                    target.write_bytes(content)
                return relative
            except Exception:
                return None

        queue = [source_url]
        visited = set()
        errors = []
        changed = 0

        while queue and len(visited) < MAX_PAGES:
            url = normalize(queue.pop(0))
            if url in visited or not internal_page(url):
                continue
            visited.add(url)
            try:
                response = session.get(url, timeout=TIMEOUT)
                response.raise_for_status()
                if "html" not in response.headers.get("content-type", "").lower():
                    continue

                soup = BeautifulSoup(response.text, "html.parser")
                for a in soup.find_all("a", href=True):
                    candidate = normalize(urljoin(url, a["href"]))
                    if internal_page(candidate) and candidate not in visited:
                        queue.append(candidate)

                local_file = page_path(url, prefix)
                destination = site_dir / local_file
                destination.parent.mkdir(parents=True, exist_ok=True)

                # Repoint links to pages within the same published Google Site.
                for tag in soup.find_all(href=True):
                    raw = tag.get("href", "").strip()
                    if not raw or raw.startswith(("#", "mailto:", "tel:", "javascript:")):
                        continue
                    target_url = normalize(urljoin(url, raw))
                    if internal_page(target_url):
                        tag["href"] = relpath(local_file, page_path(target_url, prefix))

                # Download public assets and public PDF files where the server
                # returns the actual file without requiring authentication.
                for tag_name, attr in (("img", "src"), ("source", "src"),
                                       ("script", "src"), ("video", "poster")):
                    for tag in soup.find_all(tag_name):
                        raw = tag.get(attr)
                        if raw:
                            local = download(urljoin(url, raw))
                            if local:
                                tag[attr] = relpath(local_file, local)

                for tag in soup.find_all("link", href=True):
                    rel = " ".join(tag.get("rel", [])).lower()
                    if any(x in rel for x in ("stylesheet", "icon", "preload")):
                        local = download(urljoin(url, tag["href"]))
                        if local:
                            tag["href"] = relpath(local_file, local)

                # Preserve responsive image candidates when their files are public.
                for tag in soup.find_all(srcset=True):
                    rewritten = []
                    for item in tag["srcset"].split(","):
                        bits = item.strip().split()
                        if not bits:
                            continue
                        local = download(urljoin(url, bits[0]))
                        bits[0] = relpath(local_file, local) if local else urljoin(url, bits[0])
                        rewritten.append(" ".join(bits))
                    tag["srcset"] = ", ".join(rewritten)

                html = str(soup).encode("utf-8")
                new_hash = hashlib.sha256(html).hexdigest()
                old_hash = hashlib.sha256(destination.read_bytes()).hexdigest() if destination.exists() else None
                if old_hash != new_hash:
                    if destination.exists():
                        stamp = started.strftime("%Y%m%dT%H%M%SZ")
                        archived = history_dir / stamp / local_file
                        archived.parent.mkdir(parents=True, exist_ok=True)
                        archived.write_bytes(destination.read_bytes())
                    destination.write_bytes(html)
                    changed += 1

            except Exception as exc:
                errors.append({"url": url, "error": str(exc)[:300]})

        manifest = {
            "source": source_url,
            "pages": sorted(visited),
            "pages_copied": len(visited),
            "last_scan": started.isoformat(),
        }
        (site_dir / "mirror-manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        write_status({
            "state": "ok" if not errors else "partial",
            "source": source_url,
            "pages_scanned": len(visited),
            "pages_changed": changed,
            "errors": errors[:40],
            "interval_seconds": int(os.getenv("SYNC_INTERVAL_SECONDS", "60")),
            "duration_seconds": round((datetime.now(timezone.utc) - started).total_seconds(), 2),
        }, status_file)
    except Exception as exc:
        write_status({"state": "error", "source": source_url, "error": str(exc)}, status_file)
    finally:
        LOCK.release()
