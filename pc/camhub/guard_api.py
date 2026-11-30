"""Web routes for what's normal (routine.py), alert thumbs up/down (feedback.py) and the
automatic response (autoresponse.py)."""
import asyncio

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse


def add_guard_routes(app, hub):

    async def body_of(request):
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, "Expected a JSON object")
        return body

    def everything():
        return {"routine": hub.routine.public(), "feedback": hub.feedback.public(),
                "response": hub.response.public()}

    @app.get("/api/guard")
    def get_guard():
        return everything()

    @app.put("/api/guard/{part}")
    async def put_guard(part: str, request: Request):
        body = await body_of(request)
        mod = {"routine": hub.routine, "feedback": hub.feedback, "response": hub.response}.get(part)
        if mod is None:
            raise HTTPException(404, "No such settings")
        try:
            mod.update(body)
        except ValueError as e:
            raise HTTPException(400, str(e))
        return everything()

    @app.post("/api/guard/vote")
    async def vote(request: Request):
        """Thumbs up or down on an alert: the alert's own fields (type, camera, time, rule, ...)
        plus "vote": "up" or "down"."""
        body = await body_of(request)
        try:
            return hub.feedback.vote(body, str(body.get("vote") or ""))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/guard/unmute")
    async def unmute(request: Request):
        body = await body_of(request)
        if not hub.feedback.unmute(str(body.get("key") or "")):
            raise HTTPException(404, "Not held back")
        return everything()

    @app.post("/api/guard/normal/forget")
    async def forget_normal(request: Request):
        body = await body_of(request)
        try:
            hour = int(body.get("hour"))
        except (TypeError, ValueError):
            raise HTTPException(400, "Which hour?")
        hub.routine.forget_normal(str(body.get("camera") or ""), str(body.get("kind") or "person"), hour)
        return everything()

    @app.post("/api/guard/response/test")
    async def test_response(request: Request):
        body = await body_of(request)
        ev = await asyncio.to_thread(hub.response.test, body.get("camera"))
        return {"message": ev["message"], **everything()}

    @app.post("/api/guard/response/stop")
    async def stop_response():
        done = await asyncio.to_thread(hub.response.cancel)
        return {"done": done}

    @app.get("/api/guard/packs/{name}")
    def get_pack(name: str):
        p = hub.response.pack_path(name)
        if p is None:
            raise HTTPException(404, "Not found. It may have been tidied away.")
        return FileResponse(p, media_type="application/zip", filename=name, headers={"Cache-Control": "no-store"})
