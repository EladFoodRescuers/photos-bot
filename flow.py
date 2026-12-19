"""The bot's logic. Fixed rules (code) form the skeleton: every file is saved at
once, originals go to Drive, and minors are a hard gate that only a person can
open. Claude (brain.py) only reads, suggests and words the conversation."""
from __future__ import annotations

import asyncio
import logging
import mimetypes
import re
import time
from datetime import datetime

import config
from brain import Brain, thumbnail
from google_api import Google
from store import (ST_ASKING, ST_FILED, ST_MINORS, ST_NO_ANSWER, ST_OPEN, Batch, FileItem,
                   Store, now)
from whatsapp import Incoming, WhatsApp

log = logging.getLogger("photos-bot")

MINOR_BUTTONS = [("m:none", "לא"), ("m:approved", "כן, יש אישור"), ("m:not", "אין אישור/לא יודע")]
MINOR_IDS = {"m:none": "none", "m:approved": "approved", "m:not": "not_approved"}
HELP = ("היי! 👋 זה המספר של מצילות המזון לאיסוף תמונות.\n"
        "שלחו לכאן תמונות וסרטונים מפעילויות, ואני אתייק אותם במאגר הארגוני עם קרדיט לצלם.\n"
        "טיפ: כדי לשמור על איכות מלאה, שלחו כ\"קובץ\" (מסמך) ולא כתמונה רגילה.")
FILE_TIP = ("\n\nטיפ קטן 🙏 תמונות שנשלחות כ\"תמונה\" נדחסות. אם יש פה תמונות לתורמים או לסושיאל, "
            "כדאי לשלוח אותן שוב כ\"קובץ\" (📎 ← מסמך ← בחירת התמונות) כדי שהאיכות תישמר.")


def fmt_day(day: str) -> str:
    y, m, d = day.split("-")
    return f"{d}.{m}.{y}"


