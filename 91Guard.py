import discord
from discord.ext import commands, tasks
import asyncio
import time
import re
import os
import sqlite3
from flask import Flask
from threading import Thread

app = Flask('')

@app.route('/')
def home():
    return "91 Guard 7/24 Aktif!"

def run():
    app.run(host='0.0.0.0', port=8080)

def keep_alive():
    t = Thread(target=run)
    t.start()

keep_alive()

# ==========================================
# AYARLAR (91 GUARD CONFIGURATION)
# ==========================================
TOKEN = os.environ.get("DISCORD_TOKEN")
PREFIX = "."
OWNER_ID = 936726452794183712
OWNER_ID = 1474446149233414439
OWNER_ID = 1160859290932871188  # Kendi Discord ID'ni yaz (Kynex)

# Güvenlik Limitleri
RAID_JOIN_LIMIT = 5       
RAID_TIME_WINDOW = 10     
MIN_ACCOUNT_AGE_DAYS = 3  
SPAM_MESSAGE_LIMIT = 5    
SPAM_TIME_WINDOW = 4

# YENİ: Rogue Admin (Çıldıran Yetkili) Limitleri
MASS_BAN_LIMIT = 3
MASS_BAN_WINDOW = 10

# ==========================================
# VERİTABANI VE CACHE (DB & CACHE)
# ==========================================
conn = sqlite3.connect('91guard.db')
cursor = conn.cursor()
cursor.execute('''CREATE TABLE IF NOT EXISTS whitelist (user_id INTEGER PRIMARY KEY)''')
cursor.execute('''CREATE TABLE IF NOT EXISTS backups (type TEXT, data_id INTEGER, name TEXT, payload TEXT)''')
conn.commit()

class LocalCache:
    def __init__(self):
        self.joins = []
        self.msg_history = {}
        self.admin_actions = {} # YENİ: Toplu ban/kick takibi için
        
cache = LocalCache()

# ==========================================
# BOT KURULUMU
# ==========================================
intents = discord.Intents.all()
bot = commands.Bot(command_prefix=PREFIX, intents=intents)

# ==========================================
# OTONOM KURULUM SİSTEMİ (AUTO-SETUP)
# ==========================================
async def setup_guild(guild: discord.Guild):
    """Sunucudaki eksik log kanallarını ve ceza rollerini otomatik inşa eder."""
    
    log_channel = discord.utils.get(guild.text_channels, name="91-guard-log")
    if not log_channel:
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True)
        }
        log_channel = await guild.create_text_channel(
            "91-guard-log", 
            overwrites=overwrites, 
            reason="91 Guard: Otonom log kanalı kurulumu."
        )
        print(f"[KURULUM] {guild.name} için 91-guard-log kanalı oluşturuldu.")

    jail_role = discord.utils.get(guild.roles, name="Jailed")
    if not jail_role:
        jail_role = await guild.create_role(
            name="Jailed", 
            color=discord.Color.dark_grey(), 
            reason="91 Guard: Otonom Jail rolü kurulumu."
        )
        print(f"[KURULUM] {guild.name} için Jailed rolü oluşturuldu. Kanallara entegre ediliyor...")
        
        for channel in guild.channels:
            try:
                await channel.set_permissions(jail_role, read_messages=False, send_messages=False, connect=False)
                await asyncio.sleep(0.2)
            except discord.Forbidden:
                continue
        print(f"[KURULUM] Jailed rolü tüm kanallara başarıyla entegre edildi.")
        
    return log_channel, jail_role

# ==========================================
# GÜVENLİK VE CEZA FONKSİYONLARI
# ==========================================
def is_safe(user_id: int) -> bool:
    if user_id == OWNER_ID or user_id == bot.user.id:
        return True
    cursor.execute("SELECT 1 FROM whitelist WHERE user_id = ?", (user_id,))
    return cursor.fetchone() is not None

