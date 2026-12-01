import asyncio
import hashlib
import json
import mimetypes
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlparse

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

MAX_PAGES = int(os.getenv("MAX_PAGES", "200"))
MAX_RESOURCE_MB = int(os.getenv("MAX_RESOURCE_MB", "20"))
PAGE_WAIT_MS = int(os.getenv("PAGE_WAIT_MS", "1800"))
PAGE_TIMEOUT_MS = int(os.getenv("PAGE_TIMEOUT_MS", "45000"))
RESOURCE_TYPES = {"image", "stylesheet", "script", "font"}
DOCUMENT_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".odt", ".ods", ".zip"
}

_sync_lock = asyncio.Lock()


def canonical_url(url: str) -> str:
    return urldefrag(url.strip())[0]


def safe_relative_path(parts: list[str]) -> Path:
    safe_parts = []
    for part in parts:
        cleaned = re.sub(r"[^a-zA-Z0-9._-]", "-", part)
        if cleaned not in ("", ".", ".."):
            safe_parts.append(cleaned[:120])
    return Path(*safe_parts)


def page_file(url: str, source_prefix: str) -> Path:
    path = urlparse(url).path
    relative = path[len(source_prefix):].strip("/")
    if not relative:
        return Path("index.html")

    parts = [part for part in relative.split("/") if part]
    if "." not in parts[-1]:
        return safe_relative_path(parts) / "index.html"
    return safe_relative_path(parts)


def relative_link(current_file: Path, target_file: Path) -> str:
    return Path(os.path.relpath(target_file, start=current_file.parent)).as_posix()


def content_extension(url: str, content_type: str, default: str = ".bin") -> str:
    suffix = Path(urlparse(url).path).suffix
    if suffix and len(suffix) <= 12:
        return suffix
    guessed = mimetypes.guess_extension(content_type.split(";")[0].strip())
    return guessed or default


def save_bytes(root: Path, folder: str, url: str, body: bytes, content_type: str) -> Path:
    digest = hashlib.sha256(body).hexdigest()[:24]
    suffix = content_extension(url, content_type)
    relative = Path(folder) / f"{digest}{suffix}"
    destination = root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    if not destination.exists():
        destination.write_bytes(body)
    return relative


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


