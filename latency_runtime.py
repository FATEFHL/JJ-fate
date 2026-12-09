"""Durable event intake and bounded, ordered per-chat processing (Linux)."""
import concurrent.futures
import contextlib
import contextvars
from datetime import datetime
import json
import multiprocessing
import os
from pathlib import Path
import selectors
import sqlite3
import subprocess
import time

_trace = contextvars.ContextVar('message_trace', default={})
_handler = None


def emit(event, **fields):
    print(json.dumps(dict(event=event, **_trace.get(), **fields), ensure_ascii=False), flush=True)


@contextlib.contextmanager
def span(stage, **fields):
    start = time.monotonic()
    outcome = 'ok'
    try:
        yield
    except BaseException:
        outcome = 'error'
        raise
    finally:
        emit('latency_stage', stage=stage, elapsedMs=round((time.monotonic()-start)*1000, 2),
             outcome=outcome, **fields)


def connect(path):
    connection = sqlite3.connect(path, timeout=30)
    connection.execute('PRAGMA busy_timeout=30000')
    return connection


# How to reach the protocol client. Defaults match the containerised setup in
# compose.yaml; override with environment variables for other deployments.
WECHAT_SERVER = os.environ.get('WECHAT_SERVER', 'http://127.0.0.1:6174')
WECHAT_ACCOUNT = os.environ.get('WECHAT_ACCOUNT', 'validation')
WECHAT_BINARY = os.environ.get('WECHAT_BINARY', 'wx-native')
WECHAT_TOKEN_FILE = os.environ.get('WECHAT_TOKEN_FILE', '.native-api-token')
WECHAT_CONTAINER = os.environ.get('WECHAT_CONTAINER', 'agent-wechat-validation-wechat-1')
WECHAT_CONTAINER_TOKEN = os.environ.get('WECHAT_CONTAINER_TOKEN', '/run/secrets/wechat-api-token')


def binary_path(root):
    """Resolve the client binary, honouring an absolute WECHAT_BINARY."""
    return WECHAT_BINARY if os.path.sep in WECHAT_BINARY else str(Path(root) / WECHAT_BINARY)


def native_command(root):
    return [binary_path(root), '--server', WECHAT_SERVER,
            '--token-file', str(Path(root) / WECHAT_TOKEN_FILE),
            '--account', WECHAT_ACCOUNT, '--json']


def require_client(root):
    """Explain what is missing instead of failing with a bare traceback."""
    binary = binary_path(root)
    if not Path(binary).exists():
        raise SystemExit(
            f'找不到微信协议客户端：{binary}\n'
            '请先部署 agent-wechat 并把 wx 二进制放到项目目录，或用 WECHAT_BINARY 指定绝对路径。')
    token = Path(root) / WECHAT_TOKEN_FILE
    if not token.exists():
        raise SystemExit(
            f'找不到 API token：{token}\n'
            '请从协议客户端导出 token 写入该文件（权限 600），或用 WECHAT_TOKEN_FILE 指定路径。')


def command_for(root, args):
    # Media paths refer to the daemon container's filesystem, including CLI uploads.
    if any(flag in args for flag in ('--image','--voice','--file','--video','--output')):
        return ['docker','exec',WECHAT_CONTAINER,'wx','--token-file',
                WECHAT_CONTAINER_TOKEN,'--account',WECHAT_ACCOUNT,'--json',*args]
    return native_command(root)+list(args)


class Inbox:
    def __init__(self, db):
        self.db = db
        db.execute('''CREATE TABLE IF NOT EXISTS latency_inbox(
            id TEXT PRIMARY KEY, chat TEXT NOT NULL, cursor INTEGER NOT NULL,
            event TEXT NOT NULL, received REAL NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL DEFAULT 0)''')
        db.execute('CREATE INDEX IF NOT EXISTS latency_pending ON latency_inbox(state,cursor)')
        db.execute("UPDATE latency_inbox SET state='pending' WHERE state='running'")
        db.commit()

    def accept(self, event, config):
        data = event.get('data', {})
        chat, mid = data.get('threadId'), data.get('messageId')
        allowed = config.get('groupIds' if (chat or '').endswith('@chatroom') else 'privateIds', [])
        with self.db:
            if event.get('kind') == 'message.committed' and data.get('direction') == 'incoming' and mid and chat in allowed:
                self.db.execute('INSERT OR IGNORE INTO latency_inbox(id,chat,cursor,event,received) VALUES(?,?,?,?,?)',
                                (mid, chat, int(event['cursor']), json.dumps(event), time.time()))
            # The inbox and cursor advance are committed atomically.
            self.db.execute('INSERT OR REPLACE INTO state VALUES (?,?)', ('cursor',str(event['cursor'])))

    def next(self, busy):
        rows = self.db.execute("""SELECT id,chat,event,received FROM latency_inbox a
            WHERE state='pending' AND next_at<=? AND NOT EXISTS(
              SELECT 1 FROM latency_inbox b WHERE b.chat=a.chat AND b.cursor<a.cursor
              AND b.state IN ('pending','running')) ORDER BY cursor""", (time.time(),)).fetchall()
        return next((row for row in rows if row[1] not in busy), None)

    def start(self, mid):
        with self.db:
            self.db.execute("UPDATE latency_inbox SET state='running',attempts=attempts+1 WHERE id=?", (mid,))

    def finish(self, mid, failed=False):
        with self.db:
            handled = self.db.execute('SELECT status FROM handled WHERE id=?', (mid,)).fetchone()
            attempts = self.db.execute('SELECT attempts FROM latency_inbox WHERE id=?', (mid,)).fetchone()[0]
            if failed and not handled and attempts < 3:
                self.db.execute("UPDATE latency_inbox SET state='pending',next_at=? WHERE id=?", (time.time()+10,mid))
            else:
                self.db.execute('UPDATE latency_inbox SET state=? WHERE id=?', ('failed' if failed else 'done',mid))
        if failed:
            emit('message_processing_error', messageId=mid, retry=not handled and attempts < 3)


