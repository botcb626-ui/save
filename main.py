#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Telegram бот для фото-баттлов между двумя участниками.
Полностью переработанная стабильная версия.
"""

import logging
import sqlite3
import re
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import os

from telegram import (
    Update,
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

# ==================== НАСТРОЙКИ (замените на свои) ====================
BOT_TOKEN = os.getenv("TOKEN")
ADMIN_IDS = [5559518385]             # ID админов (целые числа)
BATTLE_CHANNEL = "@Fotobatlwin"      # Например "@phtobtl" или -1001234567890

# Ссылки для кнопок под постом
BOT_LINK = "https://t.me/Fotobatlersbot"              # Ссылка на бота
ADMIN_LINK = "https://t.me/Save1012"          # Ссылка на админа

MAX_PENDING_PER_USER = 3                       # Макс. фото в очереди от одного пользователя

# ==================== Логирование ====================
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ==================== База данных ====================
DB_PATH = "battle_bot.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            first_name TEXT,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0,
            photos_sent INTEGER DEFAULT 0,
            blacklisted INTEGER DEFAULT 0
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS pending (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            photo_file_id TEXT,
            timestamp INTEGER
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS battles (
            battle_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user1_id INTEGER,
            user2_id INTEGER,
            photo1_file_id TEXT,
            photo2_file_id TEXT,
            prize_amount INTEGER,
            status TEXT DEFAULT 'active',
            winner_id INTEGER,
            votes1 INTEGER DEFAULT 0,
            votes2 INTEGER DEFAULT 0,
            channel_post_id INTEGER,
            created_at INTEGER
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS battle_votes (
            battle_id INTEGER,
            user_id INTEGER,
            vote_for INTEGER,
            PRIMARY KEY (battle_id, user_id)
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS mandatory_channels (
            channel_id TEXT PRIMARY KEY
        )
    """)
    conn.commit()
    conn.close()

init_db()

def get_db():
    return sqlite3.connect(DB_PATH)

# ---------- Работа с пользователями ----------
def add_user(user_id: int, username: str, first_name: str):
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            "INSERT OR IGNORE INTO users (user_id, username, first_name) VALUES (?, ?, ?)",
            (user_id, username or "", first_name or "")
        )
        conn.commit()

def update_user_stats(user_id: int, win: bool = False, loss: bool = False, photo_sent: bool = False):
    with get_db() as conn:
        c = conn.cursor()
        if win:
            c.execute("UPDATE users SET wins = wins + 1 WHERE user_id = ?", (user_id,))
        if loss:
            c.execute("UPDATE users SET losses = losses + 1 WHERE user_id = ?", (user_id,))
        if photo_sent:
            c.execute("UPDATE users SET photos_sent = photos_sent + 1 WHERE user_id = ?", (user_id,))
        conn.commit()

def get_user_stats(user_id: int) -> Optional[Dict]:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT wins, losses, photos_sent FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        if row:
            return {"wins": row[0], "losses": row[1], "photos_sent": row[2]}
    return None

def is_blacklisted(user_id: int) -> bool:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT blacklisted FROM users WHERE user_id = ?", (user_id,))
        row = c.fetchone()
        return row is not None and row[0] == 1

def set_blacklist(user_id: int, blacklist: bool):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("UPDATE users SET blacklisted = ? WHERE user_id = ?", (1 if blacklist else 0, user_id))
        conn.commit()

# ---------- Каналы подписки ----------
def add_mandatory_channel(channel: str):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("INSERT OR IGNORE INTO mandatory_channels (channel_id) VALUES (?)", (channel,))
        conn.commit()

def remove_mandatory_channel(channel: str):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("DELETE FROM mandatory_channels WHERE channel_id = ?", (channel,))
        conn.commit()

def get_mandatory_channels() -> List[str]:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT channel_id FROM mandatory_channels")
        return [row[0] for row in c.fetchall()]