async def sync_site(source_url: str, data_dir: Path) -> None:
    if _sync_lock.locked():
        return

    async with _sync_lock:
        started = datetime.now(timezone.utc)
        site_dir = data_dir / "site"
        history_dir = data_dir / "history"
        status_file = data_dir / "status.json"
        site_dir.mkdir(parents=True, exist_ok=True)
        history_dir.mkdir(parents=True, exist_ok=True)

        source_url = source_url.rstrip("/") + "/"
        source = urlparse(source_url)
        source_prefix = source.path.rstrip("/")
        source_host = (source.hostname or "").lower()

        def normalize_page(url: str) -> str:
            absolute = canonical_url(urljoin(source_url, url))
            parsed = urlparse(absolute)
            return parsed._replace(query="").geturl().rstrip("/") or source_url

        def is_internal_page(url: str) -> bool:
            parsed = urlparse(url)
            path = parsed.path.rstrip("/")
            return (
                parsed.scheme in ("http", "https")
                and (parsed.hostname or "").lower() == source_host
                and (path == source_prefix or path.startswith(source_prefix + "/"))
            )

        def is_public_resource_host(url: str) -> bool:
            host = (urlparse(url).hostname or "").lower()
            return (
                host == source_host
                or host.endswith(".googleusercontent.com")
                or host.endswith(".gstatic.com")
                or host.endswith(".googleapis.com")
                or host in {"i.ytimg.com", "ytimg.com"}
            )

        asset_map: dict[str, Path] = {}
        css_assets: dict[Path, str] = {}
        document_map: dict[str, Path] = {}
        response_tasks: list[asyncio.Task] = []
        errors: list[dict] = []
        discovered: set[str] = set()
        queue = [source_url]
        changed_pages = 0
        attachments_saved = 0
        max_resource_bytes = MAX_RESOURCE_MB * 1024 * 1024

        async def capture_response(response) -> None:
            try:
                request = response.request
                if request.resource_type not in RESOURCE_TYPES:
                    return
                if response.status < 200 or response.status >= 300:
                    return
                if not is_public_resource_host(response.url):
                    return

                headers = response.headers
                content_type = headers.get("content-type", "").split(";")[0].lower()
                if not (
                    content_type.startswith(("image/", "font/"))
                    or content_type in {
                        "text/css", "application/javascript", "text/javascript",
                        "application/x-javascript"
                    }
                ):
                    return

                declared_size = int(headers.get("content-length", "0") or "0")
                if declared_size > max_resource_bytes:
                    return

                body = await response.body()
                if not body or len(body) > max_resource_bytes:
                    return

                relative = save_bytes(site_dir, "assets", response.url, body, content_type)
                asset_map[canonical_url(response.url)] = relative
                asset_map[canonical_url(request.url)] = relative
                if content_type == "text/css":
                    css_assets[relative] = canonical_url(response.url)
            except Exception:
                # A failed third-party asset should not stop the page recovery.
                return

        async def settle_response_tasks() -> None:
            while response_tasks:
                pending = list(response_tasks)
                response_tasks.clear()
                await asyncio.gather(*pending, return_exceptions=True)

        async def save_public_document(context, url: str) -> Path | None:
            nonlocal attachments_saved
            absolute = canonical_url(url)
            parsed = urlparse(absolute)
            extension = Path(parsed.path).suffix.lower()
            if extension not in DOCUMENT_EXTENSIONS:
                return None
            if not is_public_resource_host(absolute) and parsed.hostname not in {
                "drive.google.com", "docs.google.com"
            }:
                return None
            try:
                response = await context.request.get(absolute, timeout=25000)
                if not response.ok:
                    return None
                content_type = response.headers.get("content-type", "").split(";")[0].lower()
                if content_type in {"text/html", "application/xhtml+xml"}:
                    return None
                body = await response.body()
                if not body or len(body) > 50 * 1024 * 1024:
                    return None
                relative = save_bytes(site_dir, "downloads", absolute, body, content_type)
                document_map[absolute] = relative
                attachments_saved += 1
                return relative
            except Exception:
                return None

        def rewrite_css_value(value: str, current_file: Path, base_url: str) -> str:
            pattern = re.compile(r"url\((.*?)\)", re.IGNORECASE)

            def replace(match):
                raw = match.group(1).strip().strip("'").strip('"')
                if not raw or raw.startswith(("data:", "#", "blob:")):
                    return match.group(0)
                absolute = canonical_url(urljoin(base_url, raw))
                local = asset_map.get(absolute)
                if local:
                    return f"url('{relative_link(current_file, local)}')"
                return match.group(0)

            return pattern.sub(replace, value)

        try:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
                )
                context = await browser.new_context(
                    viewport={"width": 1440, "height": 1000},
                    device_scale_factor=1,
                    ignore_https_errors=False,
                    java_script_enabled=True,
                )
                page = await context.new_page()
                page.on(
                    "response",
                    lambda response: response_tasks.append(asyncio.create_task(capture_response(response))),
                )

                while queue and len(discovered) < MAX_PAGES:
                    url = normalize_page(queue.pop(0))
                    if url in discovered or not is_internal_page(url):
                        continue
                    discovered.add(url)

                    try:
                        response = await page.goto(
                            url,
                            wait_until="domcontentloaded",
                            timeout=PAGE_TIMEOUT_MS,
                        )
                        if response and response.status >= 400:
                            errors.append({"url": url, "error": f"HTTP {response.status}"})
                            continue

                        try:
                            await page.wait_for_load_state("networkidle", timeout=5000)
                        except Exception:
                            pass
                        await page.wait_for_timeout(PAGE_WAIT_MS)

                        # Trigger lazy-loaded images and page sections before saving.
                        try:
                            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                            await page.wait_for_timeout(450)
                            await page.evaluate("window.scrollTo(0, 0)")
                            await page.wait_for_timeout(250)
                        except Exception:
                            pass

                        links = await page.locator("a[href]").evaluate_all(
                            "(elements) => elements.map(element => element.href).filter(Boolean)"
                        )
                        iframe_links = await page.locator("iframe[src]").evaluate_all(
                            "(elements) => elements.map(element => element.src).filter(Boolean)"
                        )

                        for candidate in links + iframe_links:
                            candidate_url = normalize_page(candidate)
                            if is_internal_page(candidate_url) and candidate_url not in discovered:
                                queue.append(candidate_url)

                        # Download direct public document links; viewer pages remain external.
                        for candidate in links:
                            absolute = canonical_url(candidate)
                            if Path(urlparse(absolute).path).suffix.lower() in DOCUMENT_EXTENSIONS:
                                await save_public_document(context, absolute)

                        await settle_response_tasks()

                        html = await page.content()
                        soup = BeautifulSoup(html, "html.parser")
                        local_page = page_file(url, source_prefix)

                        # A Google Sites base element would make local relative paths resolve remotely.
                        for base in soup.find_all("base"):
                            base.decompose()

                        for tag in soup.find_all(True):
                            for attribute in ("src", "poster", "data-src", "data-lazy-src", "data-original"):
                                raw = tag.get(attribute)
                                if not raw:
                                    continue
                                absolute = canonical_url(urljoin(url, raw))
                                local = asset_map.get(absolute) or document_map.get(absolute)
                                if local:
                                    tag[attribute] = relative_link(local_page, local)

                            if tag.name == "a" and tag.get("href"):
                                raw = tag["href"]
                                absolute = canonical_url(urljoin(url, raw))
                                if is_internal_page(absolute):
                                    target = page_file(normalize_page(absolute), source_prefix)
                                    fragment = urlparse(raw).fragment
                                    tag["href"] = relative_link(local_page, target) + (
                                        f"#{fragment}" if fragment else ""
                                    )
                                elif absolute in document_map:
                                    tag["href"] = relative_link(local_page, document_map[absolute])

                            if tag.name == "link" and tag.get("href"):
                                absolute = canonical_url(urljoin(url, tag["href"]))
                                local = asset_map.get(absolute)
                                if local:
                                    tag["href"] = relative_link(local_page, local)

                            if tag.get("srcset"):
                                rewritten_candidates = []
                                for item in tag["srcset"].split(","):
                                    bits = item.strip().split()
                                    if not bits:
                                        continue
                                    absolute = canonical_url(urljoin(url, bits[0]))
                                    local = asset_map.get(absolute)
                                    if local:
                                        bits[0] = relative_link(local_page, local)
                                    rewritten_candidates.append(" ".join(bits))
                                tag["srcset"] = ", ".join(rewritten_candidates)

                            if tag.get("style"):
                                tag["style"] = rewrite_css_value(tag["style"], local_page, url)

                        output = str(soup).encode("utf-8")
                        destination = site_dir / local_page
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        new_hash = hashlib.sha256(output).hexdigest()
                        old_hash = (
                            hashlib.sha256(destination.read_bytes()).hexdigest()
                            if destination.exists()
                            else None
                        )

                        if old_hash != new_hash:
                            if destination.exists():
                                stamp = started.strftime("%Y%m%dT%H%M%SZ")
                                archived = history_dir / stamp / local_page
                                archived.parent.mkdir(parents=True, exist_ok=True)
                                archived.write_bytes(destination.read_bytes())
                            destination.write_bytes(output)
                            changed_pages += 1

                        # Avoid hammering the source when it contains many pages.
                        await asyncio.sleep(0.35)

                    except Exception as exc:
                        errors.append({"url": url, "error": str(exc)[:350]})
                        await settle_response_tasks()

                await settle_response_tasks()
                await browser.close()

            # Rewrite captured CSS references to local files wherever possible.
            for relative, css_url in css_assets.items():
                css_file = site_dir / relative
                if not css_file.exists():
                    continue
                try:
                    css_text = css_file.read_text(encoding="utf-8", errors="replace")
                    rewritten_css = rewrite_css_value(css_text, relative, css_url)
                    css_file.write_text(rewritten_css, encoding="utf-8")
                except OSError:
                    continue

            manifest = {
                "source": source_url,
                "generated_at": started.isoformat(),
                "page_count": len(discovered),
                "pages": sorted(discovered),
                "assets_saved": len(asset_map),
                "documents_saved": attachments_saved,
                "pages_changed": changed_pages,
            }
            write_json(site_dir / "mirror-manifest.json", manifest)

            status = {
                "state": "ok" if not errors else "partial",
                "source": source_url,
                "pages_scanned": len(discovered),
                "pages_changed": changed_pages,
                "assets_saved": len(asset_map),
                "documents_saved": attachments_saved,
                "errors": errors[:40],
                "interval_seconds": max(60, int(os.getenv("SYNC_INTERVAL_SECONDS", "60"))),
                "duration_seconds": round(
                    (datetime.now(timezone.utc) - started).total_seconds(), 2
                ),
                "last_scan": datetime.now(timezone.utc).isoformat(),
            }
            write_json(status_file, status)

        except Exception as exc:
            write_json(
                status_file,
                {
                    "state": "error",
                    "source": source_url,
                    "error": str(exc)[:500],
                    "last_scan": datetime.now(timezone.utc).isoformat(),
                },
            )
