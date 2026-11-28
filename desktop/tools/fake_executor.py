#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///

import json
import math
import os
import random
import select
import sys
import time


def log(message):
    print(f"[fake-executor] {message}", file=sys.stderr, flush=True)


def interval(name, default=0):
    try:
        value = float(os.environ.get(name, default))
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 0 else default


def send(event, **fields):
    print(json.dumps({"type": event, **fields}, ensure_ascii=False), flush=True)


class FakeExecutor:
    def __init__(self):
        self.pending = {}
        self.cancelled = set()
        self.number = 0
        self.connected = True
        self.repeat = interval("FAKE_EXECUTOR_INTERVAL", 15)
        self.flip = interval("FAKE_EXECUTOR_STATE_FLIP")
        self.cancel_after = interval("FAKE_EXECUTOR_CANCEL_AFTER")
        now = time.monotonic()
        self.next_request = now + 3 if self.repeat else math.inf
        self.next_flip = now + self.flip if self.flip else math.inf
        seed = os.environ.get("FAKE_EXECUTOR_CHAOS_SEED")
        try:
            self.random = random.Random(int(seed)) if seed is not None else None
        except ValueError:
            self.random = None
        self.chaos_step = 0
        self.chaos_number = 0
        self.chaos_due = now + self.random.uniform(0.05, 0.5) if self.random else math.inf
        self.chaos_exit = os.environ.get("FAKE_EXECUTOR_CHAOS_EXIT") == "1"
        self.partial = b""
        self.answered = set()

    def ask(self, now):
        self.number += 1
        id = f"a{self.number}"
        if self.number % 3 == 0:
            kind, summary = "computer", "Show the workspace overview"
        else:
            examples = ("pwd", "printf '%s\\n' 'Workspace status'\npwd")
            kind, summary = "shell", examples[(self.number - 1) % len(examples)]
        self.request(id, kind, summary, now)

    def request(self, id, kind, summary, now):
        self.pending[id] = now + self.cancel_after if self.cancel_after else math.inf
        send("approve_request", id=id, kind=kind, summary=summary)
        log(f"asked {id}")

    def advance(self, now):
        if now >= self.chaos_due:
            self.advance_chaos(now)
        if self.partial:
            return
        if now >= self.next_request:
            self.ask(now)
            self.next_request = now + self.repeat
        if now >= self.next_flip:
            self.connected = not self.connected
            send("state", connected=self.connected)
            self.next_flip = now + self.flip
        for id, deadline in list(self.pending.items()):
            if deadline <= now:
                del self.pending[id]
                self.cancelled.add(id)
                send("approve_cancel", id=id)
                log(f"cancelled {id}")

    def next_deadline(self):
        if self.partial:
            return self.chaos_due
        return min(self.chaos_due, self.next_request, self.next_flip, min(self.pending.values(), default=math.inf))

    def advance_chaos(self, now):
        if self.partial:
            self.write_bytes(self.partial)
            self.partial = b""
        if self.chaos_step == 150:
            self.chaos_due = math.inf
            if not self.chaos_exit:
                send("state", connected=True)
            self.request("after-chaos", "shell", "pwd", now)
            if self.chaos_exit:
                self.drop_pending()
                raise SystemExit(1)
            log("chaos done")
            return

        self.chaos_step += 1
        event = self.random.randint(1, 13)
        log(f"chaos step {self.chaos_step} kind {event}")
        self.chaos_due = now + self.random.uniform(0.05, 0.5)
        if event == 1:
            send("state", connected=bool(self.random.randrange(2)))
        elif event == 2:
            self.chaos_request(now)
        elif event == 3:
            if self.chaos_number == 0:
                self.chaos_request(now)
            id = f"x{self.random.randint(1, self.chaos_number)}"
            send("approve_request", id=id, kind="shell", summary="pwd")
        elif event == 4:
            self.write_bytes(b"plain text\n")
        elif event == 5:
            self.write_bytes(b'{"type":"state","connected":\n')
        elif event == 6:
            broken = self.random.choice([
                {"type": "state", "connected": "true"},
                {"type": "state", "connected": 1},
                {"type": "approve_request", "id": 1, "kind": "shell", "summary": "pwd"},
                {"type": "approve_request", "id": "bad", "kind": "shell", "summary": ["pwd"]},
            ])
            self.write_bytes(json.dumps(broken).encode() + b"\n")
        elif event == 7:
            send("unrecognized")
        elif event == 8:
            self.write_bytes(b"\n \t \n")
        elif event == 9:
            self.write_bytes(b"x" * 200_000 + b"\n")
        elif event == 10:
            self.write_bytes(b"bad-\xff\xfe\xc3-tail\n")
        elif event == 11:
            frame = b'{"type":"state","connected":true}\n'
            midpoint = len(frame) // 2
            self.write_bytes(frame[:midpoint])
            self.partial = frame[midpoint:]
        elif event == 12:
            for _ in range(50):
                self.chaos_request(now)
        else:
            category = self.random.randrange(4)
            if category == 0:
                choices = sorted(id for id in self.pending if id.startswith("x"))
            elif category == 1:
                choices = sorted(id for id in self.answered if id.startswith("x"))
            elif category == 2:
                choices = ["unknown"]
            else:
                choices = [""]
            id = self.random.choice(choices or ["unknown"])
            send("approve_cancel", id=id)
            if id in self.pending:
                del self.pending[id]
                self.cancelled.add(id)

    def chaos_request(self, now):
        self.chaos_number += 1
        self.request(f"x{self.chaos_number}", "shell", "pwd", now)

    @staticmethod
    def write_bytes(data):
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()

    def drop_pending(self):
        for id in self.pending:
            log(f"dropped {id}")

    def receive(self, line, interactive):
        if interactive and line == b"":
            self.ask(time.monotonic())
            return
        try:
            reply = json.loads(line)
        except (ValueError, UnicodeError):
            log("ignored")
            return
        if (not isinstance(reply, dict) or reply.get("type") != "approve_reply"
                or not isinstance(reply.get("id"), str) or type(reply.get("allow")) is not bool):
            log("ignored")
            return
        id = reply["id"]
        if id in self.pending:
            del self.pending[id]
            self.answered.add(id)
            log(f"{'would run' if reply['allow'] else 'skipped'} {id}")
        else:
            display_id = " ".join(id[:64].splitlines())
            log(f"{'late' if id in self.cancelled else 'unknown'} {display_id}")

    def run(self):
        server = os.environ.get("SERVER_URL")
        token = os.environ.get("ACCESS_TOKEN")
        log(f"SERVER_URL={server or 'unset'}")
        log(f"ACCESS_TOKEN length={len(token)}" if token else "ACCESS_TOKEN unset")
        send("state", connected=self.connected)
        fd = sys.stdin.fileno()
        interactive = os.isatty(fd)
        buffer = b""
        while True:
            now = time.monotonic()
            self.advance(now)
            deadline = self.next_deadline()
            timeout = None if deadline == math.inf else max(0, deadline - now)
            ready, _, _ = select.select([fd], [], [], timeout)
            if not ready:
                continue
            chunk = os.read(fd, 8192)
            if not chunk:
                self.drop_pending()
                return
            *lines, buffer = (buffer + chunk).split(b"\n")
            for line in lines:
                self.receive(line.removesuffix(b"\r"), interactive)


if __name__ == "__main__":
    FakeExecutor().run()
