"""Verified inbound image cache, reusable by vision and reference generation."""
import hashlib
from pathlib import Path
import subprocess
import uuid
from PIL import Image


def valid_image(path):
    try:
        if path.is_symlink() or not path.is_file() or not 100 < path.stat().st_size <= 10*1024*1024:
            return False
        with Image.open(path) as image:
            if image.width*image.height > 25_000_000:
                return False
            image.verify()
        return True
    except (OSError, ValueError):
        return False


def inbound_image(root, wx, chat, mid):
    cache = Path(root)/'bot-media'
    cache.mkdir(mode=0o700, exist_ok=True)
    key = hashlib.sha256((chat+'\0'+mid).encode()).hexdigest()
    targets = [cache/('inbound-'+key+suffix) for suffix in ('.png','.jpg','.webp','.gif')]
    legacy = cache/('bot-'+hashlib.sha256(mid.encode()).hexdigest()+'.jpg')
    for path in (*targets, legacy):
        if valid_image(path):
            return path
    nonce = uuid.uuid4().hex
    destination = '/var/lib/agent-wechat/inbound-image-'+nonce+'.image'
    temporary = cache/(key+'-'+nonce+'.download')
    try:
        media = wx('messages','media',chat,mid,'--output',destination)
        if media.get('state') != 'available':
            raise RuntimeError('Inbound image not available')
        subprocess.run(['docker','cp','agent-wechat-validation-wechat-1:'+destination,str(temporary)],
                       check=True,capture_output=True,timeout=30)
        if not valid_image(temporary):
            raise ValueError('Invalid inbound image')
        if media.get('sha256') and hashlib.sha256(temporary.read_bytes()).hexdigest() != media['sha256']:
            raise ValueError('Inbound image checksum mismatch')
        with Image.open(temporary) as image:
            suffix = {'PNG':'.png','JPEG':'.jpg','WEBP':'.webp','GIF':'.gif'}.get(image.format)
        if not suffix:
            raise ValueError('Unsupported inbound image format')
        target = cache/('inbound-'+key+suffix)
        temporary.chmod(0o600)
        temporary.replace(target)
        return target
    finally:
        temporary.unlink(missing_ok=True)
        # An exported container copy is no longer needed after docker cp, even
        # when validation fails. Cleanup must not hide the original exception.
        try:
            result = subprocess.run(['docker','exec','agent-wechat-validation-wechat-1',
                                     'rm','-f','--',destination],
                                    capture_output=True,timeout=10)
            if result.returncode:
                print('{"event":"inbound_export_cleanup_failed"}', flush=True)
        except (OSError, subprocess.TimeoutExpired):
            print('{"event":"inbound_export_cleanup_failed"}', flush=True)