# ---------- Очередь фото ----------
def count_pending_for_user(user_id: int) -> int:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM pending WHERE user_id = ?", (user_id,))
        return c.fetchone()[0]

def add_to_pending(user_id: int, photo_file_id: str):
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            "INSERT INTO pending (user_id, photo_file_id, timestamp) VALUES (?, ?, ?)",
            (user_id, photo_file_id, int(datetime.now().timestamp()))
        )
        conn.commit()

def get_pending_list() -> List[Dict]:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id, user_id, photo_file_id, timestamp FROM pending ORDER BY timestamp")
        rows = c.fetchall()
        return [{"id": r[0], "user_id": r[1], "photo_file_id": r[2], "timestamp": r[3]} for r in rows]

def remove_from_pending(pending_id: int):
    with get_db() as conn:
        c = conn.cursor()
        c.execute("DELETE FROM pending WHERE id = ?", (pending_id,))
        conn.commit()

def get_pending_by_id(pending_id: int) -> Optional[Dict]:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT id, user_id, photo_file_id FROM pending WHERE id = ?", (pending_id,))
        row = c.fetchone()
        if row:
            return {"id": row[0], "user_id": row[1], "photo_file_id": row[2]}
    return None

# ---------- Баттлы ----------
def user_has_active_battle(user_id: int) -> bool:
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            "SELECT 1 FROM battles WHERE status = 'active' AND (user1_id = ? OR user2_id = ?) LIMIT 1",
            (user_id, user_id)
        )
        return c.fetchone() is not None

