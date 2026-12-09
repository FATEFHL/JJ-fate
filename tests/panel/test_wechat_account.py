"""Account lifecycle and HTTP authorization; no real WeChat mutations."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'config-panel'))
import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import server as panel
from wechat_account import AccountManager, AccountError


class AccountTests(unittest.TestCase):
    def test_lifecycle_and_qr(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = AccountManager(directory)
            state = {'authenticated': False, 'connection': 'disconnected'}
            operation = {'id': 'attempt-one', 'kind': 'login', 'state': 'starting',
                         'result': {'secret': 'must-not-return'}}
            calls = []
            qr_files = []

            def command(*args):
                calls.append(args)
                if args == ('accounts', 'status'):
                    return state | {'credential': 'must-not-return'}
                if args[:2] == ('auth', 'login'):
                    return operation
                if args[:2] == ('auth', 'operation'):
                    return operation
                if args[:2] == ('auth', 'qr'):
                    path = Path(args[-1]).with_name('qr-2.png');qr_files.append(path)
                    path.write_bytes(b'\x89PNG\r\n\x1a\nfixture')
                    return {'path': str(path)}
                if args[:2] == ('auth', 'logout'):
                    return {'id': 'logout-one'}
                return {}

            with patch.object(manager, 'command', command):
                manager.status()
                self.assertEqual(calls, [('accounts', 'status')])
                manager.action('login');manager.action('qr-login')
                self.assertEqual(sum(x[:2] == ('auth', 'login') for x in calls), 1)
                with self.assertRaises(AccountError): manager.action('logout')
                with self.assertRaises(AccountError): manager.qr()
                operation['state'] = 'awaiting_approval'
                operation['result'].update(qrAvailable=True, qrGeneration=2)
                self.assertTrue(manager.qr()['image'].startswith('data:image/png;base64,'))
                self.assertFalse(qr_files[0].exists())
                self.assertNotIn('must-not-return', json.dumps(manager.status()))
                manager.action('cancel')
                self.assertIn(('auth', 'cancel', 'attempt-one'), calls)
                operation['state'] = 'succeeded'
                state.update(authenticated=True, connection='online')
                with self.assertRaises(AccountError): manager.action('login')
                manager.action('logout')
                self.assertEqual(manager.attempt, 'logout-one')

    def test_command_failure_is_sanitized(self):
        manager = AccountManager('/tmp')
        with patch('wechat_account.subprocess.run', side_effect=OSError('secret-token')):
            with self.assertRaises(AccountError) as caught: manager.status()
            self.assertNotIn('secret-token', str(caught.exception))

    def test_http_requires_session_origin_and_csrf(self):
        http = ThreadingHTTPServer(('127.0.0.1', 0), panel.Handler)
        thread = threading.Thread(target=http.serve_forever, daemon=True);thread.start()
        panel.SESSIONS['account-test'] = {'csrf': 'test-csrf', 'expires': time.time()+60}
        auth = {'Cookie': 'jj_session=account-test'}
        def request(method, path, headers=None, body=None):
            conn = HTTPConnection('127.0.0.1', http.server_port)
            base = {'Host': '127.0.0.1:6180', 'Origin': 'http://127.0.0.1:6180',
                    'Content-Type': 'application/json'}
            conn.request(method, path, json.dumps(body) if body is not None else None,
                         headers=base | (headers or {}))
            response = conn.getresponse();code = response.status;data = response.read();conn.close()
            return code, data
        try:
            with patch.object(panel.WECHAT, 'action', return_value={'ok': True}) as action, \
                 patch.object(panel.WECHAT, 'status', return_value={'authenticated': True}), \
                 patch.object(panel.WECHAT, 'qr', return_value={'image': 'fixture'}):
                for route in ('status', 'qr'):
                    self.assertEqual(request('GET', '/api/wechat/'+route)[0], 401)
                    self.assertEqual(request('GET', '/api/wechat/'+route, auth)[0], 200)
                path = '/api/wechat/action'
                self.assertEqual(request('POST', path, body={'action': 'login'})[0], 401)
                self.assertEqual(request('POST', path, auth, {'action': 'login'})[0], 403)
                valid = auth | {'X-CSRF-Token': 'test-csrf'}
                self.assertEqual(request('POST', path, valid | {'Origin': 'http://evil.invalid'}, {'action': 'login'})[0], 403)
                self.assertEqual(request('POST', path, valid, {'action': 'shell'})[0], 400)
                action.assert_not_called()
                self.assertEqual(request('POST', path, valid, {'action': 'login'})[0], 200)
                action.assert_called_once_with('login')
                with patch.object(panel.WECHAT, 'status', side_effect=AccountError('private')):
                    code, raw = request('GET', '/api/wechat/status', auth)
                    self.assertEqual(code, 503);self.assertNotIn(b'private', raw)
        finally:
            http.shutdown();http.server_close();panel.SESSIONS.pop('account-test', None)


if __name__ == '__main__':
    unittest.main()
