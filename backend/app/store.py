"""SQLite store + rules engine + state machine.
States: DRAFT -> (PENDING_APPROVAL -> APPROVED | REJECTED) -> COMMITTED -> UNDONE
The backend is the source of truth: the model cannot bypass these checks."""
import sqlite3, json, time, uuid, difflib, os
DB = os.getenv("DB_PATH", "vanikhata.db")
ALIAS = {"chini": "chini", "cheeni": "chini", "sugar": "chini", "sakkar": "chini", "shakkar": "chini", "sakar": "chini", "sakhar": "chini", "seeni": "chini",
         "namak": "namak", "salt": "namak", "uppu": "namak", "meeth": "namak", "mith": "namak", "meet": "namak",
         "atta": "atta", "aata": "atta", "wheat": "atta", "flour": "atta", "peeth": "atta", "maavu": "atta",
         "dal": "dal", "daal": "dal", "dhal": "dal", "paruppu": "dal",
         "tel": "tel", "oil": "tel", "ennai": "tel",
         "चीनी": "chini", "शक्कर": "chini", "साखर": "chini", "सक्कर": "chini", "சர்க்கரை": "chini", "சீனி": "chini",
         "नमक": "namak", "मीठ": "namak", "உப்பு": "namak",
         "आटा": "atta", "पीठ": "atta", "கோதுமை மாவு": "atta", "மாவு": "atta",
         "दाल": "dal", "डाळ": "dal", "பருப்பு": "dal",
         "तेल": "tel", "எண்ணெய்": "tel"}
NAME_ALIAS = {"रमेश": "ramesh", "ரமேஷ்": "ramesh", "सुरेश": "suresh", "சுரேஷ்": "suresh",
              "मुरुगन": "murugan", "मुरुगण": "murugan", "முருகன்": "murugan",
              "लक्ष्मी": "lakshmi", "लक्षमी": "lakshmi", "லக்ஷ்மி": "lakshmi", "லட்சுமி": "lakshmi", "laxmi": "lakshmi"}

def _name(n):
    n = n.lower().strip()
    for suf in ("ला", "ko", "ku", "la"):  # Marathi / Hindi / Tamil "to"
        if n.endswith(suf) and n[:-len(suf)].strip() in NAME_ALIAS | {k: 1 for k in ("ramesh", "suresh", "murugan", "lakshmi")}:
            n = n[:-len(suf)].strip(); break
    return NAME_ALIAS.get(n, n)

def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; return c

def init():
    c = db()
    c.executescript("""
    create table if not exists customers(id text primary key, name text, due real, lim real);
    create table if not exists inventory(item text primary key, price real, unit text, stock real);
    create table if not exists drafts(id text primary key, customer_id text, items text, total real, state text, reason text, ts real);
    create table if not exists ledger(id text primary key, draft_id text, customer_id text, amount real, items text, ts real, undone int default 0);
    create table if not exists audit(ts real, action text, detail text);""")
    if not c.execute("select 1 from customers").fetchone():
        c.executemany("insert into customers values(?,?,?,?)", [("C012", "Ramesh", 320, 500), ("C021", "Suresh", 100, 1000),
                      ("C030", "Murugan", 50, 400), ("C041", "Lakshmi", 0, 600)])
        c.executemany("insert into inventory values(?,?,?,?)", [("chini", 44, "kg", 50), ("namak", 28, "packet", 40),
                      ("atta", 40, "kg", 80), ("dal", 120, "kg", 30), ("tel", 150, "litre", 20)])
    c.commit(); c.close()

def log(c, a, d): c.execute("insert into audit values(?,?,?)", (time.time(), a, json.dumps(d)))

def find_customer(name):
    n = _name(name); out = []
    for r in db().execute("select * from customers"):
        nm = r["name"].lower()
        if nm.startswith(n) or difflib.SequenceMatcher(None, n, nm).ratio() >= 0.85:
            out.append({"id": r["id"], "name": r["name"], "due": r["due"], "limit": r["lim"]})
    return out

def check_stock(item, qty):
    key = ALIAS.get(item.lower().strip())
    r = db().execute("select * from inventory where item=?", (key,)).fetchone() if key else None
    if not r: return {"error": f"unknown item {item}"}
    return {"item": key, "available": r["stock"], "unit": r["unit"], "price": r["price"], "ok": r["stock"] >= qty}

def credit_status(cid):
    r = db().execute("select * from customers where id=?", (cid,)).fetchone()
    return {"error": "unknown customer"} if not r else {"id": cid, "name": r["name"], "due": r["due"], "limit": r["lim"], "headroom": r["lim"] - r["due"]}

def view(c, did):
    d = c.execute("select * from drafts where id=?", (did,)).fetchone()
    if not d: return None
    u = c.execute("select * from customers where id=?", (d["customer_id"],)).fetchone()
    return {"id": d["id"], "state": d["state"], "customer": {"id": u["id"], "name": u["name"], "due": u["due"], "limit": u["lim"]},
            "lines": json.loads(d["items"]), "total": d["total"], "new_balance": u["due"] if d["state"] == "COMMITTED" else u["due"] + d["total"],
            "needs_approval": bool(d["reason"]), "reason": d["reason"]}

