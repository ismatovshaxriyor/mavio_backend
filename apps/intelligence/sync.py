"""Reading a source. Nothing here touches the database: the result is applied by a service."""

import logging
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from celery.exceptions import SoftTimeLimitExceeded

from apps.core import files, safe_http
from apps.intelligence import extract
from apps.intelligence.models import SourceStatus, SourceType

logger = logging.getLogger(__name__)

EXTRA_PAGES = 4
MAX_SITE_TEXT = 200_000
# No new page is started after this many seconds.
SITE_BUDGET = 90
PREFERRED = ("pricing", "features", "docs", "about")
SKIPPED_SUFFIXES = (
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".pdf", ".zip", ".gz", ".mp4",
    ".mp3", ".css", ".js", ".json", ".xml", ".dmg", ".exe",
)  # fmt: skip

MESSAGES = {
    **safe_http.MESSAGES,
    "no_text": "No readable text was found.",
    "encrypted_document": "The document is password protected.",
    "too_many_pages": "The document has more than 200 pages.",
    "unreadable_document": "The document could not be read.",
    "sync_timeout": "Reading took too long. Try again.",
    "sync_failed": "Reading failed. Try again.",
    "product_archived": "Reading was stopped because the product was archived.",
}


@dataclass
class Result:
    status: str
    text: str = ""
    error_code: str = ""
    pages: list = field(default_factory=list)


def _page_entry(url, *, http_status, error_code=""):
    return {
        "url": url,
        "status": "failed" if error_code else "ok",
        "http_status": http_status,
        "error_code": error_code or None,
    }


def _read_page(fetcher, url, same_host=None):
    """(final url, text, links)."""
    response = fetcher.fetch(url, same_host=same_host)
    body = extract.decode(response.body, response.charset)
    if response.content_type == "text/plain":
        text, links = extract.normalise(body, extract.MAX_PAGE_TEXT), []
    else:
        try:
            text, links = extract.parse_html(body, response.url)
        except RecursionError:
            raise safe_http.FetchError("unsupported_content", response.status) from None
    if not text:
        raise safe_http.FetchError("no_text", response.status)
    return response.url, text, links


def choose_links(links, start_url, policy) -> list[str]:
    """Up to four other pages of the same host, the telling ones first."""
    host = safe_http.parse_url(start_url, policy).host
    seen = {start_url.rstrip("/")}
    candidates = []
    for link in links:
        try:
            target = safe_http.parse_url(link, policy)
        except safe_http.FetchError:
            continue
        path = urlsplit(target.url).path.lower()
        key = target.url.rstrip("/")
        if target.host != host or key in seen or path.endswith(SKIPPED_SUFFIXES):
            continue
        if start_url.startswith("https:") and target.scheme != "https":
            continue
        seen.add(key)
        rank = next((n for n, word in enumerate(PREFERRED) if word in path), len(PREFERRED))
        candidates.append((rank, path.count("/"), len(path), target.url))
    # One page per preferred word before a second of any.
    candidates.sort()
    first_of_rank, others, ranks = [], [], set()
    for candidate in candidates:
        rank = candidate[0]
        (others if rank in ranks or rank == len(PREFERRED) else first_of_rank).append(candidate)
        ranks.add(rank)
    return [candidate[-1] for candidate in (first_of_rank + others)[:EXTRA_PAGES]]


def read_web(source_type, url) -> Result:
    fetcher = safe_http.Fetcher()
    started = time.monotonic()
    pages, texts, errors = [], [], []
    queue = [url]
    host = None
    while queue:
        address = queue.pop(0)
        try:
            if time.monotonic() - started > SITE_BUDGET:
                raise safe_http.FetchError("timeout")
            final, text, links = _read_page(fetcher, address, same_host=host)
        except safe_http.FetchError as error:
            pages.append(_page_entry(address, http_status=error.http_status, error_code=error.code))
            errors.append(error.code)
            continue
        pages.append(_page_entry(final, http_status=200))
        texts.append(f"{final}\n{text}")
        if host is None and source_type == SourceType.WEBSITE:
            host = safe_http.parse_url(final, fetcher.policy).host
            queue = choose_links(links, final, fetcher.policy)
    if not texts:
        return Result(SourceStatus.FAILED, error_code=errors[0], pages=pages)
    return Result(
        SourceStatus.PARTIAL if errors else SourceStatus.READY,
        text="\n\n".join(texts)[:MAX_SITE_TEXT],
        error_code=errors[0] if errors else "",
        pages=pages,
    )


def read_document(name) -> Result:
    try:
        with files.storage().open(name) as stream:
            text = extract.document_text(stream)
    except extract.DocumentError as error:
        return Result(SourceStatus.FAILED, error_code=error.code)
    return Result(SourceStatus.READY, text=text)


def read(source_type, url, file_name) -> Result:
    if source_type == SourceType.DOCUMENT:
        return read_document(file_name)
    return read_web(source_type, url)


def read_safely(source_id, source_type, url, file_name) -> Result:
    """`read` for a background job: it always ends with a result."""
    try:
        return read(source_type, url, file_name)
    except SoftTimeLimitExceeded:
        return Result(SourceStatus.FAILED, error_code="sync_timeout")
    except Exception as error:
        # The message can quote the content, so only the type is logged.
        logger.error("Sync of source %s failed: %s", source_id, type(error).__name__)
        return Result(SourceStatus.FAILED, error_code="sync_failed")
