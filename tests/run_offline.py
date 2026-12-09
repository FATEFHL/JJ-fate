"""Run reviewed offline regressions, excluding integration probes and legacy scripts."""
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parent.parent
    tests = sorted((root / 'tests/offline').glob('*.py'))
    tests += sorted((root / 'tests/panel').glob('*.py'))
    commands = [(str(path.relative_to(root)), [sys.executable, str(path)]) for path in tests]

    # Panel UI tests are plain Node scripts; skip them when Node is unavailable
    # so a Python-only deployment still gets a meaningful result.
    node = shutil.which('node')
    js_tests = ['test_scope_ui.js', 'test_wechat_ui.js']
    if node:
        commands += [(f'tests/panel/{name}', [node, str(root / 'tests/panel' / name)])
                     for name in js_tests]
    else:
        print(f'未找到 node，跳过 {len(js_tests)} 个面板 JS 测试；'
              '安装 Node 18+ 后可一并验证。', flush=True)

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
