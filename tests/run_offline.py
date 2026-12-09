"""Run reviewed offline regressions, excluding integration probes and legacy scripts."""
import os
from pathlib import Path
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parent.parent
    tests = sorted((root / 'tests/offline').glob('*.py'))
    tests += sorted((root / 'tests/panel').glob('*.py'))
    commands = [(str(path.relative_to(root)), [sys.executable, str(path)]) for path in tests]
    commands.append(('tests/panel/test_scope_ui.js', ['node', str(root / 'tests/panel/test_scope_ui.js')]))
    commands.append(('tests/panel/test_wechat_ui.js', ['node', str(root / 'tests/panel/test_wechat_ui.js')]))
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE='1')
    failures = []
    for label, command in commands:
        print('\nRUN ' + label, flush=True)
        result = subprocess.run(command, cwd=root, env=env, timeout=60)
        if result.returncode:
            failures.append(label)
    print(f'\n{len(commands) - len(failures)}/{len(commands)} scripts passed.')
    if failures:
        print('Failed: ' + ', '.join(failures))
    return bool(failures)


if __name__ == '__main__':
    raise SystemExit(main())
