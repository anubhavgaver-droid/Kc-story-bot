import asyncio, hashlib, hmac, json
from urllib.parse import parse_qsl
from aiohttp import web
from pyrogram import Client, idle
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
                    "category": s["category"], "language": s.get("language", ""), "price": s["price"],
                    "about": s["about"], "episodes": len(count), "files": files, "sales": sales})
    return web.json_response({"bot": app.me.username, "stories": out})

@routes.get(r"/poster/{id:\d+}")
async def poster(req):
    sid = int(req.match_info["id"])
    if sid not in posters:
        s = await db.stories.find_one({"_id": sid})
        if not s:
            raise web.HTTPNotFound()
        data = await app.download_media(s["poster"], in_memory=True)
        posters[sid] = bytes(data.getbuffer())
    return web.Response(body=posters[sid], content_type="image/jpeg")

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

async def main():
    server = web.Application()
    server.add_routes(routes)
    runner = web.AppRunner(server)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    await app.start()
    await log(app, "♻️ Bot restarted successfully")
    await idle()
    await app.stop()

if __name__ == "__main__":
    app.run(main())
