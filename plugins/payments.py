import asyncio, email, imaplib, re, time
from email.utils import parseaddr, parsedate_to_datetime
from pyrogram import Client, filters
from pyrogram.errors import MessageNotModified
from pyrogram.types import InlineKeyboardMarkup as KB, InlineKeyboardButton as B
from pymongo.errors import DuplicateKeyError
from config import ADMINS, sc
from db import db, settings, log

admin = filters.private & filters.user(ADMINS)

@Client.on_callback_query(filters.regex(r"^buy:"))
async def choose(_, q):
    sid = q.data.split(":")[1]
    await q.message.reply(sc("choose your payment method"), reply_markup=KB([[
        B("⚡ Automatic", callback_data=f"pay:auto:{sid}"),
        B("🧾 Manual", callback_data=f"pay:manual:{sid}")]]))
    await q.answer()

@Client.on_callback_query(filters.regex(r"^pay:"))
async def pay(_, q):
    _, mode, sid = q.data.split(":")
    s, cfg = await db.stories.find_one({"_id": int(sid)}), await settings()
    if not s or not cfg.get("upi"):
        return await q.answer("Payment is not set up yet", show_alert=True)
    if not cfg.get(mode, True):
        return await q.answer("This method is turned off", show_alert=True)
    if mode == "auto" and not all(cfg.get(k) for k in ("email", "apppass", "sender")):
        return await q.answer("Automatic is not available. Choose Manual.", show_alert=True)
    await db.orders.update_one({"_id": q.from_user.id}, {"$set": {
        "story": s["_id"], "price": s["price"], "mode": mode, "time": time.time()}}, upsert=True)
    ask = "send your 12 digit utr number" if mode == "auto" else "send payment screenshot"
    text = f"Pay ₹{s['price']} to `{cfg['upi']}`\n\n" + sc(ask)
    if cfg.get("qr"):
        await q.message.reply_photo(cfg["qr"], caption=text)
    else:
        await q.message.reply(text)
    await q.answer()

def check_mail(cfg, utr, price, since):
    box = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30)
    try:
        box.login(cfg["email"], cfg["apppass"])
        box.select("INBOX", readonly=True)
        day = time.strftime("%d-%b-%Y", time.gmtime(since - 86400))
        _, data = box.search(None, "FROM", f'"{cfg["sender"]}"', "SINCE", day)
        for num in reversed(data[0].split()[-30:]):
            _, raw = box.fetch(num, "(RFC822)")
            msg = email.message_from_bytes(raw[0][1])
            if parseaddr(msg["From"])[1].lower() != cfg["sender"].lower():
                continue
            # नकली email रोकने के लिए Gmail की अपनी जाँच
            auth = (msg.get_all("Authentication-Results") or [""])[0]
            if not auth.strip().startswith("mx.google.com") or "dmarc=pass" not in auth:
                continue
            if parsedate_to_datetime(msg["Date"]).timestamp() < since - 1800:
                continue
            body = " ".join((p.get_payload(decode=True) or b"").decode(errors="ignore")
                            for p in msg.walk() if p.get_content_maintype() == "text")
            body = re.sub(r"<[^>]+>|\s+", " ", body)
            amount = re.search(r"(?:₹|\bRs\.?|\bINR)\s*([\d,]+(?:\.\d+)?)", body, re.I)
            if (re.search(rf"(?<!\d){utr}(?!\d)", body) and amount
                    and float(amount[1].replace(",", "")) == price
                    and re.search(r"credited|received", body, re.I)):
                return True
        return False
    finally:
        box.logout()

async def unlock(client, uid, sid, how):
    await log(client, f"🔓 Story {sid} unlocked for {uid} ({how} payment)")
    await db.users.update_one({"_id": uid}, {"$addToSet": {"owned": sid}}, upsert=True)
    await db.orders.delete_one({"_id": uid})

@Client.on_message(filters.private & filters.regex(r"^\s*\d{12}\s*$"), group=-2)
async def utr_entry(_, m):
    uid, utr = m.from_user.id, m.text.strip()
    order = await db.orders.find_one({"_id": uid, "mode": "auto"})
    if not order:
        return
    wait = await m.reply("🔎 " + sc("verifying payment, please wait"))
    if await db.utrs.find_one({"_id": utr}):
        await wait.edit_text("❌ " + sc("this utr is already used"))
    else:
        try:
            ok = await asyncio.to_thread(check_mail, await settings(), utr, order["price"], order["time"])
            if ok:
                await db.utrs.insert_one({"_id": utr, "user": uid})
                await unlock(m._client, uid, order["story"], "automatic")
                await wait.edit_text("✅ " + sc("payment verified. story unlocked. send episode numbers."))
            else:
                await wait.edit_text("⌛ " + sc("payment not found. send utr again after 2 minutes, or use manual."))
        except DuplicateKeyError:
            await wait.edit_text("❌ " + sc("this utr is already used"))
        except MessageNotModified:
            pass
        except Exception as e:
            await wait.edit_text(sc("verification failed. please use manual."))
            for a in ADMINS:
                await m._client.send_message(a, f"Gmail error: {type(e).__name__}")
    m.stop_propagation()

@Client.on_message(filters.private & filters.photo, group=1)
async def screenshot(c, m):
    order = await db.orders.find_one({"_id": m.from_user.id, "mode": "manual"})
    if not order:
        return
    data = f"{m.from_user.id}:{order['story']}"
    buttons = KB([[B("✅ Approve", callback_data=f"ok:{data}"), B("❌ Reject", callback_data=f"no:{data}")]])
    for a in ADMINS:
        await c.send_photo(a, m.photo.file_id, reply_markup=buttons,
                           caption=f"{m.from_user.mention}\nStory {order['story']} ₹{order['price']}")
    await m.reply(sc("screenshot sent. please wait for approval."))

@Client.on_callback_query(filters.regex(r"^(ok|no):") & filters.user(ADMINS))
async def review(c, q):
    action, uid, sid = q.data.split(":")
    if not await db.orders.find_one({"_id": int(uid), "story": int(sid)}):
        return await q.answer("Already handled")
    if action == "ok":
        await unlock(c, int(uid), int(sid), "manual")
        await c.send_message(int(uid), "✅ " + sc("payment approved. story unlocked."))
    else:
        await db.orders.delete_one({"_id": int(uid)})
        await log(c, f"❌ Payment rejected: user {uid}, story {sid}")
        await c.send_message(int(uid), "❌ " + sc("payment rejected"))
    await q.edit_message_caption(q.message.caption + ("\n✅ Approved" if action == "ok" else "\n❌ Rejected"))
