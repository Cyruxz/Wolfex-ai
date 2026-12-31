"""
Wolfex Assistant - Phone access (off until you turn it on from Wolfex on this PC).

There are two ways in, each with its own switch: Tailscale (home and away, below) and home Wi-Fi
(only at home, home_wifi.py). A phone signs in separately for each.

With Tailscale, the phone never connects to Wolfex directly. Tailscale, a private network between your own
devices, receives the phone's secure (HTTPS) request on this PC and hands it to Wolfex.
Wolfex itself still listens only on 127.0.0.1.

A phone request is allowed only when all of these are true:
  * phone access is turned on;
  * it arrived through Tailscale at this PC's own Tailscale address;
  * Tailscale says it comes from a device signed in to the same Tailscale account as this PC;
  * the phone holds a key that Wolfex gave it in exchange for a one-time code shown on this PC.

On home Wi-Fi the request must arrive at home_wifi.py's own address from inside the home network, and
devices that haven't signed in get nothing at all unless a one-time code is waiting to be used.

local_only.py calls check() for every request, including the chat channel.
"""

import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.cookies import CookieError, SimpleCookie

STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "phone_access.json")
COOKIE = "__Host-wolfex_phone"    # browsers accept this name only over HTTPS, for this one address
KEY_DAYS = 180                    # a phone not used for this long must sign in again
CODE_SECONDS = 5 * 60
CODE_TRIES = 5
HTTPS_PORT = 443

TAILSCALE, WIFI = "tailscale", "wifi"
SIGN_IN = "sign in first"         # check() returns this when the phone should see the sign-in page
NEED_CODE = "a device that isn't signed in, with no sign-in code waiting"
CHECKER = f"wolfex-check-{secrets.token_hex(8)}"    # how check_connection() knows its own test
DNS_PAGE = "https://login.tailscale.com/admin/dns"

# What a phone may load before it has signed in. None of it shows anything of yours.
SIGNED_OUT_PATHS = {"/phone/welcome", "/phone/sign-in", "/phone/app.webmanifest", "/sw.js"}
SIGNED_OUT_FOLDER = "/static/phone/"
# These act on the PC's own screen, or manage phone access, so they work only on the PC.
PC_ONLY_PATHS = {"/files/open", "/files/reveal"}
PC_ONLY_FOLDERS = ("/phone/admin/", "/connectors", "/brain", "/telegram")    # these hold sign-ins and keys

PROXY_HEADERS = ("HTTP_X_FORWARDED_FOR", "HTTP_X_FORWARDED_HOST", "HTTP_X_FORWARDED_PROTO", "HTTP_FORWARDED",
                 "HTTP_TAILSCALE_USER_LOGIN", "HTTP_TAILSCALE_FUNNEL_REQUEST")

_lock = threading.RLock()
_state = None
_code = None    # {"hash", "expires", "tries", "way"}
_wifi_hosts = set()
_last_try = {}    # way -> the last time a phone reached this PC, and why it was refused


class PhoneAccessError(Exception):
    """Phone access could not be changed. The message is shown to the user."""

    def __init__(self, message, link=None):
        super().__init__(message)
        self.link = link


# ---------------------------------------------------------------- saved state

def _load():
    global _state
    if _state is None:
        _state = {"enabled": False, "host": "", "login": "", "devices": []}
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                _state.update(saved)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            print(f"[Phone access stays off, couldn't read {STATE_FILE}: {e}]")
    return _state


def _save():
    temp_file = STATE_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(_state, f, indent=2)
    os.replace(temp_file, STATE_FILE)


