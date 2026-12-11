"""Phase 1 POC: Evaluate persistent `agy --input-format stream-json --output-format stream-json`."""

import asyncio
import json
import sys
from pathlib import Path

DISPOSABLE_WS = Path(r"D:\RP\RP test project\rp call\poc\disposable_ws")


async def main():
    proc = await asyncio.create_subprocess_exec(
        "agy",
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(DISPOSABLE_WS),
        limit=16 * 1024 * 1024,
    )

    events: list[dict] = []

    async def read_stderr():
        assert proc.stderr
        while True:
            line = await proc.stderr.readline()
            if not line:
                break
            txt = line.decode("utf-8", errors="replace").rstrip()
            if txt:
                print(f"[stream-json stderr] {txt}", file=sys.stderr)

    async def read_stdout():
        assert proc.stdout
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            raw = line.decode("utf-8", errors="replace").strip()
            if not raw:
                continue
            print(f"[NDJSON] {raw[:300]}")
            try:
                events.append(json.loads(raw))
            except json.JSONDecodeError:
                pass

    t_out = asyncio.create_task(read_stdout())
    t_err = asyncio.create_task(read_stderr())

    async def send_ndjson(obj: dict):
        assert proc.stdin
        proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
        await proc.stdin.drain()

    try:
        print("=== TURN 1: SEND NDJSON USER MESSAGE ===")
        await send_ndjson({
            "event": "user",
            "message": {
                "content": "Read sample.txt in this workspace and reply with its contents and remember code BETA-909. Keep it under 2 sentences.",
            },
        })

        # Wait up to 45s for a result event
        for _ in range(450):
            await asyncio.sleep(0.1)
            if any(e.get("event") == "result" or e.get("type") == "result" for e in events):
                break

        print(f"Events after Turn 1: {len(events)}")
        turn1_results = [e for e in events if e.get("event") == "result" or e.get("type") == "result"]
        if not turn1_results:
            print("Turn 1 did not produce a 'result' event within 45s.")
            return

        print("\n=== TURN 2: MULTI-TURN CONTINUITY ===")
        prev_count = len(events)
        await send_ndjson({
            "event": "user",
            "message": {
                "content": "What code did I ask you to remember? Reply in one short sentence.",
            },
        })

        for _ in range(450):
            await asyncio.sleep(0.1)
            if any(e.get("event") == "result" or e.get("type") == "result" for e in events[prev_count:]):
                break

        print(f"Total NDJSON events: {len(events)}")
    finally:
        if proc.stdin:
            proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            proc.terminate()
            await proc.wait()
        t_out.cancel()
        t_err.cancel()


if __name__ == "__main__":
    asyncio.run(main())
