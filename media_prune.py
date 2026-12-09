#!/usr/bin/env python3
"""Prune downloaded media caches older than RETENTION_DAYS.

Two scopes, both regenerable convenience caches only:
  1. Files: received-image / voice / creative-image copies on the host and in
     the container data volume.
  2. control.sqlite: media_sources + media_assets BLOB payloads, which are the
     downloaded bytes of past photos, stickers, voice and video.

Never touches chat history (autoreply.sqlite3, official profile message DBs),
account credentials, or the curated media-library sticker set.

The daemon holds control.sqlite open, so the table prune runs against a copy
and the result is swapped in while the container is stopped.

Environment overrides:
  WECHAT_CONTAINER     docker container running the protocol client
  WECHAT_VOLUME_ROOT   host path of that container's data volume
"""
import argparse
import datetime as dt
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CONTAINER = os.environ.get('WECHAT_CONTAINER', 'agent-wechat-validation-wechat-1')
VOLUME_ROOT = Path(os.environ.get(
    'WECHAT_VOLUME_ROOT',
    '/var/lib/docker/volumes/agent-wechat-validation_data/_data'))
LOG = ROOT / 'logs' / 'media-prune.log'

# File-cache directories: (path, globs). `library-*` is deliberately absent.
HOST_CACHES = [
    (ROOT / 'bot-media', ('inbound-*', 'bot-*')),
    (ROOT / 'inbound-voice', ('*',)),
    (ROOT / 'creative-images', ('*',)),
]
CONTAINER_CACHE_DIR = '/var/lib/agent-wechat'
CONTAINER_PREFIXES = ('voice-', 'bot-', 'creative-', 'received-', 'inbound-')

# The privileged helper mounts the host root at /host.
HELPER = ['docker', 'run', '--rm', '--privileged', '--pid=host',
          '--network=host', '-v', '/:/host', '--entrypoint', '/bin/sh',
          'docker.m.daocloud.io/library/postgres:16-alpine', '-c']


def log(message):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    with LOG.open('a', encoding='utf-8') as handle:
        handle.write(f'{stamp} {message}\n')


def discover_databases():
    """Return (host_path, readable_path) for every account's control.sqlite."""
    return [('/host' + str(path), str(path))
            for path in sorted(VOLUME_ROOT.glob('accounts/account-*/agent/control.sqlite'))]


def prune_files(cutoff, dry_run):
    removed = freed = 0
    for directory, patterns in HOST_CACHES:
        if not directory.is_dir():
            continue
        for pattern in patterns:
            for path in directory.glob(pattern):
                if not path.is_file() or path.is_symlink():
                    continue
                if path.stat().st_mtime >= cutoff:
                    continue
                freed += path.stat().st_size
                removed += 1
                if not dry_run:
                    path.unlink(missing_ok=True)
    return removed, freed


def prune_container(cutoff, dry_run):
    """Return (removed, freed) for container-side cache files."""
    age_days = max(1, int((dt.datetime.now().timestamp() - cutoff) / 86400))
    name_tests = ' -o '.join(f'-name "{p}*"' for p in CONTAINER_PREFIXES)
    list_cmd = (f'cd {CONTAINER_CACHE_DIR} && find . -maxdepth 1 -type f '
                f'\\( {name_tests} \\) -mtime +{age_days}')
    listing = subprocess.run(['docker', 'exec', CONTAINER, 'sh', '-c', list_cmd],
                             capture_output=True, text=True, timeout=120)
    names = [line.strip() for line in listing.stdout.splitlines() if line.strip()]
    freed = 0
    for name in names:
        stat = subprocess.run(['docker', 'exec', CONTAINER, 'sh', '-c',
                               f'stat -c %s {CONTAINER_CACHE_DIR}/{name}'],
                              capture_output=True, text=True, timeout=60)
        try:
            freed += int(stat.stdout.strip())
        except ValueError:
            pass
    if names and not dry_run:
        joined = ' '.join(names)
        subprocess.run(['docker', 'exec', CONTAINER, 'sh', '-c',
                        f'cd {CONTAINER_CACHE_DIR} && rm -f {joined}'],
                       capture_output=True, text=True, timeout=180)
    return len(names), freed


