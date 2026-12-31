"""Only a phone you signed in gets through, and only while phone access is on.

Tailscale, voice, the AI model and PC actions are replaced with stand-ins.
"""
import base64
import http.client
import io
import json
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import home_wifi
import phone_access    # before the stand-ins below, so app.py uses this same copy
import phone_push
import phone_routes
import security_watch
import telegram_link

with patch.dict(sys.modules, {name: Mock() for name in (
        'listen', 'brain', 'speak', 'wake_word', 'memory', 'speaker_id')}):
    import app as wolfex
    import attachments

HOST = 'my-pc.tail1234.ts.net'
SITE = f'https://{HOST}'
ME = 'me@example.com'
VIA_TAILSCALE = {'X-Forwarded-For': '100.64.0.2', 'X-Forwarded-Host': HOST, 'X-Forwarded-Proto': 'https',
                 'Tailscale-User-Login': ME}
SOCKET = '/socket.io/?EIO=4&transport=polling'
PC = 'http://127.0.0.1:5000'
TARGET = {'/': {'Proxy': 'http://127.0.0.1:5000'}}
RUNNING = {'BackendState': 'Running', 'CertDomains': [HOST], 'CurrentTailnet': {'MagicDNSEnabled': True}, 'Self': {'DNSName': HOST + '.', 'UserID': 7},
           'User': {'7': {'LoginName': 'Me@Example.com'}}}


class PhoneCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.replace(phone_access, 'STATE_FILE', str(Path(folder.name) / 'phone_access.json'))
        self.replace(phone_access, '_state', None)
        self.replace(phone_access, '_code', None)
        self.replace(phone_access, '_wifi_hosts', set())
        self.replace(phone_access, '_last_try', {})
        self.replace(attachments, 'handle_message', Mock(return_value={'handled': False}))
        self.answered = threading.Event()
        self.replace(wolfex, 'answer_approval', Mock(return_value=None))
        self.press = self.replace(wolfex, 'answer_approval_button', Mock(side_effect=self.answer))
        self.ask = self.replace(wolfex, 'ask_halo', Mock(side_effect=self.answer))
        self.replace(wolfex, 'memory_count', Mock(return_value=0))
        self.replace(wolfex, 'get_last_created_file', Mock(return_value=None))
        self.replace(wolfex, 'take_links', Mock(return_value=[]))
        self.replace(wolfex, 'waiting_approval', Mock(return_value=None))
        self.speak = self.replace(wolfex, 'speak', Mock())
        self.pc = wolfex.app.test_client()
        self.phone = wolfex.app.test_client()

    def replace(self, target, name, value):
        patcher = patch.object(target, name, value)
        self.addCleanup(patcher.stop)
        patcher.start()
        return value

    def answer(self, *_):
        self.answered.set()
        return 'ok'

    def enable(self):
        phone_access._load().update(enabled=True, host=HOST, login=ME)

    def request(self, path, method='GET', client=None, headers=None, site=SITE, **kwargs):
        response = (client or self.phone).open(path, method=method, base_url=site,
                                               headers={**VIA_TAILSCALE, **(headers or {})}, **kwargs)
        self.addCleanup(response.close)
        return response

    def sign_in(self, client=None):
        response = self.request('/phone/sign-in', 'POST', client, json={'code': phone_access.new_code()},
                                headers={'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)'})
        self.assertEqual(response.status_code, 200)
        return response

    def open_chat(self, client=None):
        opened = self.request(SOCKET, client=client)
        self.assertEqual(opened.status_code, 200)
        path = SOCKET + '&sid=' + json.loads(opened.get_data(as_text=True)[1:])['sid']
        self.assertEqual(self.request(path, 'POST', client, data='40').status_code, 200)
        return path


