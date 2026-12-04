import os, asyncio, httpx
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", ""); CHAT = os.getenv("TELEGRAM_OWNER_CHAT_ID", "")
API = f"https://api.telegram.org/bot{TOKEN}"
BOT = ""; links = {}  # links: session code -> Telegram chat id of whoever tapped "Link my Telegram"

async def send(text, did=None, chat=None):
    chat = chat or CHAT
    if not (TOKEN and chat): return False
    body = {"chat_id": chat, "text": text}
    if did: body["reply_markup"] = {"inline_keyboard": [[{"text": "Approve", "callback_data": f"ap:{did}"}, {"text": "Reject", "callback_data": f"rj:{did}"}]]}
    async with httpx.AsyncClient(timeout=10) as c: return (await c.post(API + "/sendMessage", json=body)).is_success

async def poll(on_decision):
    """Long-polls Telegram (no webhook needed). Send /start to the bot to see your chat id."""
    global BOT
    offset = 0
    async with httpx.AsyncClient(timeout=40) as c:
        try: BOT = (await c.get(API + "/getMe")).json()["result"]["username"]
        except Exception: pass
        while True:
            try:
                for u in (await c.get(API + "/getUpdates", params={"timeout": 30, "offset": offset})).json().get("result", []):
                    offset = u["update_id"] + 1; cb = u.get("callback_query"); m = u.get("message")
                    if cb:
                        act, did = cb["data"].split(":"); await on_decision(did, act == "ap")
                        await c.post(API + "/answerCallbackQuery", json={"callback_query_id": cb["id"], "text": "Recorded"})
                    elif m and m.get("text", "").startswith("/start"):
                        parts = m["text"].split(); cid = str(m["chat"]["id"])
                        if len(parts) > 1: links[parts[1]] = cid; msg = "Linked. Approval requests from your VaniKhata session now arrive here with Approve and Reject buttons. Go back to the app and say the demo sentence."
                        else: msg = f"VaniKhata bot ready. Your chat id: {cid}"
                        await c.post(API + "/sendMessage", json={"chat_id": cid, "text": msg})
            except Exception: await asyncio.sleep(3)