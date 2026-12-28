import re
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup as KB, InlineKeyboardButton as B
from config import ADMINS, sc
from db import db, settings, next_id, log

admin = filters.private & filters.user(ADMINS)
form, upload = {}, {}
STEPS = {"name": "now send story name", "status": "send status: ongoing or completed",
         "category": "now send your category name", "price": "send price in rupees",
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

@Client.on_message(filters.channel & db_channel & (filters.audio | filters.document | filters.video | filters.voice))
async def collect(_, m):
    if m.chat.id in upload:
        upload[m.chat.id]["files"].append(m)

@Client.on_message(filters.channel & db_channel & filters.text)
async def control(_, m):
    cid, text = m.chat.id, m.text.strip()
    if text.lower() == "cancel":
        upload.pop(cid, None)
        return await m.reply(sc("cancelled"))
    if text.lower() != "done":
        s = await db.stories.find_one({"name": {"$regex": f"^{re.escape(text)}$", "$options": "i"}})
        if s:
            upload[cid] = {"story": s["_id"], "files": []}
            await m.reply(sc("send files, then type done"))
        return
    job = upload.pop(cid, None)
    if not job:
        return
    used = set()
    async for e in db.episodes.find({"story": job["story"]}):
        used.update(e["numbers"])
    nxt, saved, skipped = max(used, default=0) + 1, [], 0
    for f in sorted(job["files"], key=lambda x: x.id):
        media = f.audio or f.document or f.video or f.voice
        texts = [getattr(media, "title", None), getattr(media, "file_name", None), f.caption]
        nums = []
        for t in texts:
            x = re.search(r"(?:\bep(?:isode)?|एपिसोड|^)[\s.#]*(\d+)(?:\s*(?:-|&|,|और)\s*(\d+))?", t or "", re.I)
            if x:
                a, b = int(x[1]), int(x[2] or x[1])
                nums = list(range(a, (b if a <= b <= a + 5 else a) + 1))
                break
        nums = nums or [nxt]
        nxt = nums[-1] + 1
        if used & set(nums):
            skipped += 1
            continue
        used.update(nums)
        saved.append({"story": job["story"], "numbers": nums, "file_id": media.file_id,
                      "title": next((t for t in texts if t), f"Episode {nums[0]}")})
    if saved:
        await db.episodes.insert_many(saved)
    gap = sorted(set(range(1, max(used, default=0) + 1)) - used)[:20]
    await log(_, f"📤 Story {job['story']}: {len(saved)} files added")
    await m.reply(f"✅ Saved: {len(saved)}\nDuplicate: {skipped}\nMissing: {gap or 'none'}")
