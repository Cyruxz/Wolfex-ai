"""
Wolfex Assistant - Security alerts
Watches this PC and Wolfex itself, and tells you when something looks wrong. It only reads what
Windows Defender and Wolfex already know. It never scans or changes anything.

  * Defender found a threat, or was turned off (asked every few minutes)
  * a new phone signed in to Wolfex, or several wrong sign-in codes were tried
  * another device or website kept trying to reach Wolfex
  * someone else wrote to your Telegram bot, or another program is using its token

It can't notice every attack, and it only runs while Wolfex does. Keep Defender on.
Every alert is also kept in security_log.txt on this PC.
"""

import base64
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime

FOLDER = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(FOLDER, "security_log.txt")
STATE_FILE = os.path.join(FOLDER, "security_seen.json")
CHECK_EVERY_SECONDS = 5 * 60
MAX_LOG_BYTES = 1024 * 1024

_deliver = None
_lock = threading.Lock()
_last_sent = {}      # what -> when, so that the same alert isn't repeated
_recent = {}         # what -> times it happened
_defender = {"checked": None, "problem": "Not checked yet."}

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$status = Get-MpComputerStatus
$names = @{}
Get-MpThreat | ForEach-Object { $names["$($_.ThreatID)"] = "$($_.ThreatName)" }
$found = @(Get-MpThreatDetection | Sort-Object InitialDetectionTime -Descending | Select-Object -First 50 |
  ForEach-Object { @{ id = "$($_.DetectionID)"; name = $names["$($_.ThreatID)"]; handled = [bool]$_.ActionSuccess } })
@{ mode = "$($status.AMRunningMode)"; on = [bool]$status.AntivirusEnabled -and [bool]$status.RealTimeProtectionEnabled
   threats = $found } | ConvertTo-Json -Depth 4 -Compress
"""


# ---------------------------------------------------------------- alerts

def report(what, level, happened, todo, quiet_seconds=3600):
    """Sends one alert, unless the same one was sent in the last quiet_seconds."""
    with _lock:
        now = time.monotonic()
        if _deliver is None or now - _last_sent.get(what, float("-inf")) < quiet_seconds:
            return False
        _last_sent[what] = now
    clock = datetime.now().strftime("%I:%M %p").lstrip("0")
    _log(what, level, happened)
    _deliver(f"{level}: {happened}\nTime: {clock}\nWhat to do: {todo}")
    return True


def count(what, times, seconds, *alert):
    """Reports only once this has happened several times in a short while."""
    with _lock:
        now = time.monotonic()
        seen = _recent[what] = [t for t in _recent.get(what, []) if now - t < seconds][-times:] + [now]
        if len(seen) < times:
            return False
    return report(what, *alert)


def _log(what, level, happened):
    try:
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > MAX_LOG_BYTES:
            os.replace(LOG_FILE, LOG_FILE + ".old")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {level}  {what}  {happened}\n")
    except OSError as error:
        print(f"[Security log failed: {type(error).__name__}]")


def test_alert():
    report("test", "Test alert", "nothing is wrong. Real alerts will look like this.", "nothing.", quiet_seconds=2)


# ---------------------------------------------------------------- things Wolfex notices itself

def request_refused(reason):
    if reason in ("another website", "unexpected address", "the public internet"):
        count("web:" + reason, 3, 600, "Warning",
              "a website or program kept trying to reach Wolfex on your PC. Wolfex refused it.",
              "close browser tabs you don't recognise. If it keeps happening, run a Defender scan.")
    elif reason.startswith(("another device", "a device outside", "a device that isn't", "an unknown device")):
        count("device", 5, 600, "Warning",
              "a device that isn't signed in kept trying to open Wolfex. Wolfex refused it.",
              "if it wasn't you, press PHONE on the PC and turn off Home Wi-Fi, then check who is on your Wi-Fi.")


def phone_signed_in(name):
    report(f"phone:{time.time()}", "Notice", f"a new {name} signed in to Wolfex.",
           "nothing if it was you. If not, press PHONE on the PC and sign it out.")


def wrong_phone_code():
    count("code", 3, 600, "Warning", "someone entered wrong Wolfex sign-in codes several times.",
          "if it wasn't you, press PHONE on the PC and turn off phone access.")


def telegram_stranger():
    report("stranger", "Notice", "someone else wrote to your Telegram bot. I didn't answer or read it to the AI.",
           "nothing. They can't use Wolfex.", quiet_seconds=24 * 3600)


def telegram_other_reader():
    # A restart of Wolfex can cause one clash with its own last request, so one is not enough.
    count("token", 4, 600, "Serious", "another program is using your Telegram bot's token.",
          "if you don't have a second Wolfex open, send /revoke to @BotFather, then paste the new token "
          "under TELEGRAM on the PC.")


# ---------------------------------------------------------------- Defender

def _read_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _ask_defender():
    script = base64.b64encode(_SCRIPT.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", script],
                            capture_output=True, text=True, errors="replace", timeout=90,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise OSError("Defender didn't answer")
    return json.loads(result.stdout)


def check_defender():
    """Compares Defender with the last check. The first check ever only remembers old threats."""
    try:
        now = _ask_defender()
        threats, on = now.get("threats") or [], now.get("on") is True
    except Exception as error:
        _defender["problem"] = f"I couldn't read Windows Defender ({type(error).__name__})."
        return
    _defender.update(checked=time.time(), problem="" if on else "Windows Defender is not protecting this PC.")
    before = _read_state()
    known = set(before.get("threats", []))
    if "threats" in before:
        for threat in threats:
            if threat["id"] in known:
                continue
            name = threat.get("name") or "a threat"
            if threat.get("handled"):
                report("threat:" + threat["id"], "Warning", f"Windows Defender found {name} and says it dealt with it.",
                       "open Windows Security on the PC, then Protection history, to check.")
            else:
                report("threat:" + threat["id"], "Serious", f"Windows Defender found {name} and may not have removed it.",
                       "open Windows Security on the PC, then Protection history, and follow its steps. "
                       "Don't sign in to your bank or email there until it's clean.")
    # With another antivirus, Defender is off from the start. That is normal, so only a change counts.
    was_on = before.get("on")
    if not on and (was_on or (was_on is None and now.get("mode") == "Normal")):
        report("defender off", "Serious", "Windows Defender's protection was turned off.",
               "if you didn't do this, open Windows Security on the PC and turn on Real-time protection.")
    temp_file = STATE_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump({"on": on, "threats": [t["id"] for t in threats]}, f)
    os.replace(temp_file, STATE_FILE)


def status():
    if sys.platform != "win32":
        return "Windows Defender is only checked on Windows."
    if _defender["checked"] is None or _defender["problem"]:
        return _defender["problem"]
    minutes = int((time.time() - _defender["checked"]) / 60)
    return f"Windows Defender is on. Checked {'just now' if minutes < 1 else f'{minutes} min ago'}."


def start(deliver):
    """deliver(text) shows an alert everywhere. It must return quickly."""
    global _deliver
    _deliver = deliver
    if sys.platform != "win32":
        return

    def run():
        while True:
            try:
                check_defender()
            except Exception as error:
                print(f"[Security check failed, retrying: {type(error).__name__}]")
            time.sleep(CHECK_EVERY_SECONDS)
    threading.Thread(target=run, name="wolfex-security", daemon=True).start()
