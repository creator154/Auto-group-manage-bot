GROUP AUTO LOCK BOT - MULTI GROUP EDITION

Required Heroku Config Var:
BOT_TOKEN=your_botfather_token

Optional:
TIMEZONE=Asia/Kolkata
CHECK_EVERY_SECONDS=15
DATABASE_PATH=bot_data.db

Commands (group admins only):
/addtime 05:00 08:00
/addtime 22:00 05:00
/deltime 1
/schedule
/status
/settings
/set text on
/set media off
/set photos off
/set stickers off
/set polls off
/set linkpreview off
/lock
/unlock
/pause
/resume

Every group has separate schedules and permission settings.
Schedules repeat daily. Overlapping schedule slots are rejected.
Sticker/GIF/inline-bot permission is one Telegram permission group (can_send_other_messages).

Deploy:
1. Upload project files to GitHub.
2. Connect repository to Heroku.
3. Add BOT_TOKEN in Config Vars.
4. Deploy and scale worker to 1.
5. Add bot to each group as admin with Restrict Members permission.

IMPORTANT:
This version stores data in SQLite. Heroku's local filesystem may reset on dyno replacement/redeploy.
For reliable long-term persistence, connect PostgreSQL and migrate storage before production use.
