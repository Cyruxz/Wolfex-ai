"""Connectors used from the iPhone: the real chat server, phone guard, brain and connectors together.

GitHub, Tailscale, the AI model, voice and PC actions are stand-ins.
"""
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_combined
import test_connectors
import test_phone_access
from test_actions import FakeClient, text_reply, tool_reply

import action_agent as agent
import actions
import booking_search
import connectors
import connectors_routes

wolfex = test_phone_access.wolfex
PC = test_phone_access.PC


class PhoneConnectors(test_combined.RealBrain, test_connectors.ConnectorCase, test_phone_access.PhoneCase):
    def setUp(self):
        super().setUp()
        test_phone_access.PhoneCase.setUp(self)
        for name in ('ask_halo', 'answer_approval', 'answer_approval_button', 'take_links'):
            self.replace(wolfex, name, getattr(self.brain, name))
        self.replace(wolfex, 'waiting_approval', agent.waiting_approval)
        self.replace(wolfex, 'asked_from_phone', actions.asked_from_phone)
        self.shown = []
        self.replace(wolfex, 'to_chat', lambda event, data, **_: self.shown.append((event, data)))
        self.replace(wolfex.phones, 'answer_ready', Mock())
        self.browser = actions.device_control.webbrowser.open
        booking_search._options.clear()
        connectors.set_on('search', True)
        self.sign_in()
        self.addCleanup(actions.asked_from_phone.set, False)

    def ask_app(self, text, *replies, phone=True):
        self.shown.clear()
        self.brain.local_client = self.client = FakeClient(*replies)
        wolfex.process_and_reply(text, phone_sid='phone' if phone else None)
        return next(data['text'] for event, data in self.shown if event == 'wolfex_reply')

    def links(self):
        return [data['url'] for event, data in self.shown if event == 'link_card']

    def test_booking_opens_on_the_device_that_asked(self):
        for line, asks in (('book movie tickets in chennai', 'Which movie'), ('leo', 'Which theatre'), ('any', 'Which day'),
                           ('tomorrow evening', 'How many')):
            self.assertIn(asks, self.ask_app(line))
        reply = self.ask_app('2 back row')
        self.assertIn('Tap OPEN', reply)
        self.assertGreater(len(self.links()), 1)
        self.browser.assert_not_called()
        self.assertIn('Tap OPEN', self.ask_app('open the second one'))
        self.assertEqual(len(self.links()), 1)
        self.browser.assert_not_called()

        for line in ('book movie tickets in chennai', 'leo', 'any', 'tomorrow evening'):
            self.ask_app(line, phone=False)
        self.assertIn('on this PC', self.ask_app('2 back row', phone=False))
        self.browser.assert_called_once()

    def test_guided_booking_over_telegram(self):
        for line in ('book a movie ticket', 'Jailer 2', 'chennai, PVR Central', 'naalaiku evening', 'rendu peru'):
            asker = Mock()
            wolfex.process_and_reply(line, telegram_asker=asker)
            self.assertIn('?', asker.answer.call_args.args[0])
        wolfex.process_and_reply('back row', telegram_asker=asker)
        reply, _, links, _ = asker.answer.call_args.args
        self.assertIn('Jailer 2', reply)
        self.assertEqual(len(links), 3)
        self.browser.assert_not_called()

    def test_open_the_second_one_works_without_model_actions(self):
        self.brain._model_actions = False
        self.ask_app('find earbuds under 2000 on amazon', phone=False)
        self.assertIn('Opening', self.ask_app('open the second one', phone=False))
        self.browser.assert_called_once()

    def test_github_change_from_the_phone_waits_for_approval(self):
        self.answers[('POST', '/repos/demo-user/shop-app/issues')] = {**test_connectors.ISSUE, 'number': 13, 'title': 'Slow'}
        reply = self.ask_app('create an issue Slow in shop-app', tool_reply(
            ('github_create_issue', {'repo': 'shop-app', 'title': 'Slow'})))
        self.assertIn('I need your OK', reply)
        self.assertEqual(self.changes(), [])
        waiting = agent.waiting_approval()['id']
        self.brain.local_client = FakeClient(text_reply(''))
        wolfex.process_and_reply('', lambda: self.brain.answer_approval_button(waiting, True), phone_sid='phone')
        self.assertEqual(len(self.changes()), 1)
        self.assertEqual(len(self.links()), 1)

    def test_other_message_from_the_phone_cancels(self):
        self.ask_app('create an issue Slow in shop-app', tool_reply(
            ('github_create_issue', {'repo': 'shop-app', 'title': 'Slow'})))
        self.ask_app('remind me to call mom tomorrow at 5 pm')
        self.ask_app('yes', tool_reply(('just_reply', {})), text_reply('Yes what?'))
        self.assertEqual(self.changes(), [])

    def test_reminder_about_booking_is_a_reminder(self):
        self.assertIn("I'll remind you", self.ask_app('remind me to book movie tickets tomorrow at 5 pm'))
        self.assertEqual(self.links(), [])

    def test_text_from_github_cannot_start_actions_on_the_phone_either(self):
        self.ask_app('read issue 12 in shop-app', tool_reply(('github_read', {'repo': 'shop-app', 'number': 12})),
                     tool_reply(('open_website', {'address': 'evil.example'})))
        self.browser.assert_not_called()
        self.assertIsNotNone(agent.waiting_approval())

    def test_token_never_reaches_the_phone(self):
        self.ask_app('show my github repos')
        self.assertNotIn(test_connectors.TOKEN, json.dumps(self.shown))

    def test_second_check_refuses_forwarded_requests_by_itself(self):
        """Even if phone_access.py let one through."""
        app = test_connectors.Flask('x')
        connectors_routes.register_connector_routes(app)
        client = app.test_client()
        self.assertEqual(client.get('/connectors').status_code, 200)
        via = test_phone_access.VIA_TAILSCALE
        self.assertEqual(client.get('/connectors', headers=via).status_code, 403)
        for what in ('switch', 'sign-in', 'sign-out'):
            self.assertEqual(client.post(f'/connectors/github/{what}', headers=via, json={}).status_code, 403)
        self.assertTrue(connectors.is_on('github'))


if __name__ == '__main__':
    unittest.main()
