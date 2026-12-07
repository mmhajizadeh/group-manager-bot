import os
import re
import time
import secrets
import threading
import telebot
from telebot.types import ReplyKeyboardMarkup, KeyboardButton
from flask import Flask
from supabase import create_client

BOT_TOKEN = os.environ["LOTTERY_BOT_TOKEN"]
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
ADMIN_IDS = {int(x.strip()) for x in os.environ["ADMIN_IDS"].split(",") if x.strip()}

REGISTRATION_OPEN = False
CLOSED_MESSAGE = "قرعه مرحله اول تمام شد\nمنتظر قرعه کشی های دیگر باشید"

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")
db = create_client(SUPABASE_URL, SUPABASE_KEY)
app = Flask(__name__)

DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

BTN_STATS = "📊 آمار"
BTN_DRAW = "🎲 قرعه‌کشی"
BTN_USERS = "👥 لیست کاربران"
BTN_WINNERS = "🏆 لیست برندگان"
BTN_NOTIFY = "📢 پیام به برندگان"
BTN_BROADCAST = "📣 پیام به همه"
BTN_TOGGLE_REG = "🔒 باز/بسته کردن ثبت‌نام"
ADMIN_BTNS = {BTN_STATS, BTN_DRAW, BTN_USERS, BTN_WINNERS, BTN_NOTIFY, BTN_BROADCAST, BTN_TOGGLE_REG}


def admin_keyboard():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton(BTN_STATS), KeyboardButton(BTN_DRAW))
    kb.row(KeyboardButton(BTN_USERS), KeyboardButton(BTN_WINNERS))
    kb.row(KeyboardButton(BTN_NOTIFY), KeyboardButton(BTN_BROADCAST))
    kb.row(KeyboardButton(BTN_TOGGLE_REG))
    return kb


def normalize_digits(text: str) -> str:
    return re.sub(r"\s+", "", text.translate(DIGIT_MAP))


def is_registered(telegram_id: int) -> bool:
    res = db.table("participants").select("id").eq("telegram_id", telegram_id).execute()
    return len(res.data) > 0


def format_user_line(index: int, u: dict, show_badge: bool = True) -> str:
    mention = f'<a href="tg://user?id={u["telegram_id"]}">{u["full_name"]}</a>'
    username = f'@{u["username"]}' if u["username"] else "ندارد"
    badge = " 🏆" if (show_badge and u.get("is_winner")) else ""
    return f'{index}. {mention}{badge} | ش.د: <code>{u["student_id"]}</code> | آیدی: {username} | ID: <code>{u["telegram_id"]}</code>'


def send_chunked_list(chat_id: int, title: str, users: list, show_badge: bool = True):
    chunk_size = 25
    for start in range(0, len(users), chunk_size):
        chunk = users[start:start + chunk_size]
        header = f"<b>{title} ({start + 1} تا {start + len(chunk)} از {len(users)}):</b>\n"
        lines = [header] + [format_user_line(start + i, u, show_badge) for i, u in enumerate(chunk, 1)]
        bot.send_message(chat_id, "\n".join(lines))


def send_bulk_message(chat_id: int, users: list, text: str):
    sent = 0
    failed = []
    for u in users:
        try:
            bot.send_message(u["telegram_id"], text)
            sent += 1
        except Exception:
            username = f'@{u["username"]}' if u.get("username") else "ندارد"
            failed.append(f'- {u["full_name"]} | ش.د: <code>{u["student_id"]}</code> | آیدی: {username} | ID: <code>{u["telegram_id"]}</code>')
        time.sleep(0.05)

    report = f"ارسال پیام تمام شد.\nموفق: <b>{sent}</b>\nناموفق (بلاک شده): <b>{len(failed)}</b>"
    bot.send_message(chat_id, report, reply_markup=admin_keyboard())

    if failed:
        chunk_size = 25
        for start in range(0, len(failed), chunk_size):
            chunk = failed[start:start + chunk_size]
            header = f"<b>افرادی که پیام دریافت نکردند ({start + 1} تا {start + len(chunk)}):</b>\n"
            bot.send_message(chat_id, header + "\n".join(chunk))


@app.route("/")
def health():
    return "OK", 200