class WhoGetsIn(PhoneCase):
    def test_off_by_default(self):
        self.assertFalse(phone_access.status()['enabled'])
        for path in ('/', '/phone/welcome', '/static/phone/phone.js', '/attachments', SOCKET):
            self.assertEqual(self.request(path).status_code, 403, path)
        with self.assertRaises(phone_access.PhoneAccessError):
            phone_access.new_code()

    def test_damaged_settings_file_means_off(self):
        Path(phone_access.STATE_FILE).write_text('{"enabled": true, "host"')
        self.assertEqual(self.request('/phone/welcome').status_code, 403)

    def test_without_a_sign_in_only_the_sign_in_page_opens(self):
        self.enable()
        home = self.request('/')
        self.assertEqual((home.status_code, home.headers['Location']), (302, '/phone/welcome'))
        for path in ('/phone/welcome', '/phone/app.webmanifest', '/sw.js', '/static/phone/icon-180.png'):
            self.assertEqual(self.request(path).status_code, 200, path)
        rules = [r for r in wolfex.app.url_map.iter_rules() if r.rule not in phone_access.SIGNED_OUT_PATHS]
        for rule in rules:
            path = rule.rule.split('<')[0] + ('x' if '<' in rule.rule else '')
            for method in rule.methods & {'GET', 'POST', 'DELETE'}:
                with self.subTest(path=path, method=method):
                    self.assertIn(self.request(path, method).status_code, (302, 403) if path == '/' else (403,))
        self.assertEqual(self.request(SOCKET).status_code, 403)

    def test_signed_in_phone_can_use_wolfex(self):
        self.enable()
        cookie = self.sign_in().headers['Set-Cookie']
        for part in ('__Host-', 'Secure', 'HttpOnly', 'Path=/', 'SameSite=Lax'):
            self.assertIn(part, cookie)
        page = self.request('/').get_data(as_text=True)
        self.assertIn('micBtn', page)
        self.assertNotIn('phonePanel', page)
        self.assertNotIn('connectorsBtn', page)
        self.assertIn('connectorsBtn', self.pc.get('/', base_url=PC).get_data(as_text=True))
        self.assertEqual(self.request('/attachments').status_code, 200)

    def test_signed_in_phone_is_refused_when_anything_else_is_wrong(self):
        self.enable()
        self.sign_in()
        self.assertEqual(self.request('/attachments').status_code, 200)
        wrong = {
            'someone else in the network': {'Tailscale-User-Login': 'friend@example.com'},
            'no Tailscale identity': {'Tailscale-User-Login': ''},
            'public internet': {'Tailscale-Funnel-Request': '?1'},
            'another website': {'Origin': 'https://evil.example'},
            "this PC's own address as origin": {'Origin': PC},
            'image or script on another website': {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'no-cors'},
        }
        for why, headers in wrong.items():
            for path in ('/attachments', SOCKET):
                with self.subTest(why=why, path=path):
                    self.assertEqual(self.request(path, headers=headers).status_code, 403)
        for site in ('https://evil.example', PC, 'http://localhost:5000'):
            with self.subTest(site=site):
                self.assertEqual(self.request('/attachments', site=site).status_code, 403)
        # The key is worth nothing without Tailscale in between.
        self.assertEqual(self.request('/attachments', environ_overrides={'REMOTE_ADDR': '192.168.1.50'}).status_code, 403)

    def test_pc_only_things_do_not_work_from_the_phone(self):
        self.enable()
        self.sign_in()
        self.replace(attachments, 'open_output', Mock())
        for path in ('/files/open', '/files/reveal', '/brain/choose', '/brain/forget-key', '/connectors/github/sign-in', '/connectors/github/sign-out',
                     '/connectors/github/switch', '/phone/admin/code', '/phone/admin/on',
                     '/phone/admin/off', '/phone/admin/remove'):
            self.assertEqual(self.request(path, 'POST', json={}).status_code, 403, path)
        for path in ('/phone/admin/status', '/connectors', '/brain'):
            self.assertEqual(self.request(path).status_code, 403, path)
        attachments.open_output.assert_not_called()

    def test_key_is_not_stored_and_expires_when_unused(self):
        self.enable()
        self.sign_in()
        key = self.phone.get_cookie(phone_access.COOKIE, domain=HOST).value
        self.assertNotIn(key, Path(phone_access.STATE_FILE).read_text())
        phone_access._load()['devices'][0]['last_seen'] -= 181 * 86400
        self.assertEqual(self.request('/attachments').status_code, 403)


