import re
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup as KB, InlineKeyboardButton as B
from db import db

def clean(text):
    return " " + " ".join(re.sub(r"[^\w\u0900-\u097F]+", " ", text.lower()).split()) + " "

# ग्रुप में तभी जवाब दो जब मैसेज में कहानी का पूरा नाम हो, वरना चुप रहो
@Client.on_message(filters.group & filters.text & ~filters.via_bot)
async def group_search(c, m):
    text, sent = clean(m.text), 0
    async for s in db.stories.find():
        if clean(s["name"]) not in text:
            continue
        link = f"https://t.me/{c.me.username}?start=s_{s['_id']}"
        await m.reply_photo(
            s["poster"],
            caption=f"🎧 **{s['name']}**\n\n🏷 Platform: {s.get('platform', 'Not set')}\n📂 Category: {s['category']}\n"
                    f"🌐 Language: {s.get('language', 'Not set')}\n📌 Status: {s['status']}\n💰 Price: ₹{s['price']}",
            reply_markup=KB([[B("▶️ Get Story", url=link)]]))
        sent += 1
        if sent == 3:
            break
