"""Resolve a follow-up question to a recent incoming image in the same chat."""
from datetime import datetime
import re


def refers_to_image(text):
    return bool(re.search(r'(这|那|刚|上面|前面|上一).{0,12}(图|照片|截图)|图.{0,12}(什么|意思|写|内容|看|识别|翻译)|看.{0,6}(图|照片)|这句.{0,8}(意思|翻译)', text))


def recent_image(current, items, max_age=600, same_sender_only=False):
    """Prefer the speaker's image; otherwise require a unique recent image.

    Exclude future messages, outgoing media and other chats. No history replay.
    """
    try:
        now = datetime.fromisoformat(current['createdAt'])
    except (KeyError, ValueError, TypeError):
        return None
    candidates = []
    for item in items:
        if (item.get('threadId') != current.get('threadId') or
                item.get('direction') != 'incoming' or item.get('type') != 3):
            continue
        try:
            age = (now - datetime.fromisoformat(item['createdAt'])).total_seconds()
        except (KeyError, ValueError, TypeError):
            continue
        if 0 <= age <= max_age:
            candidates.append((age, item))
    candidates.sort(key=lambda entry: entry[0])
    own = [item for _, item in candidates if item.get('senderId') == current.get('senderId')]
    if own:
        return own[0]
    if same_sender_only:
        return None
    return candidates[0][1] if len(candidates) == 1 else None
