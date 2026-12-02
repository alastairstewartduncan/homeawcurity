"""Makes the viewer load quickly, above all on a phone away from home.

- Pages link each script and stylesheet as /static/<name>?v=<fingerprint of the file>. A link
  with the right fingerprint is kept by the phone for a year, so opening the app again only
  fetches the page and its data: nothing is downloaded again until an update changes a file.
- Text files (pages, scripts, stylesheets) are sent gzip-compressed, which makes them about a
  quarter of the size. They are compressed once and kept in memory.
- Data the viewer asks for (JSON) is compressed too when it is big enough to be worth it.
  Video, live pictures and anything streamed are never touched.
"""
import gzip
import hashlib
import os
import re
import threading

from fastapi.responses import Response

TEXT_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json",
}
YEAR = "public, max-age=31536000, immutable"
GZIP_MIN = 1024  # smaller replies aren't worth compressing
LINK_RE = re.compile(r'(\s(?:src|href)=")/static/([A-Za-z0-9_.-]+)(")')

_lock = threading.Lock()
_files = {}  # path -> (mtime, size, bytes, gzipped bytes or None, fingerprint)


def _load(path):
    """The file's bytes, compressed bytes and fingerprint, read again only when it changes."""
    st = os.stat(path)
    key = (st.st_mtime_ns, st.st_size)
    with _lock:
        hit = _files.get(path)
    if hit and hit[0] == key:
        return hit[1]
    with open(path, "rb") as f:
        raw = f.read()
    ext = os.path.splitext(path)[1].lower()
    packed = gzip.compress(raw, 9, mtime=0) if ext in TEXT_TYPES and len(raw) >= GZIP_MIN else None
    entry = (raw, packed, hashlib.sha1(raw).hexdigest()[:10])
    with _lock:
        _files[path] = (key, entry)
    return entry


def fingerprint(path):
    try:
        return _load(path)[2]
    except OSError:
        return ""


def accepts_gzip(request):
    return "gzip" in (request.headers.get("accept-encoding") or "").lower()


def _send(request, raw, packed, media_type, cache, etag=None):
    headers = {"Cache-Control": cache, "Vary": "Accept-Encoding"}
    if etag:
        headers["ETag"] = etag
        if etag in (request.headers.get("if-none-match") or ""):
            return Response(status_code=304, headers=headers)
    if packed is not None and accepts_gzip(request):
        headers["Content-Encoding"] = "gzip"
        return Response(packed, media_type=media_type, headers=headers)
    return Response(raw, media_type=media_type, headers=headers)


def versioned_html(html, static_dir):
    """Adds ?v=<fingerprint> to every /static/ link in a page."""
    def add(m):
        v = fingerprint(os.path.join(static_dir, m.group(2)))
        return f"{m.group(1)}/static/{m.group(2)}{'?v=' + v if v else ''}{m.group(3)}"
    return LINK_RE.sub(add, html)


_pages = {}  # path -> (key, raw, packed, etag)


def page_response(request, path, static_dir):
    """A page from the static folder, with versioned links, compressed, checked every time."""
    st = os.stat(path)
    # A page changes when any file it links to changes, so the fingerprints are part of its key.
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    text = versioned_html(text, static_dir)
    raw = text.encode("utf-8")
    key = (st.st_mtime_ns, hashlib.sha1(raw).hexdigest()[:16])
    with _lock:
        hit = _pages.get(path)
    if hit and hit[0] == key:
        _, raw, packed, etag = hit
    else:
        packed = gzip.compress(raw, 9, mtime=0) if len(raw) >= GZIP_MIN else None
        etag = '"' + key[1] + '"'
        with _lock:
            _pages[path] = (key, raw, packed, etag)
    return _send(request, raw, packed, TEXT_TYPES[".html"], "no-cache", etag)


def static_response(request, path):
    """A script, stylesheet or picture. Kept for a year when asked for with its fingerprint."""
    raw, packed, fp = _load(path)
    ext = os.path.splitext(path)[1].lower()
    media = TEXT_TYPES.get(ext)
    if media is None:
        import mimetypes
        media = mimetypes.guess_type(path)[0] or "application/octet-stream"
    v = request.query_params.get("v")
    cache = YEAR if v and v == fp else "no-cache"
    return _send(request, raw, packed, media, cache, '"' + fp + '"')


class GzipJson:
    """ASGI middleware: compresses JSON replies sent in one piece, if the client can take it.

    Streams (live pictures, sound, events) and files are passed through untouched: only a reply
    whose type is JSON and whose whole body arrives at once is compressed.
    """

    def __init__(self, app, minimum=GZIP_MIN):
        self.app = app
        self.minimum = minimum

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        accept = b""
        for k, v in scope.get("headers") or []:
            if k == b"accept-encoding":
                accept = v.lower()
        if b"gzip" not in accept:
            return await self.app(scope, receive, send)

        start = None
        passthrough = False

        async def wrapped(message):
            nonlocal start, passthrough
            if message["type"] == "http.response.start":
                headers = {k.lower(): v for k, v in message.get("headers") or []}
                ctype = headers.get(b"content-type", b"")
                if ctype.startswith(b"application/json") and b"content-encoding" not in headers:
                    start = message  # hold until the body shows whether it comes in one piece
                    return
                passthrough = True
                return await send(message)
            if message["type"] == "http.response.body" and start is not None and not passthrough:
                body = message.get("body", b"")
                more = message.get("more_body", False)
                held, start = start, None
                if more or len(body) < self.minimum:
                    passthrough = True
                    await send(held)
                    return await send(message)
                packed = gzip.compress(body, 6)
                headers = [(k, v) for k, v in held.get("headers") or []
                           if k.lower() not in (b"content-length", b"vary")]
                headers += [(b"content-encoding", b"gzip"), (b"vary", b"Accept-Encoding"),
                            (b"content-length", str(len(packed)).encode())]
                await send({**held, "headers": headers})
                return await send({"type": "http.response.body", "body": packed, "more_body": False})
            return await send(message)

        await self.app(scope, receive, wrapped)
