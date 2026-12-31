"""
Wolfex Assistant - Windows Notifications
Shows a normal Windows pop-up, so a reminder is visible even when the Wolfex window is
hidden. Uses what Windows already has (PowerShell), so there is nothing to install.

Try it with: py -3.11 notify.py
"""

import base64
import os
import subprocess
import sys
import threading

APP_ID = "Wolfex.Assistant"   # Windows files the pop-ups under this; the user sees "Wolfex"

# The text arrives through environment variables and is added as plain text, so nothing
# in a reminder can run as a command or break the pop-up.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml('<toast duration="long"><visual><binding template="ToastGeneric"><text/><text/></binding></visual></toast>')
$lines = $xml.GetElementsByTagName('text')
[void]$lines.Item(0).AppendChild($xml.CreateTextNode($env:WOLFEX_TOAST_TITLE))
[void]$lines.Item(1).AppendChild($xml.CreateTextNode($env:WOLFEX_TOAST_TEXT))
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:WOLFEX_TOAST_APP).Show($toast)
"""


def _register_app():
    """Tells Windows to label the pop-ups "Wolfex". Only touches the current user's settings."""
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                          rf"Software\Classes\AppUserModelId\{APP_ID}") as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_EXPAND_SZ, "Wolfex")


def _show(title, text):
    """Shows the pop-up and waits for it to be handed to Windows. Returns True if that worked."""
    try:
        _register_app()
        env = dict(os.environ, WOLFEX_TOAST_APP=APP_ID,
                   WOLFEX_TOAST_TITLE=title.replace("\0", ""), WOLFEX_TOAST_TEXT=text.replace("\0", ""))
        script = base64.b64encode(_SCRIPT.encode("utf-16-le")).decode("ascii")
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", script],
            env=env, capture_output=True, text=True, errors="replace", timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode != 0:
            print(f"[Notification error]: {result.stderr.strip()[:500]}")
        return result.returncode == 0
    except Exception as e:
        print(f"[Notification error]: {e}")
        return False


def show_notification(title, text):
    """Shows a Windows pop-up without holding up the caller. Does nothing on other systems."""
    if sys.platform != "win32":
        return
    threading.Thread(target=_show, args=(title, text), daemon=True).start()


if __name__ == "__main__":
    if sys.platform != "win32":
        print("Notifications only work on Windows.")
    elif _show("Wolfex reminder", "This is a test. Reminders will look like this."):
        print("Sent. If nothing appeared, check that Do Not Disturb is off and that "
              "notifications are on in Windows Settings > System > Notifications.")