def create_draft(cid, items):
    c = db(); u = c.execute("select * from customers where id=?", (cid,)).fetchone()
    if not u: return {"error": "unknown customer"}
    lines = []
    for it in items:
        key = ALIAS.get(str(it.get("item", "")).lower().strip()); qty = float(it.get("qty", 0))
        inv = c.execute("select * from inventory where item=?", (key,)).fetchone() if key else None
        if not inv: return {"error": f"unknown item {it.get('item')}"}
        if qty <= 0: return {"error": "quantity must be positive"}
        if qty > inv["stock"]: return {"error": f"low stock: only {inv['stock']} {inv['unit']} of {key}"}
        lines.append({"item": key, "qty": qty, "unit": inv["unit"], "amount": round(qty * inv["price"], 2)})
    total = round(sum(l["amount"] for l in lines), 2); why = []
    if u["due"] + total > u["lim"]: why.append(f"new balance {u['due'] + total:.0f} exceeds limit {u['lim']:.0f}")
    if total > 2000: why.append("large order")
    if c.execute("select 1 from ledger where customer_id=? and amount=? and ts>? and undone=0", (cid, total, time.time() - 120)).fetchone():
        why.append("possible duplicate order")
    c.execute("update drafts set state='REPLACED' where customer_id=? and state in ('DRAFT','PENDING_APPROVAL','APPROVED')", (cid,))
    did = "D" + uuid.uuid4().hex[:5]
    c.execute("insert into drafts values(?,?,?,?,?,?,?)", (did, cid, json.dumps(lines), total, "DRAFT", "; ".join(why), time.time()))
    log(c, "create_draft", {"id": did, "total": total}); c.commit(); return view(c, did)

def set_pending(did):
    c = db(); r = c.execute("update drafts set state='PENDING_APPROVAL' where id=? and state='DRAFT'", (did,))
    log(c, "request_approval", {"id": did}); c.commit(); return view(c, did) if r.rowcount else {"error": "draft not in DRAFT state"}

def decide(did, ok):
    c = db(); r = c.execute("update drafts set state=? where id=? and state='PENDING_APPROVAL'", ("APPROVED" if ok else "REJECTED", did))
    log(c, "owner_decision", {"id": did, "approved": ok}); c.commit(); return view(c, did) if r.rowcount else None

def commit(did, confirmed):
    c = db(); d = c.execute("select * from drafts where id=?", (did,)).fetchone()
    if not d: return {"error": "unknown draft"}
    if not confirmed: return {"error": "user has not said yes after the read-back"}
    if not (d["state"] == "APPROVED" or (d["state"] == "DRAFT" and not d["reason"])):
        return {"error": f"cannot commit in state {d['state']}" + (" (owner approval required)" if d["reason"] else "")}
    try:
        with c:  # all or nothing
            for l in json.loads(d["items"]):
                r = c.execute("update inventory set stock=stock-? where item=? and stock>=?", (l["qty"], l["item"], l["qty"]))
                if not r.rowcount: raise ValueError(f"low stock for {l['item']}")
            c.execute("update customers set due=due+? where id=?", (d["total"], d["customer_id"]))
            c.execute("insert into ledger values(?,?,?,?,?,?,0)", ("L" + did[1:], did, d["customer_id"], d["total"], d["items"], time.time()))
            c.execute("update drafts set state='COMMITTED' where id=?", (did,)); log(c, "commit", {"id": did})
    except ValueError as e:
        return {"error": str(e)}
    v = view(c, did); v["receipt"] = f"{v['customer']['name']}: " + ", ".join(f"{l['qty']:g} {l['unit']} {l['item']}" for l in v["lines"]) + f" = Rs {v['total']:g}. Due now Rs {v['new_balance']:g}"
    return v

def undo_last():
    c = db(); r = c.execute("select * from ledger where undone=0 order by ts desc limit 1").fetchone()
    if not r: return {"error": "nothing to undo"}
    with c:
        for l in json.loads(r["items"]): c.execute("update inventory set stock=stock+? where item=?", (l["qty"], l["item"]))
        c.execute("update customers set due=due-? where id=?", (r["amount"], r["customer_id"]))
        c.execute("update ledger set undone=1 where id=?", (r["id"],)); c.execute("update drafts set state='UNDONE' where id=?", (r["draft_id"],))
        log(c, "undo", {"id": r["draft_id"]})
    return view(c, r["draft_id"])

def draft_state(did): return view(db(), did) or {"error": "unknown draft"}


def snapshot():
    c = db(); rows = lambda q, *a: [dict(r) for r in c.execute(q, a)]
    return {"customers": rows("select id,name,due,lim from customers"), "inventory": rows("select item,price,unit,stock from inventory"),
            "ledger": rows("select l.id,l.amount,l.ts,l.undone,c.name,l.items from ledger l join customers c on c.id=l.customer_id order by l.ts desc limit 8"),
            "audit": rows("select ts,action,detail from audit order by ts desc limit 14")}

def day_summary():
    c = db(); r = c.execute("select count(*) n, coalesce(sum(amount),0) s from ledger where undone=0 and ts>?", (time.time() - 86400,)).fetchone()
    return {"udhaar_entries_today": r["n"], "udhaar_given_today_rs": r["s"],
            "owes_most": [{"name": x["name"], "due": x["due"]} for x in c.execute("select name,due from customers where due>0 order by due desc limit 3")],
            "restock": [x["item"] for x in c.execute("select item from inventory where stock<25")]}


def reset():
    c = db(); c.executescript("delete from drafts; delete from ledger; delete from audit; delete from customers; delete from inventory;"); c.commit(); c.close(); init()