"""Offline retention, deletion scope, reuse and export cleanup regression tests."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import os
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from PIL import Image

import inbound_images
from inbound_stickers import inbound_sticker
from sticker_cache import cleanup, register_sticker, cache_lock, RETENTION_SECONDS


class Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cache = self.root / 'bot-media'
        self.cache.mkdir()
        self.now = time.time()

    def image(self, letter):
        path = self.cache / ('inbound-' + letter * 64 + '.png')
        Image.new('RGB', (64, 64), 'white').save(path)
        return path

    def mark(self, path, age):
        with cache_lock(self.root):
            register_sticker(self.root, path)
        marker = self.cache / '.stickers' / path.name
        os.utime(marker, (self.now - age, self.now - age))
        return marker

    def test_only_expired_tagged_stickers_deleted(self):
        old, recent, ordinary = [self.image(x) for x in 'abc']
        old_marker = self.mark(old, RETENTION_SECONDS + 1)
        recent_marker = self.mark(recent, RETENTION_SECONDS - 1)
        os.utime(ordinary, (0, 0))
        asset = self.cache / 'library.png'
        asset.write_bytes(b'asset')
        self.assertEqual(cleanup(self.root, now=self.now), 1)
        self.assertFalse(old.exists())
        self.assertFalse(old_marker.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(recent_marker.exists())
        self.assertTrue(ordinary.exists())
        self.assertTrue(asset.exists())

    def test_reused_old_sticker_refreshes_expiry_without_download(self):
        path = self.image('a')
        self.mark(path, RETENTION_SECONDS + 100)
        def no_download(*args):
            raise AssertionError('Should reuse existing verified cache')
        # Use the actual cache key to exercise real inbound_image cache reuse.
        import hashlib
        actual = self.cache / ('inbound-' + hashlib.sha256(b'chat\0mid').hexdigest() + '.png')
        path.rename(actual)
        self.mark(actual, RETENTION_SECONDS + 100)
        self.assertEqual(inbound_sticker(self.root, no_download, 'chat', 'mid'), actual)
        cleanup(self.root, now=time.time())
        self.assertTrue(actual.exists())

    def test_symlinks_and_unrecognized_markers_never_delete_targets(self):
        outside = self.root / 'outside.png'
        outside.write_bytes(b'keep')
        path = self.image('a')
        marker = self.mark(path, RETENTION_SECONDS + 1)
        path.unlink()
        path.symlink_to(outside)
        untrusted = marker.parent / 'library.png'
        untrusted.touch()
        os.utime(untrusted, (0, 0))
        cleanup(self.root, now=self.now)
        self.assertTrue(outside.exists())
        self.assertTrue(path.is_symlink())
        self.assertTrue(untrusted.exists())

    def test_exports_removed_on_success_and_validation_failure(self):
        for valid in (True, False):
            calls = []
            def command(args, **kwargs):
                calls.append(args)
                if args[1] == 'cp':
                    if valid:
                        Image.new('RGB', (64, 64), 'white').save(args[-1], format='PNG')
                    else:
                        Path(args[-1]).write_bytes(b'not an image')
                return subprocess.CompletedProcess(args, 0)
            with patch('inbound_images.subprocess.run', command):
                if valid:
                    inbound_sticker(self.root, lambda *a: {'state': 'available'}, 'chat', 'success')
                else:
                    with self.assertRaises(ValueError):
                        inbound_sticker(self.root, lambda *a: {'state': 'available'}, 'chat', 'bad')
            self.assertEqual(calls[-1][3:6], ['rm', '-f', '--'])
            self.assertFalse(list(self.cache.glob('*.download')))

    def test_export_cleanup_also_runs_when_media_request_raises(self):
        def fail(*args):
            raise RuntimeError('fetch failed')
        with patch('inbound_images.subprocess.run', return_value=subprocess.CompletedProcess([], 0)) as run:
            with self.assertRaisesRegex(RuntimeError, 'fetch failed'):
                inbound_sticker(self.root, fail, 'chat', 'failed')
        self.assertEqual(run.call_args.args[0][3:6], ['rm', '-f', '--'])


if __name__ == '__main__':
    unittest.main()
