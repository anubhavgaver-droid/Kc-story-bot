import asyncio, difflib, hashlib, re, time
from pyrogram import Client, filters
from pyrogram.errors import FloodWait, UserNotParticipant
from pyrogram.types import InlineKeyboardMarkup as KB, InlineKeyboardButton as B, WebAppInfo
from config import URL, FREE, ADMINS, sc
from db import db, settings, user, log
from richcard import api, keyboard, body

stop = set()
busy = set()

async def joined(c, m):
    s = await settings()
    if not s["fsub"]:
        return True
    try:
        await c.get_chat_member(s["fsub"], m.from_user.id)
        return True
    except UserNotParticipant:
        await m.reply(sc("join our channel first, then try again"),
                      reply_markup=KB([[B("Join Channel", url=s["fsublink"])]]))
        return False

def pyro_keys(markup):
    return KB([[B(x["text"], callback_data=x["callback_data"]) for x in row] for row in markup["inline_keyboard"]])

async def card(m, s, uid):
    me = await user(uid)
    owned = s["_id"] in me.get("owned", [])
    total = set()
    async for e in db.episodes.find({"story": s["_id"]}):
        total.update(e["numbers"])
    keys = keyboard(s, s["_id"] in me.get("saved", []), owned)
    poster = f"{URL}/poster/{s['_id']}?v={hashlib.md5(s['poster'].encode()).hexdigest()[:10]}" if URL else ""
    try:
        await api("sendRichMessage", chat_id=m.chat.id, reply_markup=keys,
                  rich_message={"html": body(s, len(total), owned, poster)})
    except Exception as e:  # rich message न जाए तो साधारण card भेजो
        print("Rich card error:", e)
        await m.reply_photo(s["poster"], caption=f"🎧 **{s['name']}**\n{len(total)} episodes • ₹{s['price']}\n\n{s['about'][:200]}",
                            reply_markup=pyro_keys(keys))

@Client.on_message(filters.command("start") & filters.private)
async def start(c, m):
    new = await db.users.update_one({"_id": m.from_user.id}, {"$setOnInsert": {"owned": [], "saved": []}}, upsert=True)
    if new.upserted_id:
        await log(c, f"👤 New user: {m.from_user.mention} ({m.from_user.id})")
    if not await joined(c, m):
        return
    if len(m.command) > 1:
        for sid in re.findall(r"\d+", m.command[1]):
            s = await db.stories.find_one({"_id": int(sid)})
            if s:
                await card(m, s, m.from_user.id)
        return
    from plugins.menu import main_menu
    await m.reply(f"🎧 **{sc('welcome to kc story seller bot')}**\n\n👋 {m.from_user.mention}\n"
                  + sc(f"first {FREE} episodes of every story are free. send a story name to search."),
                  reply_markup=main_menu(m.from_user.id))

@Client.on_message(filters.command("saved") & filters.private)
async def saved(_, m):
    ids = (await user(m.from_user.id)).get("saved", [])
    names = [s["name"] async for s in db.stories.find({"_id": {"$in": ids}})]
    await m.reply("\n".join(names) or sc("nothing saved yet"))

@Client.on_message(filters.command("stop") & filters.private)
async def halt(_, m):
    stop.add(m.from_user.id)
    await m.reply(sc("stopping"))

@Client.on_callback_query(filters.regex(r"^(save|unsave):"))
async def buttons(c, q):
    action, sid = q.data.split(":")
    sid, uid = int(sid), q.from_user.id
    op = "$addToSet" if action == "save" else "$pull"
    await db.users.update_one({"_id": uid}, {op: {"saved": sid}}, upsert=True)
    await q.answer("Saved ✅" if action == "save" else "Removed from saved")
    s = await db.stories.find_one({"_id": sid})
    if s and q.message:  # बटन तुरंत बदलो
        keys = keyboard(s, action == "save", sid in (await user(uid)).get("owned", []))
        try:
            await api("editMessageReplyMarkup", chat_id=uid, message_id=q.message.id, reply_markup=keys)
        except Exception as e:
            print("Button update error:", e)

@Client.on_callback_query(filters.regex(r"^all:"))
async def send_all(c, q):
    await q.answer()
    sid = int(q.data.split(":")[1])
    u = await user(q.from_user.id)
    files = [e async for e in db.episodes.find({"story": sid})]
    await deliver(c, None, q.from_user.id, u, sid, files)

