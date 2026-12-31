"""
Wolfex Assistant - Connectors
A connector links Wolfex to one outside service, such as GitHub. You turn each one on
or off in the Connectors panel. While it is on, the AI can also choose its actions.

To add a connector, put one file in this folder that defines CONNECTOR. Nothing else
needs editing: the panel, on/off switch, sign-in and approvals come from it.

    from actions import Action, ActionError
    from connectors import Connector

    def _find_movies(args, context):
        rows = ...                       # raise ActionError("...") to tell the user what went wrong
        for row in rows:
            context.add_link(row["title"], row["url"], "7:30 PM, Rs 190")   # a card to click
        return "I found 3 shows: ..."    # shown, read aloud, and given to the AI

    CONNECTOR = Connector(
        id="movies", name="Movies", description="Find shows and open the booking page.",
        actions=(Action("movies_find", "Find movie shows in a city.", _find_movies,
                        {"city": {"type": "string", "description": "City"}}, outside=True),),
        examples='"what is playing in Chennai?" -> movies_find(city=Chennai)')

Rules for actions:
  * Names start with the connector's id and "_".
  * outside=True when it only reads and its result holds other people's text (web pages,
    listings, issues). Whoever wrote that text might try to give the AI orders, so for a
    while afterwards Wolfex asks you before any action you didn't word yourself.
  * risky=True plus summary=... when it changes, sends, books or buys anything.
  * match, if you add it, runs before the AI, for clear phrases that shouldn't depend on it.
    Return None for anything else, including a message that also asks for something else.
  * Keep the list short. Small local models choose worse from a long one.
"""

import importlib
import json
import os
import pkgutil
import threading
from dataclasses import dataclass, replace
from typing import Callable, Optional

from actions import ACTIONS, ActionError

SETTINGS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "connectors.json")


@dataclass(frozen=True)
class SignIn:
    """For a service that needs a token or key. The user pastes it into the Connectors
    panel, never the chat, and vault.py keeps it in Windows Credential Manager."""
    label: str           # what to paste, such as "GitHub token"
    help: str            # where to get it, in a sentence or two
    url: str             # the page that creates it
    check: Callable      # check(secret) -> account name to show, or raises ActionError


@dataclass(frozen=True)
class Connector:
    id: str              # lowercase letters, also the start of every action name
    name: str
    description: str
    actions: tuple
    examples: str = ""   # one or two lines that show the AI when to use the actions
    sign_in: Optional[SignIn] = None
    match: Optional[Callable] = None    # match(user_text) -> (action name, args) or None
    starts_on: bool = False    # on until the user turns it off; only for one that just reads


_lock = threading.RLock()
_connectors = {}
_problems = {}           # file name -> why it could not be loaded
_on = set()


