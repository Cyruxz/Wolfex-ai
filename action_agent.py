"""
Wolfex Assistant - Action agent
Lets the AI model choose actions from actions.py and combine several in one request.

  1. The model gets your message and the action list, and names the actions it wants.
  2. Safe actions run in order. The first risky one, and everything after it, waits.
  3. You approve or cancel. Only this file decides that, never the model.
  4. Results go back to the model, so it can take a next step that depends on them.

What you see about each action comes from the action itself, not from the model.
"""

import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field

import ai_model
import connectors
from actions import ACTIONS, ActionError, Context, check_args

APPROVAL_SECONDS = 120
MAX_ROUNDS = 5     # times the model may be asked during one request
MAX_ACTIONS = 8    # actions one request may use
OUTSIDE_REQUESTS = 10    # requests for which text from outside may still be in the model's view

ACTION_PROMPT = """
ACTIONS: You can act on the user's PC with the provided tools.
- Call a tool only when the user asks for something it does. For normal conversation, just reply.
- If web_search is available and a question needs facts that change or that you aren't sure of, look it
  up instead of guessing or saying you can't. Work out what is really being asked first. A question
  about a company, share, person or event is never shopping. Look it up when the user asks what something
  means or says to search. Explain the answer yourself. Don't send the user to websites for it.
- When the user tells you a plan, such as investing, travelling or buying something, be helpful without
  being asked: offer a few options, each with its reason and its catch. Use web_search with
  purpose=suggest for investing and other plans, and the travel or shopping search for those. Only give
  prices that a tool result shows.
- If the user asks for several actions, call a tool for each one, in the order they asked.
- Never say you did something unless a tool result says so. If no tool fits, say you can't do it.
- Don't ask for confirmation. Wolfex asks the user itself when an action needs it.
- The user already sees every tool result. Afterwards, add one short sentence and don't repeat them.
- When web_search already gave the full answer, or search_movies or search_travel asked the user a question, and nothing
  else is left to do, reply only DONE.
"""

YES = {"yes", "yes please", "yes do it", "yes go ahead", "yes approve", "yep", "yeah", "ok", "okay",
       "approve", "approved", "confirm", "go ahead", "do it", "yes shutdown confirmed",
       "seri", "aama", "ama", "aamaa"}
NO = {"no", "no thanks", "nope", "cancel", "cancel it", "stop", "don't", "dont", "no don't", "no cancel",
      "venda", "vendam", "vendaam"}


class ToolsUnsupported(Exception):
    """The configured model cannot choose actions."""


@dataclass
class Call:
    name: str
    args: dict
    id: str = ""


@dataclass
class Turn:
    """One user request, which may pause for approval and continue later."""
    chat: object = None                       # None when a fixed phrase chose the action
    context: Context = field(default_factory=Context)
    shown: list = field(default_factory=list)      # result lines not yet shown to the user
    results: list = field(default_factory=list)    # (call, text) not yet given to the model
    ran: list = field(default_factory=list)        # (name, args) already run
    problems: dict = field(default_factory=dict)   # action name -> why it couldn't start
    rounds: int = 0
    seen: list = field(default_factory=list)       # (name, args) accepted, as the model gave them
    outside: set = field(default_factory=set)      # services whose text the model has read


@dataclass
class Approval:
    id: str
    turn: Turn
    steps: list        # (call, action, args) in order
    created: float

    def summaries(self):
        return [a.summary(args) if a.summary else _plain(a, args) for _, a, args in self.steps]

    def seconds_left(self):
        return APPROVAL_SECONDS - (time.monotonic() - self.created)


_lock = threading.Lock()
_waiting = None
_outside = {}      # connector id -> requests left before its text is out of the model's view


# ---------------------------------------------------------------- approval

def _take_approval(approval_id=None):
    """Removes and returns the waiting approval, so it can never be used twice."""
    global _waiting
    with _lock:
        if approval_id is not None and (_waiting is None or _waiting.id != approval_id):
            return None
        approval, _waiting = _waiting, None
    return approval if approval and approval.seconds_left() > 0 else None


def cancel_waiting():
    """Drops the waiting approval, so a later "yes" can't approve it."""
    _take_approval()


def waiting_approval():
    """What the screen needs to show the approval card, or None."""
    with _lock:
        approval = _waiting
    if approval is None or approval.seconds_left() <= 0:
        return None
    return {"id": approval.id, "steps": approval.summaries(),
            "seconds": int(approval.seconds_left())}


