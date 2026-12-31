<p align="center">
  <img src="docs/screenshots/wolfex-0-cover.png" alt="Wolfex, a personal AI assistant that speaks Tanglish and runs on your own PC">
</p>

<h1 align="center">Wolfex</h1>

<p align="center">A personal AI assistant for Windows that speaks Tanglish, runs on your own PC, and asks before it does anything risky.</p>

Wolfex listens, thinks, talks back and gets things done on your PC. It understands Tanglish (Tamil and English mixed, as people actually type and speak it), remembers what you tell it, and can run fully on a local model or use Gemini or Claude.

> **Status:** working prototype, built for one user on one PC. See [Limitations](#limitations) before relying on it.

## What it can do

- **Voice:** wakes on "Hey Jarvis", transcribes with Whisper on the GPU, checks that the speaker is you, and replies aloud with offline Windows voices.
- **Tanglish:** understands code-mixed messages and respells Tanglish words so text-to-speech says them better.
- **Choice of AI:** a local model through Ollama or LM Studio, Google Gemini, or Claude. You can switch while it runs.
- **Long-term memory:** saves, corrects and forgets facts on request, stored in a local ChromaDB database.
- **PC actions:** opens apps and websites, locks, mutes and shuts down the PC, and combines several actions in one request.
- **Files:** creates code, Word, PowerPoint and Excel files, and answers questions about files and folders you attach.
- **Tasks and reminders:** "remind me to call mom at 5 pm" alerts you in the window, in Windows, on your phone and in Telegram.
- **Web answers and bookings:** looks up current information, and finds pages for movies, travel and shopping. You always choose and pay on the site yourself.
- **Phone and Telegram:** use the same assistant from an iPhone Home Screen icon or a private Telegram bot.
- **Security alerts:** tells you when Windows Defender finds a threat or is turned off, or when something keeps trying to reach Wolfex.

## Screenshots

![Chat window with a Tanglish greeting, a saved memory and a reminder](docs/screenshots/wolfex-1-chat.png)

![A Python prime number function with highlighted code, explained in Tanglish](docs/screenshots/wolfex-2-code.png)

![Approve and Cancel buttons shown before a memory is deleted](docs/screenshots/wolfex-3-approval.png)

![Bus search from Bengaluru to Madurai with a link to redBus](docs/screenshots/wolfex-4-travel.png)

![AI model panel with Claude, Google Gemini and a local model](docs/screenshots/wolfex-5-ai-model.png)

![Connectors panel with GitHub off and Movies, travel and shopping on](docs/screenshots/wolfex-6-connectors.png)

![Phone view with a reminder and an approval card](docs/screenshots/wolfex-7-phone.png)

These show the real interface with sample data. The chat and code replies were scripted for the screenshots, so a real model will word them differently.

## How it works

```mermaid
flowchart LR
    A[Voice<br/>wake word, Whisper, speaker check] --> B[brain.py]
    C[Desktop or browser chat] --> B
    D[iPhone or Telegram] --> B
    B <--> E[(ChromaDB memory)]
    B <--> F[AI model<br/>Ollama, LM Studio, Gemini or Claude]
    F --> G{Risky action?}
    G -- no --> H[Run action]
    G -- yes --> I[Ask for approval] --> H
    H --> J[Reply in text and voice]
```

The model can only name an action from a fixed list in `actions.py` and fill in its fields. It never supplies code or commands to run.

## Tech stack

| Part | Built with |
| --- | --- |
| Backend | Python 3.11, Flask, Flask-SocketIO |
| AI models | Ollama, LM Studio, Google Gemini, Claude |
| Memory | ChromaDB with local embeddings |
| Speech | OpenAI Whisper, openWakeWord, Resemblyzer, pyttsx3 |
| Interface | HTML, CSS and JavaScript, with pywebview for the desktop window |
| Files | python-docx, python-pptx, openpyxl, pypdf, Pillow |
| Key storage | Windows Credential Manager, through keyring |

## Quick start (Windows)

Download the code with **Code > Download ZIP** at the top of this page, or clone the repository. You also need Python 3.11, [Ollama](https://ollama.com/download) and [ffmpeg](https://ffmpeg.org/download.html). An NVIDIA GPU makes speech recognition much faster.

```powershell
# 1. Download the default local model
ollama pull llama3.2:3b

# 2. Install Wolfex, from inside the project folder
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Check that the model answers
.\.venv\Scripts\python.exe check_backend.py

# 4. Teach it your voice (optional)
.\.venv\Scripts\python.exe enroll_voice.py

# 5. Start it
.\.venv\Scripts\python.exe app.py
```

Then open http://127.0.0.1:5000. Use `desktop_app.py` for a desktop window, or `main.py` for the terminal.

The [full guide](docs/GUIDE.md) covers phone access, Telegram, connectors and every model option.

## Settings

All settings are optional environment variables. There is no `.env` loader.

| Variable | What it does | Default |
| --- | --- | --- |
| `WOLFEX_USER_NAME` | The name Wolfex calls you | not set |
| `WOLFEX_USE_LOCAL_LLM` | `false` uses Gemini instead of a local model | `true` |
| `WOLFEX_LOCAL_PROVIDER` | `ollama` or `lmstudio` | `ollama` |
| `WOLFEX_LOCAL_MODEL` | Name of the local model | `llama3.2:3b` |
| `WOLFEX_LOCAL_URL` | Address of the local model server | depends on the provider |
| `WOLFEX_WHISPER_MODEL` | Whisper model size, such as `small` or `medium` | `small` |
| `WOLFEX_WHISPER_LANGUAGE` | `en`, `ta` or `auto` | `en` |
| `WOLFEX_ACTIONS` | `off` uses fixed phrases only | `on` |
| `WOLFEX_HOME_CITY` | Your city, for travel and movie searches | not set |
| `GOOGLE_API_KEY` | Gemini key | not set |
| `ANTHROPIC_API_KEY` | Claude key. The AI MODEL panel can store it instead | not set |

## Privacy and security

- **Local by default.** The server listens only on `127.0.0.1` and refuses requests from other devices and other websites. Phone access is off until you turn it on.
- **Approval first.** Shutting down, creating files, changing memories and posting to GitHub wait for your yes.
- **Keys stay out of files.** Keys pasted into the panels go to Windows Credential Manager.
- **Personal data stays out of git.** Memory, voice profile, recordings, tasks, uploads, sign-in keys and certificates are all listed in [`.gitignore`](.gitignore). Keep it that way if you fork the project.
- **Cloud features send data out.** Gemini, Claude, web answers and Telegram send your messages to those services. Use a local model with connectors and Telegram off to keep chats on your PC.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

The tests replace the AI services, Telegram, Defender and PC actions with stand-ins, so they never lock or shut down your PC. The memory tests download ChromaDB's small embedding model the first time.

## Project layout

| Path | What is there |
| --- | --- |
| `app.py`, `desktop_app.py`, `main.py` | Ways to start Wolfex: web, desktop window, terminal |
| `brain.py`, `ai_model.py` | Conversation and the choice of AI model |
| `actions.py`, `action_agent.py` | The action list, and running it with approvals |
| `memory.py`, `memory_commands.py` | Long-term memory |
| `listen.py`, `speak.py`, `wake_word.py`, `speaker_id.py` | Voice |
| `tanglish_analyzer.py`, `tanglish_pronunciation.py` | Tanglish language detection and pronunciation |
| `connectors/` | GitHub, web answers, and movie, travel and shopping search |
| `local_only.py`, `phone_access.py`, `home_wifi.py` | Who may reach Wolfex |
| `telegram_link.py`, `security_watch.py` | Telegram chat and security alerts |
| `web/`, `tests/`, `docs/` | Interface, tests, and the full guide with screenshots |

## Limitations

- One user only. Every signed-in phone shares the same chat as the PC.
- Repeating reminders and Tanglish reminder times such as "5 manikku" are not supported yet.
- The speaker check is a convenience filter, not a security lock. The terminal version doesn't use it.
- Small local models sometimes pick the wrong action.
- Several outside services were tested only with stand-ins. The [guide](docs/GUIDE.md#verification-and-remaining-work) lists them.
