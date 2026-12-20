"""The 'agent' part: Claude reads the message, the day's calendar and the photos,
and fills in what it can. It never decides on publication of minors: it only
flags. All hard rules live in flow.py."""
from __future__ import annotations

import base64
import io
import json
import re
from typing import Any

import httpx

import config

API = "https://api.anthropic.com/v1/messages"
CHUNK = 16


def thumbnail(data: bytes, max_side: int = 768) -> bytes | None:
    """Small JPEG for the model. Returns None if the file is not a readable image."""
    try:
        from PIL import Image, ImageOps
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except Exception:
            pass
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=70)
        return buf.getvalue()
    except Exception:
        return None


DOMAINS_TEXT = "\n".join(f"- {k}: {full}" for k, _, full in config.DOMAINS)

ANALYZE_SYSTEM = f"""You help the Israeli nonprofit מצילות המזון (Food Rescuers) file photos that staff
and volunteers send to the organisation's WhatsApp number. You get the sender's text (may be empty),
the sender's name, the date, the organisation's calendar events for that day, and some of the photos
(numbered). Answer with ONE JSON object only, no prose, with these keys:
"domain": one of the keys below, or null if you are not reasonably sure;
"event": a short Hebrew name of the event (e.g. "סדנת בישול – בית ספר רמות"), taken from the text or a
  matching calendar event; null if unknown;
"photographer": the photographer's name only if the text says who took the photos, else null;
"minors_from_text": "none" if the text explicitly says there are no children/minors, "approved" if it
  explicitly says there are minors with publication consent, "not_approved" if it says there are minors
  without consent; otherwise null. Never guess this from the photos;
"images": a list with one object per photo you were shown: {{"n": number, "minors_suspected": true if a
  person who may be under 18 is visible (be generous: when unsure, true), "quality": 1-5 (sharpness,
  light, composition), "human": 1-5 (how well it shows real people and the work itself), "topic": a few
  Hebrew words}};
"highlights": up to 5 photo numbers that are best for donors/social media (good quality AND a human
  moment or the work itself; never a photo with minors_suspected), may be empty;
"summary": one short Hebrew sentence describing the batch.
Domains:
{DOMAINS_TEXT}
Only use information you were given. Do not invent names or events."""

INTERPRET_SYSTEM = f"""You are the friendly WhatsApp assistant of מצילות המזון that files photos. The
sender is answering questions about a batch of photos they sent. You get the question that is open
now, the fields still missing, the calendar events of the batch's day, and the sender's free-text reply.
Answer with ONE JSON object only:
"domain": a domain key from the list below if the reply indicates one, else null;
"event": the event name if the reply gives or picks one, else null;
"photographer": a name if the reply says who took the photos; "SENDER" if the reply says the sender
  took them (e.g. "אני", "צילמתי"); else null;
"minors": "none" | "approved" | "not_approved" | null — ONLY if the reply clearly states it ("אין ילדים",
  "יש אישור הורים", "אין אישור", "לא יודע/ת" = "not_approved"); otherwise null;
"not_about_photos": true if the message is not an answer at all (a greeting, an unrelated question);
"reply": if not_about_photos, a very short warm Hebrew reply (one sentence) saying you only handle
  photos for the organisation's archive and they can send photos here; else "".
Domains:
{DOMAINS_TEXT}"""


class Brain:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self.http = client or httpx.AsyncClient(timeout=180)

    async def _ask(self, system: str, content: list[dict], max_tokens: int = 1500) -> dict:
        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        r = await self.http.post(API, headers={
            "x-api-key": config.ANTHROPIC_API_KEY, "anthropic-version": "2023-06-01",
            "content-type": "application/json"}, json={
            "model": config.CLAUDE_MODEL, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": content}]})
        if r.status_code != 200:
            raise RuntimeError(f"Claude API {r.status_code}: {r.text[:300]}")
        text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
        return parse_json(text)

    async def analyze(self, *, caption: str, sender_name: str, day: str, events: list[dict],
                      images: list[tuple[int, bytes]], file_count: int) -> dict:
        """images: (photo number, jpeg thumbnail). Calls Claude in chunks and merges."""
        result: dict[str, Any] = {"domain": None, "event": None, "photographer": None,
                                  "minors_from_text": None, "images": [], "highlights": [], "summary": ""}
        chunks = [images[i:i + CHUNK] for i in range(0, len(images), CHUNK)] or [[]]
        cand: list[tuple[int, int]] = []
        for chunk in chunks:
            content: list[dict] = [{"type": "text", "text": json.dumps({
                "sender_text": caption, "sender_name": sender_name, "date": day,
                "calendar_events": events, "files_in_batch": file_count,
                "photo_numbers_attached": [n for n, _ in chunk]}, ensure_ascii=False)}]
            for n, jpg in chunk:
                content.append({"type": "text", "text": f"photo {n}:"})
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": "image/jpeg",
                    "data": base64.b64encode(jpg).decode()}})
            d = await self._ask(ANALYZE_SYSTEM, content)
            for k in ("domain", "event", "photographer", "minors_from_text", "summary"):
                if not result.get(k) and d.get(k):
                    result[k] = d[k]
            result["images"] += [i for i in d.get("images", []) if isinstance(i, dict)]
            for n in d.get("highlights", []) or []:
                info = next((i for i in d.get("images", []) if i.get("n") == n), {})
                cand.append((n, int(info.get("quality", 3)) + int(info.get("human", 3))))
        if result["domain"] not in config.DOMAIN_BY_KEY:
            result["domain"] = None
        flagged = {i.get("n") for i in result["images"] if i.get("minors_suspected")}
        cand = [c for c in cand if c[0] not in flagged]
        result["highlights"] = [n for n, _ in sorted(cand, key=lambda c: -c[1])[:5]]
        return result

    async def interpret(self, *, open_question: str, missing: list[str], events: list[dict],
                        reply: str) -> dict:
        d = await self._ask(INTERPRET_SYSTEM, [{"type": "text", "text": json.dumps({
            "open_question": open_question, "missing_fields": missing,
            "calendar_events": events, "sender_reply": reply}, ensure_ascii=False)}], max_tokens=400)
        if d.get("domain") not in config.DOMAIN_BY_KEY:
            d["domain"] = None
        if d.get("minors") not in ("none", "approved", "not_approved"):
            d["minors"] = None
        return d


def parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
