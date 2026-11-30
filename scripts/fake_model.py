"""照脚本回话的假模型服务，录 DSH、OpenCode 的真实日志用（任务 2.2，不调真模型）。

    python scripts/fake_model.py serve --episode ep.json --log requests.jsonl --port-file port.txt

同一个端口两种接口都能答：
- Anthropic Messages 流式（DSH：DEEPSEEK_BASE_URL=http://127.0.0.1:<端口>/anthropic，
  请求发到 /anthropic/v1/messages）
- OpenAI 兼容的 chat completions 流式（OpenCode：provider.deepseek.options.baseURL 指到
  http://127.0.0.1:<端口>/v1，请求发到 /v1/chat/completions）

一集（episode）是按顺序回的几轮（turn），第 n 个模型请求拿第 n 轮。每轮可以有：

    {"thinking": "...",          # 思考：Anthropic 的 thinking 块，OpenAI 的 reasoning_content
     "text": "...",              # 说的话
     "tools": [{"name": "bash", "input": {...}}],  # 工具调用；input 是字符串时原样当参数发，
                                 # 带 "offered": false 的不查工具名（故意调没有的工具）
     "usage": {"input": 1000, "cache_read": 400, "output": 50, "reasoning": 20},
     "stall": true,              # 发到一半停住不动，等 harness 被杀（超时那集）
     "status": 429, "error": {}, # 不回流，回这个 HTTP 状态码和错误体（基础设施错误那集）
     "sticky": true,             # 这一轮不用掉，后面的请求一直拿它（harness 自己重试）
     "track": "sub1"}            # 给哪个会话（见下），默认 main

usage 里 input 不含缓存命中，output 含推理，reasoning 是其中推理的部分。

DSH 的子 agent 和父会话并行（subagent 工具立刻返回，子 agent 在后台跑），请求的先后不定，所以按
会话分轨：请求头 x-deepseek-harness-session-id 第一次见到的会话是 main，之后新出现的依次是
sub1、sub2……，每轨按自己的顺序拿轮。脚本里没写 track 的全在 main，所有请求都按先后拿
（OpenCode 的 task 工具等子 agent 做完才返回，顺序是定的）。

用量报成 DeepSeek 两种接口的样子：
- Anthropic：input_tokens（不含命中）、cache_read_input_tokens、output_tokens
- OpenAI：prompt_tokens（含命中）、prompt_cache_hit_tokens、prompt_cache_miss_tokens、
  completion_tokens（含推理）、completion_tokens_details.reasoning_tokens
DeepSeek 真接口是不是
这么报，要在云主机上对（docs/1.2-dsh.md、docs/1.3-opencode.md）。

脚本里的工具名要在请求的 tools 列表里，不在的话这一轮改回一句 SCRIPT ERROR（日志里记 error），
这一集就算录坏了。轮数用完以后的请求回一句 SCRIPT EXHAUSTED，也记 error。每个请求一行写进
--log：时间、路径、请求头（去掉 key）、请求体、回的是第几轮。

只用标准库。录 fixtures 的步骤见 scripts/record_fixtures.py。
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MODEL = "deepseek-flash"
SECRET_HEADERS = frozenset({"authorization", "x-api-key", "api-key"})


def tool_names(path: str, body: dict) -> list[str]:
    """请求里给模型的工具名，按顺序。"""
    out = []
    for tool in body.get("tools") or []:
        if path.endswith("/messages"):
            out.append(str(tool.get("name")))
        else:
            out.append(str((tool.get("function") or {}).get("name")))
    return out


def _arguments(call: dict) -> str:
    raw = call.get("input", {})
    return raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)


def anthropic_events(turn: dict, index: int) -> list[tuple[str, dict]]:
    """一轮回复的 Anthropic 流式事件 (event, data)。stall 的话只到第一块的开头。"""
    usage = turn.get("usage") or {}
    first = {
        "input_tokens": usage.get("input", 0),
        "cache_read_input_tokens": usage.get("cache_read", 0),
        "cache_creation_input_tokens": 0,
        "output_tokens": 0,
    }
    events: list[tuple[str, dict]] = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": f"msg_fake_{index:04d}",
                    "type": "message",
                    "role": "assistant",
                    "model": MODEL,
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": first,
                },
            },
        )
    ]
    blocks: list[tuple[dict, list[dict]]] = []
    if turn.get("thinking"):
        blocks.append(
            (
                {"type": "thinking", "thinking": "", "signature": ""},
                [
                    {"type": "thinking_delta", "thinking": turn["thinking"]},
                    {"type": "signature_delta", "signature": f"fake-signature-{index}"},
                ],
            )
        )
    if turn.get("text"):
        blocks.append(
            ({"type": "text", "text": ""}, [{"type": "text_delta", "text": turn["text"]}])
        )
    for k, call in enumerate(turn.get("tools") or []):
        blocks.append(
            (
                {
                    "type": "tool_use",
                    "id": f"toolu_fake_{index:04d}_{k}",
                    "name": call["name"],
                    "input": {},
                },
                [{"type": "input_json_delta", "partial_json": _arguments(call)}],
            )
        )
    for i, (start, deltas) in enumerate(blocks):
        begin = {"type": "content_block_start", "index": i, "content_block": start}
        events.append(("content_block_start", begin))
        if turn.get("stall"):
            return events
        for delta in deltas:
            events.append(
                ("content_block_delta", {"type": "content_block_delta", "index": i, "delta": delta})
            )
        events.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
    events.append(
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {
                    "stop_reason": "tool_use" if turn.get("tools") else "end_turn",
                    "stop_sequence": None,
                },
                "usage": {**first, "output_tokens": usage.get("output", 0)},
            },
        )
    )
    events.append(("message_stop", {"type": "message_stop"}))
    return events


def openai_chunks(turn: dict, index: int) -> list[dict]:
    """一轮回复的 OpenAI 流式块。stall 的话只到第一块。"""
    usage = turn.get("usage") or {}
    head = {
        "id": f"chatcmpl-fake-{index:04d}",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": MODEL,
    }

    def chunk(delta: dict, finish: str | None = None) -> dict:
        return {**head, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

    chunks = [chunk({"role": "assistant", "content": ""})]
    if turn.get("thinking"):
        chunks.append(chunk({"reasoning_content": turn["thinking"]}))
    if turn.get("stall"):
        return chunks
    if turn.get("text"):
        chunks.append(chunk({"content": turn["text"]}))
    for k, call in enumerate(turn.get("tools") or []):
        chunks.append(
            chunk(
                {
                    "tool_calls": [
                        {
                            "index": k,
                            "id": f"call_fake_{index:04d}_{k}",
                            "type": "function",
                            "function": {"name": call["name"], "arguments": _arguments(call)},
                        }
                    ]
                }
            )
        )
    chunks.append(chunk({}, "tool_calls" if turn.get("tools") else "stop"))
    hit, miss = usage.get("cache_read", 0), usage.get("input", 0)
    output, reasoning = usage.get("output", 0), usage.get("reasoning", 0)
    reported = {
        "prompt_tokens": hit + miss,
        "completion_tokens": output,
        "total_tokens": hit + miss + output,
        "prompt_cache_hit_tokens": hit,
        "prompt_cache_miss_tokens": miss,
        "prompt_tokens_details": {"cached_tokens": hit},
        "completion_tokens_details": {"reasoning_tokens": reasoning},
    }
    # usage.omit：不报哪几项，看 harness 认哪个字段（比如只报 DeepSeek 的 prompt_cache_hit_tokens）
    for key in usage.get("omit", []):
        reported.pop(key, None)
    chunks.append({**head, "choices": [], "usage": reported})
    return chunks


class Script:
    """一集的几轮，按请求的先后发出去；记下每个请求。"""

    def __init__(self, turns: list[dict], log: Path | None) -> None:
        self.turns = turns
        self.log = log
        self.requests = 0
        self.tracked = any(t.get("track", "main") != "main" for t in turns)
        self.sessions: dict[str, str] = {}  # 会话 id -> 轨
        self.taken: dict[str, int] = {}  # 轨 -> 这一轨用掉了几轮
        self.lock = threading.Lock()
        self.stop = threading.Event()

    def _track(self, headers: dict) -> str:
        if not self.tracked:
            return "main"
        lower = {k.lower(): v for k, v in headers.items()}
        session = lower.get("x-deepseek-harness-session-id", "")
        if session not in self.sessions:
            self.sessions[session] = f"sub{len(self.sessions)}" if self.sessions else "main"
        return self.sessions[session]

    def take(self, path: str, headers: dict, body: dict) -> tuple[int, dict]:
        """(请求的序号, 回哪一轮)。"""
        with self.lock:
            index = self.requests
            self.requests += 1
            track = self._track(headers)
            offered = tool_names(path, body)
            turns = [t for t in self.turns if t.get("track", "main") == track]
            position = self.taken.get(track, 0)
            if position < len(turns):
                turn = turns[position]
                if not turn.get("sticky"):
                    self.taken[track] = position + 1
                missing = [
                    c["name"]
                    for c in turn.get("tools") or []
                    if c["name"] not in offered and c.get("offered", True)
                ]
                error = f"tools not offered: {missing}" if missing else ""
            else:
                turn, error = {}, f"script exhausted on track {track}"
            if error:
                turn = {"text": f"SCRIPT ERROR: {error}", "usage": {"input": 1, "output": 1}}
            if self.log is not None:
                record = {
                    "time": time.time(),
                    "request": index,
                    "track": track,
                    "turn": position,
                    "path": path,
                    "headers": {
                        k: v for k, v in headers.items() if k.lower() not in SECRET_HEADERS
                    },
                    "tools": offered,
                    "body": body,
                    **({"error": error} if error else {}),
                }
                with self.log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(record, ensure_ascii=False) + "\n")
            return index, turn


def make_handler(script: Script) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            pass

        def _send(self, data: bytes) -> bool:
            try:
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                self.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError):
                return False

        def _json(self, status: int, obj: dict) -> None:
            data = json.dumps(obj).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._json(404, {"error": {"message": f"fake model: no GET {self.path}"}})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw or b"{}")
            except json.JSONDecodeError:
                body = {"raw": raw.decode(errors="replace")}
            path = self.path.split("?")[0]
            anthropic = path.endswith("/v1/messages")
            if not anthropic and not path.endswith("/chat/completions"):
                self._json(404, {"error": {"message": f"fake model: no POST {path}"}})
                return
            index, turn = script.take(path, dict(self.headers), body)
            if turn.get("status"):
                self._json(int(turn["status"]), turn.get("error") or {})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            if anthropic:
                frames = [
                    f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                    for name, data in anthropic_events(turn, index)
                ]
            else:
                frames = [
                    f"data: {json.dumps(c, ensure_ascii=False)}\n\n"
                    for c in openai_chunks(turn, index)
                ]
                if not turn.get("stall"):
                    frames.append("data: [DONE]\n\n")
            for frame in frames:
                if not self._send(frame.encode()):
                    return
            if turn.get("stall"):
                # 停在这里，直到 harness 被杀、连接断开，或者服务停下
                while not script.stop.wait(1.0):
                    if not self._send(b": keep-alive\n\n"):
                        return
                return
            self._send(b"")
            self.close_connection = True

    return Handler


def serve(turns: list[dict], log: Path | None, port: int = 0) -> tuple[ThreadingHTTPServer, Script]:
    """在后台线程起服务，返回 (服务, 脚本)。端口是 server.server_address[1]。"""
    script = Script(turns, log)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(script))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, script


def shutdown(server: ThreadingHTTPServer, script: Script) -> None:
    script.stop.set()
    server.shutdown()
    server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("serve", help="起服务，Ctrl-C 停")
    p.add_argument("--episode", required=True, help="JSON：{turns: [...]} 或者直接一个列表")
    p.add_argument("--log", help="每个请求一行 JSON")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--port-file", help="起来以后把端口写进这个文件")
    args = parser.parse_args(argv)
    episode = json.loads(Path(args.episode).read_text(encoding="utf-8"))
    turns = episode["turns"] if isinstance(episode, dict) else episode
    server, script = serve(turns, Path(args.log) if args.log else None, args.port)
    port = server.server_address[1]
    if args.port_file:
        Path(args.port_file).write_text(str(port))
    print(f"fake model on http://127.0.0.1:{port}", file=sys.stderr)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        shutdown(server, script)
    return 0


if __name__ == "__main__":
    sys.exit(main())
