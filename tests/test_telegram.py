"""Telegram and the security alerts. A small web server on this computer stands in for Telegram:
nothing here reaches the internet, a real token or Windows Defender."""
import io
import json
import re
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_phone_access
from test_phone_access import PC, PhoneCase, attachments


import security_watch
import telegram_link
from actions import ActionError

wolfex = test_phone_access.wolfex
TOKEN = '123456789:' + 'SECRET-' * 5
ME, OTHER = 42, 666


class FakeTelegram(BaseHTTPRequestHandler):
    def reply(self, result, status=200, **extra):
        body = json.dumps({'ok': status == 200, 'result': result, 'error_code': status, **extra}).encode()
        self.raw(body, status)

    def raw(self, body, status=200):
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.raw(self.server.files[self.path.split(TOKEN + '/')[1]])

    def do_POST(self):
        s = self.server
        body = self.rfile.read(int(self.headers['Content-Length']))
        token, method = re.match(r'/bot([^/]+)/(\w+)', self.path).groups()
        if token != TOKEN:
            return self.reply(None, 401, description='Unauthorized')
        data = json.loads(body) if self.headers['Content-Type'] == 'application/json' else {'raw': body}
        if method in s.errors and s.errors[method]:
            status, extra = s.errors[method].pop(0)
            return self.reply(None, status, **extra)
        if method == 'getUpdates':
            with s.lock:
                s.updates = [u for u in s.updates if u['update_id'] >= data.get('offset', 0)]
                found = list(s.updates)
            if not found:
                time.sleep(0.03)
            return self.reply(found)
        if method not in ('sendChatAction',):
            s.sent.append((method, data))
        return self.reply({'getMe': {'id': 1, 'username': 'my_wolfex_bot'}, 'getWebhookInfo': {'url': s.webhook},
                           'getFile': {'file_path': 'documents/file_1.txt'}}.get(method, True))

    def log_message(self, *_):
        pass


class TelegramCase(PhoneCase):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), FakeTelegram)
        self.server.lock, self.server.updates, self.server.sent = threading.Lock(), [], []
        self.server.errors, self.server.files, self.server.webhook = {}, {}, ''
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.replace(telegram_link, 'API', f'http://127.0.0.1:{self.server.server_port}')
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.replace(telegram_link, 'SETTINGS_FILE', str(self.folder / 'telegram.json'))
        self.replace(security_watch, 'LOG_FILE', str(self.folder / 'log.txt'))
        self.replace(security_watch, 'STATE_FILE', str(self.folder / 'seen.json'))
        self.alerts = []
        self.replace(security_watch, '_deliver', self.alerts.append)
        self.replace(security_watch, '_last_sent', {})
        self.replace(security_watch, '_recent', {})
        self.replace(attachments, 'UPLOAD_DIR', str(self.folder / 'up'))
        self.replace(attachments, 'OUTPUT_DIR', str(self.folder / 'out'))
        self.addCleanup(attachments.clear)
        self.vault = {}
        self.replace(telegram_link.vault, 'save', self.vault.__setitem__)
        self.replace(telegram_link.vault, 'load', self.vault.get)
        self.replace(telegram_link.vault, 'delete', lambda name: self.vault.pop(name, None))
        self.link = wolfex.telegram
        self.addCleanup(setattr, self.link, '_run', None)
        self.number = 100

    def post(self, path, **data):
        return self.pc.post('/telegram' + path, json=data, base_url=PC)

    def arrive(self, sender=ME, press=None, chat=None, age=0, **message):
        self.number += 1
        who = {'id': sender, 'first_name': 'Cy', 'is_bot': False}
        body = {'message_id': self.number, 'date': int(time.time() - age), 'from': who,
                'chat': chat or {'id': sender, 'type': 'private'}, **message}
        update = {'callback_query': {'id': 'q', 'from': who, 'data': press, 'message': body}} if press else {'message': body}
        with self.server.lock:
            self.server.updates.append({'update_id': self.number, **update})

    def wait(self, check, seconds=5):
        end = time.time() + seconds
        while time.time() < end:
            if check():
                return True
            time.sleep(0.01)
        self.fail('nothing happened: ' + str(self.server.sent))

    def texts(self):
        return [d['text'] for m, d in self.server.sent if m == 'sendMessage']

    def heard(self, part):
        self.wait(lambda: any(part in t for t in self.texts()))

    def connect(self):
        state = self.post('/connect', token=TOKEN).get_json()
        self.arrive(text='/start ' + state['link'].split('start=')[1])
        self.heard("You're linked")
        self.server.sent.clear()


