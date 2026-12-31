"""Explicit desktop commands, with a short-lived shutdown confirmation."""
import re
import time
import device_control

_shutdown_requested_at = None
CONFIRMATION_SECONDS = 60


def handle_device_command(user_text):
    global _shutdown_requested_at
    text = user_text.strip().lower().rstrip('.!')
    if text == 'cancel shutdown':
        _shutdown_requested_at = None
        return device_control.cancel_shutdown()
    if text in ('shut down my pc', 'shutdown my pc', 'shut down the pc'):
        _shutdown_requested_at = time.monotonic()
        return device_control.shutdown_pc(confirmed=False)
    if text == 'yes shutdown confirmed':
        requested = _shutdown_requested_at
        _shutdown_requested_at = None
        if requested is None or time.monotonic() - requested > CONFIRMATION_SECONDS:
            return 'No recent shutdown request. Ask me to shut down your PC first.'
        return device_control.shutdown_pc(confirmed=True)
    # Any intervening request invalidates a pending confirmation.
    _shutdown_requested_at = None
    if text in ('lock my pc', 'lock the pc', 'lock my computer', 'lock computer'):
        return device_control.lock_pc()
    if text in ('mute', 'mute volume', 'mute sound'):
        return device_control.mute_volume()
    match = re.fullmatch(r'open (?:the )?(?:(app|website) )?(.+)', text)
    if match:
        kind, target = match.groups()
        if kind == 'website' or (kind != 'app' and '.' in target and ' ' not in target):
            return device_control.open_website(target)
        return device_control.open_app(target)
    return None
