"""SQLite store + rules engine + state machine.
States: DRAFT -> (PENDING_APPROVAL -> APPROVED | REJECTED) -> COMMITTED -> UNDONE
The backend is the source of truth: the model cannot bypass these checks."""
import sqlite3, json, time, uuid, difflib, os, re
DB = os.getenv("DB_PATH", "vanikhata.db")
SEED_V = "4"  # bump to force a clean reseed of an older database file

SEED_CUSTOMERS = [("C101", "Prakash Gowda", 1180, 1500, ""), ("C102", "Meenakshi Iyer", 240, 800, ""),
                  ("C103", "Farhan Sheikh", 0, 1000, ""), ("C104", "Shobha Patil", 610, 700, ""),
                  ("C105", "Prakash Naik", 90, 600, "")]  # second Prakash: demos the "which one?" guardrail
SEED_ITEMS = [  # key, price, unit, stock, spoken aliases (Hinglish / Tamil / Marathi, Roman and native script)
    ("chawal", 62, "kg", 60, "chawal,rice,arisi,tandul,bhaat,sonamasoori,चावल,तांदूळ,அரிசி"),
    ("toordal", 168, "kg", 28, "toordal,toor dal,tur dal,turdal,tuvar,arhar,thuvaram paruppu,paruppu,dal,daal,तूर डाळ,अरहर,துவரம் பருப்பு"),
    ("tel", 142, "litre", 18, "tel,oil,sunflower,ennai,तेल,எண்ணெய்"),
    ("gur", 70, "kg", 45, "gur,gud,jaggery,bella,vellam,गुळ,गूड,வெல்லம்"),
    ("coffee", 95, "packet", 35, "coffee,kaapi,kapi,filter coffee,कॉफी,காபி")]

def db():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row; return c

def _drop(c):
    for t in ("customers", "inventory", "drafts", "ledger", "audit", "payments"): c.execute(f"drop table if exists {t}")

def init():
    c = db(); c.execute("create table if not exists meta(k text primary key, v text)")
    v = c.execute("select v from meta where k='seed'").fetchone()
    if not v or v[0] != SEED_V: _drop(c)
    c.executescript("""
    create table if not exists customers(id text primary key, name text, due real, lim real, phone text default '');
    create table if not exists inventory(item text primary key, price real, unit text, stock real, aliases text default '');
    create table if not exists drafts(id text primary key, customer_id text, items text, total real, state text, reason text, ts real);
    create table if not exists ledger(id text primary key, draft_id text, customer_id text, amount real, items text, ts real, undone int default 0);
    create table if not exists payments(id text primary key, customer_id text, amount real, ts real);
    create table if not exists audit(ts real, action text, detail text);
    create table if not exists guards(ts real, kind text);  -- proof tab; survives demo reset
    create table if not exists latency(ts real, ms real);""")
    if not c.execute("select 1 from customers").fetchone():
        c.executemany("insert into customers values(?,?,?,?,?)", SEED_CUSTOMERS)
        c.executemany("insert into inventory values(?,?,?,?,?)", SEED_ITEMS)
    c.execute("insert or replace into meta values('seed',?)", (SEED_V,)); c.commit(); c.close()

def reset():
    c = db(); _drop(c); c.commit(); c.close(); init()

def guard(c, kind): c.execute("insert into guards values(?,?)", (time.time(), kind))

def log(c, a, d): c.execute("insert into audit values(?,?,?)", (time.time(), a, json.dumps(d)))

def resolve_item(c, name):
    n = str(name).lower().strip(); table = {}
    for r in c.execute("select item, aliases from inventory"):
        table[r["item"]] = r["item"]
        for a in (r["aliases"] or "").split(","):
            if a.strip(): table[a.strip().lower()] = r["item"]
    if n in table: return table[n]
    m = difflib.get_close_matches(n, table.keys(), n=1, cutoff=0.8)
    return table[m[0]] if m else None

def _name(n):
    n = n.lower().strip()
    for suf in (" ko", " ku", " la", " ला"):  # Hindi / Tamil / Marathi "to"
        if n.endswith(suf): n = n[:-len(suf)].strip()
    return n

def find_customer(name):
    n = _name(name); out = []
    if not n: return out
    for r in db().execute("select * from customers"):
        nm = r["name"].lower(); sm = lambda t: difflib.SequenceMatcher(None, n, t).ratio()
        if nm.startswith(n) or sm(nm) >= 0.85 or any(t.startswith(n) or sm(t) >= 0.85 for t in nm.split()):
            out.append({"id": r["id"], "name": r["name"], "due": r["due"], "limit": r["lim"]})
    return out

def check_stock(item, qty):
    c = db(); key = resolve_item(c, item); r = c.execute("select * from inventory where item=?", (key,)).fetchone() if key else None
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
        key = resolve_item(c, it.get("item", "")); qty = float(it.get("qty", 0))
        inv = c.execute("select * from inventory where item=?", (key,)).fetchone() if key else None
        if not inv: return {"error": f"unknown item {it.get('item')}"}
        if qty <= 0: return {"error": "quantity must be positive"}
        if qty > inv["stock"]: guard(c, "low_stock"); c.commit(); return {"error": f"low stock: only {inv['stock']} {inv['unit']} of {key}"}
        lines.append({"item": key, "qty": qty, "unit": inv["unit"], "amount": round(qty * inv["price"], 2)})
    total = round(sum(l["amount"] for l in lines), 2); why = []
    if u["due"] + total > u["lim"]: why.append(f"new balance {u['due'] + total:.0f} exceeds limit {u['lim']:.0f}")
    if total > 2000: why.append("large order")
    if c.execute("select 1 from ledger where customer_id=? and amount=? and ts>? and undone=0", (cid, total, time.time() - 120)).fetchone():
        why.append("possible duplicate order")
    for w in why: guard(c, "over_limit" if "exceeds" in w else "large_order" if "large" in w else "duplicate")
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

