"""
Wolfex Assistant - Which AI model answers
Three choices: a local model (Ollama or LM Studio), Google Gemini, or Claude.

Pick one with the AI MODEL button in Wolfex on the PC. The choice is kept in ai_model.json.
Until you pick one there, the settings in config.py decide, as before. Keys pasted into
that panel are kept in Windows Credential Manager (see connectors/vault.py), never in a file.

To offer another Claude model, add its ID to CLAUDE_MODELS.
"""

import base64
import io
import json
import os
import threading

import config
from actions import ActionError

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_model.json")

CLAUDE_MODELS = {    # the first one is the default
    "claude-opus-5-6": ("Claude Opus 5.6", "Smartest of the three"),
    "claude-sonnet-5-6": ("Claude Sonnet 5.6", "Faster and half the price"),
    "claude-haiku-5-5": ("Claude Haiku 5.5", "Fastest, cheapest by far"),
}
CLAUDE_URL = "https://api.anthropic.com"    # fixed, so your key is never sent anywhere else
CUT_OFF = "max_tokens"

_lock = threading.RLock()
_claude = None    # (key, client)
_gemini = None    # the same. Kept, because the package closes a client nobody holds


# ---------------------------------------------------------------- the choice

def _settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data):
    temp_file = SETTINGS_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(temp_file, SETTINGS_FILE)


def provider():
    """"local", "gemini" or "claude"."""
    saved = _settings().get("provider")
    if saved in ("local", "gemini", "claude"):
        return saved
    return "local" if config.USE_LOCAL_LLM else "gemini"


def claude_model():
    return _settings().get("claude_model") or next(iter(CLAUDE_MODELS))


def label():
    """Short name for the BRAIN badge."""
    if provider() == "claude":
        return CLAUDE_MODELS.get(claude_model(), (claude_model(),))[0]
    return "cloud (Gemini)" if provider() == "gemini" else f"local ({config.LOCAL_LLM_PROVIDER})"


def choose(name, model=None, new_key=None):
    """Checks the choice, then saves it. Raises ActionError, changing nothing, if it can't work."""
    from connectors import vault
    new_key = new_key.strip() if isinstance(new_key, str) else ""
    if name not in ("local", "gemini", "claude"):
        raise ActionError("Pick one of the AI models first.")
    settings = {**_settings(), "provider": name}
    if name == "claude":
        model = model or claude_model()
        if model not in CLAUDE_MODELS and model != claude_model():
            raise ActionError("I don't know that Claude model.")
        _check_claude(new_key or key("claude"), model)
        settings["claude_model"] = model
    elif name == "gemini":
        if new_key:
            _check_gemini(new_key)
        else:
            key("gemini")
    with _lock:
        if new_key and name != "local":
            vault.save(f"brain:{name}", new_key)
        _save(settings)


def forget_key(name):
    """Deletes a saved key. If that model was in use, config.py decides again."""
    from connectors import vault
    if name not in ("gemini", "claude"):
        raise ActionError("There is no key to remove.")
    with _lock:
        vault.delete(f"brain:{name}")
        settings = _settings()
        if settings.get("provider") == name:
            settings.pop("provider")
            _save(settings)


def key(name):
    """The key from the panel, or else from config.py or the environment."""
    value, _ = _find_key(name)
    if not value:
        raise ActionError(f"There is no {name.capitalize()} key yet. Press AI MODEL at the top of "
                          "Wolfex on your PC and paste one there.")
    return value


def _find_key(name):
    from connectors import vault
    try:
        saved, problem = vault.load(f"brain:{name}"), None
    except ActionError as error:
        saved, problem = None, error
    if saved:
        return saved, "saved"
    outside = config.GOOGLE_API_KEY if name == "gemini" else os.environ.get("ANTHROPIC_API_KEY", "")
    if not outside and problem:
        raise problem
    return outside, "settings" if outside else None


def _key_source(name):
    try:
        return _find_key(name)[1]
    except ActionError:
        return None


