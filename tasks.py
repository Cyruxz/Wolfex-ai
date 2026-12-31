"""
Wolfex Assistant - Task Management
Stores your tasks in a simple local JSON file (tasks.json), created automatically.
No external accounts needed - this is the easiest way to start with real task tracking.
"""

import json
import os
import threading
from datetime import datetime

TASKS_FILE = os.path.join(os.path.dirname(__file__), "tasks.json")

# The reminder watcher and your messages run in different threads; this keeps one
# from overwriting the other's change.
_lock = threading.RLock()


def _load_tasks():
    if not os.path.exists(TASKS_FILE):
        return []
    with open(TASKS_FILE, "r") as f:
        return json.load(f)


def _save_tasks(tasks):
    # Write a new file, then swap it in, so a crash mid-write can't destroy saved tasks.
    temp_file = TASKS_FILE + ".tmp"
    with open(temp_file, "w") as f:
        json.dump(tasks, f, indent=2)
    os.replace(temp_file, TASKS_FILE)


def add_task(description: str, deadline: str = None, due_at: datetime = None) -> str:
    """Adds a new task. deadline is an optional free-text string like 'tomorrow' or '2026-08-15'.
    due_at is an exact local time; reminders.py alerts once when it arrives."""
    task = {
        "description": description,
        "deadline": deadline,
        "done": False,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    if due_at:
        task["due_at"] = due_at.isoformat(timespec="seconds")
        task["alerted_at"] = None
    with _lock:
        tasks = _load_tasks()
        tasks.append(task)
        _save_tasks(tasks)
    return f"Added task: {description}" + (f" (due {deadline})" if deadline else "")


def complete_task(index: int) -> str:
    """Marks a task as done by its position number (1-based, as shown in list_pending_tasks)."""
    with _lock:
        tasks = _load_tasks()
        pending = [t for t in tasks if not t["done"]]
        if index < 1 or index > len(pending):
            return "I couldn't find a task at that number."
        target = pending[index - 1]
        target["done"] = True
        _save_tasks(tasks)
    return f"Marked done: {target['description']}"


def _due_time(task):
    """The exact reminder time, or None for plain tasks (including ones saved by older versions)."""
    try:
        return datetime.fromisoformat(task["due_at"])
    except (KeyError, TypeError, ValueError):
        return None


def claim_due_tasks(now: datetime) -> list:
    """Returns unfinished tasks whose reminder time has come, marking them as alerted
    so they are never returned again, even after a restart."""
    with _lock:
        tasks = _load_tasks()
        due = [t for t in tasks if not t["done"] and not t.get("alerted_at")
               and _due_time(t) and _due_time(t) <= now]
        if due:
            for t in due:
                t["alerted_at"] = now.isoformat(timespec="seconds")
            _save_tasks(tasks)
    return due


def list_pending_tasks() -> str:
    """Returns a readable summary of all pending (not done) tasks."""
    with _lock:
        tasks = _load_tasks()
    pending = [t for t in tasks if not t["done"]]
    if not pending:
        return "You have no pending tasks right now."

    lines = []
    for i, t in enumerate(pending, start=1):
        deadline_str = f" (due {t['deadline']})" if t.get("deadline") else ""
        due = _due_time(t)
        if due:
            clock = due.strftime("%I:%M %p").lstrip("0")
            label = "reminded" if t.get("alerted_at") else "reminder"
            deadline_str += f" ({label}: {due.strftime('%a')} {due.day} {due.strftime('%b')}, {clock})"
        lines.append(f"{i}. {t['description']}{deadline_str}")
    return "Pending tasks:\n" + "\n".join(lines)
