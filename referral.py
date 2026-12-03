"""
referral.py — referal tizimi, balans va pul yechish (SQLite).

Bu fayl game_bot.py tomonidan import qilinadi. Alohida ishga tushirilmaydi.
"""
import os
import sqlite3
from datetime import date
from html import escape

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from dotenv import load_dotenv

load_dotenv()  # .env faylidagi sozlamalarni o'qiydi

# ----------------------------- SOZLAMALAR -----------------------------
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0") or 0)
REF_BONUS = int(os.getenv("REF_BONUS", "10000"))        # do'st o'ynagach beriladigan bonus (so'm)
MIN_WITHDRAW = int(os.getenv("MIN_WITHDRAW", "30000"))  # minimal yechish summasi (so'm)
WIN_BONUS = int(os.getenv("WIN_BONUS", "5000"))          # har bir yutuq uchun mukofot (so'm), 0 = o'chirilgan
DAILY_WIN_LIMIT = int(os.getenv("DAILY_WIN_LIMIT", "20"))  # bir kunda mukofot beriladigan yutuqlar soni, 0 = cheksiz
CHANNEL = os.getenv("CHANNEL", "")                       # kanal, masalan @mening_kanalim (bo'sh = kanal missiyasi o'chiq)
CHANNEL_COINS = int(os.getenv("CHANNEL_COINS", "5"))    # kanalga a'zo bo'lgani uchun coin (bir marta)
REF_COINS = int(os.getenv("REF_COINS", "10"))            # do'st o'yin boshlaganda taklif qilganga coin
START_COINS = int(os.getenv("START_COINS", "10"))        # yangi foydalanuvchiga boshlang'ich coin
DB_PATH = os.getenv("DB_PATH", "bot.db")

# ----------------------------- BAZA -----------------------------------
db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row


def init_db() -> None:
    with db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id        INTEGER PRIMARY KEY,
                username       TEXT,
                full_name      TEXT,
                balance        INTEGER NOT NULL DEFAULT 0,
                referrer_id    INTEGER,
                first_game_done INTEGER NOT NULL DEFAULT 0,
                created_at     TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS withdrawals (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                amount     INTEGER NOT NULL,
                card_last4 TEXT,
                status     TEXT NOT NULL DEFAULT 'pending',  -- pending / paid / rejected
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS wins (
                user_id INTEGER NOT NULL,
                day     TEXT NOT NULL,
                count   INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, day)
            );
            """
        )
    # eski bazaga yangi ustunlar qo'shish (bor bo'lsa tegmaydi)
    cols = [r["name"] for r in db.execute("PRAGMA table_info(users)")]
    with db:
        if "coins" not in cols:
            db.execute("ALTER TABLE users ADD COLUMN coins INTEGER NOT NULL DEFAULT 0")
        if "channel_claimed" not in cols:
            db.execute("ALTER TABLE users ADD COLUMN channel_claimed INTEGER NOT NULL DEFAULT 0")


def fmt(n: int) -> str:
    """12000 -> '12 000'"""
    return f"{n:,}".replace(",", " ")


def register_user(user_id: int, username: str | None, full_name: str, referrer_id: int | None = None) -> bool:
    """Yangi foydalanuvchini yozadi. Yangi bo'lsa True qaytaradi.
    Taklif qiluvchi faqat birinchi ro'yxatdan o'tishda belgilanadi."""
    with db:
        if db.execute("SELECT 1 FROM users WHERE user_id=?", (user_id,)).fetchone():
            return False
        # o'zini o'zi taklif qila olmaydi, taklif qiluvchi bazada bo'lishi shart
        if referrer_id == user_id or not db.execute(
            "SELECT 1 FROM users WHERE user_id=?", (referrer_id,)
        ).fetchone():
            referrer_id = None
        db.execute(
            "INSERT INTO users (user_id, username, full_name, referrer_id, coins) VALUES (?,?,?,?,?)",
            (user_id, username, full_name, referrer_id, START_COINS),
        )
    return True


def ensure_user(user) -> None:
    """Foydalanuvchi bazada bo'lmasa qo'shib qo'yadi (aiogram User obyekti)."""
    register_user(user.id, user.username, user.full_name)


