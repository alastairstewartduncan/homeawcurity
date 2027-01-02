"""The first start on Linux: choosing a password in the browser.

On Windows the setup wizard asks for the password. A Linux package can't ask reliably, so until
there is a password the recorder shows just this page. Only a browser on the computer itself can
set it: otherwise anyone on the home network could get there first. Once set, the recorder carries
on starting as usual.
"""
import asyncio
import ipaddress
import logging
import os
import secrets
from urllib.parse import urlsplit

log = logging.getLogger("camhub.firstrun")

MIN_LENGTH = 8


def _host_name(value):
    try:
        return (urlsplit("//" + (value or "")).hostname or "").lower()
    except ValueError:
        return ""


def from_this_computer(request):
    """The browser is on this computer, and the page it's showing is ours (not another website's)."""
    try:
        if not ipaddress.ip_address(request.client.host).is_loopback:
            return False
    except (AttributeError, ValueError):
        return False
    host = request.headers.get("host", "")
    if _host_name(host) not in ("localhost", "127.0.0.1", "::1"):
        return False
    origin = request.headers.get("origin")
    return origin is None or origin.split("://", 1)[-1] == host


def create_app(config, done):
    """done() is called once the password is saved."""
    from fastapi import FastAPI, Request
    from fastapi.responses import FileResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles

    from .auth import hash_password

    static = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/favicon.svg")
    def favicon():
        return FileResponse(os.path.join(static, "favicon.svg"))

    @app.get("/api/first-run")
    def state(request: Request):
        return {"here": from_this_computer(request)}

    @app.post("/api/first-run")
    async def choose(request: Request):
        if not from_this_computer(request):
            return JSONResponse({"error": "Choose the password on the computer itself."}, 403)
        try:
            password = (await request.json()).get("password")
        except (ValueError, AttributeError):
            password = None
        if not isinstance(password, str) or len(password) < MIN_LENGTH:
            return JSONResponse({"error": f"Please use at least {MIN_LENGTH} characters."}, 400)
        if config.server.get("password_hash"):
            return JSONResponse({"error": "A password has already been chosen."}, 409)
        config.server["password_hash"] = hash_password(password)
        config.server["secret"] = secrets.token_hex(32)
        config.save()
        done()
        return {"ok": True}

    @app.get("/{path:path}")
    def page(path: str):
        if path.startswith("api/"):
            return JSONResponse({"error": "A.S.D Home Security isn't set up yet."}, 503)
        return FileResponse(os.path.join(static, "firstrun.html"), headers={"Cache-Control": "no-store"})

    return app


def wait_for_password(config):
    """Shows the page until a password is chosen. False if the recorder was told to stop instead."""
    import uvicorn

    s = config.server
    server = None

    def done():
        # Let the answer reach the browser before the page's server closes.
        asyncio.get_running_loop().call_later(0.5, setattr, server, "should_exit", True)

    server = uvicorn.Server(uvicorn.Config(create_app(config, done), host=s["host"], port=int(s["port"]),
                                           log_level="warning", access_log=False, log_config=None,
                                           timeout_graceful_shutdown=3))
    log.info("No password yet: open http://localhost:%s on this computer to choose one", s["port"])
    server.run()
    return bool(config.server.get("password_hash"))