class Codes(PhoneCase):
    def try_code(self, code):
        return self.request('/phone/sign-in', 'POST', wolfex.app.test_client(), json={'code': code}).status_code

    def test_code_works_once(self):
        self.enable()
        code = phone_access.new_code()
        self.assertEqual(self.try_code(f'{code[:4]} {code[4:]}'), 200)
        self.assertEqual(self.try_code(code), 403)

    def test_code_expires(self):
        self.enable()
        code = phone_access.new_code()
        phone_access._code['expires'] -= phone_access.CODE_SECONDS + 1
        self.assertEqual(self.try_code(code), 403)

    def test_five_wrong_tries_cancel_the_code(self):
        self.enable()
        code = phone_access.new_code()
        wrong = f'{(int(code) + 1) % 10 ** 8:08d}'
        for _ in range(phone_access.CODE_TRIES):
            self.assertEqual(self.try_code(wrong), 403)
        self.assertEqual(self.try_code(code), 403)

    def test_odd_input_is_refused(self):
        self.enable()
        phone_access.new_code()
        for body in ({}, [], 'text', {'code': None}):
            response = self.request('/phone/sign-in', 'POST', json=body)
            self.assertEqual(response.status_code, 403)

    def test_pc_cannot_be_signed_in_as_a_phone(self):
        self.enable()
        response = self.pc.post('/phone/sign-in', base_url=PC, json={'code': phone_access.new_code()})
        self.assertEqual(response.status_code, 404)


class Chat(PhoneCase):
    def setUp(self):
        super().setUp()
        self.enable()
        self.sign_in()

    def test_phone_chats_and_the_pc_stays_quiet(self):
        path = self.open_chat()
        self.request(path, 'POST', data='42["user_message",{"text":"hello"}]')
        self.assertTrue(self.answered.wait(5))
        self.ask.assert_called_with('hello')
        self.speak.assert_not_called()

    def test_phone_can_answer_an_approval(self):
        path = self.open_chat()
        self.request(path, 'POST', data='42["approval_answer",{"id":"abc","approved":true}]')
        self.assertTrue(self.answered.wait(5))
        self.press.assert_called_with('abc', True)

    def test_sign_out_and_turning_off_close_an_open_chat(self):
        def remove():
            self.pc.post('/phone/admin/remove', base_url=PC, json={'id': phone_access.status()['phones'][0]['id']})

        def off():
            with patch.object(phone_access, '_tailscale', return_value=(True, '')):
                self.pc.post('/phone/admin/off', base_url=PC, json={})

        for name, block in (('sign out', remove), ('turn off', off)):
            with self.subTest(name):
                self.enable()
                if not phone_access.status()['phones']:
                    self.sign_in()
                self.open_chat()
                sockets = dict(wolfex.phones._sockets)
                self.assertTrue(sockets)
                with patch.object(phone_routes, 'disconnect') as closed:
                    block()
                self.assertEqual({c.kwargs['sid'] for c in closed.call_args_list}, set(sockets))
                self.assertFalse(wolfex.phones._sockets)
                self.assertEqual(self.request(SOCKET).status_code, 403)

    def test_voice(self):
        heard = Mock(return_value='enna machi')
        with patch.object(wolfex, 'transcribe_audio', heard):
            sent = self.request('/phone/voice', 'POST', data=b'\x00\x40' * 1600)
        self.assertEqual(sent.get_json(), {'text': 'enna machi'})
        sound = heard.call_args.args[0]
        self.assertEqual((len(sound), float(sound[0])), (1600, 0.5))
        self.assertEqual(self.request('/phone/voice', 'POST', data=b'').status_code, 400)
        self.assertEqual(self.request('/phone/voice', 'POST', data=b'\0' * 2_000_000).status_code, 413)


