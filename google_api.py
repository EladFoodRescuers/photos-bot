"""Thin async wrappers over the Google APIs the bot needs: Drive, Google Photos
Library (app-created data only), Sheets, Calendar and Gmail. All calls run as one
organisational Google account through an OAuth refresh token."""
from __future__ import annotations

import base64
import json
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from typing import Any

import httpx

import config

DRIVE = "https://www.googleapis.com/drive/v3"
DRIVE_UP = "https://www.googleapis.com/upload/drive/v3"
PHOTOS = "https://photoslibrary.googleapis.com/v1"
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
CAL = "https://www.googleapis.com/calendar/v3"
GMAIL = "https://gmail.googleapis.com/gmail/v1"
FOLDER = "application/vnd.google-apps.folder"


class GoogleError(Exception):
    pass


class Google:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self.http = client or httpx.AsyncClient(timeout=120)
        self._token = ""
        self._token_exp = 0.0

    # -- auth ------------------------------------------------------------------
    async def token(self) -> str:
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        r = await self.http.post("https://oauth2.googleapis.com/token", data={
            "client_id": config.GOOGLE_CLIENT_ID,
            "client_secret": config.GOOGLE_CLIENT_SECRET,
            "refresh_token": config.GOOGLE_REFRESH_TOKEN,
            "grant_type": "refresh_token",
        })
        if r.status_code != 200:
            raise GoogleError(f"token refresh failed: {r.status_code} {r.text[:300]}")
        d = r.json()
        self._token, self._token_exp = d["access_token"], time.time() + int(d.get("expires_in", 3600))
        return self._token

    async def _req(self, method: str, url: str, **kw) -> Any:
        headers = kw.pop("headers", {})
        headers["Authorization"] = f"Bearer {await self.token()}"
        for attempt in range(3):
            r = await self.http.request(method, url, headers=headers, **kw)
            if r.status_code in (429, 500, 502, 503) and attempt < 2:
                await _sleep(2 ** attempt)
                continue
            break
        if r.status_code >= 400:
            raise GoogleError(f"{method} {url.split('?')[0]} -> {r.status_code}: {r.text[:400]}")
        if not r.content:
            return {}
        ctype = r.headers.get("content-type", "")
        return r.json() if "json" in ctype else r.text

    # -- Drive -------------------------------------------------------------------
    async def find_child(self, parent: str, name: str, mime: str | None = None) -> dict | None:
        q = f"'{parent}' in parents and name = '{_q(name)}' and trashed = false"
        if mime:
            q += f" and mimeType = '{mime}'"
        d = await self._req("GET", f"{DRIVE}/files", params={
            "q": q, "fields": "files(id,name,webViewLink)", "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true", "corpora": "allDrives"})
        files = d.get("files", [])
        return files[0] if files else None

    async def ensure_folder(self, parent: str, name: str) -> dict:
        found = await self.find_child(parent, name, FOLDER)
        if found:
            return found
        return await self._req("POST", f"{DRIVE}/files", params={
            "supportsAllDrives": "true", "fields": "id,name,webViewLink"},
            json={"name": name, "mimeType": FOLDER, "parents": [parent]})

    async def upload_file(self, parent: str, name: str, data: bytes, mime: str) -> dict:
        meta = {"name": name, "parents": [parent]}
        boundary = "photosbotboundary"
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{json.dumps(meta)}\r\n--{boundary}\r\nContent-Type: {mime}\r\n\r\n").encode()
        body += data + f"\r\n--{boundary}--".encode()
        return await self._req("POST", f"{DRIVE_UP}/files", params={
            "uploadType": "multipart", "supportsAllDrives": "true", "fields": "id,name,webViewLink"},
            content=body, headers={"Content-Type": f"multipart/related; boundary={boundary}"})

    async def download(self, file_id: str) -> bytes:
        r = await self.http.get(f"{DRIVE}/files/{file_id}", params={
            "alt": "media", "supportsAllDrives": "true"},
            headers={"Authorization": f"Bearer {await self.token()}"}, follow_redirects=True)
        if r.status_code != 200:
            raise GoogleError(f"drive download failed: {r.status_code}")
        return r.content

    async def move_file(self, file_id: str, new_parent: str) -> None:
        d = await self._req("GET", f"{DRIVE}/files/{file_id}", params={
            "fields": "parents", "supportsAllDrives": "true"})
        await self._req("PATCH", f"{DRIVE}/files/{file_id}", params={
            "addParents": new_parent, "removeParents": ",".join(d.get("parents", [])),
            "supportsAllDrives": "true"}, json={})

    async def rename(self, file_id: str, name: str) -> None:
        await self._req("PATCH", f"{DRIVE}/files/{file_id}", params={"supportsAllDrives": "true"},
                        json={"name": name})

    async def create_sheet(self, parent: str, name: str, tabs: dict[str, list[str]]) -> str:
        found = await self.find_child(parent, name, "application/vnd.google-apps.spreadsheet")
        if found:
            return found["id"]
        f = await self._req("POST", f"{DRIVE}/files", params={"supportsAllDrives": "true", "fields": "id"},
                            json={"name": name, "parents": [parent],
                                  "mimeType": "application/vnd.google-apps.spreadsheet"})
        sid = f["id"]
        reqs = [{"addSheet": {"properties": {"title": t, "rightToLeft": True}}} for t in tabs]
        await self._req("POST", f"{SHEETS}/{sid}:batchUpdate", json={"requests": reqs})
        meta = await self._req("GET", f"{SHEETS}/{sid}", params={"fields": "sheets.properties"})
        first = meta["sheets"][0]["properties"]
        if first["title"] not in tabs:
            await self._req("POST", f"{SHEETS}/{sid}:batchUpdate",
                            json={"requests": [{"deleteSheet": {"sheetId": first["sheetId"]}}]})
        for t, header in tabs.items():
            await self.sheet_update(sid, f"'{t}'!A1", [header])
        return sid

    # -- Sheets ------------------------------------------------------------------
    async def sheet_get(self, sid: str, rng: str) -> list[list[str]]:
        d = await self._req("GET", f"{SHEETS}/{sid}/values/{_url(rng)}")
        return d.get("values", [])

    async def sheet_update(self, sid: str, rng: str, rows: list[list[Any]]) -> None:
        await self._req("PUT", f"{SHEETS}/{sid}/values/{_url(rng)}",
                        params={"valueInputOption": "RAW"}, json={"values": rows})

    async def sheet_append(self, sid: str, tab: str, rows: list[list[Any]]) -> None:
        await self._req("POST", f"{SHEETS}/{sid}/values/{_url(chr(39) + tab + chr(39) + '!A1')}:append",
                        params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
                        json={"values": rows})

    # -- Google Photos (Library API, app-created data only) ----------------------------
    async def photos_upload(self, data: bytes, filename: str, mime: str) -> str:
        """Upload bytes; returns an upload token."""
        r = await self.http.post(f"{PHOTOS}/uploads", content=data, headers={
            "Authorization": f"Bearer {await self.token()}",
            "Content-type": "application/octet-stream",
            "X-Goog-Upload-Content-Type": mime,
            "X-Goog-Upload-Protocol": "raw",
            "X-Goog-Upload-File-Name": filename.encode("ascii", "ignore").decode() or "file",
        })
        if r.status_code != 200:
            raise GoogleError(f"photos upload failed: {r.status_code} {r.text[:300]}")
        return r.text

    async def photos_create(self, album_id: str, items: list[tuple[str, str]]) -> list[str | None]:
        """items: (upload_token, description). Returns media item ids (None on failure)."""
        out: list[str | None] = []
        for i in range(0, len(items), 50):
            chunk = items[i:i + 50]
            d = await self._req("POST", f"{PHOTOS}/mediaItems:batchCreate", json={
                "albumId": album_id,
                "newMediaItems": [{"description": desc[:1000],
                                   "simpleMediaItem": {"uploadToken": tok}} for tok, desc in chunk]})
            for res in d.get("newMediaItemResults", []):
                out.append((res.get("mediaItem") or {}).get("id"))
        return out

    async def photos_albums(self) -> dict[str, dict]:
        albums: dict[str, dict] = {}
        token = None
        while True:
            params = {"pageSize": 50, "excludeNonAppCreatedData": "true"}
            if token:
                params["pageToken"] = token
            d = await self._req("GET", f"{PHOTOS}/albums", params=params)
            for a in d.get("albums", []):
                albums[a.get("title", "")] = a
            token = d.get("nextPageToken")
            if not token:
                return albums

    async def photos_create_album(self, title: str) -> dict:
        return await self._req("POST", f"{PHOTOS}/albums", json={"album": {"title": title}})

    async def photos_add(self, album_id: str, media_ids: list[str]) -> None:
        for i in range(0, len(media_ids), 50):
            await self._req("POST", f"{PHOTOS}/albums/{album_id}:batchAddMediaItems",
                            json={"mediaItemIds": media_ids[i:i + 50]})

    async def photos_remove(self, album_id: str, media_ids: list[str]) -> None:
        for i in range(0, len(media_ids), 50):
            await self._req("POST", f"{PHOTOS}/albums/{album_id}:batchRemoveMediaItems",
                            json={"mediaItemIds": media_ids[i:i + 50]})

    async def photos_describe(self, media_id: str, description: str) -> None:
        await self._req("PATCH", f"{PHOTOS}/mediaItems/{media_id}",
                        params={"updateMask": "description"},
                        json={"description": description[:1000]})

    # -- Calendar -----------------------------------------------------------------
    async def events_on(self, day: datetime) -> list[dict]:
        start = day.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        out = []
        for cal in config.CALENDAR_IDS:
            try:
                d = await self._req("GET", f"{CAL}/calendars/{_url(cal.strip())}/events", params={
                    "timeMin": start.isoformat(), "timeMax": end.isoformat(),
                    "singleEvents": "true", "orderBy": "startTime", "maxResults": 30})
            except GoogleError:
                continue
            for e in d.get("items", []):
                if e.get("summary"):
                    out.append({"title": e["summary"], "location": e.get("location", ""),
                                "start": (e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date", "")})
        return out

    # -- Gmail ----------------------------------------------------------------------
    async def send_email(self, to: list[str], subject: str, html: str) -> None:
        msg = EmailMessage()
        msg["To"] = ", ".join(to)
        msg["Subject"] = subject
        msg.set_content("הודעה זו נשלחה בפורמט HTML.")
        msg.add_alternative(html, subtype="html")
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        await self._req("POST", f"{GMAIL}/users/me/messages/send", json={"raw": raw})


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


def _url(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


async def _sleep(s: float) -> None:
    import asyncio
    await asyncio.sleep(s)
