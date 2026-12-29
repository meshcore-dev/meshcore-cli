import asyncio
import io
from unittest.mock import AsyncMock, MagicMock

import pytest

from meshcore_cli import meshcore_cli as m

BOB = {"public_key": "aa" * 32, "adv_name": "bob", "type": 1, "flags": 0,
       "out_path": "", "out_path_len": -1}
CHANNEL = {"adv_name": "test", "type": 0, "chan_nb": 3}


def send(monkeypatch, line, contact=None, contacts=(BOB,)):
    """Run line and return the (channel messages, direct messages) sent."""
    chan, direct = AsyncMock(), AsyncMock(return_value=True)
    monkeypatch.setattr(m, "ALIASES", {})
    monkeypatch.setattr(m, "set_scope", AsyncMock(return_value="*"))
    monkeypatch.setattr(m, "send_chan_msg", chan)
    monkeypatch.setattr(m, "msg_ack", direct)
    mc = MagicMock()
    mc.ensure_contacts = AsyncMock()
    mc.contacts = mc._contacts = {c["public_key"]: c for c in contacts}
    by_name = {c["adv_name"]: c for c in contacts}
    mc.get_contact_by_name.side_effect = by_name.get
    mc.get_contact_by_key_prefix.return_value = None
    mc.channels = [{"channel_idx": 0, "channel_name": "Public"}]
    asyncio.run(m.process_line(mc, line, contact, sink=io.StringIO()))
    return ([c.args[1:] for c in chan.await_args_list],
            [(c.args[1]["adv_name"], c.args[2]) for c in direct.await_args_list])


def test_public_in_a_direct_chat_goes_to_the_contact(monkeypatch):
    line = "public transport is late"
    assert send(monkeypatch, line, BOB) == ([], [("bob", line)])


def test_public_in_a_channel_stays_in_the_channel(monkeypatch):
    line = "public transport is late"
    assert send(monkeypatch, line, CHANNEL) == ([(3, line)], [])


def test_public_at_root_goes_to_the_public_channel(monkeypatch):
    assert send(monkeypatch, "public hello all") == ([(0, "hello all")], [])


@pytest.mark.parametrize("contact", [None, BOB, CHANNEL])
def test_slash_public_sends_the_whole_line(monkeypatch, contact):
    assert send(monkeypatch, "/public please reboot", contact) == ([(0, "please reboot")], [])


def test_slash_public_prefers_a_contact_of_that_name(monkeypatch):
    named = dict(BOB, adv_name="public")
    assert send(monkeypatch, "/public hi there", contacts=(named,)) == ([], [("public", "hi there")])
