"""Expire only explicitly tagged inbound stickers after seven unused days."""
import contextlib
import fcntl
import json
from pathlib import Path
import re
import stat
import subprocess
import time

RETENTION_SECONDS = 7 * 24 * 60 * 60
CONTAINER = 'agent-wechat-validation-wechat-1'
NAME = re.compile(r'(?:inbound-[0-9a-f]{64}\.(?:png|jpg|webp|gif)|bot-[0-9a-f]{64}\.jpg)')


@contextlib.contextmanager
def cache_lock(root, exclusive=False):
    cache = Path(root) / 'bot-media'
    cache.mkdir(mode=0o700, exist_ok=True)
    if cache.is_symlink():
        raise ValueError('Symlink cache refused')
    with (cache / '.sticker-cleanup.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield cache


def register_sticker(root, path):
    """Caller holds cache_lock until download and registration have finished."""
    cache = Path(root) / 'bot-media'
    path = Path(path)
    if path.parent != cache or not NAME.fullmatch(path.name) or path.is_symlink():
        raise ValueError('Unexpected sticker cache path')
    markers = cache / '.stickers'
    markers.mkdir(mode=0o700, exist_ok=True)
    if markers.is_symlink():
        raise ValueError('Symlink marker directory refused')
    marker = markers / path.name
    if marker.is_symlink():
        raise ValueError('Symlink marker refused')
    marker.touch(mode=0o600)


def cleanup(root, now=None):
    cutoff = (time.time() if now is None else now) - RETENTION_SECONDS
    removed = 0
    with cache_lock(root, exclusive=True) as cache:
        markers = cache / '.stickers'
        if markers.is_symlink():
            raise ValueError('Symlink marker directory refused')
        if markers.is_dir():
            for marker in markers.iterdir():
                if not NAME.fullmatch(marker.name):
                    continue
                info = marker.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_mtime >= cutoff:
                    continue
                target = cache / marker.name
                try:
                    target_info = target.lstat()
                except FileNotFoundError:
                    target_info = None
                if target_info is not None:
                    if not stat.S_ISREG(target_info.st_mode):
                        continue
                    target.unlink()
                    removed += 1
                marker.unlink()
    return removed


def cleanup_old_exports():
    # Fixed, flat directory and exact generated basename; never follow symlinks.
    subprocess.run([
        'docker', 'exec', CONTAINER, 'find', '/var/lib/agent-wechat',
        '-regextype', 'posix-extended', '-maxdepth', '1', '-type', 'f',
        '-regex', '/var/lib/agent-wechat/inbound-image-[0-9a-f]{32}\\.image',
        '-mmin', '+10080', '-delete',
    ], check=True, capture_output=True, timeout=30)


if __name__ == '__main__':
    deleted = cleanup(Path(__file__).resolve().parent)
    cleanup_old_exports()
    print(json.dumps({'event': 'sticker_cache_cleanup', 'deleted': deleted,
                      'retentionDays': 7}), flush=True)
