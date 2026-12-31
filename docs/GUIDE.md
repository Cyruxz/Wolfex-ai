# Wolfex guide

Setup, settings, phone access, Telegram and connectors in detail. For a short overview, see the [README](../README.md). Wolfex is a working prototype, not a finished autonomous agent.

## Windows setup

A fresh copy has no memory, no voice profile and no accounts connected. Run `py -3.11 enroll_voice.py` to enroll your voice before relying on speaker filtering. Speaker filtering is not authentication for typed commands.

1. Install/start Ollama: https://ollama.com/download
2. In PowerShell, download the baseline model:

```powershell
ollama pull llama3.2:3b
```

3. Open PowerShell inside the Wolfex folder and install dependencies:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Voice dependencies may need additional Windows/PyAudio setup; Whisper requires ffmpeg. Wolfex loads voice models and microphone resources at startup, including in web mode. First use needs downloads.

4. Test the model connection without loading voice modules:

```powershell
.\.venv\Scripts\python.exe check_backend.py
```

5. Start the web interface:

```powershell
.\.venv\Scripts\python.exe app.py
```

Open http://127.0.0.1:5000. Desktop mode uses `desktop_app.py`; terminal mode uses `main.py`. The `.bat` launchers use system Python, so the explicit venv commands above are preferred.

## Choosing the AI model

Press AI MODEL at the top of the window on the PC and pick Claude, Google Gemini or the model on this PC. It changes right away and is remembered (`ai_model.json`). Until you pick one there, the settings below decide.

- Claude needs `py -3.11 -m pip install "anthropic>=2.25"` and an API key from https://platform.claude.com/settings/keys with some prepaid credit. Paste the key into the panel, never into the chat. It is kept in Windows Credential Manager, not in a file. `ANTHROPIC_API_KEY` works too.
- Claude Opus 5.6 is preselected. Sonnet 5.6 is faster at half the price, and Haiku 5.5 is the cheapest. To offer another model, add its ID to `CLAUDE_MODELS` in `ai_model.py`. Prices: https://platform.claude.com/docs/en/about-claude/pricing
- With Claude, Wolfex can chat, choose actions, use connectors, write and edit files, and look at pictures. Risky actions wait for your approval exactly as with the other models.
- `check_backend.py` sends one short question to the model in use.
- Claude was tested with a stand-in for Anthropic's service. A real key has not been tested.

## Local model settings

Ollama is the default, at http://127.0.0.1:11434/v1 with llama3.2:3b. It is a small starting point, not the strongest model for Tanglish. Model quality and speed need evaluation on your hardware. Whisper and the LLM may compete for GPU memory.

To use another downloaded Ollama model, set its exact installed tag before launch:

```powershell
$env:WOLFEX_LOCAL_MODEL = "your-installed-model-tag"
```

To return to LM Studio, start its local server and use:

```powershell
$env:WOLFEX_LOCAL_PROVIDER = "lmstudio"
$env:WOLFEX_LOCAL_MODEL = "llama-3.2-3b-instruct"
```

`WOLFEX_LOCAL_URL` overrides the endpoint. Restart Wolfex after changing settings. Both chat and file generation use the same backend settings. Local requests have a 90-second timeout and no automatic retries.

Gemini can also be chosen with `WOLFEX_USE_LOCAL_LLM=false` and `GOOGLE_API_KEY`. The Gemini path has not been validated. No `.env` loader is included; set actual environment variables.

## Choosing and combining actions

The AI model picks actions from the list in `actions.py`, and can use several for one request ("open notepad and add a task to call mom"). `action_agent.py` runs them.

- "Remind me to ..." with a time, and clear memory requests such as "remember that ...", are handled before the model, so they don't depend on it. When the model adds a task with a time, it gets the same alert (`reminders.py`).
- Creating files, shutting down, and deleting or changing memories always wait for your approval: press Approve, or say or type yes. No, any other message, or 2 minutes without an answer cancels. Anything asked for after a risky action waits with it.
- To add an action, add one entry to `actions.py`. Set `risky=True` if it needs approval.
- Models that can't choose actions switch to the fixed phrases by themselves. `$env:WOLFEX_ACTIONS = "off"` forces that.
- The model matters. On 25 test requests in English and Tanglish, `qwen2.5:3b` chose correctly 22 times and the default `llama3.2:3b` 18 times. Try it with `ollama pull qwen2.5:3b` and `$env:WOLFEX_LOCAL_MODEL = "qwen2.5:3b"`.

## Wolfex on your iPhone

Your PC does the work; the iPhone opens Wolfex from a Home Screen icon. Phone access is off until you press PHONE in Wolfex on the PC and turn it on.

First, on the PC, run `py -3.11 -m pip install segno pywebpush simple-websocket` (for the QR codes, the certificate, notifications and a faster chat connection). Then choose one way to connect. Both can be on, but a phone signs in separately for each.

