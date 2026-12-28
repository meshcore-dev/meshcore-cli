import asyncio
import io
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from meshcore import EventType, MeshCore

from meshcore_cli import meshcore_cli as m

ESC = "\x1b]0;x\x07"
DIRTY = f"a{ESC}\x9b2J\x00\rb\tc\nd"
CLEAN = "a]0;x2Jb\tc\nd" # message text
SHOWN = "a]0;x2Jb\tc\n    d" # the same on screen
ONE_LINE = "a]0;x2Jbcd" # names and other single line fields
KEY = bytes.fromhex("05" * 32)


class Radio:
    """ fake companion radio, frames laid out as in the firmware """
    name = "me"

    def set_reader(self, reader):
        self.reader = reader

    def set_disconnect_callback(self, callback):
        pass

    async def connect(self):
        return "fake"

    async def disconnect(self):
        pass

    async def push(self, frame):
        await self.reader.handle_rx(bytearray(frame))

    async def send(self, data):
        asyncio.get_running_loop().create_task(self.reply(bytes(data)))

    async def reply(self, d):
        if d[0] == 1:
            await self.push(bytes([5, 1, 22, 22]) + bytes(44)
                            + struct.pack("<II", 869525, 250000) + bytes([11, 5])
                            + self.name.encode())
        elif d[0] == 4:
            name = f"n{ESC}".encode().ljust(32, b"\0")
            await self.push(bytes([2]) + struct.pack("<I", 1))
            await self.push(bytes([3]) + KEY + bytes([1, 0, 0xFF]) + bytes(64) + name
                            + struct.pack("<IiiI", 1, 0, 0, 100))
            await self.push(bytes([4]) + struct.pack("<I", 100))
        elif d[0] == 31:
            if d[1] == 0:
                await self.push(bytes([18, 0]) + f"c{ESC}".encode().ljust(32, b"\0") + bytes(16))
            else:
                await self.push(bytes([1, 2]))
        elif d[0] == 22:
            await self.push(bytes([13, 3]) + bytes(80))
        else:
            await self.push(bytes([0]))


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(m, "MCCLI_CONFIG_DIR", str(tmp_path / "config") + "/")
    monkeypatch.setattr(m, "MCCLI_ADDRESS", str(tmp_path / "default_address"))
    monkeypatch.setattr(m, "MCCLI_INIT_SCRIPT", str(tmp_path / "init"))


def test_strip_controls_keeps_newline_and_tab():
    assert m.strip_controls({"a": [DIRTY, 1, b"\x1b"]}) == {"a": [CLEAN, 1, b"\x1b"]}


def test_received_names_and_messages_are_cleaned():
    async def run():
        radio = Radio()
        mc = MeshCore(radio)
        await mc.connect()
        m.strip_received_controls(mc)
        await mc.commands.get_contacts()
        await m.get_channels(mc)

        got = []
        mc.subscribe(None, got.append)
        stamp = struct.pack("<I", 1)
        await radio.push(bytes([17, 0, 0, 0, 0, 0xFF, 0]) + stamp + f"x: {DIRTY}".encode())
        await radio.push(bytes([16, 0, 0, 0]) + KEY[:6] + bytes([0xFF, 0]) + stamp + DIRTY.encode())
        await mc.dispatcher.queue.join()

        out = ""
        for event in got:
            out += await m.process_event_message(mc, event, False)
        contacts = io.StringIO()
        await m.process_cmds(mc, ["lc"], sink=contacts)
        await mc.disconnect()
        return mc, out, contacts.getvalue()

    mc, out, contacts = asyncio.run(run())
    assert mc.channels[0]["channel_name"] == "c]0;x"
    assert out.count(SHOWN) == 2
    for text in (out, contacts):
        assert "\x1b]" not in text and "\x07" not in text and "\x9b" not in text
    assert "\x1b[" in out  # our own colours stay
    assert "n]0;x" in contacts


def test_main_cleans_what_the_radio_sends(monkeypatch):
    async def create_serial(**kwargs):
        mc = MeshCore(Radio())
        await mc.connect()
        created.append(mc)
        return mc

    created = []
    monkeypatch.setattr(m.MeshCore, "create_serial", create_serial)
    assert asyncio.run(m.main(["-s", "fake", "-j", "contacts"])) == 0
    assert [c["adv_name"] for c in created[0].contacts.values()] == ["n]0;x"]


