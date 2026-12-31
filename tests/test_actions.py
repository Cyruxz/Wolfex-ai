"""Tests for model-chosen actions and approvals. Every PC effect is replaced by a mock:
nothing here can shut down, lock, open or mute anything."""
import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import action_agent as agent
import actions
import ai_model
import device_control
import tasks


def tool_reply(*calls):
    return NS(choices=[NS(message=NS(content="", tool_calls=[
        NS(id=f"c{i}", function=NS(name=name, arguments=json.dumps(args)))
        for i, (name, args) in enumerate(calls)]))])


def text_reply(text):
    return NS(choices=[NS(message=NS(content=text, tool_calls=None))])


class FakeClient:
    """Stands in for Ollama / LM Studio and plays back scripted replies."""
    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **request):
        self.requests.append({**request, "messages": list(request["messages"])})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


class SafeCase(unittest.TestCase):
    real_provider = staticmethod(ai_model.provider)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.memory = MagicMock()
        self.memory.recall.return_value = []
        self.memory.find_matches.return_value = []
        self.windows = MagicMock(side_effect=lambda args, success: success)
        self.popen = MagicMock()
        for p in (patch.object(device_control, "_windows_action", self.windows),
                  patch.object(device_control.subprocess, "Popen", self.popen),
                  patch.object(device_control.subprocess, "run", MagicMock()),
                  patch.object(device_control.webbrowser, "open", MagicMock(return_value=True)),
                  patch.object(device_control.shutil, "which", side_effect=lambda c: f"C:/{c}"),
                  patch.object(tasks, "TASKS_FILE", os.path.join(folder.name, "tasks.json")),
                  patch.object(ai_model, "SETTINGS_FILE", os.path.join(folder.name, "ai_model.json")),
                  patch.object(ai_model, "provider", lambda: "local"),    # whatever this PC uses
                  patch.dict(sys.modules, {"memory": self.memory})):
            p.start()
            self.addCleanup(p.stop)
        sys.modules.pop("memory_commands", None)    # must bind to the stand-in memory
        agent._take_approval()

    def ask(self, *replies):
        self.client = FakeClient(*replies)
        return agent.start(agent.LocalChat(self.client, "m", "system", [{"role": "user", "content": "x"}]))

    def shutdowns(self):
        return [c for c in self.windows.call_args_list if "/s" in c.args[0]]


