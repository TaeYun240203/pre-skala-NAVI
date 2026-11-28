import asyncio
import io
import json
from contextlib import asynccontextmanager

import pytest
import wire
from channel import Channel

pytestmark = pytest.mark.anyio


@asynccontextmanager
async def _channel(writer=None):
    reader = asyncio.StreamReader()
    output = writer if writer is not None else io.BytesIO()
    channel = Channel(reader, output)
    channel.start()
    try:
        yield channel, reader, output
    finally:
        await channel.close()


def _messages(output):
    return [json.loads(line) for line in output.getvalue().splitlines()]


async def _ask(channel, timeout_s=1):
    task = asyncio.create_task(channel.ask("shell", "ls", "c_1", timeout_s=timeout_s))
    await asyncio.sleep(0)
    return task


def _reply(reader, id="a1", allow=True):
    reader.feed_data(wire.encode_line({"type": "approve_reply", "id": id, "allow": allow}))


async def test_p1_allow():
    async with _channel() as (channel, reader, output):
        request = await _ask(channel)
        assert _messages(output) == [wire.approve_request("a1", "shell", "ls")]
        _reply(reader)
        assert await request == "allow"


async def test_p2_deny():
    async with _channel() as (channel, reader, _):
        request = await _ask(channel)
        _reply(reader, allow=False)
        assert await request == "deny"


async def test_p3_timeout_cancels_card_and_late_reply_is_ignored():
    async with _channel() as (channel, reader, output):
        request = await _ask(channel, timeout_s=0.2)
        assert await request == "timeout"
        assert _messages(output)[1:] == [wire.approve_cancel("a1")]
        next_request = await _ask(channel)
        _reply(reader)
        await asyncio.sleep(0)
        assert not next_request.done()
        _reply(reader, "a2", allow=False)
        assert await next_request == "deny"


async def test_p4_task_cancel_is_forwarded():
    async with _channel() as (channel, _, output):
        request = await _ask(channel)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        assert _messages(output)[1:] == [wire.approve_cancel("a1")]


async def test_p5_invalid_replies_are_ignored(capsys):
    async with _channel() as (channel, reader, _):
        request = await _ask(channel)
        _reply(reader, "a2")
        _reply(reader, allow="true")
        reader.feed_data(b"broken\n\n" + b"x" * 65_537 + b"\n")
        await asyncio.sleep(0)
        assert not request.done()
        _reply(reader, allow=False)
        assert await request == "deny"
    logs = capsys.readouterr().err
    assert "dropped bytes=6" in logs
    assert "dropped bytes=65537" in logs
    assert "broken" not in logs


async def test_p6_eof():
    async with _channel() as (channel, reader, output):
        request = await _ask(channel)
        reader.feed_eof()
        await asyncio.wait_for(channel.closed.wait(), 1)
        assert await request == "cancelled"
        assert _messages(output) == [wire.approve_request("a1", "shell", "ls")]


async def test_p7_distinct_connection_states():
    async with _channel() as (channel, _, output):
        for connected in (True, True, False):
            channel.set_connected(connected)
        assert _messages(output) == [wire.state(True), wire.state(False)]


async def test_p8_distinct_approval_ids():
    async with _channel() as (channel, reader, output):
        for id in ("a1", "a2"):
            request = await _ask(channel)
            _reply(reader, id)
            assert await request == "allow"
        assert [message["id"] for message in _messages(output)] == ["a1", "a2"]


async def test_p9_broken_stdout_closes_channel():
    class BrokenWriter(io.BytesIO):
        def write(self, _):
            raise BrokenPipeError

    async with _channel(BrokenWriter()) as (channel, _, _):
        request = await _ask(channel)
        assert await request == "cancelled"
        assert channel.closed.is_set()
