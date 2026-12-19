"""Local tests with fake WhatsApp, Google and Claude. Run: python test_local.py"""
import asyncio
import hashlib
import hmac
import io
import json
import os
import time

os.environ.update({"BATCH_IDLE_SECONDS": "0", "WA_APP_SECRET": "appsecret", "WA_VERIFY_TOKEN": "vt",
                   "ADMIN_SECRET": "adm", "DRIVE_ROOT_ID": "ROOT", "CALENDAR_IDS": "cal1",
                   "MANAGER_EMAILS": "social@org.il"})

import config  # noqa: E402
from flow import Bot  # noqa: E402
from store import ST_ASKING, ST_FILED, ST_MINORS, Store  # noqa: E402
from whatsapp import Incoming, parse, signature_ok  # noqa: E402


def jpeg() -> bytes:
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 100, 50)).save(b, "JPEG")
    return b.getvalue()


class FakeGoogle:
    def __init__(self):
        self.files, self.folders, self.sheets, self.albums, self.items = {}, {}, {}, {}, {}
        self.emails, self.n = [], 0

    def _id(self, p):
        self.n += 1
        return f"{p}{self.n}"

    async def find_child(self, parent, name, mime=None):
        for fid, (n, p) in self.folders.items():
            if n == name and p == parent:
                return {"id": fid, "name": n}
        return None

    async def ensure_folder(self, parent, name):
        return await self.find_child(parent, name) or self._mk(parent, name)

    def _mk(self, parent, name):
        fid = self._id("fold")
        self.folders[fid] = (name, parent)
        return {"id": fid, "name": name}

    async def upload_file(self, parent, name, data, mime):
        fid = self._id("file")
        self.files[fid] = {"parent": parent, "name": name, "data": data}
        return {"id": fid}

    async def download(self, fid):
        return self.files[fid]["data"]

    async def move_file(self, fid, parent):
        self.files[fid]["parent"] = parent

    async def create_sheet(self, parent, name, tabs):
        self.sheets = {t: [h] for t, h in tabs.items()}
        return "SHEET"

    async def sheet_get(self, sid, rng):
        tab = rng.split("!")[0].strip("'")
        return [r for r in self.sheets.get(tab, [])[1:]]

    async def sheet_update(self, sid, rng, rows):
        tab, cell = rng.split("!")
        tab = tab.strip("'")
        row = int("".join(ch for ch in cell.split(":")[0] if ch.isdigit()))
        t = self.sheets.setdefault(tab, [[]])
        while len(t) < row:
            t.append([])
        t[row - 1] = [str(x) for x in rows[0]]

    async def photos_upload(self, data, name, mime):
        return "tok-" + name

    async def photos_create(self, album, items):
        out = []
        for tok, desc in items:
            mid = self._id("media")
            self.items[mid] = {"desc": desc, "albums": {album}}
            out.append(mid)
        return out

    async def photos_albums(self):
        return {t: {"id": a} for a, t in self.albums.items()}

    async def photos_create_album(self, title):
        aid = self._id("album")
        self.albums[aid] = title
        return {"id": aid}

    async def photos_add(self, album, ids):
        for i in ids:
            self.items[i]["albums"].add(album)

    async def photos_remove(self, album, ids):
        for i in ids:
            self.items[i]["albums"].discard(album)

    async def photos_describe(self, mid, desc):
        self.items[mid]["desc"] = desc

    async def events_on(self, day):
        return [{"title": "סדנת בישול – בית ספר רמות", "location": "רמות", "start": ""}]

    async def send_email(self, to, subject, html):
        self.emails.append((to, subject))

    def album_titles(self, mid):
        return {self.albums[a] for a in self.items[mid]["albums"]}


class FakeWA:
    def __init__(self):
        self.sent = []

    async def download(self, media_id):
        return jpeg(), "image/jpeg"

    async def text(self, to, text):
        self.sent.append((to, "text", text))

    async def buttons(self, to, text, options):
        self.sent.append((to, "buttons", text, [i for i, _ in options]))

    async def menu(self, to, text, button, rows):
        self.sent.append((to, "menu", text, [r[0] for r in rows]))

    async def mark_read(self, mid):
        pass

    def last(self, to):
        return [s for s in self.sent if s[0] == to][-1]


