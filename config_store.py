"""Serialize catalog/config writes across the console and image generator."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path

@contextmanager
def write_lock(root):
    with (Path(root)/'.config-write.lock').open('a') as stream:
        fcntl.flock(stream,fcntl.LOCK_EX)
        try:yield
        finally:fcntl.flock(stream,fcntl.LOCK_UN)

def atomic_write(path,raw):
    path=Path(path)
    temporary=path.with_name(path.name+'.'+str(os.getpid())+'.tmp')
    try:
        with temporary.open('wb') as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        temporary.chmod(0o600);temporary.replace(path)
    finally:temporary.unlink(missing_ok=True)