def describe():
    """What the AI MODEL panel shows. Never includes a key."""
    return {"provider": provider(), "claude_model": claude_model(), "options": [
        {"id": "claude", "name": "Claude", "key": _key_source("claude"),
         "description": "By Anthropic. Paid per use, with prepaid credit. Your messages go to Anthropic.",
         "key_label": "Claude API key", "key_url": "https://platform.claude.com/settings/keys",
         "models": [{"id": m, "name": n, "note": note} for m, (n, note) in CLAUDE_MODELS.items()]},
        {"id": "gemini", "name": "Google Gemini", "key": _key_source("gemini"),
         "description": f"Uses {config.GEMINI_MODEL}. Your messages go to Google.",
         "key_label": "Gemini API key", "key_url": "https://aistudio.google.com/apikey"},
        {"id": "local", "name": "On this PC", "key": None,
         "description": f"{config.LOCAL_LLM_MODEL} in {config.LOCAL_LLM_PROVIDER}. Free and private."},
    ]}


# ---------------------------------------------------------------- Gemini

def gemini_client():
    global _gemini
    from google import genai
    value = key("gemini")
    with _lock:
        if _gemini is None or _gemini[0] != value:
            _gemini = (value, genai.Client(api_key=value))
        return _gemini[1]


def _check_gemini(value):
    from google import genai
    try:
        client = genai.Client(api_key=value)
        client.models.get(model=config.GEMINI_MODEL)
    except Exception as error:
        raise ActionError(f"Google didn't accept that key ({type(error).__name__}).") from None


# ---------------------------------------------------------------- Claude

def _new_claude(value):
    try:
        import anthropic
    except ImportError:
        raise ActionError('Wolfex needs one more package for Claude. Close Wolfex, run  '
                          'py -3.11 -m pip install "anthropic>=2.25"  and start it again.') from None
    return anthropic.Anthropic(api_key=value, base_url=CLAUDE_URL, timeout=60.0, max_retries=1)


def _claude_client():
    global _claude
    value = key("claude")
    with _lock:
        if _claude is None or _claude[0] != value:
            _claude = (value, _new_claude(value))
        return _claude[1]


def _check_claude(value, model):
    """Asks Anthropic whether this key may use this model. Costs nothing."""
    client = _new_claude(value)
    try:
        client.models.retrieve(model)
    except Exception as error:
        raise ActionError(explain(error)) from None


def explain(error):
    """An error from Claude or Gemini in words the user can act on. The full one goes to the
    black window, never to the chat."""
    if isinstance(error, ActionError):
        return str(error)
    print(f"[AI model error] {type(error).__name__}: {error}")
    if type(error).__module__.startswith("google.genai"):
        return _explain_gemini(error)
    if type(error).__module__.partition(".")[0] == "httpx" and provider() == "gemini":
        return "I couldn't reach Google Gemini, or it took too long. Please try again."
    try:
        import anthropic
    except ImportError:
        return "Something went wrong with the AI model. Please try again."
    if _out_of_credit(error):
        return ("Your Claude credit has run out. Add credit under Billing on platform.claude.com, or press "
                "AI MODEL on your PC and switch to another model.")
    if isinstance(error, anthropic.AuthenticationError):
        return "Anthropic didn't accept the Claude key. Press AI MODEL on your PC and paste a working one."
    if isinstance(error, anthropic.NotFoundError):
        return "Your Anthropic account can't use this Claude model. Press AI MODEL on your PC and pick another."
    if isinstance(error, anthropic.RateLimitError):
        return "You've reached a Claude limit for now. Wait a minute, or check your limits on platform.claude.com."
    if isinstance(error, anthropic.APITimeoutError):
        return "Claude took too long to answer. Please try again."
    if isinstance(error, anthropic.APIStatusError):
        if error.status_code >= 500:
            return "Claude is having trouble right now. Please try again in a minute."
        if "usage limit" in str(error.message).lower():
            return "You've reached the spending limit set on platform.claude.com. Raise it there, or switch with AI MODEL."
        return "Claude couldn't answer that. Try saying it another way, or start a new conversation."
    if isinstance(error, anthropic.APIConnectionError):
        return "I couldn't reach Claude. Check your internet connection."
    return "Something went wrong with the AI model. Please try again."