@pytest.mark.parametrize("command,method,reply", [
    ("req_regions", "req_regions_sync", DIRTY),
    ("req_owner", "req_owner_sync", {"name": DIRTY, "owner": DIRTY}),
    ("req_owner_info", "req_owner_info_sync",
     {"name": DIRTY, "owner": DIRTY, "firmware_version": DIRTY}),
])
def test_decoded_replies_are_cleaned(command, method, reply):
    mc = MagicMock()
    mc.ensure_contacts = AsyncMock()
    mc.get_contact_by_name.return_value = {"adv_name": "rpt", "public_key": "05" * 32}
    setattr(mc.commands, method, AsyncMock(return_value=reply))
    out = io.StringIO()
    asyncio.run(m.process_cmds(mc, [command, "rpt"], sink=out))
    assert ONE_LINE in out.getvalue()
    assert "\x1b" not in out.getvalue() and "\x07" not in out.getvalue()


def test_stored_unread_messages_are_cleaned(monkeypatch):
    mc = SimpleNamespace(self_info={"name": "me"})
    d = m.unread_dir(mc)
    m.os.makedirs(d)
    with open(d + "ch0.jsonl", "w") as f:
        f.write(json.dumps({"channel_idx": 0, "text": DIRTY}) + "\n")
    shown = []

    async def show(mc_, ev, json_output):
        shown.append(ev.payload["text"])
        return ""

    monkeypatch.setattr(m, "process_event_message", show)
    show.current, show.focus, show.muted, show.unread = None, False, set(), None
    asyncio.run(m.flush_unread(mc))
    assert shown == [CLEAN]


def test_repeater_console_is_cleaned(capsys):
    ser = MagicMock()
    ser.read.return_value = f"  -> > n{ESC}\x1b[2J\r\n".encode()
    asyncio.run(m.process_repeater_line(ser, "get name"))
    out = capsys.readouterr().out
    assert "n]0;x[2J" in out and "\x1b]" not in out and "\x1b[2J" not in out


def test_names_are_single_line():
    name = "a\n\r\tb"
    assert m.strip_controls({"adv_name": name, "channel_name": name, "name": name,
                             "owner": name, "text": name}) == {
        "adv_name": "ab", "channel_name": "ab", "name": "ab", "owner": "ab", "text": "a\n\tb"}


def test_data_cached_before_install_is_cleaned():
    async def run():
        radio = Radio()
        radio.name = DIRTY
        mc = MeshCore(radio)
        await mc.connect()
        await mc.commands.get_contacts()
        await mc.dispatcher.queue.join()
        await asyncio.sleep(0)
        mc.pending_contacts["06"] = {"adv_name": DIRTY}
        m.strip_received_controls(mc)
        await mc.disconnect()
        return mc

    mc = asyncio.run(run())
    assert mc.self_info["name"] == ONE_LINE
    assert [c["adv_name"] for c in mc.contacts.values()] == ["n]0;x"]
    assert mc.pending_contacts["06"]["adv_name"] == ONE_LINE


def test_connected_line_is_cleaned(monkeypatch, caplog):
    async def create_serial(**kwargs):
        radio = Radio()
        radio.name = DIRTY
        mc = MeshCore(radio)
        await mc.connect()
        return mc

    monkeypatch.setattr(m.MeshCore, "create_serial", create_serial)
    with caplog.at_level("INFO", logger="meshcore"):
        assert asyncio.run(m.main(["-s", "fake", "contacts"])) == 0
    assert f"Connected to {ONE_LINE}" in caplog.text
    assert "\x1b]" not in caplog.text


@pytest.mark.parametrize("payload", [
    {"type": "CHAN", "channel_idx": 0, "path_len": 0, "text": "a: hi\nPublic (0): b: fake"},
    {"type": "PRIV", "pubkey_prefix": "05" * 6, "path_len": 0, "txt_type": 0,
     "text": "hi\nrpt (0): fake"},
], ids=["channel", "private"])
def test_message_cannot_fake_a_new_line(payload):
    mc = MagicMock()
    mc.ensure_contacts = AsyncMock()
    mc.get_contact_by_key_prefix.return_value = None
    mc.channels = []
    event = SimpleNamespace(type=None, payload=dict(payload))
    out = asyncio.run(m.process_event_message(mc, event, False))
    assert all(line.startswith("    ") for line in out.rstrip("\n").split("\n")[1:])
    assert len(out.rstrip("\n").split("\n")) == 2
    as_json = asyncio.run(m.process_event_message(mc, event, True))
    assert json.loads(as_json)["text"] == payload["text"]