class Bot:
    def __init__(self, google: Google, wa: WhatsApp, brain: Brain, store: Store) -> None:
        self.g, self.wa, self.brain, self.store = google, wa, brain, store
        self.locks: dict[str, asyncio.Lock] = {}
        self.thumbs: dict[tuple[int, int], bytes] = {}
        self.timers: dict[int, asyncio.Task] = {}

    def lock(self, sender: str) -> asyncio.Lock:
        return self.locks.setdefault(sender, asyncio.Lock())

    # ------------------------------------------------------------------ incoming
    async def handle(self, m: Incoming) -> None:
        if not m.msg_id or m.msg_id in self.store.seen:
            return
        self.store.seen.add(m.msg_id)
        await self.wa.mark_read(m.msg_id)
        async with self.lock(m.sender):
            if m.kind == "text" and self.store.is_manager(m.sender) and await self.command(m):
                return
            if m.kind in ("image", "video", "document"):
                await self.add_file(m)
            elif m.kind == "other_document":
                await self.wa.text(m.sender, "אני מתייק רק תמונות וסרטונים 🙂 את הקובץ הזה לא שמרתי.")
            elif m.kind in ("text", "interactive"):
                await self.on_text(m)

    async def on_text(self, m: Incoming) -> None:
        open_b = self.store.open_batch_of(m.sender)
        asking = self.store.asking_batches_of(m.sender)
        if open_b and not m.reply_id:
            open_b.caption = (open_b.caption + "\n" + m.text).strip()
            await self.store.save(open_b)
            return
        if asking:
            await self.answer(asking[0], m)
            return
        extra = f"\nסרטון גדול מדי לוואטסאפ? אפשר להעלות אותו כאן: {config.UPLOAD_LINK}" if config.UPLOAD_LINK else ""
        await self.wa.text(m.sender, HELP + extra)

    # ------------------------------------------------------------------ files
    async def add_file(self, m: Incoming) -> None:
        b = self.store.open_batch_of(m.sender)
        if not b:
            contact = self.store.contacts.get(m.sender, {})
            b = Batch(num=self.store.next_num(), sender=m.sender,
                      sender_name=contact.get("name") or m.name or m.sender,
                      opened=now().isoformat(timespec="seconds"), last_file_at=time.time(),
                      unknown_sender=bool(self.store.contacts) and m.sender not in self.store.contacts)
            await self.store.save(b)
        n = len(b.files) + 1
        data, mime = await self.wa.download(m.media_id)
        mime = m.mime or mime or "application/octet-stream"
        ext = mimetypes.guess_extension(mime.split(";")[0]) or ""
        if m.filename and "." in m.filename:
            ext = "." + m.filename.rsplit(".", 1)[1]
        name = f"{b.num:04d}-{n:03d}{ext}"
        f = FileItem(n=n, msg_id=m.msg_id, kind=m.kind, mime=mime, name=m.filename or name,
                     compressed=m.kind in ("image", "video"))
        folder = await self.store.folder(config.PENDING_ALBUM, f"מקבץ {b.num}")
        up = await self.g.upload_file(folder, name, data, mime)
        f.drive_id = up["id"]
        if not b.drive_link:
            b.drive_folder = folder
            b.drive_link = f"https://drive.google.com/drive/folders/{folder}"
        try:
            token = await self.g.photos_upload(data, name, mime)
            album = await self.album(config.PENDING_ALBUM)
            ids = await self.g.photos_create(album, [(token, f"מקבץ {b.num} · ממתין לשיוך")])
            f.photos_id = ids[0] or ""
        except Exception as e:  # Drive copy exists; filing will retry Photos
            log.warning("photos upload failed for batch %s file %s: %s", b.num, n, e)
        if mime.startswith("image/"):
            t = thumbnail(data)
            if t:
                self.thumbs[(b.num, n)] = t
        if m.text:
            b.caption = (b.caption + "\n" + m.text).strip()
        b.files.append(f)
        b.last_file_at = time.time()
        await self.store.save(b)
        self.schedule_close(b.num)

    def schedule_close(self, num: int) -> None:
        old = self.timers.get(num)
        if old and not old.done():
            old.cancel()

        async def later() -> None:
            await asyncio.sleep(config.BATCH_IDLE_SECONDS + 1)
            b = self.store.batches.get(num)
            if b:
                async with self.lock(b.sender):
                    await self.close_if_idle(b)
        self.timers[num] = asyncio.create_task(later())

    async def close_if_idle(self, b: Batch) -> None:
        if b.status != ST_OPEN or time.time() - b.last_file_at < config.BATCH_IDLE_SECONDS:
            return
        b.status = ST_ASKING
        await self.store.save(b)
        await self.analyze(b)
        photos = sum(1 for f in b.files if f.mime.startswith("image/"))
        videos = len(b.files) - photos
        parts = [f"{photos} תמונות" if photos != 1 else "תמונה אחת"] if photos else []
        if videos:
            parts.append(f"{videos} סרטונים" if videos != 1 else "סרטון אחד")
        intro = f"תודה! קיבלתי {' ו-'.join(parts)} 📸 (מקבץ {b.num})"
        if any(f.compressed for f in b.files):
            intro += FILE_TIP
        if b.unknown_sender:
            await self.notify_managers(
                f"מספר שלא מופיע באנשי הקשר ({b.sender}, {b.sender_name}) שלח מקבץ {b.num}. "
                "התמונות שמורות ב\"ממתין לשיוך\" ולא יתויקו לאלבומים עד שתוסיפו אותו לגיליון אנשי הקשר.")
        await self.ask_next(b, intro)

    async def analyze(self, b: Batch) -> None:
        try:
            day = datetime.fromisoformat(b.opened)
            b.events = await self.g.events_on(day) if config.CALENDAR_IDS else []
        except Exception as e:
            log.warning("calendar failed: %s", e)
            b.events = []
        images: list[tuple[int, bytes]] = []
        for f in b.files:
            if not f.mime.startswith("image/"):
                continue
            t = self.thumbs.get((b.num, f.n))
            if not t and f.drive_id:
                try:
                    t = thumbnail(await self.g.download(f.drive_id))
                except Exception:
                    t = None
            if t:
                images.append((f.n, t))
        try:
            res = await self.brain.analyze(caption=b.caption, sender_name=b.sender_name, day=b.day,
                                           events=b.events, images=images, file_count=len(b.files))
        except Exception as e:  # no AI: the bot still works with plain questions
            log.warning("analysis failed for batch %s: %s", b.num, e)
            res = {}
            # without AI every image counts as "maybe minors" so the human re-check happens
            for f in b.files:
                f.minors = f.mime.startswith("image/")
        b.domain = b.domain or res.get("domain")
        b.event = b.event or res.get("event")
        if res.get("photographer"):
            b.photographer = res["photographer"]
        if res.get("minors_from_text") in ("none", "approved", "not_approved"):
            b.minors = res["minors_from_text"]
        b.summary = res.get("summary", "") or b.summary
        info = {i.get("n"): i for i in res.get("images", []) if isinstance(i, dict)}
        for f in b.files:
            i = info.get(f.n)
            if i:
                f.minors = bool(i.get("minors_suspected"))
                f.quality = int(i.get("quality") or 0)
            f.highlight = f.n in (res.get("highlights") or []) and not f.minors
        b.analysis_done = True
        await self.store.save(b)

    # ------------------------------------------------------------------ questions
    def next_question(self, b: Batch) -> str | None:
        if not b.domain:
            return "domain"
        if b.event is None:
            return "event"
        if not b.photographer:
            return "photographer" if b.question != "photographer_name" else "photographer_name"
        if not b.minors:
            return "minors"
        flagged = [f.n for f in b.files if f.minors]
        if b.minors == "none" and flagged and not b.recheck_answer:
            return "minors_recheck"
        return None

    async def ask_next(self, b: Batch, intro: str = "") -> None:
        q = self.next_question(b)
        if q is None:
            if intro:
                await self.wa.text(b.sender, intro)
            await self.file(b)
            return
        b.question, b.asked_at = q, time.time()
        await self.store.save(b)
        await self.ask(b, q, intro)

    async def ask(self, b: Batch, q: str, intro: str = "") -> None:
        pre = (intro + "\n\n") if intro else ""
        to = b.sender
        if q == "domain":
            rows = [(f"d:{k}", short, full if full != short else "") for k, short, full in config.DOMAINS]
            await self.wa.menu(to, pre + "לאיזה תחום זה שייך?", "בחירת תחום", rows)
        elif q == "event":
            rows = [(f"e:{i}", e["title"][:24], e["title"][24:72] or e.get("location", "")[:72])
                    for i, e in enumerate(b.events[:8])]
            rows.append(("e:none", "בלי אירוע מסוים", ""))
            text = pre + "מאיזה אירוע או פעילות התמונות?"
            text += "\nאפשר לבחור מהרשימה, או פשוט לכתוב את שם האירוע." if b.events else "\nכתבו בהודעה את שם האירוע, או בחרו \"בלי אירוע מסוים\"."
            await self.wa.menu(to, text, "בחירת אירוע", rows)
        elif q == "photographer":
            await self.wa.buttons(to, pre + "מי צילם?", [("p:me", "אני צילמתי"), ("p:other", "מישהו אחר")])
        elif q == "photographer_name":
            await self.wa.text(to, pre + "מה שם הצלם/ת? 📷")
        elif q == "minors":
            await self.wa.buttons(to, pre + "יש בתמונות ילדים או נוער מתחת לגיל 18?", MINOR_BUTTONS)
        elif q == "minors_recheck":
            nums = ", ".join(str(f.n) for f in b.files if f.minors)
            await self.wa.buttons(to, pre + f"רק לוודא 🙏 בתמונות {nums} במקבץ נראה לי שאולי יש ילדים או נוער. "
                                  "יש בהן קטינים?", MINOR_BUTTONS)

    async def answer(self, b: Batch, m: Incoming) -> None:
        q = b.question
        rid = m.reply_id
        handled = False
        if rid.startswith("d:") and rid[2:] in config.DOMAIN_BY_KEY:
            b.domain, handled = rid[2:], True
        elif rid.startswith("e:"):
            if rid == "e:none":
                b.event = ""
            else:
                i = int(rid[2:])
                b.event = b.events[i]["title"] if i < len(b.events) else m.text
            handled = True
        elif rid == "p:me":
            b.photographer, handled = b.sender_name, True
        elif rid == "p:other":
            b.question, handled = "photographer_name", True
            await self.store.save(b)
            await self.ask(b, "photographer_name")
            return
        elif rid in MINOR_IDS:
            val = MINOR_IDS[rid]
            if q == "minors_recheck":
                b.recheck_answer = val
            else:
                b.minors = val
            handled = True
        elif not rid:
            if q == "photographer_name" and len(m.text.strip()) <= 40 and "\n" not in m.text.strip():
                b.photographer, handled = m.text.strip(), True
            else:
                handled = await self.interpret(b, m)
                if handled is None:
                    return
        if not handled:
            await self.wa.text(b.sender, "לא בטוח שהבנתי 🙂")
            await self.ask(b, q)
            return
        if b.minors == "approved" and not b.approved_by:
            b.approved_by = f"{b.sender_name} (השולח) · {now().strftime('%d.%m.%Y %H:%M')}"
        if b.recheck_answer == "approved" and not b.approved_by:
            b.approved_by = f"{b.sender_name} (השולח) · {now().strftime('%d.%m.%Y %H:%M')}"
        await self.store.save(b)
        await self.ask_next(b)

    async def interpret(self, b: Batch, m: Incoming) -> bool | None:
        missing = [k for k in ("domain", "event", "photographer", "minors")
                   if (k == "event" and b.event is None) or (k != "event" and not getattr(b, k))]
        try:
            d = await self.brain.interpret(open_question=b.question, missing=missing, events=b.events,
                                           reply=m.text)
        except Exception as e:
            log.warning("interpret failed: %s", e)
            return False
        if d.get("not_about_photos"):
            if d.get("reply"):
                await self.wa.text(b.sender, d["reply"])
            await self.ask(b, b.question)
            return None
        got = False
        if d.get("domain") and not b.domain:
            b.domain, got = d["domain"], True
        if d.get("event") and b.event is None:
            b.event, got = d["event"], True
        if d.get("photographer") and not b.photographer:
            b.photographer = b.sender_name if d["photographer"] == "SENDER" else d["photographer"]
            got = True
        if d.get("minors"):
            # a written answer about minors counts only for the question that is open now
            if b.question == "minors" and not b.minors:
                b.minors, got = d["minors"], True
            elif b.question == "minors_recheck" and not b.recheck_answer:
                b.recheck_answer, got = d["minors"], True
        return got

    # ------------------------------------------------------------------ filing
    async def album(self, title: str) -> str:
        if not self.store.albums:
            self.store.albums = {t: a["id"] for t, a in (await self.g.photos_albums()).items()}
        if title not in self.store.albums:
            self.store.albums[title] = (await self.g.photos_create_album(title))["id"]
        return self.store.albums[title]

    def restricted(self, b: Batch, f: FileItem) -> bool:
        """THE minors gate. Fixed rule, not a model decision."""
        if b.unknown_sender:
            return True
        if b.minors == "approved":
            return False
        if b.minors != "none":
            return True             # not_approved, or no answer at all
        if f.minors:
            return b.recheck_answer != "none" and b.recheck_answer != "approved"
        return False

    def description(self, b: Batch) -> str:
        parts = [f"צילום: {b.photographer}" if b.photographer else "",
                 b.event or "", fmt_day(b.day), f"מקבץ {b.num}"]
        return " · ".join(p for p in parts if p)

    async def file(self, b: Batch) -> None:
        year = b.day[:4]
        domain = config.DOMAIN_BY_KEY.get(b.domain or "", "")
        desc = self.description(b)
        open_files = [f for f in b.files if not self.restricted(b, f)]
        held = [f for f in b.files if self.restricted(b, f)]
        # make sure every file exists in Photos (an upload may have failed earlier)
        for f in b.files:
            if not f.photos_id and f.drive_id:
                try:
                    data = await self.g.download(f.drive_id)
                    tok = await self.g.photos_upload(data, f.name, f.mime)
                    f.photos_id = (await self.g.photos_create(await self.album(config.PENDING_ALBUM),
                                                              [(tok, desc)]))[0] or ""
                except Exception as e:
                    log.warning("photos retry failed: %s", e)
        for f in b.files:
            if f.photos_id:
                try:
                    await self.g.photos_describe(f.photos_id, desc + (" · ⭐ מומלצת" if f.highlight else ""))
                except Exception as e:
                    log.warning("describe failed: %s", e)
        ids_open = [f.photos_id for f in open_files if f.photos_id]
        ids_held = [f.photos_id for f in held if f.photos_id]
        domain_album = config.DOMAIN_ALBUM.format(domain=domain, year=year)
        if ids_open:
            await self.g.photos_add(await self.album(domain_album), ids_open)
            await self.g.photos_add(await self.album(config.APPROVED_ALBUM), ids_open)
        if ids_held:
            await self.g.photos_add(await self.album(config.MINORS_ALBUM), ids_held)
        ids_all = ids_open + ids_held
        if ids_all:
            await self.g.photos_remove(await self.album(config.PENDING_ALBUM), ids_all)
        # Drive: event folder under the year; held files into "לא לפרסום"
        folder_name = f"{b.day} {b.event or domain}".strip()
        target = await self.store.folder(year, folder_name)
        for f in open_files:
            await self.g.move_file(f.drive_id, target)
        if held:
            held_target = await self.store.folder(year, "לא לפרסום", folder_name)
            for f in held:
                await self.g.move_file(f.drive_id, held_target)
        b.drive_folder, b.drive_link = target, f"https://drive.google.com/drive/folders/{target}"
        b.status = ST_MINORS if held else ST_FILED
        b.question, b.filed_at = "", now().isoformat(timespec="seconds")
        await self.store.save(b)
        link = await self.store.album_link(domain_album)
        if held and not open_files:
            msg = (f"תודה! 💚 התמונות שמורות, אבל בגלל שיש בהן קטינים בלי אישור פרסום הן ממתינות לאישור "
                   "ולא נכנסו לאלבומים המשותפים. מנהל/ת המאגר יקבלו על זה עדכון.")
        else:
            msg = f"תוק לאלבום «{domain_album}»{' · ' + b.event if b.event else ''}. תודה שאתם מצלמים 💚"
            if link:
                msg += f"\n{link}"
            if held:
                msg += f"\n({len(held)} תמונות עם קטינים ממתינות לאישור פרסום ולא נכנסו לאלבום.)"
        await self.wa.text(b.sender, msg)
        if held and not b.unknown_sender:
            await self.notify_managers(
                f"מקבץ {b.num} ({b.sender_name}, {b.event or domain}, {fmt_day(b.day)}): "
                f"{len(held)} קבצים עם קטינים בלי אישור פרסום ממתינים באלבום \"{config.MINORS_ALBUM}\".\n"
                f"כשיש אישור, שלחו לי: אישור קטינים {b.num}")

    # ------------------------------------------------------------------ managers
    async def notify_managers(self, text: str) -> None:
        sent_wa = False
        for phone in self.store.managers():
            try:
                await self.wa.text(phone, text)
                sent_wa = True
            except Exception:
                pass            # outside the 24h window: fall back to e-mail
        emails = config.MANAGER_EMAILS + [c["email"] for p, c in self.store.contacts.items()
                                          if "מנהל" in c.get("role", "") and c.get("email")]
        if emails and not sent_wa:
            try:
                await self.g.send_email(sorted(set(emails)), "בוט התמונות – דורש טיפול",
                                        f'<div dir="rtl">{text}</div>')
            except Exception as e:
                log.warning("manager e-mail failed: %s", e)

    async def command(self, m: Incoming) -> bool:
        t = m.text.strip()
        who = self.store.contacts.get(m.sender, {}).get("name") or m.name
        mm = re.match(r"^אישור קטינים\s+(\d+)$", t)
        if mm:
            b = self.store.batches.get(int(mm.group(1)))
            if not b:
                await self.wa.text(m.sender, "לא מצאתי מקבץ כזה.")
                return True
            if b.status != ST_MINORS and not (b.unknown_sender and b.status in (ST_FILED, ST_MINORS)):
                await self.wa.text(m.sender, f"במקבץ {b.num} אין קבצים שממתינים לאישור.")
                return True
            held = [f for f in b.files if self.restricted(b, f)]
            b.minors, b.recheck_answer, b.unknown_sender = "approved", "approved", False
            b.approved_by = f"{who} (מנהל/ת) · {now().strftime('%d.%m.%Y %H:%M')}"
            await self.release(b, held)
            await self.wa.text(m.sender, f"מקבץ {b.num} שוחרר לאלבומים. האישור נרשם ביומן המקבצים ✅")
            return True
        mm = re.match(r"^נבחרות\s+(\d+)(?:\s*[:：]\s*([\d,\s]+))?$", t)
        if mm:
            b = self.store.batches.get(int(mm.group(1)))
            if not b:
                await self.wa.text(m.sender, "לא מצאתי מקבץ כזה.")
                return True
            wanted = {int(x) for x in re.findall(r"\d+", mm.group(2) or "")}
            chosen = [f for f in b.files if (f.n in wanted if wanted else f.highlight)
                      and not self.restricted(b, f) and f.photos_id]
            if not chosen:
                await self.wa.text(m.sender, "אין תמונות מתאימות (אולי הן ממתינות לאישור קטינים).")
                return True
            await self.g.photos_add(await self.album(config.SELECTED_ALBUM.format(year=b.day[:4])),
                                    [f.photos_id for f in chosen])
            for f in chosen:
                f.highlight = True
            b.selected_approved = True
            await self.store.save(b)
            await self.wa.text(m.sender, f"הוספתי {len(chosen)} תמונות מקבץ {b.num} ל\"נבחרות\" ⭐")
            return True
        if t in ("סטטוס", "עזרה"):
            bs = list(self.store.batches.values())
            await self.wa.text(m.sender, (
                f"מקבצים: {len(bs)} · ממתינים לתשובה: {sum(b.status == ST_ASKING for b in bs)} · "
                f"ממתינים לאישור קטינים: {sum(b.status == ST_MINORS for b in bs)}\n\n"
                "פקודות:\n• אישור קטינים <מספר מקבץ>\n• נבחרות <מספר מקבץ> (או: נבחרות 12: 1,4,7)\n• סטטוס"))
            return True
        return False

    async def release(self, b: Batch, held: list[FileItem]) -> None:
        """After a manager's approval: move held files into the open albums."""
        year = b.day[:4]
        domain = config.DOMAIN_BY_KEY.get(b.domain or "", "")
        if not domain:
            await self.store.save(b)
            return
        ids = [f.photos_id for f in held if f.photos_id]
        domain_album = config.DOMAIN_ALBUM.format(domain=domain, year=year)
        await self.g.photos_add(await self.album(domain_album), ids)
        await self.g.photos_add(await self.album(config.APPROVED_ALBUM), ids)
        try:
            await self.g.photos_remove(await self.album(config.MINORS_ALBUM), ids)
        except Exception:
            pass
        try:
            await self.g.photos_remove(await self.album(config.PENDING_ALBUM), ids)
        except Exception:
            pass
        target = await self.store.folder(year, f"{b.day} {b.event or domain}".strip())
        for f in held:
            await self.g.move_file(f.drive_id, target)
        b.status = ST_FILED
        await self.store.save(b)

    # ------------------------------------------------------------------ periodic
    async def tick(self) -> dict:
        """Called every few minutes: close idle batches, send reminders."""
        done = {"closed": 0, "reminded": 0, "emailed": 0}
        t = time.time()
        for b in list(self.store.batches.values()):
            async with self.lock(b.sender):
                if b.status == ST_OPEN and t - b.last_file_at >= config.BATCH_IDLE_SECONDS:
                    await self.close_if_idle(b)
                    done["closed"] += 1
                elif b.status == ST_ASKING and b.question:
                    waited = (t - b.asked_at) / 3600
                    if not b.reminded and waited >= config.REMINDER_AFTER_HOURS:
                        b.reminded = True
                        await self.store.save(b)
                        await self.wa.text(b.sender, "רק שאלה קטנה על התמונות ששלחת, כדי שנדע לאן לתייק אותן 😊")
                        await self.ask(b, b.question)
                        done["reminded"] += 1
                    elif b.reminded and not b.emailed and waited >= config.EMAIL_AFTER_HOURS:
                        b.emailed = True
                        email = self.store.contacts.get(b.sender, {}).get("email")
                        if email:
                            await self.g.send_email([email], f"שאלה קטנה על התמונות ששלחת (מקבץ {b.num})",
                                f'<div dir="rtl">היי {b.sender_name},<br>שלחת לבוט התמונות של מצילות המזון '
                                f'{len(b.files)} קבצים ב-{fmt_day(b.day)}. כדי שנדע לאן לתייק אותם, '
                                'אפשר לענות לשאלה בוואטסאפ, או פשוט להשיב למייל הזה עם התחום, האירוע, מי צילם '
                                'והאם יש בתמונות קטינים (ואם כן, האם יש אישור פרסום).<br>תודה! 💚</div>')
                            done["emailed"] += 1
                        await self.store.save(b)
                    elif waited >= 7 * 24:
                        b.status = ST_NO_ANSWER
                        await self.store.save(b)
        return done

    async def weekly(self) -> str:
        """Weekly summary e-mail for the manager(s) of the archive."""
        week_ago = time.time() - 7 * 24 * 3600
        bs = sorted(self.store.batches.values(), key=lambda b: b.num)
        recent = [b for b in bs if datetime.fromisoformat(b.opened).timestamp() >= week_ago]
        rows = "".join(
            f"<li>מקבץ {b.num} · {b.sender_name} · {config.DOMAIN_BY_KEY.get(b.domain or '', '—')} · "
            f"{b.event or '—'} · {len(b.files)} קבצים · {b.status} · <a href='{b.drive_link}'>דרייב</a></li>"
            for b in recent)
        sugg = "".join(
            f"<li>מקבץ {b.num} ({b.event or config.DOMAIN_BY_KEY.get(b.domain or '', '')}): תמונות "
            f"{', '.join(str(f.n) for f in b.files if f.highlight)} — לאישור שלחו לבוט: <b>נבחרות {b.num}</b></li>"
            for b in recent if b.status == ST_FILED and not b.selected_approved and any(f.highlight for f in b.files))
        minors = "".join(f"<li>מקבץ {b.num} · {b.sender_name} · {b.event or ''} — שלחו: <b>אישור קטינים {b.num}</b></li>"
                         for b in bs if b.status == ST_MINORS)
        waiting = "".join(f"<li>מקבץ {b.num} · {b.sender_name} · {len(b.files)} קבצים · {b.status}</li>"
                          for b in bs if b.status in (ST_ASKING, ST_NO_ANSWER))
        html = (f'<div dir="rtl" style="font-family:Arial;line-height:1.7"><p>שלום,</p><p>סיכום שבועי של בוט התמונות:</p>'
                f"<p><b>📥 מקבצים חדשים השבוע ({len(recent)})</b></p><ul>{rows or '<li>אין</li>'}</ul>"
                f"<p><b>⭐ הצעות לנבחרות</b></p><ul>{sugg or '<li>אין</li>'}</ul>"
                f"<p><b>🧒 ממתינים לאישור קטינים</b></p><ul>{minors or '<li>אין</li>'}</ul>"
                f"<p><b>⏳ מחכים לתשובה מהשולח</b></p><ul>{waiting or '<li>אין</li>'}</ul></div>")
        emails = config.MANAGER_EMAILS + [c["email"] for c in self.store.contacts.values()
                                          if "מנהל" in c.get("role", "") and c.get("email")]
        if emails:
            await self.g.send_email(sorted(set(emails)), "בוט התמונות – סיכום שבועי", html)
        return html
