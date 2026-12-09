"""Runtime reply decoration and sticker policy; no network access."""
import json
import random
import re
import paths
from image_intent import classify_image_request, declines_image_request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KAOMOJI = re.compile(r'\([^()\n]{1,32}\)|（[^（）\n]{1,32}）|[QAＴTಥಠ][wω_口﹏.][QAＴTಥಠ]')
EMOJI = re.compile('[\U0001F000-\U0001FAFF\u2600-\u27BF\u2300-\u23FF\u200d\ufe0f\u20e3]')

def load_policy():
    return json.loads((ROOT/paths.POLICY).read_text(encoding='utf-8-sig'))

def declines_images(text):
    return declines_image_request(text)

def is_image_request(text):
    return classify_image_request(text) is not None

def decoration_mode():
    p = load_policy()['expression_policy']
    value = random.random()
    if value < p['kaomoji_probability']:
        return 'kaomoji'
    if value < p['kaomoji_probability'] + p['emoji_probability']:
        return 'emoji'
    return 'none'

def enforce_decorations(text, mode):
    limit = load_policy()['expression_policy']['max_decorations_per_message']
    used = 0
    def strip_face(match):
        nonlocal used
        value = match.group()
        # Ordinary parenthetical prose is content, not a decoration.
        if not re.search(r'[ω▽≧≦｡･〃﹏ಥಠQAＴT]|[><^]', value):
            return value
        if mode == 'kaomoji' and used < limit:
            used += 1
            return value
        return ''
    text = KAOMOJI.sub(strip_face, text)
    def strip_emoji(match):
        nonlocal used
        if mode == 'emoji' and used < limit:
            used += 1
            return match.group()
        return ''
    return EMOJI.sub(strip_emoji, text).strip()
