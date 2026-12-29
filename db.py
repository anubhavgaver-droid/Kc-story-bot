from motor.motor_asyncio import AsyncIOMotorClient
from config import MONGO_URL

db = AsyncIOMotorClient(MONGO_URL).kcstory

async def settings():
    base = {"protect": True, "delete": 0, "fsub": 0, "fsublink": "", "channels": []}
    base.update(await db.settings.find_one({"_id": 1}) or {})
    return base

async def set_value(key, value):
    await db.settings.update_one({"_id": 1}, {"$set": {key: value}}, upsert=True)

async def user(uid):
    return await db.users.find_one({"_id": uid}) or {"_id": uid, "owned": [], "saved": []}

async def next_id():
    # ID कभी दोबारा इस्तेमाल नहीं होगा, delete के बाद भी
    highest = 0
    last = await db.stories.find_one(sort=[("_id", -1)])
    if last:
        highest = last["_id"]
    async for u in db.users.find():
        highest = max([highest, *u.get("owned", []), *u.get("saved", [])])
    counter = await db.counters.find_one({"_id": "story"})
    new = max(highest, counter["value"] if counter else 0) + 1
    await db.counters.update_one({"_id": "story"}, {"$set": {"value": new}}, upsert=True)
    return new

async def log(client, text):
    channel = (await settings()).get("log")
    if channel:
        try:
            await client.send_message(channel, text)
        except Exception as e:
            print("Log error:", e)
