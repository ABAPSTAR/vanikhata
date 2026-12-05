from google.genai import types
from . import store, telegram

def S(t, **p): return types.Schema(type=t, **p)
STR, NUM = "STRING", "NUMBER"
def fn(name, desc, props=None, req=None):
    kw = dict(name=name, description=desc, parameters=S("OBJECT", properties=props, required=req or []) if props else None)
    # gemini-3.8-live defaults to async (NON_BLOCKING) tool calls; our workflow is strictly sequential, so ask for BLOCKING.
    if hasattr(types, "Behavior"): kw["behavior"] = types.Behavior.BLOCKING
    return types.FunctionDeclaration(**kw)
ITEMS = S("ARRAY", items=S("OBJECT", properties={"item": S(STR), "qty": S(NUM)}, required=["item", "qty"]))
DECLS = [
    fn("find_customer", "Fuzzy-match a spoken customer name. Returns all matches; ask the user if more than one.", {"name": S(STR)}, ["name"]),
    fn("check_stock", "Check stock for an item and quantity.", {"item": S(STR), "qty": S(NUM)}, ["item", "qty"]),
    fn("get_credit_status", "Get due and credit limit for a customer id. Also use it to answer 'how much does X owe'.", {"customer_id": S(STR)}, ["customer_id"]),
    fn("create_draft", "Create (or replace, for a spoken correction) the DRAFT bill. Never writes the ledger.", {"customer_id": S(STR), "items": ITEMS}, ["customer_id", "items"]),
    fn("request_approval", "Send the draft to the owner on Telegram when needs_approval is true.", {"draft_id": S(STR), "why": S(STR)}, ["draft_id", "why"]),
    fn("get_approval_status", "Check the state of a draft (PENDING_APPROVAL, APPROVED, REJECTED...).", {"draft_id": S(STR)}, ["draft_id"]),
    fn("commit_transaction", "Commit ledger + stock + receipt. Only after the user said yes to the read-back.", {"draft_id": S(STR), "user_confirmed": S("BOOLEAN")}, ["draft_id", "user_confirmed"]),
    fn("record_payment", "Record money a customer paid back against their udhaar. Read the amount and name back first; call only after the user said yes.", {"customer_id": S(STR), "amount": S(NUM), "user_confirmed": S("BOOLEAN")}, ["customer_id", "amount", "user_confirmed"]),
    fn("undo_last", "Reverse the last committed transaction (ledger and stock)."),
]

DRAFT_SID = {}  # draft id -> browser session that created it, so approvals go back to the right screen

def approval_text(v, why):
    return (f"Approval needed\n{v['customer']['name']} ({v['customer']['id']}) wants udhaar Rs {v['total']:g}\n"
            f"Current due Rs {v['customer']['due']:g}, limit Rs {v['customer']['limit']:g}\n"
            f"New balance Rs {v['new_balance']:g}\nReason: {why}")

async def run(name, a, sid=None):
    if name == "find_customer": return {"matches": store.find_customer(a["name"])}
    if name == "check_stock": return store.check_stock(a["item"], float(a["qty"]))
    if name == "get_credit_status": return store.credit_status(a["customer_id"])
    if name == "create_draft":
        v = store.create_draft(a["customer_id"], [dict(i) for i in a["items"]])
        if "id" in v: DRAFT_SID[v["id"]] = sid
        return v
    if name == "request_approval":
        v = store.set_pending(a["draft_id"])
        if "error" in v: return v
        sent = await telegram.send(approval_text(v, a["why"]), a["draft_id"], telegram.links.get(sid))
        return {**v, "telegram_sent": sent, "note": "Tell the user you are waiting for the owner."}
    if name == "get_approval_status": return store.draft_state(a["draft_id"])
    if name == "commit_transaction":
        v = store.commit(a["draft_id"], bool(a.get("user_confirmed")))
        if "receipt" in v: await telegram.send("Receipt: " + v["receipt"])
        return v
    if name == "record_payment":
        if not a.get("user_confirmed"): return {"error": "user has not said yes after the read-back"}
        r = store.receive_payment(a["customer_id"], a["amount"])
        if "error" in r: return r
        c = store.credit_status(a["customer_id"]); await telegram.send(f"Payment received: {c['name']} paid Rs {float(a['amount']):g}. Due now Rs {c['due']:g}")
        return {**r, "name": c["name"], "due_now": c["due"]}
    if name == "undo_last":
        v = store.undo_last()
        if "id" in v: await telegram.send(f"Undone: draft {v['id']} for {v['customer']['name']}, Rs {v['total']:g} reversed")
        return v
    return {"error": f"unknown tool {name}"}