**Home Wi-Fi** works only at home and needs no account:

1. Put the PC and the iPhone on the same Wi-Fi. In Wolfex on the PC, press PHONE, then Turn on under Home Wi-Fi. If Windows asks about the firewall, tick Private networks and press Allow.
2. Press "1. Certificate", scan the QR code with the iPhone camera, open it in Safari and tap Allow. On the iPhone, open Settings, tap Profile Downloaded and Install. Then go to Settings, General, About, Certificate Trust Settings, and switch on the "Wolfex PC" entry.
3. Press "2. Get a sign-in code", scan the QR code, and add Wolfex to the Home Screen from Safari.
4. Open Wolfex from its icon and enter the code.

**Tailscale** works at home and away:

1. Install [Tailscale](https://tailscale.com/download) on the PC and the iPhone, and sign in to the same account on both.
2. In Wolfex on the PC, press PHONE, then Turn on under Tailscale. The first time, Tailscale may ask you to allow HTTPS. That lists this PC's Tailscale name in a public certificate log, but nobody can connect with it.
3. Press "Get a sign-in code", scan the QR code, add Wolfex to the Home Screen from Safari, open it from its icon and enter the code. If the phone can't connect, press "Check connection".

How it stays private: Wolfex itself listens only on 127.0.0.1. `phone_access.py` checks every phone request, and a phone needs a key that it gets from a one-time code. With Tailscale, only devices in your own account get as far as the sign-in page. Never use Tailscale Funnel for Wolfex, because it is public; Wolfex refuses it. `home_wifi.py` opens port 5443 on your home network, only while the PC is behind the same router as when you turned it on. Other devices there see nothing while no sign-in code is waiting. Its certificate can stand only for this PC, because the key that could make more is never saved. It lasts about two years. Sign a lost phone out from the PHONE panel. Don't share `phone_access.json` or the `phone_wifi` folder.

Good to know:

- The PC must be on, awake and running Wolfex.
- Risky actions show the same Approve card on the phone. Opening an app or website, locking and muting happen on the PC and don't ask. Search results and GitHub links open on the phone.
- "Hey Jarvis" doesn't work on the phone, because iOS doesn't let web apps listen in the background. Tap the mic. Replies are read aloud on the phone only when you spoke, and the PC stays silent.
- Reminders reach the phone only while Wolfex runs on the PC. Notification text is encrypted and sent through Apple.

## Telegram and security alerts

Press TELEGRAM on the PC to chat with Wolfex from the Telegram app, at home or away. Wolfex still runs on this PC; Telegram only carries the messages.

1. In Telegram, open @BotFather, send `/newbot` and pick a name and a username that ends in "bot".
2. Paste the token it gives you into the panel, never into a chat. It is kept in Windows Credential Manager.
3. Scan the QR code with the iPhone camera and tap START. The code works once, for 10 minutes.

- Only the Telegram account that used that code gets answers. Anyone else is ignored, and their messages never reach the AI (`telegram_link.py`).
- You can send text, photos, files up to 20 MB and voice messages up to a minute. Risky actions show Approve and Cancel buttons. Forwarded messages, and messages sent while the PC was off, are never acted on.
- The PC asks Telegram for messages, so no port is opened. Telegram can read bot chats, so don't send passwords there.
- Reminders also arrive in Telegram.
- `security_watch.py` alerts you when Defender finds a threat or is turned off, a new phone signs in, wrong codes are tried several times, something keeps trying to reach Wolfex, or another program uses your bot's token. It checks Defender every 5 minutes, and only while Wolfex runs. Alerts go to the window, Windows, your iPhone app and Telegram, and are kept in `security_log.txt`. It can't notice every attack.
- Tested with stand-ins for Telegram and Defender. The real ones, and Windows, have not been tested.

## Connectors

Press CONNECTORS at the top of the window to turn outside services on or off. Each one is a file in `connectors/`; the guide for adding one is at the top of `connectors/__init__.py`. They start turned off, except Web answers.

- GitHub: press CREATE ONE, choose which repositories Wolfex may see, create the token on GitHub, then paste it into the panel. Never paste it into the chat. It is kept in Windows Credential Manager, not in a file.
- It shows repositories, issues, pull requests and notifications. Creating an issue, commenting and closing always wait for your approval. It can't change code, merge or delete.
- GitHub shows notifications only to a classic token with the `notifications` scope. A classic token with the `repo` scope as well, needed for private repositories, can also change code, so the panel suggests the narrower kind.
- After Wolfex reads text that other people wrote, such as an issue, it asks before any action whose words you didn't type yourself. This lasts for your next few requests, and protects you from orders hidden in that text.
- Booking a movie ("book a movie ticket"): Wolfex asks which movie, city, theatre or area, day, time, number of tickets and seats, one question at a time. Answer in English, Tanglish or Tamil. Say "suggest" for movies or theatres (needs Web answers with Claude or Gemini), "any" to skip, "change the time to night" to correct something, or "cancel". It ends with your plan and links to District, BookMyShow and Google showtimes. It can't see live seats, hold seats, book or pay: District's booking service for AI apps doesn't allow apps built by others for now, and BookMyShow has none for personal apps. The code is in `movie_booking.py`.
- Bus, train and flight requests are read by `travel_request.py`, not by the AI model, so they work without credit or internet search. Wolfex asks for a missing place or vehicle. Without an Ignav key it shows links, not prices.
- A web search never waits for approval, because it only reads. With a free Gemini key, Google refuses web search on the Gemini 3 models, so Wolfex tries Gemini 2.5 Flash once and then explains.
- Movies, travel and shopping: finds pages for tickets, trips, hotels and products ("book movie tickets in chennai tomorrow", "find earbuds under 2000"), then "open 2" opens one. You choose and pay on the site. A free Ignav key, pasted into the panel, adds live flight prices, and a one-way search also checks the day before and after for a cheaper fare (3 of the free searches instead of 1). Set `WOLFEX_HOME_CITY` to skip naming your city.
- Web answers: starts turned on. Ask about anything ("TCS share price", "wikipedia la chola dynasty pathi paaru", "who won yesterday's match") and Wolfex works out what you mean, searches, and explains the answer in the chat. It doesn't suggest websites; say "show the sources" to see the pages it used. When you tell it a plan ("I want to invest 5000 a month"), it suggests a few options with their catches and links. These are general ideas, not professional financial advice. With Claude it uses Anthropic's web search ($10 per 1,000 searches, plus tokens, up to 4 searches a question); with Gemini, Google Search (see Google's prices). The model on this PC reads only Wikipedia and says so when a question needs something live, such as a price. Share prices come from web pages and can be delayed. Tested with stand-ins for Claude, Gemini and Wikipedia; the real ones have not been tested.
- On the iPhone you can use the connectors that are on, with the same approvals, and pages open on the phone. Signing in, signing out and switching connectors work only on the PC.
- Connectors were tested with a stand-in for GitHub. A real account and Windows Credential Manager have not been tested.

## How PC actions are kept safe

- Desktop actions use explicit command patterns; a chat that only mentions "mute" does not toggle sound.
- `cancel shutdown` goes to the desktop tool, not to memory.
- Shutdown confirmation requires a pending request within 60 seconds, is consumed once, and is invalidated by another message.
- App launching uses configured executable names/paths with `shell=False`. Unknown apps are rejected. Edit `KNOWN_APPS` in `device_control.py` to supply full `.exe` paths where needed.
- Website launching validates HTTP/HTTPS URLs.
- Windows actions check failure results instead of always claiming success.
- The web server listens only on this PC (127.0.0.1) unless you turn on home Wi-Fi for your iPhone, and `local_only.py` refuses requests from other devices and from other websites open in your browser. This covers chat, attachments and file routes. Other devices on your WiFi can't open Wolfex (the one exception is a phone you sign in, see "Wolfex on your iPhone"). Other programs running on this PC can still reach it.

## Verification and remaining work

Run `python -m unittest discover -s tests`. `tests/test_combined.py` checks that reminders, memory, actions and the access limits work together, using a temporary memory database. Tests mock desktop effects; they do not shut down, lock, or open anything. Provider configuration, command routing, confirmation state, shell-injection rejection and refusing outside requests are covered. The outside-request tests need `flask` and `flask-socketio` installed; they replace the voice and AI parts with stand-ins. Python syntax is checked separately.

The web page, approvals and a due reminder were tried on Linux in a real browser with Llama 3.2 3B on Ollama, with stand-ins for voice and PC actions. The phone version was tried in Chrome at iPhone size, behind a stand-in for Tailscale and over the real home Wi-Fi connection with its certificate; the Windows router and firewall lookups, a real iPhone, Safari, real Tailscale and Apple's notification delivery have not been tested. Windows itself, the microphone, spoken alerts, Windows notifications, LM Studio and Gemini have not been tested. Run the backend check above on your PC first.

Remaining limitations found in the source:

- Conversation, attachment and confirmation state are global. This is a single-user prototype: every signed-in phone shares one chat with the PC.
- Clear memory requests are recognised by phrasing (`memory_commands.py`). Anything else is left to the model, which can miss an unusual wording.
- Repeating reminders, and Tanglish reminders such as "5 manikku remind pannu", are not supported yet.
- Terminal voice input does not use the web path's speaker verification.
- Voice models initialize at import time; failed wake-word loops can retry without backoff.
- The Tanglish analyzer is not connected to the main chat path.

Next implementation sequence: text-only startup and health reporting; isolated conversation state; retrieval and measured model comparisons.

References: https://docs.ollama.com/api/openai-compatibility and https://lmstudio.ai/docs/developer/openai-compat
