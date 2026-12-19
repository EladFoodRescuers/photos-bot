"""State of every batch (מקבץ), kept in the Google Sheet "יומן מקבצים" so nothing
is lost when the free server sleeps or restarts. Each batch is one row: readable
columns for people, plus a JSON column with the full state for the bot."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime

import config
from google_api import Google

BATCH_TAB = "מקבצים"
CONTACTS_TAB = "אנשי קשר"
LINKS_TAB = "קישורי אלבומים"
STATE_TAB = "מצב"
BATCH_HEADER = ["מספר", "נפתח", "טלפון השולח", "שם השולח", "סטטוס", "תחום", "אירוע", "תאריך",
                "צלם", "קטינים", "אישור קטינים – מי ומתי", "קבצים", "תיקייה בדרייב", "מומלצות",
                "הצעת נבחרות", "סיכום", "state"]
CONTACTS_HEADER = ["טלפון (972...)", "שם", "מייל", "תפקיד (מנהל/צוות/מתנדב)"]
LINKS_HEADER = ["אלבום", "קישור שיתוף"]

ST_OPEN = "פתוח"
ST_ASKING = "ממתין לתשובה"
ST_FILED = "תויק"
ST_MINORS = "ממתין לאישור קטינים"
ST_NO_ANSWER = "ללא תשובה"

MINORS_LABEL = {None: "", "none": "אין", "approved": "יש אישור", "not_approved": "אין אישור / לא ידוע"}


@dataclass
class FileItem:
    n: int
    msg_id: str
    kind: str
    mime: str
    name: str
    drive_id: str = ""
    photos_id: str = ""
    minors: bool = False
    quality: int = 0
    highlight: bool = False
    compressed: bool = False


@dataclass
class Batch:
    num: int
    sender: str
    sender_name: str
    opened: str
    last_file_at: float
    status: str = ST_OPEN
    caption: str = ""
    files: list[FileItem] = field(default_factory=list)
    domain: str | None = None
    event: str | None = None
    photographer: str | None = None
    minors: str | None = None            # none / approved / not_approved
    minors_recheck: list[int] = field(default_factory=list)
    recheck_answer: str | None = None
    approved_by: str = ""
    events: list[dict] = field(default_factory=list)
    analysis_done: bool = False
    summary: str = ""
    question: str = ""                   # open question key
    asked_at: float = 0.0
    reminded: bool = False
    emailed: bool = False
    drive_folder: str = ""
    drive_link: str = ""
    selected_approved: bool = False
    filed_at: str = ""
    unknown_sender: bool = False

    @property
    def day(self) -> str:
        return self.opened[:10]

    def to_row(self) -> list:
        return [self.num, self.opened, self.sender, self.sender_name, self.status,
                config.DOMAIN_BY_KEY.get(self.domain or "", ""), self.event or "", self.day,
                self.photographer or "", MINORS_LABEL.get(self.minors, ""), self.approved_by,
                len(self.files), self.drive_link,
                ", ".join(str(f.n) for f in self.files if f.highlight),
                "אושרה" if self.selected_approved else "", self.summary,
                json.dumps(asdict(self), ensure_ascii=False)]

    @staticmethod
    def from_json(s: str) -> "Batch":
        d = json.loads(s)
        d["files"] = [FileItem(**f) for f in d.get("files", [])]
        return Batch(**d)


class Store:
    def __init__(self, google: Google) -> None:
        self.g = google
        self.sheet_id = ""
        self.batches: dict[int, Batch] = {}
        self.contacts: dict[str, dict] = {}
        self.seen: set[str] = set()
        self.folders: dict[str, str] = {}
        self.loaded = False
        self.albums: dict[str, str] = {}

    async def load(self) -> None:
        root = config.DRIVE_ROOT_ID
        self.sheet_id = await self.g.create_sheet(root, config.LOG_SHEET_NAME, {
            BATCH_TAB: BATCH_HEADER, CONTACTS_TAB: CONTACTS_HEADER, LINKS_TAB: LINKS_HEADER,
            STATE_TAB: ["סיכום שבועי אחרון נשלח", ""]})
        rows = await self.g.sheet_get(self.sheet_id, f"'{BATCH_TAB}'!A2:Q")
        for r in rows:
            if len(r) >= 17 and r[16]:
                try:
                    b = Batch.from_json(r[16])
                except Exception:
                    continue
                self.batches[b.num] = b
                self.seen.update(f.msg_id for f in b.files)
        await self.load_contacts()
        self.loaded = True

    async def load_contacts(self) -> None:
        rows = await self.g.sheet_get(self.sheet_id, f"'{CONTACTS_TAB}'!A2:D")
        self.contacts = {}
        for r in rows:
            r = r + [""] * (4 - len(r))
            phone = "".join(ch for ch in r[0] if ch.isdigit())
            if phone.startswith("0"):
                phone = "972" + phone[1:]
            if phone:
                self.contacts[phone] = {"name": r[1].strip(), "email": r[2].strip(),
                                        "role": r[3].strip()}

    async def get_state(self, cell: str) -> str:
        rows = await self.g.sheet_get(self.sheet_id, f"'{STATE_TAB}'!{cell}")
        return rows[0][0] if rows and rows[0] else ""

    async def set_state(self, cell: str, value: str) -> None:
        await self.g.sheet_update(self.sheet_id, f"'{STATE_TAB}'!{cell}", [[value]])

    async def album_link(self, title: str) -> str:
        try:
            rows = await self.g.sheet_get(self.sheet_id, f"'{LINKS_TAB}'!A2:B")
        except Exception:
            return ""
        for r in rows:
            if len(r) >= 2 and r[0].strip() == title:
                return r[1].strip()
        return ""

    def is_manager(self, phone: str) -> bool:
        return "מנהל" in self.contacts.get(phone, {}).get("role", "")

    def managers(self) -> list[str]:
        return [p for p, c in self.contacts.items() if "מנהל" in c.get("role", "")]

    def next_num(self) -> int:
        return max(self.batches, default=0) + 1

    def open_batch_of(self, sender: str) -> Batch | None:
        cands = [b for b in self.batches.values() if b.sender == sender and b.status == ST_OPEN]
        return max(cands, key=lambda b: b.num) if cands else None

    def asking_batches_of(self, sender: str) -> list[Batch]:
        return sorted([b for b in self.batches.values() if b.sender == sender and b.status == ST_ASKING],
                      key=lambda b: b.num)

    async def save(self, b: Batch) -> None:
        self.batches[b.num] = b
        await self.g.sheet_update(self.sheet_id, f"'{BATCH_TAB}'!A{b.num + 1}:Q{b.num + 1}", [b.to_row()])

    async def folder(self, *path: str) -> str:
        """Drive folder under the root, created on demand: folder('2026', 'לא לפרסום')."""
        key = "/".join(path)
        if key in self.folders:
            return self.folders[key]
        parent = config.DRIVE_ROOT_ID
        for i, part in enumerate(path):
            k = "/".join(path[:i + 1])
            if k not in self.folders:
                self.folders[k] = (await self.g.ensure_folder(parent, part))["id"]
            parent = self.folders[k]
        return parent


def now() -> datetime:
    return datetime.now(config.TZ)
