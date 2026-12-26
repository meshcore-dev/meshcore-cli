import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from meshcore_cli import meshcore_cli as m


def run_owner_info(result, json_output=False, command="req_owner_info",
                   contact=None, found=True):
    if contact is None:
        contact = {"adv_name": "rep", "timeout": 1}
    mc = MagicMock()
    mc.ensure_contacts = AsyncMock()
    mc.get_contact_by_name.return_value = contact if found else None
    mc.commands.req_owner_info_sync = AsyncMock(return_value=result)
    _, out = asyncio.run(
        m.next_cmd(mc, [command, "rep"], json_output=json_output)
    )
    if found:
        timeout = contact.get("timeout", 0)
        mc.commands.req_owner_info_sync.assert_awaited_once_with(contact, timeout)
    else:
        mc.commands.req_owner_info_sync.assert_not_awaited()
    return out


def test_req_owner_info_text():
    result = {
        "firmware_version": "1.19.0",
        "name": "rep",
        "owner": "Alice",
    }
    assert run_owner_info(result) == "rep runs firmware 1.19.0, owned by Alice\n"


def test_req_owner_info_alias():
    result = {
        "firmware_version": "1.19.0",
        "name": "rep",
        "owner": "Alice",
    }
    assert run_owner_info(result, command="roi") == (
        "rep runs firmware 1.19.0, owned by Alice\n"
    )


def test_req_owner_info_without_owner():
    result = {
        "firmware_version": "1.19.0",
        "name": "rep",
        "owner": "",
    }
    assert run_owner_info(result) == "rep runs firmware 1.19.0\n"


def test_req_owner_info_json():
    result = {
        "firmware_version": "1.19.0",
        "name": "rep",
        "owner": "Alice",
    }
    assert json.loads(run_owner_info(result, json_output=True)) == result


def test_req_owner_info_default_timeout():
    contact = {"adv_name": "rep"}
    result = {
        "firmware_version": "1.19.0",
        "name": "rep",
        "owner": "",
    }
    assert run_owner_info(result, contact=contact) == (
        "rep runs firmware 1.19.0\n"
    )


@pytest.mark.parametrize("command", ["req_owner_info", "roi"])
@pytest.mark.parametrize("json_output", [False, True])
def test_req_owner_info_unknown_contact(command, json_output):
    out = run_owner_info(None, json_output=json_output, command=command,
                         found=False)
    if json_output:
        assert json.loads(out) == {"error": "unknown contact"}
    else:
        assert out == "Unknown contact rep\n"


@pytest.mark.parametrize("json_output", [False, True])
def test_req_owner_info_error(json_output):
    out = run_owner_info(None, json_output=json_output)
    if json_output:
        assert json.loads(out) == {"error": "Getting data"}
    else:
        assert out == "Error getting data\n"
