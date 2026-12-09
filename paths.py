"""Canonical locations for operator-editable profile files.

Everything a deployment customises lives under ``config/`` so the rest of the
tree stays pure code. Both the bot and the configuration panel resolve paths
through these constants, which keeps a single source of truth.
"""
from pathlib import Path

CONFIG_DIR = 'config'
PERSONA = 'config/persona.md'
POLICY = 'config/policy.json'
RELATIONSHIPS = 'config/relationships.json'


def config_dir(root):
    """Return the config directory for ``root``, creating it if needed."""
    target = Path(root) / CONFIG_DIR
    target.mkdir(exist_ok=True)
    return target