class FakeBrain:
    def __init__(self, result=None, fail=False):
        self.result, self.fail = result or {}, fail

    async def analyze(self, **kw):
        if self.fail:
            raise RuntimeError("no AI")
        return self.result

    async def interpret(self, **kw):
        if self.fail:
            raise RuntimeError("no AI")
        r = kw["reply"]
        if "שלום" in r:
            return {"not_about_photos": True, "reply": "היי! אני מתייק רק תמונות 🙂"}
        if "שווקים" in r:
            return {"domain": "markets", "event": None, "photographer": None, "minors": None}
        return {}


async def make(brain, contacts=None):
    g, wa = FakeGoogle(), FakeWA()
    store = Store(g)
    await store.load()
    if contacts:
        g.sheets["אנשי קשר"] += contacts
        await store.load_contacts()
    return Bot(g, wa, brain, store), g, wa, store


uid = iter(range(1, 10_000))


def media(sender, caption="", kind="image", name="Dana"):
    i = next(uid)
    return Incoming(msg_id=f"m{i}", sender=sender, name=name, kind=kind, text=caption,
                    media_id=f"x{i}", mime="image/jpeg", timestamp=int(time.time()))


def reply(sender, rid="", text=""):
    return Incoming(msg_id=f"r{next(uid)}", sender=sender, name="Dana", kind="interactive" if rid else "text",
                    text=text, reply_id=rid)


async def send_batch(bot, msgs):
    for m in msgs:
        await bot.handle(m)
    await bot.tick()                              # idle 0s -> closes the batch


async def t1_happy_path():
    brain = FakeBrain({"domain": "kitchen", "event": "סדנת בישול – בית ספר רמות", "photographer": "נועה",
                       "images": [{"n": 1, "minors_suspected": False, "quality": 4},
                                  {"n": 2, "minors_suspected": False, "quality": 5},
                                  {"n": 3, "minors_suspected": False, "quality": 2}],
                       "highlights": [2], "summary": "סדנה"})
    bot, g, wa, store = await make(brain)
    await send_batch(bot, [media("972501", "אלה מהסדנה ברמות, צילמה נועה"), media("972501"), media("972501")])
    b = store.batches[1]
    assert b.status == ST_ASKING and b.question == "minors", (b.status, b.question)
    assert wa.last("972501")[1] == "buttons" and "קיבלתי 3 תמונות" in wa.last("972501")[2]
    await bot.handle(reply("972501", "m:none"))
    assert b.status == ST_FILED, b.status
    for f in b.files:
        titles = g.album_titles(f.photos_id)
        assert titles == {"מטבח וקולינריה " + b.day[:4], "מאושר לפרסום"}, titles
        assert g.items[f.photos_id]["desc"].startswith("צילום: נועה · סדנת בישול")
        assert g.folders[g.files[f.drive_id]["parent"]][0].startswith(b.day)
    assert "תוק לאלבום" in wa.last("972501")[2]
    assert [f.n for f in b.files if f.highlight] == [2]
    row = g.sheets["מקבצים"][1]
    assert row[0] == "1" and row[4] == "תויק" and row[8] == "נועה", row[:10]
    print("✓ 1 happy path: one question, filed, credit, drive, log")


