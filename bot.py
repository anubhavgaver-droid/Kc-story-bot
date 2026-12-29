import asyncio, hashlib, hmac, io, json, re, time
from urllib.parse import parse_qsl
from aiohttp import web
from pyrogram import Client, idle
from pyrogram.types import BotCommand, BotCommandScopeChat
from pyrogram.types import BotCommand, BotCommandScopeChat
from config import *
from db import db, user, log, settings
from plugins.payments import create_order, verify, submit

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
                    "v": hashlib.md5(s["poster"].encode()).hexdigest()[:10], "category": s["category"], "platform": s.get("platform", ""), "language": s.get("language", ""), "price": s["price"],
                    "about": s["about"], "episodes": len(count), "files": files, "sales": sales})
    return web.json_response({"bot": app.me.username, "stories": out})

async def load_poster(sid):
    s = await db.stories.find_one({"_id": sid})
    if not s:
        raise web.HTTPNotFound()
    key = s["poster"]  # cache पोस्टर के हिसाब से, ID के हिसाब से नहीं
    if key not in posters:
        data = await app.download_media(key, in_memory=True)
        posters[key] = bytes(data.getbuffer())
    return posters[key]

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

def tg_user(req):
    data = dict(parse_qsl(req.headers.get("X-Init", "")))
    sign = data.pop("hash", "")
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    good = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(good, sign) or time.time() - int(data.get("auth_date", 0)) > 86400:
        raise web.HTTPForbidden()
    return json.loads(data["user"])["id"]

@routes.post("/api/me")
async def me(req):
    u = await user(tg_user(req))
    return web.json_response({"owned": u.get("owned", []), "saved": u.get("saved", [])})

@routes.post("/api/order")
async def order(req):
    uid, body = tg_user(req), await req.json()
    try:
        new, cfg = await create_order(uid, [int(x) for x in body["stories"]][:50], body["mode"])
    except ValueError as e:
        return web.json_response({"error": str(e)})
    return web.json_response({"total": new["price"], "upi": cfg["upi"], "qr": bool(cfg.get("qr"))})

@routes.get("/qr")
async def qr(_):
    cfg = await settings()
    if not cfg.get("qr"):
        raise web.HTTPNotFound()
    data = await app.download_media(cfg["qr"], in_memory=True)
    return web.Response(body=bytes(data.getbuffer()), content_type="image/jpeg")

@routes.post("/api/verify")
async def check(req):
    uid, utr = tg_user(req), str((await req.json()).get("utr", "")).strip()
    if not re.fullmatch(r"\d{12}", utr):
        return web.json_response({"ok": False, "text": "Enter the 12 digit UTR number."})
    ok, text = await verify(app, uid, utr)
    return web.json_response({"ok": ok, "text": text})

@routes.post("/api/shot")
async def shot(req):
    uid = tg_user(req)
    photo = io.BytesIO(await req.read())
    photo.name = "payment.jpg"
    try:
        ok = await submit(app, uid, photo)
    except Exception:
        ok = False
    return web.json_response({"ok": ok, "text": "Screenshot sent. Wait for approval." if ok else "Could not send. Try again."})

async def main():
    server = web.Application(client_max_size=8 * 1024 * 1024)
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
    await log(app, "♻️ Bot restarted successfully")
    warmer = asyncio.create_task(warm())
    await idle()
    await app.stop()

if __name__ == "__main__":
    app.run(main())
