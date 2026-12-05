import asyncio, json, os, time, uuid
from pathlib import Path
from fastapi import FastAPI, WebSocket, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types
from . import store, tools, telegram

# AI Studio: set GOOGLE_API_KEY. Vertex AI (uses Cloud credits): GOOGLE_GENAI_USE_VERTEXAI=true + GOOGLE_CLOUD_PROJECT + GOOGLE_CLOUD_LOCATION.
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-live")
PROMPT = """You are VaniKhata, a voice helper at a kirana shop counter. Users speak Hinglish, Tanglish or Marathi mix, often with noise.
Reply in the user's language, ONE short sentence at a time. Use these tools; never invent customers, prices or totals.
Flow: find_customer -> check_stock for each item -> get_credit_status -> create_draft -> read back the bill (items, total in rupees) and wait for a clear yes.
A spoken correction ('nahi nahi, 3 packet') only re-calls create_draft with the corrected items; it never touches the ledger.
If create_draft returns needs_approval=true, call request_approval, tell the user you are waiting for the owner, and do not commit until the state is APPROVED
(you will get a [system] message when the owner decides; you may also call get_approval_status). If REJECTED, tell the user and stop.
Call commit_transaction ONLY after the user said yes (user_confirmed=true), then confirm by voice. 'Undo last' -> undo_last.
If audio is unclear or a name/quantity is uncertain, ask 'dobara boliye'. If two customers match, ask which one. Never guess.
If find_customer returns no match, say that this customer has no account yet and ask the owner to tap 'Create account' on screen; never guess another customer or create one yourself. After a [system] message that a new customer was created, call find_customer again and continue the order.
If the user says a customer paid money back ('Meenakshi ne 200 diye'), find the customer, read back name and amount, and after a yes call record_payment. If asked how much a customer owes, call get_credit_status and answer in one sentence. If two customers share a first name (two Prakash), ask which one by surname.\nWhen calling tools always write item and customer names in Roman letters, even if the user speaks Hindi, Marathi or Tamil. Never invent a draft id: use only ids returned by tools."""

def make_cfg():
    """Built per session so the prompt lists the shop's current items and customers (helps with names and new accounts)."""
    s = store.snapshot(); hint = f"\nItems in stock: {', '.join(i['item'] for i in s['inventory'])}. Known customers: {', '.join(c['name'] for c in s['customers'])}."
    return types.LiveConnectConfig(response_modalities=["AUDIO"], system_instruction=PROMPT + hint, tools=[types.Tool(function_declarations=tools.DECLS)],
                                   input_audio_transcription=types.AudioTranscriptionConfig(), output_audio_transcription=types.AudioTranscriptionConfig())
store.init(); CFG = make_cfg()  # CFG kept for eval/run_eval.py
_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in ("1", "true")
client = genai.Client() if _vertex else genai.Client(http_options={"api_version": "v1beta"})
MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "6")); MAX_SECONDS = int(os.getenv("MAX_SESSION_SECONDS", "240"))  # protects the Cloud credits on a public link
app = FastAPI(); subs: dict = {}

async def on_decision(did, ok):
    v = store.decide(did, ok)
    if v:
        sid = tools.DRAFT_SID.get(did)
        for k, q in list(subs.items()):
            if sid is None or k == sid: q.put_nowait(v)

@app.on_event("startup")
async def _start():
    if telegram.TOKEN: asyncio.create_task(telegram.poll(on_decision))

@app.post("/api/decide/{did}/{ok}")  # demo fallback when Telegram is not set up
async def decide(did: str, ok: int): await on_decision(did, bool(ok)); return {"ok": True}

@app.post("/api/resend/{did}")  # re-sends the approval request to the Telegram this reviewer linked
async def resend(did: str, sid: str = ""):
    v = store.draft_state(did)
    if "error" in v or v["state"] != "PENDING_APPROVAL" or sid not in telegram.links: return {"ok": False}
    tools.DRAFT_SID[did] = sid
    return {"ok": await telegram.send(tools.approval_text(v, v["reason"]), did, telegram.links[sid])}

@app.post("/api/reset")  # puts the demo data back so every reviewer starts clean
def reset(): store.reset(); return {"ok": True}

# ---- shop management endpoints used by the Khata tab ----
async def _manage(req: Request, fn):
    try: b = await req.json()
    except Exception: b = {}
    r = fn(b)
    return JSONResponse(r, status_code=400 if "error" in r else 200)

@app.post("/api/customers")
async def new_customer(req: Request): return await _manage(req, lambda b: store.add_customer(b.get("name", ""), b.get("phone", ""), b.get("limit", 500)))
@app.post("/api/items")
async def new_item(req: Request): return await _manage(req, lambda b: store.add_item(b.get("item", ""), b.get("unit", ""), b.get("price"), b.get("stock")))
@app.post("/api/restock")
async def restock(req: Request): return await _manage(req, lambda b: store.restock(b.get("item", ""), b.get("qty")))
@app.post("/api/payments")
async def payment(req: Request): return await _manage(req, lambda b: store.receive_payment(b.get("customer_id", ""), b.get("amount")))

