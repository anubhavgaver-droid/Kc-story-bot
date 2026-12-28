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
    last = await db.stories.find_one(sort=[("_id", -1)])
    return last["_id"] + 1 if last else 1

async def log(client, text):
    channel = (await settings()).get("log")
    if channel:
        try:
            await client.send_message(channel, text)
        except Exception as e:
            print("Log error:", e)