def mark_first_game(user_id: int) -> int | None:
    """Birinchi o'yin boshlanganda chaqiriladi. Bonus faqat BIR MARTA beriladi.
    Bonus olgan taklif qiluvchining ID sini qaytaradi (bo'lmasa None)."""
    with db:
        cur = db.execute(
            "UPDATE users SET first_game_done=1 WHERE user_id=? AND first_game_done=0",
            (user_id,),
        )
        if cur.rowcount == 0:
            return None
        row = db.execute("SELECT referrer_id FROM users WHERE user_id=?", (user_id,)).fetchone()
        referrer = row["referrer_id"] if row else None
        if referrer is None:
            return None
        db.execute(
            "UPDATE users SET balance=balance+?, coins=coins+? WHERE user_id=?",
            (REF_BONUS, REF_COINS, referrer),
        )
        return referrer


async def on_first_game(bot, user_id: int) -> None:
    """O'yin boshlanganda chaqiriladi: kerak bo'lsa taklif qiluvchiga bonus beradi va xabar yuboradi."""
    referrer = mark_first_game(user_id)
    if referrer:
        try:
            await bot.send_message(
                referrer,
                f"🎉 Do'stingiz birinchi o'yinini boshladi!\n"
                f"Hisobingizga <b>+{fmt(REF_BONUS)}</b> so'm va <b>+{REF_COINS}</b> coin qo'shildi.",
            )
        except Exception:
            pass  # taklif qiluvchi botni bloklagan bo'lishi mumkin


def spend_coin(user_id: int) -> bool:
    """1 coin yechadi. Coin yetarli bo'lmasa False."""
    with db:
        cur = db.execute("UPDATE users SET coins=coins-1 WHERE user_id=? AND coins>=1", (user_id,))
        return cur.rowcount == 1


def claim_channel_coins(user_id: int) -> bool:
    """Kanal uchun coin (bir marta). Berilgan bo'lsa True."""
    with db:
        cur = db.execute(
            "UPDATE users SET channel_claimed=1, coins=coins+? WHERE user_id=? AND channel_claimed=0",
            (CHANNEL_COINS, user_id),
        )
        return cur.rowcount == 1


def award_win(user_id: int):
    """O'yinda yutgan foydalanuvchiga mukofot beradi.
    None  -> mukofot o'chirilgan (WIN_BONUS=0)
    0     -> bugungi limit tugagan
    summa -> balansga qo'shilgan summa"""
    if WIN_BONUS <= 0:
        return None
    today = date.today().isoformat()
    with db:
        row = db.execute("SELECT count FROM wins WHERE user_id=? AND day=?", (user_id, today)).fetchone()
        count = row["count"] if row else 0
        if DAILY_WIN_LIMIT and count >= DAILY_WIN_LIMIT:
            return 0
        db.execute(
            "INSERT INTO wins (user_id, day, count) VALUES (?,?,1) "
            "ON CONFLICT(user_id, day) DO UPDATE SET count=count+1",
            (user_id, today),
        )
        db.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (WIN_BONUS, user_id))
    return WIN_BONUS


def get_stats(user_id: int) -> dict:
    row = db.execute("SELECT balance, coins FROM users WHERE user_id=?", (user_id,)).fetchone()
    balance = row["balance"] if row else 0
    coins = row["coins"] if row else 0
    inv = db.execute(
        "SELECT COUNT(*) AS total, COALESCE(SUM(first_game_done),0) AS active "
        "FROM users WHERE referrer_id=?",
        (user_id,),
    ).fetchone()
    return {"balance": balance, "coins": coins, "total": inv["total"], "active": inv["active"]}


def create_withdrawal(user_id: int, card_last4: str):
    """Butun balansni yechish so'rovini yaratadi va balansni 0 qiladi.
    (so'rov_id, summa) qaytaradi; summa yetarli bo'lmasa None."""
    with db:
        row = db.execute("SELECT balance FROM users WHERE user_id=?", (user_id,)).fetchone()
        if not row or row["balance"] < MIN_WITHDRAW:
            return None
        amount = row["balance"]
        db.execute("UPDATE users SET balance=0 WHERE user_id=?", (user_id,))
        cur = db.execute(
            "INSERT INTO withdrawals (user_id, amount, card_last4) VALUES (?,?,?)",
            (user_id, amount, card_last4),
        )
        return cur.lastrowid, amount