def create_battle(user1_id: int, user2_id: int, photo1: str, photo2: str, prize: int, channel_post_id: int) -> int:
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            """INSERT INTO battles (user1_id, user2_id, photo1_file_id, photo2_file_id, prize_amount, channel_post_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (user1_id, user2_id, photo1, photo2, prize, channel_post_id, int(datetime.now().timestamp()))
        )
        battle_id = c.lastrowid
        conn.commit()
        return battle_id

def get_battle(battle_id: int) -> Optional[Dict]:
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            """SELECT battle_id, user1_id, user2_id, photo1_file_id, photo2_file_id,
                      prize_amount, status, winner_id, votes1, votes2, channel_post_id
               FROM battles WHERE battle_id = ?""",
            (battle_id,)
        )
        row = c.fetchone()
        if row:
            return {
                "battle_id": row[0],
                "user1_id": row[1],
                "user2_id": row[2],
                "photo1_file_id": row[3],
                "photo2_file_id": row[4],
                "prize_amount": row[5],
                "status": row[6],
                "winner_id": row[7],
                "votes1": row[8],
                "votes2": row[9],
                "channel_post_id": row[10],
            }
    return None

def get_active_battles() -> List[Dict]:
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            "SELECT battle_id, user1_id, user2_id, prize_amount, channel_post_id FROM battles WHERE status = 'active'"
        )
        rows = c.fetchall()
        return [
            {"battle_id": r[0], "user1_id": r[1], "user2_id": r[2], "prize_amount": r[3], "channel_post_id": r[4]}
            for r in rows
        ]

def end_battle(battle_id: int, winner_id: Optional[int]):
    with get_db() as conn:
        c = conn.cursor()
        c.execute(
            "UPDATE battles SET status = 'ended', winner_id = ? WHERE battle_id = ?",
            (winner_id, battle_id)
        )
        conn.commit()

def vote_for_photo(battle_id: int, user_id: int, vote_for: int) -> bool:
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT 1 FROM battle_votes WHERE battle_id = ? AND user_id = ?", (battle_id, user_id))
        if c.fetchone():
            return False
        c.execute(
            "INSERT INTO battle_votes (battle_id, user_id, vote_for) VALUES (?, ?, ?)",
            (battle_id, user_id, vote_for)
        )
        c.execute(
            "UPDATE battles SET votes1 = votes1 + ? , votes2 = votes2 + ? WHERE battle_id = ?",
            (1 if vote_for == 1 else 0, 1 if vote_for == 2 else 0, battle_id)
        )
        conn.commit()
        return True

# ==================== Проверка подписок ====================
async def check_subscriptions(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    channels = get_mandatory_channels()
    for ch in channels:
        try:
            member = await context.bot.get_chat_member(chat_id=ch, user_id=user_id)
            if member.status in ("left", "kicked"):
                return False
        except Exception as e:
            logger.error(f"Ошибка проверки подписки на {ch}: {e}")
            return False
    return True

# ==================== Главное меню ====================
async def send_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    is_admin = user_id in ADMIN_IDS

    keyboard = [
        [KeyboardButton("👤 Профиль")],
        [KeyboardButton("🗳 Голосовать"), KeyboardButton("📸 Заявка")],
        [KeyboardButton("🆘 Поддержка")],
    ]
    if is_admin:
        keyboard.append([KeyboardButton("🔧 Админ панель")])

    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    await update.message.reply_text(
        "✨ *Главное меню* ✨\nВыберите действие:",
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

async def send_subscription_required(update: Update, context: ContextTypes.DEFAULT_TYPE):
    channels = get_mandatory_channels()
    text = "❌ *Для использования бота подпишитесь на наши каналы:*\n"
    for ch in channels:
        text += f"👉 {ch}\n"
    text += "\nПосле подписки нажмите кнопку ниже."
    keyboard = [[InlineKeyboardButton("✅ Проверить подписку", callback_data="check_subs")]]
    await update.message.reply_text(text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="Markdown")

# ==================== Обработчики пользователя ====================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    add_user(user.id, user.username, user.first_name)
    logger.info(f"Пользователь {user.id} запустил бота")

    if await check_subscriptions(user.id, context):
        await send_main_menu(update, context)
    else:
        await send_subscription_required(update, context)

async def check_subs_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    await query.answer()
    user_id = query.from_user.id
    if await check_subscriptions(user_id, context):
        try:
            await query.edit_message_text("✅ Подписка подтверждена! Используйте /start для доступа.")
        except Exception as e:
            logger.warning(f"Не удалось отредактировать сообщение: {e}")
        await send_main_menu(update, context)
    else:
        try:
            await query.edit_message_text("❌ Вы всё ещё не подписаны. Пожалуйста, подпишитесь и нажмите снова.")
        except Exception as e:
            logger.warning(f"Не удалось отредактировать сообщение: {e}")

async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    stats = get_user_stats(user_id)
    if stats:
        text = (
            f"👤 *Ваш профиль*\n"
            f"🆔 ID: `{user_id}`\n"
            f"📸 Отправлено фото: {stats['photos_sent']}\n"
            f"🏆 Побед: {stats['wins']}\n"
            f"💔 Поражений: {stats['losses']}"
        )
    else:
        text = "Профиль не найден."
    await update.message.reply_text(text, parse_mode="Markdown")

async def vote_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Проверяем, что BATTLE_CHANNEL задан корректно
    if not BATTLE_CHANNEL:
        await update.message.reply_text("❌ Канал для голосования не настроен. Сообщите администратору.")
        return
    # Преобразуем username в ссылку, если это не полная ссылка
    if BATTLE_CHANNEL.startswith("@"):
        url = f"https://t.me/{BATTLE_CHANNEL[1:]}"
    elif str(BATTLE_CHANNEL).lstrip('-').isdigit():
        # числовой ID канала - такую ссылку Telegram не поддерживает, но можно оставить как есть
        url = f"https://t.me/c/{str(BATTLE_CHANNEL).replace('-100','')}"
    else:
        url = BATTLE_CHANNEL
    keyboard = [[InlineKeyboardButton("📢 Перейти в канал", url=url)]]
    await update.message.reply_text(
        "🎉 *Голосование проходит в нашем канале!*\nНажмите кнопку ниже, чтобы перейти:",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown",
        disable_web_page_preview=True
    )

async def support(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"👨‍💻 *По всем вопросам:* {ADMIN_LINK}",
        parse_mode="Markdown"
    )

# ==================== Заявка на участие ====================
async def entry_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    logger.info(f"Пользователь {user_id} нажал 'Заявка'")
    if is_blacklisted(user_id):
        await update.message.reply_text("🚫 Вы в чёрном списке и не можете участвовать.")
        return ConversationHandler.END
    if user_has_active_battle(user_id):
        await update.message.reply_text("⚠️ У вас уже есть активный баттл. Дождитесь его завершения.")
        return ConversationHandler.END
    pending_count = count_pending_for_user(user_id)
    if pending_count >= MAX_PENDING_PER_USER:
        await update.message.reply_text(
            f"⚠️ Вы уже отправили {pending_count} фото в очередь. Максимум {MAX_PENDING_PER_USER}. Подождите."
        )
        return ConversationHandler.END
    await update.message.reply_text("📸 Отправьте *одно фото* для участия в баттле.", parse_mode="Markdown")
    return 1  # WAITING_PHOTO

async def receive_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if is_blacklisted(user_id):
        await update.message.reply_text("🚫 Вы в чёрном списке.")
        return ConversationHandler.END
    if user_has_active_battle(user_id):
        await update.message.reply_text("⚠️ У вас уже есть активный баттл. Вы не можете отправить новое фото.")
        return ConversationHandler.END

    if not update.message.photo:
        await update.message.reply_text("Пожалуйста, отправьте фото.")
        return 1
    photo = update.message.photo[-1]
    file_id = photo.file_id

    add_to_pending(user_id, file_id)
    update_user_stats(user_id, photo_sent=True)

    user = update.effective_user
    for admin_id in ADMIN_IDS:
        try:
            await context.bot.send_photo(
                chat_id=admin_id,
                photo=file_id,
                caption=f"📸 *Новое фото от* @{user.username or user.first_name} (ID: {user_id})\nОжидает пары.",
                parse_mode="Markdown"
            )
        except Exception as e:
            logger.error(f"Не удалось уведомить админа {admin_id}: {e}")

    pending_list = get_pending_list()
    if len(pending_list) >= 2:
        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    admin_id,
                    f"⚠️ *В очереди {len(pending_list)} фото!*\n"
                    f"Используйте кнопку «Очередь фото» в админ-панели, чтобы создать баттл.",
                    parse_mode="Markdown"
                )
            except Exception as e:
                logger.error(f"Не удалось отправить уведомление админу {admin_id}: {e}")

    await update.message.reply_text("✅ Ваше фото принято! Как только найдётся соперник, админ создаст баттл.")
    return ConversationHandler.END

async def cancel_conversation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🚫 Действие отменено.")
    return ConversationHandler.END

# ==================== Админ панель (ReplyKeyboard) ====================
async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("⛔ У вас нет прав администратора.")
        return

    keyboard = [
        [KeyboardButton("📸 Очередь фото")],
        [KeyboardButton("🚫 Черный список")],
        [KeyboardButton("📢 Каналы подписки")],
        [KeyboardButton("🏆 Завершить баттл")],
        [KeyboardButton("◀️ Назад в главное меню")],
    ]
    reply_markup = ReplyKeyboardMarkup(keyboard, resize_keyboard=True)
    await update.message.reply_text(
        "🔧 *Админ-панель*\nВыберите действие:",
        reply_markup=reply_markup,
        parse_mode="Markdown"
    )

# ---------- Обработка команд админ-панели (текстовые кнопки) ----------
async def handle_admin_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("⛔ Нет прав.")
        return

    text = update.message.text
    if text == "📸 Очередь фото":
        await show_pending_queue(update, context)
    elif text == "🚫 Черный список":
        await show_blacklist_menu(update, context)
    elif text == "📢 Каналы подписки":
        await show_channels_menu(update, context)
    elif text == "🏆 Завершить баттл":
        await show_end_battle_menu(update, context)
    elif text == "◀️ Назад в главное меню":
        await send_main_menu(update, context)
    else:
        # Игнорируем другие тексты
        pass

async def show_pending_queue(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pending = get_pending_list()
    if not pending:
        await update.message.reply_text("Очередь пуста.")
        return

    # Отправляем список с кнопками выбора (инлайн, т.к. нужно выбрать двух)
    keyboard = []
    for p in pending:
        user_info = f"ID {p['user_id']}"
        try:
            user = await context.bot.get_chat(p['user_id'])
            user_info = f"@{user.username}" if user.username else f"ID {p['user_id']}"
        except:
            pass
        keyboard.append([InlineKeyboardButton(f"📸 {user_info}", callback_data=f"pending_select_{p['id']}")])
    keyboard.append([InlineKeyboardButton("◀️ Назад", callback_data="admin_back_to_panel")])
    await update.message.reply_text(
        "Выберите *первого* участника для баттла:",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode="Markdown"
    )
    context.user_data["selected_pending"] = []

async def show_blacklist_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🚫 *Черный список*\n\n"
        "Добавить пользователя: `/blacklist_add <user_id>`\n"
        "Удалить: `/blacklist_remove <user_id>`\n"
        "Просмотр: `/blacklist_list`",
        parse_mode="Markdown"
    )

async def show_channels_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    channels = get_mandatory_channels()
    text = "📢 *Текущие каналы подписки:*\n" + ("\n".join(channels) if channels else "Нет каналов.")
    text += "\n\nДобавить: `/add_channel @канал` или `-100...`\nУдалить: `/remove_channel @канал` или `-100...`"
    await update.message.reply_text(text, parse_mode="Markdown")

async def show_end_battle_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    battles = get_active_battles()
    if not battles:
        await update.message.reply_text("Нет активных баттлов.")
        return
    keyboard = []
    for b in battles:
        keyboard.append([
            InlineKeyboardButton(
                f"Батл #{b['battle_id']} (приз {b['prize_amount']}₽)",
                callback_data=f"end_battle_{b['battle_id']}"
            )
        ])
    keyboard.append([InlineKeyboardButton("◀️ Назад", callback_data="admin_back_to_panel")])
    await update.message.reply_text(
        "Выберите баттл для завершения:",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

# ---------- Callback-обработчики для админ-панели (инлайн) ----------
async def admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    await query.answer()
    user_id = query.from_user.id
    if user_id not in ADMIN_IDS:
        await query.answer("Нет прав.", show_alert=True)
        return

    data = query.data
    logger.info(f"Admin callback: {data}")

    if data == "admin_back_to_panel":
        await admin_panel(update, context)
        try:
            await query.message.delete()
        except:
            pass
        return

    if data.startswith("pending_select_"):
        parts = data.split("_")
        if len(parts) == 3:
            # Выбор первого участника
            pending_id = int(parts[2])
            selected = context.user_data.get("selected_pending", [])
            if len(selected) == 0:
                selected.append(pending_id)
                context.user_data["selected_pending"] = selected
                # Показать список для выбора второго
                pending = get_pending_list()
                keyboard = []
                for p in pending:
                    if p['id'] == pending_id:
                        continue
                    user_info = f"ID {p['user_id']}"
                    try:
                        user = await context.bot.get_chat(p['user_id'])
                        user_info = f"@{user.username}" if user.username else f"ID {p['user_id']}"
                    except:
                        pass
                    keyboard.append([
                        InlineKeyboardButton(
                            f"📸 {user_info}",
                            callback_data=f"pending_select_second_{p['id']}"
                        )
                    ])
                keyboard.append([InlineKeyboardButton("◀️ Назад", callback_data="admin_back_to_panel")])
                await query.edit_message_text(
                    "Теперь выберите *второго* участника:",
                    reply_markup=InlineKeyboardMarkup(keyboard),
                    parse_mode="Markdown"
                )
            else:
                await query.answer("Уже выбран первый участник.", show_alert=True)
        elif len(parts) == 4 and parts[2] == "second":
            # Выбор второго участника
            second_id = int(parts[3])
            selected = context.user_data.get("selected_pending", [])
            if len(selected) != 1:
                await query.edit_message_text("Ошибка выбора, начните заново.")
                return
            first_id = selected[0]
            first_pending = get_pending_by_id(first_id)
            second_pending = get_pending_by_id(second_id)
            if not first_pending or not second_pending:
                await query.edit_message_text("Один из участников уже не в очереди.")
                return

            context.user_data["battle_pending"] = {
                "first": first_pending,
                "second": second_pending,
            }
            await query.edit_message_text(
                f"✏️ Введите сумму выигрыша (в рублях) для баттла между "
                f"пользователями {first_pending['user_id']} и {second_pending['user_id']}:"
            )
            return 2  # переход в состояние ввода приза
        return

    if data.startswith("end_battle_"):
        try:
            battle_id = int(data.split("_")[2])
        except (IndexError, ValueError):
            await query.answer("Ошибка в данных.", show_alert=True)
            return
        battle = get_battle(battle_id)
        if not battle or battle["status"] != "active":
            await query.edit_message_text("Баттл уже завершён или не существует.")
            return
        votes1, votes2 = battle["votes1"], battle["votes2"]
        if votes1 == votes2:
            end_battle(battle_id, None)
            await query.edit_message_text(f"Батл #{battle_id} завершён ничьей. Приз не разыгрывается.")
            for uid in (battle["user1_id"], battle["user2_id"]):
                try:
                    await context.bot.send_message(uid, f"⚖️ Батл #{battle_id} завершился ничьей. Приз не разыгрывается.")
                except:
                    pass
        else:
            winner_id = battle["user1_id"] if votes1 > votes2 else battle["user2_id"]
            end_battle(battle_id, winner_id)
            loser_id = battle["user2_id"] if winner_id == battle["user1_id"] else battle["user1_id"]
            update_user_stats(winner_id, win=True)
            update_user_stats(loser_id, loss=True)
            try:
                await context.bot.send_message(
                    winner_id,
                    f"🎉 Поздравляем! Вы выиграли батл #{battle_id} с призом {battle['prize_amount']}₽!\n"
                    f"Свяжитесь с администратором: {ADMIN_LINK}"
                )
            except:
                pass
            try:
                await context.bot.send_message(loser_id, f"💔 Батл #{battle_id} завершён. Вы проиграли.")
            except:
                pass
        await query.edit_message_text(f"Батл #{battle_id} завершён.")
        return

# ==================== Ввод суммы приза (ConversationHandler) ====================
async def admin_prize_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("⛔ Нет прав.")
        return ConversationHandler.END

    try:
        prize = int(update.message.text.strip())
        if prize <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("❌ Введите положительное число (сумму в рублях).")
        return 2

    battle_data = context.user_data.get("battle_pending")
    if not battle_data:
        await update.message.reply_text("Ошибка: данные баттла не найдены.")
        return ConversationHandler.END

    first = battle_data["first"]
    second = battle_data["second"]
    user1_id = first["user_id"]
    user2_id = second["user_id"]
    photo1 = first["photo_file_id"]
    photo2 = second["photo_file_id"]

    # Создаём баттл (временно с channel_post_id = 0)
    battle_id = create_battle(user1_id, user2_id, photo1, photo2, prize, 0)

    # Кнопки голосования
    keyboard = [
        [
            InlineKeyboardButton("❤️ За первое фото", callback_data=f"vote_{battle_id}_1"),
            InlineKeyboardButton("🤙 За второе фото", callback_data=f"vote_{battle_id}_2"),
        ],
        [
            InlineKeyboardButton("🤖 Бот", url=BOT_LINK),
            InlineKeyboardButton("👨‍💻 Админ", url=ADMIN_LINK),
        ]
    ]

    try:
        # Отправляем альбом с двумя фото
        media = [
            InputMediaPhoto(media=photo1, caption="📸 *Участник 1*", parse_mode="Markdown"),
            InputMediaPhoto(media=photo2, caption="📸 *Участник 2*", parse_mode="Markdown"),
        ]
        sent_media = await context.bot.send_media_group(chat_id=BATTLE_CHANNEL, media=media)
        channel_post_id = sent_media[0].message_id  # сохраняем для истории, но не используем

        # Отправляем текст с кнопками
        caption_text = (
            f"🏆 *Битва за {prize}₽*\n\n"
            f"❤️ За первое фото\n"
            f"🤙 За второе фото\n\n"
            f"Канал: {BATTLE_CHANNEL}"
        )
        text_message = await context.bot.send_message(
            chat_id=BATTLE_CHANNEL,
            text=caption_text,
            reply_markup=InlineKeyboardMarkup(keyboard),
            parse_mode="Markdown"
        )

        # Обновляем запись баттла с реальным post_id
        with get_db() as conn:
            c = conn.cursor()
            c.execute("UPDATE battles SET channel_post_id = ? WHERE battle_id = ?", (text_message.message_id, battle_id))
            conn.commit()

        # Удаляем из очереди
        remove_from_pending(first["id"])
        remove_from_pending(second["id"])

        await update.message.reply_text(
            f"✅ Батл #{battle_id} создан! Пост опубликован в канале.\nПризовой фонд: {prize}₽"
        )
    except Exception as e:
        logger.error(f"Ошибка публикации баттла: {e}")
        # Удаляем запись баттла
        with get_db() as conn:
            c = conn.cursor()
            c.execute("DELETE FROM battles WHERE battle_id = ?", (battle_id,))
            conn.commit()
        await update.message.reply_text(
            "❌ Не удалось опубликовать баттл в канале.\n"
            "Проверьте, что бот является администратором канала и имеет права на отправку сообщений."
        )
        return ConversationHandler.END

    context.user_data.pop("battle_pending", None)
    return ConversationHandler.END

# ==================== Голосование ====================
async def vote_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return
    await query.answer()
    data = query.data
    parts = data.split("_")
    if len(parts) != 3:
        await query.answer("Ошибка данных.", show_alert=True)
        return
    try:
        battle_id = int(parts[1])
        vote_for = int(parts[2])
    except ValueError:
        await query.answer("Неверный формат.", show_alert=True)
        return

    user_id = query.from_user.id

    if not await check_subscriptions(user_id, context):
        await query.answer("❌ Подпишитесь на каналы, чтобы голосовать!", show_alert=True)
        return

    battle = get_battle(battle_id)
    if not battle or battle["status"] != "active":
        await query.answer("Этот баттл уже завершён.", show_alert=True)
        return

    if is_blacklisted(user_id):
        await query.answer("Вы в чёрном списке.", show_alert=True)
        return

    success = vote_for_photo(battle_id, user_id, vote_for)
    if success:
        await query.answer("✅ Ваш голос учтён!")
    else:
        await query.answer("⚠️ Вы уже голосовали в этом баттле!", show_alert=True)

# ==================== Команды админа (текстовые) ====================
async def blacklist_add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        return
    if len(context.args) != 1:
        await update.message.reply_text("Использование: /blacklist_add <user_id>")
        return
    try:
        target_id = int(context.args[0])
        set_blacklist(target_id, True)
        await update.message.reply_text(f"Пользователь {target_id} добавлен в ЧС.")
    except ValueError:
        await update.message.reply_text("Неверный ID.")

async def blacklist_remove(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        return
    if len(context.args) != 1:
        await update.message.reply_text("Использование: /blacklist_remove <user_id>")
        return
    try:
        target_id = int(context.args[0])
        set_blacklist(target_id, False)
        await update.message.reply_text(f"Пользователь {target_id} удалён из ЧС.")
    except ValueError:
        await update.message.reply_text("Неверный ID.")

async def blacklist_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        return
    with get_db() as conn:
        c = conn.cursor()
        c.execute("SELECT user_id, username, first_name FROM users WHERE blacklisted = 1")
        rows = c.fetchall()
    if not rows:
        await update.message.reply_text("Черный список пуст.")
        return
    text = "🚫 *Черный список:*\n"
    for row in rows:
        text += f"`{row[0]}` - {row[1] or row[2] or 'нет имени'}\n"
    await update.message.reply_text(text, parse_mode="Markdown")

async def add_channel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        return
    if len(context.args) != 1:
        await update.message.reply_text("Использование: /add_channel @канал или ID")
        return
    channel = context.args[0].strip()
    if not channel.startswith("@") and not channel.lstrip('-').isdigit():
        channel = "@" + channel
    add_mandatory_channel(channel)
    await update.message.reply_text(f"Канал {channel} добавлен в обязательные подписки.")

async def remove_channel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        return
    if len(context.args) != 1:
        await update.message.reply_text("Использование: /remove_channel @канал или ID")
        return
    channel = context.args[0].strip()
    if not channel.startswith("@") and not channel.lstrip('-').isdigit():
        channel = "@" + channel
    remove_mandatory_channel(channel)
    await update.message.reply_text(f"Канал {channel} удалён из обязательных подписок.")

# ==================== Главная функция ====================
def main():
    application = Application.builder().token(BOT_TOKEN).build()

    # Диалог отправки фото (заявка)
    photo_conv = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex("^📸 Заявка$"), entry_request)],
        states={
            1: [
                MessageHandler(filters.PHOTO, receive_photo),
                MessageHandler(filters.TEXT & ~filters.COMMAND, cancel_conversation),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel_conversation)],
    )
    application.add_handler(photo_conv)

    # Диалог ввода приза от админа (после выбора двух участников)
    prize_conv = ConversationHandler(
        entry_points=[CallbackQueryHandler(admin_callback, pattern="^pending_select_second_")],
        states={
            2: [MessageHandler(filters.TEXT & ~filters.COMMAND, admin_prize_handler)],
        },
        fallbacks=[CommandHandler("cancel", cancel_conversation)],
    )
    application.add_handler(prize_conv)

    # Команды
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("admin", admin_panel))   # резервная команда
    application.add_handler(CommandHandler("blacklist_add", blacklist_add))
    application.add_handler(CommandHandler("blacklist_remove", blacklist_remove))
    application.add_handler(CommandHandler("blacklist_list", blacklist_list))
    application.add_handler(CommandHandler("add_channel", add_channel))
    application.add_handler(CommandHandler("remove_channel", remove_channel))

    # Callback-обработчики
    application.add_handler(CallbackQueryHandler(check_subs_callback, pattern="^check_subs$"))
    application.add_handler(CallbackQueryHandler(admin_callback, pattern="^admin_"))
    application.add_handler(CallbackQueryHandler(admin_callback, pattern="^pending_select_"))
    application.add_handler(CallbackQueryHandler(admin_callback, pattern="^end_battle_"))
    application.add_handler(CallbackQueryHandler(vote_callback, pattern="^vote_"))

    # Обработчики текстовых кнопок главного меню и админ-панели
    application.add_handler(MessageHandler(filters.Regex("^👤 Профиль$"), profile))
    application.add_handler(MessageHandler(filters.Regex("^🗳 Голосовать$"), vote_link))
    application.add_handler(MessageHandler(filters.Regex("^🆘 Поддержка$"), support))
    application.add_handler(MessageHandler(filters.Regex("^🔧 Админ панель$"), admin_panel))
    # Обработчик всех остальных текстовых сообщений (для кнопок админ-панели)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_admin_text))

    application.run_polling()

if __name__ == "__main__":
    main()