@bot.message_handler(commands=["start"])
def handle_start(message):
    if message.from_user.id in ADMIN_IDS:
        status = "باز ✅" if REGISTRATION_OPEN else "بسته ⛔️"
        bot.send_message(message.chat.id, f"به پنل مدیریت قرعه‌کشی خوش آمدید.\nوضعیت ثبت‌نام: <b>{status}</b>", reply_markup=admin_keyboard())
        return

    if not REGISTRATION_OPEN:
        bot.send_message(message.chat.id, CLOSED_MESSAGE)
        return

    if is_registered(message.from_user.id):
        bot.send_message(message.chat.id, "شما قبلاً در قرعه‌کشی ثبت‌نام کرده‌اید.")
        return

    msg = bot.send_message(message.chat.id, "سلام! برای شرکت در قرعه‌کشی، لطفاً <b>نام و نام خانوادگی</b> خود را وارد کنید:")
    bot.register_next_step_handler(msg, process_name)


def process_name(message):
    if not REGISTRATION_OPEN:
        bot.send_message(message.chat.id, CLOSED_MESSAGE)
        return
    if not message.text or message.text.startswith("/"):
        bot.send_message(message.chat.id, "فرآیند لغو شد. برای شروع مجدد /start را بزنید.")
        return
    full_name = message.text.strip()
    msg = bot.send_message(message.chat.id, "حالا <b>شماره دانشجویی</b> خود را وارد کنید:")
    bot.register_next_step_handler(msg, process_student_id, full_name)


def process_student_id(message, full_name):
    if not REGISTRATION_OPEN:
        bot.send_message(message.chat.id, CLOSED_MESSAGE)
        return
    if not message.text or message.text.startswith("/"):
        bot.send_message(message.chat.id, "فرآیند لغو شد. برای شروع مجدد /start را بزنید.")
        return

    student_id = normalize_digits(message.text)
    if not student_id.isdigit():
        msg = bot.send_message(message.chat.id, "شماره دانشجویی فقط باید شامل عدد باشد. لطفاً دوباره وارد کنید:")
        bot.register_next_step_handler(msg, process_student_id, full_name)
        return

    data = {
        "telegram_id": message.from_user.id,
        "username": message.from_user.username,
        "full_name": full_name,
        "student_id": student_id,
    }

    try:
        db.table("participants").insert(data).execute()
        bot.send_message(message.chat.id, f"ثبت‌نام شما با موفقیت انجام شد!\n\nنام: {full_name}\nشماره دانشجویی: <code>{student_id}</code>")
    except Exception:
        bot.send_message(message.chat.id, "خطا در ثبت‌نام! این اکانت تلگرام یا شماره دانشجویی قبلاً ثبت شده است.")


