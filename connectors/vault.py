"""
Wolfex Assistant - Where connector tokens are kept
Windows Credential Manager, through the keyring package. Windows encrypts them for your
Windows account. There is no fallback to a plain file: if the safe store is missing,
signing in fails and says so.
"""

from actions import ActionError

SERVICE = "Wolfex connector"


def _store():
    try:
        import keyring
        from keyring.backends import fail
    except ImportError:
        raise ActionError("Wolfex needs one more package to keep your token safe. Close Wolfex, "
                          "run  py -3.11 -m pip install keyring  and start it again.") from None
    if isinstance(keyring.get_keyring(), fail.Keyring):
        raise ActionError("This PC has no safe place to keep the token, so I didn't save it.")
    return keyring


def _use(work):
    store = _store()
    try:
        return work(store)
    except Exception as error:
        # The error's own text could hold the token, so only its type is shown.
        raise ActionError(f"Windows Credential Manager didn't work ({type(error).__name__}).") from None


def save(connector_id, secret):
    _use(lambda store: store.set_password(SERVICE, connector_id, secret))


def load(connector_id):
    return _use(lambda store: store.get_password(SERVICE, connector_id))


def delete(connector_id):
    _use(lambda store: store.get_password(SERVICE, connector_id) is not None
         and store.delete_password(SERVICE, connector_id))
