import discord
from discord.ext import commands
import random
import asyncio
import logging

from database import get_balance, add_balance, set_cooldown, get_cooldown

log = logging.getLogger("casino")

# ---------- КОНФИГ ----------
CASINO_COOLDOWN = 3          # секунд между крутками
WIN_CHANCE = 0.45            # 45% на победу
PAYOUT_MULTIPLIER = 2        # выигрыш = ставка * 2 (чистыми +ставка)

# Роли-«монеты». Замени ID на свои.
COIN_ROLES = {
    "coin_1":  123456789012345678,   # проигрыш
    "coin_5":  123456789012345679,   # победа, ставка < 1000
    "coin_10": 123456789012345680,   # победа, ставка >= 1000
}
# ---------- КОНЕЦ КОНФИГА ----------

# Блокировка на пользователя — защита от двойного клика/двух быстрых команд
_user_locks: dict[int, asyncio.Lock] = {}

def user_lock(user_id: int) -> asyncio.Lock:
    if user_id not in _user_locks:
        _user_locks[user_id] = asyncio.Lock()
    return _user_locks[user_id]

def fmt(n: int) -> str:
    return f"${n:,}"

class Casino(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _clear_coin_roles(self, member: discord.Member):
        """Снимает ВСЕ роли из пула казино. Вызывать перед выдачей новой."""
        guild = member.guild
        to_remove = []
        for rid in COIN_ROLES.values():
            role = guild.get_role(rid)
            if role and role in member.roles:
                to_remove.append(role)
        if to_remove:
            try:
                await member.remove_roles(*to_remove, reason="casino: reset coin roles")
            except discord.Forbidden:
                log.warning(f"[CASINO] Нет прав снять роли у {member.id}")

    async def _give_single_role(self, member: discord.Member, role_id: int):
        """Выдаёт ровно одну роль, если её ещё нет."""
        role = member.guild.get_role(role_id)
        if not role:
            log.warning(f"[CASINO] Роль {role_id} не найдена на сервере")
            return
        if role in member.roles:
            return
        try:
            await member.add_roles(role, reason="casino: result")
            log.info(f"[CASINO] {member.id} получил роль {role.name}")
        except discord.Forbidden:
            log.warning(f"[CASINO] Нет прав выдать роль {role.name} юзеру {member.id}")

    @commands.command(name="casino", aliases=["казино", "рулетка"])
    async def casino(self, ctx, bet: int):
        try:
            # --- валидация ---
            if bet <= 0:
                return await ctx.send("❌ Ставка должна быть больше нуля.")

            # --- кулдаун ---
            import time
            now = time.time()
            exp = get_cooldown(ctx.author.id, "casino")
            if exp > now:
                return await ctx.send(f"⏳ Подожди {int(exp - now)} сек. перед следующей круткой.")

            # --- блокировка по юзеру ---
            async with user_lock(ctx.author.id):
                bal = get_balance(ctx.author.id)
                if bal < bet:
                    return await ctx.send(f"❌ Недостаточно средств. У тебя {fmt(bal)}.")

                # списываем ставку атомарно (инкремент, не перезапись)
                add_balance(ctx.author.id, -bet, kind="casino_bet")

                # --- крутка ---
                win = random.random() < WIN_CHANCE
                if win:
                    payout = bet * PAYOUT_MULTIPLIER
                    new_bal = add_balance(ctx.author.id, payout, kind="casino_win")
                    result_text = f"🎉 Победа! Выигрыш **{fmt(payout)}**."
                else:
                    new_bal = get_balance(ctx.author.id)
                    result_text = f"💀 Проигрыш **{fmt(bet)}**."

                # --- роли: сначала снять все из пула, потом выдать одну ---
                await self._clear_coin_roles(ctx.author)

                if win:
                    role_id = COIN_ROLES["coin_10"] if bet >= 1000 else COIN_ROLES["coin_5"]
                else:
                    role_id = COIN_ROLES["coin_1"]
                await self._give_single_role(ctx.author, role_id)

                # --- кулдаун после крутки ---
                set_cooldown(ctx.author.id, "casino", now + CASINO_COOLDOWN)

                await ctx.send(
                    f"{ctx.author.mention} {result_text}\n"
                    f"Баланс: **{fmt(new_bal)}**"
                )
                log.info(f"[CASINO] user={ctx.author.id} bet={bet} win={win} bal={new_bal}")

        except Exception:
            log.exception("[CASINO ERROR]")
            await ctx.send("⚠️ Ошибка казино. Смотри логи.")

async def setup(bot):
    await bot.add_cog(Casino(bot))
