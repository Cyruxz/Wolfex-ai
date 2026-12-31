"""Local desktop tools. App names resolve only to configured executable paths."""
import os
import shutil
import subprocess
import webbrowser
from urllib.parse import urlsplit

KNOWN_APPS = {
    'chrome': 'chrome.exe', 'notepad': 'notepad.exe',
    'calculator': 'calc.exe', 'explorer': 'explorer.exe',
    'vs code': 'Code.exe', 'visual studio code': 'Code.exe',
    'spotify': 'Spotify.exe', 'lm studio': 'LM Studio.exe',
}


def _windows_action(args, success):
    if os.name != 'nt':
        return 'This desktop action requires Windows.'
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=15)
        if result.returncode != 0:
            return 'Windows could not complete that action. Check the application or system settings.'
        return success
    except (OSError, subprocess.TimeoutExpired):
        return 'I could not complete that Windows action.'


def lock_pc():
    return _windows_action(['rundll32.exe', 'user32.dll,LockWorkStation'], 'Lock command sent to Windows.')


def mute_volume():
    return _windows_action(['powershell', '-NoProfile', '-Command',
        '(New-Object -ComObject WScript.Shell).SendKeys([char]173)'],
        'Toggled mute. This key switches between muted and unmuted.')


def open_app(app_name):
    command = KNOWN_APPS.get(app_name.lower().strip())
    if not command:
        return 'That app is not configured. Available apps: ' + ', '.join(KNOWN_APPS) + '.'
    # Full executable paths may be configured for apps not present on PATH.
    executable = command if os.path.isabs(command) and os.path.isfile(command) else shutil.which(command)
    if not executable:
        return f'I could not find {app_name}. Configure its executable path in device_control.py.'
    if os.path.splitext(executable)[1].lower() in ('.bat', '.cmd'):
        return 'Configure the application executable rather than a batch script.'
    try:
        subprocess.Popen([executable], shell=False)
        return f'Opening {app_name}.'
    except OSError:
        return f'I could not start {app_name}.'


def open_website(url):
    if any(c.isspace() or ord(c) < 32 for c in url) or '\\' in url:
        return 'Please provide a valid HTTP or HTTPS website address.'
    if '://' not in url:
        url = 'https://' + url
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('Invalid URL')
        parsed.port
    except ValueError:
        return 'Please provide a valid HTTP or HTTPS website address.'
    try:
        if webbrowser.open(url):
            return f'Opening {url}.'
        return 'I could not open your browser.'
    except webbrowser.Error:
        return 'I could not open your browser.'


def shutdown_pc(confirmed=False):
    if not confirmed:
        return "Save your work first. Say 'yes shutdown confirmed' within 60 seconds to schedule shutdown."
    return _windows_action(['shutdown', '/s', '/t', '30'],
        "Shutting down in 30 seconds. Say 'cancel shutdown' to stop it.")


def cancel_shutdown():
    return _windows_action(['shutdown', '/a'], 'Shutdown cancelled.')