class Notifications(PhoneCase):
    GOOD = {'endpoint': 'https://web.push.apple.com/abc', 'keys': {
        'p256dh': base64.urlsafe_b64encode(b'\x04' + b'\1' * 64).decode(), 'auth': base64.urlsafe_b64encode(b'\2' * 16).decode()}}

    def test_only_apples_servers_are_accepted(self):
        self.assertIsNotNone(phone_push.clean_subscription(self.GOOD))
        for endpoint in ('http://web.push.apple.com/a', 'https://evil.example/a', 'https://push.apple.com.evil.example/a',
                         'https://web.push.apple.com:8443/a', 'https://a@127.0.0.1/a', 5):
            self.assertIsNone(phone_push.clean_subscription({**self.GOOD, 'endpoint': endpoint}), endpoint)
        for bad in (None, [], {}, {'endpoint': self.GOOD['endpoint'], 'keys': {}}):
            self.assertIsNone(phone_push.clean_subscription(bad))

    def test_reminder_is_sent_to_the_phone(self):
        self.enable()
        self.sign_in()
        phone_access.set_push(phone_access.status()['phones'][0]['id'], self.GOOD)
        with patch.object(phone_push, 'available', return_value=True), patch.object(phone_push, '_send_all') as send, \
                patch.object(wolfex, 'show_notification'):
            wolfex.alert_reminder('Call mom')
            phone_access._load()['enabled'] = False
            wolfex.alert_reminder('Not while it is off')
        send.assert_called_once()
        self.assertEqual(send.call_args.args[1:], ('Wolfex reminder', 'Call mom'))


