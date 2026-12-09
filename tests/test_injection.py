import asyncio
import io
import json
import sys
from unittest.mock import AsyncMock, MagicMock

import pytest

from meshcore_cli import meshcore_cli as m


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(m, "ALIASES", {})
    monkeypatch.setattr(m, "set_scope", AsyncMock(return_value="*"))


def run(line, contact=None, mc=None):
    out = io.StringIO()

    async def go():
        await m.process_redirected_line(mc or MagicMock(), line, contact, sink=out)
        await asyncio.sleep(0.3)  # let a wrongly spawned handler run
    asyncio.run(go())
    return out.getvalue()


def output_of(value):
    """Return a `<|` prefix whose command prints value."""
    open("value", "w").write(value)
    return f"""<|"{sys.executable} -c 'print(open(\\"value\\").read())'" """


@pytest.mark.parametrize("template,value", [
    ('echo "{}"', 'x" $$handler_attach msgs "touch pwned'),
    ('echo "{}"', 'x" | $$handler_attach msgs "touch pwned'),
    ('echo {}', 'x | $$handler_attach msgs "touch pwned"'),
    ('{}', '|"touch pwned" help'),
    ('{}', '>pwned help'),
    ('apply_to all "{}"', 'x'),
])
def test_output_is_not_parsed(tmp_path, template, value):
    mc = MagicMock()
    mc.ensure_contacts = AsyncMock()
    mc.contacts = {}
    run(output_of(value) + template, mc=mc)
    assert not (tmp_path / "pwned").exists()


def test_output_is_printed_verbatim():
    value = '{\n    "bat": "a | b"\n}'
    assert run(output_of(value) + 'echo "{}"') == value + "\n"


def test_contact_name_is_not_parsed():
    name = 'x" | $$echo INJECTED'
    m.ALIASES["hi"] = '$$echo "hello {c}"'
    assert run("@hi", {"type": 1, "adv_name": name}) == f"hello {name}\n"


def test_message_gets_real_value():
    mc = MagicMock()
    mc.commands.send_msg_with_retry = AsyncMock(return_value=None)
    run(output_of('a | b "c"') + "{}", {"type": 1, "adv_name": "bob"}, mc)
    assert mc.commands.send_msg_with_retry.call_args.args[1] == 'a | b "c"'


def test_timer_keeps_value_protected(monkeypatch):
    monkeypatch.setattr(m, "TIMERS", {})
    monkeypatch.setattr(m.set_scope, "current_scope", "", raising=False)
    value = 'x" | $$echo INJECTED'
    listing = run(output_of(value) + 'timer 60 "echo {}" | timers')
    timer = next(iter(m.TIMERS.values()))
    assert "INJECTED" not in timer["cmd"]
    assert m.expand(timer["cmd"]) == f"echo {value}"
    assert json.dumps(f"echo {value}") in listing


def test_one_field_per_placeholder():
    assert run(output_of("a b") + "echo {} | echo x") == "a b\nx\n"
    assert run(output_of("a b") + 'echo "{1}-{0}"') == "b-a\n"


def test_add_channel_gets_two_arguments(monkeypatch):
    set_channel = AsyncMock()
    monkeypatch.setattr(m, "set_channel", set_channel)
    key = "00112233445566778899aabbccddeeff"
    run(output_of(f"test {key}") + "add_channel {} {}")
    assert set_channel.call_args.args[2:] == ("test", bytes.fromhex(key))


@pytest.mark.parametrize("value", ["onlyname", "name key reboot"])
def test_bad_output_adds_no_channel(monkeypatch, value):
    set_channel = AsyncMock()
    monkeypatch.setattr(m, "set_channel", set_channel)
    run(output_of(value) + "add_channel {} {}")
    set_channel.assert_not_called()


def test_several_names():
    assert run(output_of("a b") + 'echo "{q}-{p}"').strip() == "{q}-{p}"
    line = output_of("a b").replace("<|", "<p,q|", 1)
    assert run(line + 'echo "{q}-{p}"') == "b-a\n"


@pytest.mark.parametrize("prefix,value,expected", [
    ("<p,q|", "a b  c", "[a][b  c]"),
    ("<p,q;,|", "a b,c,d", "[a b][c,d]"),
    ("<p,q;;|", "a;b", "[a][b]"),
    ("<p,q;::|", "a::b", "[a][b]"),
    ("<p,q; |", "a  b", "[a][ b]"),
    ("<p,q;,|", ",b", "[][b]"),
    ("<p,q|", "a", ""),
    ("<p,q;,|", "a b", ""),
])
def test_separator(prefix, value, expected):
    line = output_of(value).replace("<|", prefix, 1)
    out = run(line + 'echo "[{p}][{q}]"')
    assert out == (expected + "\n" if expected else "")


def test_separator_with_positional_placeholders():
    line = output_of("a,b").replace("<|", "<;,|", 1)
    assert run(line + 'echo "{1}{0}"') == "ba\n"


@pytest.mark.parametrize("has_cli", [False, True])
@pytest.mark.parametrize("template", [
    "add_channel {p} {q}", "{q}", '"{q}"', ".{q}", "$${q}", "/{q}",
    "echo x {q}",
])
def test_value_is_never_a_command(monkeypatch, template, has_cli):
    monkeypatch.setattr(m, "set_channel", AsyncMock())
    monkeypatch.setattr(m, "HAS_CLI_CMD", has_cli)
    mc = MagicMock()
    mc.ensure_contacts = AsyncMock()
    mc.get_contact_by_name.return_value = None
    mc.channels = []
    mc.commands.reboot = AsyncMock()
    mc.commands.run_cli_command = AsyncMock()
    line = output_of("#x reboot").replace("<|", "<p,q|", 1)
    run(line + template, mc=mc)
    mc.commands.reboot.assert_not_called()
    for call in mc.commands.run_cli_command.call_args_list:
        assert not call.args[0].lstrip(".$/").startswith("reboot")


@pytest.mark.parametrize("template", ["|{} help", 'handler_attach msgs "{}"'])
def test_value_is_never_a_program(tmp_path, template):
    (tmp_path / "prog").write_text("#!/bin/sh\ntouch pwned\n")
    (tmp_path / "prog").chmod(0o755)
    run(output_of("./prog") + template)
    assert not (tmp_path / "pwned").exists()


@pytest.mark.parametrize("template", [":{}", "cli {}"])
def test_explicit_cli_runs_value(template):
    mc = MagicMock()
    mc.commands.run_cli_command = AsyncMock()
    mc.commands.run_cli_command.return_value.payload = {"text": "ok"}
    assert run(output_of("reboot") + template, mc=mc) == "ok\n"
    mc.commands.run_cli_command.assert_called_once_with("reboot")
