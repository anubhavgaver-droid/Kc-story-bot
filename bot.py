import asyncio, hashlib, hmac, json
from urllib.parse import parse_qsl
from aiohttp import web
from pyrogram import Client, idle
from pyrogram.types import BotCommand, BotCommandScopeChat
from pyrogram.types import BotCommand, BotCommandScopeChat
from config import *
from db import db, user, log

app = Client("kcbot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN,
             plugins=dict(root="plugins"), in_memory=True)
routes = web.RouteTableDef()
posters = {}

@routes.get("/")
async def home(_):
    return web.FileResponse("web/index.html")

@routes.get("/api/stories")
async def stories(_):
    out = []
    async for s in db.stories.find().sort("_id", -1):
        count, files = set(), 0
        async for e in db.episodes.find({"story": s["_id"]}):
            count.update(e["numbers"])
            files += 1
        sales = await db.users.count_documents({"owned": s["_id"]})
        out.append({"id": s["_id"], "name": s["name"], "status": s["status"],
                    "category": s["category"], "platform": s.get("platform", ""), "language": s.get("language", ""), "price": s["price"],
                    "about": s["about"], "episodes": len(count), "files": files, "sales": sales})
    return web.json_response({"bot": app.me.username, "stories": out})

async def load_poster(sid):
    if sid not in posters:
        s = await db.stories.find_one({"_id": sid})
        if not s:
            raise web.HTTPNotFound()
        data = await app.download_media(s["poster"], in_memory=True)
        posters[sid] = bytes(data.getbuffer())
    return posters[sid]

async def warm():
    async for s in db.stories.find().sort("_id", -1).limit(30):
        try:
            await load_poster(s["_id"])
        except Exception as e:
            print("Poster error:", e)

@routes.get(r"/poster/{id:\d+}")
async def poster(req):
    body = await load_poster(int(req.match_info["id"]))
    return web.Response(body=body, content_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

@routes.post("/api/me")
async def me(req):
    data = dict(parse_qsl(await req.text()))
    sign = data.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(key, check.encode(), hashlib.sha256).hexdigest(), sign):
        raise web.HTTPForbidden()
    u = await user(json.loads(data["user"])["id"])
    return web.json_response({"owned": u.get("owned", []), "saved": u.get("saved", [])})

async def set_commands():
    basic = [BotCommand("start", "Main menu"), BotCommand("saved", "Saved stories"),
             BotCommand("stop", "Stop sending"), BotCommand("help", "How to use")]
    await app.set_bot_commands(basic)
    for admin_id in ADMINS:
        try:
            await app.set_bot_commands(basic + [BotCommand("admin", "Admin panel")],
                                       scope=BotCommandScopeChat(admin_id))
        except Exception as e:
            print("Command menu error:", e)

async def main():
    server = web.Application()
    server.add_routes(routes)
    runner = web.AppRunner(server)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    await app.start()
    users = [BotCommand("start", "Home"), BotCommand("saved", "Saved stories"),
             BotCommand("stop", "Stop delivery"), BotCommand("help", "How to use")]
    await app.set_bot_commands(users)
    for admin_id in ADMINS:
        try:
            await app.set_bot_commands(users + [BotCommand("admin", "Admin panel")],
                                       scope=BotCommandScopeChat(chat_id=admin_id))
        except Exception as e:
            print("Command menu error:", e)
    await set_commands()
    await log(app, "♻️ Bot restarted successfully")
    warmer = asyncio.create_task(warm())
    await idle()
    await app.stop()

if __name__ == "__main__":
    app.run(main())
