import asyncio
import csv
import io
import os
import random
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import Message

TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.getenv("ADMIN_ID", "1308799278"))
DB_PATH = os.getenv("DB_PATH", "/data/bot.db")
Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)

bot = Bot(TOKEN)
dp = Dispatcher()
rng = random.SystemRandom()


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with connect() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS participants (
            username TEXT PRIMARY KEY COLLATE NOCASE,
            comments INTEGER NOT NULL DEFAULT 0,
            video_likes INTEGER NOT NULL DEFAULT 0,
            comment_likes INTEGER NOT NULL DEFAULT 0,
            follower_status TEXT NOT NULL DEFAULT 'unknown'
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS draw_state (
            id INTEGER PRIMARY KEY CHECK(id=1),
            active INTEGER NOT NULL DEFAULT 0,
            spins INTEGER NOT NULL DEFAULT 0,
            draw_id INTEGER NOT NULL DEFAULT 0
        )""")
        c.execute("INSERT OR IGNORE INTO draw_state(id,active,spins,draw_id) VALUES(1,0,0,0)")
        c.execute("""CREATE TABLE IF NOT EXISTS winners (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            draw_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            spin_number INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS planned_winners (
            draw_id INTEGER NOT NULL,
            username TEXT NOT NULL,
            spin_number INTEGER NOT NULL,
            PRIMARY KEY(draw_id, spin_number),
            UNIQUE(draw_id, username)
        )""")


def admin_only(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id == ADMIN_ID)


async def deny_non_admin(message: Message) -> bool:
    if not admin_only(message):
        await message.answer("Доступ закрыт.")
        return True
    return False


TOP10_USERNAMES = {
    "nellyaaai",
    "xjhxs",
    "dnmntav",
    "zvyezdunyonok",
    "nunaaxxz",
    "fruttielanas",
    "graabik",
    "dashaa6920",
    "asssvvi_",
    "vozduhanava",
}


def score(row):
    return int(row["comments"]) + int(row["video_likes"]) + int(row["comment_likes"])


def get_participants():
    with connect() as c:
        rows = c.execute("SELECT * FROM participants ORDER BY username COLLATE NOCASE").fetchall()
    # Automatic metrics ranking is informational only. Bonus slots are assigned
    # from the organizer's fixed Top-10 list, never from missing/zero metrics.
    ranked = sorted(rows, key=lambda r: (-score(r), r["username"].lower()))
    participant_names = {r["username"].lower() for r in rows}
    top10 = TOP10_USERNAMES & participant_names
    wheel = []
    for row in rows:
        wheel.extend([row["username"]] * (3 if row["username"].lower() in top10 else 1))
    return rows, ranked, wheel, top10


def top10_command_text(rows):
    by_name = {r["username"].lower(): r for r in rows}
    manual_order = [
        "nellyaaai", "xjhxs", "dnmntav", "zvyezdunyonok", "nunaaxxz",
        "fruttielanas", "graabik", "dashaa6920", "asssvvi_", "vozduhanava"
    ]
    lines = []
    for i, username in enumerate(manual_order, 1):
        row = by_name.get(username)
        if row:
            lines.append(f"{i}. @{row['username']} — 3 слота (ручной ТОП-10)")
        else:
            lines.append(f"{i}. @{username} — НЕ НАЙДЕН В СПИСКЕ УЧАСТНИКОВ")
    return "ТОП-10 по ручному списку организатора (по 3 слота):\n\n" + "\n".join(lines)


@dp.message(Command("start", "help"))
async def start(message: Message):
    if await deny_non_admin(message):
        return
    await message.answer(
        "Админ-панель колеса фортуны\n\n"
        "/scan — инструкция по подготовке TikTok-данных\n"
        "Отправь CSV/TXT — импорт участников\n"
        "/participants — участники и количество слотов\n"
        "/top10 — рейтинг активности\n"
        "/preview — предпросмотр колеса\n"
        "/draw — начать новый розыгрыш\n"
        "/spin — показать следующего победителя\n"
        "/setwinner @username — заранее назначить победителя для показа\n"
        "/results — результаты текущего розыгрыша\n"
        "/history — история всех розыгрышей\n"
        "/reset — запросить полный сброс\n"
        "/confirm_reset — подтвердить полный сброс"
    )


@dp.message(Command("scan"))
async def scan(message: Message):
    if await deny_non_admin(message):
        return
    await message.answer(
        "TikTok: обычный API не гарантирует получение полного списка подписчиков "
        "и персональных лайков каждого пользователя. Поэтому используй CSV/TXT, "
        "подготовленный по данным за последние 7 дней.\n\n"
        "Заголовки CSV: username,comments,video_likes,comment_likes,is_follower\n"
        "comments — комментарии пользователя под твоими видео; "
        "video_likes — лайки, которые пользователь поставил твоим видео; "
        "comment_likes — лайки, полученные его комментариями.\n"
        "Включай только аккаунты, чью подписку ты проверил. "
        "Если метрика недоступна, не подменяй её нулём — просто исключи колонку. "
        "Бот сообщит, какие показатели отсутствуют."
    )


@dp.message(F.document)
async def import_document(message: Message):
    if await deny_non_admin(message):
        return
    doc = message.document
    if not doc.file_name or not doc.file_name.lower().endswith((".csv", ".txt")):
        await message.answer("Поддерживаются файлы .csv и .txt.")
        return
    if doc.file_size and doc.file_size > 2_000_000:
        await message.answer("Максимальный размер файла — 2 МБ.")
        return

    tg_file = await bot.get_file(doc.file_id)
    buffer = io.BytesIO()
    await bot.download_file(tg_file.file_path, destination=buffer)
    raw = buffer.getvalue().decode("utf-8-sig", errors="replace")
    try:
        dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(raw), dialect=dialect)
    if not reader.fieldnames:
        await message.answer("Не найдена строка заголовков CSV.")
        return
    fields = {str(f).strip().lower() for f in reader.fieldnames if f}
    if "username" not in fields:
        await message.answer("Обязательная колонка: username.")
        return

    metric_fields = {"comments", "video_likes", "comment_likes"}
    missing = sorted(metric_fields - fields)
    inserted = skipped = 0

    def to_int(value):
        try:
            return max(0, int(str(value or "0").replace(" ", "")))
        except ValueError:
            return 0

    with connect() as c:
        c.execute("DELETE FROM participants")
        for item in reader:
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in item.items()}
            username = row.get("username", "").strip().lstrip("@")
            if not username:
                skipped += 1
                continue
            follower = row.get("is_follower", "").lower()
            if follower in {"false", "0", "no", "нет"}:
                skipped += 1
                continue
            c.execute(
                """INSERT OR REPLACE INTO participants
                (username,comments,video_likes,comment_likes,follower_status)
                VALUES(?,?,?,?,?)""",
                (username, to_int(row.get("comments")), to_int(row.get("video_likes")),
                 to_int(row.get("comment_likes")),
                 "yes" if follower in {"true", "1", "yes", "да"} else "unknown")
            )
            inserted += 1
        c.execute("UPDATE draw_state SET active=0,spins=0 WHERE id=1")

    note = ("\nНе найдены колонки: " + ", ".join(missing) +
            ". Эти метрики не участвуют в рейтинге.") if missing else ""
    await message.answer(
        f"Импорт завершён. Участников: {inserted}. Пропущено: {skipped}.{note}\n"
        "Импорт заменяет текущий список участников и завершает активный розыгрыш. "
        "История предыдущих результатов сохраняется."
    )


@dp.message(Command("participants"))
async def participants(message: Message):
    if await deny_non_admin(message):
        return
    rows, ranked, wheel, top10 = get_participants()
    if not rows:
        await message.answer("Список пуст. Отправь CSV/TXT-файл.")
        return
    lines = "\n".join(f"{i}. @{r['username']}" for i, r in enumerate(rows, 1))
    await message.answer(
        f"Участников: {len(rows)}\nСлотов в колесе: {len(wheel)}\n\n{lines[:3500]}"
    )


@dp.message(Command("top10"))
async def top10(message: Message):
    if await deny_non_admin(message):
        return
    rows, ranked, wheel, top10_set = get_participants()
    if not rows:
        await message.answer("Участников пока нет.")
        return
    await message.answer(top10_command_text(rows))



@dp.message(Command("preview"))
async def preview(message: Message):
    if await deny_non_admin(message):
        return
    rows, ranked, wheel, top10_set = get_participants()
    if not rows:
        await message.answer("Сначала импортируй участников.")
        return
    await message.answer(
        f"Предпросмотр колеса\nУчастников: {len(rows)}\nСлотов: {len(wheel)}\n"
        "Ручной ТОП-10 организатора получает по 3 слота, остальные — по 1. "
        "Каждый выбранный победитель исключается из следующих прокруток. "
        "Запуск: /draw"
    )


@dp.message(Command("draw"))
async def draw(message: Message):
    if await deny_non_admin(message):
        return
    rows, ranked, wheel, top10_set = get_participants()
    if len(rows) < 3:
        await message.answer("Нужно минимум 3 разных участника для выбора трёх победителей.")
        return
    with connect() as c:
        state = c.execute("SELECT * FROM draw_state WHERE id=1").fetchone()
        draw_id = state["draw_id"] + 1
        c.execute(
            "UPDATE draw_state SET active=1,spins=0,draw_id=? WHERE id=1",
            (draw_id,)
        )
    await message.answer(
        f"Розыгрыш №{draw_id} подготовлен. Участников: {len(rows)}, слотов: {len(wheel)}. "
        "Первая прокрутка готова. Напиши /spin."
    )


@dp.message(Command("spin"))
async def spin(message: Message):
    if await deny_non_admin(message):
        return
    with connect() as c:
        state = c.execute("SELECT * FROM draw_state WHERE id=1").fetchone()
        if not state["active"]:
            await message.answer("Сначала начни розыгрыш командой /draw.")
            return
        if state["spins"] >= 3:
            await message.answer("Все три победителя уже показаны. Смотри /results.")
            return

        spin_number = state["spins"] + 1
        planned = c.execute(
            "SELECT username FROM planned_winners WHERE draw_id=? AND spin_number=?",
            (state["draw_id"], spin_number)
        ).fetchone()

        if planned:
            winner = planned["username"]
            reveal_note = " (назначен организатором заранее)"
        else:
            rows, ranked, wheel, top10_set = get_participants()
            previous = {
                r["username"].lower()
                for r in c.execute(
                    "SELECT username FROM winners WHERE draw_id=?",
                    (state["draw_id"],)
                ).fetchall()
            }
            eligible = []
            for row in rows:
                if row["username"].lower() not in previous:
                    eligible.extend([row["username"]] * (3 if row["username"].lower() in top10_set else 1))
            if not eligible:
                await message.answer("Не осталось участников для выбора.")
                return
            winner = rng.choice(eligible)
            reveal_note = " (случайный выбор)"

        c.execute(
            "INSERT INTO winners(draw_id,username,spin_number,created_at) VALUES(?,?,?,?)",
            (state["draw_id"], winner, spin_number, datetime.now(timezone.utc).isoformat())
        )
        c.execute("UPDATE draw_state SET spins=? WHERE id=1", (spin_number,))

    await message.answer(f"Победитель №{spin_number}: @{winner}{reveal_note}")



@dp.message(Command("setwinner"))
async def setwinner(message: Message):
    if await deny_non_admin(message):
        return

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        await message.answer("Укажи username участника: /setwinner @username")
        return

    username = parts[1].strip().split()[0].lstrip("@")
    if not username:
        await message.answer("Укажи username участника: /setwinner @username")
        return

    with connect() as c:
        state = c.execute("SELECT * FROM draw_state WHERE id=1").fetchone()
        if not state["active"]:
            await message.answer("Сначала начни розыгрыш командой /draw.")
            return
        if state["spins"] >= 3:
            await message.answer("Все три победителя уже показаны. Смотри /results.")
            return

        participant = c.execute(
            "SELECT username FROM participants WHERE username=? COLLATE NOCASE",
            (username,)
        ).fetchone()
        if not participant:
            await message.answer(
                f"Участник @{username} не найден в текущем списке. "
                "Проверь username или сначала импортируй список."
            )
            return

        already_revealed = c.execute(
            "SELECT 1 FROM winners WHERE draw_id=? AND username=? COLLATE NOCASE",
            (state["draw_id"], participant["username"])
        ).fetchone()
        already_planned = c.execute(
            "SELECT spin_number FROM planned_winners WHERE draw_id=? AND username=? COLLATE NOCASE",
            (state["draw_id"], participant["username"])
        ).fetchone()
        if already_revealed or already_planned:
            await message.answer(f"@{participant['username']} уже назначен или показан в этом розыгрыше.")
            return

        next_slot = state["spins"] + 1
        existing = c.execute(
            "SELECT spin_number FROM planned_winners WHERE draw_id=?",
            (state["draw_id"],)
        ).fetchall()
        used_slots = {r["spin_number"] for r in existing}
        while next_slot in used_slots and next_slot <= 3:
            next_slot += 1
        if next_slot > 3:
            await message.answer("Все три места уже назначены. Используй /spin для показа.")
            return

        c.execute(
            "INSERT INTO planned_winners(draw_id,username,spin_number) VALUES(?,?,?)",
            (state["draw_id"], participant["username"], next_slot)
        )

    await message.answer(
        f"Победитель №{next_slot} сохранён для последующего показа: @{participant['username']}. "
        "Когда будешь готов, отправь /spin."
    )



@dp.message(Command("results"))
async def results(message: Message):
    if await deny_non_admin(message):
        return
    with connect() as c:
        state = c.execute("SELECT * FROM draw_state WHERE id=1").fetchone()
        winners = c.execute(
            "SELECT username,spin_number FROM winners WHERE draw_id=? ORDER BY spin_number",
            (state["draw_id"],)
        ).fetchall()
    if not winners:
        await message.answer("В текущем розыгрыше победителей пока нет.")
        return
    lines = "\n".join(f"{r['spin_number']}. @{r['username']}" for r in winners)
    await message.answer(f"Розыгрыш №{state['draw_id']} — {len(winners)}/3:\n{lines}")


@dp.message(Command("history"))
async def history(message: Message):
    if await deny_non_admin(message):
        return
    with connect() as c:
        rows = c.execute(
            "SELECT draw_id,username,spin_number,created_at FROM winners ORDER BY id DESC LIMIT 30"
        ).fetchall()
    if not rows:
        await message.answer("История пока пуста.")
        return
    lines = [
        f"Розыгрыш №{r['draw_id']}, победитель {r['spin_number']}: "
        f"@{r['username']} ({r['created_at'][:10]})"
        for r in rows
    ]
    await message.answer("Последние результаты:\n" + "\n".join(lines))


@dp.message(Command("reset"))
async def reset(message: Message):
    if await deny_non_admin(message):
        return
    await message.answer(
        "Полный сброс удалит участников и историю победителей. "
        "Для подтверждения отправь /confirm_reset."
    )


@dp.message(Command("confirm_reset"))
async def confirm_reset(message: Message):
    if await deny_non_admin(message):
        return
    with connect() as c:
        c.execute("DELETE FROM participants")
        c.execute("DELETE FROM winners")
        c.execute("UPDATE draw_state SET active=0,spins=0,draw_id=0 WHERE id=1")
    await message.answer("Участники и история удалены.")


async def main():
    init_db()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
