"""
Wolfex Assistant - Brain
Thinks with a local model, Google Gemini or Claude. ai_model.py decides which one, and it can
change while Wolfex is running.
Also detects task commands (tasks.py) and long-term memory commands (memory.py),
and automatically pulls relevant past memories into context for natural recall.
"""

import re
import config
from config import HALO_SYSTEM_PROMPT, LOCAL_LLM_BASE_URL, LOCAL_LLM_MODEL, GEMINI_MODEL
from tasks import add_task, complete_task, list_pending_tasks
from reminders import handle_reminder_command, parse_request
from memory import recall, find_matches, find_outdated, forget_matching, update_matching
from memory_commands import handle_memory_command, is_forget_all, is_recall_question
from security_monitor import get_defender_status, get_recent_threats, list_connected_devices
from device_commands import handle_device_command
from device_control import KNOWN_APPS
from file_generation import match_file_request
from actions import Context
import action_agent
import ai_model
import connectors

MODEL_ACTIONS = getattr(config, "MODEL_ACTIONS", True)    # an older config.py doesn't have it

conversation_history = []  # plain {"role": ..., "content": ...} dicts - works for every model
MAX_HISTORY_PAIRS = 10

_created_files = []  # files Wolfex just created, for the UI to offer as downloads
_links = []  # web pages found by connectors, for the UI to show as cards
_model_problem = ""  # why the model can't answer the current message, such as no credit left
_model_actions = MODEL_ACTIONS  # turned off for this run if the model can't choose actions


def get_last_created_file():
    """Returns and clears the oldest created file not collected yet (None if none).
    One request can create several, so call it until it returns None."""
    return _created_files.pop(0) if _created_files else None


def take_links():
    """Returns and clears the web pages found by the last request."""
    links = _links[:]
    _links.clear()
    return links

local_client = None


def _local_client():
    global local_client
    if local_client is None:
        from openai import OpenAI
        local_client = OpenAI(base_url=LOCAL_LLM_BASE_URL, api_key="local", timeout=90.0, max_retries=0)  # api_key is ignored locally
    return local_client


def model_changed():
    """Call after another AI model was chosen. The conversation so far carries over."""
    global _model_actions
    _model_actions = MODEL_ACTIONS    # the new model may be able to choose actions
    action_agent.cancel_waiting()


def _try_handle_task_command(user_text: str):
    text = user_text.lower().strip()

    if any(phrase in text for phrase in ["what's pending", "whats pending", "what do i need to do",
                                          "what are my tasks", "my tasks", "what's on my plate",
                                          "list my tasks", "show my tasks"]):
        return list_pending_tasks()

    match = re.search(r"(?:add a task to|add task to|remind me to|add a task|new task)[:\s]+(.+)", text)
    if match:
        description = match.group(1).strip().capitalize()
        return add_task(description)

    match = re.search(r"(?:mark task|complete task|finish task|task)\s*(\d+)\s*(?:as )?(?:done|complete|finished)?", text)
    if match and ("done" in text or "complete" in text or "finish" in text):
        index = int(match.group(1))
        return complete_task(index)

    return None


def _try_handle_security_command(user_text: str):
    text = user_text.lower().strip()

    if any(p in text for p in ["security status", "am i safe", "is my pc safe",
                                "check security", "check defender", "antivirus status"]):
        return get_defender_status()

    if any(p in text for p in ["recent threats", "any threats", "check threats", "threat detection"]):
        return get_recent_threats()

    if any(p in text for p in ["who's on my wifi", "whos on my wifi", "connected devices",
                                "who's on my network", "devices on my network"]):
        return list_connected_devices()

    return None


def _try_handle_device_command(user_text: str):
    """Commands that never need the AI model: an answer to a waiting approval, and exact
    device phrases. Looser wording goes on to the model."""
    reply = answer_approval(user_text)
    if reply is not None:
        return reply

    text = user_text.strip().lower().rstrip(".!")
    if text in ("shut down my pc", "shutdown my pc", "shut down the pc"):
        return _propose("shut_down_pc", {})
    if is_forget_all(user_text):
        return _propose("forget_everything", {})

    opening = re.fullmatch(r"open (?:the )?(?:(?:app|website) )?(.+)", text)
    if opening and (_model_actions or connectors.match(user_text)):
        target = opening.group(1)
        if target not in KNOWN_APPS and (" " in target or "." not in target):
            return None
    return handle_device_command(user_text)


def _propose(name: str, args: dict, user_text: str = "") -> str:
    """Runs an action chosen by a fixed phrase. Risky ones wait for approval."""
    return action_agent.propose(name, args, Context(created_files=_created_files, links=_links,
                                                    user_text=user_text))