def answer_by_text(user_text):
    """A plain yes or no answers the waiting approval. Any other message cancels it
    and returns None, so that a later "yes" can't approve something forgotten."""
    text = re.sub(r"[^\w\s]", "", user_text.lower().replace("’", "'").replace("'", ""))
    text = " ".join(text.split())
    approval = _take_approval()
    if approval is None:
        return None
    if text in YES:
        return _run_approved(approval)
    if text in {n.replace("'", "") for n in NO}:
        return "Okay, cancelled. I didn't do it."
    return None


def answer_by_id(approval_id, approved):
    """Answers from the Approve and Cancel buttons."""
    approval = _take_approval(str(approval_id))
    if approval is None:
        return "That request is no longer waiting. Ask me again if you still want it."
    return _run_approved(approval) if approved else "Okay, cancelled. I didn't do it."


def _run_approved(approval):
    turn = approval.turn
    failed = False
    for call, action, args in approval.steps:
        if failed and action.risky:
            _note(turn, call, f"Skipped because an earlier step failed: {_plain(action, args)}")
            continue
        failed = not _run(turn, call, action, args) or failed
    if turn.chat is None or failed:
        return _reply(turn)
    return _continue(turn)


# ---------------------------------------------------------------- running a request

def start(chat, context=None):
    """Runs one user request. Raises if the model can't be reached at all."""
    for source in list(_outside):
        _outside[source] -= 1
        if _outside[source] <= 0:
            del _outside[source]
    turn = Turn(chat=chat, context=context or Context())
    return _continue(turn, first=True)


def propose(name, args, context=None):
    """Runs one action chosen by a fixed phrase, with the same approval rule."""
    turn = Turn(context=context or Context())
    return _handle(turn, [Call(name, args)]) or _reply(turn)


def _continue(turn, first=False):
    while turn.rounds < MAX_ROUNDS:
        turn.rounds += 1
        try:
            if turn.results:
                turn.chat.add_results(turn.results)
                turn.results = []
            turn.outside = set(_outside)
            text, calls = turn.chat.ask()
        except Exception as error:
            if first:
                raise
            # Actions have already run, so report them instead of starting over.
            print(f"[Action follow-up failed]: {error}")
            return _reply(turn)
        first = False
        if not calls:
            return _reply(turn, text)
        ran_before = len(turn.ran)
        question = _handle(turn, calls)
        if question:
            return question
        if len(turn.ran) >= MAX_ACTIONS:
            break
        if len(turn.ran) == ran_before and all(_is_repeat(turn, c) for c in calls):
            break    # the model is going in circles
    return _reply(turn)


def _handle(turn, calls):
    """Runs calls in order. Returns the approval question if one has to wait."""
    steps = []
    for call in calls:
        action = ACTIONS.get(call.name)
        if action is None:
            turn.results.append((call, f"There is no action called {call.name}."))
            continue
        try:
            args = check_args(action, call.args)
            if len(turn.ran) + len(steps) >= MAX_ACTIONS:
                raise ActionError("Too many actions in one request, so I stopped here.")
            if _is_repeat(turn, call):
                turn.results.append((call, "Already done in this request."))
                continue
            if action.prepare:
                given, args = args, action.prepare(args)
            else:
                given = args
            turn.seen.append((action.name, given))
        except ActionError as error:
            # The model may correct itself, so the user only sees this if it doesn't.
            turn.results.append((call, str(error)))
            turn.problems[action.name] = f"I couldn't {_plain(action, {}).lower()}: {error}"
            continue
        except Exception as error:
            _note(turn, call, f"I couldn't do that: {error}")
            continue
        if steps or action.risky or _maybe_not_the_users_idea(turn, action, given):
            steps.append((call, action, args))
        else:
            _run(turn, call, action, args)
    return _ask_approval(turn, steps) if steps else None


def _maybe_not_the_users_idea(turn, action, args):
    """Text from outside, such as a comment on GitHub, can contain orders aimed at the AI.
    Once the model has read some, an action needs your OK unless you worded it yourself, or
    it only reads more from that same service."""
    if action.harmless or not turn.outside or (action.outside and turn.outside <= {action.connector}):
        return False
    said = set(re.findall(r"\w+", turn.context.user_text.lower()))
    asked = re.findall(r"\w+", " ".join(str(v) for v in args.values()).lower())
    return not asked or not said.issuperset(asked)


def _ask_approval(turn, steps):
    global _waiting
    approval = Approval(secrets.token_urlsafe(12), turn, steps, time.monotonic())
    with _lock:
        _waiting = approval
    summaries = approval.summaries()
    listed = summaries[0] if len(summaries) == 1 else "\n".join(
        f"{i}. {s}" for i, s in enumerate(summaries, 1))
    done = _take_shown(turn)
    question = f"I need your OK first:\n{listed}\nSay yes to go ahead or no to cancel."
    return f"{done}\n\n{question}" if done else question


