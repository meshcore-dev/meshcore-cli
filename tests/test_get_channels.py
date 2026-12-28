import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

from meshcore import EventType

from meshcore_cli import meshcore_cli as m


def _info(idx):
    return MagicMock(
        type=EventType.CHANNEL_INFO,
        payload={"channel_idx": idx, "channel_name": f"c{idx}", "channel_secret": b"\0" * 16},
    )


def _error(code):
    return MagicMock(type=EventType.ERROR, payload={"error_code": code})


def _fetch(replies):
    replies = iter(replies)

    async def get_channel(idx):
        return next(replies)

    mc = SimpleNamespace(commands=SimpleNamespace(get_channel=get_channel))
    return asyncio.run(m.get_channels(mc))


def test_stray_error_does_not_truncate_the_list():
    # 4 = bad state, the answer to a second get_contacts
    channels = _fetch([_info(0), _error(4), _info(1), _info(2), _error(2)])

    assert [c["channel_idx"] for c in channels] == [0, 1, 2]


def test_late_reply_is_not_taken_for_the_next_channel():
    channels = _fetch([_info(0), _info(0), _info(1), _error(2)])

    assert [c["channel_idx"] for c in channels] == [0, 1]


def test_gives_up_after_repeated_errors():
    channels = _fetch([_info(0)] + [_error(4)] * 6)

    assert len(channels) == 1


def test_timeout_is_not_retried():
    timeout = MagicMock(type=EventType.ERROR, payload={"reason": "no_event_received"})

    # a second request would raise StopIteration
    assert len(_fetch([_info(0), timeout])) == 1