async def t2_ai_flags_minor_recheck_then_manager_release():
    brain = FakeBrain({"domain": "education", "event": "יום שוק", "photographer": None,
                       "images": [{"n": 1, "minors_suspected": False}, {"n": 2, "minors_suspected": True}],
                       "highlights": [1, 2]})
    bot, g, wa, store = await make(brain, [["0521234567", "רכזת סושיאל", "s@org.il", "מנהל"],
                                           ["972502", "דנה", "dana@org.il", "צוות"]])
    await send_batch(bot, [media("972502"), media("972502")])
    b = store.batches[1]
    assert b.question == "photographer"
    await bot.handle(reply("972502", "p:me"))
    assert b.photographer == "דנה" and b.question == "minors"
    await bot.handle(reply("972502", "m:none"))
    assert b.question == "minors_recheck", b.question           # AI flagged photo 2
    assert "בתמונות 2" in wa.last("972502")[2]
    await bot.handle(reply("972502", "m:not"))
    assert b.status == ST_MINORS
    f1, f2 = b.files
    assert "ממתין לאישור קטינים" in g.album_titles(f2.photos_id)
    assert "מאושר לפרסום" not in g.album_titles(f2.photos_id)
    assert "מאושר לפרסום" in g.album_titles(f1.photos_id)
    assert g.folders[g.files[f2.drive_id]["parent"]][1] in [k for k, v in g.folders.items() if v[0] == "לא לפרסום"]
    assert f2.highlight is False, "minors never suggested for נבחרות"
    mgr = [s for s in wa.sent if s[0] == "972521234567"]
    assert mgr and "אישור קטינים 1" in mgr[-1][2]
    # a non-manager cannot release
    await bot.handle(reply("972502", text="אישור קטינים 1"))
    assert b.status == ST_MINORS
    await bot.handle(Incoming(msg_id="mg1", sender="972521234567", name="R", kind="text", text="אישור קטינים 1"))
    assert b.status == ST_FILED and "מאושר לפרסום" in g.album_titles(f2.photos_id)
    assert "ממתין לאישור קטינים" not in g.album_titles(f2.photos_id)
    assert "רכזת סושיאל" in b.approved_by
    await bot.handle(Incoming(msg_id="mg2", sender="972521234567", name="R", kind="text", text="נבחרות 1"))
    assert "נבחרות " + b.day[:4] in g.album_titles(f1.photos_id)
    print("✓ 2 AI flag → re-ask → held; only a manager releases; נבחרות on approval")


async def t3_no_ai_fallback_and_free_text():
    bot, g, wa, store = await make(FakeBrain(fail=True))
    await send_batch(bot, [media("972503")])
    b = store.batches[1]
    assert b.question == "domain" and wa.last("972503")[1] == "menu"
    await bot.handle(reply("972503", text="משהו לא ברור"))          # AI down -> polite re-ask
    assert "לא בטוח שהבנתי" in [s for s in wa.sent if s[1] == "text"][-1][2]
    await bot.handle(reply("972503", "d:markets"))
    assert b.question == "event"
    await bot.handle(reply("972503", "e:0"))
    assert b.event == "סדנת בישול – בית ספר רמות" and b.question == "photographer"
    await bot.handle(reply("972503", "p:other"))
    await bot.handle(reply("972503", text="יוסי כהן"))
    assert b.photographer == "יוסי כהן" and b.question == "minors"
    await bot.handle(reply("972503", "m:none"))
    assert b.question == "minors_recheck", "without AI every photo must be re-checked by a person"
    await bot.handle(reply("972503", "m:none"))
    assert b.status == ST_FILED
    print("✓ 3 works without AI; asks everything; person confirms minors twice")


async def t4_not_approved_all_held_and_text_answer():
    bot, g, wa, store = await make(FakeBrain({"domain": None, "images": []}))
    await send_batch(bot, [media("972504"), media("972504")])
    b = store.batches[1]
    await bot.handle(reply("972504", text="שלום מה נשמע"))
    assert "אני מתייק רק תמונות" in [s for s in wa.sent if s[1] == "text"][-1][2]
    await bot.handle(reply("972504", text="זה מהשווקים"))
    assert b.domain == "markets"
    await bot.handle(reply("972504", "e:none"))
    await bot.handle(reply("972504", "p:me"))
    await bot.handle(reply("972504", "m:not"))
    assert b.status == ST_MINORS
    for f in b.files:
        assert g.album_titles(f.photos_id) == {"ממתין לאישור קטינים"}
    assert "ממתינות לאישור" in wa.last("972504")[2]
    assert g.emails, "no manager on WhatsApp -> e-mail to MANAGER_EMAILS"
    print("✓ 4 no consent → everything held, nothing in shared albums, manager e-mailed")