def _out_of_credit(error):
    return getattr(error, "status_code", None) == 402 or "credit balance" in str(error).lower()


def is_account_problem(error):
    """True when asking again can't help: no credit, a used-up limit, or a refused key."""
    code = getattr(error, "status_code", None) or getattr(error, "code", None)
    return code in (401, 402, 403, 429) or _out_of_credit(error)


def _explain_gemini(error):
    code, text = getattr(error, "code", None), str(error).lower()
    if code == 429:
        return ("You've reached your Gemini limit for now. Wait a minute and try again. If it keeps happening, the "
                "day's free use is finished: check it on aistudio.google.com, or switch with AI MODEL on your PC.")
    if code in (401, 403) or "api key" in text or "api_key" in text:
        return "Google didn't accept the Gemini key. Press AI MODEL on your PC and paste a working one."
    if code == 404:
        return "Your Google key can't use this Gemini model. Press AI MODEL on your PC and pick another model."
    if code and code >= 500:
        return "Gemini is having trouble right now. Please try again in a minute."
    return "Gemini couldn't answer that. Try saying it another way."


def ask_claude(system, messages, model=None, tools=None, max_tokens=8000, effort="low", timeout=60.0):
    """One request. max_tokens also has to hold Claude's own thinking, so it is generous."""
    model = model or claude_model()
    request = {}
    if tools:
        request["tools"] = tools
    if system:
        # Marks the tools and prompt for reuse, so later messages cost much less.
        request["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    if "haiku" not in model:
        # If a safety filter wrongly stops a request, Anthropic retries it on another Claude model.
        request.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    return _claude_client().with_options(timeout=timeout).beta.messages.create(
        model=model, max_tokens=max_tokens, messages=messages,
        output_config={"effort": effort}, **request)


def claude_text(response):
    if response.stop_reason == "refusal":
        return "Sorry, I can't help with that one."
    return "".join(b.text for b in response.content if b.type == "text").strip()


def claude_history(history):
    """Plain {"role", "content"} history in the form Claude accepts: it starts with the user,
    and nothing is empty."""
    messages = [{"role": m["role"], "content": m["content"] or "(nothing)"} for m in history]
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    return messages


def claude_once(prompt, system="", images=()):
    """A single longer task, such as writing or editing a file. Raises instead of returning
    half an answer, so that a cut-off file is never saved."""
    content = [_claude_image(data) for data, _ in images] + [{"type": "text", "text": prompt}]
    try:
        response = ask_claude(system, [{"role": "user", "content": content}],
                              max_tokens=16000, effort="medium", timeout=240.0)
    except Exception as error:
        raise ActionError(explain(error)) from error
    if response.stop_reason == "refusal":
        raise ActionError("Claude declined that request.")
    if response.stop_reason == CUT_OFF:
        raise ActionError("That was too long for one answer. Try a smaller piece.")
    return claude_text(response)


def _claude_image(data):
    """Claude takes JPEG, PNG, GIF and WebP up to a size limit. Anything else becomes a JPEG."""
    from PIL import Image, ImageOps
    with Image.open(io.BytesIO(data)) as image:
        kind = image.format
        if kind not in ("JPEG", "PNG", "GIF", "WEBP") or len(data) > 3_500_000 or max(image.size) > 8000:
            image = ImageOps.exif_transpose(image).convert("RGBA")
            image.thumbnail((2576, 2576))
            page = Image.new("RGB", image.size, "white")
            page.paste(image, mask=image.getchannel("A"))
            buffer = io.BytesIO()
            page.save(buffer, "JPEG", quality=88)
            data, kind = buffer.getvalue(), "JPEG"
    return {"type": "image", "source": {"type": "base64", "media_type": f"image/{kind.lower()}",
                                        "data": base64.standard_b64encode(data).decode()}}
