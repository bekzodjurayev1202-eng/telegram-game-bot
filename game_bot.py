"""
game_bot.py — Telegram o'yin boti (aiogram 3).
Ishga tushirish:  python game_bot.py
"""
import asyncio
import logging
import random

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import referral
from referral import ensure_user, on_first_game, safe_edit

router = Router()

BOT_XATO_EHTIMOLI = 0.25  # Krestik-nolikda bot xato qilish ehtimoli (0.0 = hech qachon yutqazmaydi, 0.2 = osonroq)


# ----------------------------- YORDAMCHI TUGMALAR ---------------------
def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


MENU_BTN = btn("🏠 Menyu", "menu:main")


def main_menu() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.button(text="❌⭕ Krestik-nolik", callback_data="menu:ttt")
    b.button(text="🎲🎯 Zar va dart", callback_data="menu:dd")
    b.button(text="🎯 Missiyalar (coin olish)", callback_data="menu:missions")
    b.button(text="💰 Hisobim / Referal", callback_data="menu:account")
    b.adjust(1)
    return b.as_markup()


def kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


WELCOME = "🎮 <b>O'yin botiga xush kelibsiz!</b>\n\nO'ynash uchun o'yinni tanlang:"


def reward(user_id: int) -> str:
    """Yutuq uchun mukofot beradi va xabarga qo'shiladigan matnni qaytaradi."""
    paid = referral.award_win(user_id)
    if paid is None:
        return ""
    if paid == 0:
        return f"\n\nℹ️ Bugungi mukofotli yutuqlar limiti ({referral.DAILY_WIN_LIMIT} ta) tugadi. Ertaga davom eting!"
    return f"\n\n💰 Hisobingizga <b>+{referral.fmt(paid)}</b> so'm qo'shildi!"


async def take_coin(cb: CallbackQuery) -> bool:
    """O'yin boshlashdan oldin 1 coin yechadi. Coin yo'q bo'lsa False qaytaradi."""
    ensure_user(cb.from_user)
    if referral.spend_coin(cb.from_user.id):
        return True
    await cb.answer("Coin yetarli emas!", show_alert=True)
    await safe_edit(
        cb.message,
        "🪙 <b>Coin tugadi.</b>\n\nHar bir o'yin 1 coin turadi. Coinni missiyalarni bajarib olasiz:",
        kb([btn("🎯 Missiyalar", "menu:missions")], [MENU_BTN]),
    )
    return False


