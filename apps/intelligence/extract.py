"""Text out of HTML pages and uploaded documents. All input is untrusted."""

import codecs
import re
from urllib.parse import urldefrag, urljoin

from bs4 import BeautifulSoup
from pypdf import PdfReader
from pypdf.errors import PyPdfError

MAX_PAGE_TEXT = 100_000
MAX_DOCUMENT_TEXT = 500_000
MAX_PDF_PAGES = 200
MAX_LINKS = 500

_HIDDEN_STYLE = re.compile(r"(display\s*:\s*none|visibility\s*:\s*hidden)", re.I)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")


class DocumentError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def normalise(text: str, limit: int) -> str:
    """One space between words, one line per block, nothing a database would refuse."""
    text = _CONTROL.sub("", text)
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)[:limit]


def decode(body: bytes, charset: str | None) -> str:
    try:
        codec = codecs.lookup(charset or "utf-8")
        return body.decode(codec.name, "replace")
    except (LookupError, ValueError):
        return body.decode("utf-8", "replace")


def _is_hidden(tag) -> bool:
    return (
        tag.has_attr("hidden")
        or tag.get("aria-hidden") == "true"
        or bool(_HIDDEN_STYLE.search(tag.get("style") or ""))
    )


def parse_html(html: str, base_url: str) -> tuple[str, list[str]]:
    """The readable text of a page and the addresses it links to."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ") if soup.title else ""
    meta = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    description = meta.get("content") or "" if meta else ""
    for tag in soup(["script", "style", "noscript", "template", "title"]):
        tag.decompose()
    for tag in soup.find_all(_is_hidden):
        if not tag.decomposed:
            tag.decompose()
    links = []
    for anchor in soup.find_all("a", href=True, limit=MAX_LINKS):
        try:
            links.append(urldefrag(urljoin(base_url, anchor["href"].strip())).url)
        except ValueError:
            continue
    text = "\n".join([title, description, soup.get_text("\n")])
    return normalise(text, MAX_PAGE_TEXT), links


def _read_pdf(stream) -> str:
    try:
        reader = PdfReader(stream)
        if reader.is_encrypted:
            raise DocumentError("encrypted_document")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentError("too_many_pages")
        parts, length = [], 0
        for page in reader.pages:
            parts.append(page.extract_text() or "")
            length += len(parts[-1])
            if length >= MAX_DOCUMENT_TEXT:
                break
    except (PyPdfError, ValueError, KeyError, TypeError, IndexError, AttributeError, OSError):
        raise DocumentError("unreadable_document") from None
    except RecursionError:
        raise DocumentError("unreadable_document") from None
    return "\n".join(parts)


def is_pdf(head: bytes) -> bool:
    return head.startswith(b"%PDF-")


def is_plain_text(content: bytes) -> bool:
    if b"\x00" in content:
        return False
    try:
        content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return False
    return True


def document_text(stream) -> str:
    head = stream.read(5)
    stream.seek(0)
    if is_pdf(head):
        text = _read_pdf(stream)
    else:
        text = stream.read().decode("utf-8-sig", "replace")
    text = normalise(text, MAX_DOCUMENT_TEXT)
    if not text:
        raise DocumentError("no_text")
    return text
