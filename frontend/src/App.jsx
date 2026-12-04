import { useEffect, useRef, useState } from 'react'
const rs = n => '₹' + Number(n).toLocaleString('en-IN')
const STEPS = ['Draft', 'Checks', 'Owner OK', 'Saved']
const AT = { DRAFT: 1, PENDING_APPROVAL: 2, APPROVED: 2, REJECTED: 2, COMMITTED: 3, UNDONE: 3 }
const STAMP = { DRAFT: ['Draft', 'draft'], PENDING_APPROVAL: ['Waiting for owner', 'wait'], APPROVED: ['Owner approved', 'ok'], REJECTED: ['Rejected', 'bad'], COMMITTED: ['Saved to khata', 'ok'], UNDONE: ['Undone', 'bad'] }
const ICON = { auto: '⚙', human: '👤', warn: '⚠' }
const hhmm = t => new Date(t * 1000).toLocaleTimeString('en-IN')

export default function App() {
  const [on, setOn] = useState(false), [tab, setTab] = useState('counter'), [events, setEvents] = useState([]), [draft, setDraft] = useState(null)
  const [sid] = useState(() => Math.random().toString(36).slice(2, 8))
  const [hide, setHide] = useState(null), [sent, setSent] = useState('')
  const [lines, setLines] = useState([]), [lat, setLat] = useState(null), [data, setData] = useState(null)
  const ws = useRef(), mic = useRef(), inCtx = useRef(), outCtx = useRef(), srcs = useRef([]), playAt = useRef(0)
  const lastVoice = useRef(0), waiting = useRef(false), buf = useRef([]), orb = useRef()

  const load = () => fetch('/api/state?sid=' + sid).then(r => r.json()).then(setData).catch(() => {})
  useEffect(() => { load() }, [draft?.id, draft?.state])
  useEffect(() => { if (data?.linked) return; const t = setInterval(load, 3000); return () => clearInterval(t) }, [data?.linked])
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
      if (typeof e.data !== 'string') { if (waiting.current) { setLat(Math.round(performance.now() - lastVoice.current)); waiting.current = false } return play(e.data) }
      const m = JSON.parse(e.data)
      if (m.type === 'event') setEvents(x => [...x, m]); if (m.type === 'draft') setDraft(m.draft)
      if (m.type === 'transcript') say(m.who, m.text); if (m.type === 'interrupted') stop()
    }
    sock.onclose = () => setOn(false)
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
  const st = draft && STAMP[draft.state], at = draft ? AT[draft.state] : 0

  return (
    <div className="app">
      <header>
        <div className="brand"><span className="seal">वा</span><div><h1>VaniKhata</h1><p>Bolo, khata ho gaya.</p></div></div>
        <nav>{[['counter', 'Counter'], ['khata', 'Khata and audit']].map(([k, n]) => <button key={k} className={tab === k ? 'on' : ''} onClick={() => setTab(k)}>{n}</button>)}</nav>
        <div className="pills">
          <span className={'pill ' + (data?.telegram ? 'good' : 'warn')} title="Owner approval channel">{data?.telegram ? 'Telegram connected' : 'Telegram: demo mode'}</span>
          <span className={'pill ' + (lat == null ? '' : lat < 1000 ? 'good' : lat < 1500 ? 'warn' : 'slow')} title="From end of your speech to first audio reply">{lat == null ? 'first audio —' : `first audio ${(lat / 1000).toFixed(2)} s`}</span>
        </div>
      </header>

      {tab === 'counter' ? <main>
        <section className="desk">
          <div className="talk" aria-live="polite">
            {lines.length ? lines.map((l, i) => <p key={i} className={l.who}>{l.text}</p>) : <p className="hint">Tap the mic and say: “Ramesh ko 5 kilo chini aur 2 packet namak udhaar mein de do… nahi nahi, 3 packet namak.”</p>}
          </div>
          {data && (data.bot ? <div className={'link ' + (data.linked ? 'ok' : '')}>{data.linked ? <p>Your Telegram is linked. Approval requests from this screen now arrive on your phone.</p> : <><p>Reviewing? Be the owner: get the approval request on your own Telegram. If linking does not work, you can still approve with the reviewer panel on the bill.</p><a href={`https://t.me/${data.bot}?start=${sid}`} target="_blank" rel="noreferrer">Link my Telegram</a></>}</div> : <div className="link"><p>Telegram is off for this session. When approval is needed, use the reviewer panel on the bill.</p></div>)}
          <details className="notes" open><summary>Reviewer notes: how to test, and why things look this way</summary><ul>
            <li>Tap Mic and say the sentence above. Say “haan” when the agent reads the bill back.</li>
            <li>Ramesh needs approval because his due (₹320) plus this bill (₹304) is over his limit (₹500). The backend blocks it until the owner agrees, and the agent cannot skip that check.</li>
            <li>Anyone can approve here only because this is a review copy. In real use, approval is limited to the owner's Telegram.</li>
            <li>All customers, stock and prices are demo data, shared by every reviewer. “Reset demo data” puts them back.</li>
            <li>“First audio” is the time from the end of your sentence to the agent's first sound.</li>
          </ul></details>
          <div className="controls">
            <button ref={orb} className={'mic ' + (on ? 'live' : '')} onClick={on ? end : start} aria-label={on ? 'Stop listening' : 'Start listening'}>{on ? 'Stop' : 'Mic'}</button>
            <div className="side">
              <button className="ghost" disabled={!on} onClick={() => send({ type: 'undo' })}>Undo last</button>
              <button className="ghost" disabled={!on} onClick={() => send({ type: 'summary' })}>Day summary</button>
              <button className="ghost" onClick={reset} title="Restores the demo customers and stock. The data is shared by all reviewers.">Reset demo data</button>
            </div>
            <p className="micnote">{on ? 'Listening. Speak, or talk over the agent to interrupt it.' : 'Use headphones in a noisy shop.'}</p>
          </div>
        </section>

        <section className="bill">
          {draft ? <>
            <ol className="steps">{STEPS.map((s, i) => <li key={s} className={i < at ? 'done' : i === at ? (draft.state === 'REJECTED' ? 'bad' : 'now') : ''}>{s}</li>)}</ol>
            <div className="sheet">
              <div className={'stamp ' + st[1]} key={draft.state}>{st[0]}</div>
              <h2>{draft.customer.name} <small>{draft.customer.id}</small></h2>
              {draft.lines.map(l => <div className="row" key={l.item}><span>{l.item} <em>{l.qty} {l.unit}</em></span><b>{rs(l.amount)}</b></div>)}
              <div className="row total"><span>Total udhaar</span><b>{rs(draft.total)}</b></div>
              <p className="small">Due {rs(draft.customer.due)} of limit {rs(draft.customer.limit)}. Balance after: {rs(draft.new_balance)}</p>
              {draft.needs_approval && <p className="flag">Exception: {draft.reason}</p>}
              {draft.state === 'PENDING_APPROVAL' && <div className="demo"><p><b>Reviewer panel: act as the shop owner.</b> In a real shop, only the owner's Telegram account can approve, and this panel would not exist. It is here because reviewers cannot use the owner's phone, and Telegram linking can fail on some networks. It touches only demo data, never real money or customers.</p><div><button onClick={() => decide(1)}>Approve as owner</button><button className="no" onClick={() => decide(0)}>Reject as owner</button></div></div>}
            </div>
          </> : <div className="sheet empty"><h2>Your next bill appears here</h2><p>Nothing is written to the khata until you say yes.</p></div>}
          <div className="time"><h3>What the agent did</h3>
            <ol>{events.length ? events.slice(-9).map((e, i) => <li key={i} className={e.kind}><i>{ICON[e.kind]}</i><time>{e.t.toFixed(1)} s</time><span>{e.label}</span></li>) : <li className="hint">Every tool call and owner step shows up here, live.</li>}</ol>
          </div>
        </section>
      </main> : <main className="khata">
        <section><h3>Customers</h3>{data?.customers.map(c => <div className="cust" key={c.id}><span>{c.name} <small>{c.id}</small></span><div className="bar"><i className={c.due / c.lim > 0.9 ? 'hot' : ''} style={{ width: Math.min(100, 100 * c.due / c.lim) + '%' }} /></div><b>{rs(c.due)} <small>of {rs(c.lim)}</small></b></div>)}</section>
        <section><h3>Stock</h3>{data?.inventory.map(i => <div className="cust" key={i.item}><span>{i.item} <small>{rs(i.price)}/{i.unit}</small></span><div className="bar"><i className={i.stock < 25 ? 'hot' : 'fine'} style={{ width: Math.min(100, i.stock) + '%' }} /></div><b>{i.stock} {i.unit}</b></div>)}</section>
        <section><h3>Recent entries</h3>{data?.ledger.length ? data.ledger.map(l => <div className={'cust led ' + (l.undone ? 'undone' : '')} key={l.id}><span>{l.name} <small>{hhmm(l.ts)}</small></span><b>{rs(l.amount)} {l.undone ? <small>undone</small> : null}</b></div>) : <p className="hint">No entries yet.</p>}</section>
        <section><h3>Audit log</h3>{data?.audit.length ? data.audit.map((a, i) => <div className="aud" key={i}><time>{hhmm(a.ts)}</time><b>{a.action}</b><code>{a.detail}</code></div>) : <p className="hint">Every action is recorded here.</p>}</section>
      </main>}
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