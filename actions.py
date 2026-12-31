"""
Wolfex Assistant - Action list
Every action the AI model is allowed to choose, in one place. The model can only
name an action from ACTIONS and fill in its fields; it never supplies code or commands.

Actions for an outside service, such as GitHub, live in connectors/ instead.

To add an action: write a small function and add one Action(...) entry below.
Set risky=True for anything that deletes, creates or changes files, or is hard to
undo. action_agent.py will then wait for your approval before running it.
"""

import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import urlsplit

import device_control


# True while answering a signed-in phone, so that pages can open there instead of on the PC.
asked_from_phone = ContextVar("asked_from_phone", default=False)


class ActionError(Exception):
    """The action could not run. The message is shown to the user and the model."""


@dataclass
class Context:
    """State for one user request."""
    completed_tasks: list = field(default_factory=list)
    created_files: list = field(default_factory=list)
    user_text: str = ""    # the user's own message, when the model chose the actions
    links: list = field(default_factory=list)

    def add_link(self, title, url, note=""):
        """Shows a card under the reply that opens a web page. Only https pages are accepted."""
        parts = urlsplit(str(url))
        if parts.scheme == "https" and parts.hostname and not parts.username:
            self.links.append({"title": str(title), "url": str(url), "note": str(note),
                               "site": parts.hostname})


@dataclass(frozen=True)
class Action:
    name: str
    description: str
    run: Callable                  # run(args, context) -> text for the user
    fields: dict = field(default_factory=dict)
    optional: tuple = ()
    risky: bool = False
    summary: Optional[Callable] = None   # summary(args) -> what the user is asked to approve
    prepare: Optional[Callable] = None   # prepare(args) -> args, resolved before approval
    outside: bool = False    # only reads, and the result holds text written by other people
    harmless: bool = False   # never needs approval: it only looks things up or shows links to fixed sites
    connector: str = ""      # set by connectors/__init__.py

    def schema(self):
        return {
            "type": "object",
            "properties": self.fields,
            "required": [name for name in self.fields if name not in self.optional],
        }


# ---- Memory, tasks and files are imported on use, because they load large libraries.

def _list_tasks(args, context):
    import tasks
    context.completed_tasks.clear()  # the user and the model now see fresh numbers
    return tasks.list_pending_tasks()


def _in_users_words(description, user_text):
    """The part of the user's message that sets a time for this task, or None. A small model
    may rewrite "in 20 minutes" as something unreadable, so the user's own words come first."""
    import reminders
    wanted = set(re.findall(r"\w{3,}", description.lower()))
    text = re.sub(r"\badd (?:a )?task(?: to)?\b[:\s]*", "remind me to ", user_text, flags=re.I)
    for part in re.split(r"(?=\bremind me\b)", text, flags=re.I):
        # "remind me to call mom and dad at 5 pm and open notepad": try the longest piece first.
        pieces = re.split(r"(\s*(?:,|\band\b|\bthen\b)\s*)", part, flags=re.I)
        for end in range(len(pieces), 0, -2):
            piece = "".join(pieces[:end]).strip()
            request = reminders.parse_request(piece)
            if (request and request["due"]
                    and wanted & set(re.findall(r"\w{3,}", request["description"].lower()))):
                return piece
    return None


def _add_task(args, context):
    """A task with a time also gets an alert, exactly as "remind me to ..." does."""
    import reminders
    import tasks
    description = re.sub(r"^remind me (?:to )?", "", args["description"], flags=re.I) or args["description"]
    deadline = args.get("deadline", "")
    if deadline and description.lower().endswith(" " + deadline.lower()):
        # The model often puts the time in both fields.
        description, deadline = description[:-len(deadline)].rstrip(), description[-len(deadline):]
        joining = re.search(r"\s+(?:at|by|on|in)$", description, re.I)
        if joining:
            description, deadline = description[:joining.start()], joining.group().strip() + " " + deadline
    text = f"remind me to {description} {deadline}".strip()
    original = _in_users_words(description, context.user_text)
    if original:
        text = original
    elif re.fullmatch(r"P[\dTDWHMS.]+", deadline):
        deadline = ""    # a computer-style duration means nothing to the user
        text = f"remind me to {description}"
    request = reminders.parse_request(text)
    if request and request["error"]:
        raise ActionError(reminders.handle_reminder_command(text))
    if request and request["due"]:
        return reminders.handle_reminder_command(text)
    reply = tasks.add_task(description, deadline or None)
    if deadline or re.search(r"\bremind", context.user_text, re.I):
        reply += "\nI don't have an exact time for it, so I won't alert you."
    return reply


def _complete_task(args, context):
    """Finishing task 1 renumbers the rest, so "finish 1 and 2" needs an adjustment."""
    import tasks
    number = args["number"]
    if number in context.completed_tasks:
        raise ActionError(f"Task {number} is already done.")
    shift = sum(1 for done in context.completed_tasks if done < number)
    reply = tasks.complete_task(number - shift)
    if not reply.startswith("Marked done"):
        raise ActionError(reply)
    context.completed_tasks.append(number)
    return reply


def _remember(args, context):
    import memory
    import memory_commands
    problem = memory_commands.reason_not_to_save(context.user_text, args["fact"])
    if problem:
        raise ActionError(problem)
    return memory.remember(args["fact"])