class TurningOn(PhoneCase):
    def tailscale(self, serve_before=None, serve_after=None, status=None, output='', prefs=None, answers=True, page='on'):
        self.commands = []

        def run(*args, **_):
            self.commands.append(args)
            if args[0] == 'status':
                return True, json.dumps(status or RUNNING)
            if args[0] == 'debug':
                return True, json.dumps(prefs or {'ShieldsUp': False})
            if args[:2] == ('serve', 'status'):
                changed = any('--bg' in c for c in self.commands)
                return True, json.dumps((serve_after if changed else serve_before) or {})
            return True, output
        self.replace(phone_access, '_tailscale', run)
        self.replace(phone_access, '_answers', Mock(return_value=answers))
        return self.pc.post('/phone/admin/' + page, base_url=PC, json={})

    @staticmethod
    def serving(handlers=TARGET, public=False):
        return {'Web': {f'{HOST}:443': {'Handlers': handlers}}, 'AllowFunnel': {f'{HOST}:443': public}}

    def test_turns_on(self):
        answer = self.tailscale(None, self.serving()).get_json()
        self.assertEqual((answer['enabled'], answer['address'], answer['note']), (True, SITE, ''))
        self.assertIn(('serve', '--bg', '--https=443', PC), self.commands)
        self.assertEqual(self.request('/phone/welcome').status_code, 200)

    def test_says_so_when_the_address_does_not_answer_yet(self):
        answer = self.tailscale(None, self.serving(), answers=False).get_json()
        self.assertTrue(answer['enabled'])
        self.assertIn('Check connection', answer['note'])

    def test_stays_off_and_says_what_to_do(self):
        on = self.serving()
        cases = {
            'sign in': dict(status={'BackendState': 'NeedsLogin', 'Self': None}),
            'choose Connect': dict(status={'BackendState': 'Stopped', 'Self': None}),
            'approve': dict(status={'BackendState': 'NeedsMachineAuth'}),
            'MagicDNS': dict(status={**RUNNING, 'CurrentTailnet': {'MagicDNSEnabled': False}}),
            'Enable HTTPS': dict(status={**RUNNING, 'CertDomains': None}, serve_after=on),
            'Allow incoming connections': dict(prefs={'ShieldsUp': True}),
            'sharing something else': dict(serve_before=self.serving({'/': {'Proxy': 'http://127.0.0.1:3000'}})),
            'Funnel': dict(serve_before=self.serving(public=True)),
            "couldn't set up": dict(serve_after=self.serving(public=True)),
            'Run as administrator': dict(output='Access denied: serve config denied'),
            'too old': dict(output='flag provided but not defined: -bg'),
        }
        for words, how in cases.items():
            with self.subTest(words):
                answer = self.tailscale(**how)
                self.assertEqual(answer.status_code, 409)
                self.assertIn(words, answer.get_json()['error'])
                self.assertFalse(phone_access.status()['enabled'])

    def test_passes_on_tailscales_https_link(self):
        link = 'https://login.tailscale.com/f/serve?node=abc'
        self.assertEqual(self.tailscale(output=f'Serve is not enabled.\n\n   {link}\n').get_json()['link'], link)

    def test_missing_tailscale_is_explained(self):
        with patch('shutil.which', return_value=None), patch('os.path.isfile', return_value=False):
            answer = self.pc.post('/phone/admin/on', base_url=PC, json={})
        self.assertIn("isn't installed", answer.get_json()['error'])

    def test_connection_check_names_the_first_problem(self):
        self.enable()

        def peers(**phone):
            return {**RUNNING, 'Peer': {'k': {'OS': 'iOS', 'UserID': 7, 'Online': True, **phone}}}
        cases = [
            ('isn\'t passing the address', dict()),
            ("didn't answer", dict(serve_before=self.serving(), answers=False)),
            ('No iPhone is signed in', dict(serve_before=self.serving())),
            ('No iPhone is signed in', dict(serve_before=self.serving(), status=peers(UserID=8))),
            ('turn the switch on', dict(serve_before=self.serving(), status=peers(Online=False))),
            ("hasn't reached Wolfex", dict(serve_before=self.serving(), status=peers())),
        ]
        for words, how in cases:
            with self.subTest(words):
                checks = self.tailscale(page='check', **how).get_json()['checks']
                self.assertEqual([c['ok'] for c in checks], [True] * (len(checks) - 1) + [False])
                self.assertIn(words, checks[-1]['text'])
        self.request('/', headers={'Tailscale-User-Login': 'other@example.com'})
        self.assertIn('outside your Tailscale account',
                      self.tailscale(page='check', serve_before=self.serving(), status=peers()).get_json()['checks'][-1]['text'])
        self.request('/phone/welcome')
        checks = self.tailscale(page='check', serve_before=self.serving(), status=peers()).get_json()['checks']
        self.assertTrue(all(c['ok'] for c in checks))


