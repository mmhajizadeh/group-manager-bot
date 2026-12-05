import os
import re
import secrets
import threading
import telebot
from flask import Flask
from supabase import create_client

BOT_TOKEN = os.environ["LOTTERY_BOT_TOKEN"]
SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ["SUPABASE_KEY"]
ADMIN_IDS = {int(x.strip()) for x in os.environ["ADMIN_IDS"].split(",") if x.strip()}

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")
db = create_client(SUPABASE_URL, SUPABASE_KEY)
app = Flask(__name__)

DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_student_id(text: str) -> str:
    return re.sub(r"\s+", "", text.translate(DIGIT_MAP))


def is_registered(telegram_id: int) -> bool:
    res = db.table("participants").select("id").eq("telegram_id", telegram_id).execute()
    return len(res.data) > 0


@app.route("/")
def health():
    return "OK", 200


@bot.message_handler(commands=["start"])
def handle_start(message):
    if is_registered(message.from_user.id):
        bot.send_message(message.chat.id, "شما قبلاً در قرعه‌کشی ثبت‌نام کرده‌اید.")
        return
    msg = bot.send_message(message.chat.id, "سلام! برای شرکت در قرعه‌کشی، لطفاً <b>نام و نام خانوادگی</b> خود را وارد کنید:")
    bot.register_next_step_handler(msg, process_name)


def process_name(message):
    if not message.text or message.text.startswith("/"):
        bot.send_message(message.chat.id, "فرآیند لغو شد. برای شروع مجدد /start را بزنید.")
        return
    full_name = message.text.strip()
    msg = bot.send_message(message.chat.id, "حالا <b>شماره دانشجویی</b> خود را وارد کنید:")
    bot.register_next_step_handler(msg, process_student_id, full_name)


def process_student_id(message, full_name):
    if not message.text or message.text.startswith("/"):
        bot.send_message(message.chat.id, "فرآیند لغو شد. برای شروع مجدد /start را بزنید.")
        return

    student_id = normalize_student_id(message.text)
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


@bot.message_handler(commands=["stats"])
def handle_stats(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    all_users = db.table("participants").select("is_winner").execute().data
    total = len(all_users)
    winners = sum(1 for u in all_users if u["is_winner"])
    bot.send_message(message.chat.id, f"کل ثبت‌نامی‌ها: <b>{total}</b>\nبرندگان تا این لحظه: <b>{winners}</b>")


@bot.message_handler(commands=["draw"])
def handle_draw(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    parts = message.text.split()
    count = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1

    pool = db.table("participants").select("*").eq("is_winner", False).execute().data
    if not pool:
        bot.send_message(message.chat.id, "هیچ شرکت‌کننده‌ای برای قرعه‌کشی باقی نمانده است.")
        return

    count = min(count, len(pool))
    winners = secrets.SystemRandom().sample(pool, k=count)

    lines = ["<b>برندگان قرعه‌کشی:</b>\n"]
    for i, w in enumerate(winners, 1):
        db.table("participants").update({"is_winner": True}).eq("telegram_id", w["telegram_id"]).execute()
        mention = f'<a href="tg://user?id={w["telegram_id"]}">{w["full_name"]}</a>'
        username = f'@{w["username"]}' if w["username"] else "ندارد"
        lines.append(f'{i}. {mention} | ش.د: <code>{w["student_id"]}</code> | آیدی: {username}')

    bot.send_message(message.chat.id, "\n".join(lines))


@bot.message_handler(commands=["notify"])
def handle_notify(message):
    if message.from_user.id not in ADMIN_IDS:
        return
    text = message.text.replace("/notify", "", 1).strip()
    if not text:
        bot.send_message(message.chat.id, "متن پیام را بعد از دستور بنویسید.\nمثال:\n<code>/notify تبریک! شما برنده شدید. لطفاً به غرفه مراجعه کنید.</code>")
        return

    winners = db.table("participants").select("telegram_id, full_name").eq("is_winner", True).execute().data
    if not winners:
        bot.send_message(message.chat.id, "هنوز برنده‌ای ثبت نشده است.")
        return

    sent, failed = 0, 0
    for w in winners:
        try:
            bot.send_message(w["telegram_id"], text)
            sent += 1
        except Exception:
            failed += 1

    bot.send_message(message.chat.id, f"ارسال پیام به برندگان تمام شد.\nموفق: <b>{sent}</b>\nناموفق (بلاک شده): <b>{failed}</b>")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    threading.Thread(target=lambda: app.run(host="0.0.0.0", port=port), daemon=True).start()
    bot.infinity_polling(skip_pending=True)
