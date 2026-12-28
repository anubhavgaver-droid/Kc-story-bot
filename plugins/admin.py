import asyncio, re
from pyrogram.errors import FloodWait
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup as KB, InlineKeyboardButton as B
from config import ADMINS, sc
from db import db, settings, next_id, log

admin = filters.private & filters.user(ADMINS)
form, upload = {}, {}
KEY = re.compile(r"(?:\bep(?:isode)?|एपिसोड)[\s._#-]*(\d+)(?:\s*(?:-|&|,|और)\s*(\d+))?", re.I)
FIRST = re.compile(r"^\s*(\d+)(?:\s*(?:-|&|,|और)\s*(\d+))?")
STEPS = {"name": "now send story name", "status": "send status: ongoing or completed",
         "category": "now send your category name", "language": "send story language", "price": "send price in rupees",
         "about": "send story description", "poster": "send story poster photo"}

async def is_db(_, __, m):
    return m.chat.id in (await settings())["channels"]
db_channel = filters.create(is_db)

async def filling(_, __, m):
    return bool(m.from_user and m.from_user.id in form
                and not (m.text or "").startswith("/"))

@Client.on_message(admin & filters.create(filling), group=-1)
async def answers(_, m):
    data = form[m.from_user.id]
    step = next(k for k in STEPS if k not in data)
    value = m.photo.file_id if step == "poster" and m.photo else (m.text or "").strip()
    bad = (not value or (step == "poster" and not m.photo)
           or (step == "price" and not value.isdigit())
           or (step == "status" and value.lower() not in ("ongoing", "completed")))
    if bad:
        await m.reply(sc(STEPS[step]))
    else:
        data[step] = int(value) if step == "price" else value.title() if step == "status" else value
        left = [k for k in STEPS if k not in data]
        if left:
            await m.reply(sc(STEPS[left[0]]))
        else:
            data["_id"] = await next_id()
            await db.stories.insert_one(data)
            form.pop(m.from_user.id)
            await log(_, f"📚 New story: {data['name']} (ID {data['_id']})")
            await m.reply(sc("your story is added. now upload episodes in your private database channel.")
                          + f"\n\n`{data['name']}`\nfiles...\n`done`")
    m.stop_propagation()

@Client.on_message(filters.channel & db_channel & filters.text)
async def control(c, m):
    cid, text = m.chat.id, m.text.strip()
    if text.lower() == "cancel":
        upload.pop(cid, None)
        return await m.reply(sc("cancelled"))
    if text.lower() != "done":
        s = await db.stories.find_one({"name": {"$regex": f"^{re.escape(text)}$", "$options": "i"}})
        if s:
            upload[cid] = {"story": s["_id"], "start": m.id}
            await m.reply(sc("send all files, wait until they finish uploading, then type done"))
        return
    job = upload.pop(cid, None)
    if not job:
        return
    status = await m.reply("⏳ " + sc("processing, please wait"))
    result = await scan(c, cid, job["story"], list(range(job["start"] + 1, m.id)))
    await status.edit_text(result)

async def scan(c, cid, sid, ids, replace=False):
    # चैनल से start और done के बीच का हर मैसेज दोबारा पढ़ो, ताकि कोई फ़ाइल न छूटे
    messages = []
    for i in range(0, len(ids), 200):
        while True:
            try:
                messages += await c.get_messages(cid, ids[i:i + 200])
                break
            except FloodWait as f:
                await asyncio.sleep(f.value)
        await asyncio.sleep(1)
    used, known = set(), set()
    old = await db.episodes.count_documents({"story": sid})
    async for e in db.episodes.find({"story": 0 if replace else sid}):
        used.update(e["numbers"])
        known.add(e.get("uid"))
    nxt, saved, same, repeated, total = max(used, default=0) + 1, [], 0, set(), 0
    for f in sorted(messages, key=lambda x: x.id):
        media = f.audio or f.document or f.video or f.voice
        if not media:
            continue
        total += 1
        if media.file_unique_id in known:
            same += 1
            continue
        known.add(media.file_unique_id)
        texts = [getattr(media, "title", None), getattr(media, "file_name", None), f.caption]
        nums = []
        for pattern in (KEY, FIRST):
            for t in texts:
                x = pattern.search(t or "")
                if x and not nums:
                    a, b = int(x[1]), int(x[2] or x[1])
                    nums = list(range(a, (b if a <= b <= a + 5 else a) + 1))
        nums = nums or [nxt]
        nxt = nums[-1] + 1
        repeated.update(used & set(nums))
        used.update(nums)
        saved.append({"story": sid, "numbers": nums, "file_id": media.file_id,
                      "uid": media.file_unique_id,
                      "title": next((t for t in texts if t), f"Episode {nums[0]}")})
    if replace:
        if not saved or len(saved) < old:
            return f"❌ Only {len(saved)} files in this range, but {old} are saved. Nothing changed."
        await db.episodes.delete_many({"story": sid})
    if saved:
        await db.episodes.insert_many(saved)
    gap = sorted(set(range(1, max(used, default=0) + 1)) - used)
    await log(c, f"📤 Story {sid}: {len(saved)} files saved")
    return (
        f"✅ Files found: {total}\nSaved: {len(saved)}\nSame file again: {same}\n"
        f"Total episodes: {len(used)}\nRepeated numbers (still saved): {len(repeated)} {sorted(repeated)[:20]}\n"
        f"Missing numbers: {len(gap)} {gap[:30]}")