class WhoMayUseIt(TelegramCase):
    def test_only_the_linked_account_is_answered(self):
        self.connect()
        self.arrive(OTHER, text='shut down my pc')
        self.arrive(OTHER, press='yes:abc')
        self.arrive(chat={'id': -5, 'type': 'group'}, text='in a group')
        self.arrive(text='hello')
        self.heard('ok')
        self.assertEqual([c.args[0] for c in self.ask.call_args_list], ['hello'])
        self.press.assert_not_called()
        self.assertEqual({d['chat_id'] for m, d in self.server.sent if 'chat_id' in d}, {ME})
        self.assertEqual(len(self.alerts), 1)    # one alert, however often they write
        self.assertIn('someone else', self.alerts[0])

    def test_link_works_once_and_only_with_the_right_code(self):
        state = self.post('/connect', token=TOKEN).get_json()
        self.assertTrue(state['qr'].startswith('data:image/svg'))
        code = state['link'].split('start=')[1]
        self.arrive(OTHER, text='/start wrong')
        self.arrive(OTHER, text='hello')
        self.arrive(text='/start ' + code)
        self.heard("You're linked")
        self.arrive(OTHER, text='/start ' + code)
        self.arrive(text='hi')
        self.heard('ok')
        self.assertEqual(telegram_link._read()['owner']['id'], ME)
        self.assertEqual(self.ask.call_count, 1)

    def test_an_expired_link_does_nothing(self):
        self.post('/connect', token=TOKEN)
        code, self.link._pair['expires'] = self.link._pair['code'], time.monotonic() - 1
        self.arrive(text='/start ' + code)
        self.arrive(text='hi')
        self.wait(lambda: not self.server.updates or self.server.updates[0]['update_id'] == self.number)
        time.sleep(0.2)
        self.assertEqual(self.texts(), [])
        self.assertIsNone(telegram_link._read()['owner'])

    def test_old_and_forwarded_messages_are_not_acted_on(self):
        self.connect()
        self.arrive(text='lock my pc', age=3600)
        self.arrive(text='shut down', age=3600)
        self.heard('You sent 2 messages while your PC')
        self.arrive(text='open evil.com', forward_origin={'type': 'user'})
        self.heard("don't act on forwarded")
        self.ask.assert_not_called()

    def test_the_token_never_shows(self):
        out = io.StringIO()
        with redirect_stdout(out):
            pages = [self.post('/connect', token=TOKEN).get_data(as_text=True),
                     self.pc.get('/telegram', base_url=PC).get_data(as_text=True)]
            with patch.object(telegram_link, 'API', 'http://127.0.0.1:1'):
                with self.assertRaises(ActionError) as failed:
                    telegram_link._call(TOKEN, 'getMe')
                with self.assertRaises(ActionError) as failed_file:
                    with patch.object(telegram_link, '_call', return_value={'file_path': 'a/b'}):
                        telegram_link._download(TOKEN, 'x')
        for text in (*pages, out.getvalue(), str(failed.exception), str(failed_file.exception),
                     (self.folder / 'telegram.json').read_text()):
            self.assertNotIn('SECRET', text)
        self.assertEqual(self.vault, {'telegram': TOKEN})

    def test_a_signed_in_phone_cannot_open_the_panel(self):
        self.enable()
        self.sign_in()
        for path in ('', '/connect', '/link', '/switch', '/forget', '/test'):
            for method in ('GET', 'POST'):
                self.assertEqual(self.request('/telegram' + path, method).status_code, 403)

    def test_bad_tokens_and_used_bots_are_refused(self):
        self.assertEqual(self.post('/connect', token='hello').status_code, 400)
        self.assertEqual(self.post('/connect', token='987654321:' + 'x' * 35).status_code, 400)
        self.server.webhook = 'https://example.com'
        self.assertIn('another service', self.post('/connect', token=TOKEN).get_json()['error'])
        self.assertEqual(self.vault, {})

    def test_off_and_remove(self):
        self.connect()
        self.assertFalse(self.post('/switch', on=False).get_json()['on'])
        time.sleep(0.1)
        self.arrive(text='hello')
        time.sleep(0.2)
        self.ask.assert_not_called()
        self.assertFalse(self.link.notify('x'))
        self.post('/switch', on=True)
        self.heard('ok')    # still linked, and the message was recent
        self.assertEqual(self.post('/forget').get_json()['bot'], '')
        self.assertEqual(self.vault, {})


