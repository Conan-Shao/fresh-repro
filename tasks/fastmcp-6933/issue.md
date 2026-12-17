# EventStore replays unset fields as nulls, so a resumed stream sends "params": null

### What happened?

`EventStore` replays messages with `null` for every field the original message left unset. The streamable HTTP transport sends events with `model_dump_json(by_alias=True, exclude_unset=True)`, but `EventStore.store_event` stores `message.model_dump(mode="json", by_alias=True)`, with no `exclude_unset`. So after a client resumes a stream with `Last-Event-ID`, a parameterless notification such as `notifications/tools/list_changed` comes back as `"params": null`, which the live stream never sent. JSON-RPC 2.0 requires `params`, when present, to be an object or array, and MCP marks it optional, not nullable. Errors are replayed with `"data": null` too.

### Example Code

```python
import asyncio

from mcp_types import ErrorData, JSONRPCError, JSONRPCNotification

from fastmcp.server.event_store import EventStore


async def main():
    store = EventStore()
    sent = [
        JSONRPCNotification(jsonrpc="2.0", method="notifications/tools/list_changed"),
        JSONRPCError(jsonrpc="2.0", id=1, error=ErrorData(code=-32000, message="boom")),
    ]
    priming = await store.store_event("s1", None)
    for message in sent:
        await store.store_event("s1", message)

    replayed = []

    async def callback(event):
        replayed.append(event.message)

    await store.replay_events_after(priming, callback)
    for live, again in zip(sent, replayed):
        # serialized the way the streamable HTTP transport writes events
        print("live    :", live.model_dump_json(by_alias=True, exclude_unset=True))
        print("replayed:", again.model_dump_json(by_alias=True, exclude_unset=True))


asyncio.run(main())
# live    : {"jsonrpc":"2.0","method":"notifications/tools/list_changed"}
# replayed: {"jsonrpc":"2.0","method":"notifications/tools/list_changed","params":null}
# live    : {"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"boom"}}
# replayed: {"jsonrpc":"2.0","id":1,"error":{"code":-32000,"message":"boom","data":null}}
```

### Version Information

```Text
FastMCP version:                                 main at 4c6ae95e
MCP version:                                                   2.3.0
Python version:                                               3.12.5
Platform:                               macOS-26.6.2-arm64-arm-64bit
```

🤖 Generated with Claude Code. I have a fix with tests ready and will open a PR for it.