def _hash(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- the check on every request

def is_forwarded(environ):
    """True if the request was passed on by Tailscale or another proxy, not sent by this PC's browser."""
    return any(name in environ for name in PROXY_HEADERS)


def _device_for(environ):
    try:
        cookie = SimpleCookie(environ.get("HTTP_COOKIE", "")).get(COOKIE)
    except CookieError:
        return None
    if cookie is None:
        return None
    given = _hash(cookie.value)
    for device in _load()["devices"]:
        if hmac.compare_digest(device["key_hash"], given):
            return device if time.time() - device["last_seen"] < KEY_DAYS * 86400 else None
    return None


def _came_from_another_website(environ, host, path):
    origin = environ.get("HTTP_ORIGIN")
    if origin is not None and origin.lower() != f"https://{host}":
        return True
    opens_page = (environ.get("REQUEST_METHOD") == "GET"
                  and environ.get("HTTP_SEC_FETCH_MODE", "navigate") == "navigate"
                  and environ.get("HTTP_SEC_FETCH_DEST", "document") == "document")
    return (environ.get("HTTP_SEC_FETCH_SITE", "none") not in ("none", "same-origin")
            and not (opens_page and path in ("/", "/phone/welcome")))


def _tailscale_problem(environ, host):
    state = _load()
    if not state["enabled"]:
        return "another device, and phone access is off"
    if not state["host"] or host != state["host"]:
        return "unexpected address"
    if "HTTP_TAILSCALE_FUNNEL_REQUEST" in environ:
        return "the public internet"
    login = environ.get("HTTP_TAILSCALE_USER_LOGIN", "").lower()
    if not login or login != state["login"]:
        return "a device outside your Tailscale account"
    return None


def _wifi_problem(environ, host):
    if not wifi().get("enabled") or not _wifi_hosts:
        return "another device, and home Wi-Fi access is off"
    try:
        sender = ipaddress.ip_address(environ.get("REMOTE_ADDR", ""))
    except ValueError:
        return "an unknown device"
    if not sender.is_private or is_forwarded(environ):
        return "a device outside your home network"
    return None if host in _wifi_hosts else "unexpected address"


def check(environ):
    """Returns None if this phone request is allowed, SIGN_IN, or why it is refused.
    Allowed requests from a signed-in phone get environ["wolfex.phone"] = the phone's id."""
    way = WIFI if environ.get("wolfex.home_wifi") else TAILSCALE
    with _lock:
        result = _check(environ, way)
        if environ.get("HTTP_USER_AGENT") != CHECKER:
            _last_try[way] = {"at": time.time(), "refused": None if result == SIGN_IN else result}
        return result


def _check(environ, way):
    host, path = environ.get("HTTP_HOST", "").lower(), environ.get("PATH_INFO", "")
    problem = (_wifi_problem if way == WIFI else _tailscale_problem)(environ, host)
    if problem:
        return problem
    if _came_from_another_website(environ, host, path):
        return "another website"
    if path in PC_ONLY_PATHS or path.startswith(PC_ONLY_FOLDERS):
        return "only works on the PC"

    device = _device_for(environ)
    if device is not None and _way_of(device) == way:
        environ["wolfex.phone"] = device["id"]
        if time.time() - device["last_seen"] > 3600:
            device["last_seen"] = time.time()
            _save()
        return None
    if path in SIGNED_OUT_PATHS or path.startswith(SIGNED_OUT_FOLDER):
        # Tailscale already proved that it's your own device. On Wi-Fi it could be a guest's, so
        # they see nothing unless you are signing a phone in right now.
        return None if way == TAILSCALE or _code_waiting(way) else NEED_CODE
    return SIGN_IN


def _way_of(device):
    return device.get("way", TAILSCALE)    # phones signed in before home Wi-Fi existed


def _way_is_on(way):
    return bool(wifi().get("enabled")) if way == WIFI else _load()["enabled"]


def is_active(device_id):
    """False once this phone's connection is off or the phone was signed out."""
    with _lock:
        return any(d["id"] == device_id and _way_is_on(_way_of(d)) for d in _load()["devices"])


def allowed_origins():
    with _lock:
        state = _load()
        origins = {f"https://{host}" for host in _wifi_hosts} if wifi().get("enabled") else set()
        if state["enabled"] and state["host"]:
            origins.add(f"https://{state['host']}")
        return origins


# ---------------------------------------------------------------- home Wi-Fi settings (home_wifi.py)

def wifi():
    with _lock:
        return dict(_load().get("wifi") or {})


def set_wifi(**changes):
    global _code
    with _lock:
        _load()["wifi"] = {**wifi(), **changes}
        if changes.get("enabled") is False and _code and _code["way"] == WIFI:
            _code = None
        _save()


def set_wifi_hosts(hosts):
    """The addresses open right now. Empty means every home Wi-Fi request is refused."""
    global _wifi_hosts
    with _lock:
        _wifi_hosts = set(hosts)


# ---------------------------------------------------------------- one-time code and sign-in

def _code_waiting(way=None):
    return _code is not None and time.monotonic() < _code["expires"] and way in (None, _code["way"])


def new_code(way=TAILSCALE):
    """An 8-digit code for one phone. A new code replaces the old one."""
    global _code
    with _lock:
        if not _way_is_on(way):
            raise PhoneAccessError("Turn on phone access first.")
        code = f"{secrets.randbelow(10 ** 8):08d}"
        _code = {"hash": _hash(code), "expires": time.monotonic() + CODE_SECONDS, "tries": CODE_TRIES, "way": way}
        return code


def sign_in(code, name, way=TAILSCALE):
    """Swaps a correct code for the phone's own key. Returns the key, or None."""
    global _code
    with _lock:
        if not _way_is_on(way) or _code is None or _code["way"] != way:
            return None
        if time.monotonic() > _code["expires"]:
            _code = None
            return None
        if not hmac.compare_digest(_code["hash"], _hash(re.sub(r"\D", "", str(code)))):
            _code["tries"] -= 1
            if _code["tries"] <= 0:
                _code = None
            return None
        _code = None
        key = secrets.token_urlsafe(32)
        _state["devices"].append({"id": secrets.token_urlsafe(8), "name": name, "key_hash": _hash(key),
                                  "added": time.time(), "last_seen": time.time(), "push": None, "way": way})
        _save()
        return key


def remove_device(device_id):
    with _lock:
        state = _load()
        state["devices"] = [d for d in state["devices"] if d["id"] != device_id]
        _save()


def status():
    """For the panel on the PC. Leaves out keys."""
    with _lock:
        state = _load()
        return {"enabled": state["enabled"],
                "address": f"https://{state['host']}" if state["enabled"] else "",
                "code_waiting": _code_waiting(),
                "last_try": {way: {**last, "seconds": int(time.time() - last["at"])} for way, last in _last_try.items()},
                "phones": [{"id": d["id"], "name": d["name"], "added": d["added"], "last_seen": d["last_seen"],
                            "way": _way_of(d), "notifications": bool(d.get("push"))} for d in state["devices"]]}


# ---------------------------------------------------------------- notification details (phone_push.py)

def set_push(device_id, subscription):
    with _lock:
        for device in _load()["devices"]:
            if device["id"] == device_id:
                device["push"] = subscription
                _save()


def push_targets():
    with _lock:
        return [(d["id"], d["push"]) for d in _load()["devices"] if d.get("push") and _way_is_on(_way_of(d))]


def push_contact():
    """Apple wants an address with every notification. No personal one is given."""
    with _lock:
        state = _load()
        return f"https://{state['host']}" if state["enabled"] and state["host"] else "mailto:wolfex@example.com"


def push_key(make):
    """The key that proves notifications come from your Wolfex, made on first use."""
    with _lock:
        state = _load()
        if not state.get("push_key"):
            state["push_key"] = make()
            _save()
        return state["push_key"]


# ---------------------------------------------------------------- turning it on and off with Tailscale

def _tailscale(*args, timeout=20):
    """Runs one fixed Tailscale command. Returns (worked, output)."""
    program = shutil.which("tailscale")
    if program is None:
        folders = [os.environ.get(name) for name in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)")]
        places = [os.path.join(folder, "Tailscale", "tailscale.exe") for folder in folders if folder]
        program = next((place for place in places if os.path.isfile(place)), None)
        if program is None:
            raise PhoneAccessError("Tailscale isn't installed on this PC yet. Install it, sign in, then try again.",
                                   "https://tailscale.com/download")
    try:
        done = subprocess.run([program, *args], capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        ok, parts = done.returncode == 0, (done.stdout, done.stderr)
    except subprocess.TimeoutExpired as e:
        ok, parts = False, (e.stdout, e.stderr)
    except OSError as e:
        raise PhoneAccessError(f"I couldn't run Tailscale: {e}") from None
    return ok, "\n".join((p or b"").decode("utf-8", "replace") for p in parts).strip()


def _tailscale_json(*args):
    ok, output = _tailscale(*args)
    try:
        return json.loads(output[output.index("{"):output.rindex("}") + 1])
    except ValueError:
        if ok:
            return {}
        raise PhoneAccessError("Tailscale isn't answering. Open the Tailscale app on this PC, sign in, "
                               "and try again.") from None


def _served(host):
    """What Tailscale already serves at our address: (handlers, whether it is open to the internet)."""
    config = _tailscale_json("serve", "status", "--json")
    name = f"{host}:{HTTPS_PORT}"
    web = (config.get("Web") or {}).get(name) or {}
    return web.get("Handlers") or {}, bool((config.get("AllowFunnel") or {}).get(name))


def _this_pc(info):
    """This PC's Tailscale address and account, or a PhoneAccessError that says what to fix."""
    state = info.get("BackendState")
    if state == "NeedsMachineAuth":
        raise PhoneAccessError("This PC is waiting for approval in your Tailscale account. Open the link, approve "
                               "this PC, and try again.", "https://login.tailscale.com/admin/machines")
    if state == "Stopped":
        raise PhoneAccessError("Tailscale is installed but turned off. Click the Tailscale icon near the clock on "
                               "this PC, choose Connect, and try again.")
    me = info.get("Self") or {}
    host = str(me.get("DNSName", "")).rstrip(".").lower()
    if state != "Running" or not host:
        raise PhoneAccessError("Tailscale is installed but not signed in. Click the Tailscale icon near the clock on "
                               "this PC, sign in, and try again.")
    login = str(((info.get("User") or {}).get(str(me.get("UserID"))) or {}).get("LoginName", "")).lower()
    if not login or me.get("Tags"):
        raise PhoneAccessError("This PC isn't signed in to Tailscale with a personal account, "
                               "so I can't tell which phone is yours.")
    if (info.get("CurrentTailnet") or {}).get("MagicDNSEnabled") is False:
        raise PhoneAccessError("Your Tailscale account has MagicDNS turned off, so the iPhone can't find this PC by "
                               "name. Open the link, turn on MagicDNS, and try again.", DNS_PAGE)
    return host, login


def _need_https(info, host):
    if host not in [str(name).lower() for name in info.get("CertDomains") or []]:
        raise PhoneAccessError("Secure (HTTPS) addresses are off in your Tailscale account. Open the link, press "
                               "Enable HTTPS near the bottom, and try again.", DNS_PAGE)


def _need_incoming():
    try:
        blocked = _tailscale_json("debug", "prefs").get("ShieldsUp") is True
    except PhoneAccessError:
        return    # an older Tailscale without this command
    if blocked:
        raise PhoneAccessError("Tailscale on this PC blocks incoming connections. Click its icon near the clock, open "
                               "Preferences, tick Allow incoming connections, and try again.")


def turn_on(port):
    """Returns a note for the user, or ''."""
    host, login = _this_pc(_tailscale_json("status", "--json"))
    _need_incoming()

    target = f"http://127.0.0.1:{port}"
    handlers, public = _served(host)
    if any(path != "/" or handler.get("Proxy") != target for path, handler in handlers.items()):
        raise PhoneAccessError("Tailscale on this PC is already sharing something else at this address, "
                               "so I left it alone. Stop sharing that first.")
    if public:
        raise PhoneAccessError("Tailscale Funnel is on for this address, which would put it on the public internet. "
                               "Turn Funnel off first.")

    ok, output = _tailscale("serve", "--bg", f"--https={HTTPS_PORT}", target, timeout=30)
    handlers, public = _served(host)
    if public or (handlers.get("/") or {}).get("Proxy") != target:
        link = re.search(r"https://login\.tailscale\.com/\S+", output)
        if link:
            raise PhoneAccessError("Tailscale needs your permission once to use secure (HTTPS) addresses. "
                                   "Open the link, allow HTTPS, then press Turn on again.", link.group())
        if "access denied" in output.lower() or "access is denied" in output.lower():
            raise PhoneAccessError("Windows didn't let Wolfex change Tailscale. Tailscale may belong to another "
                                   "Windows user on this PC. Sign in to Windows as that user, or close Wolfex, "
                                   "right-click its start file, choose Run as administrator, and press Turn on once.")
        if "flag provided but not defined" in output.lower() or "unknown flag" in output.lower():
            raise PhoneAccessError("Tailscale on this PC is too old. Update it, then try again.",
                                   "https://tailscale.com/download")
        raise PhoneAccessError("Tailscale couldn't set up the private address. It said: "
                               + (output[-300:] or ("nothing" if ok else "it took too long")))
    _need_https(_tailscale_json("status", "--json"), host)
    with _lock:
        _load().update(enabled=True, host=host, login=login)
        _save()
    if not _answers(host):
        return ("Phone access is on, but the address didn't answer yet. The first time can take a minute or two. "
                "Then press Check connection.")
    return ""


def _answers(host, timeout=40):
    """Opens our own address through Tailscale. The first visit also makes Tailscale fetch its certificate,
    so the iPhone doesn't have to wait for that. Any answer counts, even a refusal."""
    trust_any = ssl.create_default_context()    # only asks for an answer and sends nothing private
    trust_any.check_hostname = False
    trust_any.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPSHandler(context=trust_any))
    try:
        opener.open(urllib.request.Request(f"https://{host}/", headers={"User-Agent": CHECKER}), timeout=timeout).close()
    except urllib.error.HTTPError as e:
        return e.code < 500
    except (OSError, ValueError):
        return False
    return True


def check_connection(port):
    """Looks for what stops the iPhone, in order. Returns [{"ok", "text", "link"}], ending at the first problem."""
    found = []

    def good(text):
        found.append({"ok": True, "text": text, "link": None})

    try:
        info = _tailscale_json("status", "--json")
        host, login = _this_pc(info)
        good(f"This PC is connected to Tailscale as {login}.")
        _need_incoming()
        _need_https(info, host)
        with _lock:
            saved = dict(_load())
        if (host, login) != (saved["host"], saved["login"]):
            raise PhoneAccessError("This PC's Tailscale name or account changed. Press Turn off, then Turn on. "
                                   "Your phone will then need a new sign-in.")
        handlers, public = _served(host)
        if public or (handlers.get("/") or {}).get("Proxy") != f"http://127.0.0.1:{port}":
            raise PhoneAccessError("Tailscale isn't passing the address to Wolfex. Press Turn off, then Turn on.")
        if not _answers(host):
            raise PhoneAccessError("This PC's private address didn't answer from here. If you just turned it on, wait "
                                   "two minutes and check again. If it stays like this, restart Tailscale.")
        good("The private address works on this PC.")

        mine = str((info.get("Self") or {}).get("UserID"))
        phones = [p for p in (info.get("Peer") or {}).values() if str(p.get("OS", "")).lower() == "ios"]
        same = [p for p in phones if str(p.get("UserID")) == mine]
        if not same:
            raise PhoneAccessError(
                f"No iPhone is signed in to this Tailscale account. On the iPhone, open Tailscale and sign in as {login}, "
                "with the same sign-in button (Google, Apple, Microsoft) that you used on the PC.")
        if not any(p.get("Online") for p in same):
            raise PhoneAccessError("Your iPhone is in the account but not connected. Open Tailscale on the iPhone and "
                                   "turn the switch on.")
        good("Your iPhone is connected to Tailscale.")
        with _lock:
            last = _last_try.get(TAILSCALE)
        if last is None:
            raise PhoneAccessError(f"The iPhone hasn't reached Wolfex since it started. In Safari on the iPhone, "
                                   f"open https://{host}/phone/welcome")
        if last["refused"]:
            raise PhoneAccessError(f"The iPhone's last try was refused: {last['refused']}.")
        good("The iPhone reached Wolfex.")
    except PhoneAccessError as e:
        found.append({"ok": False, "text": str(e), "link": e.link})
    return found


def turn_off():
    """Blocks phones at once, then removes the Tailscale address. Returns a note if that part failed."""
    global _code
    with _lock:
        state = _load()
        was_on = state["enabled"]
        state["enabled"] = False
        if _code and _code["way"] == TAILSCALE:
            _code = None
        _save()
    if not was_on:
        return ""
    try:
        ok, _ = _tailscale("serve", f"--https={HTTPS_PORT}", "off")
    except PhoneAccessError:
        ok = False
    return "" if ok else ("Phones are blocked, but Tailscale still holds the private address. "
                          f"To remove it, run: tailscale serve --https={HTTPS_PORT} off")
