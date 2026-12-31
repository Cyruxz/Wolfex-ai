"""
Tests for saving, looking up and deleting memories. They run against a temporary database,
never wolfex_memory_db. They use ChromaDB's normal embedding model (downloaded on first use).

Run from the Wolfex folder with: python -m unittest discover -s tests -v
"""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import chromadb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# memory.py opens its database on import, so point it at a temporary folder first.
_temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
_real_client = chromadb.PersistentClient
for _name in ('memory', 'memory_commands', 'brain'):
    sys.modules.pop(_name, None)
with patch.object(chromadb, 'PersistentClient', lambda path: _real_client(path=_temp.name)):
    import memory
    import memory_commands
    import brain

BIRTHDAY = 'my birthday is March 3'
PEANUTS = 'I am allergic to peanuts'
MEETING = 'I have a meeting on Friday'
SISTER = "my sister's name is Priya"
COFFEE = "I don't like coffee"
AMMA = 'en amma peru Lakshmi'
FACTS = [BIRTHDAY, PEANUTS, MEETING, SISTER, COFFEE, AMMA]


def stored():
    return sorted(memory._collection.get()['documents'])


class MemoryTestCase(unittest.TestCase):
    def setUp(self):
        self.assertEqual(Path(memory._client.get_settings().persist_directory), Path(_temp.name))
        memory.forget_all()
        for fact in FACTS:
            memory.remember(fact)

    def say(self, text):
        return memory_commands.handle_memory_command(text)

    def assert_unchanged(self):
        self.assertEqual(stored(), sorted(FACTS))

    def assert_saves(self, text, fact):
        before = stored()
        self.say(text)
        self.assertEqual(stored(), sorted(before + [fact]))
        memory._collection.delete(where_document={'$contains': fact})

    def assert_forgets(self, text, fact):
        self.say(text)
        self.assertEqual(stored(), sorted(f for f in FACTS if f != fact))
        memory.remember(fact)


class Saving(MemoryTestCase):
    def test_requests_save(self):
        for text, fact in [
            ('remember that my car is blue', 'my car is blue'),
            ('Remember my car is blue', 'my car is blue'),
            ('Hey Wolfex, please remember that my car is blue.', 'my car is blue.'),
            ('Remember: my car is blue', 'my car is blue'),
            ('remember this: my car is blue', 'my car is blue'),
            ('I want you to remember that my car is blue', 'my car is blue'),
            ('You should always remember that my car is blue', 'my car is blue'),
            ('Can you remember that my car is blue?', 'my car is blue'),
            ('could you please remember my car is blue?', 'my car is blue'),
            ('Remember that my car is blue, okay?', 'my car is blue'),
            ('My car is blue, remember that.', 'My car is blue'),
            ('Good morning. Remember that my car is blue', 'my car is blue'),
            ("don't forget that my car is blue", 'my car is blue'),
            ('Don\u2019t forget my car is blue', 'my car is blue'),
            ('remember to call mom', 'to call mom'),
        ]:
            with self.subTest(text):
                self.assert_saves(text, fact)

    def test_tanglish_requests_save(self):
        for text in [
            'en car blue nyabagam vechuko', 'en car blue nu gnabagam vachukko da',
            'en car blue ninaivula vechiko', 'en car blue, remember pannu',
            'en car blue nu remember pannikko machi', 'nyabagam vechuko, en car blue',
            'remember panniko: en car blue', 'en car blue marakkadha',
            'en car blue nu marandhudadha', 'en car blue forget pannadha',
        ]:
            with self.subTest(text):
                self.assert_saves(text, 'en car blue')

    def test_questions_and_chat_do_not_save(self):
        for text in [
            'do you remember my birthday?', 'Do you remember my birthday',
            'do you remember that I am allergic to peanuts?', 'you remember my birthday?',
            'hey wolfex do you remember my birthday', 'can you remember my birthday?',
            'can you remember what my birthday is?', 'did you remember my birthday?',
            'what do you remember about me?', 'remember my birthday?', 'remember my birthday',
            'remember where I parked', 'remember when we went to Goa', 'remember me?',
            "I don't remember my password", "I can't remember where I kept my keys",
            'I remember my school days', 'help me remember my lines',
            'add a task to remember my passport', 'remember that?',
            'en birthday nyabagam irukka?', 'en birthday nyabagam irukka',
            'en birthday remember irukka?', 'en birthday remember pandriya?',
            'en birthday nyabagam vechurukiya?', 'en birthday theriyuma?',
        ]:
            with self.subTest(text):
                self.assertIsNone(self.say(text))
                self.assert_unchanged()

    def test_nothing_to_save_asks(self):
        for text in ['remember this', 'remember that', 'remember it', 'remember my passport',
                     'idha nyabagam vechuko', 'naan solradha nyabagam vechuko']:
            with self.subTest(text):
                self.assertIn('What should I remember', self.say(text))
                self.assert_unchanged()