class Combining(SafeCase):
    def test_two_actions_in_one_reply(self):
        reply = self.ask(tool_reply(("open_app", {"app": "notepad"}), ("add_task", {"description": "Buy milk"})),
                         text_reply("All set!"))
        self.popen.assert_called_once_with(["C:/notepad.exe"], shell=False)
        self.assertIn("Buy milk", tasks.list_pending_tasks())
        self.assertEqual(reply, "Opening notepad.\nAdded task: Buy milk")

    def test_second_action_can_depend_on_first(self):
        tasks.add_task("Call Amma")
        self.ask(tool_reply(("list_tasks", {})), tool_reply(("complete_task", {"number": 1})), text_reply("Done"))
        self.assertIn("Call Amma", self.client.requests[1]["messages"][-1]["content"])
        self.assertIn("no pending", tasks.list_pending_tasks())

    def test_completing_two_tasks_uses_the_numbers_the_user_saw(self):
        for name in ("A", "B", "C"):
            tasks.add_task(name)
        self.ask(tool_reply(("complete_task", {"number": 1}), ("complete_task", {"number": "2"})), text_reply(""))
        self.assertEqual(tasks.list_pending_tasks(), "Pending tasks:\n1. C")

    def test_repeated_call_runs_once(self):
        call = ("add_task", {"description": "Buy milk"})
        self.ask(tool_reply(call, call), tool_reply(call), text_reply("x"))
        self.assertEqual(tasks.list_pending_tasks().count("Buy milk"), 1)

    def test_action_limit(self):
        self.ask(tool_reply(*[("add_task", {"description": f"t{i}"}) for i in range(20)]))
        self.assertEqual(len(tasks._load_tasks()), agent.MAX_ACTIONS)

    def test_model_failure_after_an_action_does_not_repeat_it(self):
        reply = self.ask(tool_reply(("add_task", {"description": "Buy milk"})), RuntimeError("gone"))
        self.assertEqual(reply, "Added task: Buy milk")

    def test_unknown_or_bad_calls_run_nothing(self):
        self.ask(tool_reply(("format_disk", {}), ("open_app", {"app": "cmd.exe"}), ("open_app", {})),
                 text_reply("Sorry"))
        self.popen.assert_not_called()
        self.assertEqual(len(self.client.requests[1]["messages"]), 6)  # every call got an answer

    def test_failed_part_of_a_request_is_reported(self):
        reply = self.ask(tool_reply(("lock_pc", {}), ("open_app", {"app": "gmail"})), text_reply(""))
        self.assertIn("Lock command sent", reply)
        self.assertIn("I couldn't open app", reply)

    def test_corrected_call_is_not_reported_as_a_problem(self):
        reply = self.ask(tool_reply(("open_app", {"app": "gmail"})), tool_reply(("open_app", {"app": "chrome"})),
                         text_reply(""))
        self.assertEqual(reply, "Opening chrome.")

    def test_small_talk_uses_a_plain_reply_without_tools(self):
        self.assertEqual(self.ask(tool_reply(("just_reply", {})), text_reply("Hi machi!")), "Hi machi!")
        self.assertNotIn("tools", self.client.requests[1])
        self.assertEqual(self.client.requests[1]["messages"][0]["content"], "system")

    def test_several_calls_written_as_text(self):
        self.ask(text_reply('{"name":"open_app","parameters":{"app":"notepad"}} \n{"name":"lock_pc","parameters":{}}'),
                 text_reply(""))
        self.popen.assert_called_once()
        self.windows.assert_called_once()

    def test_call_written_as_text(self):
        self.ask(text_reply('{"name": "lock_pc", "parameters": {}}'), text_reply(""))
        self.windows.assert_called_once()