class HomeWifi(PhoneCase):
    """Real HTTPS on this computer, with a made-up router."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.router = 'aa'
        for name, value in (('FOLDER', folder.name), ('SERVER_FILE', str(Path(folder.name) / 'server.pem')),
                            ('PHONE_FILE', str(Path(folder.name) / 'wolfex.cer')), ('PORT', self.free_port()),
                            ('CERTIFICATE_PORT', self.free_port()), ('pc_name', lambda: 'my-pc.local'),
                            ('pc_address', lambda: '127.0.0.1'), ('router_id', lambda: self.router)):
            self.replace(home_wifi, name, value)
        self.wifi = wolfex.phones._wifi
        self.addCleanup(self.wifi.turn_off)
        self.site = f'https://my-pc.local:{home_wifi.PORT}'

    @staticmethod
    def free_port():
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            return s.getsockname()[1]

    def admin(self, page, **data):
        return self.pc.post('/phone/admin/' + page, base_url=PC, json={'way': 'wifi', **data}).get_json()

    def turn_on(self):
        with patch.object(self.wifi, 'start_watching'):
            answer = self.admin('on')
        self.assertTrue(answer['wifi']['running'], answer)

    def fetch(self, path, method='GET', body=None, headers=None, host=None):
        """A request over the network, trusting only the certificate that the iPhone installs."""
        trust = ssl.create_default_context(cadata=Path(home_wifi.PHONE_FILE).read_bytes())
        raw = socket.create_connection(('127.0.0.1', home_wifi.PORT), timeout=10)
        connection = http.client.HTTPConnection('127.0.0.1')
        connection.sock = trust.wrap_socket(raw, server_hostname='my-pc.local')
        self.addCleanup(connection.close)
        connection.request(method, path, body and json.dumps(body), {
            'Host': host or f'my-pc.local:{home_wifi.PORT}', 'Content-Type': 'application/json', **(headers or {})})
        response = connection.getresponse()
        return response.status, dict(response.getheaders()), response.read()

    def sign_in_over_wifi(self):
        status, headers, _ = self.fetch('/phone/sign-in', 'POST', {'code': self.admin('code')['code']})
        self.assertEqual(status, 200)
        return {'Cookie': headers['Set-Cookie'].split(';')[0]}

    def test_off_by_default(self):
        self.wifi.check()
        self.assertFalse(self.wifi.status()['running'])
        with self.assertRaises(OSError):
            socket.create_connection(('127.0.0.1', home_wifi.PORT), timeout=1)

    def test_other_devices_see_nothing_until_a_code_is_waiting(self):
        self.turn_on()
        for path in ('/phone/welcome', '/sw.js', '/static/phone/phone.js', '/static/script.js', '/attachments', SOCKET,
                     '/phone/admin/status', '/connectors'):
            self.assertEqual(self.fetch(path)[0], 403, path)
        self.assertEqual(self.fetch('/')[0], 302)
        code = self.admin('code')['code']
        self.assertEqual(self.fetch('/phone/welcome')[0], 200)
        self.assertEqual(self.fetch('/attachments')[0], 403)
        self.assertEqual(self.fetch('/phone/sign-in', 'POST', {'code': code})[0], 200)
        self.assertEqual(self.fetch('/phone/welcome')[0], 403)

    def test_signed_in_phone_and_what_it_still_cannot_do(self):
        self.turn_on()
        key = self.sign_in_over_wifi()
        self.assertIn(b'micBtn', self.fetch('/', headers=key)[2])
        self.assertEqual(self.fetch(SOCKET, headers={**key, 'Origin': self.site})[0], 200)
        for path in ('/phone/admin/status', '/connectors', '/brain'):
            self.assertEqual(self.fetch(path, headers=key)[0], 403, path)
        for why, how in {'website': dict(headers={**key, 'Origin': 'https://evil.example'}),
                         'rebinding': dict(headers=key, host='evil.example'),
                         'passed on': dict(headers={**key, 'X-Forwarded-For': '1.2.3.4'})}.items():
            with self.subTest(why):
                self.assertEqual(self.fetch('/attachments', **how)[0], 403)

    def test_files_work_from_the_phones_own_address(self):
        """A real phone is not at 127.0.0.1, unlike the other tests here."""
        self.turn_on()
        key = self.sign_in_over_wifi()

        def phone(path, method='GET', headers=key, **kwargs):
            response = wolfex.app.test_client(use_cookies=False).open(
                path, method=method, base_url=self.site, headers=headers,
                environ_overrides={'REMOTE_ADDR': '192.168.1.50', 'wolfex.home_wifi': True}, **kwargs)
            self.addCleanup(response.close)
            return response
        saved = self.replace(attachments, 'save_uploads', Mock(return_value={'added': [], 'skipped': []}))
        self.replace(attachments, 'resolve_media', Mock(return_value=str(ROOT / 'requirements.txt')))

        def upload(headers):
            return phone('/attachments/upload', 'POST', headers, data={'files': (io.BytesIO(b'hi'), 'a.jpg')}).status_code
        self.assertEqual(upload({}), 403)
        saved.assert_not_called()
        self.assertEqual(upload(key), 200)
        saved.assert_called_once_with([('a.jpg', b'hi')])
        for path in ('/attachments', '/media/outputs/a.txt'):
            self.assertEqual(phone(path).status_code, 200, path)
        for path in ('/files/open', '/files/reveal', '/connectors'):
            self.assertEqual(phone(path, 'POST', json={}).status_code, 403, path)

    def test_key_from_one_way_does_not_open_the_other(self):
        self.enable()
        self.turn_on()
        self.assertEqual(self.request('/attachments', headers=self.sign_in_over_wifi()).status_code, 403)
        self.sign_in()
        value = self.phone.get_cookie(phone_access.COOKIE, domain=HOST).value
        self.assertEqual(self.fetch('/attachments', headers={'Cookie': f'{phone_access.COOKIE}={value}'})[0], 403)

    def test_code_for_one_way_does_not_work_on_the_other(self):
        self.enable()
        self.turn_on()
        self.assertEqual(self.fetch('/phone/sign-in', 'POST', {'code': phone_access.new_code()})[0], 403)
        self.assertEqual(self.request('/phone/sign-in', 'POST', json={'code': self.admin('code')['code']}).status_code, 403)

    def test_turning_off_closes_it_and_keeps_tailscale_on(self):
        self.enable()
        self.turn_on()
        key = self.sign_in_over_wifi()
        self.admin('off')
        with self.assertRaises(OSError):
            self.fetch('/attachments', headers=key)
        self.assertTrue(phone_access.status()['enabled'])

    def test_closes_on_another_network_and_reopens_at_home(self):
        self.turn_on()
        key = self.sign_in_over_wifi()
        self.router = 'bb'
        self.wifi.check()
        self.assertIn('different network', self.wifi.status()['problem'])
        with self.assertRaises(OSError):
            self.fetch('/', headers=key)
        self.router = 'aa'
        self.wifi.check()
        self.assertEqual(self.fetch('/attachments', headers=key)[0], 200)
        self.router = None    # one missed answer is forgiven, two are not
        self.wifi.check()
        self.assertTrue(self.wifi.status()['running'])
        self.wifi.check()
        self.assertFalse(self.wifi.status()['running'])

    def test_silent_connection_does_not_block_others(self):
        self.turn_on()
        silent = [socket.create_connection(('127.0.0.1', home_wifi.PORT)) for _ in range(3)]
        self.assertEqual(self.fetch('/')[0], 302)
        for s in silent:
            s.close()

    def test_certificate_handout(self):
        self.turn_on()
        url = self.admin('certificate')['certificate_url']
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=5) as r:
            self.assertEqual(r.headers['Content-Type'], 'application/x-x509-ca-cert')
            data = r.read()
        self.assertEqual(data, Path(home_wifi.PHONE_FILE).read_bytes())
        self.assertNotIn(b'PRIVATE', data)
        self.assertTrue(self.wifi.status()['certificate_taken'])
        with self.assertRaises(urllib.error.HTTPError) as other:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url.rsplit('/', 2)[0] + '/server.pem', timeout=5)
        other.exception.close()

    def test_certificate_is_kept_until_it_stops_fitting(self):
        self.turn_on()
        first = Path(home_wifi.PHONE_FILE).read_bytes()
        self.admin('off')
        self.turn_on()
        self.assertEqual(Path(home_wifi.PHONE_FILE).read_bytes(), first)
        self.admin('certificate', fresh=True)
        self.assertNotEqual(Path(home_wifi.PHONE_FILE).read_bytes(), first)
        self.assertEqual(self.fetch('/')[0], 302)


if __name__ == '__main__':
    unittest.main()
