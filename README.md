# PP Ava Random Wheel Bot

Admin-only Telegram giveaway wheel. Imports a prepared CSV/TXT participant list, weights the top 10 by activity, and selects up to three unique winners.

## Railway variables
- `BOT_TOKEN` — Telegram bot token (keep secret; never commit it)
- `ADMIN_ID` — defaults to `1308799278`
- `DB_PATH` — set to `/data/bot.db` when using a Railway Volume mounted at `/data`

## Deploy
1. Create a Railway project from this GitHub repository.
2. Add the variables above.
3. Add a Railway Volume mounted at `/data` so participants and results survive restarts.
4. Deploy as a worker service.

## Import format
CSV header: `username,comments,video_likes,comment_likes,is_follower`

Only include accounts already verified as followers. Ordinary TikTok API access cannot guarantee a complete follower list or per-user video likes. Prepare the file for the intended seven-day period. Missing metric columns are reported and are not treated as measured activity.

Top 10 by the sum of available metrics receive three wheel slots each; other participants receive one. Winners are removed from subsequent spins.