def set_withdrawal_status(wd_id: int, status: str):
    """Faqat 'pending' so'rovni o'zgartiradi. 'rejected' bo'lsa pul balansga qaytadi.
    So'rov qatorini qaytaradi, allaqachon ko'rib chiqilgan bo'lsa None."""
    with db:
        cur = db.execute(
            "UPDATE withdrawals SET status=? WHERE id=? AND status='pending'", (status, wd_id)
        )
        if cur.rowcount == 0:
            return None
        wd = db.execute("SELECT * FROM withdrawals WHERE id=?", (wd_id,)).fetchone()
        if status == "rejected":
            db.execute(
                "UPDATE users SET balance=balance+? WHERE user_id=?", (wd["amount"], wd["user_id"])
            )
        return wd


# ----------------------------- YORDAMCHI ------------------------------
async def safe_edit(message: Message, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    """Xabarni tahrirlaydi; matn o'zgarmagan bo'lsa chiqadigan xatoni e'tiborsiz qoldiradi."""
    try:
        await message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise


# ----------------------------- HANDLERLAR -----------------------------
router = Router()


class Withdraw(StatesGroup):
    card = State()


@router.callback_query(F.data == "menu:account")
async def show_account(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    ensure_user(cb.from_user)
    st = get_stats(cb.from_user.id)
    me = await cb.bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{cb.from_user.id}"
    text = (
        "💰 <b>Hisobim / Referal</b>\n\n"
        f"Balans: <b>{fmt(st['balance'])}</b> so'm\n"
        f"Coin: <b>{st['coins']}</b> (har bir o'yin 1 coin)\n"
        f"Takliflar soni: <b>{st['total']}</b> (o'yin boshlaganlar: <b>{st['active']}</b>)\n\n"
        f"Do'stingiz birinchi o'yinini boshlaganda sizga <b>{fmt(REF_BONUS)}</b> so'm beriladi.\n"
        f"Minimal yechish summasi: <b>{fmt(MIN_WITHDRAW)}</b> so'm\n\n"
        f"🔗 Sizning havolangiz:\n<code>{link}</code>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🎯 Missiyalar (coin olish)", callback_data="menu:missions")],
            [InlineKeyboardButton(text="💸 Pul yechish", callback_data="wd:start")],
            [InlineKeyboardButton(text="🏠 Menyu", callback_data="menu:main")],
        ]
    )
    await safe_edit(cb.message, text, kb)
    await cb.answer()


@router.callback_query(F.data == "wd:start")
async def wd_start(cb: CallbackQuery, state: FSMContext):
    ensure_user(cb.from_user)
    balance = get_stats(cb.from_user.id)["balance"]
    if balance < MIN_WITHDRAW:
        await cb.answer(
            f"Minimal summa: {fmt(MIN_WITHDRAW)} so'm. Sizda: {fmt(balance)} so'm.",
            show_alert=True,
        )
        return
    await state.set_state(Withdraw.card)
    await cb.message.answer(
        f"💳 Balansingiz: <b>{fmt(balance)}</b> so'm.\n"
        "Pul tushishi kerak bo'lgan <b>16 raqamli karta raqamini</b> yuboring.\n"
        "Bekor qilish: /cancel"
    )
    await cb.answer()


@router.message(Command("cancel"), StateFilter("*"))
async def cancel(msg: Message, state: FSMContext):
    await state.clear()
    await msg.answer("Bekor qilindi. Menyu uchun /menu")


@router.message(Withdraw.card, F.text)
async def wd_card(msg: Message, state: FSMContext):
    card = "".join(msg.text.split())  # bo'shliqlarni olib tashlaydi
    if not (card.isascii() and card.isdigit() and len(card) == 16):
        await msg.answer("❌ Karta raqami aniq 16 ta raqamdan iborat bo'lishi kerak. Qayta yuboring yoki /cancel.")
        return

    result = create_withdrawal(msg.from_user.id, card[-4:])  # bazaga faqat oxirgi 4 raqam yoziladi
    await state.clear()
    if result is None:
        await msg.answer("❌ Balans yetarli emas.")
        return
    wd_id, amount = result

    admin_text = (
        f"💸 <b>Pul yechish so'rovi #{wd_id}</b>\n\n"
        f"👤 {escape(msg.from_user.full_name)} (<code>{msg.from_user.id}</code>)\n"
        f"💰 Summa: <b>{fmt(amount)}</b> so'm\n"
        f"💳 Karta: <code>{card}</code>"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ To'landi", callback_data=f"wd:paid:{wd_id}"),
                InlineKeyboardButton(text="❌ Rad etish", callback_data=f"wd:rej:{wd_id}"),
            ]
        ]
    )
    try:
        await msg.bot.send_message(ADMIN_ID, admin_text, reply_markup=kb)
    except Exception:
        # Admin xabarni olmadi (masalan botga /start bosmagan) — pulni qaytaramiz
        set_withdrawal_status(wd_id, "rejected")
        await msg.answer("⚠️ So'rovni adminga yuborib bo'lmadi. Pul balansingizga qaytarildi, keyinroq urinib ko'ring.")
        return
    await msg.answer(f"✅ So'rovingiz (#{wd_id}) adminga yuborildi. Natija haqida xabar beramiz.")


