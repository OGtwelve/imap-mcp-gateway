import asyncio
import sys

import pytest
from mcp import StdioServerParameters

from mail_mcp import engine as engine_module
from mail_mcp.engine import EngineError, ImapEngine

# An engine that answers the tool call only once it is being stopped, or right before it exits by itself.
LATE = """
import json, sys
def reply(id, result):
    print(json.dumps({"jsonrpc": "2.0", "id": id, "result": result}), flush=True)
call = None
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        reply(message["id"], {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {},
                              "serverInfo": {"name": "late", "version": "1"}})
    elif message.get("method") == "tools/list":
        reply(message["id"], {"tools": []})
    elif message.get("method") == "tools/call":
        call = message["id"]
        if MODE == "crash":
            sys.exit(1)
        if MODE == "twice":
            reply(call, {"content": [], "structuredContent": {"total": 7}})
if call is not None:
    reply(call, {"content": [], "structuredContent": {"total": 0}})
"""


def late_engine(tmp_path, mode):
    engine = ImapEngine(tmp_path)
    engine._params = StdioServerParameters(command=sys.executable, args=["-c", f"MODE = {mode!r}\n{LATE}"])
    return engine


def test_a_cancelled_call_ends_as_cancelled(tmp_path):
    async def cancel():
        task = asyncio.create_task(late_engine(tmp_path, "late").call("list_mailboxes", {}))
        await asyncio.sleep(1.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())


def test_a_timeout_is_reported_as_one(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_module, "CALL_TIMEOUT", 1.5)
    with pytest.raises(EngineError, match="in time"):
        asyncio.run(late_engine(tmp_path, "late").call("list_mailboxes", {}))


def test_an_answer_is_kept_when_stopping_the_engine_fails(tmp_path):
    assert asyncio.run(late_engine(tmp_path, "twice").call("list_mailboxes", {})) == {"total": 7}


def test_a_crash_is_reported(tmp_path):
    with pytest.raises(EngineError):
        asyncio.run(late_engine(tmp_path, "crash").call("list_mailboxes", {}))