async def safe_punish(guild: discord.Guild, member: discord.Member, action_type: str, reason: str):
    if is_safe(member.id) or member.top_role >= guild.me.top_role:
        return
    
    try:
        if action_type == "ban":
            await guild.ban(member, reason=f"91 Guard: {reason}")
        elif action_type == "kick":
            await guild.kick(member, reason=f"91 Guard: {reason}")
        elif action_type == "jail":
            jail_role = discord.utils.get(guild.roles, name="Jailed")
            if jail_role:
                await member.edit(roles=[jail_role], reason=f"91 Guard: {reason}")
            else:
                await member.timeout(discord.utils.utcnow() + asyncio.timedelta(days=7), reason="91 Guard: Timeout.")
    except discord.Forbidden:
        pass

async def send_log(guild: discord.Guild, embed: discord.Embed):
    log_channel = discord.utils.get(guild.text_channels, name="91-guard-log")
    if not log_channel:
        log_channel, _ = await setup_guild(guild)
    if log_channel:
        await log_channel.send(embed=embed)

# ==========================================
# EVENTLER (OLAY DİNLEYİCİLERİ)
# ==========================================
@bot.event
async def on_ready():
    print(f"=== 91 Guard Otonom Sistem Çevrimiçi ===")
    print(f"Bağlı Sunucu Sayısı: {len(bot.guilds)}")
    for guild in bot.guilds:
        await setup_guild(guild)
    auto_backup_loop.start()

@bot.event
async def on_guild_join(guild: discord.Guild):
    await setup_guild(guild)

@bot.event
async def on_guild_channel_create(channel: discord.abc.GuildChannel):
    guild = channel.guild
    jail_role = discord.utils.get(guild.roles, name="Jailed")
    if jail_role:
        await channel.set_permissions(jail_role, read_messages=False, send_messages=False, connect=False)

# --- 1. ROL KORUMASI ---
@bot.event
async def on_guild_role_delete(role: discord.Role):
    guild = role.guild
    async for entry in guild.audit_logs(limit=1, action=discord.AuditLogAction.role_delete):
        if is_safe(entry.user.id): return
        
        await safe_punish(guild, entry.user, "jail", f"Kritik Rol Silme: {role.name}")
        await guild.create_role(name=role.name, permissions=role.permissions, color=role.color, hoist=role.hoist, mentionable=role.mentionable, reason="91 Guard: Kurtarma.")
        
        embed = discord.Embed(title="🚨 Rol Kurtarıldı!", description=f"**{role.name}** geri açıldı.", color=discord.Color.red())
        embed.add_field(name="Silen Yetkili", value=entry.user.mention)
        await send_log(guild, embed)

@bot.event
async def on_guild_role_update(before: discord.Role, after: discord.Role):
    guild = after.guild
    async for entry in guild.audit_logs(limit=1, action=discord.AuditLogAction.role_update):
        if is_safe(entry.user.id): return
        
        dangerous_perms = ['administrator', 'manage_roles', 'ban_members', 'manage_webhooks', 'manage_channels', 'mention_everyone']
        for perm in dangerous_perms:
            if getattr(after.permissions, perm) and not getattr(before.permissions, perm):
                await after.edit(permissions=before.permissions, reason="91 Guard: Yetkisiz izin.")
                await safe_punish(guild, entry.user, "jail", f"Tehlikeli İzin: {after.name}")
                
                embed = discord.Embed(title="⚠️ İzin İhlali Engellendi!", color=discord.Color.orange())
                embed.add_field(name="Yetkili", value=entry.user.mention)
                embed.add_field(name="Hedef Rol", value=after.mention)
                await send_log(guild, embed)

# --- 2. KANAL & SUNUCU AYAR KORUMASI ---
@bot.event
async def on_guild_channel_delete(channel: discord.abc.GuildChannel):
    guild = channel.guild
    async for entry in guild.audit_logs(limit=1, action=discord.AuditLogAction.channel_delete):
        if is_safe(entry.user.id): return
        
        await safe_punish(guild, entry.user, "ban", f"Kanal Silme: #{channel.name}")
        if isinstance(channel, discord.TextChannel):
            await guild.create_text_channel(name=channel.name, category=channel.category, position=channel.position)
        elif isinstance(channel, discord.VoiceChannel):
            await guild.create_voice_channel(name=channel.name, category=channel.category, position=channel.position)

        embed = discord.Embed(title="🚫 Kanal Kurtarıldı!", color=discord.Color.red())
        embed.add_field(name="Saldırgan", value=entry.user.mention)
        embed.add_field(name="Kanal", value=f"#{channel.name}")
        await send_log(guild, embed)

