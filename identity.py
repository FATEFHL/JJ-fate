"""Resolve the bot's own WeChat account id from configuration.

The value never appears in code: it is read from the files the operator edits,
so a clone carries no account identity. Both the bot and the panel use this.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# Files that may carry the operator's own account id, in priority order.
SOURCES = ('mention-policy.json', 'relationship-learning.json')


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}


def self_account_id(root=None):
    """Return the configured own account id, or an empty string if unset."""
    base = Path(root) if root else ROOT
    for name in SOURCES:
        value = (_load(base / name) or {}).get('selfAccountId')
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ''
