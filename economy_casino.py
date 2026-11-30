import discord
from discord.ext import commands
import random
import time
import asyncio
import logging

from database import (
    init_db, get_balance, add_balance, try_transfer,
    top_balances, set_cooldown, get_cooldown,
)

log = logging.getLogger("economy")
logging.basicConfig(level=logging.INFO, format="[%(levelname)s] %(name)s: %(message)s")

# ---------- КОНФИГ ----------
WORK_COOLDOWN = 60          # секунд
WORK_MIN, WORK_MAX = 50, 200
DAILY_COOLDOWN = 24 * 3600
DAILY_AMOUNT = 500
PAY_COOLDOWN = 5
MAX_TRANSFER = 100_000

# Роли казино: имя -> id. Замени на свои.
COIN_ROLES = {
    "coin_1": 123456789012345678,
    "coin_5": 123456789012345679,
    "coin_10": 123456789012345680,
}
# ---------- КОНЕЦ КОНФИГА ----------

# Блокировки на пользователя, чтобы двойной клик не выдавал 2 роли
_user_locks: dict[int, asyncio.Lock] = {}

def user_lock(user_id: int) -> asyncio.Lock:
    if user_id not in _user_locks:
        _user_locks[user_id] = asyncio.Lock()
    return _user_locks[user_id]

def fmt(n: int) -> str:
    return f"${n:,}"

