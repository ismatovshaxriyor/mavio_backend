"""Telegram's guidance: at most one message a second to a chat and about 30 a second in all."""

import time

from django.core.cache import cache

# Counted per clock second, so two neighbouring seconds together stay within 30.
PER_SECOND = 15


def take(channel_id) -> bool:
    """A slot to send one message now. False: try again shortly."""
    if not cache.add(f"telegram-chat-{channel_id}", 1, 1):
        return False
    key = f"telegram-all-{int(time.time())}"
    cache.add(key, 0, 5)
    return cache.incr(key) <= PER_SECOND
