"""Choosing the AI model, and Claude doing everything the other models do.

The real anthropic package talks to a stand-in for Anthropic on this PC. It refuses the
mistakes the real service refuses. No real key or account is used.
"""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import io
import json
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_connectors

import action_agent as agent
import ai_model
import attachments
import connectors
import tasks
from actions import ActionError
from ai_model_routes import register_ai_model_routes

try:
    import anthropic
except ImportError:
    anthropic = None

KEY = "fake-key-SECRET123"


def text(words):
    return {"type": "text", "text": words}


def use(name, args, call_id="toolu_1"):
    return {"type": "tool_use", "id": call_id, "name": name, "input": args}


THINKING = {"type": "thinking", "thinking": "", "signature": "sig-1"}


class FakeAnthropic(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def fail(self, status, kind, message):
        self.answer(status, {"type": "error", "error": {"type": kind, "message": message}})

    def signed_in(self):
        sent = self.headers.get("x-api-key") or self.headers.get("Authorization", "").removeprefix("Bearer ")
        if sent != KEY:
            self.fail(401, "authentication_error", "invalid x-api-key")
        return sent == KEY

    def do_GET(self):
        if self.signed_in():
            model = self.path.split("?")[0].rsplit("/", 1)[-1]
            if model in self.server.models:
                self.answer(200, {"type": "model", "id": model, "display_name": model,
                                  "created_at": "2026-12-01T00:00:00Z"})
            else:
                self.fail(404, "not_found_error", f"model: {model}")

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not self.signed_in():
            return
        problem = self.problem(body)
        if problem:
            self.server.problems.append(problem)
            return self.fail(400, "invalid_request_error", problem)
        self.server.requests.append({**body, "beta": self.headers.get("anthropic-beta", "")})
        reply = self.server.replies.pop(0)
        if isinstance(reply, tuple):
            return self.fail(*reply)
        blocks, stop = (reply["blocks"], reply["stop"]) if isinstance(reply, dict) else (reply, None)
        stop = stop or ("tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn")
        self.answer(200, {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"],
                          "content": blocks, "stop_reason": stop, "stop_sequence": None,
                          "usage": {"input_tokens": 1, "output_tokens": 1}})

    def problem(self, body):
        """The rules of the current Claude models that Wolfex could break."""
        for name in ("temperature", "top_p", "top_k"):
            if name in body:
                return f"{name} is not supported"
        haiku = "haiku" in body["model"]
        if "fallbacks" in body and (haiku or "server-side-fallback-2026-07-01" not in self.headers.get("anthropic-beta", "")):
            return "fallbacks not accepted"
        messages = body["messages"]
        if messages[0]["role"] != "user" or messages[-1]["role"] != "user":
            return "must start and end with user"
        waiting = set()
        for message in messages:
            content = message["content"]
            blocks = content if isinstance(content, list) else [text(content)]
            if not blocks or any(b["type"] == "text" and not b["text"] for b in blocks):
                return "empty text"
            results = {b["tool_use_id"] for b in blocks if b["type"] == "tool_result"}
            if results != waiting:
                return f"tool results {results} don't answer {waiting}"
            waiting = {b["id"] for b in blocks if b["type"] == "tool_use"}
        return None


@unittest.skipIf(anthropic is None, "anthropic is not installed")
class ClaudeCase(test_connectors.ConnectorCase):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAnthropic)
        self.server.requests, self.server.replies, self.server.problems = [], [], []
        self.server.models = set(ai_model.CLAUDE_MODELS)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        os.environ.pop("ANTHROPIC_API_KEY", None)
        for p in (patch.object(ai_model, "provider", self.real_provider),
                  patch.object(ai_model, "CLAUDE_URL", f"http://127.0.0.1:{self.server.server_port}"),
                  patch.object(ai_model, "_claude", None),
                  patch.object(ai_model.config, "USE_LOCAL_LLM", True),
                  patch.object(ai_model.config, "GOOGLE_API_KEY", "")):
            p.start()
            self.addCleanup(p.stop)
        sys.modules.pop("brain", None)
        self.addCleanup(sys.modules.pop, "brain", None)
        self.brain = importlib.import_module("brain")

    def tearDown(self):
        self.assertEqual(self.server.problems, [])    # nothing the real service would refuse

    def claude(self, *replies, model=None):
        if ai_model.provider() != "claude" or model:
            ai_model.choose("claude", model, KEY)
        self.server.replies[:] = replies

    def say(self, words, *replies):
        self.claude(*replies)
        return self.brain.ask_halo(words)