def answer_approval(user_text: str):
    """Handles yes/no when an action is waiting. Any other message cancels it and returns None."""
    reply = action_agent.answer_by_text(user_text)
    if reply is not None:
        _add_to_history(user_text, reply)
    return reply


def answer_approval_button(approval_id: str, approved: bool) -> str:
    reply = action_agent.answer_by_id(approval_id, approved)
    _add_to_history("yes" if approved else "no", reply)
    return reply


def _history_entry(role: str, text: str):
    return {"role": role, "content": text}


def _gemini_history(history):
    from google.genai import types as gtypes
    return [gtypes.Content(role="model" if m["role"] == "assistant" else "user",
                           parts=[gtypes.Part(text=m["content"])]) for m in history]


def _add_to_history(user_text: str, reply: str):
    conversation_history.append(_history_entry("user", user_text))
    conversation_history.append(_history_entry("assistant", reply))


def _try_model_actions(user_text: str):
    """Lets the AI model answer, choosing any actions it needs. Returns None if this
    model can't do that, so the fixed phrases below take over."""
    global _model_actions, _model_problem
    if not _model_actions:
        return None
    enriched_text = _build_context_with_memories(user_text)
    history = conversation_history[-(MAX_HISTORY_PAIRS - 1) * 2:] + [_history_entry("user", enriched_text)]
    try:
        provider = ai_model.provider()
        if provider == "claude":
            chat = action_agent.ClaudeChat(HALO_SYSTEM_PROMPT, history)
        elif provider == "gemini":
            chat = action_agent.GeminiChat(ai_model.gemini_client(), GEMINI_MODEL, HALO_SYSTEM_PROMPT,
                                           _gemini_history(history))
        else:
            chat = action_agent.LocalChat(_local_client(), LOCAL_LLM_MODEL, HALO_SYSTEM_PROMPT, history)
        reply = action_agent.start(chat, Context(created_files=_created_files, links=_links, user_text=user_text))
    except action_agent.ToolsUnsupported:
        print("[Actions] This model can't choose actions, so Wolfex is using fixed phrases.")
        _model_actions = False
        return None
    except Exception as e:
        print(f"[Actions] Model request failed: {e}")
        if "timeout" in type(e).__name__.lower():
            return "My AI model took too long to answer. Please try again."
        if ai_model.is_account_problem(e):
            _model_problem = ai_model.explain(e)    # the fixed phrases below can still help
        return None
    _add_to_history(enriched_text, reply)
    return reply


def _may_be_combined(user_text: str) -> bool:
    """True if a message may hold several requests, which only the model can split."""
    return re.search(r"\b(?:and|then|also)\b", user_text, re.I) is not None


def _forget_with_approval(topic: str) -> str:
    if not find_matches(topic):
        return forget_matching(topic)  # deletes nothing, and explains why
    return _propose("forget_memory", {"about": topic})


def _update_with_approval(new_fact: str, old_detail: str):
    outdated = list(dict.fromkeys(text for _, text in find_outdated(new_fact, old_detail)))
    if len(outdated) != 1:
        return update_matching(new_fact, old_detail)  # changes nothing, and asks which if several
    return _propose("change_memory", {"about": outdated[0], "new_fact": new_fact})


def _try_handle_memory_command(user_text: str):
    """
    Handles clear requests to save, delete or correct a memory (see memory_commands.py).
    Returns None for anything else, so questions reach the conversation and its lookup.
    """
    return handle_memory_command(user_text, _forget_with_approval, _update_with_approval)


def _build_context_with_memories(user_text: str) -> str:
    """
    Searches long-term memory for anything relevant to this message and, if found,
    prepends it as background context for the AI to naturally draw on.
    """
    relevant = recall(user_text, n_results=3)
    if not relevant:
        return user_text

    memory_block = "\n".join(f"- {m}" for m in relevant)
    return (
        f"[Relevant things you remember about the user:\n{memory_block}\n"
        f"Use this naturally if relevant, don't just repeat it back.]\n\n"
        f"User: {user_text}"
    )


def _ask_local(user_text: str) -> str:
    """Sends the conversation to your local LM Studio server."""
    enriched_text = _build_context_with_memories(user_text)
    conversation_history.append({"role": "user", "content": enriched_text})
    trimmed = conversation_history[-(MAX_HISTORY_PAIRS * 2):]
    messages = [{"role": "system", "content": HALO_SYSTEM_PROMPT}] + trimmed

    try:
        response = _local_client().chat.completions.create(
            model=LOCAL_LLM_MODEL,
            messages=messages,
            max_tokens=400,
            temperature=0.3,  # lower = less "creative"/prone to inventing details, more grounded
        )
        reply_text = response.choices[0].message.content.strip()
    except Exception as e:
        print(f"[Local model error] {type(e).__name__}: {e}")
        reply_text = ("I couldn't reach the AI model on this PC. Make sure Ollama or LM Studio is running, or press "
                      "AI MODEL and switch to Claude or Gemini.")

    conversation_history.append({"role": "assistant", "content": reply_text})
    return reply_text


