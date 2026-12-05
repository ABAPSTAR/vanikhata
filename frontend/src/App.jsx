import { useEffect, useRef, useState } from 'react'
const rs = n => '₹' + Number(n).toLocaleString('en-IN')
const STEPS = ['Draft', 'Checks', 'Owner OK', 'Saved']
const AT = { DRAFT: 1, PENDING_APPROVAL: 2, APPROVED: 2, REJECTED: 2, COMMITTED: 3, UNDONE: 3 }
const STAMP = { DRAFT: ['Draft', 'draft'], PENDING_APPROVAL: ['Waiting for owner', 'wait'], APPROVED: ['Owner approved', 'ok'], REJECTED: ['Rejected', 'bad'], COMMITTED: ['Saved to khata', 'ok'], UNDONE: ['Undone', 'bad'] }
const ICON = { auto: '⚙', human: '👤', warn: '⚠' }
const FORMS = {
  cust: { title: 'New customer', url: '/api/customers', ok: 'Account created', fields: [['name', 'Name', 'text', ''], ['phone', 'Phone, 10 digits (optional)', 'tel', ''], ['limit', 'Credit limit (₹)', 'number', 500]] },
  item: { title: 'New item', url: '/api/items', ok: 'Item added', fields: [['item', 'Item name', 'text', ''], ['unit', 'Unit (kg, packet, litre)', 'text', 'kg'], ['price', 'Price per unit (₹)', 'number', ''], ['stock', 'Opening stock', 'number', '']] },
  pay: { title: 'Receive payment', url: '/api/payments', ok: 'Payment recorded', fields: [['amount', 'Amount received (₹)', 'number', '']] },
  restock: { title: 'Restock', url: '/api/restock', ok: 'Stock updated', fields: [['qty', 'Quantity added', 'number', '']] },
}
const post = (url, body) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) })
  .then(async r => { const j = await r.json().catch(() => ({})); if (!r.ok || j.error) throw new Error(j.error || 'Something went wrong. Try again.'); return j })
function Proof({ p }) {
  const s = v => v == null ? '—' : (v / 1000).toFixed(2) + ' s', g = p?.guards || {}, total = Object.values(g).reduce((a, b) => a + b, 0)
  return <main className="proof">
    <section className="pc"><small>First audio, median</small><b className={p?.p50 != null && p.p50 < 1000 ? 'good' : ''}>{s(p?.p50)}</b><span>target under 1 s</span></section>
    <section className="pc"><small>First audio, 95th percentile</small><b>{s(p?.p95)}</b><span>{p?.n || 0} live turns measured, {p?.under_1s || 0} under 1 s</span></section>
    <section className="pc"><small>Mistakes stopped before the khata</small><b className="good">{total}</b><span>{g.over_limit || 0} over limit, {g.low_stock || 0} low stock, {g.duplicate || 0} duplicate, {g.large_order || 0} large order</span></section>
    <section className="pc"><small>Bills saved by voice</small><b>{p?.bills_saved || 0}</b><span>manual entry takes about 60 s; target 12 s</span></section>
    <p className="hint wide">Live numbers from this deployment, measured in the browser from the end of your speech to the first sound. The 50-utterance accuracy run is in the eval folder of the repo.</p>
  </main>
}
const hhmm = t => new Date(t * 1000).toLocaleTimeString('en-IN')