@bot.event
async def on_guild_update(before: discord.Guild, after: discord.Guild):
    """Sunucu ismi veya ikon değişimi koruması"""
    async for entry in after.audit_logs(limit=1, action=discord.AuditLogAction.guild_update):
        if is_safe(entry.user.id): return
        
        if before.name != after.name:
            await after.edit(name=before.name, reason="91 Guard: Sunucu adı koruması.")
            await safe_punish(after, entry.user, "jail", "Sunucu adı değiştirme girişimi.")
            
            embed = discord.Embed(title="🛡️ Sunucu Ayar Koruması", color=discord.Color.red())
            embed.add_field(name="Müdahale Eden", value=entry.user.mention)
            embed.add_field(name="Eylem", value="Sunucu adını değiştirmeye çalıştı.")
            await send_log(after, embed)

# --- 3. ANTI-RAID & YABANCI BOT & ROGUE ADMIN ---
@bot.event
async def on_member_join(member: discord.Member):
    guild = member.guild
    current_time = time.time()
    
    if member.bot:
        async for entry in guild.audit_logs(limit=1, action=discord.AuditLogAction.bot_add):
            if not is_safe(entry.user.id):
                await member.kick(reason="91 Guard: Whitelist dışı bot.")
                await safe_punish(guild, entry.user, "kick", "İzinsiz Bot Ekleme")
                
                embed = discord.Embed(title="🤖 Yabancı Bot Temizlendi!", color=discord.Color.dark_red())
                embed.add_field(name="Ekleyen", value=entry.user.mention)
                await send_log(guild, embed)
                return

    cache.joins = [t for t in cache.joins if current_time - t < RAID_TIME_WINDOW]
    cache.joins.append(current_time)
    
    if len(cache.joins) > RAID_JOIN_LIMIT:
        await safe_punish(guild, member, "jail", "Anti-Raid Protokolü")

@bot.event
async def on_member_remove(member: discord.Member):
    """Toplu Kick/Ban (Rogue Admin) Koruması"""
    guild = member.guild
    current_time = time.time()
    
    async for entry in guild.audit_logs(limit=1):
        if entry.action in [discord.AuditLogAction.kick, discord.AuditLogAction.ban]:
            if is_safe(entry.user.id): return
            
            user_id = entry.user.id
            if user_id not in cache.admin_actions:
                cache.admin_actions[user_id] = []
                
            cache.admin_actions[user_id] = [t for t in cache.admin_actions[user_id] if current_time - t < MASS_BAN_WINDOW]
            cache.admin_actions[user_id].append(current_time)
            
            if len(cache.admin_actions[user_id]) > MASS_BAN_LIMIT:
                await safe_punish(guild, entry.user, "ban", "Toplu Ban/Kick Saldırısı (Rogue Admin)")
                embed = discord.Embed(title="💥 Rogue Admin Durduruldu!", description=f"{entry.user.mention} çok hızlı ceza attığı için sunucudan uzaklaştırıldı.", color=discord.Color.dark_red())
                await send_log(guild, embed)

# --- 4. WEBHOOK KORUMASI ---
@bot.event
async def on_webhooks_update(channel: discord.abc.GuildChannel):
    guild = channel.guild
    async for entry in guild.audit_logs(limit=1, action=discord.AuditLogAction.webhook_create):
        if is_safe(entry.user.id): return
        
        webhooks = await channel.webhooks()
        for wh in webhooks:
            if wh.user.id == entry.user.id or wh.id == entry.target.id:
                await wh.delete(reason="91 Guard: İllegal Webhook")
                
        await safe_punish(guild, entry.user, "ban", "Webhook İstismarı")
        embed = discord.Embed(title="⚓ Webhook İmha Edildi!", color=discord.Color.red())
        embed.add_field(name="Oluşturan", value=entry.user.mention)
        await send_log(guild, embed)