def prune_one_database(host_db, dry_run, cutoff_iso):
    work = Path('/tmp/control-prune.sqlite')
    work.unlink(missing_ok=True)

    probe = subprocess.run(HELPER + [f'stat -c %s {host_db} 2>/dev/null || echo MISSING'],
                           capture_output=True, text=True, timeout=120)
    output = probe.stdout.strip()
    if probe.returncode != 0 or not output.isdigit():
        return 0, 0, 'not found'
    before = int(output)

    staged = subprocess.run(
        HELPER + [f'cp {host_db} /host{work} && chown 1000:1000 /host{work}'],
        capture_output=True, text=True, timeout=300)
    if staged.returncode != 0:
        return 0, 0, 'staging failed'

    connection = sqlite3.connect(work)
    try:
        deleted = 0
        for table, column in (('media_assets', 'updated_at'),
                              ('media_sources', 'created_at'),
                              ('events', 'created_at')):
            row = connection.execute(
                f'SELECT COUNT(*) FROM {table} WHERE {column} < ?', (cutoff_iso,)).fetchone()
            deleted += row[0]
            if not dry_run:
                connection.execute(
                    f'DELETE FROM {table} WHERE {column} < ?', (cutoff_iso,))
        if not dry_run:
            # Finished jobs for pruned media carry no useful state.
            connection.execute(
                "DELETE FROM media_jobs WHERE created_at < ? AND state NOT IN ('pending','running')",
                (cutoff_iso,))
            connection.commit()
            connection.execute('VACUUM')
    finally:
        connection.close()

    after = work.stat().st_size
    if dry_run:
        work.unlink(missing_ok=True)
        return deleted, before - after, 'dry-run'

    # SQLite must not be replaced under an open handle.
    owner = subprocess.run(HELPER + [f'stat -c %u {host_db}'],
                           capture_output=True, text=True, timeout=60).stdout.strip() or '10001'
    subprocess.run(['docker', 'stop', CONTAINER], capture_output=True, timeout=180)
    try:
        swapped = subprocess.run(
            HELPER + [f'cp /host{work} {host_db} && chown {owner}:{owner} {host_db} '
                      f'&& chmod 600 {host_db}'],
            capture_output=True, text=True, timeout=300)
        note = 'swapped' if swapped.returncode == 0 else 'swap failed'
    finally:
        subprocess.run(['docker', 'start', CONTAINER], capture_output=True, timeout=180)
        work.unlink(missing_ok=True)
    return deleted, before - after, note


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--days', type=int, default=7)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--skip-database', action='store_true')
    args = parser.parse_args()

    cutoff = (dt.datetime.now() - dt.timedelta(days=args.days)).timestamp()
    # The daemon stores timestamps as naive UTC ISO-8601.
    cutoff_iso = (dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
                  - dt.timedelta(days=args.days)).strftime('%Y-%m-%dT%H:%M:%S')

    files_removed, files_freed = prune_files(cutoff, args.dry_run)
    container_removed, container_freed = prune_container(cutoff, args.dry_run)

    db_rows = db_freed = 0
    notes = []
    if not args.skip_database:
        targets = discover_databases()
        if not targets:
            notes.append('no database')
        for host_db, shown in targets:
            rows, freed, note = prune_one_database(host_db, args.dry_run, cutoff_iso)
            db_rows += rows
            db_freed += freed
            notes.append(f'{Path(shown).parent.parent.name}:{note}')

    summary = (f'retention={args.days}d '
               f'host_files={files_removed} ({files_freed/1048576:.1f}MB) '
               f'container_files={container_removed} ({container_freed/1048576:.1f}MB) '
               f'db_rows={db_rows} db_reclaimed={db_freed/1048576:.1f}MB '
               f'db={" ".join(notes) or "skipped"}'
               f'{" [dry-run]" if args.dry_run else ""}')
    print(summary)
    if not args.dry_run:
        log(summary)
    return 0


if __name__ == '__main__':
    sys.exit(main())