# ---- shop management (used by the Khata tab) ----
def add_customer(name, phone="", limit=500):
    name = " ".join(str(name).split()); phone = re.sub(r"\D", "", str(phone or ""))[-10:] if phone else ""
    if len(name) < 2: return {"error": "Enter the customer's name."}
    if phone and len(phone) != 10: return {"error": "Phone must be 10 digits, or leave it empty."}
    try: limit = float(limit)
    except (TypeError, ValueError): return {"error": "Credit limit must be a number."}
    if not 0 < limit <= 100000: return {"error": "Credit limit must be between 1 and 1,00,000."}
    c = db()
    if c.execute("select 1 from customers where lower(name)=?", (name.lower(),)).fetchone(): return {"error": f"{name} already has an account."}
    n = c.execute("select coalesce(max(cast(substr(id,2) as integer)),100) from customers").fetchone()[0] + 1; cid = f"C{n}"
    c.execute("insert into customers values(?,?,?,?,?)", (cid, name, 0, limit, phone)); log(c, "create_customer", {"id": cid, "name": name}); c.commit()
    return {"id": cid, "name": name}

def add_item(item, unit, price, stock):
    name = " ".join(str(item).lower().split()); key = name.replace(" ", ""); unit = str(unit).strip().lower()
    try: price, stock = float(price), float(stock)
    except (TypeError, ValueError): return {"error": "Price and stock must be numbers."}
    if len(key) < 2 or not unit: return {"error": "Enter the item name and unit."}
    if price <= 0 or stock < 0: return {"error": "Price must be above 0 and stock cannot be negative."}
    c = db()
    if resolve_item(c, key) or resolve_item(c, name): return {"error": f"{name} already exists. Use Restock."}
    c.execute("insert into inventory values(?,?,?,?,?)", (key, price, unit, stock, ",".join({key, name}))); log(c, "add_item", {"item": key}); c.commit()
    return {"id": key}

def restock(item, qty):
    c = db(); key = resolve_item(c, item)
    try: qty = float(qty)
    except (TypeError, ValueError): return {"error": "Quantity must be a number."}
    if not key: return {"error": "Unknown item."}
    if qty <= 0: return {"error": "Quantity must be above 0."}
    c.execute("update inventory set stock=stock+? where item=?", (qty, key)); log(c, "restock", {"item": key, "qty": qty}); c.commit(); return {"id": key}

def receive_payment(cid, amount):
    c = db(); u = c.execute("select * from customers where id=?", (cid,)).fetchone()
    try: amount = float(amount)
    except (TypeError, ValueError): return {"error": "Amount must be a number."}
    if not u: return {"error": "Unknown customer."}
    if amount <= 0: return {"error": "Amount must be above 0."}
    if amount > u["due"]: return {"error": f"{u['name']} owes only ₹{u['due']:g}."}
    pid = "P" + uuid.uuid4().hex[:5]
    c.execute("update customers set due=due-? where id=?", (amount, cid)); c.execute("insert into payments values(?,?,?,?)", (pid, cid, amount, time.time()))
    log(c, "payment", {"customer": cid, "amount": amount}); c.commit(); return {"id": pid}

def add_latency(ms):
    try: ms = float(ms)
    except (TypeError, ValueError): return {"error": "bad value"}
    if not 0 < ms < 60000: return {"error": "out of range"}
    c = db(); c.execute("insert into latency values(?,?)", (time.time(), ms)); c.commit(); return {"ok": True}

def proof():
    c = db(); lat = sorted(r[0] for r in c.execute("select ms from latency"))
    pct = lambda p: round(lat[min(len(lat) - 1, int(p * (len(lat) - 1) + 0.5))]) if lat else None
    return {"n": len(lat), "p50": pct(0.5), "p95": pct(0.95), "under_1s": sum(1 for x in lat if x < 1000),
            "guards": {r["kind"]: r["n"] for r in c.execute("select kind, count(*) n from guards group by kind")},
            "bills_saved": c.execute("select count(*) from ledger where undone=0").fetchone()[0]}

def snapshot():
    c = db(); rows = lambda q, *a: [dict(r) for r in c.execute(q, a)]
    return {"customers": rows("select id,name,due,lim,phone from customers order by rowid"), "inventory": rows("select item,price,unit,stock from inventory order by rowid"),
            "ledger": rows("select l.id,l.amount,l.ts,l.undone,c.name,l.items from ledger l join customers c on c.id=l.customer_id order by l.ts desc limit 8"),
            "audit": rows("select ts,action,detail from audit order by ts desc limit 14")}

def day_summary():
    c = db(); since = time.time() - 86400
    r = c.execute("select count(*) n, coalesce(sum(amount),0) s from ledger where undone=0 and ts>?", (since,)).fetchone()
    p = c.execute("select coalesce(sum(amount),0) s from payments where ts>?", (since,)).fetchone()
    return {"udhaar_entries_today": r["n"], "udhaar_given_today_rs": r["s"], "payments_received_today_rs": p["s"],
            "owes_most": [{"name": x["name"], "due": x["due"]} for x in c.execute("select name,due from customers where due>0 order by due desc limit 3")],
            "restock": [x["item"] for x in c.execute("select item from inventory where stock<25")]}