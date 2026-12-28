import asyncio
import io
from unittest.mock import AsyncMock, MagicMock

import pytest
from meshcore import MeshCore

from meshcore_cli import meshcore_cli as m


def contact(key, name, type=2):
    return {"public_key": key, "adv_name": name, "type": type, "flags": 0,
            "out_path": "", "out_path_len": -1, "lastmod": 0, "last_advert": 0}


def node(*contacts):
    mc = MagicMock()
    mc.contacts = mc._contacts = {c["public_key"]: c for c in contacts}
    mc.ensure_contacts = AsyncMock()
    mc.wait_for_event = AsyncMock()
    mc.get_contact_by_name = MeshCore.get_contact_by_name.__get__(mc)
    mc.get_contact_by_key_prefix = MeshCore.get_contact_by_key_prefix.__get__(mc)
    return mc


def lookup(mc, arg):
    return asyncio.run(m.get_contact_from_arg(mc, arg))


OTHER = contact("cafe" + "11" * 30, "other")
CAFE = contact("9a" * 32, "Cafe")


def test_name_that_is_also_a_key_prefix_is_refused(caplog):
    assert lookup(node(OTHER, CAFE), "Cafe") is None
    for c in (OTHER, CAFE):
        assert c["public_key"][:12] in caplog.text


def test_name_matching_its_own_key_is_not_ambiguous():
    own = contact("cafe" + "22" * 30, "Cafe")
    assert lookup(node(own), "Cafe") is own


def test_duplicate_names_are_refused(caplog):
    assert lookup(node(FIRST, SECOND), "node") is None
    for c in (FIRST, SECOND):
        assert c["public_key"][:12] in caplog.text


@pytest.mark.parametrize("run", [
    lambda mc: m.next_cmd(mc, ["login", "Cafe", "secret"]),
    lambda mc: m.next_cmd(mc, ["msg", "Cafe", "hi"]),
    lambda mc: m.next_cmd(mc, ["cmd", "Cafe", "password secret"]),
    lambda mc: m.next_cmd(mc, ["advert_path", "Cafe"]),
    lambda mc: m.next_cmd(mc, ["timer", "-cCafe", "10", "ver"]),
    lambda mc: m.process_slash_cmd(mc, "/Cafe secret", "", sink=io.StringIO()),
    lambda mc: m.process_slash_cmd(mc, "/Cafe/password secret", "", sink=io.StringIO()),
    lambda mc: m.process_contact_chat_line(mc, SECOND, "setperm Cafe 3", sink=io.StringIO()),
], ids=["login", "msg", "cmd", "advert_path", "timer", "slash", "slash path", "setperm"])
def test_ambiguous_name_sends_nothing(monkeypatch, run):
    # a channel of the same name must not receive what was meant for the contact
    mc = node(dict(OTHER, type=1), dict(CAFE, type=1), SECOND)
    mc.channels = [{"channel_idx": 0, "channel_name": "Cafe"}]
    mc.commands = AsyncMock()
    monkeypatch.setattr(m, "set_scope", AsyncMock())
    monkeypatch.setattr(m, "TIMERS", {})
    sends = [AsyncMock() for _ in range(3)]
    for name, mock in zip(("msg_ack", "send_msg", "send_chan_msg"), sends):
        monkeypatch.setattr(m, name, mock)
    asyncio.run(run(mc))
    assert not mc.commands.mock_calls and not m.TIMERS
    for mock in sends:
        mock.assert_not_called()


def test_to_an_ambiguous_name_keeps_the_recipient(monkeypatch):
    monkeypatch.setattr(m, "set_scope", AsyncMock())
    mc = node(OTHER, CAFE, SECOND)
    mc.channels = [{"channel_idx": 0, "channel_name": "Cafe"}]
    recipient, _, _ = asyncio.run(m.process_line(
        mc, "to Cafe", contact=SECOND, sink=io.StringIO()))
    assert recipient is SECOND


@pytest.mark.parametrize("arg", ["caf", "cafe11", OTHER["public_key"][:12], OTHER["public_key"]])
def test_key_prefix_still_selects(arg):
    assert lookup(node(OTHER, CAFE), arg) is OTHER


def test_long_key_prefix_wins_over_name():
    named_like_key = contact("77" * 32, OTHER["public_key"][:12])
    assert lookup(node(OTHER, named_like_key), OTHER["public_key"][:12]) is OTHER


# two contacts share a name, commands run for the second one must stay on it
FIRST = contact("01" * 32, "Node", 1)
SECOND = contact("02" * 32, "Node", 2)


def targets(monkeypatch, run):
    mc = node(FIRST, SECOND)
    sent = []

    async def process_cmds(mc_, cmds, *args, **kwargs):
        if cmds[0] == "timer":
            arg = cmds[1][2:]
        else:
            arg = cmds[1]
        sent.append(await m.get_contact_from_arg(mc_, arg))
        return True

    monkeypatch.setattr(m, "process_cmds", process_cmds)
    monkeypatch.setattr(m, "set_scope", AsyncMock())
    asyncio.run(run(mc))
    return sent


@pytest.mark.parametrize("line", [
    ":ver", "reset path", "sc", "rp ver", "get status", "setperm abcd 1",
    "timer 10 ver", "login secret", "sub_telemetry 60 1",
])
def test_chat_line_stays_on_contact(monkeypatch, line):
    sent = targets(monkeypatch, lambda mc: m.process_contact_chat_line(
        mc, SECOND, line, sink=io.StringIO()))
    assert sent and all(c is SECOND for c in sent)


@pytest.mark.parametrize("run", [
    lambda mc: m.process_line(mc, "ver", contact=SECOND, sink=io.StringIO()),
    lambda mc: m.process_slash_cmd(mc, "/" + SECOND["public_key"] + "/ver", "",
                                   sink=io.StringIO()),
    lambda mc: m.apply_command_to_contacts(mc, "t=2", "ver", sink=io.StringIO()),
    lambda mc: m.apply_command_to_contacts(mc, "t=2", "remove_contact",
                                           sink=io.StringIO()),
], ids=["chat", "slash", "apply_to", "apply_to remove"])
def test_command_stays_on_contact(monkeypatch, run):
    sent = targets(monkeypatch, run)
    assert sent and all(c is SECOND for c in sent)


def test_stored_password_login_stays_on_contact(monkeypatch, tmp_path):
    monkeypatch.setattr(m, "MCCLI_CONFIG_DIR", str(tmp_path) + "/")
    (tmp_path / (SECOND["public_key"] + ".pass")).write_text("secret")
    sent = targets(monkeypatch, lambda mc: m.process_contact_chat_line(
        mc, SECOND, "login", sink=io.StringIO()))
    assert sent == [SECOND]