class Forgetting(MemoryTestCase):
    def test_requests_forget(self):
        for text, fact in [
            ('forget that I have a meeting on Friday', MEETING),
            ('Please forget about the Friday meeting.', MEETING),
            ('Can you forget that I have a meeting on Friday?', MEETING),
            ('forget my birthday', BIRTHDAY),
            ('forget about my peanut allergy', PEANUTS),
            ('delete the memory about my sister', SISTER),
            ('remove my memory of my birthday', BIRTHDAY),
            ('forget about coffee', COFFEE),
            ('forget the meeting', MEETING),
            ('forget what I said about peanuts', PEANUTS),
            ("forget that I don't like coffee", COFFEE),
            ('en amma peru marandhudu', AMMA),
            ('meeting pathi maranthudu da', MEETING),
            ('en birthday forget pannidu', BIRTHDAY),
            ('en birthday memory delete pannu', BIRTHDAY),
        ]:
            with self.subTest(text):
                self.assert_forgets(text, fact)

    def test_chat_does_not_forget(self):
        for text in [
            'There is no problem', "there's no problem at all", 'There is no meeting today',
            'there is no coffee left', "that's wrong, the answer is 4", "that's not right",
            'forget it', 'forget the traffic', 'forget the meeting?', 'forget about it', 'did you forget that I have a meeting on Friday?',
            'I forgot my birthday', 'I always forget that I have a meeting on Friday',
            "don't forget my birthday", 'how do I delete the memory about my birthday?',
            'problem illa', 'meeting illa', 'adha marandhudu', 'en birthday marandhuten',
            'en birthday marandhutiya?', 'en birthday marakkadha',
        ]:
            with self.subTest(text):
                self.assertIsNone(self.say(text))
                self.assert_unchanged()

    def test_no_close_match_keeps_everything(self):
        for text in [
            'forget that the moon is cheese', 'forget my dentist appointment',
            "forget my brother's name", 'forget that my birthday is March 5',
            'forget that I like coffee', 'forget my car', 'en car marandhudu',
        ]:
            with self.subTest(text):
                self.assertIn("haven't removed anything", self.say(text))
                self.assert_unchanged()

    def test_out_of_date_remark_offers_but_does_not_delete(self):
        for text in ['there is no meeting on Friday', "That's wrong, my birthday is March 5"]:
            with self.subTest(text):
                self.assertIn('To remove it, say "forget that', self.say(text))
                self.assert_unchanged()

    def test_several_matches_asks_then_exact_one_works(self):
        other = 'I have a meeting on Monday'
        memory.remember(other)
        self.assertIn(other, self.say('forget about the meeting'))
        self.assertEqual(stored(), sorted(FACTS + [other]))
        self.say(f'forget that {other}')
        self.assert_unchanged()

    def test_leftover_question_from_old_bug_can_be_removed(self):
        memory.remember('my birthday?')
        self.say('forget that my birthday?')
        self.assertEqual(stored(), sorted(FACTS + ['my birthday?']))  # a question, not a request
        self.say('forget that my birthday')
        self.assert_unchanged()

    def test_forget_everything_needs_the_full_phrase(self):
        self.assertIn("haven't removed", self.say('forget everything'))
        self.assertIsNone(self.say('did you forget everything you know about me?'))
        self.assert_unchanged()
        self.say('Forget everything you know about me.')
        self.assertEqual(stored(), [])
        self.assertIn("nothing to forget", self.say('forget my birthday'))


class Correcting(MemoryTestCase):
    def test_correction_replaces_the_right_memory(self):
        for text in ['Actually my birthday is March 5, not March 3',
                     'correction: my birthday instead is March 5']:
            with self.subTest(text):
                memory.forget_all()
                for fact in FACTS:
                    memory.remember(fact)
                self.say(text)
                self.assertEqual(stored(), sorted(FACTS[1:] + ['my birthday is March 5']))

    def test_chat_is_not_a_correction(self):
        for text in ["Actually that's not what I meant", "actually I'm not sure",
                     'actually it is Tuesday not Monday', 'actually, is it March 5 not March 3?']:
            with self.subTest(text):
                self.assertIsNone(self.say(text))
                self.assert_unchanged()


class WholeAssistant(MemoryTestCase):
    """Through ask_halo, with only the language model replaced."""

    def ask(self, text):
        reply = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='ok'))])
        client = Mock()
        client.chat.completions.create.return_value = reply
        brain.reset_conversation()
        with patch.object(brain.ai_model, 'provider', lambda: 'local'), \
                patch.object(brain, 'local_client', client, create=True):
            brain.ask_halo(text)
        return client.chat.completions.create.call_args.kwargs['messages'][-1]['content']

    def test_question_reaches_the_model_with_the_memory(self):
        for text, fact in [('do you remember my birthday?', BIRTHDAY),
                           ('en amma peru nyabagam irukka?', AMMA)]:
            with self.subTest(text):
                self.assertIn(fact, self.ask(text))
                self.assert_unchanged()

    def test_no_problem_is_just_chat(self):
        self.assertIn('There is no problem', self.ask('There is no problem'))
        self.assert_unchanged()

    def test_task_about_remembering_becomes_a_task(self):
        with patch.object(brain, '_model_actions', False), \
                patch.object(brain, 'add_task', return_value='added') as add_task:
            self.assertEqual(brain.ask_halo('add a task to remember my passport'), 'added')
        add_task.assert_called_once()
        self.assert_unchanged()


if __name__ == '__main__':
    unittest.main()