@bot.message_handler(commands=["toggle"])
@bot.message_handler(func=lambda m: m.text == BTN_TOGGLE_REG)
def handle_toggle_reg(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    global REGISTRATION_OPEN
    REGISTRATION_OPEN = not REGISTRATION_OPEN
    status = "باز ✅" if REGISTRATION_OPEN else "بسته ⛔️"
    bot.send_message(message.chat.id, f"وضعیت ثبت‌نام جدید تغییر کرد: <b>{status}</b>", reply_markup=admin_keyboard())


@bot.message_handler(commands=["stats"])
@bot.message_handler(func=lambda m: m.text == BTN_STATS)
def handle_stats(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    all_users = db.table("participants").select("is_winner").execute().data
    total = len(all_users)
    winners = sum(1 for u in all_users if u["is_winner"])
    bot.send_message(message.chat.id, f"کل ثبت‌نامی‌ها: <b>{total}</b>\nبرندگان تا این لحظه: <b>{winners}</b>")


@bot.message_handler(commands=["users"])
@bot.message_handler(func=lambda m: m.text == BTN_USERS)
def handle_users(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    users = db.table("participants").select("*").order("id").execute().data
    if not users:
        bot.send_message(message.chat.id, "هنوز هیچ کاربری ثبت‌نام نکرده است.")
        return
    send_chunked_list(message.chat.id, "لیست کاربران", users, show_badge=True)


@bot.message_handler(commands=["winners"])
@bot.message_handler(func=lambda m: m.text == BTN_WINNERS)
def handle_winners(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    winners = db.table("participants").select("*").eq("is_winner", True).order("id").execute().data
    if not winners:
        bot.send_message(message.chat.id, "هنوز برنده‌ای ثبت نشده است.")
        return
    send_chunked_list(message.chat.id, "لیست برندگان", winners, show_badge=False)


@bot.message_handler(commands=["draw"])
@bot.message_handler(func=lambda m: m.text == BTN_DRAW)
def handle_draw(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    if message.text.startswith("/draw"):
        parts = message.text.split()
        if len(parts) > 1 and normalize_digits(parts[1]).isdigit():
            run_draw(message.chat.id, int(normalize_digits(parts[1])))
            return

    msg = bot.send_message(message.chat.id, "تعداد برندگان برای قرعه‌کشی را به عدد وارد کنید (یا برای لغو /start را بزنید):")
    bot.register_next_step_handler(msg, process_draw_count)


def process_draw_count(message):
    if not message.text or message.text.startswith("/") or message.text in ADMIN_BTNS:
        bot.send_message(message.chat.id, "قرعه‌کشی لغو شد.", reply_markup=admin_keyboard())
        return

    count_str = normalize_digits(message.text)
    if not count_str.isdigit() or int(count_str) < 1:
        msg = bot.send_message(message.chat.id, "لطفاً یک عدد صحیح بزرگ‌تر از صفر وارد کنید:")
        bot.register_next_step_handler(msg, process_draw_count)
        return

    run_draw(message.chat.id, int(count_str))


def run_draw(chat_id: int, count: int):
    pool = db.table("participants").select("*").eq("is_winner", False).execute().data
    if not pool:
        bot.send_message(chat_id, "هیچ شرکت‌کننده‌ای برای قرعه‌کشی باقی نمانده است.", reply_markup=admin_keyboard())
        return

    count = min(count, len(pool))
    winners = secrets.SystemRandom().sample(pool, k=count)

    lines = ["<b>برندگان قرعه‌کشی:</b>\n"]
    for i, w in enumerate(winners, 1):
        db.table("participants").update({"is_winner": True}).eq("telegram_id", w["telegram_id"]).execute()
        lines.append(format_user_line(i, w, show_badge=False))

    bot.send_message(chat_id, "\n".join(lines), reply_markup=admin_keyboard())


@bot.message_handler(commands=["notify"])
@bot.message_handler(func=lambda m: m.text == BTN_NOTIFY)
def handle_notify(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    winners = db.table("participants").select("telegram_id, full_name, student_id, username").eq("is_winner", True).execute().data
    if not winners:
        bot.send_message(message.chat.id, "هنوز برنده‌ای ثبت نشده است.")
        return

    msg = bot.send_message(message.chat.id, f"متن پیامی که می‌خواهید به <b>{len(winners)} برنده</b> ارسال شود را بنویسید (برای لغو /start را بزنید):")
    bot.register_next_step_handler(msg, process_bulk_text, winners)


@bot.message_handler(commands=["broadcast"])
@bot.message_handler(func=lambda m: m.text == BTN_BROADCAST)
def handle_broadcast(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    users = db.table("participants").select("telegram_id, full_name, student_id, username").execute().data
    if not users:
        bot.send_message(message.chat.id, "هنوز هیچ کاربری ثبت‌نام نکرده است.")
        return

    msg = bot.send_message(message.chat.id, f"متن پیامی که می‌خواهید به <b>همه ({len(users)} کاربر)</b> ارسال شود را بنویسید (برای لغو /start را بزنید):")
    bot.register_next_step_handler(msg, process_bulk_text, users)


def process_bulk_text(message, targets: list):
    if not message.text or message.text.startswith("/") or message.text in ADMIN_BTNS:
        bot.send_message(message.chat.id, "ارسال پیام لغو شد.", reply_markup=admin_keyboard())
        return

    bot.send_message(message.chat.id, "در حال ارسال پیام‌ها، لطفاً صبر کنید...")
    send_bulk_message(message.chat.id, targets, message.text)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    threading.Thread(target=lambda: app.run(host="0.0.0.0", port=port), daemon=True).start()

    bot.remove_webhook()
    while True:
        try:
            bot.infinity_polling(skip_pending=True, timeout=20, long_polling_timeout=20)
        except Exception as e:
            print(f"Polling error: {e}")
            time.sleep(5)
