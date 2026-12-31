import ast
import json
import re
from datetime import datetime
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import reminders
import tasks

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 28, 14, 0)   # a Monday, 2 pm


class ParseTimes(unittest.TestCase):
    def check(self, text, due, description, now=NOW):
        got = reminders.parse_request(text, now)
        self.assertIsNotNone(got, text)
        self.assertIsNone(got['error'], text)
        self.assertEqual((got['due'], got['description']), (due, description), text)

    def test_understood(self):
        d = lambda day, h, m=0, month=12, year=2026: datetime(year, month, day, h, m)
        cases = [
            ('remind me to call mom at 5 pm', d(28, 17), 'Call mom'),
            ('Remind me to call Mom at 5 p.m.', d(28, 17), 'Call Mom'),
            ('remind me to call mom at 5.30pm.', d(28, 17, 30), 'Call mom'),
            ('remind me to call mom at 5 30 pm', d(28, 17, 30), 'Call mom'),
            ('remind me to call mom at five pm', d(28, 17), 'Call mom'),
            ('remind me at 5 pm to call mom', d(28, 17), 'Call mom'),
            ('at 5 pm remind me to call mom', d(28, 17), 'Call mom'),
            ('Hey Wolfex, can you please remind me to call mom at 17:30?', d(28, 17, 30), 'Call mom'),
            ('remind me to stretch in 20 minutes', d(28, 14, 20), 'Stretch'),
            ('remind me in twenty minutes to stretch please', d(28, 14, 20), 'Stretch'),
            ('in 20 mins, remind me to stretch', d(28, 14, 20), 'Stretch'),
            ('remind me to stretch after half an hour', d(28, 14, 30), 'Stretch'),
            ('remind me to stretch in an hour and a half', d(28, 15, 30), 'Stretch'),
            ('remind me to stretch in 1 hour and 15 minutes', d(28, 15, 15), 'Stretch'),
            ('remind me to stretch 2 hours from now', d(28, 16), 'Stretch'),
            ('remind me in 20 minutes', d(28, 14, 20), ''),
            ('set a reminder for 6 pm to water plants', d(28, 18), 'Water plants'),
            ('set a reminder to water plants at noon tomorrow', d(29, 12), 'Water plants'),
            ('remind me about the dentist tomorrow at 3pm', d(29, 15), 'The dentist'),
            ('remind me tomorrow to pay rent at 6 pm', d(29, 18), 'Pay rent'),
            ('remind me to pay rent tomorrow', d(29, 9), 'Pay rent'),
            ('remind me to pay rent tomorrow evening', d(29, 18), 'Pay rent'),
            ('remind me to pay rent tonight', d(28, 20), 'Pay rent'),
            ('remind me to pay rent tonight at 9', d(28, 21), 'Pay rent'),
            ('remind me to lock up at midnight', d(29, 0), 'Lock up'),
            ('remind me to pay rent on friday at 10 am', d(1, 10, month=1, year=2027), 'Pay rent'),
            ('remind me to pay rent on 5 January at 10 am', d(5, 10, month=1, year=2027), 'Pay rent'),
        ]
        for text, due, description in cases:
            with self.subTest(text):
                self.check(text, due, description)

    def test_time_already_past_today_moves_to_tomorrow(self):
        self.check('remind me to run at 7 am', datetime(2026, 12, 29, 7), 'Run')

    def test_hour_without_am_pm_uses_the_next_one(self):
        self.check('remind me to run at 5', datetime(2026, 12, 28, 17), 'Run')
        self.check('remind me to run at 5', datetime(2026, 12, 29, 5), 'Run', NOW.replace(hour=23))
        self.check('remind me to run tomorrow at 5', datetime(2026, 12, 29, 17), 'Run')

    def test_same_weekday_after_the_time_means_next_week(self):
        self.check('remind me to run on monday at 1 pm', datetime(2027, 1, 4, 13), 'Run')

    def test_times_inside_the_description_stay_there(self):
        self.check('remind me to email the 5 pm crew in 10 minutes',
                   datetime(2026, 12, 28, 14, 10), 'Email the 5 pm crew')
        self.check('remind me at 5 pm to catch the train at 6 pm',
                   datetime(2026, 12, 28, 17), 'Catch the train at 6 pm')
        self.check('remind me to buy 2 tickets', None, 'Buy 2 tickets')
        self.check('remind me to read chapter 5', None, 'Read chapter 5')

    def test_bad_times_are_reported_not_guessed(self):
        for text in ('remind me to run today at 9 am', 'remind me to run at 25:00',
                     'remind me to run on 31 February', 'remind me to run in 999999999999 days'):
            with self.subTest(text):
                self.assertTrue(reminders.parse_request(text, NOW)['error'])

    def test_not_reminder_requests(self):
        for text in ('remind me what my name is', "why didn't you remind me to call mom at 5 pm",
                     "don't remind me at 5 pm", 'what is a reminder', 'hello'):
            with self.subTest(text):
                self.assertIsNone(reminders.parse_request(text, NOW))


