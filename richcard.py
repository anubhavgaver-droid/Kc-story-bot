from html import escape
import aiohttp
from config import BOT_TOKEN, FREE

async def api(method, **data):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=data, timeout=aiohttp.ClientTimeout(total=20)) as r:
            result = await r.json()
    if not result.get("ok"):
        raise RuntimeError(result.get("description"))
    return result["result"]

def keyboard(s, saved, owned):
    def b(text, data, style):
        return {"text": text, "callback_data": data, "style": style}
    sid = s["_id"]
    row = [b("✅ Saved (tap to remove)", f"unsave:{sid}", "danger") if saved else b("💾 Save", f"save:{sid}", "primary")]
    if not owned:
        row.append(b(f"🔓 Buy ₹{s['price']}", f"buy:{sid}", "success"))
    return {"inline_keyboard": [[b("📤 Send All", f"all:{sid}", "success"),
                                 b("🔢 Select Range", f"ranges:{sid}", "primary")], row]}

def body(s, episodes, owned, poster):
    rows = [("🏷 Platform", s.get("platform", "-")), ("📂 Category", s["category"]),
            ("🌐 Language", s.get("language", "-")), ("📌 Status", s["status"]),
            ("🔢 Episodes", episodes), ("💰 Price", f"₹{s['price']}")]
    table = "".join(f"<tr><td>{k}</td><td><b>{escape(str(v))}</b></td></tr>" for k, v in rows)
    image = f'<img src="{escape(poster)}"/>' if poster else ""
    access = "✅ Full access" if owned else f"🎁 Episodes 1-{FREE} are free"
    return (f"{image}<h3>🎧 {escape(s['name'])}</h3><table bordered striped>{table}</table>"
            f"<details><summary>📖 Description</summary><p>{escape(s['about'])}</p></details>"
            f"<blockquote>{access}</blockquote>")
