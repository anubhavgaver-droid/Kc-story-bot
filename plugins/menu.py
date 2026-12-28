from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup as KB, InlineKeyboardButton as B, WebAppInfo
from config import URL, ADMINS, sc
from db import db, user
from plugins.user import card

def b(text, data):
    return B(text, callback_data=data)

def main_menu(uid):
    rows = [[B("📱 " + sc("open mini app"), web_app=WebAppInfo(url=URL))]] if URL else []
    rows += [[b("📚 " + sc("all stories"), "m:all"), b("💾 " + sc("saved"), "m:saved")],
             [b("🔓 " + sc("my stories"), "m:owned"), b("❓ " + sc("help"), "m:help")]]
    if uid in ADMINS:
        rows.append([b("⚙️ " + sc("admin panel"), "ad:p:home")])
    return KB(rows)

HELP = sc("send a story name to search it. open a card, then send episode numbers like 3 or 1-10. send /stop to stop sending.")

@Client.on_message(filters.command("help") & filters.private)
async def help_command(_, m):
    await m.reply(HELP, reply_markup=main_menu(m.from_user.id))

@Client.on_callback_query(filters.regex("^m:"))
async def menu_press(_, q):
    action, uid = q.data.split(":")[1], q.from_user.id
    await q.answer()
    if action == "help":
        return await q.message.reply(HELP)
    query = {}
    if action != "all":
        query = {"_id": {"$in": (await user(uid)).get(action, [])}}
    rows = [[b(f"🎧 {s['name']}", f"open:{s['_id']}")] async for s in db.stories.find(query).sort("_id", -1).limit(50)]
    await q.message.reply(sc("choose a story") if rows else sc("nothing here yet"),
                          reply_markup=KB(rows) if rows else None)

@Client.on_callback_query(filters.regex("^open:"))
async def open_story(_, q):
    await q.answer()
    s = await db.stories.find_one({"_id": int(q.data.split(":")[1])})
    if s:
        await card(q.message, s, q.from_user.id)