def _find_memory(args):
    """Swaps the model's description for the exact stored memory, so that the
    approval shows the real text that would be deleted."""
    import memory
    # Copies that differ only in capitals or punctuation count as one, and are deleted together.
    found = list({tuple(re.findall(r"\w+", text.lower())): text
                  for _, text in memory.find_matches(args["about"])}.values())
    if not found:
        raise ActionError("I couldn't find a memory that clearly matches that.")
    if len(found) > 1:
        raise ActionError("More than one memory matches: "
                          + "; ".join(f'"{text}"' for text in found) + ". Which one do you mean?")
    return {**args, "about": found[0]}


def _forget_memory(args, context):
    import memory
    reply = memory.forget_matching(args["about"])
    if "removed this" not in reply:
        raise ActionError(reply)
    return reply


def _change_memory(args, context):
    import memory
    _forget_memory(args, context)    # raises, and saves nothing, if the old one stays
    memory.remember(args["new_fact"])
    return f"Updated. I replaced \"{args['about']}\" with \"{args['new_fact']}\"."


def _forget_everything(args, context):
    import memory
    return memory.forget_all()


def _create_file(args, context):
    import file_generation
    reply, path = file_generation.create_file(args["file_type"], args["about"])
    if not path:
        raise ActionError(reply)
    context.created_files.append(path)
    return reply


def _security(function_name):
    def run(args, context):
        import security_monitor
        return getattr(security_monitor, function_name)()
    return run


def _text(description):
    return {"type": "string", "description": description}


FILE_TYPES = ["python", "javascript", "html", "css", "java", "c++", "sql", "text", "markdown",
              "word document", "powerpoint", "excel"]

_ALL = [
    Action("open_app", "Open an app on the user's PC.",
           lambda a, c: device_control.open_app(a["app"]),
           {"app": {"type": "string", "enum": list(device_control.KNOWN_APPS)}}),
    Action("open_website", "Open a website in the user's browser.",
           lambda a, c: device_control.open_website(a["address"]),
           {"address": _text("Web address, e.g. youtube.com")}),
    Action("lock_pc", "Lock the PC screen.", lambda a, c: device_control.lock_pc()),
    Action("toggle_mute", "Mute the PC sound, or unmute it if it is muted.",
           lambda a, c: device_control.mute_volume()),
    Action("shut_down_pc", "Shut down the PC.",
           lambda a, c: device_control.shutdown_pc(confirmed=True), risky=True,
           summary=lambda a: "Shut down this PC, 30 seconds after you approve"),
    Action("cancel_shutdown", "Stop a shutdown that is counting down.",
           lambda a, c: device_control.cancel_shutdown()),

    Action("list_tasks", "Show the user's pending tasks with their numbers.", _list_tasks),
    Action("add_task", "Add one task to the user's task list.", _add_task,
           {"description": _text("The task"),
            "deadline": _text("When it is due, only if the user said so")},
           optional=("deadline",)),
    Action("complete_task", "Mark one task as done. Use list_tasks first if you don't know its number.",
           _complete_task, {"number": {"type": "integer", "description": "Number in the task list"}}),

    Action("remember", "Save a fact for good, only when the user asks you to remember it.",
           _remember, {"fact": _text("The fact to save")}),
    Action("forget_memory", "Delete one saved memory.", _forget_memory,
           {"about": _text("What the memory is about")}, risky=True, prepare=_find_memory,
           summary=lambda a: f"Delete this memory: \"{a['about']}\""),
    Action("change_memory", "Replace one saved memory with a corrected fact.", _change_memory,
           {"about": _text("What the old memory is about"), "new_fact": _text("The corrected fact")},
           risky=True, prepare=_find_memory,
           summary=lambda a: f"Replace the memory \"{a['about']}\" with \"{a['new_fact']}\""),
    Action("forget_everything", "Delete every saved memory.", _forget_everything, risky=True,
           summary=lambda a: "Delete everything I remember about you. This can't be undone"),

    Action("create_file", "Write a new file. Its content is generated from your description.",
           _create_file,
           {"file_type": {"type": "string", "enum": FILE_TYPES},
            "about": _text("What the file should contain")}, risky=True,
           summary=lambda a: f"Create a new {a['file_type']} file: {a['about']}"),

    Action("security_status", "Check if Windows Defender protection is on.",
           _security("get_defender_status")),
    Action("recent_threats", "List threats Windows Defender found recently.",
           _security("get_recent_threats")),
    Action("network_devices", "Count the devices on the user's local network.",
           _security("list_connected_devices")),
]

ACTIONS = {action.name: action for action in _ALL}


def check_args(action, raw):
    """Returns clean arguments, or raises ActionError. The model's input is not trusted."""
    raw = raw if isinstance(raw, dict) else {}
    clean = {}
    for name, spec in action.fields.items():
        value = raw.get(name)
        if value is None or str(value).strip().lower() in ("", "null", "none"):
            if name in action.optional:
                continue
            raise ActionError(f"{action.name} needs '{name}'.")
        if spec["type"] == "integer":
            try:
                value = int(str(value).strip())
            except ValueError:
                raise ActionError(f"'{name}' must be a whole number.") from None
        else:
            if not isinstance(value, (str, int, float)):
                raise ActionError(f"'{name}' must be text.")
            value = " ".join(str(value).split())
            if "enum" in spec:
                value = value.lower()
                if value not in spec["enum"]:
                    raise ActionError(f"'{name}' must be one of: {', '.join(spec['enum'])}.")
        clean[name] = value
    return clean
