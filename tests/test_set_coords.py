import asyncio
import io
from unittest.mock import AsyncMock, MagicMock

import pytest
from meshcore import EventType

from meshcore_cli import meshcore_cli as m


@pytest.mark.parametrize("cmds, expected", [
    (["set", "lat", "52.5", "set", "lon", "13.4"], (52.5, 13.4)),
    (["set", "lon", "13.4", "set", "lat", "52.5"], (52.5, 13.4)),
    (["set", "coords", "1.5,2.5", "set", "lat", "52.5"], (52.5, 2.5)),
])
def test_set_coords_keeps_the_half_set_before(cmds, expected):
    mc = MagicMock()
    mc.self_info = {"adv_lat": 0.0, "adv_lon": 0.0}
    mc.commands.set_coords = AsyncMock(
        return_value=MagicMock(type=EventType.OK, payload={})
    )

    asyncio.run(m.process_cmds(mc, cmds, sink=io.StringIO()))

    assert mc.commands.set_coords.await_args.args == expected
