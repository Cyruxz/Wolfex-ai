"""The security, memory, reminder and action changes working together in the real brain.py.

Uses a temporary memory database and task file. PC actions and the AI model are stand-ins.
"""
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

import chromadb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_actions import FakeClient, SafeCase, text_reply, tool_reply

import action_agent as agent
import reminders
import tasks

_temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
_real_client = chromadb.PersistentClient
BIRTHDAY = 'my birthday is March 3'
SISTER = "my sister's name is Priya"


class RealBrain(SafeCase):
    """The real brain.py and memory.py, on a temporary database."""
    def setUp(self):
        super().setUp()
        openai = types.ModuleType('openai')
        openai.OpenAI = MagicMock()
        for p in (patch.dict(sys.modules, {'openai': openai}),
                  patch.dict(os.environ, {'WOLFEX_USE_LOCAL_LLM': 'true', 'WOLFEX_ACTIONS': 'on'})):
            p.start()
            self.addCleanup(p.stop)
        for name in ('memory', 'memory_commands', 'brain', 'config'):
            sys.modules.pop(name, None)
        with patch.object(chromadb, 'PersistentClient', lambda path: _real_client(path=_temp.name)):
            self.memory = importlib.import_module('memory')
        self.assertEqual(Path(self.memory._client.get_settings().persist_directory), Path(_temp.name))
        self.brain = importlib.import_module('brain')
        self.memory.forget_all()
        for fact in (BIRTHDAY, SISTER):
            self.memory.remember(fact)

    def say(self, text, *replies):
        self.brain.local_client = self.client = FakeClient(*replies)
        return self.brain.ask_halo(text)

    def stored(self):
        return sorted(self.memory._collection.get()['documents'])

    def saved_tasks(self):
        return [(t['description'], bool(t.get('due_at'))) for t in tasks._load_tasks()]