# ----------------------------- /start va MENYU ------------------------
@router.message(CommandStart())
async def start(msg: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    referrer_id = None
    if command.args and command.args.startswith("ref_"):
        part = command.args[4:]
        if part.isdigit():
            referrer_id = int(part)
    referral.register_user(msg.from_user.id, msg.from_user.username, msg.from_user.full_name, referrer_id)
    await msg.answer(WELCOME, reply_markup=main_menu())


@router.message(Command("menu"))
async def menu_cmd(msg: Message, state: FSMContext):
    await state.clear()
    ensure_user(msg.from_user)
    await msg.answer(WELCOME, reply_markup=main_menu())


@router.callback_query(F.data == "menu:main")
async def menu_main(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(cb.message, WELCOME, main_menu())
    await cb.answer()


@router.callback_query(F.data == "noop")
async def noop(cb: CallbackQuery):
    await cb.answer()


# ----------------------------- 3. KRESTIK-NOLIK -----------------------
# Taxta 9 belgili qator: 'X' (siz), 'O' (bot), '-' (bo'sh). Holat tugma ichida saqlanadi.
LINES = [(0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6)]
SYMBOLS = {"X": "❌", "O": "⭕", "-": "▫️"}


def winner(board: str):
    for a, b, c in LINES:
        if board[a] != "-" and board[a] == board[b] == board[c]:
            return board[a]
    return None


def minimax(board: str, turn: str, depth: int) -> int:
    """Bot ('O') uchun baho: yutsa musbat, yutqazsa manfiy. Tezroq yutish yaxshiroq."""
    w = winner(board)
    if w == "O":
        return 10 - depth
    if w == "X":
        return depth - 10
    if "-" not in board:
        return 0
    scores = []
    for i, c in enumerate(board):
        if c == "-":
            nb = board[:i] + turn + board[i + 1:]
            scores.append(minimax(nb, "X" if turn == "O" else "O", depth + 1))
    return max(scores) if turn == "O" else min(scores)


def bot_move(board: str) -> int:
    empty = [i for i, c in enumerate(board) if c == "-"]
    if random.random() < BOT_XATO_EHTIMOLI:
        return random.choice(empty)
    best_score, best_moves = None, []
    for i in empty:
        s = minimax(board[:i] + "O" + board[i + 1:], "X", 1)
        if best_score is None or s > best_score:
            best_score, best_moves = s, [i]
        elif s == best_score:
            best_moves.append(i)
    return random.choice(best_moves)  # yutadigan yoki to'sadigan eng yaxshi yurish


def ttt_kb(board: str, over: bool) -> InlineKeyboardMarkup:
    rows = []
    for r in range(3):
        row = []
        for c in range(3):
            i = r * 3 + c
            data = f"t:{board}:{i}" if board[i] == "-" and not over else "noop"
            row.append(btn(SYMBOLS[board[i]], data))
        rows.append(row)
    if over:
        rows.append([btn("🔄 Yana o'ynash", "menu:ttt"), MENU_BTN])
    else:
        rows.append([MENU_BTN])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data == "menu:ttt")
async def ttt_start(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    if not await take_coin(cb):
        return
    await on_first_game(cb.bot, cb.from_user.id)
    board = "-" * 9
    await safe_edit(
        cb.message,
        "❌⭕ <b>Krestik-nolik</b>\n\n1 coin yechildi. Siz ❌, bot ⭕. Birinchi yurish sizda:",
        ttt_kb(board, False),
    )
    await cb.answer()


@router.callback_query(F.data.regexp(r"^t:[XO-]{9}:\d$"))
async def ttt_move(cb: CallbackQuery):
    _, board, idx = cb.data.split(":")
    i = int(idx)
    if board[i] != "-" or winner(board) or "-" not in board:
        await cb.answer()
        return

    board = board[:i] + "X" + board[i + 1:]
    over, status = True, ""
    if winner(board) == "X":
        status = "🎉 <b>Siz yutdingiz!</b>" + reward(cb.from_user.id)
    elif "-" not in board:
        status = "🤝 <b>Durang!</b>"
    else:
        j = bot_move(board)
        board = board[:j] + "O" + board[j + 1:]
        if winner(board) == "O":
            status = "😎 <b>Bot yutdi!</b>"
        elif "-" not in board:
            status = "🤝 <b>Durang!</b>"
        else:
            over, status = False, "Sizning navbatingiz:"

    await safe_edit(cb.message, f"❌⭕ <b>Krestik-nolik</b>\n\n{status}", ttt_kb(board, over))
    await cb.answer()


# ----------------------------- 4. ZAR VA DART -------------------------
busy_users: set[int] = set()  # ketma-ket bosib yuborishdan himoya


def dd_menu_kb() -> InlineKeyboardMarkup:
    return kb([btn("🎲 Zar tashlash", "dd:dice"), btn("🎯 Dart tashlash", "dd:dart")], [MENU_BTN])


@router.callback_query(F.data == "menu:dd")
async def dd_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    ensure_user(cb.from_user)
    await safe_edit(
        cb.message,
        "🎲🎯 <b>Zar va dart</b>\n\nHar bir tashlash 1 coin turadi. Siz ham, bot ham tashlaydi, ochkosi baland bo'lgan yutadi!",
        dd_menu_kb(),
    )
    await cb.answer()


@router.callback_query(F.data.in_({"dd:dice", "dd:dart"}))
async def dd_play(cb: CallbackQuery):
    uid = cb.from_user.id
    if uid in busy_users:
        await cb.answer("Biroz kuting...")
        return
    busy_users.add(uid)
    try:
        if not await take_coin(cb):
            return
        await on_first_game(cb.bot, uid)
        emoji = "🎲" if cb.data == "dd:dice" else "🎯"
        await cb.answer()
        chat_id = cb.message.chat.id

        await cb.bot.send_message(chat_id, "👤 Sizning otishingiz:")
        mine = await cb.bot.send_dice(chat_id, emoji=emoji)
        await cb.bot.send_message(chat_id, "🤖 Botning otishi:")
        theirs = await cb.bot.send_dice(chat_id, emoji=emoji)

        await asyncio.sleep(4)  # animatsiya tugashini kutamiz

        a, b = mine.dice.value, theirs.dice.value
        if a > b:
            result = "🎉 <b>Siz yutdingiz!</b>" + reward(uid)
        elif a < b:
            result = "😎 <b>Bot yutdi!</b>"
        else:
            result = "🤝 <b>Durang!</b>"
        await cb.bot.send_message(
            chat_id,
            f"{emoji} Siz: <b>{a}</b> | Bot: <b>{b}</b>\n\n{result}",
            reply_markup=kb(
                [btn("🔄 Yana tashlash", cb.data)],
                [btn("⬅️ Boshqa o'yin", "menu:dd"), MENU_BTN],
            ),
        )
    finally:
        busy_users.discard(uid)


# ----------------------------- ISHGA TUSHIRISH ------------------------
async def main():
    logging.basicConfig(level=logging.INFO)
    if not referral.BOT_TOKEN:
        raise SystemExit("❌ BOT_TOKEN topilmadi. .env faylini tekshiring.")
    if not referral.ADMIN_ID:
        raise SystemExit("❌ ADMIN_ID topilmadi. .env faylini tekshiring.")

    referral.init_db()
    bot = Bot(token=referral.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)
    dp.include_router(referral.router)

    await bot.delete_webhook(drop_pending_updates=True)
    print("✅ Bot ishga tushdi. To'xtatish: Ctrl+C")
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Bot to'xtatildi.")