class Approval(SafeCase):
    def test_every_risky_action_is_marked(self):
        risky = {a.name for a in actions.ACTIONS.values() if a.risky}
        self.assertEqual(risky, {"shut_down_pc", "create_file", "forget_memory", "change_memory",
                                 "forget_everything"})
        for name in risky:
            self.assertIsNotNone(actions.ACTIONS[name].summary)

    def test_safe_action_runs_and_risky_one_waits(self):
        reply = self.ask(tool_reply(("add_task", {"description": "Back up"}), ("shut_down_pc", {})))
        self.assertTrue(reply.startswith("Added task: Back up\n\nI need your OK first:"))
        self.assertEqual(self.shutdowns(), [])
        self.client.replies.append(text_reply("Good night!"))
        self.assertIn("Shutting down in 30 seconds", agent.answer_by_text("Yes."))
        self.assertEqual(len(self.shutdowns()), 1)
        self.assertEqual([m["role"] for m in self.client.requests[1]["messages"][-3:]], ["assistant", "tool", "tool"])

    def test_actions_after_a_risky_one_wait_too(self):
        self.ask(tool_reply(("shut_down_pc", {}), ("lock_pc", {})))
        self.windows.assert_not_called()
        self.assertEqual(len(agent.waiting_approval()["steps"]), 2)

    def test_no_cancels(self):
        for word in ("no", "Cancel!", "don't", "venda"):
            self.ask(tool_reply(("shut_down_pc", {})))
            self.assertIn("cancelled", agent.answer_by_text(word))
            self.assertIsNone(agent.answer_by_text("yes"))
        self.assertEqual(self.shutdowns(), [])

    def test_other_message_cancels(self):
        self.ask(tool_reply(("shut_down_pc", {})))
        self.assertIsNone(agent.answer_by_text("yes but what does that do?"))
        self.assertIsNone(agent.answer_by_text("yes"))
        self.assertEqual(self.shutdowns(), [])

    def test_expires(self):
        self.ask(tool_reply(("shut_down_pc", {})))
        agent._waiting.created -= agent.APPROVAL_SECONDS + 1
        self.assertIsNone(agent.waiting_approval())
        self.assertIsNone(agent.answer_by_text("yes"))
        self.assertEqual(self.shutdowns(), [])

    def test_button_works_once_and_only_for_its_own_request(self):
        self.ask(tool_reply(("shut_down_pc", {})))
        shown = agent.waiting_approval()["id"]
        self.assertIn("no longer waiting", agent.answer_by_id("other", True))
        self.assertIn("no longer waiting", agent.answer_by_id(None, True))
        self.client.replies.append(text_reply(""))
        agent.answer_by_id(shown, True)
        self.assertIn("no longer waiting", agent.answer_by_id(shown, True))
        self.assertEqual(len(self.shutdowns()), 1)

    def test_model_cannot_approve_itself(self):
        reply = self.ask(tool_reply(("shut_down_pc", {"confirmed": True, "approved": "yes"})))
        self.assertIn("I need your OK", reply)
        self.assertEqual(self.shutdowns(), [])

    def test_new_risky_step_after_approval_asks_again(self):
        self.memory.find_matches.return_value = [("1", "Exam on Monday")]
        self.memory.forget_matching.return_value = "Got it, I removed this"
        self.ask(tool_reply(("forget_memory", {"about": "exam"})))
        self.client.replies.append(tool_reply(("shut_down_pc", {})))
        self.assertIn("I need your OK", agent.answer_by_text("yes"))
        self.assertEqual(self.shutdowns(), [])

    def test_memory_approval_shows_and_deletes_the_exact_memory(self):
        self.memory.find_matches.return_value = [("1", "Exam on Monday")]
        self.memory.forget_matching.return_value = "Got it, I removed this"
        self.assertIn('Delete this memory: "Exam on Monday"',
                      self.ask(tool_reply(("forget_memory", {"about": "exam"}))))
        self.memory.forget_matching.assert_not_called()
        self.client.replies.append(text_reply(""))
        agent.answer_by_text("ok")
        self.memory.forget_matching.assert_called_once_with("Exam on Monday")

    def test_changing_a_memory_keeps_the_old_one_if_it_cannot_be_replaced(self):
        self.memory.find_matches.return_value = [("1", "Exam on Monday")]
        self.memory.forget_matching.return_value = "Several memories match."
        self.ask(tool_reply(("change_memory", {"about": "exam", "new_fact": "Exam on Friday"})))
        self.assertIn("Several memories match", agent.answer_by_text("yes"))
        self.memory.remember.assert_not_called()

    def test_failed_step_stops_the_risky_steps_after_it(self):
        files = MagicMock()
        files.create_file.return_value = ("I ran into an error creating that file: disk full", None)
        with patch.dict(sys.modules, {"file_generation": files}):
            self.ask(tool_reply(("create_file", {"file_type": "text", "about": "notes"}), ("shut_down_pc", {})))
            files.create_file.assert_not_called()
            reply = agent.answer_by_text("yes")
        self.assertIn("disk full", reply)
        self.assertIn("Skipped", reply)
        self.assertEqual(self.shutdowns(), [])


