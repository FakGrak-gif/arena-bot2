import discord
import re
import time
import random
import logging
import asyncio

from config import DISCORD_TOKEN, CHANNEL_ID_1, CHANNEL_ID_2, ARENA_CHANNEL_ID, WORK_CHANNEL_ID, SHOP_ITEMS
from database import get_balance  # твоя существующая функция
from arena import RaceView, process_arena_action, game_active
from casino import ExchangeView, play_casino, RouletteView
from work import do_work
from shop import ShopView
from roasts import check_for_roast

# ---------- ЛОГИ ----------
logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(name)s: %(message)s")
log = logging.getLogger("main")

# ---------- КОНФИГ ЭКОНОМИКИ ----------
PAY_COOLDOWN = 5
MAX_TRANSFER = 100_000
DAILY_COOLDOWN = 24 * 3600
DAILY_AMOUNT = 500
WORK_COOLDOWN = 60
WORK_MIN, WORK_MAX = 50, 200

# кулдауны в памяти (для простоты; при перезапуске сбросятся)
_cooldowns: dict[tuple[int, str], float] = {}
_user_locks: dict[int, asyncio.Lock] = {}

def cd_left(user_id: int, cmd: str) -> int:
    exp = _cooldowns.get((user_id, cmd), 0)
    return max(0, int(exp - time.time()))

def cd_set(user_id: int, cmd: str, seconds: int):
    _cooldowns[(user_id, cmd)] = time.time() + seconds

def user_lock(user_id: int) -> asyncio.Lock:
    if user_id not in _user_locks:
        _user_locks[user_id] = asyncio.Lock()
    return _user_locks[user_id]

def fmt(n) -> str:
    try:
        return f"${int(n):,}"
    except Exception:
        return f"${n}"

# ---------- ЗАГЛУШКИ ПОД ТВОЙ database.py ----------
# ЗАМЕНИ на реальные функции из твоего database.py.
# Если у тебя уже есть что-то вроде add_balance(user, currency, amount) — используй его.

def db_add_dollars(user, amount: int):
    """Прибавить доллары (💵). Замени на свою функцию."""
    # например: add_balance(user, "💵", amount)
    raise NotImplementedError("Подставь свою функцию начисления долларов из database.py")

def db_try_transfer_dollars(from_user, to_user, amount: int) -> bool:
    """Атомарный перевод долларов. True — успех. Замени на свою функцию."""
    # например: return transfer(from_user, to_user, "💵", amount)
    raise NotImplementedError("Подставь свою функцию перевода долларов из database.py")

# ---------- ИНИЦИАЛИЗАЦИЯ БОТА ----------
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = discord.Client(intents=intents)

@bot.event
async def on_ready():
    print(f'Бот {bot.user} успешно запущен!')
    for guild in bot.guilds:
        await guild.chunk()
    print("Кэш участников обновлен.")