class Stored(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / 'tasks.json'
        p = patch.object(tasks, 'TASKS_FILE', str(self.file))
        p.start()
        self.addCleanup(p.stop)

    def test_alerts_once_at_the_due_time(self):
        tasks.add_task('Call mom', due_at=NOW)
        alert = Mock()
        reminders.check_once(alert, NOW.replace(hour=13, minute=59))
        alert.assert_not_called()
        for _ in range(3):   # everything is re-read from disk each time, as after a restart
            reminders.check_once(alert, NOW)
        alert.assert_called_once_with('Reminder: Call mom')

    def test_missed_while_closed_alerts_once_and_says_when(self):
        tasks.add_task('Call mom', due_at=NOW)
        tasks.add_task('Pay rent', due_at=NOW.replace(hour=15))
        alert = Mock()
        later = NOW.replace(day=29)
        reminders.check_once(alert, later)
        reminders.check_once(alert, later)
        alert.assert_called_once_with(
            'Missed reminder: Call mom (was due yesterday at 2:00 PM)\n'
            'Missed reminder: Pay rent (was due yesterday at 3:00 PM)')

    def test_finished_task_does_not_alert(self):
        tasks.add_task('Call mom', due_at=NOW)
        tasks.complete_task(1)
        self.assertEqual(reminders.check_once(Mock(), NOW), 0)

    def test_old_tasks_still_work(self):
        self.file.write_text(json.dumps([
            {'description': 'Old one', 'deadline': 'tomorrow', 'done': False, 'created': '2026-01-01 10:00'},
            {'description': 'Older', 'deadline': None, 'done': False, 'created': '2025-01-01 10:00'}]))
        self.assertEqual(reminders.check_once(Mock(), NOW), 0)
        self.assertEqual(tasks.list_pending_tasks(), 'Pending tasks:\n1. Old one (due tomorrow)\n2. Older')
        self.assertIn('Older', tasks.complete_task(2))

    def test_reply_confirms_time_and_saves(self):
        reply = reminders.handle_reminder_command('remind me to stretch in 20 minutes')
        self.assertRegex(reply, r"I'll remind you to\w+ at \d+:\d\d [AP]M: Stretch")
        self.assertTrue(json.loads(self.file.read_text())[0]['due_at'])

    def test_no_time_is_saved_and_says_so(self):
        self.assertIn("won't alert", reminders.handle_reminder_command('remind me to buy milk'))
        self.assertIn('Buy milk', reminders.handle_reminder_command('show my reminders'))

    def test_repeating_request_says_it_alerts_once(self):
        self.assertIn('only once', reminders.handle_reminder_command('remind me to run every day at 7 am'))

    def test_watcher_alerts_in_background_and_survives_errors(self):
        fired = threading.Event()
        tasks.add_task('Call mom', due_at=NOW.replace(year=2020))
        real = tasks.claim_due_tasks
        with patch.object(reminders, 'CHECK_EVERY_SECONDS', 0.01), \
                patch.object(tasks, 'claim_due_tasks', side_effect=[OSError('busy')] + [real(NOW)] + [[]] * 10000):
            stop = reminders.start_watcher(lambda text: fired.set())
            self.assertTrue(fired.wait(5))
            stop.set()

    def test_brain_treats_reminder_before_file_and_memory(self):
        tree = ast.parse((ROOT / 'brain.py').read_text(encoding='utf-8'))
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'ask_halo')
        wrong = Mock(side_effect=AssertionError('must not run'))
        ns = {'re': re, '_try_handle_device_command': lambda t: None, 'match_file_request': wrong,
              '_try_handle_memory_command': wrong, '_try_model_actions': wrong,
              'parse_request': reminders.parse_request, '_may_be_combined': wrong,
              'handle_reminder_command': reminders.handle_reminder_command}
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'brain.py', 'exec'), ns)
        self.assertIn("I'll remind you",
                      ns['ask_halo']('remind me to make a presentation about cats at 5 pm'))


if __name__ == '__main__':
    unittest.main()