def _initialize(init, handler):
    global _handler
    init()
    _handler = handler


def _process(event, config, received):
    data = event['data']
    token = _trace.set({'messageId':data['messageId'], 'chat':data['threadId']})
    started = time.time()
    try:
        committed = datetime.fromisoformat(event['createdAt']).timestamp()
        emit('message_started', intakeDelayMs=round((received-committed)*1000,2),
             queueMs=round((started-received)*1000,2))
        with span('message_total'):
            _handler(event, config)
    finally:
        _trace.reset(token)


def run_listener(root, db, handle, init_worker, stopped):
    inbox = Inbox(db)
    options = json.loads((root/'latency-config.json').read_text())
    workers = max(1,min(3,int(options.get('workers',2))))
    running = {}
    watcher = None
    selector = selectors.DefaultSelector()
    buffer = b''
    reconnect_at = 0
    # Explicit fork keeps the existing handler isolated with one SQLite connection per process.
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers,
            mp_context=multiprocessing.get_context('fork'), initializer=_initialize,
            initargs=(init_worker,handle)) as pool:
        # Start workers before opening the watch pipe so children cannot inherit it.
        warm = [pool.submit(os.getpid) for _ in range(workers)]
        for future in warm:
            future.result()
        emit('listener_ready', workers=workers, intake='event_watch')
        try:
            while not stopped():
                config = json.loads((root/'autoreply-config.json').read_text(encoding='utf-8-sig'))
                for future,(mid,chat) in list(running.items()):
                    if future.done():
                        try:
                            future.result()
                            inbox.finish(mid)
                        except Exception as exc:
                            emit('worker_error', type=type(exc).__name__)
                            inbox.finish(mid,failed=True)
                        del running[future]
                if config.get('enabled'):
                    while len(running)<workers:
                        row=inbox.next({chat for mid,chat in running.values()})
                        if not row:
                            break
                        mid,chat,raw,received=row
                        inbox.start(mid)
                        running[pool.submit(_process,json.loads(raw),config,received)]=(mid,chat)
                if not config.get('enabled'):
                    # Keep the cursor stationary while paused, matching the old listener.
                    if watcher is not None:
                        selector.unregister(watcher.stdout)
                        watcher.terminate()
                        watcher.wait(timeout=5)
                        watcher.stdout.close()
                        watcher=None
                        buffer=b''
                    time.sleep(.2)
                    continue
                if watcher is None and time.monotonic()>=reconnect_at:
                    cursor=db.execute("SELECT v FROM state WHERE k='cursor'").fetchone()[0]
                    watcher=subprocess.Popen(native_command(root)+['events','watch','--after',cursor],
                                             stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                    os.set_blocking(watcher.stdout.fileno(),False)
                    selector.register(watcher.stdout,selectors.EVENT_READ)
                for key,_ in selector.select(timeout=.1):
                    chunk=os.read(key.fileobj.fileno(),65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        watcher.wait(timeout=5)
                        watcher.stdout.close()
                        watcher=None
                        buffer=b''
                        reconnect_at=time.monotonic()+1
                        emit('event_watch_reconnect')
                        break
                    buffer+=chunk
                    while b'\n' in buffer:
                        line,buffer=buffer.split(b'\n',1)
                        if line.strip():
                            inbox.accept(json.loads(line),config)
        finally:
            if watcher is not None:
                watcher.terminate()
                watcher.wait(timeout=5)
                watcher.stdout.close()
            selector.close()
            # Running messages finish; unstarted messages remain durably queued.
            for future,(mid,chat) in running.items():
                try:
                    future.result()
                    inbox.finish(mid)
                except Exception:
                    inbox.finish(mid,failed=True)
            emit('listener_stopped', currentMessageFinished=True)