async def t5_unknown_sender_held_even_if_approved():
    bot, g, wa, store = await make(FakeBrain({"domain": "community", "event": "x", "photographer": "a",
                                              "minors_from_text": "none", "images": []}),
                                   [["0521234567", "רכזת", "", "מנהל"]])
    await send_batch(bot, [media("972999")])
    b = store.batches[1]
    assert b.status == ST_MINORS and g.album_titles(b.files[0].photos_id) == {"ממתין לאישור קטינים"}
    print("✓ 5 unknown sender never reaches shared albums by itself")


async def t6_dedupe_reminder_caption():
    bot, g, wa, store = await make(FakeBrain({"domain": "team", "event": "", "photographer": "x", "images": []}))
    m = media("972505")
    await bot.handle(m)
    await bot.handle(m)                                    # Meta retry
    await bot.handle(reply("972505", text="מיום הגיבוש"))   # text while batch open = caption
    await bot.tick()
    b = store.batches[1]
    assert len(b.files) == 1 and "גיבוש" in b.caption
    assert b.question == "minors"
    b.asked_at -= 4 * 3600
    r = await bot.tick()
    assert r["reminded"] == 1 and b.reminded
    print("✓ 6 duplicates ignored, text joins caption, reminder after 3h")


async def t7_weekly():
    bot, g, wa, store = await make(FakeBrain({"domain": "team", "event": "x", "photographer": "x",
                                              "minors_from_text": "none",
                                              "images": [{"n": 1, "minors_suspected": False}],
                                              "highlights": [1]}))
    await send_batch(bot, [media("972506")])
    html = await bot.weekly()
    assert "נבחרות 1" in html and g.emails
    print("✓ 7 weekly summary e-mail with נבחרות suggestions")


def t8_webhook_parsing():
    body = json.dumps({"entry": [{"changes": [{"value": {
        "contacts": [{"wa_id": "9725", "profile": {"name": "Dana"}}],
        "messages": [{"id": "w1", "from": "9725", "timestamp": "1", "type": "image",
                      "image": {"id": "MID", "mime_type": "image/jpeg", "caption": "hi"}},
                     {"id": "w2", "from": "9725", "timestamp": "2", "type": "interactive",
                      "interactive": {"type": "button_reply", "button_reply": {"id": "m:none", "title": "לא"}}},
                     {"id": "w3", "from": "9725", "timestamp": "3", "type": "document",
                      "document": {"id": "D", "mime_type": "application/pdf", "filename": "a.pdf"}}]}}]}]}).encode()
    sig = "sha256=" + hmac.new(b"appsecret", body, hashlib.sha256).hexdigest()
    assert signature_ok(body, sig) and not signature_ok(body, "sha256=bad")
    ms = parse(json.loads(body))
    assert [m.kind for m in ms] == ["image", "interactive", "other_document"]
    assert ms[0].text == "hi" and ms[0].name == "Dana" and ms[1].reply_id == "m:none"
    from fastapi.testclient import TestClient
    import app as appmod
    c = TestClient(appmod.app)
    assert c.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "vt",
                                     "hub.challenge": "123"}).text == "123"
    assert c.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "no"}).status_code == 403
    assert c.post("/webhook", content=body, headers={"x-hub-signature-256": "sha256=bad"}).status_code == 401
    assert c.get("/weekly").status_code == 403
    assert "missing_settings" in c.get("/").json()
    print("✓ 8 webhook: verification, signature check, parsing, admin protection")


async def main():
    for t in (t1_happy_path, t2_ai_flags_minor_recheck_then_manager_release, t3_no_ai_fallback_and_free_text,
              t4_not_approved_all_held_and_text_answer, t5_unknown_sender_held_even_if_approved,
              t6_dedupe_reminder_caption, t7_weekly):
        await t()
    t8_webhook_parsing()
    print("all tests passed")


asyncio.run(main())
