"""Phase 1 POC: Test Antigravity `agy acp --stdio` JSON-RPC interface."""

import asyncio
import json
import os
import sys
from pathlib import Path

DISPOSABLE_WS = Path(r"D:\RP\RP test project\rp call\poc\disposable_ws")


class AcpClient:
    def __init__(self, cwd: Path):
        self.cwd = cwd
        self.proc: asyncio.subprocess.Process | None = None
        self._next_id = 1
        self._pending: dict[int, asyncio.Future] = {}
        self._updates: list[dict] = []
        self._permission_requests: list[dict] = []
        self._reader_task: asyncio.Task | None = None
        self._stderr_task: asyncio.Task | None = None
        self.auto_approve_in_ws = True

    async def start(self):
        self.proc = await asyncio.create_subprocess_exec(
            "agy",
            "acp",
            "--stdio",
            "--log-file",
            str(self.cwd.parent / "acp.log"),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self.cwd),
            limit=16 * 1024 * 1024,
        )
        self._reader_task = asyncio.create_task(self._read_stdout())
        self._stderr_task = asyncio.create_task(self._read_stderr())

    async def _read_stderr(self):
        assert self.proc and self.proc.stderr
        while True:
            line = await self.proc.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").rstrip()
            if text:
                print(f"[ACP stderr] {text}", file=sys.stderr)

    async def _read_stdout(self):
        assert self.proc and self.proc.stdout
        while True:
            line = await self.proc.stdout.readline()
            if not line:
                break
            raw = line.decode("utf-8", errors="replace").strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                print(f"[ACP non-JSON] {raw}")
                continue

            # Response to our request
            if "id" in msg and ("result" in msg or "error" in msg) and "method" not in msg:
                req_id = msg["id"]
                fut = self._pending.pop(req_id, None)
                if fut and not fut.done():
                    fut.set_result(msg)
                continue

            # Inbound request from agent (e.g., session/request_permission)
            if "id" in msg and "method" in msg:
                method = msg["method"]
                if method == "session/request_permission":
                    self._permission_requests.append(msg)
                    print(f"\n[PERMISSION REQUEST] {json.dumps(msg, indent=2)}")
                    await self._handle_permission_request(msg)
                else:
                    print(f"\n[AGENT REQUEST] {method}: {json.dumps(msg)}")
                    await self._send_raw({
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "error": {"code": -32601, "message": f"Unsupported client method: {method}"},
                    })
                continue

            # Notification from agent (e.g., session/update)
            if "method" in msg:
                self._updates.append(msg)
                if msg["method"] == "session/update":
                    params = msg.get("params", {})
                    update = params.get("update", {})
                    session_update = update.get("sessionUpdate") or update.get("type")
                    if session_update == "agent_message_chunk":
                        content = update.get("content", {})
                        text = content.get("text", "") if isinstance(content, dict) else str(content)
                        print(text, end="", flush=True)
                    elif session_update == "tool_call":
                        print(f"\n[TOOL CALL] {update.get('title') or update.get('toolCallId')} ({update.get('kind')})")
                    elif session_update == "tool_call_update":
                        status = update.get("status")
                        if status in ("completed", "failed"):
                            print(f"\n[TOOL {status.upper()}] {update.get('toolCallId')}")

    async def _handle_permission_request(self, msg: dict):
        params = msg.get("params", {})
        options = params.get("options", [])
        chosen_option_id = None
        for opt in options:
            if opt.get("kind") == "allow_once":
                chosen_option_id = opt.get("optionId")
                break
        if not chosen_option_id and options:
            chosen_option_id = options[0].get("optionId")

        if self.auto_approve_in_ws and chosen_option_id:
            result = {"outcome": {"outcome": "selected", "optionId": chosen_option_id}}
            print(f"[PERMISSION DECISION] Approved optionId={chosen_option_id}")
        else:
            result = {"outcome": {"outcome": "cancelled"}}
            print("[PERMISSION DECISION] Denied/Cancelled")

        await self._send_raw({
            "jsonrpc": "2.0",
            "id": msg["id"],
            "result": result,
        })

    async def _send_raw(self, payload: dict):
        assert self.proc and self.proc.stdin
        data = (json.dumps(payload) + "\n").encode("utf-8")
        self.proc.stdin.write(data)
        await self.proc.stdin.drain()

    async def request(self, method: str, params: dict, timeout: float = 90.0) -> dict:
        req_id = self._next_id
        self._next_id += 1
        fut = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        await self._send_raw({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params,
        })
        return await asyncio.wait_for(fut, timeout=timeout)

    async def notify(self, method: str, params: dict):
        await self._send_raw({
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        })

    async def close(self):
        if self.proc and self.proc.returncode is None:
            if self.proc.stdin:
                self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                self.proc.terminate()
                await self.proc.wait()
        if self._reader_task:
            self._reader_task.cancel()
        if self._stderr_task:
            self._stderr_task.cancel()