def _ask_gemini(user_text: str) -> str:
    """Sends the conversation to Google Gemini."""
    from google.genai import types as gtypes
    enriched_text = _build_context_with_memories(user_text)
    conversation_history.append(_history_entry("user", enriched_text))
    trimmed = conversation_history[-(MAX_HISTORY_PAIRS * 2):]

    try:
        response = ai_model.gemini_client().models.generate_content(
            model=GEMINI_MODEL,
            contents=_gemini_history(trimmed),
            config=gtypes.GenerateContentConfig(
                system_instruction=HALO_SYSTEM_PROMPT,
                max_output_tokens=400,
                temperature=0.3,
            ),
        )
        reply_text = response.text.strip()
    except Exception as e:
        reply_text = ai_model.explain(e)

    conversation_history.append(_history_entry("assistant", reply_text))
    return reply_text


def _ask_claude(user_text: str) -> str:
    """Sends the conversation to Claude."""
    enriched_text = _build_context_with_memories(user_text)
    history = conversation_history[-(MAX_HISTORY_PAIRS - 1) * 2:] + [_history_entry("user", enriched_text)]
    try:
        reply_text = ai_model.claude_text(ai_model.ask_claude(
            HALO_SYSTEM_PROMPT, ai_model.claude_history(history))) or "Sorry, I lost my words. Could you ask again?"
    except Exception as e:
        reply_text = ai_model.explain(e)
    _add_to_history(enriched_text, reply_text)
    return reply_text


def _ask_model(user_text: str) -> str:
    """Normal conversation, with relevant memories and no actions."""
    if _model_problem:      # it has just said why it can't answer, so don't ask again
        _add_to_history(user_text, _model_problem)
        return _model_problem
    ask = {"claude": _ask_claude, "gemini": _ask_gemini}.get(ai_model.provider(), _ask_local)
    return ask(user_text)


def ask_halo(user_text: str) -> str:
    """
    Order of checks: waiting approval and exact device commands -> reminders -> clear memory
    requests and questions -> the AI model, choosing its own actions. If the model can't choose actions or can't be reached: fixed
    phrases for files, memory, security and tasks -> normal conversation.
    """
    global _model_problem
    _model_problem = ""
    if not user_text:
        return "I didn't catch that — could you say it again?"

    device_reply = _try_handle_device_command(user_text)
    if device_reply is not None:
        return device_reply

    # Before the model, so that alerts never depend on it.
    reminder = parse_request(user_text)
    several = len(re.findall(r"\bremind me\b", user_text, re.I)) > 1
    if reminder and (several or reminder["due"] is None and _may_be_combined(user_text)):
        # "remind me to call mom at 5 pm and open notepad": no time at the end, or a second
        # "remind me", suggests several requests. The model can split them.
        model_reply = _try_model_actions(user_text)
        if model_reply is not None:
            return model_reply
    reminder_reply = handle_reminder_command(user_text)
    if reminder_reply is not None:
        return reminder_reply

    # "Do you remember my birthday?" needs an answer. A small model may try to save it instead.
    if is_recall_question(user_text):
        return _ask_model(user_text)

    # Clear memory requests don't depend on the model either. It misses many Tanglish ones.
    if not _may_be_combined(user_text):
        memory_reply = _try_handle_memory_command(user_text)
        if memory_reply is not None:
            return memory_reply

    found = connectors.match(user_text)
    if found is not None:
        reply = _propose(*found, user_text)
        _add_to_history(user_text, reply)    # so that "open the second one" makes sense
        return reply
    turned_off = connectors.match_off(user_text)
    if turned_off:
        return (f"\"{turned_off}\" is turned off, so I can't do that yet. Press CONNECTORS at the top of Wolfex on "
                "your PC, turn it on, and ask me again.")

    model_reply = _try_model_actions(user_text)
    if model_reply is not None:
        return model_reply

    file_request = match_file_request(user_text)
    if file_request is not None:
        return _propose("create_file", {"file_type": file_request[0], "about": file_request[1]})

    memory_reply = _try_handle_memory_command(user_text)
    if memory_reply is not None:
        return memory_reply

    security_reply = _try_handle_security_command(user_text)
    if security_reply is not None:
        return security_reply

    task_reply = _try_handle_task_command(user_text)
    if task_reply is not None:
        return task_reply

    return _ask_model(user_text)


def reset_conversation():
    """Clears Wolfex's SHORT-term (this session's) conversation memory.
    Long-term memories (stored via 'remember that...') are NOT affected."""
    conversation_history.clear()
    action_agent.cancel_waiting()
