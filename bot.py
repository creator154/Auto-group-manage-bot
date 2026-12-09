import logging
import os
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from telegram import Update, ChatPermissions
from telegram.constants import ChatMemberStatus, ChatType
from telegram.ext import Application, ApplicationBuilder, CommandHandler, ContextTypes

TOKEN = os.getenv("BOT_TOKEN", "").strip()
DB_PATH = os.getenv("DATABASE_PATH", "bot_data.db")
TIMEZONE = ZoneInfo(os.getenv("TIMEZONE", "Asia/Kolkata"))
CHECK_EVERY_SECONDS = int(os.getenv("CHECK_EVERY_SECONDS", "15"))

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("group-auto-lock")

PERMISSION_FIELDS = {
    "text": "can_send_messages",
    "photos": "can_send_photos",
    "videos": "can_send_videos",
    "documents": "can_send_documents",
    "audio": "can_send_audios",
    "voice": "can_send_voice_notes",
    "videonotes": "can_send_video_notes",
    "stickers": "can_send_other_messages",
    "polls": "can_send_polls",
    "linkpreview": "can_add_web_page_previews",
}
DEFAULTS = {field: True for field in PERMISSION_FIELDS.values()}


def connect():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with connect() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL
            )
        """)
        con.execute("""
            CREATE TABLE IF NOT EXISTS group_settings (
                chat_id INTEGER PRIMARY KEY,
                paused INTEGER NOT NULL DEFAULT 0,
                can_send_messages INTEGER NOT NULL DEFAULT 1,
                can_send_photos INTEGER NOT NULL DEFAULT 1,
                can_send_videos INTEGER NOT NULL DEFAULT 1,
                can_send_documents INTEGER NOT NULL DEFAULT 1,
                can_send_audios INTEGER NOT NULL DEFAULT 1,
                can_send_voice_notes INTEGER NOT NULL DEFAULT 1,
                can_send_video_notes INTEGER NOT NULL DEFAULT 1,
                can_send_other_messages INTEGER NOT NULL DEFAULT 1,
                can_send_polls INTEGER NOT NULL DEFAULT 1,
                can_add_web_page_previews INTEGER NOT NULL DEFAULT 1
            )
        """)


def ensure_group(chat_id):
    with connect() as con:
        con.execute(
            "INSERT OR IGNORE INTO group_settings(chat_id) VALUES (?)",
            (chat_id,),
        )


def get_group_settings(chat_id):
    ensure_group(chat_id)
    with connect() as con:
        return con.execute(
            "SELECT * FROM group_settings WHERE chat_id=?", (chat_id,)
        ).fetchone()


def set_group_value(chat_id, column, value):
    if column not in DEFAULTS and column != "paused":
        raise ValueError("Invalid setting")
    ensure_group(chat_id)
    with connect() as con:
        con.execute(
            f"UPDATE group_settings SET {column}=? WHERE chat_id=?",
            (int(value), chat_id),
        )


def get_schedules(chat_id):
    with connect() as con:
        return con.execute(
            "SELECT id, start_time, end_time FROM schedules "
            "WHERE chat_id=? ORDER BY start_time, id",
            (chat_id,),
        ).fetchall()


def parse_time(value):
    """Accept 24-hour HH:MM or 12-hour HH:MMAM / HH:MM AM format."""
    raw = value.strip().upper().replace(" ", "")
    for fmt in ("%H:%M", "%I:%M%p"):
        try:
            parsed = datetime.strptime(raw, fmt)
            return parsed.strftime("%H:%M")
        except ValueError:
            pass
    raise ValueError(
        "Time format galat hai. Example: 06:45AM, 06:45 PM ya 18:45."
    )


def display_time(value):
    """Convert stored 24-hour HH:MM into readable 12-hour AM/PM."""
    return datetime.strptime(value, "%H:%M").strftime("%I:%M %p")


def minute(value):
    h, m = map(int, value.split(":"))
    return h * 60 + m


def covered_minutes(start, end):
    a, b = minute(start), minute(end)
    if a == b:
        raise ValueError("Start aur end time same nahi ho sakte.")
    out, cur = set(), a
    while cur != b:
        out.add(cur)
        cur = (cur + 1) % 1440
    return out


def is_open_now(rows):
    if not rows:
        return None
    now = datetime.now(TIMEZONE)
    current = now.hour * 60 + now.minute
    for row in rows:
        start, end = minute(row["start_time"]), minute(row["end_time"])
        if start < end and start <= current < end:
            return True
        if start > end and (current >= start or current < end):
            return True
    return False


async def admin_only(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat, user = update.effective_chat, update.effective_user
    if not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "Is command ko group mein use karein."
        )
        return False
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        if member.status not in (
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.OWNER,
        ):
            await update.effective_message.reply_text(
                "Sirf group admins ye command use kar sakte hain."
            )
            return False
        return True
    except Exception:
        log.exception("Admin check failed")
        await update.effective_message.reply_text("Admin verify nahi ho paya.")
        return False


async def check_bot_admin(chat_id, context):
    member = await context.bot.get_chat_member(chat_id, context.bot.id)
    if member.status not in (
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.OWNER,
    ):
        raise RuntimeError("Bot ko group admin banayein.")
    if (
        member.status == ChatMemberStatus.ADMINISTRATOR
        and not member.can_restrict_members
    ):
        raise RuntimeError("Bot ko Restrict Members permission dein.")


def permission_object(settings, locked=False):
    values = {}
    for field in DEFAULTS:
        values[field] = False if locked else bool(settings[field])
    return ChatPermissions(**values)


async def apply_group_state(chat_id, opened, context):
    settings = get_group_settings(chat_id)
    await check_bot_admin(chat_id, context)
    await context.bot.set_chat_permissions(
        chat_id=chat_id,
        permissions=permission_object(settings, locked=not opened),
        use_independent_chat_permissions=True,
    )


async def sync_one(chat_id, context, force=False):
    settings = get_group_settings(chat_id)
    if settings["paused"]:
        return
    state = is_open_now(get_schedules(chat_id))
    if state is None:
        return
    previous = last_state.get(chat_id)
    if force or previous != state:
        await apply_group_state(chat_id, state, context)
        last_state[chat_id] = state
        log.info(
            "Group %s => %s",
            chat_id,
            "OPEN" if state else "LOCKED",
        )


last_state = {}


async def scheduler(context: ContextTypes.DEFAULT_TYPE):
    with connect() as con:
        chats = con.execute(
            "SELECT chat_id FROM group_settings"
        ).fetchall()
    for row in chats:
        chat_id = row["chat_id"]
        try:
            await sync_one(chat_id, context)
        except Exception:
            log.exception("Could not update group %s", chat_id)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "🤖 Group Auto Lock Bot\n\n"
        "Schedule:\n/addtime 05:00AM 08:00AM\n/deltime 1\n"
        "/schedule\n/status\n/lock /unlock /pause /resume\n\n"
        "Permissions:\n/settings\n/set text on|off\n/set media on|off\n"
        "/set photos off\n/set stickers off\n/set polls off\n\n"
        f"Timezone: {TIMEZONE}"
    )


async def addtime(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    if len(context.args) != 2:
        await update.effective_message.reply_text(
            "Use: /addtime 06:45AM 08:30AM\n"
            "Ya: /addtime 06:45 PM 10:00 PM\n"
            "24-hour format bhi supported hai: /addtime 18:45 22:00"
        )
        return
    try:
        start_time = parse_time(context.args[0])
        end_time = parse_time(context.args[1])
        new_set = covered_minutes(start_time, end_time)
        for old in get_schedules(chat_id):
            if new_set & covered_minutes(
                old["start_time"], old["end_time"]
            ):
                await update.effective_message.reply_text(
                    f"Ye time schedule #{old['id']} se overlap karta hai."
                )
                return
        with connect() as con:
            cur = con.execute(
                "INSERT INTO schedules(chat_id,start_time,end_time) "
                "VALUES(?,?,?)",
                (chat_id, start_time, end_time),
            )
            sid = cur.lastrowid

        await update.effective_message.reply_text(
            f"╭━━━「 ✅ SCHEDULE ADDED 」━━━╮\n\n"
            f"📌 Schedule #{sid}\n"
            f"⏰ {display_time(start_time)} – {display_time(end_time)}\n\n"
            f"🟢 Group will stay OPEN during this time.\n"
            f"🔒 बाकी समय Group अपने आप LOCK हो जाएगा।\n\n"
            f"╰━━━━━━━━━━━━━━━━━━━━╯"
        )
        await sync_one(chat_id, context, force=True)
    except ValueError as exc:
        await update.effective_message.reply_text(f"❌ {exc}")
    except Exception as exc:
        log.exception("addtime failed")
        await update.effective_message.reply_text(f"❌ {exc}")


async def deltime(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.effective_message.reply_text("Use: /deltime 1")
        return
    chat_id, sid = update.effective_chat.id, int(context.args[0])
    with connect() as con:
        cur = con.execute(
            "DELETE FROM schedules WHERE id=? AND chat_id=?",
            (sid, chat_id),
        )
    if not cur.rowcount:
        await update.effective_message.reply_text("Schedule ID nahi mila.")
        return
    last_state.pop(chat_id, None)
    await update.effective_message.reply_text(f"🗑 Schedule #{sid} deleted.")
    await sync_one(chat_id, context, force=True)


async def schedule_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    rows = get_schedules(update.effective_chat.id)
    if not rows:
        await update.effective_message.reply_text(
            "Koi schedule nahi. Example: /addtime 05:00AM 08:00AM"
        )
        return
    lines = ["📅 Is group ka daily schedule:"]
    lines += [
        f"#{r['id']}  {display_time(r['start_time'])} – "
        f"{display_time(r['end_time'])} (OPEN)"
        for r in rows
    ]
    lines.append(f"Timezone: {TIMEZONE}")
    await update.effective_message.reply_text("\n".join(lines))


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    settings, rows = get_group_settings(chat_id), get_schedules(chat_id)
    state = is_open_now(rows)
    if settings["paused"]:
        label = "⏸ AUTO SCHEDULE PAUSED"
    elif state is None:
        label = "⚪ NO SCHEDULE"
    else:
        label = "🟢 OPEN" if state else "🔒 LOCKED"
    await update.effective_message.reply_text(
        f"Status: {label}\nSchedules: {len(rows)}\n"
        f"Time: {datetime.now(TIMEZONE).strftime('%H:%M:%S')} ({TIMEZONE})"
    )


async def settings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    s = get_group_settings(update.effective_chat.id)
    names = [
        ("Text", "can_send_messages"),
        ("Photos", "can_send_photos"),
        ("Videos", "can_send_videos"),
        ("Documents", "can_send_documents"),
        ("Audio/music", "can_send_audios"),
        ("Voice", "can_send_voice_notes"),
        ("Video notes", "can_send_video_notes"),
        ("Stickers/GIFs/inline bots", "can_send_other_messages"),
        ("Polls", "can_send_polls"),
        ("Link previews", "can_add_web_page_previews"),
    ]
    lines = ["⚙️ Is group ki permission settings:"]
    for label, key in names:
        lines.append(
            f"{'🟢 ON' if s[key] else '🔴 OFF'} — {label}"
        )
    lines.append("\nChange: /set photos off")
    lines.append("All media: /set media off")
    lines.append("Stickers/GIFs: /set stickers off")
    await update.effective_message.reply_text("\n".join(lines))


async def set_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    if len(context.args) != 2:
        await update.effective_message.reply_text(
            "Use: /set photos off\n"
            "Options: text, photos, videos, documents, audio, voice, "
            "videonotes, stickers, polls, linkpreview, media\n"
            "Value: on/off"
        )
        return
    key, raw = context.args[0].lower(), context.args[1].lower()
    if raw not in ("on", "off"):
        await update.effective_message.reply_text(
            "Value sirf on ya off ho sakti hai."
        )
        return
    value = raw == "on"
    chat_id = update.effective_chat.id

    if key == "media":
        columns = [
            "can_send_photos",
            "can_send_videos",
            "can_send_documents",
            "can_send_audios",
            "can_send_voice_notes",
            "can_send_video_notes",
        ]
    elif key in ("sticker", "stickers", "gif", "gifs"):
        columns = ["can_send_other_messages"]
        key = "stickers"
    elif key in ("link", "links", "linkpreview"):
        columns = ["can_add_web_page_previews"]
        key = "linkpreview"
    elif key in ("videonote", "videonotes"):
        columns = ["can_send_video_notes"]
        key = "videonotes"
    elif key in (
        "text", "photos", "videos", "documents", "audio", "voice", "polls"
    ):
        columns = [PERMISSION_FIELDS[key]]
    else:
        await update.effective_message.reply_text(
            "Unknown setting. /settings dekhein."
        )
        return

    for column in columns:
        set_group_value(chat_id, column, value)

    try:
        settings = get_group_settings(chat_id)
        current = is_open_now(get_schedules(chat_id))
        if current is True and not settings["paused"]:
            await apply_group_state(chat_id, True, context)
            last_state[chat_id] = True
        await update.effective_message.reply_text(
            f"✅ {key} {raw.upper()} set kar diya — sirf is group ke liye."
        )
    except Exception as exc:
        await update.effective_message.reply_text(
            f"Setting save ho gayi, apply error: {exc}"
        )


async def lock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    try:
        await apply_group_state(chat_id, False, context)
        last_state[chat_id] = False
        await update.effective_message.reply_text(
            "🔒 Group locked. Members message nahi kar sakenge."
        )
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ {exc}")


async def unlock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    try:
        await apply_group_state(chat_id, True, context)
        last_state[chat_id] = True
        await update.effective_message.reply_text(
            "🔓 Group opened. Is group ki saved permissions apply ho gayi."
        )
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ {exc}")


async def pause_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    set_group_value(update.effective_chat.id, "paused", True)
    await update.effective_message.reply_text(
        "⏸ Is group ka auto schedule pause hua. Current permissions same rahengi."
    )


async def resume_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await admin_only(update, context):
        return
    chat_id = update.effective_chat.id
    set_group_value(chat_id, "paused", False)
    try:
        await sync_one(chat_id, context, force=True)
        await update.effective_message.reply_text(
            "▶️ Is group ka schedule resume hua."
        )
    except Exception as exc:
        await update.effective_message.reply_text(f"❌ {exc}")


async def post_init(app):
    init_db()
    app.job_queue.run_repeating(
        scheduler,
        interval=CHECK_EVERY_SECONDS,
        first=2,
        name="scheduler",
    )
    log.info("Started in timezone %s", TIMEZONE)


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable missing.")
    app = ApplicationBuilder().token(TOKEN).post_init(post_init).build()
    handlers = {
        "start": start,
        "help": start,
        "addtime": addtime,
        "deltime": deltime,
        "schedule": schedule_cmd,
        "status": status_cmd,
        "settings": settings_cmd,
        "set": set_cmd,
        "lock": lock_cmd,
        "unlock": unlock_cmd,
        "pause": pause_cmd,
        "resume": resume_cmd,
    }
    for command, callback in handlers.items():
        app.add_handler(CommandHandler(command, callback))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
