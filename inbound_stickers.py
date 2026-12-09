"""Inbound WeChat stickers (message type 47) read through the image pipeline.

The native client exposes a received sticker's original bytes as a normal
media asset (kind=sticker), so the verified inbound-image cache and the vision
route can both be reused. Sticker sending stays out of scope: replies still use
the media-library images.
"""

STICKER_TYPE = 47

# Used only when the sticker bytes cannot be retrieved; never guess the picture.
UNAVAILABLE = '[对方发来一个表情包，但这次没能取得图片，不能描述或猜测画面内容。]'


def is_sticker(msg):
    return isinstance(msg, dict) and msg.get('type') == STICKER_TYPE


def unavailable_text():
    return UNAVAILABLE


def inbound_sticker(root, wx, chat, mid):
    from inbound_images import inbound_image
    from sticker_cache import cache_lock, register_sticker
    # Shared with other downloads; expiry holds an exclusive lock. Refresh the
    # marker on every use so a cached sticker cannot expire during recognition.
    with cache_lock(root):
        path = inbound_image(root, wx, chat, mid)
        register_sticker(root, path)
        return path
