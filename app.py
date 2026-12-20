"""Web server: WhatsApp webhook, periodic jobs, and a one-time Google sign-in
helper. Run: python app.py"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
from urllib.parse import urlencode

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

import config
import whatsapp
from brain import Brain
from flow import Bot
from google_api import Google
from store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("photos-bot")

app = FastAPI(title="מצילות המזון – בוט תמונות")
http = httpx.AsyncClient(timeout=120)
google = Google(http)
store = Store(google)
bot = Bot(google, whatsapp.WhatsApp(http), Brain(http), store)
_ready = asyncio.Lock()


async def ready() -> bool:
    if store.loaded:
        return True
    if config.missing_settings():
        return False
    async with _ready:
        if not store.loaded:
            await store.load()
    return True


def admin_ok(request: Request) -> bool:
    key = request.query_params.get("key") or request.headers.get("x-admin-key", "")
    return bool(config.ADMIN_SECRET) and hmac.compare_digest(key, config.ADMIN_SECRET)


@app.get("/")
async def health() -> JSONResponse:
    missing = config.missing_settings()
    return JSONResponse({"service": "photos-bot", "ready": store.loaded,
                         "missing_settings": missing})


@app.get("/privacy")
async def privacy_page() -> HTMLResponse:
    from privacy import PRIVACY_HTML
    return HTMLResponse(PRIVACY_HTML)


# --------------------------------------------------------------------------- WhatsApp
@app.get("/webhook")
async def verify(request: Request):
    p = request.query_params
    if p.get("hub.mode") == "subscribe" and config.WA_VERIFY_TOKEN and \
            hmac.compare_digest(p.get("hub.verify_token", ""), config.WA_VERIFY_TOKEN):
        return PlainTextResponse(p.get("hub.challenge", ""))
    return PlainTextResponse("forbidden", status_code=403)


@app.post("/webhook")
async def incoming(request: Request):
    body = await request.body()
    if not whatsapp.signature_ok(body, request.headers.get("x-hub-signature-256")):
        return PlainTextResponse("bad signature", status_code=401)
    try:
        payload = await request.json()
    except Exception:
        return PlainTextResponse("ok")
    msgs = whatsapp.parse(payload)
    if msgs:
        asyncio.create_task(process(msgs))
    return PlainTextResponse("ok")     # answer Meta at once; work continues in the background


async def process(msgs) -> None:
    try:
        if not await ready():
            log.error("not configured: %s", config.missing_settings())
            return
        for m in sorted(msgs, key=lambda m: m.timestamp):
            try:
                await bot.handle(m)
            except Exception:
                log.exception("failed handling message %s from %s", m.msg_id, m.sender)
    except Exception:
        log.exception("processing failed")


# --------------------------------------------------------------------------- jobs
_last_tick = 0.0


@app.api_route("/tick", methods=["GET", "POST"])
async def tick(request: Request):
    """Called every ~10 minutes by GitHub Actions (also keeps the free server awake).
    Public on purpose: it only closes idle batches, sends due reminders and, once a
    week on Sunday morning, the weekly summary. Limited to once a minute."""
    global _last_tick
    import time
    from datetime import datetime
    if time.time() - _last_tick < 60:
        return JSONResponse({"skipped": "too soon"})
    _last_tick = time.time()
    if not await ready():
        return JSONResponse({"ready": False, "missing": config.missing_settings()})
    await store.load_contacts()
    result = await bot.tick()
    now = datetime.now(config.TZ)
    week = now.strftime("%G-W%V")
    if now.weekday() == 6 and now.hour >= 8 and await store.get_state("B1") != week:
        await store.set_state("B1", week)
        await bot.weekly()
        result["weekly"] = "sent"
    return JSONResponse(result)


@app.api_route("/weekly", methods=["GET", "POST"])  # manual, with ?key=ADMIN_SECRET
async def weekly(request: Request):
    if not admin_ok(request):
        return PlainTextResponse("forbidden", status_code=403)
    if not await ready():
        return JSONResponse({"ready": False})
    await store.load_contacts()
    return HTMLResponse(await bot.weekly())


# --------------------------------------------------------------------------- Google sign-in (one time)
@app.get("/oauth/start")
async def oauth_start(request: Request):
    if not admin_ok(request):
        return PlainTextResponse("forbidden", status_code=403)
    q = urlencode({"client_id": config.GOOGLE_CLIENT_ID, "redirect_uri": f"{config.PUBLIC_URL}/oauth/callback",
                   "response_type": "code", "scope": " ".join(config.GOOGLE_SCOPES),
                   "access_type": "offline", "prompt": "consent", "state": config.ADMIN_SECRET})
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{q}")


@app.get("/oauth/callback")
async def oauth_callback(request: Request):
    p = request.query_params
    if not hmac.compare_digest(p.get("state", ""), config.ADMIN_SECRET or "x"):
        return PlainTextResponse("forbidden", status_code=403)
    r = await http.post("https://oauth2.googleapis.com/token", data={
        "code": p.get("code", ""), "client_id": config.GOOGLE_CLIENT_ID,
        "client_secret": config.GOOGLE_CLIENT_SECRET, "grant_type": "authorization_code",
        "redirect_uri": f"{config.PUBLIC_URL}/oauth/callback"})
    d = r.json()
    token = d.get("refresh_token")
    if not token:
        return PlainTextResponse(f"לא התקבל refresh token: {d}", status_code=400)
    return HTMLResponse(
        '<div dir="rtl" style="font-family:Arial;max-width:700px;margin:40px auto;line-height:1.7">'
        "<h2>החיבור לגוגל הצליח ✅</h2><p>העתיקו את הערך הבא לרנדר, למשתנה <b>GOOGLE_REFRESH_TOKEN</b>, "
        "ושמרו. אל תשתפו אותו עם אף אחד.</p>"
        f'<textarea rows="4" style="width:100%;direction:ltr">{token}</textarea></div>')


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "10000")))
