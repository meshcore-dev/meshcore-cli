import asyncio
import runpy
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from meshcore_cli import meshcore_cli as m


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(m, "ALIASES", {})
    monkeypatch.setattr(m, "MCCLI_ADDRESS", str(tmp_path / "default_address"))
    monkeypatch.setattr(m, "MCCLI_CONFIG_DIR", str(tmp_path / "config") + "/")
    monkeypatch.setattr(m, "MCCLI_INIT_SCRIPT", str(tmp_path / "init"))
    monkeypatch.setattr(m, "MCCLI_SCOPES_FILE", str(tmp_path / "scopes"))


def test_help_and_version_exit_zero(monkeypatch):
    monkeypatch.setattr(m, "usage", MagicMock())
    assert asyncio.run(m.main(["-h"])) == 0
    assert asyncio.run(m.main(["-v"])) == 0


def test_bad_option_exits_nonzero(monkeypatch):
    monkeypatch.setattr(m, "command_usage", MagicMock())
    assert asyncio.run(m.main(["--not-an-option"])) == 1


def test_ble_device_not_found_exits_nonzero(monkeypatch):
    scanner = SimpleNamespace(discover=AsyncMock(return_value=[]))
    monkeypatch.setattr(m, "BleakScanner", scanner, raising=False)
    monkeypatch.setattr(m, "BLEAK_AVAILABLE", True)
    assert asyncio.run(m.main(["-a", "INCORRECT-ADDR", "lc"])) == 1
    assert scanner.discover.await_count == 1


def test_ble_connection_retry_not_found_exits_nonzero(monkeypatch):
    scanner = SimpleNamespace(discover=AsyncMock(return_value=[]))
    monkeypatch.setattr(m, "BleakScanner", scanner, raising=False)
    monkeypatch.setattr(m, "BLEAK_AVAILABLE", True)
    monkeypatch.setattr(
        m.MeshCore, "create_ble", AsyncMock(side_effect=ConnectionError("refused"))
    )
    assert asyncio.run(m.main(["-a", "00:11:22:33:44:55", "lc"])) == 1
    assert scanner.discover.await_count == 1


def test_tcp_connection_failure_exits_nonzero(monkeypatch):
    monkeypatch.setattr(
        m.MeshCore, "create_tcp", AsyncMock(side_effect=Exception("refused"))
    )
    assert asyncio.run(m.main(["-t", "192.0.2.1", "lc"])) == 1


def test_device_query_failure_exits_nonzero(monkeypatch):
    mc = MagicMock()
    mc.commands.send_device_query = AsyncMock(
        return_value=SimpleNamespace(type=m.EventType.ERROR)
    )
    monkeypatch.setattr(
        m.MeshCore, "create_serial", AsyncMock(return_value=mc)
    )
    assert asyncio.run(m.main(["-s", "/dev/ttyUSB0", "-q", "lc"])) == 1


@pytest.mark.parametrize("command_ok,expected", [(True, 0), (False, 1)])
def test_command_result_controls_exit_code(monkeypatch, command_ok, expected):
    mc = MagicMock()
    mc.self_info = {"name": "test"}
    mc.commands.send_device_query = AsyncMock(
        return_value=SimpleNamespace(
            type=object(), payload={"fw ver": 13, "ver": "test"}
        )
    )
    monkeypatch.setattr(
        m.MeshCore, "create_serial", AsyncMock(return_value=mc)
    )
    monkeypatch.setattr(m, "process_cmds", AsyncMock(return_value=command_ok))
    assert asyncio.run(m.main(["-s", "/dev/ttyUSB0", "-q", "lc"])) == expected


def test_cli_returns_main_exit_code(monkeypatch):
    monkeypatch.setattr(m, "main", AsyncMock(return_value=1))
    monkeypatch.setattr(m.sys, "argv", ["meshcli", "lc"])
    assert m.cli() == 1


def test_cli_returns_nonzero_on_unexpected_exception(monkeypatch, capsys):
    monkeypatch.setattr(m, "main", AsyncMock(side_effect=RuntimeError("boom")))
    monkeypatch.setattr(m.sys, "argv", ["meshcli", "lc"])
    assert m.cli() == 1
    assert "Error: boom" in capsys.readouterr().out


def test_cli_returns_130_on_keyboard_interrupt(monkeypatch, capsys):
    monkeypatch.setattr(m, "main", AsyncMock(side_effect=KeyboardInterrupt))
    monkeypatch.setattr(m.sys, "argv", ["meshcli", "lc"])
    assert m.cli() == 130
    assert "Exited cleanly" in capsys.readouterr().out


@pytest.mark.parametrize("status", [0, 1, 130])
def test_python_m_propagates_cli_exit_code(monkeypatch, status):
    monkeypatch.setattr(m, "cli", lambda: status)
    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("meshcore_cli", run_name="__main__")
    assert exc_info.value.code == status
