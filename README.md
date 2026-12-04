# VaniKhata: voice agent for the kirana khata
Speech in, validated transaction out. Gemini Live (native audio) + deterministic Python state machine + Telegram owner approval.

## Run locally
```bash
cd backend && python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt && cp .env.example .env            # put your AI Studio key in .env
uvicorn app.main:app --reload --port 8000
# new terminal
cd frontend && npm install && npm run dev                         # open http://localhost:5173
```
Demo sentence: "Ramesh ko 5 kilo chini aur 2 packet namak udhaar mein de do... nahi nahi, 3 packet namak."
Without Telegram, use the "Approve (demo)" button. For Telegram: create a bot with @BotFather, put the token in `.env`, send `/start` to it, copy the chat id it replies with into `TELEGRAM_OWNER_CHAT_ID`.

## Deploy (Cloud Run + Vertex AI)
See DEPLOY.md. Evaluation: `eval/utterances.json` has 30 scripted sentences (Hinglish, Tanglish, Marathi mix). Record them, convert with `ffmpeg -i in.m4a -ar 16000 -ac 1 -sample_fmt s16 eval/audio/u01.wav`, and report only the number you actually ran. Put 16 kHz mono WAVs in `eval/audio/`, list them in `eval/utterances.json`, run `python eval/run_eval.py --noise eval/noise/shop.wav`.

## Layout
`backend/app/store.py` rules + state machine, `tools.py` the 8 Gemini tools (model: `gemini-3.8-live`), `main.py` WebSocket relay, `telegram.py` approvals; `frontend/` React PWA; `eval/` test harness.
