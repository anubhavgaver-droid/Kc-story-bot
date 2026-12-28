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
STEPS = {"name": "now send story name", "status": "choose the status",
         "category": "choose a category or type a new one", "platform": "choose a platform or type a new name", "language": "send story language", "price": "send price in rupees",
         "about": "send story description", "poster": "send story poster photo"}

async def is_db(_, __, m):
    return m.chat.id in (await settings())["channels"]
db_channel = filters.create(is_db)

CHOICES = {"status": ["Ongoing", "Completed"], "language": ["Hindi", "English"],
           "category": ["Drama", "Thriller", "Horror", "Romance", "Sci-Fi", "Crime"], "platform": []}

async def ask(m, uid):
    step = next(k for k in STEPS if k not in form[uid])
    options = list(CHOICES.get(step, []))
    if step in ("category", "platform", "language"):
        options += [x for x in await db.stories.distinct(step) if x and x not in options]
    form[uid]["_options"] = options[:30]
    buttons = [B(x, callback_data=f"f:{step}:{i}") for i, x in enumerate(options[:30])]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    await m.reply(sc(STEPS[step]), reply_markup=KB(rows + [[B(sc("cancel"), callback_data="ad:p:home")]]))

async def store(c, m, uid, step, value):
    data = form[uid]
    data[step] = value
    if any(k not in data for k in STEPS):
        return await ask(m, uid)
    data.pop("_options", None)
    data["_id"] = await next_id()
    await db.stories.insert_one(data)
    form.pop(uid)
    await log(c, f"📚 New story: {data['name']} (ID {data['_id']})")
    await m.reply(sc("your story is added. now upload episodes in your private database channel.")
                  + f"\n\n`{data['name']}`\nfiles...\n`done`")

async def filling(_, __, m):
    return bool(m.from_user and m.from_user.id in form
                and not (m.text or "").startswith("/"))

@Client.on_message(admin & filters.create(filling), group=-1)
async def answers(c, m):
    uid = m.from_user.id
    step = next(k for k in STEPS if k not in form[uid])
    value = m.photo.file_id if step == "poster" and m.photo else (m.text or "").strip()
    if (not value or (step == "poster" and not m.photo) or (step == "price" and not value.isdigit())
            or (step == "status" and value.lower() not in ("ongoing", "completed"))):
        await ask(m, uid)
    else:
        if step == "price":
            value = int(value)
        elif step == "status":
            value = value.title()
        await store(c, m, uid, step, value)
    m.stop_propagation()

@Client.on_callback_query(filters.regex("^f:") & filters.user(ADMINS))
async def picked(c, q):
    _, step, index = q.data.split(":")
    uid = q.from_user.id
    if uid not in form or step in form[uid]:
        return await q.answer("This button has expired")
    value = form[uid]["_options"][int(index)]
    await q.answer(value)
    await q.message.edit_text(f"✅ {step.title()}: {value}")
    await store(c, q.message, uid, step, value)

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
