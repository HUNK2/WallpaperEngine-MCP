"""Search and read the official designer docs (docs.wallpaperengine.io).

The site offers every page as plain Markdown. The first search downloads the
text of all pages into a local folder that is never in git; it is refreshed
when older than a week, and the old copy is used when the site is unreachable.
"""
import os
import pathlib
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

SITE = "https://docs.wallpaperengine.io"
CACHE = pathlib.Path(os.environ.get("WALLPAPER_DOCS_CACHE", pathlib.Path(__file__).resolve().parent.parent / "private" / "docs-cache"))
MAX_AGE = 7 * 24 * 3600
PAGE = re.compile(r"(?:[\w-]+/)*[\w-]+")
EXTRA = ["scene/ai-reference", "web/ai-reference"]  # condensed one-file references


def fetch(path):
    request = urllib.request.Request(f"{SITE}/{path}", headers={"User-Agent": "Mozilla/5.0 (compatible; docs-reader)"})
    with urllib.request.urlopen(request, timeout=20) as r:
        return r.read(5_000_000).decode("utf-8", "replace").replace("\r\n", "\n")


def cached(path):
    """Text of one file on the site, from the local copy when it is fresh."""
    local = CACHE / path
    if local.exists() and time.time() - local.stat().st_mtime < MAX_AGE:
        return local.read_text("utf-8")
    try:
        text = fetch(path)
    except (OSError, urllib.error.URLError) as e:
        if local.exists():
            return local.read_text("utf-8")
        raise ValueError(f"Could not read {SITE}/{path}: {e}") from None
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_text(text, "utf-8")
    return text


def pages():
    """Page names such as 'scene/effects/overview', without '/en/' and '.html'."""
    found = re.findall(rf"<loc>{re.escape(SITE)}/en/([^<]+)\.html</loc>", cached("sitemap.xml"))
    return EXTRA + [p for p in found if PAGE.fullmatch(p)]


def text_of(page):
    text = cached(("" if page in EXTRA else "en/") + page + ".md")
    return re.sub(r"^> Markdown version of .*\n+", "", text, flags=re.M)


def url_of(page):
    return f"{SITE}/{page}.md" if page in EXTRA else f"{SITE}/en/{page}.html"


def sections(text):
    """(heading, body) pairs; '#' lines inside code blocks are not headings."""
    heading, body, code = "", [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            code = not code
        m = None if code else re.match(r"#{1,6} +(.+)", line)
        if m:
            yield heading, "\n".join(body)
            heading, body = m[1], []
        else:
            body.append(line)
    yield heading, "\n".join(body)


def search(query, limit):
    words = re.findall(r"\w+", query.lower())
    if not words:
        raise ValueError("Give at least one word to search for.")
    names = pages()

    def load(page):
        try:
            return page, text_of(page)
        except ValueError:
            return page, None
    with ThreadPoolExecutor(6) as pool:
        texts = dict(pool.map(load, names))
    hits = []
    for page, text in texts.items():
        if not text or not all(w in text.lower() for w in words):
            continue
        title = next((h for h, _ in sections(text) if h), page)

        def score(section):
            h, b = section[0].lower(), section[1].lower()
            return sum((4 if w in h else 0) + min(b.count(w), 3) + (3 if w in b else 0) for w in words)
        heading, body = max(sections(text), key=score)
        rank = score((heading, body)) + sum(8 for w in words if w in title.lower() or w in page.lower())
        at = min((i for i in (body.lower().find(w) for w in words) if i >= 0), default=0)
        snippet = " ".join(body[max(0, at - 80):at + 220].split())
        hits.append((rank - (10 if page in EXTRA else 0), {"page": page, "title": title, "section": heading, "text": snippet}))
    hits.sort(key=lambda h: -h[0])
    out = {"matches": len(hits), "shown": [h for _, h in hits[:limit]]}
    missing = sum(t is None for t in texts.values())
    if missing:
        out["warning"] = f"{missing} of {len(texts)} pages could not be read, so something may be missing."
    return out


def read(page, start, length):
    page = re.sub(r"\.(html|md)$", "", page.strip().removeprefix(SITE).strip("/")).removeprefix("en/")
    if page not in pages():
        raise ValueError(f"No docs page {page!r}. Use search_reference to find page names.")
    text = text_of(page)
    out = {"page": page, "url": url_of(page), "text": text[start:start + length]}
    if start + length < len(text):
        out["next_start"] = start + length
        out["total_length"] = len(text)
    return out
