import asyncio
import io
import os
import stat
import struct
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest
from meshcore import MeshCore

from meshcore_cli import meshcore_cli as m

KEY = bytes.fromhex("05" * 32)
CONTACT = {"public_key": KEY.hex(), "adv_name": "rpt", "type": 2, "flags": 0,
           "out_path": "", "out_path_len": -1, "out_path_hash_mode": 0}


class Radio:
    """ fake companion radio that accepts one password """
    def set_reader(self, reader):
        self.reader = reader

    def set_disconnect_callback(self, callback):
        pass

    async def connect(self):
        return "fake"

    async def disconnect(self):
        pass

    async def send(self, data):
        asyncio.get_running_loop().create_task(self.reply(bytes(data)))

    async def reply(self, d):
        push = lambda frame: self.reader.handle_rx(bytearray(frame))
        if d[0] == 1:
            await push(bytes([5, 1, 22, 22]) + bytes(44)
                       + struct.pack("<II", 869525, 250000) + bytes([11, 5]) + b"me")
        elif d[0] == 26: # login: sent, then success only for the right password
            await push(bytes([6, 0]) + d[1:5] + struct.pack("<I", 100))
            if d[33:] == b"right":
                await asyncio.sleep(0.01)
                await push(bytes([0x85, 1]) + d[1:7])


@pytest.fixture(autouse=True)
def config(monkeypatch, tmp_path):
    monkeypatch.setattr(m, "MCCLI_CONFIG_DIR", str(tmp_path) + "/")
    return tmp_path / (KEY.hex() + ".pass")


def login(monkeypatch, typed):
    session = MagicMock()
    session.prompt_async = AsyncMock(return_value=typed)
    monkeypatch.setattr(m, "PromptSession", MagicMock(return_value=session))

    async def run():
        mc = MeshCore(Radio())
        await mc.connect()
        mc._contacts = {CONTACT["public_key"]: CONTACT}
        mc.ensure_contacts = AsyncMock()
        out = io.StringIO()
        await m.process_contact_chat_line(mc, CONTACT, "login", sink=out)
        await mc.disconnect()
        return out.getvalue()

    return asyncio.run(run())


def test_working_password_is_saved(monkeypatch, config):
    assert "Login success" in login(monkeypatch, "right")
    assert config.read_text() == "right"


@pytest.mark.skipif(sys.platform == "win32", reason="no POSIX permissions")
@pytest.mark.parametrize("existing", [False, True])
def test_password_file_is_private(monkeypatch, config, existing):
    if existing: # an empty file left with default permissions
        config.touch()
        config.chmod(0o644)
    old = os.umask(0o022)
    try:
        login(monkeypatch, "right")
    finally:
        os.umask(old)
    assert stat.S_IMODE(config.stat().st_mode) == 0o600


def test_failed_password_is_not_saved(monkeypatch, config):
    assert "Login failed" in login(monkeypatch, "wrong")
    assert not config.exists()


@pytest.mark.skipif(sys.platform == "win32", reason="no POSIX permissions")
def test_stored_password_file_is_made_private(monkeypatch, config):
    config.write_text("right")
    config.chmod(0o644)
    assert "Login success" in login(monkeypatch, "not asked")
    assert stat.S_IMODE(config.stat().st_mode) == 0o600


def test_stored_password_is_used_when_chmod_fails(monkeypatch, config):
    config.write_text("right")
    monkeypatch.setattr(m.os, "chmod", MagicMock(side_effect=PermissionError))
    assert "Login success" in login(monkeypatch, "not asked")


def test_login_uses_the_full_key(monkeypatch):
    process_cmds = AsyncMock()
    monkeypatch.setattr(m, "process_cmds", process_cmds)
    login(monkeypatch, "right")
    assert process_cmds.await_args.args[1] == ["login", CONTACT["public_key"], "right"]