class Together(RealBrain):
    # --- reminders and the AI model
    def test_timed_reminder_never_needs_the_model(self):
        self.assertIn("I'll remind you tomorrow at 5:00 PM", self.say('remind me to call mom tomorrow at 5 pm'))
        self.assertEqual(self.client.requests, [])

    def test_reminder_chosen_by_the_model_gets_an_alert(self):
        for args in ({'description': 'call mom', 'deadline': 'tomorrow at 5 pm'},
                     {'description': 'remind me to call mom at 5 pm'},
                     {'description': 'call mom at 5 pm', 'deadline': '5 pm'},
                     {'description': 'call mom in 20 minutes', 'deadline': 'null'}):
            with self.subTest(args):
                tasks._save_tasks([])
                reply = self.say('open notepad and remind me to call mom',
                                 tool_reply(('open_app', {'app': 'notepad'}), ('add_task', args)), text_reply(''))
                self.assertIn('Opening notepad.', reply)
                self.assertIn("I'll remind you", reply)
                self.assertEqual(self.saved_tasks(), [('Call mom', True)])

    def test_reminder_first_then_another_request(self):
        reply = self.say('remind me to call mom at 5 pm and open notepad',
                         tool_reply(('add_task', {'description': 'call mom', 'deadline': '5 pm'}),
                                    ('open_app', {'app': 'notepad'})), text_reply(''))
        self.assertIn("I'll remind you", reply)
        self.assertIn('Opening notepad.', reply)

    def test_time_comes_from_the_users_own_words(self):
        for text, description, saved in (
                ('open notepad and remind me to stretch in 20 minutes', 'stretch', 'Stretch'),
                ('remind me to call mom and dad in 20 minutes and lock my pc', 'call mom and dad', 'Call mom and dad'),
                ('lock my pc and add a task to stretch in 20 minutes', 'remind me to stretch in 20 minutes', 'Stretch')):
            with self.subTest(text):
                tasks._save_tasks([])
                self.say(text, tool_reply(('add_task', {'description': description, 'deadline': 'PT20M'})), text_reply(''))
                self.assertEqual(self.saved_tasks(), [(saved, True)])

    def test_each_reminder_keeps_its_own_time(self):
        self.say('remind me to stretch in 20 minutes and remind me to call mom in 2 hours', tool_reply(
            ('add_task', {'description': 'stretch', 'deadline': 'PT20M'}),
            ('add_task', {'description': 'call mom', 'deadline': 'PT2H'})), text_reply(''))
        first, second = (reminders.datetime.fromisoformat(t['due_at']) for t in tasks._load_tasks())
        self.assertAlmostEqual((second - first).total_seconds(), 100 * 60, delta=5)

    def test_and_inside_a_timed_reminder_stays_one_reminder(self):
        self.assertIn('Call mom and dad', self.say('remind me to call mom and dad tomorrow at 5 pm'))
        self.assertEqual(self.client.requests, [])

    def test_combined_reminder_is_still_saved_when_the_model_is_offline(self):
        self.assertIn("won't alert", self.say('remind me to buy milk and bread', ConnectionError('refused')))
        self.assertEqual(self.saved_tasks(), [('Buy milk and bread', False)])

    def test_unreadable_time_is_saved_and_says_there_is_no_alert(self):
        reply = self.say('put pay rent on my list for someday', tool_reply(
            ('add_task', {'description': 'pay rent', 'deadline': 'someday'})), text_reply(''))
        self.assertIn("won't alert", reply)
        self.assertEqual(self.saved_tasks(), [('pay rent', False)])

    # --- memory and the AI model
    def test_memory_questions_are_answered_and_never_saved(self):
        for text in ('do you remember my birthday?', 'can you remember my birthday?',
                     'can you remember what my birthday is?', 'what do you remember about me?',
                     'en birthday nyabagam irukka?', 'you remember my birthday, right?'):
            with self.subTest(text):
                self.assertEqual(self.say(text, text_reply('March 3!')), 'March 3!')
                self.assertNotIn('tools', self.client.requests[0])
                self.assertIn(BIRTHDAY, self.client.requests[0]['messages'][-1]['content'])
                self.assertEqual(self.stored(), sorted([BIRTHDAY, SISTER]))

    def test_model_cannot_save_from_a_question(self):
        for text, fact in (('open notepad and do you remember my birthday?', 'user asked about a birthday'),
                           ('when is my birthday?', BIRTHDAY + ' maybe'), ('tell me my birthday', 'my birthday')):
            with self.subTest(text):
                self.assertIn("haven't saved", self.say(text, tool_reply(('remember', {'fact': fact})), text_reply('')))
                self.assertEqual(self.stored(), sorted([BIRTHDAY, SISTER]))

    def test_model_can_save_a_real_request(self):
        for text in ('open notepad and remember my car is blue', 'can you keep in mind that my car is blue?',
                     'inime en car blue nu note pannu'):
            with self.subTest(text):
                self.say(text, tool_reply(('remember', {'fact': 'my car is blue'})), text_reply(''))
                self.assertIn('my car is blue', self.stored())
                self.memory.forget_matching('my car is blue')

    def test_deleting_waits_and_only_removes_the_matching_memory(self):
        reply = self.say('forget my birthday', tool_reply(('forget_memory', {'about': 'my birthday'})))
        self.assertIn(f'Delete this memory: "{BIRTHDAY}"', reply)
        self.assertEqual(len(self.stored()), 2)
        self.say('yes', text_reply(''))
        self.assertEqual(self.stored(), [SISTER])

    def test_similar_but_different_memory_is_never_offered_for_deletion(self):
        reply = self.say("forget my brother's name",
                         tool_reply(('forget_memory', {'about': "my brother's name"})), text_reply(''))
        self.assertIn("couldn't find a memory", reply)
        self.assertIsNone(agent.waiting_approval())

    def test_clear_memory_requests_do_not_need_the_model(self):
        for text, fact in (('en car blue nyabagam vechuko', 'en car blue'), ('remember my bike is red', 'my bike is red')):
            self.say(text)
            self.assertIn(fact, self.stored())
        self.assertIn('I still have this saved', self.say("there is no more sister's name"))
        self.assertEqual(self.client.requests, [])

    def test_correction_waits_and_then_replaces(self):
        reply = self.say('actually my birthday is March 5, not March 3')
        self.assertIn('I need your OK', reply)
        self.assertEqual(self.stored(), sorted([BIRTHDAY, SISTER]))
        self.say('yes')
        self.assertEqual(self.stored(), sorted(['my birthday is March 5', SISTER]))

    def test_copies_of_a_memory_are_deleted_together(self):
        self.memory.remember('My birthday is March 3.')
        self.say('forget my birthday')
        self.say('yes')
        self.assertEqual(self.stored(), [SISTER])

    def test_actions_copied_from_the_prompt_examples_do_not_run(self):
        reply = self.say('5 manikku amma ku call panna solli', tool_reply(
            ('open_app', {'app': 'spotify'}), ('add_task', {'description': 'pay rent'})))
        self.assertIn("couldn't work out", reply)
        self.popen.assert_not_called()
        self.assertEqual(self.saved_tasks(), [])
        self.assertIn('Opening spotify', self.say('spotify konjam open pannu', tool_reply(
            ('open_app', {'app': 'spotify'})), text_reply('')))

    def test_several_matches_ask_which(self):
        self.memory.remember('my birthday party is on Sunday')
        reply = self.say('forget my birthday', tool_reply(('forget_memory', {'about': 'my birthday'})), text_reply(''))
        self.assertIn('Which one', reply)
        self.assertIsNone(agent.waiting_approval())

    def test_changing_a_memory(self):
        self.say('my birthday is March 5, change it', tool_reply(
            ('change_memory', {'about': 'my birthday', 'new_fact': 'my birthday is March 5'})))
        self.say('yes', text_reply(''))
        self.assertEqual(self.stored(), sorted(['my birthday is March 5', SISTER]))

    def test_without_model_actions_deleting_uses_the_strict_match(self):
        self.brain._model_actions = False
        self.assertEqual(self.say('There is no problem', text_reply('Good!')), 'Good!')
        self.assertIn("haven't removed anything", self.say("forget my brother's name"))
        self.assertEqual(len(self.stored()), 2)
        self.assertIn('I need your OK', self.say('forget my birthday'))
        self.assertEqual(len(self.stored()), 2)
        self.say('yes')
        self.assertEqual(self.stored(), [SISTER])

    def test_deleting_everything_always_waits(self):
        for on in (True, False):
            self.brain._model_actions = on
            for text in ('wipe your memory', 'Hey Wolfex, forget all my memories please!'):
                with self.subTest(text=text, model=on):
                    self.assertIn('I need your OK', self.say(text))
                    self.assertEqual(len(self.stored()), 2)

    # --- approvals
    def test_reminder_or_reset_cancels_a_waiting_shutdown(self):
        for cancel in (lambda: self.say('remind me to call mom tomorrow at 5 pm'), self.brain.reset_conversation):
            self.say('shut down my pc')
            self.assertIsNotNone(agent.waiting_approval())
            cancel()
            self.say('yes', tool_reply(('just_reply', {})), text_reply('Yes what?'))
            self.assertEqual(self.shutdowns(), [])


if __name__ == '__main__':
    unittest.main()
