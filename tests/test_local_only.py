"""Outside requests are refused and Wolfex's own page still works.

Voice, AI and desktop parts are replaced with stand-ins, so nothing here can touch the PC.
"""
import io
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

with patch.dict(sys.modules, {name: Mock() for name in (
        'listen', 'brain', 'speak', 'wake_word', 'memory', 'speaker_id')}):
    import app as wolfex
    import attachments

HOME = 'http://127.0.0.1:5000'
OUTSIDE = {
    'other device': dict(environ_overrides={'REMOTE_ADDR': '192.168.1.50'}),
    'other website': dict(headers={'Origin': 'https://evil.example', 'Sec-Fetch-Site': 'cross-site'}),
    'other website, older browser': dict(headers={'Origin': 'https://evil.example'}),
    'sandboxed page': dict(headers={'Origin': 'null'}),
    'other local port': dict(headers={'Origin': 'http://127.0.0.1:3000', 'Sec-Fetch-Site': 'same-site'}),
    'image or script tag': dict(headers={'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'no-cors'}),
    'DNS rebinding': dict(base_url='http://evil.example:5000', headers={'Origin': 'http://evil.example:5000'}),
    'lookalike address': dict(base_url='http://127.0.0.1.evil.example:5000'),
}
SOCKET = '/socket.io/?EIO=4&transport=polling'
ROUTES = [
    ('GET', '/'), ('GET', '/static/script.js'), ('GET', '/files/report.txt'),
    ('GET', '/attachments'), ('POST', '/attachments/upload'), ('POST', '/attachments/remove'),
    ('POST', '/attachments/clear'), ('GET', '/media/outputs/report.txt'),
    ('GET', '/brain'), ('POST', '/brain/choose'), ('POST', '/brain/forget-key'),
    ('GET', '/connectors'), ('POST', '/connectors/github/switch'),
    ('POST', '/connectors/github/sign-in'), ('POST', '/connectors/github/sign-out'),
    ('GET', '/telegram'), ('POST', '/telegram/connect'), ('POST', '/telegram/link'),
    ('POST', '/telegram/switch'), ('POST', '/telegram/forget'), ('POST', '/telegram/test'),
    ('POST', '/files/reveal'), ('POST', '/files/open'), ('GET', SOCKET),
    ('GET', '/socket.io/?EIO=4&transport=websocket'),
    ('GET', '/phone/welcome'), ('GET', '/phone/app.webmanifest'), ('GET', '/sw.js'),
    ('POST', '/phone/sign-in'), ('POST', '/phone/voice'), ('GET', '/phone/notifications'),
    ('GET', '/phone/admin/status'), ('POST', '/phone/admin/on'), ('POST', '/phone/admin/off'),
    ('POST', '/phone/admin/check'), ('POST', '/phone/admin/certificate'),
    ('POST', '/phone/admin/code'), ('POST', '/phone/admin/remove'),
]


class LocalOnlyTests(unittest.TestCase):
    def setUp(self):
        self.client = wolfex.app.test_client()
        self.asked = threading.Event()
        self.ask = self.replace(wolfex, 'ask_halo', side_effect=self.answer)
        self.replace(wolfex, 'answer_approval', return_value=None)
        self.press = self.replace(wolfex, 'answer_approval_button', return_value='ok')
        self.replace(wolfex, 'memory_count', return_value=0)
        self.replace(wolfex, 'get_last_created_file', return_value=None)
        self.replace(wolfex, 'take_links', return_value=[])
        self.replace(wolfex, 'speak')
        self.replace(attachments, 'handle_message', return_value={'handled': False})
        self.actions = [
            self.replace(attachments, 'save_uploads', return_value={'added': [], 'skipped': []}),
            self.replace(attachments, 'remove', return_value=True),
            self.replace(attachments, 'clear', return_value=0),
            self.replace(attachments, 'reveal_in_folder', return_value=True),
            self.replace(attachments, 'open_output', return_value=True),
        ]
        self.replace(attachments, 'resolve_media', return_value=str(ROOT / 'requirements.txt'))

    def replace(self, target, name, **kwargs):
        patcher = patch.object(target, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def answer(self, text):
        self.asked.set()
        return 'ok'

    def request(self, method, path, **kwargs):
        kwargs.setdefault('base_url', HOME)
        response = self.client.open(path, method=method, **kwargs)
        self.addCleanup(response.close)
        return response

    def open_chat(self, **kwargs):
        opened = self.request('GET', SOCKET, **kwargs)
        self.assertEqual(opened.status_code, 200)
        path = SOCKET + '&sid=' + json.loads(opened.get_data(as_text=True)[1:])['sid']
        self.assertEqual(self.request('POST', path, data='40', **kwargs).status_code, 200)
        return path

    def test_every_route_is_listed_here(self):
        rules = {r.rule.split('<')[0] for r in wolfex.app.url_map.iter_rules()}
        for rule in rules:
            self.assertTrue(any(p == rule or (rule != '/' and p.startswith(rule)) for _, p in ROUTES), rule)

    def test_outside_requests_refused_on_every_route(self):
        for who, how in OUTSIDE.items():
            for method, path in ROUTES:
                with self.subTest(who=who, path=path):
                    self.assertEqual(self.request(method, path, **how).status_code, 403)
        for action in self.actions:
            action.assert_not_called()

    def test_outside_cannot_send_commands_into_an_open_chat(self):
        path = self.open_chat()
        for who, how in OUTSIDE.items():
            with self.subTest(who=who):
                sent = self.request('POST', path, data='42["user_message",{"text":"shutdown my pc"}]', **how)
                self.assertEqual(sent.status_code, 403)
                sent = self.request('POST', path, data='42["approval_answer",{"id":"x","approved":true}]', **how)
                self.assertEqual(sent.status_code, 403)
        self.assertFalse(self.asked.wait(0.3))
        self.press.assert_not_called()

    def test_own_page_can_chat(self):
        for home in (HOME, 'http://localhost:5000'):
            with self.subTest(home=home):
                self.asked.clear()
                how = dict(base_url=home, headers={'Origin': home, 'Sec-Fetch-Site': 'same-origin'})
                path = self.open_chat(**how)
                self.request('POST', path, data='42["user_message",{"text":"hello"}]', **how)
                self.assertTrue(self.asked.wait(5))
                self.ask.assert_called_with('hello')

    def test_own_page_can_use_every_route(self):
        own = {'Origin': HOME, 'Sec-Fetch-Site': 'same-origin'}
        upload = self.request('POST', '/attachments/upload', headers=own,
                              data={'files': (io.BytesIO(b'hi'), 'a.txt')})
        self.assertEqual(upload.status_code, 200)
        for path, body in [('/attachments/remove', {'id': 1}), ('/attachments/clear', {}),
                           ('/files/reveal', {'name': 'a.txt'}), ('/files/open', {'name': 'a.txt'})]:
            with self.subTest(path=path):
                self.assertEqual(self.request('POST', path, headers=own, json=body).status_code, 200)
        for action in self.actions:
            action.assert_called_once()
        for path in ('/', '/static/script.js', '/attachments', '/media/outputs/a.txt?download=1'):
            with self.subTest(path=path):
                self.assertEqual(self.request('GET', path, headers={'Sec-Fetch-Site': 'same-origin'}).status_code, 200)

    def test_page_opens_from_address_bar_or_a_link(self):
        for site in ('none', 'cross-site'):
            headers = {'Sec-Fetch-Site': site, 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'document'}
            self.assertEqual(self.request('GET', '/', headers=headers).status_code, 200)

    def test_page_cannot_be_embedded_by_another_website(self):
        headers = {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'navigate', 'Sec-Fetch-Dest': 'iframe'}
        self.assertEqual(self.request('GET', '/', headers=headers).status_code, 403)

    def test_old_remote_uploads_setting_no_longer_opens_access(self):
        with patch.dict('os.environ', {'WOLFEX_ALLOW_REMOTE_UPLOADS': '1'}):
            response = self.request('GET', '/attachments', **OUTSIDE['other device'])
        self.assertEqual(response.status_code, 403)

    def test_browser_and_desktop_modes_listen_only_on_this_pc(self):
        for browser_tab in (True, False):
            with self.subTest(browser_tab=browser_tab), \
                    patch.object(wolfex.socketio, 'run') as run, \
                    patch.object(wolfex.socketio, 'start_background_task'), \
                    patch.object(wolfex.reminders, 'start_watcher'), \
                    patch.object(wolfex.security_watch, 'start'), \
                    patch.object(wolfex.telegram, 'start'), \
                    patch.object(wolfex.connectors, 'load'), \
                    patch.object(wolfex.threading, 'Thread'):
                wolfex.start_server(open_browser_tab=browser_tab)
                self.assertEqual(run.call_args.kwargs['host'], '127.0.0.1')
                self.assertEqual(run.call_args.kwargs['port'], 5000)


if __name__ == '__main__':
    unittest.main()