class Choosing(ClaudeCase):
    def test_config_decides_until_you_choose(self):
        self.assertEqual(ai_model.provider(), "local")
        with patch.object(ai_model.config, "USE_LOCAL_LLM", False):
            self.assertEqual(ai_model.provider(), "gemini")

    def test_key_is_kept_in_credential_manager_only(self):
        ai_model.choose("claude", "claude-sonnet-5-6", f"  {KEY}\n")
        self.assertEqual(self.saved, {"brain:claude": KEY})
        self.assertEqual(json.loads(Path(ai_model.SETTINGS_FILE).read_text()),
                         {"provider": "claude", "claude_model": "claude-sonnet-5-6"})
        self.assertNotIn("SECRET", json.dumps(ai_model.describe()))
        self.assertEqual(ai_model.label(), "Claude Sonnet 5.6")

    def test_a_choice_that_cannot_work_changes_nothing(self):
        self.server.models.discard("claude-opus-5-6")
        for args, why in ((("claude", None, "sk-ant-wrong"), "didn't accept"), (("claude", None, None), "no Claude key"),
                          (("claude", "claude-opus-5-6", KEY), "can't use this Claude model"),
                          (("claude", "gpt", KEY), "don't know"), (("gemini",), "no Gemini key"), (("x",), "Pick one")):
            with self.subTest(args[:2]), self.assertRaises(ActionError) as caught:
                ai_model.choose(*args)
            self.assertIn(why, str(caught.exception))
            self.assertNotIn("SECRET", str(caught.exception))
        self.assertEqual((ai_model.provider(), self.saved), ("local", {}))

    def test_switching_back_and_forth_needs_the_key_once(self):
        self.claude()
        ai_model.choose("local")
        self.assertEqual(ai_model.provider(), "local")
        ai_model.choose("claude")
        self.assertEqual(ai_model.provider(), "claude")
        ai_model.forget_key("claude")
        self.assertEqual((ai_model.provider(), self.saved), ("local", {}))

    def test_panel_routes_work_on_the_pc_only(self):
        app, changed = Flask(__name__), Mock()
        register_ai_model_routes(app, changed)
        page = app.test_client()
        self.assertEqual(page.get("/brain").get_json()["provider"], "local")
        bad = page.post("/brain/choose", json={"provider": "claude", "key": "nope"})
        self.assertEqual(bad.status_code, 400)
        changed.assert_not_called()
        good = page.post("/brain/choose", json={"provider": "claude", "key": KEY})
        self.assertEqual(good.get_json()["provider"], "claude")
        self.assertNotIn(KEY, good.get_data(as_text=True))
        changed.assert_called_once()
        for outside in ({"environ_overrides": {"REMOTE_ADDR": "192.168.1.5"}}, {"headers": {"X-Forwarded-For": "100.64.0.2"}}):
            self.assertEqual(page.get("/brain", **outside).status_code, 403)
            self.assertEqual(page.post("/brain/choose", json={"provider": "local"}, **outside).status_code, 403)
        self.assertEqual(ai_model.provider(), "claude")


class Talking(ClaudeCase):
    def test_chat_and_history(self):
        self.assertEqual(self.say("hi da", [THINKING, text("Hey machi!")]), "Hey machi!")
        self.assertEqual(self.say("how are you", [text("Super!")]), "Super!")
        sent = self.server.requests[1]
        self.assertEqual([m["content"] for m in sent["messages"]], ["hi da", "Hey machi!", "how are you"])
        self.assertEqual(sent["model"], "claude-opus-5-6")
        self.assertEqual(sent["system"][0]["cache_control"], {"type": "ephemeral"})

    def test_long_conversation_and_recall_questions(self):
        for i in range(14):
            self.say(f"tell me fact {i}", [text(f"fact {i}")])
        self.assertEqual(self.say("do you remember my birthday?", [text("March 3")]), "March 3")

    def test_conversation_carries_over_from_the_local_model(self):
        from test_actions import FakeClient, text_reply
        self.brain.local_client = FakeClient(text_reply(""), text_reply("Vanakkam!"))
        self.assertEqual(self.brain.ask_halo("hello there"), "Vanakkam!")
        self.say("and now?", [text("Now it's Claude")])
        self.assertEqual(self.server.requests[0]["messages"][1]["content"], "Vanakkam!")

    def test_haiku_gets_no_fallbacks(self):
        self.claude([text("hi")], model="claude-haiku-5-5")
        self.brain.ask_halo("hello there")
        self.assertNotIn("fallbacks", self.server.requests[0])
        self.claude([text("hi")], model="claude-opus-5-6")
        self.brain.ask_halo("hello there")
        self.assertEqual(self.server.requests[1]["fallbacks"], "default")

    def test_errors_are_explained_and_wolfex_goes_on(self):
        no_credit = (400, "invalid_request_error", "Your credit balance is too low")
        self.assertIn("credit has run out", self.say("tell me a joke", no_credit))
        self.assertNotIn("SECRET", self.brain.ask_halo("hm"))
        self.assertEqual(self.say("tell me a joke", [text("ok")]), "ok")

    def test_refusal(self):
        self.assertIn("can't help", self.say("something bad", {"blocks": [], "stop": "refusal"}))