@app.post("/api/latency")
async def latency(req: Request): return await _manage(req, lambda b: store.add_latency(b.get("ms")))

@app.get("/api/proof")
def proof(): return store.proof()

@app.get("/api/state")
def state(sid: str = ""): return {**store.snapshot(), "telegram": bool(telegram.TOKEN), "bot": telegram.BOT, "linked": sid in telegram.links, "model": MODEL}

@app.get("/api/health")
def health(): return {"ok": True, "model": MODEL}

@app.websocket("/ws")
async def ws(sock: WebSocket):
    sid = sock.query_params.get("sid") or uuid.uuid4().hex[:6]; busy = sid not in subs and len(subs) >= MAX_SESSIONS; await sock.accept(); q = asyncio.Queue(); t0 = time.time()
    J = lambda o: sock.send_text(json.dumps(o))
    ev = lambda kind, label: J({"type": "event", "t": round(time.time() - t0, 1), "kind": kind, "label": label})
    async def push_draft(v):
        if v and "id" in v: await J({"type": "draft", "draft": v})
    if busy: await ev("warn", "The demo is busy right now. Try again in a minute."); await sock.close(); return
    subs[sid] = q
    try:
        async with client.aio.live.connect(model=MODEL, config=make_cfg()) as s:
            await ev("auto", "Live session open")
            async def up():
                while True:
                    m = await sock.receive()
                    if m["type"] == "websocket.disconnect": return
                    if m.get("bytes"): await s.send_realtime_input(audio=types.Blob(data=m["bytes"], mime_type="audio/pcm;rate=16000")); continue
                    t = json.loads(m["text"]) if m.get("text") else {}
                    if t.get("type") == "summary":
                        await ev("auto", "day_summary: sales, udhaar due, restock")
                        await s.send_realtime_input(text="[system] End-of-day data: " + json.dumps(store.day_summary(), ensure_ascii=False) + ". Speak a short 3-sentence summary to the owner in Hinglish: udhaar given today, payments received, who owes most, what to restock.")
                    elif t.get("type") == "note" and str(t.get("text", "")).startswith("[system] New customer"):
                        await ev("auto", "New customer account created"); await s.send_realtime_input(text=str(t["text"])[:200])
                    elif t.get("type") == "undo":
                        v = await tools.run("undo_last", {}); await ev("warn" if "error" in v else "auto", "undo_last: " + v.get("error", "reversed ledger + stock")); await push_draft(v)
                        if "error" not in v: await s.send_realtime_input(text="[system] The user pressed Undo; last transaction was reversed. Confirm in one short sentence.")
            async def down():
                while True:
                    async for msg in s.receive():
                        sc = msg.server_content
                        if sc:
                            if sc.interrupted: await J({"type": "interrupted"}); await ev("warn", "User interrupted (barge-in)")
                            if sc.model_turn:
                                for p in sc.model_turn.parts:
                                    if p.inline_data: await sock.send_bytes(p.inline_data.data)
                            if sc.input_transcription and sc.input_transcription.text: await J({"type": "transcript", "who": "user", "text": sc.input_transcription.text})
                            if sc.output_transcription and sc.output_transcription.text: await J({"type": "transcript", "who": "agent", "text": sc.output_transcription.text})
                        if msg.tool_call:
                            out = []
                            for fc in msg.tool_call.function_calls:
                                a = dict(fc.args or {}); res = await tools.run(fc.name, a, sid)
                                kind = "warn" if "error" in res else ("human" if fc.name == "request_approval" else "auto")
                                await ev(kind, f"{fc.name}({json.dumps(a, ensure_ascii=False)[:70]}) -> " + (res.get("error") or res.get("state") or ("%d match" % len(res["matches"]) if "matches" in res else "ok")))
                                await push_draft(res if "lines" in res else None)
                                out.append(types.FunctionResponse(id=fc.id, name=fc.name, response=res))
                            await s.send_tool_response(function_responses=out)
            async def fwd():
                while True:
                    v = await q.get(); ok = v["state"] == "APPROVED"
                    await ev("human", f"HUMAN: owner {'approved' if ok else 'rejected'} {v['id']}"); await push_draft(v)
                    await s.send_realtime_input(text=f"[system] Owner {'APPROVED' if ok else 'REJECTED'} draft {v['id']}. " + ("Tell the user and commit." if ok else "Tell the user; stop."))
            tasks = [asyncio.create_task(f()) for f in (up, down, fwd)]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED, timeout=MAX_SECONDS)
            if not done: await ev("warn", "Session limit reached to protect the demo budget. Tap Mic to start again.")
            for t in tasks: t.cancel()
    except Exception as e:
        try: await ev("warn", f"Session error: {str(e)[:120]}")
        except Exception: pass
    finally:
        if subs.get(sid) is q: subs.pop(sid, None)

dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if dist.exists(): app.mount("/", StaticFiles(directory=dist, html=True), name="web")