async def main():
    client = AcpClient(DISPOSABLE_WS)
    await client.start()
    try:
        print("=== 1. INITIALIZE ===")
        init_res = await client.request("initialize", {
            "protocolVersion": 1,
            "clientCapabilities": {
                "fs": {"readTextFile": False, "writeTextFile": False},
                "terminal": False,
            },
            "clientInfo": {
                "name": "rp-call-poc",
                "title": "RP Call Phase 1 POC",
                "version": "0.1.0",
            },
        })
        print(json.dumps(init_res, indent=2))
        if "error" in init_res:
            return

        print("\n=== 2. SESSION/NEW ===")
        sess_res = await client.request("session/new", {
            "cwd": str(DISPOSABLE_WS),
            "mcpServers": [],
        })
        print(json.dumps(sess_res, indent=2))
        if "error" in sess_res:
            return
        session_id = sess_res["result"]["sessionId"]

        print("\n=== 3. TURN 1: READ TOOL + MEMORY ===")
        turn1 = await client.request("session/prompt", {
            "sessionId": session_id,
            "prompt": [
                {
                    "type": "text",
                    "text": "Read sample.txt in this workspace and tell me its exact contents. Also remember this secret code for later: ALPHA-742. Keep your reply under 2 sentences.",
                }
            ],
        })
        print(f"\n[TURN 1 RESULT] {json.dumps(turn1)}")

        print("\n=== 4. TURN 2: WRITE TOOL + PERMISSION TEST ===")
        turn2 = await client.request("session/prompt", {
            "sessionId": session_id,
            "prompt": [
                {
                    "type": "text",
                    "text": "Create a file named created_by_acp.txt in this workspace containing only the text 'ACP_WRITE_OK'. Keep your reply under 2 sentences.",
                }
            ],
        })
        print(f"\n[TURN 2 RESULT] {json.dumps(turn2)}")

        print("\n=== 5. TURN 3: MULTI-TURN CONTINUITY ===")
        turn3 = await client.request("session/prompt", {
            "sessionId": session_id,
            "prompt": [
                {
                    "type": "text",
                    "text": "What was the secret code I gave you in my first message, and what is the name of the file you just created?",
                }
            ],
        })
        print(f"\n[TURN 3 RESULT] {json.dumps(turn3)}")

        print("\n=== 6. TURN 4: CANCELLATION TEST ===")
        update_count_before = len(client._updates)
        prompt_task = asyncio.create_task(client.request("session/prompt", {
            "sessionId": session_id,
            "prompt": [
                {
                    "type": "text",
                    "text": "Write a very detailed 500-word essay explaining how WebRTC ICE candidates work step by step.",
                }
            ],
        }))
        # Wait until at least one new update arrives, then cancel
        for _ in range(100):
            await asyncio.sleep(0.1)
            if len(client._updates) > update_count_before + 2:
                break
        print("\n[SENDING session/cancel]")
        await client.notify("session/cancel", {"sessionId": session_id})
        turn4 = await prompt_task
        print(f"\n[TURN 4 RESULT] {json.dumps(turn4)}")

        print(f"\n=== SUMMARY ===")
        print(f"Total session/update notifications: {len(client._updates)}")
        print(f"Total permission requests intercepted: {len(client._permission_requests)}")
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(main())