class Acting(ClaudeCase):
    def test_several_actions_then_a_reply(self):
        reply = self.say("open notepad and add a task to buy milk",
                         [THINKING, use("open_app", {"app": "notepad"}), use("add_task", {"description": "Buy milk"}, "toolu_2")],
                         [text("All set.")])
        self.popen.assert_called_once()
        self.assertIn("Buy milk", tasks.list_pending_tasks())
        self.assertTrue(reply.endswith("All set."))
        self.assertEqual(self.server.requests[1]["messages"][1]["content"][0], THINKING)    # untouched

    def test_risky_action_waits_for_approval_then_continues(self):
        reply = self.say("lock my pc and then shut it down",
                         [THINKING, use("lock_pc", {}), use("shut_down_pc", {}, "toolu_2")], [text("Good night!")])
        self.assertIn("I need your OK", reply)
        self.assertEqual(self.shutdowns(), [])
        self.assertIn("Good night!", self.brain.answer_approval_button(agent.waiting_approval()["id"], True))
        self.assertEqual(len(self.shutdowns()), 1)

    def test_changing_the_model_cancels_a_waiting_approval(self):
        self.say("lock my pc and then shut it down", [use("shut_down_pc", {})])
        self.brain.model_changed()
        self.assertIsNone(agent.waiting_approval())

    def test_a_reply_that_was_cut_off_or_refused_never_acts(self):
        for stop in ("max_tokens", "refusal"):
            self.say("lock my pc and mute it", {"blocks": [use("lock_pc", {})], "stop": stop})
        self.windows.assert_not_called()

    def test_connector_actions(self):
        connectors.set_on("github", True)
        self.saved["github"] = test_connectors.TOKEN
        self.say("what is issue 12 in shop-app about, and is it bad",
                 [use("github_read", {"repo": "shop-app", "number": 12})], [text("Login fails.")])
        self.assertIn("github_create_issue", [t["name"] for t in self.server.requests[0]["tools"]])
        self.assertIn("Login fails", self.server.requests[1]["messages"][-1]["content"][0]["content"])


class Files(ClaudeCase):
    def test_file_content(self):
        import file_generation
        self.claude([THINKING, text("print('hi')")])
        self.assertEqual(file_generation._call_llm_for_content("Write python"), "print('hi')")

    def test_half_a_file_is_never_used(self):
        self.claude({"blocks": [text("def a():")], "stop": "max_tokens"})
        with self.assertRaises(ActionError):
            attachments._llm("edit", "file")

    def picture(self, kind, size=(40, 30), mode="RGB"):
        from PIL import Image
        buffer = io.BytesIO()
        Image.new(mode, size, "red").save(buffer, kind)
        return buffer.getvalue()

    def test_pictures(self):
        from PIL import Image
        for kind, size, sent_as in (("PNG", (40, 30), "image/png"), ("BMP", (40, 30), "image/jpeg"),
                                    ("PNG", (9000, 20), "image/jpeg")):
            with self.subTest(kind=kind, size=size):
                self.claude([text("A red box")])
                data = self.picture(kind, size)
                # A wrong file extension must not matter.
                self.assertEqual(attachments._llm("look", "what is it?", images=[(data, "image/webp")]), "A red box")
                source = self.server.requests[-1]["messages"][0]["content"][0]["source"]
                self.assertEqual(source["media_type"], sent_as)
                with Image.open(io.BytesIO(base64.b64decode(source["data"]))) as image:
                    self.assertLessEqual(max(image.size), 2576)

    def test_local_model_limits_do_not_apply(self):
        self.assertEqual(attachments.qa_budget(), 1800)
        self.claude()
        self.assertEqual(attachments.qa_budget(), 30000)


class GeminiClient(unittest.TestCase):
    def test_client_is_kept(self):
        """The package closes a client that nothing holds, in the middle of its own request."""
        try:
            from google import genai
        except ImportError:
            self.skipTest("google-genai is not installed")
        with patch.object(ai_model, "key", lambda name: "k"), patch.object(ai_model, "_gemini", None), \
                patch.object(genai, "Client", side_effect=lambda **k: object()):
            self.assertIs(ai_model.gemini_client(), ai_model.gemini_client())


if __name__ == "__main__":
    unittest.main()