class Chatting(TelegramCase):
    def test_approval_buttons(self):
        self.connect()
        wolfex.waiting_approval.return_value = {'id': 'abc', 'steps': [], 'seconds': 100}
        self.arrive(text='shut down my pc')
        self.heard('ok')
        rows = self.server.sent[-1][1]['reply_markup']['inline_keyboard']
        self.assertEqual([b['callback_data'] for b in rows[0]], ['yes:abc', 'no:abc'])
        wolfex.waiting_approval.return_value = None
        self.arrive(press='no:abc')
        self.wait(lambda: self.press.called)
        self.press.assert_called_once_with('abc', False)
        self.wait(lambda: 'editMessageReplyMarkup' in [m for m, _ in self.server.sent])
        self.speak.assert_not_called()    # the PC stays silent

    def test_links_and_files_reach_the_phone(self):
        self.connect()
        out = self.folder / 'out'
        out.mkdir()
        (out / 'plan.txt').write_text('my plan')
        wolfex.get_last_created_file.side_effect = [str(out / 'plan.txt'), None]
        wolfex.take_links.return_value = [{'title': 'Show', 'url': 'https://a.example/', 'note': '', 'site': 'a.example'}]
        self.arrive(text='make a plan')
        self.wait(lambda: 'sendDocument' in [m for m, _ in self.server.sent])
        self.assertIn(b'my plan', self.server.sent[-1][1]['raw'])
        message = next(d for m, d in self.server.sent if m == 'sendMessage')
        self.assertEqual(message['reply_markup']['inline_keyboard'][0][0]['url'], 'https://a.example/')

    def test_file_with_a_question(self):
        self.connect()
        self.server.files['documents/file_1.txt'] = b'hello file'
        self.arrive(document={'file_id': 'f', 'file_name': '../../notes.txt', 'file_size': 10}, caption='summarise')
        self.heard('ok')
        self.assertEqual(self.ask.call_args.args, ('summarise',))
        self.assertEqual(attachments.list_active()[0]['name'], 'notes.txt')
        self.arrive(text='/clear')
        self.heard('Removed 1 file.')

    def test_voice_message(self):
        import subprocess
        try:
            sound = subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=duration=1',
                                    '-c:a', 'libopus', '-f', 'ogg', 'pipe:1'], capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest('needs ffmpeg')
        self.connect()
        self.server.files['documents/file_1.txt'] = sound
        with patch.dict(self.link._hooks, transcribe=lambda samples: f'{len(samples) // 1000} thousand samples'):
            self.arrive(voice={'file_id': 'v', 'duration': 1})
            self.heard('ok')
        self.assertIn('I heard: 16 thousand samples', self.texts())

    def test_an_error_in_the_brain_is_not_silent(self):
        self.connect()
        self.ask.side_effect = RuntimeError('private detail')
        self.arrive(text='hello')
        self.heard('Something went wrong')
        self.assertNotIn('private detail', str(self.texts()))

    def test_recovers_after_errors(self):
        self.connect()
        self.replace(self.link, '_pause', lambda *_: time.sleep(0.02))
        self.server.errors['getUpdates'] = [(502, {}), (409, {}), (429, {'parameters': {'retry_after': 1}})]
        self.wait(lambda: not self.server.errors['getUpdates'])
        self.arrive(text='hello')
        self.heard('ok')
        self.assertEqual(self.link.status()['problem'], '')
        self.server.errors['getUpdates'] = [(401, {})]
        self.wait(lambda: 'token' in self.link.status()['problem'])

    def test_long_replies_are_split(self):
        for text in ('word ' * 3000, 'x' * 9001, '😀' * 5000, 'line\n' * 2000):
            pieces = telegram_link.split_text(text)
            self.assertTrue(all(0 < len(p.encode('utf-16-le')) // 2 <= 4000 for p in pieces))
            self.assertEqual(re.sub(r'\s', '', ''.join(pieces)), re.sub(r'\s', '', text))


class Alerts(TelegramCase):
    def test_reminder_reaches_telegram_and_survives_a_dropped_connection(self):
        self.connect()
        self.replace(telegram_link, 'NOTIFY_RETRIES', (0, 0.05))
        self.replace(wolfex, 'show_notification', Mock())
        self.server.errors['sendMessage'] = [(502, {})]
        wolfex.alert_reminder('Reminder: Call mom')
        self.heard('⏰ Reminder: Call mom')

    def test_security_alert_goes_everywhere_once(self):
        self.connect()
        self.replace(wolfex, 'show_notification', Mock())
        push = self.replace(wolfex.phones, 'notify', Mock())
        self.replace(security_watch, '_deliver', wolfex.alert_security)
        for _ in range(3):
            security_watch.report('x', 'Serious', 'something happened.', 'check it.')
        self.heard('Serious: something happened.')
        time.sleep(0.1)
        self.assertEqual(len(self.texts()), 1)
        push.assert_called_once()
        wolfex.show_notification.assert_called_once()
        self.assertEqual((self.folder / 'log.txt').read_text().count('something happened'), 1)

    def test_wolfex_reports_phones_codes_and_blocked_requests(self):
        self.enable()
        self.sign_in()
        self.assertIn('new iPhone signed in', self.alerts[0])
        for _ in range(5):
            self.request('/phone/sign-in', 'POST', json={'code': '1'})
        self.assertEqual(len(self.alerts), 2)
        self.assertIn('wrong Wolfex sign-in codes', self.alerts[1])
        for _ in range(5):
            self.pc.get('/', base_url=PC, headers={'Origin': 'https://evil.example'})
        self.assertEqual(len(self.alerts), 3)

    def defender(self, **now):
        with patch.object(security_watch, '_ask_defender', return_value={'mode': 'Normal', 'on': True, 'threats': [], **now}):
            security_watch.check_defender()

    def test_defender(self):
        old, new = {'id': 'a', 'name': 'Old', 'handled': True}, {'id': 'b', 'name': 'Trojan:Test', 'handled': False}
        self.defender(threats=[old])
        self.assertEqual(self.alerts, [])    # from before the first check
        self.defender(threats=[new, old])
        self.defender(threats=[new, old])
        self.assertEqual(len(self.alerts), 1)
        self.assertIn('Trojan:Test and may not have removed it', self.alerts[0])
        self.defender(on=False)
        self.defender(on=False)
        self.assertEqual(len(self.alerts), 2)
        self.assertIn('turned off', self.alerts[1])

    def test_another_antivirus_is_not_an_alarm(self):
        self.defender(on=False, mode='Passive Mode')
        self.assertEqual(self.alerts, [])


if __name__ == '__main__':
    unittest.main()