# ---------- ОБРАБОТЧИК СООБЩЕНИЙ ----------
@bot.event
async def on_message(message):
    if message.author == bot.user:
        return

    clean_text = message.content.replace(f'<@{bot.user.id}>', '').strip()
    clean_lower = clean_text.lower()

    # --- ОСКОРБЛЕНИЯ ---
    if message.channel.id in [WORK_CHANNEL_ID, CHANNEL_ID_1, CHANNEL_ID_2]:
        try:
            roast = await check_for_roast(message)
            if roast:
                await message.reply(roast)
                return
        except Exception:
            log.exception("[ROAST ERROR]")

    # --- МАГАЗИН ---
    if clean_lower == "!магазин":
        shop_text = "🛒 **Магазин**\n"
        for key, item in SHOP_ITEMS.items():
            shop_text += f"**{key}.** {item[0]} — `{item[1]}` монет\n"
        await message.reply(shop_text, view=ShopView())
        return

    # --- ОБМЕН ---
    if clean_lower in ["!обмен", "!обменять"]:
        dollars = get_balance(message.author, "💵")
        await message.reply(f"💱 Баланс: {dollars}$\nКурс: 1000$ = 1 монета", view=ExchangeView())
        return

    # --- РАБОТА ---
    if message.channel.id == WORK_CHANNEL_ID and clean_text == "!":
        try:
            left = cd_left(message.author.id, "work")
            if left:
                await message.reply(f"⏳ Отдохни {left} сек. и возвращайся.")
                return
            await do_work(message)
            cd_set(message.author.id, "work", WORK_COOLDOWN)
        except Exception:
            log.exception("[WORK ERROR]")
            await message.reply("⚠️ Ошибка работы. Смотри логи.")
        return

    # --- РУЛЕТКА ---
    if clean_lower.startswith("!рулетка") and message.channel.id in [CHANNEL_ID_1, CHANNEL_ID_2]:
        parts = clean_lower.split()
        bet = 1
        if len(parts) > 1 and parts[1].isdigit():
            bet = int(parts[1])

        if message.channel.id == CHANNEL_ID_1:
            if bet < 1 or bet > 50:
                await message.reply("❌ В этом канале ставка от 1 до 50 монет!")
                return
        elif message.channel.id == CHANNEL_ID_2:
            if bet < 10 or bet > 1000:
                await message.reply("❌ В VIP-казино ставка от 10 до 1000 монет!")
                return

        await message.reply(f"🎰 **Рулетка**\nВаша ставка: **{bet}** монет.\nВыберите цвет:", view=RouletteView(bet))
        return

    # --- СЛОТЫ ---
    if clean_text.startswith("!") and message.channel.id in [CHANNEL_ID_1, CHANNEL_ID_2]:
        if re.match(r'^!(?:\s*)(\d+)?$', clean_lower):
            bet = int(clean_lower.replace("!", "").strip() or 1)
            try:
                await play_casino(message, bet)
            except Exception:
                log.exception("[CASINO ERROR]")
                await message.reply("⚠️ Ошибка казино. Смотри логи.")
            return

    # --- ТОП ---
    if clean_lower == "!топ":
        top_text = "🏆 **ТАБЛИЦА ЛИДЕРОВ** 🏆\n\n"
        players_money = []
        players_arena = []
        for m in message.guild.members:
            if not m.bot:
                coins = get_balance(m, "💰")
                if coins > 0: players_money.append((m.display_name, coins))
                arena_lvl = get_balance(m, "Арена")
                if arena_lvl > 0: players_arena.append((m.display_name, arena_lvl))

        players_money.sort(key=lambda x: x[1], reverse=True)
        players_arena.sort(key=lambda x: x[1], reverse=True)

        top_text += "💰 **Самые богатые:**\n"
        if players_money:
            for i, p in enumerate(players_money[:5], 1):
                top_text += f"{i}. **{p[0]}** — {p[1]} монет\n"
        else:
            top_text += "*Пока ни у кого нет монет.*\n"

        top_text += "\n⚔️ **Лучшие бойцы Арены:**\n"
        if players_arena:
            for i, p in enumerate(players_arena[:5], 1):
                top_text += f"{i}. **{p[0]}** — {p[1]} уровень\n"
        else:
            top_text += "*Пока никто не проходил Арену.*\n"

        await message.reply(top_text)
        return

    # --- БАЛАНС ---
    if clean_lower in ["!баланс", "!balance", "!bal"]:
        try:
            dollars = get_balance(message.author, "💵")
            await message.reply(f"💵 {message.author.mention}: **{fmt(dollars)}**")
        except Exception:
            log.exception("[BALANCE ERROR]")
            await message.reply("⚠️ Ошибка баланса. Смотри логи.")
        return

    # --- ПЕРЕВОД ДОЛЛАРОВ ---
    if clean_lower.startswith("!pay") or clean_lower.startswith("!перевод"):
        try:
            parts = message.content.split()
            if len(parts) < 3 or not message.mentions:
                await message.reply("Использование: `!pay @юзер сумма`")
                return
            target = message.mentions[0]
            if target.bot:
                await message.reply("🤖 Ботам деньги не нужны.")
                return
            if target.id == message.author.id:
                await message.reply("Себе переводить нельзя.")
                return
            try:
                amount = int(parts[-1])
            except ValueError:
                await message.reply("Сумма должна быть числом.")
                return
            if amount <= 0:
                await message.reply("Сумма должна быть больше нуля.")
                return
            if amount > MAX_TRANSFER:
                await message.reply(f"Максимум за перевод — {fmt(MAX_TRANSFER)}.")
                return

            left = cd_left(message.author.id, "pay")
            if left:
                await message.reply(f"⏳ Подожди {left} сек.")
                return

            ok = db_try_transfer_dollars(message.author, target, amount)
            if not ok:
                await message.reply(f"❌ Недостаточно средств. У тебя {fmt(get_balance(message.author, '💵'))}.")
                return

            cd_set(message.author.id, "pay", PAY_COOLDOWN)
            await message.reply(f"✅ {message.author.mention} → {target.mention}: **{fmt(amount)}**")
            log.info(f"[PAY] {message.author.id} -> {target.id} {amount}")
        except NotImplementedError:
            await message.reply("⚠️ Функция перевода ещё не подключена к database.py.")
        except Exception:
            log.exception("[PAY ERROR]")
            await message.reply("⚠️ Ошибка перевода. Смотри логи.")
        return

    # --- ЕЖЕДНЕВНЫЙ БОНУС ---
    if clean_lower in ["!daily", "!дейли"]:
        try:
            left = cd_left(message.author.id, "daily")
            if left:
                h = left // 3600
                m = (left % 3600) // 60
                await message.reply(f"⏳ Следующий бонус через {h}ч {m}м.")
                return
            db_add_dollars(message.author, DAILY_AMOUNT)
            cd_set(message.author.id, "daily", DAILY_COOLDOWN)
            new_bal = get_balance(message.author, "💵")
            await message.reply(f"🎁 {message.author.mention} получил **{fmt(DAILY_AMOUNT)}**. Баланс: {fmt(new_bal)}")
        except NotImplementedError:
            await message.reply("⚠️ Функция начисления ещё не подключена к database.py.")
        except Exception:
            log.exception("[DAILY ERROR]")
            await message.reply("⚠️ Ошибка daily. Смотри логи.")
        return

    # --- АРЕНА ---
    if message.channel.id == ARENA_CHANNEL_ID:
        if bot.user.mentioned_in(message) or any(w in clean_lower for w in ["сброс", "старт", "начать"]):
            try:
                if game_active.get(message.author.id, False):
                    await process_arena_action(message.channel, message.author, clean_text)
                    return

                game_active[message.author.id] = False

                if any(w in clean_lower for w in ["сброс", "старт", "начать"]):
                    await message.reply("Начинаем! Выбери расу:", view=RaceView())
                else:
                    await process_arena_action(message.channel, message.author, clean_text)
            except Exception:
                log.exception("[ARENA ERROR]")
            return

bot.run(DISCORD_TOKEN)