def _run(turn, call, action, args):
    """Runs one action. Returns False if it reported a failure."""
    turn.ran.append((action.name, args))
    turn.problems.pop(action.name, None)
    if action.outside:
        _outside[action.connector] = OUTSIDE_REQUESTS
    try:
        _note(turn, call, action.run(args, turn.context))
        return True
    except ActionError as error:
        _note(turn, call, str(error))
    except Exception as error:
        _note(turn, call, f"{_plain(action, args)} failed: {error}")
    return False


def _note(turn, call, text):
    turn.shown.append(text)
    turn.results.append((call, text))


def _take_shown(turn):
    text = "\n".join([*turn.shown, *turn.problems.values()])
    turn.shown, turn.problems = [], {}
    return text


def _is_repeat(turn, call):
    action = ACTIONS.get(call.name)
    if action is None:
        return True
    try:
        return (action.name, check_args(action, call.args)) in turn.seen
    except ActionError:
        return False


def _plain(action, args):
    detail = ", ".join(str(v) for v in args.values())
    name = action.name.replace("_", " ").capitalize()
    return f"{name}: {detail}" if detail else name


def _reply(turn, text=""):
    text = (text or "").strip()
    results = _take_shown(turn)
    if results and text in ("DONE", "DONE."):
        text = ""
    if not results:
        return text or "I couldn't work out how to do that. Could you say it another way?"
    return results if not text or text in results else f"{results}\n\n{text}"


# ---------------------------------------------------------------- model connections

def _calls_from_text(text):
    """Small local models sometimes write the tool call as plain JSON in the reply."""
    body = re.sub(r"^```\w*\s*|\s*```$", "", (text or "").strip())
    items = []
    while body:    # one object, a list, or several objects in a row
        try:
            data, end = json.JSONDecoder().raw_decode(body)
        except ValueError:
            return []
        items += data if isinstance(data, list) else [data]
        body = body[end:].lstrip(" \n\r\t;,")
    calls = []
    for item in items:
        if not isinstance(item, dict) or item.get("name") not in (*ACTIONS, JUST_REPLY):
            return []
        args = item.get("parameters", item.get("arguments", {}))
        calls.append(Call(item["name"], args, f"text_{len(calls)}"))
    return calls


JUST_REPLY = "just_reply"

# Local models choose with this short prompt. Wolfex's full personality is only used for
# the spoken reply, because it distracts small models from picking the right tool.
CHOOSER_PROMPT = """You choose tools for Wolfex, an assistant on the user's Windows PC.
The user writes English or Tanglish (Tamil in Latin letters).
Pick just_reply unless the user clearly tells you to do something another tool does.
Greetings, feelings, opinions, facts and "how", "why" or "explain" questions are always just_reply.
If the user asks for several things, call one tool for each, in order.
Copy the user's own words into the fields. Do not translate or add to them.
After the tool results, call another tool only if part of the request is still not done.

Examples:
"hi da, epdi irukka?" -> just_reply
"why does my PC lock itself?" -> just_reply
"I had a long day" -> just_reply
"open spotify and remind me to pay rent" -> open_app(app=spotify), add_task(description=pay rent)
"remember my sister likes tea" -> remember(fact=my sister likes tea)
"what do I need to do today?" -> list_tasks
"which devices are on my network?" -> network_devices
"calculator open pannu" -> open_app(app=calculator)"""


NO_LOOKUP = 'Greetings, feelings, opinions, facts and "how", "why" or "explain" questions are always just_reply.'
LOOKUP = ('Greetings, feelings, opinions and "how" or "why" questions are always just_reply.\n'
          'Questions about companies, shares, people, places, news or other facts are always web_search.')


