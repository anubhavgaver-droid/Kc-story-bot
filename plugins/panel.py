import re
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup as KB, InlineKeyboardButton as B
from config import ADMINS, sc
from db import db, settings, set_value, log
from plugins.admin import form, STEPS, scan, ask

admin = filters.private & filters.user(ADMINS)
want, rf = {}, {}
ASK = {
    "upi": "now send your upi id", "email": "now send the gmail address that receives payment alerts",
    "apppass": "now send the 16 letter gmail app password",
    "sender": "now send the email address that sends payment alerts", "qr": "now send your payment qr photo",
    "delete": "now send auto delete time in minutes. send 0 to turn it off",
    "fsub": "now send: channel_id invite_link. send 0 to turn it off",
    "log": "now send the log channel id. make the bot an admin there first",
    "addch": "now send the database channel id. make the bot an admin there first",
    "delch": "now send the database channel id to remove",
    "delstory": "now send the story id to delete", "grant": "now send: user_id story_id"}

def b(text, data):
    return B(sc(text), callback_data=f"ad:{data}")

async def menu(page):
    s = await settings()
    on = lambda k: "on ✅" if s.get(k, True) else "off ❌"
    if page == "pay":
        rows = [[b(f"auto verify: {on('auto')}", "t:auto"), b(f"manual: {on('manual')}", "t:manual")],
                [b("upi id", "s:upi"), b("qr photo", "s:qr")],
                [b("receiving gmail", "s:email"), b("app password", "s:apppass")],
                [b("payment alert sender", "s:sender")]]
        info = "\n".join(f"{k}: {s.get(k) or 'not set'}" for k in ("upi", "email", "sender"))
        info += "\napp password: " + ("saved" if s.get("apppass") else "not set")
    elif page == "story":
        rows = [[b("add story", "new"), b("story list", "list")],
                [b("delete story", "s:delstory"), b("unlock for user", "s:grant")],
                [b("🔄 refresh story", "refresh")]]
        info = sc("story settings")
    elif page == "bot":
        rows = [[b(f"protection: {on('protect')}", "t:protect"), b("auto delete", "s:delete")],
                [b("force subscribe", "s:fsub"), b("log channel", "s:log")],
                [b("add database", "s:addch"), b("remove database", "s:delch")]]
        info = (f"Auto delete: {s['delete']} min\nForce sub: {s['fsub'] or 'off'}\n"
                f"Log channel: {s.get('log') or 'not set'}\nDatabases: {s['channels'] or 'none'}")
    else:
        return sc("admin panel"), KB([[b("stories", "p:story")], [b("payments", "p:pay")],
                                      [b("bot settings", "p:bot")]])
    return info, KB(rows + [[b("back", "p:home")]])

@Client.on_message(filters.command("admin") & admin)
async def open_panel(_, m):
    want.pop(m.from_user.id, None)
    form.pop(m.from_user.id, None)
    text, kb = await menu("home")
    await m.reply(text, reply_markup=kb)

@Client.on_callback_query(filters.regex("^ad:") & filters.user(ADMINS))
async def press(_, q):
    _, action, *arg = q.data.split(":")
    uid, arg = q.from_user.id, arg[0] if arg else ""
    want.pop(uid, None)
    form.pop(uid, None)
    rf.pop(uid, None)
    await q.answer()
    if action == "refresh":
        rf[uid] = []
        return await q.message.reply(sc("send the story id"), reply_markup=KB([[b("cancel", "p:home")]]))
    if action == "s":
        want[uid] = arg
        await q.message.reply(sc(ASK[arg]), reply_markup=KB([[b("cancel", "p:home")]]))
    elif action == "new":
        form[uid] = {}
        await ask(q.message, uid)
    elif action == "list":
        rows = [f"{s['_id']}. {s['name']} ({s['status']}) ₹{s['price']}" async for s in db.stories.find()]
        await q.message.reply("\n".join(rows)[:4000] or sc("no stories yet"))
    else:
        if action == "t":
            await set_value(arg, not (await settings()).get(arg, True))
            arg = "bot" if arg == "protect" else "pay"
        text, kb = await menu(arg)
        await q.message.edit_text(text, reply_markup=kb)

