"""WhatsApp Cloud API (official, Meta): webhook parsing, media download and
sending messages (text, reply buttons, list)."""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field

import httpx

import config


class WhatsAppError(Exception):
    pass


@dataclass
class Incoming:
    msg_id: str
    sender: str                 # phone number, international format without +
    name: str                   # WhatsApp profile name
    kind: str                   # image / video / document / text / interactive / other
    text: str = ""              # message text, caption, or chosen option title
    reply_id: str = ""          # id of the button / list row that was chosen
    media_id: str = ""
    mime: str = ""
    filename: str = ""
    timestamp: int = 0
    forwarded: bool = False


def signature_ok(body: bytes, header: str | None) -> bool:
    if not config.WA_APP_SECRET:
        return False
    if not header or not header.startswith("sha256="):
        return False
    digest = hmac.new(config.WA_APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, header[7:])


def parse(payload: dict) -> list[Incoming]:
    out: list[Incoming] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            v = change.get("value", {})
            names = {c.get("wa_id"): (c.get("profile") or {}).get("name", "") for c in v.get("contacts", [])}
            for m in v.get("messages", []):
                kind = m.get("type", "other")
                inc = Incoming(msg_id=m.get("id", ""), sender=m.get("from", ""),
                               name=names.get(m.get("from"), ""), kind=kind,
                               timestamp=int(m.get("timestamp", "0") or 0),
                               forwarded=bool((m.get("context") or {}).get("forwarded")))
                if kind == "text":
                    inc.text = (m.get("text") or {}).get("body", "")
                elif kind in ("image", "video", "document"):
                    media = m.get(kind) or {}
                    inc.media_id = media.get("id", "")
                    inc.mime = media.get("mime_type", "")
                    inc.text = media.get("caption", "")
                    inc.filename = media.get("filename", "")
                    if kind == "document" and not (inc.mime.startswith("image/") or inc.mime.startswith("video/")):
                        kind = inc.kind = "other_document"
                elif kind == "interactive":
                    it = m.get("interactive") or {}
                    sel = it.get("button_reply") or it.get("list_reply") or {}
                    inc.reply_id, inc.text = sel.get("id", ""), sel.get("title", "")
                elif kind == "button":
                    inc.kind, inc.text = "text", (m.get("button") or {}).get("text", "")
                out.append(inc)
    return out


class WhatsApp:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self.http = client or httpx.AsyncClient(timeout=120)

    @property
    def _h(self) -> dict:
        return {"Authorization": f"Bearer {config.WA_TOKEN}"}

    async def download(self, media_id: str) -> tuple[bytes, str]:
        r = await self.http.get(f"{config.GRAPH}/{media_id}", headers=self._h)
        if r.status_code != 200:
            raise WhatsAppError(f"media lookup failed: {r.status_code} {r.text[:200]}")
        meta = r.json()
        r2 = await self.http.get(meta["url"], headers=self._h, follow_redirects=True)
        if r2.status_code != 200:
            raise WhatsAppError(f"media download failed: {r2.status_code}")
        return r2.content, meta.get("mime_type", "")

    async def _send(self, to: str, body: dict) -> dict:
        body = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, **body}
        r = await self.http.post(f"{config.GRAPH}/{config.WA_PHONE_NUMBER_ID}/messages",
                                 headers=self._h, json=body)
        if r.status_code >= 400:
            raise WhatsAppError(f"send failed: {r.status_code} {r.text[:300]}")
        return r.json()

    async def text(self, to: str, text: str) -> None:
        await self._send(to, {"type": "text", "text": {"body": text[:4096], "preview_url": True}})

    async def buttons(self, to: str, text: str, options: list[tuple[str, str]]) -> None:
        """options: up to 3 (id, title<=20)."""
        await self._send(to, {"type": "interactive", "interactive": {
            "type": "button", "body": {"text": text[:1024]},
            "action": {"buttons": [{"type": "reply", "reply": {"id": i, "title": t[:20]}}
                                   for i, t in options[:3]]}}})

    async def menu(self, to: str, text: str, button: str, rows: list[tuple[str, str, str]]) -> None:
        """A list message. rows: up to 10 (id, title<=24, description<=72)."""
        await self._send(to, {"type": "interactive", "interactive": {
            "type": "list", "body": {"text": text[:1024]},
            "action": {"button": button[:20], "sections": [{"title": "בחירה", "rows": [
                {"id": i, "title": t[:24], **({"description": d[:72]} if d else {})}
                for i, t, d in rows[:10]]}]}}})

    async def mark_read(self, msg_id: str) -> None:
        try:
            await self.http.post(f"{config.GRAPH}/{config.WA_PHONE_NUMBER_ID}/messages", headers=self._h,
                                 json={"messaging_product": "whatsapp", "status": "read", "message_id": msg_id})
        except httpx.HTTPError:
            pass