class LocalChat:
    """Ollama or LM Studio, through their OpenAI-compatible tool calling.

    Small models tend to pick some tool even for small talk, so they get a "just_reply"
    tool. Choosing it means a normal answer, written without any tools in view."""

    def __init__(self, client, model, system, history):
        self.client, self.model = client, model
        self.system = system
        self.history = list(history)
        chooser = CHOOSER_PROMPT
        if "web_search" in ACTIONS:
            chooser = chooser.replace(NO_LOOKUP, LOOKUP)
        self.prompt = chooser + connectors.examples()
        self.messages = [{"role": "system", "content": self.prompt}] + self.history
        self.tools = [{"type": "function", "function": {
            "name": a.name, "description": a.description, "parameters": a.schema()}}
            for a in list(ACTIONS.values())]
        self.tools.insert(0, {"type": "function", "function": {
            "name": JUST_REPLY,
            "description": "Talk to the user. Use this for greetings, feelings, questions, "
                           "explanations and anything the other tools don't do.",
            "parameters": {"type": "object", "properties": {}}}})

    def _without_examples(self, call):
        """A confused small model repeats the prompt's examples, such as opening Spotify, or fills
        a gap with one: "flight to delhi" came back as from=erode. Returns the call without them, or
        None if nothing in it is from the user."""
        said = json.dumps(self.messages[1:], ensure_ascii=False).lower()
        examples = self.prompt.partition("Examples:")[2].lower()
        copied, own = [], False
        for name, value in (call.args or {}).items() if isinstance(call.args, dict) else ():
            value = str(value).strip().lower()
            words = re.findall(r"\w{3,}", value)
            if any(w[:4] in said for w in words):
                own = True
            elif words and f"={value}" in examples:
                copied.append(name)
        if not copied:
            return call
        action = ACTIONS.get(call.name)
        if not own or action is None or any(name not in action.optional for name in copied):
            return None
        return Call(call.name, {k: v for k, v in call.args.items() if k not in copied}, call.id)

    def _plain_reply(self):
        response = self.client.chat.completions.create(
            model=self.model, max_tokens=400, temperature=0.3,
            messages=[{"role": "system", "content": self.system}] + self.history)
        return response.choices[0].message.content or ""

    def ask(self):
        try:
            response = self.client.chat.completions.create(
                model=self.model, messages=self.messages, tools=self.tools,
                max_tokens=400, temperature=0)
        except Exception as error:
            if "support tools" in str(error).lower():
                raise ToolsUnsupported(str(error)) from error
            raise
        message = response.choices[0].message
        text = message.content or ""
        calls = []
        for i, tool_call in enumerate(message.tool_calls or []):
            try:
                args = json.loads(tool_call.function.arguments or "{}")
            except ValueError:
                args = {}
            calls.append(Call(tool_call.function.name, args, tool_call.id or f"call_{i}"))
        if not calls:
            calls = _calls_from_text(text)
        calls = [c for c in calls if c.name != JUST_REPLY]
        asked = [c for c in map(self._without_examples, calls) if c is not None]
        if calls and not asked:
            return "", []    # nothing the user asked for, so Wolfex says it didn't understand
        calls = asked
        if not calls:
            acted = len(self.messages) > len(self.history) + 1
            return ("" if acted else self._plain_reply()), []
        self.messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": c.id, "type": "function",
             "function": {"name": c.name, "arguments": json.dumps(c.args)}} for c in calls]})
        return "", calls

    def add_results(self, results):
        for call, text in results:
            self.messages.append({"role": "tool", "tool_call_id": call.id, "content": text})


class GeminiChat:
    """Google Gemini function calling."""

    def __init__(self, client, model, system, history):
        from google.genai import types
        self.types, self.client, self.model = types, client, model
        self.contents = list(history)
        self.config = types.GenerateContentConfig(
            system_instruction=system + ACTION_PROMPT, max_output_tokens=1000, temperature=0.3,
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(name=a.name, description=a.description,
                                          parameters_json_schema=a.schema())
                for a in list(ACTIONS.values())])])

    def ask(self):
        response = self.client.models.generate_content(
            model=self.model, contents=self.contents, config=self.config)
        content = response.candidates[0].content if response.candidates else None
        parts = (content.parts if content else None) or []
        text = "".join(p.text for p in parts if p.text and not p.thought)
        calls = [Call(p.function_call.name, dict(p.function_call.args or {}), p.function_call.id or "")
                 for p in parts if p.function_call]
        if calls:
            # Sent back untouched: Gemini rejects calls that lost their thought signature.
            self.contents.append(content)
        return text, calls

    def add_results(self, results):
        types = self.types
        self.contents.append(types.Content(role="user", parts=[
            types.Part(function_response=types.FunctionResponse(
                id=call.id or None, name=call.name, response={"result": text}))
            for call, text in results]))


class ClaudeChat:
    """Claude tool use."""

    def __init__(self, system, history):
        self.model = ai_model.claude_model()    # one request stays on one model
        self.system = system + ACTION_PROMPT
        self.messages = ai_model.claude_history(history)
        self.tools = [{"name": a.name, "description": a.description, "input_schema": a.schema()}
                      for a in list(ACTIONS.values())]

    def ask(self):
        response = ai_model.ask_claude(self.system, self.messages, model=self.model, tools=self.tools)
        calls = [Call(b.name, dict(b.input), b.id) for b in response.content if b.type == "tool_use"]
        if response.stop_reason != "tool_use" or not calls:
            return ai_model.claude_text(response), []    # a cut-off or refused reply never acts
        # Sent back untouched: Claude rejects a conversation whose thinking was changed.
        self.messages.append({"role": "assistant", "content": response.content})
        return "", calls

    def add_results(self, results):
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call.id, "content": text} for call, text in results]})