class Brain(SafeCase):
    """The real brain.py, with the model client and memory replaced."""
    def setUp(self):
        super().setUp()
        openai = types.ModuleType("openai")
        openai.OpenAI = MagicMock()
        p = patch.dict(sys.modules, {"openai": openai})
        p.start()
        self.addCleanup(p.stop)
        sys.modules.pop("brain", None)
        self.addCleanup(sys.modules.pop, "brain", None)
        with patch.dict(os.environ, {"WOLFEX_USE_LOCAL_LLM": "true", "WOLFEX_ACTIONS": "on"}):
            sys.modules.pop("config", None)
            self.brain = importlib.import_module("brain")

    def use(self, *replies):
        self.brain.local_client = self.client = FakeClient(*replies)

    def test_combined_request_reaches_the_model(self):
        self.use(tool_reply(("open_app", {"app": "notepad"}), ("lock_pc", {})), text_reply(""))
        reply = self.brain.ask_halo("open notepad and lock my pc")
        self.assertEqual(reply, "Opening notepad.\nLock command sent to Windows.")

    def test_exact_command_skips_the_model(self):
        self.use()
        self.assertEqual(self.brain.ask_halo("open notepad"), "Opening notepad.")
        self.assertEqual(self.client.requests, [])

    def test_simple_remember_skips_the_model_but_a_combined_one_does_not(self):
        self.memory.remember.return_value = "saved"
        self.use(tool_reply(("remember", {"fact": "exam Monday"}), ("lock_pc", {})), text_reply(""))
        self.assertEqual(self.brain.ask_halo("Remember that my exam is on Monday"), "saved")
        self.assertEqual(self.client.requests, [])
        self.brain.ask_halo("remember that my exam is on Monday and lock my pc")
        self.windows.assert_called_once()

    def test_exact_shutdown_waits_and_old_confirmation_phrase_works(self):
        self.use()
        self.assertIn("I need your OK", self.brain.ask_halo("Shut down my PC"))
        self.assertEqual(self.shutdowns(), [])
        self.brain.ask_halo("yes shutdown confirmed")
        self.assertEqual(len(self.shutdowns()), 1)

    def test_model_without_actions_falls_back_and_is_asked_only_once(self):
        self.use(RuntimeError("registry.ollama.ai/library/x does not support tools"), text_reply("Hi!"))
        self.assertEqual(self.brain.ask_halo("add a task to buy milk"), "Added task: Buy milk")
        self.assertEqual(self.brain.ask_halo("hello there"), "Hi!")
        self.assertNotIn("tools", self.client.requests[1])

    def test_fallback_still_asks_before_risky_actions(self):
        self.use(RuntimeError("does not support tools"))
        self.assertIn("Create a new python file", self.brain.ask_halo("create a python script that sorts a list"))
        self.assertIn("cancelled", self.brain.ask_halo("no"))
        self.assertIn("I need your OK", self.brain.ask_halo("wipe your memory"))
        self.memory.forget_all.assert_not_called()

    def test_model_offline_still_runs_fixed_phrases(self):
        self.use(ConnectionError("refused"))
        self.assertIn("no pending tasks", self.brain.ask_halo("show my tasks"))
        self.assertTrue(self.brain._model_actions)


class Gemini(SafeCase):
    def test_thought_signature_and_results_are_returned(self):
        try:
            from google.genai import types as g
        except ImportError:
            self.skipTest("google-genai is not installed")
        content = g.Content(role="model", parts=[
            g.Part(function_call=g.FunctionCall(name="add_task", args={"description": "Buy milk"}),
                   thought_signature=b"sig"),
            g.Part(function_call=g.FunctionCall(name="lock_pc", args={}))])
        final = g.Content(role="model", parts=[g.Part(text="Done!")])
        client = MagicMock()
        sent = []
        replies = [content, final]
        client.models.generate_content.side_effect = lambda **k: (
            sent.append(list(k["contents"])) or NS(candidates=[NS(content=replies.pop(0))]))
        reply = agent.start(agent.GeminiChat(client, "g", "s", [g.Content(role="user", parts=[g.Part(text="x")])]))
        self.assertTrue(reply.endswith("Done!"))
        self.assertIs(sent[1][1], content)
        self.assertEqual([p.function_response.name for p in sent[1][2].parts], ["add_task", "lock_pc"])


if __name__ == "__main__":
    unittest.main()