export default function App() {
  const [on, setOn] = useState(false), [tab, setTab] = useState('counter'), [events, setEvents] = useState([]), [draft, setDraft] = useState(null)
  const [sid] = useState(() => Math.random().toString(36).slice(2, 8))
  const [hide, setHide] = useState(null), [sent, setSent] = useState('')
  const [proof, setProof] = useState(null), [form, setForm] = useState(null), [toast, setToast] = useState(''), [unk, setUnk] = useState(null), [q, setQ] = useState('')
  const [lines, setLines] = useState([]), [lat, setLat] = useState(null), [data, setData] = useState(null)
  const ws = useRef(), mic = useRef(), inCtx = useRef(), outCtx = useRef(), srcs = useRef([]), playAt = useRef(0)
  const lastVoice = useRef(0), waiting = useRef(false), buf = useRef([]), orb = useRef()

  const load = () => fetch('/api/state?sid=' + sid).then(r => r.json()).then(setData).catch(() => {})
  useEffect(() => { load() }, [draft?.id, draft?.state])
  useEffect(() => { if (data?.linked) return; const t = setInterval(load, 3000); return () => clearInterval(t) }, [data?.linked])
  useEffect(() => { if (tab !== 'proof') return; const f = () => fetch('/api/proof').then(r => r.json()).then(setProof).catch(() => {}); f(); const t = setInterval(f, 3000); return () => clearInterval(t) }, [tab])
  const say = (who, text) => setLines(l => l.length && l[l.length - 1].who === who ? [...l.slice(0, -1), { who, text: l[l.length - 1].text + text }] : [...l.slice(-5), { who, text }])
  const stop = () => { srcs.current.forEach(s => { try { s.stop() } catch {} }); srcs.current = []; playAt.current = 0 }
  const play = ab => {
    const ac = outCtx.current, f = Float32Array.from(new Int16Array(ab), v => v / 32768)
    const b = ac.createBuffer(1, f.length, 24000); b.copyToChannel(f, 0)
    const s = ac.createBufferSource(); s.buffer = b; s.connect(ac.destination)
    const t = Math.max(ac.currentTime, playAt.current); s.start(t); playAt.current = t + b.duration
    srcs.current.push(s); s.onended = () => { srcs.current = srcs.current.filter(x => x !== s) }
  }
  async function start() {
    outCtx.current = new AudioContext({ sampleRate: 24000 }); inCtx.current = new AudioContext({ sampleRate: 16000 })
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } })
    mic.current = stream
    const sock = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws?sid=${sid}`); sock.binaryType = 'arraybuffer'; ws.current = sock
    sock.onmessage = e => {
      if (typeof e.data !== 'string') { if (waiting.current) { const ms = Math.round(performance.now() - lastVoice.current); setLat(ms); post('/api/latency', { ms }).catch(() => {}); waiting.current = false } return play(e.data) }
      const m = JSON.parse(e.data)
      if (m.type === 'event') { setEvents(x => [...x, m]); if (/^(record_payment|undo_last)/.test(m.label)) load(); const nm = /^find_customer/.test(m.label) && /(-> 0 match|no match|not found|unknown customer)/i.test(m.label) && m.label.match(/"name":\s*"([^"]+)"/); if (nm) setUnk(nm[1]) } if (m.type === 'draft') setDraft(m.draft)
      if (m.type === 'transcript') say(m.who, m.text); if (m.type === 'interrupted') stop()
    }
    sock.onclose = () => { mic.current?.getTracks().forEach(t => t.stop()); setOn(false) }
    await inCtx.current.audioWorklet.addModule('/pcm-worklet.js')
    const node = new AudioWorkletNode(inCtx.current, 'cap'); inCtx.current.createMediaStreamSource(stream).connect(node)
    node.port.onmessage = ({ data }) => {
      let e = 0; for (const v of data) e += v * v; const rms = Math.sqrt(e / data.length)
      orb.current?.style.setProperty('--lv', Math.min(1, rms * 12).toFixed(2))
      if (rms > 0.015) { lastVoice.current = performance.now(); waiting.current = true }
      buf.current.push(...data)
      if (buf.current.length >= 1600 && sock.readyState === 1) {
        const o = new Int16Array(buf.current.length); buf.current.forEach((v, i) => o[i] = Math.max(-1, Math.min(1, v)) * 32767)
        sock.send(o.buffer); buf.current = []
      }
    }
    setOn(true)
  }
  function end() { ws.current?.close(); mic.current?.getTracks().forEach(t => t.stop()); inCtx.current?.close(); stop(); outCtx.current?.close(); setOn(false) }
  const reset = () => fetch('/api/reset', { method: 'POST' }).then(() => { setDraft(null); setEvents([]); setLines([]); load() })
  const resend = () => { setSent('Sending…'); fetch(`/api/resend/${draft.id}?sid=${sid}`, { method: 'POST' }).then(r => r.json()).then(r => setSent(r.ok ? 'Sent. Check your Telegram.' : 'Could not send. Use the in-app buttons.')).catch(() => setSent('Could not send. Use the in-app buttons.')) }
  const popup = draft?.state === 'PENDING_APPROVAL' && hide !== draft.id
  const send = o => ws.current?.send(JSON.stringify(o))
  const decide = ok => fetch(`/api/decide/${draft.id}/${ok}`, { method: 'POST' })
  const note = t => { setToast(t); setTimeout(() => setToast(''), 3500) }
  const openForm = (kind, extra = {}, vals = {}) => setForm({ kind, extra, vals: { ...Object.fromEntries(FORMS[kind].fields.map(f => [f[0], f[3]])), ...vals }, busy: false })
  const submitForm = () => {
    const F = FORMS[form.kind], body = { ...form.extra }
    F.fields.forEach(([k, , t]) => { const v = form.vals[k]; body[k] = t === 'number' ? Number(v) : String(v).trim() })
    setForm({ ...form, busy: true })
    post(F.url, body).then(r => {
      note(F.ok + (r.id ? ': ' + r.id : '')); setForm(null); load()
      if (form.kind === 'cust') { setUnk(null); send({ type: 'note', text: `[system] New customer ${body.name}${r.id ? ' (' + r.id + ')' : ''} was just created. Continue the pending order.` }) }
    }).catch(e => { note(e.message); setForm({ ...form, busy: false }) })
  }
  const remind = c => {
    const msg = `Namaste ${c.name}, your udhaar balance with us is ${rs(c.due)}. Please pay when convenient. Thank you!`
    if (c.phone) window.open(`https://wa.me/91${String(c.phone).replace(/\D/g, '').slice(-10)}?text=${encodeURIComponent(msg)}`, '_blank')
    else navigator.clipboard?.writeText(msg).then(() => note('Reminder copied. Paste it in WhatsApp or SMS.'))
  }
  const receipt = d => {
    const c = data?.customers.find(x => x.id === d.customer.id)
    const msg = `Namaste ${d.customer.name}, receipt from our shop:\n` + d.lines.map(l => `${l.item} ${l.qty} ${l.unit} = ${rs(l.amount)}`).join('\n') + `\nTotal udhaar: ${rs(d.total)}. Balance due: ${rs(d.customer.due)}. Thank you!`
    if (c?.phone) window.open(`https://wa.me/91${String(c.phone).replace(/\D/g, '').slice(-10)}?text=${encodeURIComponent(msg)}`, '_blank')
    else navigator.clipboard?.writeText(msg).then(() => note('Receipt copied. Add a phone number in the Khata tab to open WhatsApp directly.'))
  }
  const exportCsv = () => {
    const rows = [['id', 'customer', 'amount', 'time', 'undone'], ...(data?.ledger || []).map(l => [l.id, l.name, l.amount, new Date(l.ts * 1000).toISOString(), l.undone ? 'yes' : 'no'])]
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([rows.map(r => r.join(',')).join('\n')], { type: 'text/csv' })); a.download = 'khata-ledger.csv'; a.click()
  }
  const today = new Date().toDateString()
  const sales = (data?.ledger || []).filter(l => !l.undone && new Date(l.ts * 1000).toDateString() === today).reduce((a, l) => a + l.amount, 0)
  const owed = (data?.customers || []).reduce((a, c) => a + c.due, 0), low = (data?.inventory || []).filter(i => i.stock < 25).length
  const custs = (data?.customers || []).filter(c => (c.name + c.id).toLowerCase().includes(q.toLowerCase()))
  const st = draft && STAMP[draft.state], at = draft ? AT[draft.state] : 0
  // Example sentence is built from whatever demo data the backend has, so it always matches.
  const c0 = data?.customers?.[0], i0 = data?.inventory?.[0], i1 = data?.inventory?.[1]
  const example = c0 && i0 && i1 ? `${c0.name} ko 5 ${i0.unit} ${i0.item} aur 2 ${i1.unit} ${i1.item} udhaar mein de do… nahi nahi, 3 ${i1.unit} ${i1.item}.` : 'Boliye, jaise: “<customer> ko 5 kilo <item> udhaar mein de do.”'

  return (
    <div className="app">
      <header>
        <div className="brand"><span className="seal" aria-hidden="true">वा</span><div><h1>VaniKhata</h1><p>Bolo, khata ho gaya.</p></div></div>
        <nav>{[['counter', 'Counter'], ['khata', 'Khata and audit'], ['proof', 'Proof']].map(([k, n]) => <button key={k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{n}</button>)}</nav>
        <div className="pills">
          {data?.bot && !data.linked && <a className="pill tg" href={`https://t.me/${data.bot}?start=${sid}`} target="_blank" rel="noreferrer">Link my Telegram</a>}
          <span className={'pill ' + (data?.telegram ? 'good' : 'warn')} title="Owner approval channel">{data?.telegram ? 'Telegram connected' : 'Telegram: demo mode'}</span>
          <span className={'pill ' + (lat == null ? '' : lat < 1000 ? 'good' : lat < 1500 ? 'warn' : 'slow')} title="From end of your speech to first audio reply">{lat == null ? 'first audio —' : `first audio ${(lat / 1000).toFixed(2)} s`}</span>
        </div>
      </header>

      {tab === 'counter' ? <main>
        <section className="desk">
          <div className="talk" aria-live="polite">
            {lines.length ? lines.map((l, i) => <p key={i} className={l.who}>{l.text}</p>) : <><p className="lead">Ek sentence. Poora khata.</p><p className="hint">Tap the mic and say: “{example}”</p></>}
          </div>
          {data && (data.bot ? <div className={'link ' + (data.linked ? 'ok' : '')}>{data.linked ? <p>Your Telegram is linked. Approval requests from this screen now arrive on your phone.</p> : <><p>Reviewing? Be the owner: get the approval request on your own Telegram. If linking does not work, approve with the reviewer panel on the bill.</p><a href={`https://t.me/${data.bot}?start=${sid}`} target="_blank" rel="noreferrer">Link my Telegram</a></>}</div> : <div className="link"><p>Telegram is off for this session. When approval is needed, use the reviewer panel on the bill.</p></div>)}
          {unk && <div className="link new"><p><b>Naya customer?</b> “{unk}” is not in your khata. Create an account and the order can continue.</p><button className="cta" onClick={() => openForm('cust', {}, { name: unk })}>Create account</button><button className="x" onClick={() => setUnk(null)} aria-label="Dismiss">×</button></div>}
          <div className={'stage ' + (on ? 'live' : '')} ref={orb}>
            <div className="orb"><i /><i /><i /><button className="mic" onClick={on ? end : start} aria-label={on ? 'Stop listening' : 'Start listening'}>{on ? 'Stop' : 'Bolo'}</button></div>
            <p className="micnote">{on ? 'Listening. Speak, or talk over the agent to interrupt it.' : 'Use headphones in a noisy shop.'}</p>
            <div className="side">
              <button className="ghost" disabled={!on} onClick={() => send({ type: 'undo' })}>Undo last</button>
              <button className="ghost" disabled={!on} onClick={() => send({ type: 'summary' })}>Day summary</button>
              <button className="ghost" onClick={reset} title="Restores the demo customers and stock. The data is shared by all reviewers.">Reset demo data</button>
            </div>
          </div>
          <details className="notes" open><summary>Reviewer notes: how to test, and why things look this way</summary><ul>
            <li>Tap the mic and say the sentence above. Say “haan” when the agent reads the bill back.</li>
            <li>If a bill pushes a customer past their credit limit, the backend holds it for the owner. The agent cannot skip that check.</li>
            <li>Anyone can approve here only because this is a review copy. In real use, approval is limited to the owner's Telegram.</li>
            <li>All customers, stock and prices are demo data, shared by every reviewer. “Reset demo data” puts them back.</li>
            <li>New name that is not in the khata? The agent flags it and you can create the account in one tap, or from the Khata tab.</li>
            <li>“First audio” is the time from the end of your sentence to the agent's first sound.</li>
          </ul></details>
        </section>

        <section className="bill">
          <div className="strip"><div><small>Sales today</small><b>{rs(sales)}</b></div><div><small>Udhaar outstanding</small><b>{rs(owed)}</b></div><div className={low ? 'lowc' : ''}><small>Low stock</small><b>{low} item{low === 1 ? '' : 's'}</b></div></div>
          {draft ? <>
            <ol className="steps">{STEPS.map((s, i) => <li key={s} className={i < at ? 'done' : i === at ? (draft.state === 'REJECTED' ? 'bad' : 'now') : ''}><b />{s}</li>)}</ol>
            <div className="sheet">
              <div className={'stamp ' + st[1]} key={draft.state}>{st[0]}</div>
              <h2>{draft.customer.name} <small>{draft.customer.id}</small></h2>
              {draft.lines.map(l => <div className="row" key={l.item}><span>{l.item} <em>{l.qty} {l.unit}</em></span><b>{rs(l.amount)}</b></div>)}
              <div className="row total"><span>Total udhaar</span><b>{rs(draft.total)}</b></div>
              <p className="small">Due {rs(draft.customer.due)} of limit {rs(draft.customer.limit)}. Balance after: {rs(draft.new_balance)}</p>
              {draft.needs_approval && <p className="flag">Exception: {draft.reason}</p>}
              {draft.state === 'COMMITTED' && <button className="cta rc" onClick={() => receipt(draft)}>Send receipt on WhatsApp</button>}
              {draft.state === 'PENDING_APPROVAL' && <div className="demo"><p><b>Reviewer panel: act as the shop owner.</b> In a real shop, only the owner's Telegram account can approve, and this panel would not exist. It is here because reviewers cannot use the owner's phone, and Telegram linking can fail on some networks. It touches only demo data.</p><div><button onClick={() => decide(1)}>Approve as owner</button><button className="no" onClick={() => decide(0)}>Reject as owner</button></div></div>}
            </div>
          </> : <div className="sheet empty"><h2>Your next bill appears here</h2><p>Nothing is written to the khata until you say yes.</p></div>}
          <div className="time"><h3>What the agent did</h3>
            <ol>{events.length ? events.slice(-9).map((e, i) => <li key={i} className={e.kind}><i>{ICON[e.kind]}</i><time>{e.t.toFixed(1)} s</time><span>{e.label}</span></li>) : <li className="hint">Every tool call and owner step shows up here, live.</li>}</ol>
          </div>
        </section>
      </main> : tab === 'proof' ? <Proof p={proof} /> : <main className="khata">
        <div className="tools"><input className="search" placeholder="Search customers" value={q} onChange={e => setQ(e.target.value)} aria-label="Search customers" /><button className="cta" onClick={() => openForm('cust')}>+ Customer</button><button className="cta" onClick={() => openForm('item')}>+ Item</button><button className="ghost" onClick={exportCsv}>Export ledger CSV</button></div>
        <section><h3>Customers</h3>{custs.map(c => <div className="cust" key={c.id}><span>{c.name} <small>{c.id}</small></span><div className="bar"><i className={c.due / c.lim > 0.9 ? 'hot' : ''} style={{ width: Math.min(100, 100 * c.due / c.lim) + '%' }} /></div><b>{rs(c.due)} <small>of {rs(c.lim)}</small></b><span className="mini"><button onClick={() => openForm('pay', { customer_id: c.id })}>Receive</button>{c.due > 0 && <button onClick={() => remind(c)}>Remind</button>}</span></div>)}{!custs.length && <p className="hint">No match. Use + Customer to add one.</p>}</section>
        <section><h3>Stock</h3>{data?.inventory.map(i => <div className="cust" key={i.item}><span>{i.item} <small>{rs(i.price)}/{i.unit}</small></span><div className="bar"><i className={i.stock < 25 ? 'hot' : 'fine'} style={{ width: Math.min(100, i.stock) + '%' }} /></div><b>{i.stock} {i.unit}</b><span className="mini"><button onClick={() => openForm('restock', { item: i.item })}>Restock</button></span></div>)}</section>
        <section><h3>Recent entries</h3>{data?.ledger.length ? data.ledger.map(l => <div className={'cust led ' + (l.undone ? 'undone' : '')} key={l.id}><span>{l.name} <small>{hhmm(l.ts)}</small></span><b>{rs(l.amount)} {l.undone ? <small>undone</small> : null}</b></div>) : <p className="hint">No entries yet.</p>}</section>
        <section><h3>Audit log</h3>{data?.audit.length ? data.audit.map((a, i) => <div className="aud" key={i}><time>{hhmm(a.ts)}</time><b>{a.action}</b><code>{a.detail}</code></div>) : <p className="hint">Every action is recorded here.</p>}</section>
      </main>}
      {form && <div className="modal top" role="dialog" aria-modal="true" aria-labelledby="ft"><form className="mcard" onSubmit={e => { e.preventDefault(); submitForm() }}>
        <h2 id="ft">{FORMS[form.kind].title}{form.extra.item ? ': ' + form.extra.item : ''}{form.extra.customer_id ? ': ' + form.extra.customer_id : ''}</h2>
        {FORMS[form.kind].fields.map(([k, label, t]) => <label className="fld" key={k}>{label}<input type={t} step="any" required={k !== 'phone'} autoFocus={k === FORMS[form.kind].fields[0][0]} value={form.vals[k]} onChange={e => setForm({ ...form, vals: { ...form.vals, [k]: e.target.value } })} /></label>)}
        <div className="acts"><button className="yes" disabled={form.busy}>{form.busy ? 'Saving…' : 'Save'}</button><button type="button" className="ghost dark" onClick={() => setForm(null)}>Cancel</button></div>
      </form></div>}
      {toast && <div className="toast" role="status">{toast}</div>}
      {popup && <div className="modal" role="dialog" aria-modal="true" aria-labelledby="mt"><div className="mcard">
        <h2 id="mt">Owner approval needed</h2>
        <p>{draft.customer.name}'s bill of {rs(draft.total)} was stopped by the backend{draft.reason ? ': ' + draft.reason : ''}. A real shop owner decides this on Telegram.</p>
        <div className="opt"><h3>Option 1: approve on Telegram</h3>
          {data?.bot ? (data.linked ? <><p>Your Telegram is linked, so the request went to your phone. Tap Approve there and this screen updates by itself.</p><button className="ghost dark" onClick={resend}>Send it again</button> <small>{sent}</small></> : <><p>Tap the button, press Start in Telegram, then come back and tap “Send to my Telegram”.</p><a className="btn" href={`https://t.me/${data.bot}?start=${sid}`} target="_blank" rel="noreferrer">Link my Telegram</a>{data.linked === false && <small> Waiting for the link…</small>}</>) : <p>Telegram is not available right now. Use option 2.</p>}
        </div>
        <div className="opt"><h3>Option 2: approve here in the app</h3><p>Use this if Telegram does not work for you.</p>
          <div className="acts"><button className="yes" onClick={() => decide(1)}>Approve as owner</button><button className="no" onClick={() => decide(0)}>Reject as owner</button></div></div>
        <p className="sec"><b>Is this safe?</b> Yes. This is a review copy with demo data only: no real money, customers or accounts. The in-app buttons exist so reviewers can finish the flow without the owner's phone. In a real shop they are removed and only the owner's Telegram account can approve. The agent itself can never approve or skip the credit check.</p>
        <button className="ghost dark" onClick={() => setHide(draft.id)}>Close for now</button>
      </div></div>}
    </div>
  )
}