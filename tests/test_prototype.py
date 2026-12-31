import ast
import os
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch, Mock
import device_commands as router
import device_control as device

ROOT = Path(__file__).resolve().parents[1]

class Commands(unittest.TestCase):
    def setUp(self):
        router._shutdown_requested_at = None

    def test_discussion_does_not_mute(self):
        with patch.object(device, 'mute_volume') as action:
            self.assertIsNone(router.handle_device_command('explain how mute works'))
            action.assert_not_called()

    def test_embedded_open_does_not_execute(self):
        self.assertIsNone(router.handle_device_command('can you explain open notepad'))

    def test_shell_injection_rejected(self):
        with patch.object(device.subprocess, 'Popen') as action:
            self.assertIn('not configured', device.open_app('notepad & shutdown /s'))
            action.assert_not_called()

    def test_allowlisted_executable(self):
        with patch.object(device.shutil, 'which', return_value='C:/Windows/notepad.exe'), patch.object(device.subprocess, 'Popen') as action:
            device.open_app('notepad')
            action.assert_called_once_with(['C:/Windows/notepad.exe'], shell=False)

    def test_confirmation_requires_request(self):
        with patch.object(device, 'shutdown_pc') as action:
            self.assertIn('No recent', router.handle_device_command('yes shutdown confirmed'))
            action.assert_not_called()

    def test_confirmation_consumed(self):
        with patch.object(device, 'shutdown_pc', return_value='ok') as action:
            router.handle_device_command('shutdown my pc')
            router.handle_device_command('yes shutdown confirmed')
            action.assert_called_with(confirmed=True)
            self.assertIn('No recent', router.handle_device_command('yes shutdown confirmed'))
            self.assertEqual(action.call_count, 2)

    def test_confirmation_expires(self):
        with patch.object(router.time, 'monotonic', side_effect=[10, 71]), patch.object(device, 'shutdown_pc') as action:
            router.handle_device_command('shutdown my pc')
            self.assertIn('No recent', router.handle_device_command('yes shutdown confirmed'))
            self.assertEqual(action.call_count, 1)

    def test_intervening_message_invalidates_confirmation(self):
        with patch.object(device, 'shutdown_pc'):
            router.handle_device_command('shutdown my pc')
            router.handle_device_command('hello')
            self.assertIn('No recent', router.handle_device_command('yes shutdown confirmed'))

    def test_brain_cancel_reaches_device_before_memory(self):
        # Execute the actual dispatcher without loading ML/audio dependencies.
        tree = ast.parse((ROOT/'brain.py').read_text())
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'ask_halo')
        memory = Mock(side_effect=AssertionError('Memory handler must not run'))
        ns = {'_try_handle_device_command':router.handle_device_command,
              '_try_handle_memory_command':memory}
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'brain.py', 'exec'), ns)
        with patch.object(device, 'cancel_shutdown', return_value='cancelled') as action:
            self.assertEqual(ns['ask_halo']('cancel shutdown'), 'cancelled')
            action.assert_called_once()
        memory.assert_not_called()

    def test_unsafe_url_rejected(self):
        with patch.object(device.webbrowser, 'open') as action:
            for url in ['file:///etc/passwd', 'https://user:pass@example.com', 'https://example.com\n']:
                self.assertIn('valid HTTP', device.open_website(url))
            action.assert_not_called()

    def test_ollama_defaults(self):
        with patch.dict(os.environ, {}, clear=True):
            c = runpy.run_path(str(ROOT/'config.py'))
        self.assertEqual(c['LOCAL_LLM_BASE_URL'], 'http://127.0.0.1:11434/v1')
        self.assertEqual(c['LOCAL_LLM_MODEL'], 'llama3.2:3b')
        self.assertEqual(c['GOOGLE_API_KEY'], '')

    def test_lmstudio_switch(self):
        with patch.dict(os.environ, {'WOLFEX_LOCAL_PROVIDER':'lmstudio'}, clear=True):
            c = runpy.run_path(str(ROOT/'config.py'))
        self.assertEqual(c['LOCAL_LLM_BASE_URL'], 'http://127.0.0.1:1234/v1')

    def test_model_override(self):
        with patch.dict(os.environ, {'WOLFEX_LOCAL_MODEL':'custom-model'}, clear=True):
            c = runpy.run_path(str(ROOT/'config.py'))
        self.assertEqual(c['LOCAL_LLM_MODEL'], 'custom-model')

if __name__ == '__main__':
    unittest.main()