# --- 5. SPAM & GHOST PING KORUMASI ---
@bot.event
async def on_message(message: discord.Message):
    if not message.guild or message.author.bot or is_safe(message.author.id):
        await bot.process_commands(message)
        return

    user_id = message.author.id
    current_time = time.time()
    
    if user_id not in cache.msg_history:
        cache.msg_history[user_id] = []
    cache.msg_history[user_id] = [t for t in cache.msg_history[user_id] if current_time - t < SPAM_TIME_WINDOW]
    cache.msg_history[user_id].append(current_time)
    
    if len(cache.msg_history[user_id]) > SPAM_MESSAGE_LIMIT:
        await message.channel.purge(limit=5, check=lambda m: m.author.id == user_id)
        await message.author.timeout(discord.utils.utcnow() + asyncio.timedelta(minutes=15), reason="91 Guard: Flood")
        return

    if re.search(r'(https?://)?(www\.)?(discord\.(gg|io|me|li)|discordapp\.com/invite)/.+', message.content) or ".com" in message.content:
        await message.delete()
        await message.channel.send(f"{message.author.mention}, reklam yasaktır.", delete_after=5)
        return

    if len(message.mentions) > 4 or message.mention_everyone:
        await message.delete()
        await message.author.timeout(discord.utils.utcnow() + asyncio.timedelta(hours=1), reason="91 Guard: Toplu Etiket")
        return

    await bot.process_commands(message)

@bot.event
async def on_message_delete(message: discord.Message):
    """Hayalet Etiket (Ghost Ping) Yakalayıcı"""
    if message.author.bot or not message.mentions: return
    
    embed = discord.Embed(title="👻 Ghost Ping Yakalandı!", color=discord.Color.purple())
    embed.add_field(name="Kullanıcı", value=message.author.mention, inline=True)
    embed.add_field(name="Kanal", value=message.channel.mention, inline=True)
    embed.add_field(name="Silinen Mesaj", value=message.content[:1024] or "Bilinmiyor", inline=False)
    await send_log(message.guild, embed)

# ==========================================
# VERİTABANI YEDEKLEME (BACKUP SİSTEMİ)
# ==========================================
@tasks.loop(hours=6)
async def auto_backup_loop():
    for guild in bot.guilds:
        cursor.execute("DELETE FROM backups WHERE type='role' OR type='channel'")
        for role in guild.roles:
            if not role.is_default():
                cursor.execute("INSERT INTO backups VALUES (?, ?, ?, ?)", ("role", role.id, role.name, str(role.permissions.value)))
        for channel in guild.channels:
            cursor.execute("INSERT INTO backups VALUES (?, ?, ?, ?)", ("channel", channel.id, channel.name, str(channel.category_id or 0)))
        conn.commit()
    print("[SİSTEM] 91 Guard Veritabanı yedeği alındı.")

# ==========================================
# YÖNETİM KOMUTLARI
# ==========================================
@bot.command()
async def lockdown(ctx):
    """Acil durumda tüm kanalları kitler."""
    if ctx.author.id != OWNER_ID: return
    
    await ctx.send("🚨 **LOCKDOWN PROTOKOLÜ BAŞLATILDI!** Tüm kanallar kilitleniyor...")
    for channel in ctx.guild.text_channels:
        try:
            await channel.set_permissions(ctx.guild.default_role, send_messages=False)
        except:
            pass
    await ctx.send("✅ Sunucu başarıyla karantinaya alındı.")

@bot.command()
async def whitelist_add(ctx, member: discord.Member):
    if ctx.author.id != OWNER_ID: return
    try:
        cursor.execute("INSERT INTO whitelist VALUES (?)", (member.id,))
        conn.commit()
        await ctx.send(f"✅ {member.mention} 91 Guard Bypass listesine eklendi.")
    except sqlite3.IntegrityError:
        await ctx.send("❌ Kullanıcı zaten listede.")

@bot.command()
async def whitelist_remove(ctx, member: discord.Member):
    if ctx.author.id != OWNER_ID: return
    cursor.execute("DELETE FROM whitelist WHERE user_id = ?", (member.id,))
    conn.commit()
    await ctx.send(f"❌ {member.mention} bypass listesinden çıkarıldı.")

bot.run(TOKEN)