def _read_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_setting(connector_id, **values):
    data = _read_settings()
    saved = data.get(connector_id)
    data[connector_id] = {**(saved if isinstance(saved, dict) else {}), **values}
    temp_file = SETTINGS_FILE + ".tmp"
    with open(temp_file, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(temp_file, SETTINGS_FILE)


def _setting(connector_id, name, default=None):
    saved = _read_settings().get(connector_id)
    return saved.get(name, default) if isinstance(saved, dict) else default


def _check(connector):
    if not connector.id.isalnum() or connector.id != connector.id.lower():
        raise ValueError("id must be lowercase letters and digits")
    for action in connector.actions:
        if not action.name.startswith(connector.id + "_"):
            raise ValueError(f"action {action.name} must start with {connector.id}_")
        if action.risky and (action.summary is None or action.outside):
            raise ValueError(f"risky action {action.name} needs a summary and can't be outside=True")


def _guarded(connector, action):
    """An approval can outlive the switch, so the switch is checked again at the last moment."""
    def run(args, context):
        if not is_on(connector.id):
            raise ActionError(f"The {connector.name} connector is turned off.")
        return action.run(args, context)
    return replace(action, run=run, connector=connector.id)


def load():
    """Finds the connectors in this folder and turns on the ones you had on. One that is
    broken is reported and skipped, so it can't stop Wolfex from starting."""
    with _lock:
        for module in pkgutil.iter_modules(__path__):
            if module.name == "vault" or module.name.startswith("_"):
                continue
            try:
                connector = importlib.import_module(f"{__name__}.{module.name}").CONNECTOR
                _check(connector)
                other = _connectors.get(connector.id)
                if other is not None and other is not connector:
                    raise ValueError(f"the id {connector.id} is already used")
            except Exception as error:
                print(f"[Connector {module.name} could not be loaded]: {error}")
                _problems[module.name] = str(error)
                continue
            _connectors[connector.id] = connector
            if _setting(connector.id, "on", connector.starts_on) is True:
                _switch(connector, True)


def _switch(connector, on):
    for action in connector.actions:
        if on:
            ACTIONS[action.name] = _guarded(connector, action)
        else:
            ACTIONS.pop(action.name, None)
    (_on.add if on else _on.discard)(connector.id)


def _get(connector_id):
    connector = _connectors.get(connector_id)
    if connector is None:
        raise ActionError("There is no such connector.")
    return connector


def is_on(connector_id):
    return connector_id in _on


def set_on(connector_id, on):
    with _lock:
        connector = _get(connector_id)
        _save_setting(connector_id, on=on)
        _switch(connector, on)


def sign_in(connector_id, secret):
    """Checks the secret with the service, stores it safely, and turns the connector on."""
    from connectors import vault
    connector = _get(connector_id)
    secret = secret.strip() if isinstance(secret, str) else ""
    if connector.sign_in is None or not secret:
        raise ActionError("Paste the token first.")
    account = connector.sign_in.check(secret)
    with _lock:
        vault.save(connector_id, secret)
        _save_setting(connector_id, account=account)
        set_on(connector_id, True)
    return account


def sign_out(connector_id):
    from connectors import vault
    with _lock:
        _get(connector_id)
        vault.delete(connector_id)    # first, so a failure here is never reported as signed out
        _save_setting(connector_id, account=None)
        set_on(connector_id, False)


def account(connector_id):
    """The signed-in account's name, or None."""
    return _setting(connector_id, "account")


def secret(connector_id):
    """For a connector's own actions. Never put it in a reply, a link or an error."""
    from connectors import vault
    value = vault.load(connector_id)
    if not value:
        raise ActionError(f"{_get(connector_id).name} isn't signed in. "
                          "Press CONNECTORS at the top of the window to sign in.")
    return value


def examples():
    """Extra lines for the prompt that small local models choose with."""
    return "".join("\n" + c.examples.strip() for c in list(_connectors.values())
                   if c.id in _on and c.examples)


def match_off(user_text):
    """The name of a turned-off connector that a clear phrase is meant for, or None."""
    for connector in list(_connectors.values()):
        if connector.id not in _on and connector.match is not None and _found(connector, user_text):
            return connector.name
    return None


def match(user_text):
    """The (action name, args) a clear phrase asks for, from the connectors that are on."""
    for connector in list(_connectors.values()):
        found = connector.id in _on and connector.match is not None and _found(connector, user_text)
        if found:
            return found
    return None


def _found(connector, user_text):
    try:
        found = connector.match(user_text)
    except Exception as error:
        print(f"[Connector {connector.id} match failed]: {error}")
        return None
    return found if found and found[0] in {a.name for a in connector.actions} else None


def describe():
    """What the Connectors panel shows. Never includes a secret."""
    with _lock:
        return {
            "connectors": [{
                "id": c.id, "name": c.name, "description": c.description, "on": c.id in _on,
                "asks_first": [a.name[len(c.id) + 1:].replace("_", " ") for a in c.actions if a.risky],
                "sign_in": c.sign_in and {"label": c.sign_in.label, "help": c.sign_in.help,
                                          "url": c.sign_in.url, "account": account(c.id)},
            } for c in sorted(_connectors.values(), key=lambda c: c.name)],
            "problems": [f"{name}: {why}" for name, why in _problems.items()],
        }
