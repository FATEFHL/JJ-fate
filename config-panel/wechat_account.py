"""Restricted account controls for the existing validation account."""
import base64
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time


class AccountError(Exception):
    pass


class AccountManager:
    TERMINAL = {'succeeded', 'failed', 'cancelled', 'canceled', 'expired'}

    def __init__(self, root):
        self.root = Path(root)
        self.lock = threading.RLock()
        self.attempt = None

    def command(self, *args):
        try:
            result = subprocess.run([
                str(self.root/'wx-native'), '--server', 'http://127.0.0.1:6174',
                '--token-file', str(self.root/'.native-api-token'),
                '--account', 'validation', '--json', *args,
            ], cwd=self.root, capture_output=True, text=True, timeout=15)
            if result.returncode:
                raise AccountError('微信服务暂时无法完成操作，请刷新状态后重试。')
            return json.loads(result.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
            raise AccountError('微信服务暂时不可用，请稍后刷新状态。') from exc

    def operation(self):
        if not self.attempt:
            return None
        op = self.command('auth', 'operation', self.attempt)
        result = op.get('result') or {}
        return {'id': op['id'], 'state': op['state'], 'kind': op.get('kind', 'login'),
                'qrAvailable': bool(result.get('qrAvailable')),
                'qrGeneration': result.get('qrGeneration', 0),
                'phoneNetworkCheck': result.get('lanChallenge') == 'waiting_for_phone'}

    def status(self):
        with self.lock:
            data = self.command('accounts', 'status')
            # Never forward credentials, local receipt paths or arbitrary daemon results.
            safe = {k: data.get(k) for k in (
                'alias', 'ownUsername', 'authenticated', 'connection',
                'incomingTransport', 'contactSyncReady', 'autoConnect')}
            safe.update(checkedAt=time.time(), attempt=self.operation())
            return safe

    def action(self, action):
        with self.lock:
            op = self.operation()
            pending = op and op['state'] not in self.TERMINAL
            if action in ('login', 'qr-login'):
                if pending:
                    return {'attempt': op}
                status = self.command('accounts', 'status')
                if status.get('authenticated') and status.get('connection') == 'online':
                    raise AccountError('微信已在线，无需重复登录。')
                op = self.command('auth', 'login', '--detach', '--timeout', '300',
                                  '--strategy', 'qr' if action == 'qr-login' else 'auto')
                self.attempt = op['id']
                return {'attempt': {'id': op['id'], 'state': op['state']}}
            if action == 'cancel':
                if pending:
                    self.command('auth', 'cancel', self.attempt)
                return {'ok': True}
            if action == 'logout':
                if pending:
                    raise AccountError('请先取消正在进行的登录，再退出微信。')
                result = self.command('auth', 'logout', '--detach')
                self.attempt = result['id']
                return {'ok': True}
            raise AccountError('不支持的账号操作。')

    def qr(self):
        with self.lock:
            op = self.operation()
            if not op or op['state'] in self.TERMINAL or not op['qrAvailable']:
                raise AccountError('当前没有可用的登录二维码，请刷新登录状态。')
            with tempfile.TemporaryDirectory(prefix='jingjing-login-') as directory:
                path = Path(directory)/'qr.png'
                result = self.command('auth', 'qr', self.attempt, '--output', str(path))
                path = Path(result['path'])
                if path.parent != Path(directory):
                    raise AccountError('登录二维码路径无效。')
                raw = path.read_bytes()
                if len(raw) > 4*1024*1024 or not raw.startswith(b'\x89PNG\r\n\x1a\n'):
                    raise AccountError('登录二维码读取失败，请重试。')
                return {'image': 'data:image/png;base64,'+base64.b64encode(raw).decode()}