async def waiting(_, __, m):
    return bool(m.from_user and m.from_user.id in want and not (m.text or "").startswith("/"))

@Client.on_message(admin & filters.create(waiting), group=-3)
async def receive(c, m):
    key, value = want[m.from_user.id], (m.text or "").strip()
    try:
        if key == "qr":
            await set_value("qr", m.photo.file_id)
        elif not value:
            raise ValueError("send text")
        elif key == "delete":
            await set_value(key, max(0, int(value)))
        elif key == "fsub":
            cid, *link = value.split()
            if int(cid) and not link:
                raise ValueError("invite link missing")
            await set_value("fsub", int(cid))
            await set_value("fsublink", link[0] if link else "")
        elif key in ("log", "addch"):
            cid = int(value)
            await (await c.send_message(cid, "Connected ✅")).delete()
            old = (await settings())["channels"]
            await set_value("log" if key == "log" else "channels",
                            cid if key == "log" else list(set(old + [cid])))
        elif key == "delch":
            old = (await settings())["channels"]
            await set_value("channels", [x for x in old if x != int(value)])
        elif key == "delstory":
            await db.stories.delete_one({"_id": int(value)})
            await db.episodes.delete_many({"story": int(value)})
            await db.users.update_many({}, {"$pull": {"owned": int(value), "saved": int(value)}})
            await log(c, f"🗑 Story {value} deleted")
        elif key == "grant":
            uid, sid = map(int, value.split())
            await db.users.update_one({"_id": uid}, {"$addToSet": {"owned": sid}}, upsert=True)
            await log(c, f"🔓 Story {sid} unlocked for {uid} by admin")
        else:
            if key == "apppass":
                value = value.replace(" ", "")
                await m.delete()
            await set_value(key, value)
        want.pop(m.from_user.id)
        await m.reply(sc("saved successfully"), quote=False, reply_markup=KB([[b("admin panel", "p:home")]]))
    except Exception as e:
        await m.reply(sc("invalid value, please send it again") + f"\n({type(e).__name__})", quote=False)
    m.stop_propagation()

async def refreshing(_, __, m):
    return bool(m.from_user and m.from_user.id in rf and not (m.text or "").startswith("/"))

@Client.on_message(admin & filters.create(refreshing), group=-4)
async def refresh(c, m):
    uid = m.from_user.id
    data, text = rf[uid], (m.text or "").strip()
    link = re.search(r"t\.me/c/(\d+)/(?:\d+/)?(\d+)", text)
    if not data:
        if text.isdigit() and await db.stories.find_one({"_id": int(text)}):
            data.append(int(text))
            await m.reply(sc("forward the first file of this story from the database channel, or send its link"))
        else:
            await m.reply(sc("story not found, send a valid story id"))
    else:
        if m.forward_from_chat:
            point = (m.forward_from_chat.id, m.forward_from_message_id)
        else:
            point = (int("-100" + link[1]), int(link[2])) if link else None
        if not point or point[0] not in (await settings())["channels"]:
            await m.reply(sc("this is not from your database channel, try again"))
        else:
            data.append(point)
            if len(data) == 2:
                await m.reply(sc("now forward the last file, or send its link"))
            else:
                sid, (cid, first), (cid2, last) = rf.pop(uid)
                if cid != cid2:
                    await m.reply(sc("both files must be from the same channel"))
                else:
                    status = await m.reply("⏳ " + sc("refreshing, please wait"))
                    ids = list(range(min(first, last), max(first, last) + 1))
                    await status.edit_text(await scan(c, cid, sid, ids, replace=True))
    m.stop_propagation()
