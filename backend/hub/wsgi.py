"""WSGI app for Vercel (also runs anywhere WSGI runs). Same pages and /api routes as local_server.py."""
import mimetypes
import re
import os

from . import auth, config, security
from .assets import index_page
from .http import Request, dispatch

LONG_CACHE = "public, max-age=31536000, immutable"
NO_CACHE = "no-store, no-cache, must-revalidate, max-age=0"


VIDEO_CHUNK = 3 * 1024 * 1024        # a Vercel function answer must stay under 4.5 MB: videos go in parts


def _video(path, rng):
    """Help videos (/videos/*.mp4): answered in parts (HTTP Range), as browsers ask for video anyway."""
    rel = path.lstrip("/")
    full = os.path.normpath(os.path.join(config.FRONTEND_DIR, rel))
    if not full.startswith(os.path.normpath(config.FRONTEND_DIR) + os.sep) or not os.path.isfile(full):
        return None
    size = os.path.getsize(full)
    start, end = 0, size - 1
    m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
    if m and (m.group(1) or m.group(2)):
        if m.group(1):
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
        else:                                    # bytes=-N: the last N bytes
            start = max(0, size - int(m.group(2)))
    if start >= size:
        return "416", b"", size, start, end
    end = min(end, size - 1, start + VIDEO_CHUNK - 1)
    with open(full, "rb") as fh:
        fh.seek(start)
        body = fh.read(end - start + 1)
    return ("206" if (rng or size > VIDEO_CHUNK) else "200"), body, size, start, end


def _static(path):
    rel = path.lstrip("/")
    full = os.path.normpath(os.path.join(config.FRONTEND_DIR, rel))
    if not full.startswith(os.path.normpath(config.FRONTEND_DIR) + os.sep) or not os.path.isfile(full):
        return None
    with open(full, "rb") as fh:
        body = fh.read()
    ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript",):
        ctype += "; charset=utf-8"
    return body, ctype


def app(environ, start_response):
    """Every answer gets the browser protections of security.py."""
    def sr(status, headers, exc_info=None):
        return start_response(status, list(headers) + security.headers(), exc_info) if exc_info else \
            start_response(status, list(headers) + security.headers())
    return _app(environ, sr)


def _app(environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET")
    path = environ.get("PATH_INFO", "/") or "/"
    query = environ.get("QUERY_STRING", "")

    who = None
    if not auth.is_public(path):
        who = auth.current(environ.get("HTTP_COOKIE"))
        if not who or not auth.allowed(who, path):
            if path.startswith("/api/"):
                body = (b'{"error": "Please log in", "login": true}' if not who else
                        b'{"error": "Your login does not include this page - ask the admin", "forbidden": true}')
                start_response("401 Unauthorized" if not who else "403 Forbidden",
                               [("Content-Type", "application/json"), ("Content-Length", str(len(body)))])
                return [body]
            start_response("302 Found", [("Location", "/login.html" if not who else auth.home_for(who)),
                                         ("Content-Length", "0")])
            return [b""]

    if path.startswith("/api/"):
        if security.too_big(environ.get("CONTENT_LENGTH")):
            start_response("413 Too Large", [("Content-Type", "application/json"),
                                             ("Content-Length", str(len(security.TOO_BIG)))])
            return [security.TOO_BIG]
        if not security.same_origin(environ.get("REQUEST_METHOD", "GET"), environ.get("HTTP_ORIGIN"),
                                    environ.get("HTTP_REFERER"), environ.get("HTTP_X_FORWARDED_HOST") or environ.get("HTTP_HOST")):
            start_response("403 Forbidden", [("Content-Type", "application/json"),
                                             ("Content-Length", str(len(security.CROSS_SITE)))])
            return [security.CROSS_SITE]
        oidc = environ.get("HTTP_X_VERCEL_OIDC_TOKEN")
        if oidc:  # lets this request start a Vercel Sandbox (cloud browser for LEAP) without a token
            os.environ["VERCEL_OIDC_TOKEN"] = oidc
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        body = environ["wsgi.input"].read(length) if length else b""
        req = Request(method, path + ("?" + query if query else ""), body)
        req.cookie = environ.get("HTTP_COOKIE") or ""
        req.headers = {"authorization": environ.get("HTTP_AUTHORIZATION") or "",
                       "user-agent": environ.get("HTTP_USER_AGENT") or ""}
        resp = dispatch(req)
        try:  # Turso: send any writes still queued
            from .db import commit_all
            commit_all()
        except Exception:  # noqa: BLE001
            pass
        headers = [("Content-Type", resp.content_type), ("Content-Length", str(len(resp.body))),
                   ("Cache-Control", NO_CACHE)] + list(resp.headers.items())
        start_response(f"{resp.status} {'OK' if resp.status < 400 else 'Error'}", headers)
        return [resp.body]

    if path in ("/supp", "/chep", "/dqms", "/grin", "/pay", "/admin"):
        start_response("301 Moved", [("Location", path + "/"), ("Content-Length", "0")])
        return [b""]
    page = index_page(path)
    if page:
        html = auth.inject_user(page[0], who).encode("utf-8")
        start_response("200 OK", [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(html))),
                                  ("Cache-Control", "no-cache")])
        return [html]

    if path.startswith("/videos/") and path.endswith(".mp4"):
        v = _video(path, environ.get("HTTP_RANGE"))
        if v:
            code, body, size, start, end = v
            if code == "416":
                start_response("416 Range Not Satisfiable", [("Content-Range", f"bytes */{size}"), ("Content-Length", "0")])
                return [b""]
            hd = [("Content-Type", "video/mp4"), ("Accept-Ranges", "bytes"), ("Content-Length", str(len(body))),
                  ("Cache-Control", "private, max-age=86400")]
            if code == "206":
                hd.append(("Content-Range", f"bytes {start}-{end}/{size}"))
            start_response("206 Partial Content" if code == "206" else "200 OK", hd)
            return [body]

    found = _static(path)
    if not found:
        start_response("404 Not Found", [("Content-Type", "text/plain")])
        return [b"Not found"]
    body, ctype = found
    cache = LONG_CACHE if "v=" in query else "no-cache"
    start_response("200 OK", [("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", cache)])
    return [body]
