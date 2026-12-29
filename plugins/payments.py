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
async def choose(c, q):
    sid = q.data.split(":")[1]
    await c.send_message(q.from_user.id, sc("choose your payment method"), reply_markup=KB([[
        B("⚡ Automatic", callback_data=f"pay:auto:{sid}"),
        B("🧾 Manual", callback_data=f"pay:manual:{sid}")]]))
    await q.answer()

async def create_order(uid, sids, mode):
    cfg = await settings()
    if mode not in ("auto", "manual") or not cfg.get("upi") or not cfg.get(mode, True):
        raise ValueError("This payment method is not available")
    if mode == "auto" and not all(cfg.get(k) for k in ("email", "apppass", "sender")):
        raise ValueError("Automatic is not available. Choose Manual.")
    owned = (await db.users.find_one({"_id": uid}) or {}).get("owned", [])
    items = [s async for s in db.stories.find({"_id": {"$in": sids}}) if s["_id"] not in owned]
    if not items:
        raise ValueError("Nothing to pay for")
    order = {"stories": [s["_id"] for s in items], "price": sum(s["price"] for s in items),
             "mode": mode, "time": time.time()}
    await db.orders.update_one({"_id": uid}, {"$set": order}, upsert=True)
    return order, cfg

@Client.on_callback_query(filters.regex(r"^pay:"))
async def pay(c, q):
    _, mode, sid = q.data.split(":")
    try:
        order, cfg = await create_order(q.from_user.id, [int(sid)], mode)
    except ValueError as e:
        return await q.answer(str(e), show_alert=True)
    ask = "send your 12 digit utr number" if mode == "auto" else "send payment screenshot"
    text = f"Pay ₹{order['price']} to `{cfg['upi']}`\n\n" + sc(ask)
    if cfg.get("qr"):
        await c.send_photo(q.from_user.id, cfg["qr"], caption=text)
    else:
        await c.send_message(q.from_user.id, text)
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

async def unlock(client, uid, sids, how):
    await db.users.update_one({"_id": uid}, {"$addToSet": {"owned": {"$each": sids}}}, upsert=True)
    await db.orders.delete_one({"_id": uid})
    await log(client, f"🔓 Stories {sids} unlocked for {uid} ({how} payment)")

checking = set()

async def verify(client, uid, utr):
    order = await db.orders.find_one({"_id": uid, "mode": "auto"})
    if not order:
        return False, "No pending order. Start the payment again."
    if uid in checking:
        return False, "Already checking, please wait."
    if await db.utrs.find_one({"_id": utr}):
        return False, "This UTR is already used."
    checking.add(uid)
    try:
        if not await asyncio.to_thread(check_mail, await settings(), utr, order["price"], order["time"]):
            return False, "Payment not found. Try again after 2 minutes, or use Manual."
        await db.utrs.insert_one({"_id": utr, "user": uid})
        await unlock(client, uid, order["stories"], "automatic")
        return True, "Payment verified. Stories unlocked."
    except DuplicateKeyError:
        return False, "This UTR is already used."
    except Exception as e:
        for a in ADMINS:
            await client.send_message(a, f"Gmail error: {type(e).__name__}")
        return False, "Verification failed. Please use Manual."
    finally:
        checking.discard(uid)

async def submit(client, uid, photo):
    order = await db.orders.find_one({"_id": uid, "mode": "manual"})
    if not order:
        return False
    data = f"{uid}:{int(order['time'])}"
    buttons = KB([[B("✅ Approve", callback_data=f"ok:{data}"), B("❌ Reject", callback_data=f"no:{data}")]])
    for a in ADMINS:
        if hasattr(photo, "seek"):
            photo.seek(0)
        await client.send_photo(a, photo, reply_markup=buttons,
                                caption=f"User {uid}\nStories {order['stories']}\nAmount ₹{order['price']}")
    return True

@Client.on_message(filters.private & filters.regex(r"^\s*\d{12}\s*$"), group=-2)
async def utr_entry(c, m):
    if not await db.orders.find_one({"_id": m.from_user.id, "mode": "auto"}):
        return
    wait = await m.reply("🔎 " + sc("verifying payment, please wait"))
    ok, text = await verify(c, m.from_user.id, m.text.strip())
    await wait.edit_text(("✅ " if ok else "❌ ") + sc(text))
    m.stop_propagation()

@Client.on_message(filters.private & filters.photo, group=1)
async def screenshot(c, m):
    if await submit(c, m.from_user.id, m.photo.file_id):
        await m.reply(sc("screenshot sent. please wait for approval."))

@Client.on_callback_query(filters.regex(r"^(ok|no):") & filters.user(ADMINS))
async def review(c, q):
    action, uid, token = q.data.split(":")
    order = await db.orders.find_one({"_id": int(uid)})
    if not order or int(order["time"]) != int(token):
        return await q.answer("Old or already handled order")
    if action == "ok":
        await unlock(c, int(uid), order["stories"], "manual")
        await c.send_message(int(uid), "✅ " + sc("payment approved. stories unlocked."))
    else:
        await db.orders.delete_one({"_id": int(uid)})
        await c.send_message(int(uid), "❌ " + sc("payment rejected"))
        await log(c, f"❌ Payment rejected: user {uid}")
    await q.edit_message_caption(q.message.caption + ("\n✅ Approved" if action == "ok" else "\n❌ Rejected"))
