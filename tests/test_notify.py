import base64
import sys
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

import notify


class Notify(unittest.TestCase):
    def show(self, **run):
        winreg = types.SimpleNamespace(CreateKey=MagicMock(), SetValueEx=Mock(), HKEY_CURRENT_USER=1, REG_EXPAND_SZ=2)
        with patch.dict(sys.modules, winreg=winreg), patch.object(notify.subprocess, 'run', **run) as call:
            return notify._show('Wolfex reminder', "Call \"mom\" & <b>'; Stop-Computer; $(calc)"), call

    def test_reminder_text_never_becomes_part_of_the_command(self):
        ok, call = self.show(return_value=Mock(returncode=0))
        self.assertTrue(ok)
        command = call.call_args.args[0]
        self.assertNotIn('Stop-Computer', base64.b64decode(command[-1]).decode('utf-16-le'))
        self.assertIn('Stop-Computer', call.call_args.kwargs['env']['WOLFEX_TOAST_TEXT'])

    def test_failure_is_reported_but_does_not_raise(self):
        self.assertFalse(self.show(return_value=Mock(returncode=1, stderr='blocked'))[0])
        self.assertFalse(self.show(side_effect=FileNotFoundError('powershell.exe'))[0])

    def test_does_nothing_off_windows(self):
        with patch.object(notify.sys, 'platform', 'linux'), patch.object(notify.threading, 'Thread') as thread:
            notify.show_notification('a', 'b')
            thread.assert_not_called()


if __name__ == '__main__':
    unittest.main()
