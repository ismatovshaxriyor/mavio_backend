"""The stored form of a post and exactly what is sent.

A post is stored as canonical Telegram HTML: what `canonical` returns, and nothing else. It is
sent unchanged, as `text` (or as `caption` of an image) with `parse_mode: "HTML"`.

Limits, from the official Bot API documentation (https://core.telegram.org/bots/api):
`sendMessage` takes "1-4096 characters after entities parsing"; the caption of `sendPhoto`
takes "0-1024 characters after entities parsing"; a photo is at most 10 MB, its width and height
add up to at most 10000 and their ratio is at most 20. Which tags exist and how they may nest is
the "Formatting options" section. The API measures text in UTF-16 code units
(https://core.telegram.org/api/entities#entity-length): an emoji counts 2. The two length limits
say "characters"; counting UTF-16 units never allows more than that.
"""

import html
import re
from dataclasses import dataclass
from html.parser import HTMLParser

TEXT_LIMIT, CAPTION_LIMIT = 4096, 1024
# Of the stored HTML; far above any post that can be sent, so that a draft can be too long.
MAX_STORED = 20_000
# Telegram also reads strong, em, ins, strike and del; they are stored as one name each.
_ALIASES = {"strong": "b", "em": "i", "ins": "u", "strike": "s", "del": "s"}
_STYLES = frozenset({"b", "i", "u", "s", "tg-spoiler"})
# These cannot contain each other; code and pre cannot be combined with a style either.
_BLOCKS = frozenset({"a", "code", "pre", "blockquote"})
_VERBATIM = frozenset({"code", "pre"})
# Control characters, and marks that reorder text so that it reads as something else.
_UNWANTED = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069\ud800-\udfff]")
_URL = re.compile(r"(?i)\bhttps?://[^\s<>\"']{1,2000}")
_TRAILING = ".,;:!?)»”\"'"  # punctuation after a bare address is not part of it


class FormattingError(ValueError):
    """The text uses something that Telegram, or we, do not allow."""


@dataclass(frozen=True)
class Post:
    html: str  # what is sent
    text: str  # what a reader sees
    links: tuple[str, ...]  # every address that becomes clickable
    anchors: tuple[tuple[str, str], ...]  # (shown, address) of written links

    @property
    def length(self) -> int:
        return units(self.text)


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def limit_for(has_image: bool) -> int:
    return CAPTION_LIMIT if has_image else TEXT_LIMIT


class _Reader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tokens = []  # ("open", tag, href) | ("close", tag) | ("text", data)
        self.stack = []

    def handle_starttag(self, tag, attrs):
        tag = _ALIASES.get(tag, tag)
        if tag not in _STYLES | _BLOCKS:
            raise FormattingError(f"<{tag[:20]}> is not supported.")
        href = None
        if tag == "a":
            if len(attrs) != 1 or attrs[0][0] != "href":
                raise FormattingError("A link has exactly one attribute, href.")
            href = (attrs[0][1] or "").strip()
            if not re.match(r"(?i)https?://[^\s]+$", href) or _UNWANTED.search(href):
                raise FormattingError("A link starts with http:// or https://.")
        elif attrs:
            raise FormattingError(f"<{tag}> takes no attributes.")
        inside = set(self.stack)
        if (tag in _BLOCKS and inside & _BLOCKS) or (tag in _VERBATIM and inside):
            raise FormattingError(f"<{tag}> cannot be inside another tag here.")
        if inside & _VERBATIM:
            raise FormattingError("Code holds no formatting.")
        self.stack.append(tag)
        self.tokens.append(("open", tag, href))

    def handle_endtag(self, tag):
        tag = _ALIASES.get(tag, tag)
        if not self.stack or self.stack.pop() != tag:
            raise FormattingError("Tags are not closed in the order they were opened.")
        self.tokens.append(("close", tag))

    def handle_data(self, data):
        self.tokens.append(("text", data))

    def handle_startendtag(self, tag, attrs):
        raise FormattingError(f"<{tag[:20]}/> is not supported.")

    def handle_comment(self, data):
        raise FormattingError("Comments are not supported.")

    handle_decl = handle_pi = unknown_decl = handle_comment


def read(body: str) -> Post:
    """Parse, check and write again. Raises FormattingError."""
    body = _UNWANTED.sub("", body.replace("\r\n", "\n").replace("\r", "\n"))
    if len(body) > MAX_STORED:
        raise FormattingError(f"Use at most {MAX_STORED} characters.")
    reader = _Reader()
    reader.feed(body)
    if "<" in reader.rawdata:  # text after a lone "&" may wait there too; that is fine
        # An unfinished tag would silently be lost.
        raise FormattingError("Write < as &lt;.")
    reader.close()
    if reader.stack:
        raise FormattingError("A tag is not closed.")
    tokens = reader.tokens
    # Telegram trims a message; so do we, so that what is shown is what arrives.
    texts = [index for index, token in enumerate(tokens) if token[0] == "text"]
    for order, strip in ((texts, str.lstrip), (texts[::-1], str.rstrip)):
        for index in order:
            tokens[index] = ("text", strip(tokens[index][1]))
            if tokens[index][1]:
                break
    out, plain, anchors, open_links = [], [], [], []
    for token in tokens:
        if token[0] == "text":
            out.append(html.escape(token[1], quote=False))
            plain.append(token[1])
            for _, shown in open_links:
                shown.append(token[1])
        elif token[0] == "open":
            _, tag, href = token
            if tag == "a":
                out.append(f'<a href="{html.escape(href)}">')
                open_links.append((href, []))
            else:
                out.append(f"<{tag}>")
        else:
            out.append(f"</{token[1]}>")
            if token[1] == "a":
                href, shown = open_links.pop()
                anchors.append(("".join(shown), href))
    text = "".join(plain)
    bare = [found.rstrip(_TRAILING) for found in _URL.findall(text)]
    links = dict.fromkeys([*(href for _, href in anchors), *bare])
    return Post("".join(out), text, tuple(links), tuple(anchors))


def canonical(body: str) -> str:
    return read(body).html


def replace_links(body: str, change) -> str:
    """The body with every clickable address for which `change(address)` gives another one
    replaced, in the text and in `href`. Code is left as it is."""
    reader = _Reader()
    reader.feed(canonical(body))
    reader.close()

    def swap(found):
        address = found.group(0).rstrip(_TRAILING)
        return (change(address) or address) + found.group(0)[len(address) :]

    out, inside = [], []
    for token in reader.tokens:
        if token[0] == "text":
            text = token[1] if set(inside) & _VERBATIM else _URL.sub(swap, token[1])
            out.append(html.escape(text, quote=False))
        elif token[0] == "open":
            _, tag, href = token
            inside.append(tag)
            if tag == "a":
                out.append(f'<a href="{html.escape(change(href) or href)}">')
            else:
                out.append(f"<{tag}>")
        else:
            inside.pop()
            out.append(f"</{token[1]}>")
    return canonical("".join(out))


def write(headline: str, paragraphs: list[str], *, link: str = "") -> str:
    """A post made of plain texts; nothing in them can become formatting."""
    parts = [f"<b>{html.escape(headline, quote=False)}</b>"] if headline else []
    parts += [html.escape(paragraph, quote=False) for paragraph in paragraphs]
    if link:
        parts.append(html.escape(link, quote=False))
    return canonical("\n\n".join(parts))