@Client.on_callback_query(filters.regex(r"^ranges:"))
async def ranges(c, q):
    await q.answer()
    sid = int(q.data.split(":")[1])
    last = 0
    async for e in db.episodes.find({"story": sid}):
        last = max(last, max(e["numbers"]))
    if not last:
        return await c.send_message(q.from_user.id, sc("no episodes yet"))
    size = max(50, (last // 60 // 50 + 1) * 50)
    b = [B(f"{a}-{min(a + size - 1, last)}", callback_data=f"rng:{sid}:{a}:{min(a + size - 1, last)}")
         for a in range(1, last + 1, size)]
    await c.send_message(q.from_user.id, sc("choose a range, or type one like 5-20"),
                          reply_markup=KB([b[i:i + 3] for i in range(0, len(b), 3)]))
    await db.users.update_one({"_id": q.from_user.id}, {"$set": {"current": sid, "until": time.time() + 600}}, upsert=True)

@Client.on_callback_query(filters.regex(r"^rng:"))
async def send_range(c, q):
    await q.answer()
    sid, a, z = map(int, q.data.split(":")[1:])
    files = [e async for e in db.episodes.find({"story": sid, "numbers": {"$in": list(range(a, z + 1))}})]
    await deliver(c, None, q.from_user.id, await user(q.from_user.id), sid, files)

@Client.on_message(filters.command("help") & filters.private)
async def help_(_, m):
    await m.reply(sc("send a story name to search. send episode numbers like 3 or 1-10 to get episodes.")
                  + "\n\n/start - Home\n/saved - Saved stories\n/stop - Stop delivery")

async def remove_later(msg, minutes):
    await asyncio.sleep(minutes * 60)
    await msg.delete()

@Client.on_message(filters.text & filters.private & ~filters.regex("^/"))
async def text(c, m):
    if not await joined(c, m):
        return
    uid, t = m.from_user.id, m.text.strip()
    if not re.fullmatch(r"[\d\s,\-]+", t):
        all_stories = {s["name"].lower(): s async for s in db.stories.find()}
        hits = [n for n in all_stories if t.lower() in n] or difflib.get_close_matches(t.lower(), all_stories, 3, 0.5)
        for n in hits[:3]:
            await card(m, all_stories[n], uid)
        if not hits:
            await m.reply(sc("story not found"))
        return
    u = await user(uid)
    sid = u.get("current")
    if not sid or u.get("until", 0) < time.time():
        return await m.reply(sc("open a story and tap select range first"))
    if uid in busy:
        return await m.reply(sc("please wait, or send /stop"))
    wanted = set()
    for a, b in re.findall(r"(\d+)(?:\s*-\s*(\d+))?", t):
        wanted.update(range(int(a), min(int(b or a), int(a) + 2000) + 1))
    files = [e async for e in db.episodes.find({"story": sid, "numbers": {"$in": list(wanted)}})]
    await deliver(c, m, uid, u, sid, files)

async def deliver(c, m, uid, u, sid, files):
    if uid in busy:
        return await c.send_message(uid, sc("please wait, or send /stop"))
    files.sort(key=lambda e: e["numbers"][0])
    if sid not in u.get("owned", []):
        locked = [e for e in files if e["numbers"][-1] > FREE]
        files = [e for e in files if e not in locked]
        if locked:
            await c.send_message(uid, "🔒 " + sc("some episodes are locked. buy the full story."))
    if not files:
        return
    s = await settings()
    busy.add(uid)
    stop.discard(uid)
    status = await c.send_message(uid, "⏳ " + sc("please wait"))
    try:
        for i, e in enumerate(files):
            if uid in stop:
                break
            if i % 10 == 0:
                await status.edit_text(f"📤 {sc('sending')} {i + 1}/{len(files)}")
            while True:
                try:
                    msg = await c.send_cached_media(uid, e["file_id"], caption=e["title"], protect_content=s["protect"])
                    break
                except FloodWait as f:
                    await asyncio.sleep(f.value)
            if s["delete"]:
                asyncio.create_task(remove_later(msg, s["delete"]))
            await asyncio.sleep(1)
        await status.edit_text("✅ " + sc("delivery finished"))
    finally:
        busy.discard(uid)