@router.callback_query(F.data.regexp(r"^wd:(paid|rej):\d+$"))
async def wd_admin(cb: CallbackQuery):
    if cb.from_user.id != ADMIN_ID:
        await cb.answer("Sizda ruxsat yo'q.", show_alert=True)
        return
    _, action, wid = cb.data.split(":")
    status = "paid" if action == "paid" else "rejected"
    wd = set_withdrawal_status(int(wid), status)
    if wd is None:
        await cb.answer("Bu so'rov allaqachon ko'rib chiqilgan.", show_alert=True)
        return

    if status == "paid":
        label = "✅ To'landi"
        user_text = f"✅ So'rovingiz #{wd['id']} bo'yicha <b>{fmt(wd['amount'])}</b> so'm kartangizga to'landi."
    else:
        label = "❌ Rad etildi (pul balansga qaytarildi)"
        user_text = (
            f"❌ So'rovingiz #{wd['id']} rad etildi. "
            f"<b>{fmt(wd['amount'])}</b> so'm balansingizga qaytarildi."
        )
    try:
        await cb.message.edit_text(cb.message.html_text + f"\n\n{label}")  # tugmalar olib tashlanadi
    except TelegramBadRequest:
        pass
    try:
        await cb.bot.send_message(wd["user_id"], user_text)
    except Exception:
        pass
    await cb.answer("Bajarildi")


# ----------------------------- MISSIYALAR (coin olish) ----------------
@router.callback_query(F.data == "menu:missions")
async def show_missions(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    ensure_user(cb.from_user)
    st = get_stats(cb.from_user.id)
    me = await cb.bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{cb.from_user.id}"

    lines = [
        "🎯 <b>Missiyalar</b>\n",
        f"Sizda: <b>{st['coins']}</b> coin. Har bir o'yin 1 coin turadi.\n",
    ]
    rows = []
    n = 1
    if CHANNEL:
        lines.append(f"{n}) {escape(CHANNEL)} kanaliga a'zo bo'ling: <b>+{CHANNEL_COINS}</b> coin (bir marta)")
        rows.append([InlineKeyboardButton(text="📢 Kanalga o'tish", url=f"https://t.me/{CHANNEL.lstrip('@')}")])
        rows.append([InlineKeyboardButton(text="✅ Tekshirish", callback_data="mis:channel")])
        n += 1
    lines.append(
        f"{n}) Do'stingizni taklif qiling. Do'st birinchi o'yinini boshlasa: "
        f"<b>+{REF_COINS}</b> coin va <b>+{fmt(REF_BONUS)}</b> so'm\n<code>{link}</code>"
    )
    rows.append([InlineKeyboardButton(text="🏠 Menyu", callback_data="menu:main")])
    await safe_edit(cb.message, "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows))
    await cb.answer()


@router.callback_query(F.data == "mis:channel")
async def check_channel(cb: CallbackQuery):
    if not CHANNEL:
        await cb.answer("Bu missiya o'chirilgan.", show_alert=True)
        return
    try:
        member = await cb.bot.get_chat_member(CHANNEL, cb.from_user.id)
    except Exception:
        await cb.answer("Kanalni tekshirib bo'lmadi. Bot kanalda admin bo'lishi kerak.", show_alert=True)
        return
    if member.status not in ("member", "administrator", "creator"):
        await cb.answer("Avval kanalga a'zo bo'ling, keyin qayta bosing.", show_alert=True)
        return
    ensure_user(cb.from_user)
    if claim_channel_coins(cb.from_user.id):
        await cb.answer(f"✅ +{CHANNEL_COINS} coin qo'shildi!", show_alert=True)
    else:
        await cb.answer("Bu missiya uchun coinni allaqachon olgansiz.", show_alert=True)