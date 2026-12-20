"""Settings for the מצילות המזון photos bot. Everything comes from environment
variables (set in Render). Secrets are never written in code."""
from __future__ import annotations

import os
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Jerusalem")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# --- public address of this server (for OAuth redirect and links) ----------
PUBLIC_URL = env("PUBLIC_URL").rstrip("/")
ADMIN_SECRET = env("ADMIN_SECRET")          # protects /tick, /weekly, /oauth/*

# --- WhatsApp Cloud API (Meta) ----------------------------------------------
WA_TOKEN = env("WA_TOKEN")                  # permanent system-user token (or temporary for tests)
WA_PHONE_NUMBER_ID = env("WA_PHONE_NUMBER_ID")
WA_VERIFY_TOKEN = env("WA_VERIFY_TOKEN")    # any random string, also typed in Meta's webhook screen
WA_APP_SECRET = env("WA_APP_SECRET")        # Meta app secret, to check webhook signatures
GRAPH = "https://graph.facebook.com/" + os.environ.get("WA_GRAPH_VERSION", "v27.0")

# --- Google (one organisational account, e.g. photos@) ----------------------
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET")
GOOGLE_REFRESH_TOKEN = env("GOOGLE_REFRESH_TOKEN")
GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/photoslibrary.appendonly",
    "https://www.googleapis.com/auth/photoslibrary.readonly.appcreateddata",
    "https://www.googleapis.com/auth/photoslibrary.edit.appcreateddata",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]
DRIVE_ROOT_ID = env("DRIVE_ROOT_ID")        # the shared drive (or folder) "מאגר תמונות"
CALENDAR_IDS = [c for c in env("CALENDAR_IDS").split(",") if c.strip()]  # org calendar(s)

# --- Claude API ---------------------------------------------------------------
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY")
CLAUDE_MODEL = env("CLAUDE_MODEL", "claude-haiku-5-5")

# --- behaviour ------------------------------------------------------------------
BATCH_IDLE_SECONDS = int(env("BATCH_IDLE_SECONDS", "120"))      # 2 minutes without a new file
REMINDER_AFTER_HOURS = float(env("REMINDER_AFTER_HOURS", "3"))
EMAIL_AFTER_HOURS = float(env("EMAIL_AFTER_HOURS", "20"))       # still inside the 24h window
UPLOAD_LINK = env("UPLOAD_LINK")            # link to the Drive folder for files too big for WhatsApp
MANAGER_EMAILS = [e for e in env("MANAGER_EMAILS").split(",") if e.strip()]

# Nine fixed domains (from the existing Google Photos procedure). title <= 24 chars
# for WhatsApp list rows; full name is used for the album.
DOMAINS = [
    ("events", "אירועים ועסק חברתי", "אירועים ועסק חברתי"),
    ("rescue", "הצלת מזון וחלוקה", "הצלת מזון וחלוקה"),
    ("team", "צוות וימי גיבוש", "צוות וימי גיבוש"),
    ("markets", "שווקי האוכל", "שווקי האוכל"),
    ("education", "חינוך ובתי ספר", "פרויקטי חינוך ופעילות בבתי ספר"),
    ("kitchen", "מטבח וקולינריה", "מטבח וקולינריה"),
    ("policy", "מדיניות עירונית", "מדיניות עירונית"),
    ("community", "אירועי קהילה", "אירועי קהילה"),
    ("wholesale", "השוק הסיטונאי", "השוק הסיטונאי"),
]
DOMAIN_BY_KEY = {k: full for k, _, full in DOMAINS}

PENDING_ALBUM = "ממתין לשיוך"
MINORS_ALBUM = "ממתין לאישור קטינים"
APPROVED_ALBUM = "מאושר לפרסום"
SELECTED_ALBUM = "נבחרות {year}"
DOMAIN_ALBUM = "{domain} {year}"

LOG_SHEET_NAME = "יומן מקבצים"


def missing_settings() -> list[str]:
    need = {
        "PUBLIC_URL": PUBLIC_URL, "ADMIN_SECRET": ADMIN_SECRET,
        "WA_TOKEN": WA_TOKEN, "WA_PHONE_NUMBER_ID": WA_PHONE_NUMBER_ID,
        "WA_VERIFY_TOKEN": WA_VERIFY_TOKEN, "WA_APP_SECRET": WA_APP_SECRET,
        "GOOGLE_CLIENT_ID": GOOGLE_CLIENT_ID, "GOOGLE_CLIENT_SECRET": GOOGLE_CLIENT_SECRET,
        "GOOGLE_REFRESH_TOKEN": GOOGLE_REFRESH_TOKEN, "DRIVE_ROOT_ID": DRIVE_ROOT_ID,
    }
    # ANTHROPIC_API_KEY is optional: without it the bot still files photos, but
    # skips AI analysis and holds every image for a manager to check for minors.
    return [k for k, v in need.items() if not v]
