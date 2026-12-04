"""Replays recorded utterances (16 kHz mono WAV, optionally mixed with shop noise) through Gemini Live and scores them.
Usage (from repo root, with backend/.env filled):  python eval/run_eval.py [--noise eval/noise/shop.wav --snr 5]
Reports: accuracy (correct customer + items in the final DRAFT), p50/p95 first-audio latency, tokens per transaction."""
import asyncio, json, sys, os, time, wave, argparse, statistics
import numpy as np
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
os.environ["DB_PATH"] = "/tmp/vk_eval.db"
from google.genai import types
from app import store, tools
from app.main import client, MODEL, CFG

def load(path, noise=None, snr=None):
    w = wave.open(path); x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32)
    if noise:
        n = np.frombuffer(wave.open(noise).readframes(10**9), np.int16).astype(np.float32); n = np.resize(n, x.shape)
        x = x + n * (np.sqrt(np.mean(x**2) / (np.mean(n**2) + 1e-9)) / (10 ** (snr / 20)))
    return np.clip(x, -32768, 32767).astype(np.int16).tobytes()

async def one(u, noise, snr):
    out_bytes = 0
    if os.path.exists(os.environ["DB_PATH"]): os.remove(os.environ["DB_PATH"])
    store.init(); pcm = load(u["file"], noise, snr); draft = None; first = None; tok = 0; t_end = None
    async with client.aio.live.connect(model=MODEL, config=CFG) as s:
        for i in range(0, len(pcm), 3200):
            await s.send_realtime_input(audio=types.Blob(data=pcm[i:i + 3200], mime_type="audio/pcm;rate=16000")); await asyncio.sleep(0.1)
        t_end = time.time(); await s.send_realtime_input(audio_stream_end=True)
        try:
            async with asyncio.timeout(25):
                async for m in s.receive():
                    if m.usage_metadata: tok = m.usage_metadata.total_token_count or tok
                    sc = m.server_content
                    if sc and sc.model_turn:
                        out_bytes += sum(len(p.inline_data.data) for p in sc.model_turn.parts if p.inline_data)
                        if first is None and any(p.inline_data for p in sc.model_turn.parts): first = time.time() - t_end
                    if m.tool_call:
                        out = []
                        for fc in m.tool_call.function_calls:
                            r = await tools.run(fc.name, dict(fc.args or {}))
                            if fc.name == "create_draft" and "lines" in r: draft = r
                            out.append(types.FunctionResponse(id=fc.id, name=fc.name, response=r))
                        await s.send_tool_response(function_responses=out)
                    if sc and sc.turn_complete and draft: break
        except TimeoutError: pass
    ok = bool(draft) and draft["customer"]["id"] == u["customer"] and {l["item"]: l["qty"] for l in draft["lines"]} == u["items"]
    return ok, first, tok, len(pcm) / 32000, out_bytes / 48000

async def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--noise"); ap.add_argument("--snr", type=float, default=5); ap.add_argument("--usd-inr", type=float, default=90.0, help="check today's rate"); a = ap.parse_args()
    us = json.load(open(os.path.join(os.path.dirname(__file__), "utterances.json"))); res = []
    for u in us:
        u["file"] = os.path.join(os.path.dirname(__file__), u["file"])
        if not os.path.exists(u["file"]): print("skip (no audio):", u["file"]); continue
        ok, f, t, ain, aout = await one(u, a.noise, a.snr); res.append((ok, f, t, ain, aout)); print("OK " if ok else "BAD", u["text"], f"first_audio={f}")
    if not res: return print("No audio files found in eval/audio/")
    lat = sorted(r[1] for r in res if r[1])
    print(f"\nAccuracy {sum(r[0] for r in res)}/{len(res)} = {100*sum(r[0] for r in res)/len(res):.0f}%")
    if lat: print(f"First-audio after end of speech: p50 {statistics.median(lat):.2f}s  p95 {lat[int(0.95*(len(lat)-1))]:.2f}s")
    print(f"Avg tokens/transaction {statistics.mean(r[2] for r in res):.0f}")
    cost_report(res, a.usd_inr)

def cost_report(res, inr):
    # gemini-3.8-live list price: audio in $0.005/min, audio out $0.018/min (verify on the pricing page). Excludes tool-call text tokens and listening time while idle.
    usd = [r[3] / 60 * 0.005 + r[4] / 60 * 0.018 for r in res]
    print(f"Est. audio cost per transaction: ${statistics.mean(usd):.4f} = Rs {statistics.mean(usd) * inr:.2f} (at Rs {inr}/USD)")
asyncio.run(main())