class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        init_db()

    # ---------- БАЛАНС ----------
    @commands.command(name="balance", aliases=["bal", "баланс"])
    async def balance(self, ctx, member: discord.Member = None):
        member = member or ctx.author
        bal = get_balance(member.id)
        await ctx.send(f"💰 {member.mention}: **{fmt(bal)}**")

    @commands.command(name="top")
    async def top(self, ctx):
        rows = top_balances(10)
        if not rows:
            return await ctx.send("Пока ни у кого нет денег.")
        lines = []
        for i, r in enumerate(rows, 1):
            user = self.bot.get_user(r["user_id"]) or f"<{r['user_id']}>"
            lines.append(f"{i}. {user} — {fmt(r['balance'])}")
        await ctx.send("🏆 **Топ богачей:**\n" + "\n".join(lines))

    # ---------- ПЕРЕВОД ----------
    @commands.command(name="pay", aliases=["перевод"])
    async def pay(self, ctx, member: discord.Member, amount: int):
        try:
            if member.bot:
                return await ctx.send("🤖 Ботам деньги не нужны.")
            if member.id == ctx.author.id:
                return await ctx.send("Себе переводить нельзя.")
            if amount <= 0:
                return await ctx.send("Сумма должна быть больше нуля.")
            if amount > MAX_TRANSFER:
                return await ctx.send(f"Максимум за перевод — {fmt(MAX_TRANSFER)}.")

            # кулдаун
            now = time.time()
            exp = get_cooldown(ctx.author.id, "pay")
            if exp > now:
                return await ctx.send(f"⏳ Подожди {int(exp - now)} сек.")

            ok = try_transfer(ctx.author.id, member.id, amount)
            if not ok:
                return await ctx.send(f"❌ Недостаточно средств. У тебя {fmt(get_balance(ctx.author.id))}.")

            set_cooldown(ctx.author.id, "pay", now + PAY_COOLDOWN)
            await ctx.send(f"✅ {ctx.author.mention} → {member.mention}: **{fmt(amount)}**")
            log.info(f"[PAY] {ctx.author.id} -> {member.id} {amount}")
        except Exception as e:
            log.exception("[PAY ERROR]")
            await ctx.send("⚠️ Ошибка перевода. Смотри логи.")

    # ---------- РАБОТА ----------
    @commands.command(name="work", aliases=["работать"])
    async def work(self, ctx):
        try:
            now = time.time()
            exp = get_cooldown(ctx.author.id, "work")
            if exp > now:
                return await ctx.send(f"⏳ Отдохни {int(exp - now)} сек. и возвращайся.")
            reward = random.randint(WORK_MIN, WORK_MAX)  # минимум > 0 — не бывает «0»
            new_bal = add_balance(ctx.author.id, reward, kind="work")
            set_cooldown(ctx.author.id, "work", now + WORK_COOLDOWN)
            await ctx.send(f"💼 {ctx.author.mention} заработал **{fmt(reward)}**. Баланс: {fmt(new_bal)}")
            log.info(f"[WORK] {ctx.author.id} +{reward} = {new_bal}")
        except Exception as e:
            log.exception("[WORK ERROR]")
            await ctx.send("⚠️ Ошибка работы. Смотри логи.")

    # ---------- ЕЖЕДНЕВНЫЙ БОНУС ----------
    @commands.command(name="daily", aliases=["дейли"])
    async def daily(self, ctx):
        try:
            now = time.time()
            exp = get_cooldown(ctx.author.id, "daily")
            if exp > now:
                h = int((exp - now) // 3600)
                m = int(((exp - now) % 3600) // 60)
                return await ctx.send(f"⏳ Следующий бонус через {h}ч {m}м.")
            new_bal = add_balance(ctx.author.id, DAILY_AMOUNT, kind="daily")
            set_cooldown(ctx.author.id, "daily", now + DAILY_COOLDOWN)
            await ctx.send(f"🎁 {ctx.author.mention} получил **{fmt(DAILY_AMOUNT)}**. Баланс: {fmt(new_bal)}")
        except Exception:
            log.exception("[DAILY ERROR]")
            await ctx.send("⚠️ Ошибка daily. Смотри логи.")

    # ---------- КАЗИНО ----------
    @commands.command(name="casino", aliases=["казино"])
    async def casino(self, ctx, bet: int):
        try:
            if bet <= 0:
                return await ctx.send("Ставка должна быть больше нуля.")
            bal = get_balance(ctx.author.id)
            if bal < bet:
                return await ctx.send(f"❌ Недостаточно средств. У тебя {fmt(bal)}.")

            # блокировка по юзеру — защита от двойного клика
            async with user_lock(ctx.author.id):
                # повторная проверка внутри лока (на случай гонки)
                bal = get_balance(ctx.author.id)
                if bal < bet:
                    return await ctx.send("❌ Недостаточно средств.")

                # списываем ставку атомарно
                if not try_transfer(ctx.author.id, ctx.author.id, 1):  # заглушка не нужна
                    pass
                # списываем через add_balance с отрицательным
                add_balance(ctx.author.id, -bet, kind="casino_bet")

                win = random.random() < 0.45  # 45% на победу
                if win:
                    payout = bet * 2
                    new_bal = add_balance(ctx.author.id, payout, kind="casino_win")
                    result_text = f"🎉 Победа! Выигрыш **{fmt(payout)}**."
                else:
                    new_bal = get_balance(ctx.author.id)
                    result_text = f"💀 Проигрыш **{fmt(bet)}**."

                # ---------- РОЛИ ----------
                # ВАЖНО: сначала снимаем ВСЕ роли из пула, потом выдаём одну
                role_ids = list(COIN_ROLES.values())
                roles_to_remove = [ctx.guild.get_role(rid) for rid in role_ids]
                roles_to_remove = [r for r in roles_to_remove if r and r in ctx.author.roles]
                if roles_to_remove:
                    await ctx.author.remove_roles(*roles_to_remove, reason="casino reroll")

                # выбираем ровно ОДНУ роль по результату
                if win:
                    role_id = COIN_ROLES["coin_10"] if bet >= 1000 else COIN_ROLES["coin_5"]
                else:
                    role_id = COIN_ROLES["coin_1"]
                role = ctx.guild.get_role(role_id)
                if role:
                    await ctx.author.add_roles(role, reason="casino result")
                    log.info(f"[CASINO] {ctx.author.id} bet={bet} win={win} role={role.name}")
                else:
                    log.warning(f"[CASINO] Роль {role_id} не найдена на сервере!")

                await ctx.send(f"{ctx.author.mention} {result_text}\nБаланс: **{fmt(new_bal)}**")
        except Exception:
            log.exception("[CASINO ERROR]")
            await ctx.send("⚠️ Ошибка казино. Смотри логи.")

async def setup(bot):
    await bot.add_cog(Economy(bot))
