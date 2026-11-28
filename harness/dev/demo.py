"""One-command local demo against fakes: .venv/bin/python dev/demo.py [options].

Starts or checks the compose Postgres, then starts (as child processes) the fake chat (port base+1),
the fake backend (base+2, with an internal token) and the harness (base, HARNESS_DEV_ROUTES=1),
and plays, as a fresh demo user:

  chat           "내일 아침 7시에 깨워줘" -> chat trigger -> schedule_create and one reply
  schedule_list  the app's list with `Bearer token-<user>` shows the schedule
  aom            an AOM trigger -> proactive message or silence (outcome printed)
  aom_duplicate  the same AOM trigger -> 200 with `duplicate: true`, no new run
  tick           POST /harness/dev/tick?now=<schedule time> -> schedule trigger -> one proactive message

Every step is checked against the fake chat's /_test/messages and the harness API and database.
Prints the fake chat log and, after every assertion and the cleanup check, the last line
`DEMO PASS` (exit 0) or `DEMO FAIL <step>` (exit 1). `--provider openai|anthropic` runs the same
sequence on a real model with looser checks; without the key it prints `DEMO SKIP no <KEY>` (exit 0).
`--break chat` does not start the fake chat (expected: `DEMO FAIL chat`).

Scripted replies: dev/demo_script.json is a template, because the scripted LLM consumes one reply
list in order and the chat turn must create a schedule for tomorrow 07:00 +09:00. The demo replaces
"$WAKE_AT" with that time and writes the script to a temp file for HARNESS_SCRIPT_PATH.

Database: HARNESS_DEMO_DATABASE_URL (default postgresql://postgres:postgres@localhost:5434/harness_demo),
created if missing. Each run uses a fresh user id `u_42<digits>` and first deletes the rows of earlier
demo users (`u_42...`), so an interrupted run leaves nothing that a later run would replay or fire.
Run one demo per database at a time. Children run in their own session and are always stopped
(also on Ctrl-C, SIGTERM or an exception); the demo then checks that none of them remains.
"""

import argparse
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

MOD = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MOD / "src"))

import asyncpg
import httpx2

from harness import store
from harness.domain import KST, format_time

KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
DEFAULT_DATABASE = "postgresql://postgres:postgres@localhost:5434/harness_demo"
TEMPLATE = MOD / "dev" / "demo_script.json"
USER_PREFIX = "u_42"
INTERNAL_TOKEN = "demo-internal-token"
READY_S = 30
STOP_S = 10


class StepFailed(Exception):
    def __init__(self, step: str, reason: str) -> None:
        super().__init__(reason)
        self.step = step


class Interrupted(BaseException):
    """SIGTERM, raised like KeyboardInterrupt so every `finally` runs."""


def tomorrow_0700(now: datetime) -> datetime:
    return datetime.combine(now.astimezone(KST).date() + timedelta(days=1), datetime.min.time(), KST).replace(hour=7)


def write_script(directory: Path, wake_at: datetime) -> Path:
    replies = json.loads(TEMPLATE.read_text())["replies"]
    rendered = json.dumps(replies, ensure_ascii=False).replace("$WAKE_AT", format_time(wake_at))
    path = directory / "demo_script.rendered.json"
    path.write_text(rendered)
    return path


def port_is_free(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            return False
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


class Children:
    """Child processes, each in its own session so a terminal Ctrl-C reaches only the demo."""

    def __init__(self, log_dir: Path) -> None:
        self.log_dir = log_dir
        self.started: dict[str, subprocess.Popen] = {}

    def start(self, name: str, args: list[str], env: dict[str, str]) -> subprocess.Popen:
        log = (self.log_dir / f"{name}.log").open("wb")
        try:
            process = subprocess.Popen(
                args, cwd=MOD, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        finally:
            log.close()
        self.started[name] = process
        return process

    def stop_all(self) -> list[str]:
        for process in self.started.values():
            if process.poll() is None:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)
        deadline = time.monotonic() + STOP_S
        for process in self.started.values():
            try:
                process.wait(timeout=max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=STOP_S)
        return [name for name, process in self.started.items() if process.poll() is None or group_alive(process.pid)]


def group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def leftover_processes(ports: list[int]) -> list[str]:
    found = []
    for pattern in [rf"harness\.fakes\..*--port {port}( |$)" for port in ports[1:]] + [rf"uvicorn harness\.app:app.*--port {ports[0]}( |$)"]:
        result = subprocess.run(["pgrep", "-fl", pattern], capture_output=True, text=True, timeout=10)
        found += [line for line in result.stdout.splitlines() if line.strip()]
    return found


async def ensure_database(url: str) -> None:
    parsed = urlsplit(url)
    name = unquote(parsed.path.removeprefix("/"))
    maintenance = urlunsplit(parsed._replace(path="/postgres"))
    try:
        connection = await asyncpg.connect(maintenance, timeout=5)
    except (OSError, asyncpg.PostgresError, TimeoutError):
        print("database not reachable; starting it with docker compose -f dev/compose.yaml up -d --wait", flush=True)
        compose = await asyncio.create_subprocess_exec(
            "docker", "compose", "-f", str(MOD / "dev" / "compose.yaml"), "up", "-d", "--wait",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        try:
            output, _ = await asyncio.wait_for(compose.communicate(), 180)
        except TimeoutError:
            compose.kill()
            await compose.wait()
            raise StepFailed("start", "docker compose up did not finish within 180s") from None
        if compose.returncode != 0:
            raise StepFailed("start", "docker compose up failed: " + output.decode(errors="replace").strip()[-400:])
        connection = await asyncpg.connect(maintenance, timeout=5)
    try:
        if not await connection.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name):
            with suppress(asyncpg.DuplicateDatabaseError):
                await connection.execute('CREATE DATABASE "' + name.replace('"', '""') + '"')
    finally:
        await connection.close()


async def reset_demo_rows(connection: asyncpg.Connection) -> int:
    """Delete every row of earlier demo users (an interrupted run may have left pending triggers)."""
    like = USER_PREFIX.replace("_", r"\_") + "%"
    async with connection.transaction():
        run_ids = [row["run_id"] for row in await connection.fetch("SELECT run_id FROM harness.runs WHERE user_id LIKE $1", like)]
        await connection.execute("DELETE FROM harness.tool_effects WHERE run_id = ANY($1::text[])", run_ids)
        await connection.execute("DELETE FROM harness.run_steps WHERE run_id = ANY($1::text[])", run_ids)
        tables = ["outbox", "schedules", "triggers", "runs"]
        if await connection.fetchval("SELECT to_regclass('harness.memory')") is not None:
            tables.append("memory")
        for table in tables:
            await connection.execute(f"DELETE FROM harness.{table} WHERE user_id LIKE $1", like)
    return len(run_ids)


class Demo:
    def __init__(self, options: argparse.Namespace, children: Children, pool: asyncpg.Pool, user_id: str) -> None:
        self.options = options
        self.strict = options.provider == "scripted"
        self.children = children
        self.pool = pool
        self.user = user_id
        self.step_s = 30 if self.strict else 300
        base = options.port_base
        self.harness = httpx2.AsyncClient(base_url=f"http://127.0.0.1:{base}", trust_env=False, timeout=10)
        self.chat = httpx2.AsyncClient(base_url=f"http://127.0.0.1:{base + 1}", trust_env=False, timeout=10)
        self.backend = httpx2.AsyncClient(base_url=f"http://127.0.0.1:{base + 2}", trust_env=False, timeout=10)

    async def close(self) -> None:
        for client in (self.harness, self.chat, self.backend):
            await client.aclose()

    def check(self, step: str, condition: bool, reason: str) -> None:
        if not condition:
            raise StepFailed(step, reason)

    async def wait_ready(self, name: str, probe: Callable[[], object]) -> None:
        process = self.children.started[name]
        deadline = time.monotonic() + READY_S
        while True:
            if process.poll() is not None:
                raise StepFailed("start", f"{name} exited with {process.returncode} before it was ready (log {self.children.log_dir / name}.log)")
            try:
                response = await probe()
                if response.status_code == 200:
                    print(f"ready: {name}", flush=True)
                    return
            except httpx2.TransportError:
                pass
            if time.monotonic() > deadline:
                raise StepFailed("start", f"{name} not ready within {READY_S}s")
            await asyncio.sleep(0.2)

    async def outcome(self, step: str, trigger_id: str) -> asyncpg.Record:
        deadline = time.monotonic() + self.step_s
        while True:
            async with self.pool.acquire() as connection:
                row = await connection.fetchrow(
                    "SELECT t.outcome, r.run_id, r.error, r.tool_calls FROM harness.triggers t "
                    "LEFT JOIN harness.runs r ON r.run_id = t.run_id WHERE t.user_id = $1 AND t.trigger_id = $2",
                    self.user, trigger_id,
                )
            if row is not None and row["outcome"] is not None:
                return row
            if self.children.started["harness"].poll() is not None:
                raise StepFailed(step, "the harness process exited")
            if time.monotonic() > deadline:
                raise StepFailed(step, f"trigger {trigger_id} has no outcome after {self.step_s}s")
            await asyncio.sleep(0.1)

    async def messages(self, step: str) -> list[dict]:
        try:
            response = await self.chat.get("/_test/messages", params={"user_id": self.user})
        except httpx2.TransportError as error:
            raise StepFailed(step, f"fake chat unreachable: {type(error).__name__}") from None
        self.check(step, response.status_code == 200, f"fake chat /_test/messages answered {response.status_code}")
        return response.json()["messages"]

    def agent_for(self, messages: list[dict], trigger_id: str) -> list[dict]:
        return [m for m in messages if m["role"] == "agent" and m.get("trigger_id") == trigger_id]

    async def trigger(self, body: dict) -> httpx2.Response:
        return await self.harness.post("/harness/v1/triggers", headers={"X-User-Id": self.user, "X-Internal-Token": INTERNAL_TOKEN}, json=body)

    async def start(self, script: Path | None) -> None:
        base = self.options.port_base
        python = sys.executable
        env = {**os.environ, "PYTHONPATH": str(MOD / "src")}
        if not self.options.break_chat:
            self.children.start("chat", [python, "-m", "harness.fakes.chat_mcp", "--port", str(base + 1)], env)
        self.children.start("backend", [python, "-m", "harness.fakes.backend", "--port", str(base + 2), "--internal-token", INTERNAL_TOKEN], env)
        harness_env = {
            **env, "HARNESS_LLM_PROVIDER": self.options.provider, "HARNESS_DATABASE_URL": self.options.database_url,
            "INTERNAL_TOKEN": INTERNAL_TOKEN, "CHAT_MCP_URL": f"http://127.0.0.1:{base + 1}/chat/mcp",
            "BACKEND_MCP_URL": f"http://127.0.0.1:{base + 2}/mcp", "BACKEND_URL": f"http://127.0.0.1:{base + 2}",
            "HARNESS_DEV_ROUTES": "1",
        }
        harness_env.pop("HARNESS_SCRIPT_PATH", None)
        for name in ("COMPUTER_MCP_URL", "VAULT_MCP_URL", "HARNESS_TEST_BLOCK"):
            harness_env.pop(name, None)
        if script is not None:
            harness_env["HARNESS_SCRIPT_PATH"] = str(script)
        self.children.start("harness", [python, "-m", "uvicorn", "harness.app:app", "--app-dir", "src",
                                        "--host", "127.0.0.1", "--port", str(base)], harness_env)
        if not self.options.break_chat:
            await self.wait_ready("chat", lambda: self.chat.get("/_test/messages", params={"user_id": "u_1"}))
        await self.wait_ready("backend", lambda: self.backend.get("/api/me", headers={"Authorization": "Bearer token-u_1"}))
        await self.wait_ready("harness", lambda: self.harness.get("/harness/health"))

    async def step_chat(self) -> str:
        step, text = "chat", "내일 아침 7시에 깨워줘"
        try:
            stored = await self.chat.post("/_test/user_message", json={"user_id": self.user, "text": text})
        except httpx2.TransportError as error:
            raise StepFailed(step, f"fake chat unreachable: {type(error).__name__}") from None
        self.check(step, stored.status_code == 200, f"fake chat stored the user message with {stored.status_code}")
        message = stored.json()
        response = await self.trigger({"type": "chat", "message_id": message["id"], "text": text, "at": message["at"]})
        self.check(step, response.status_code == 202, f"trigger answered {response.status_code}: {response.text[:200]}")
        trigger_id = response.json()["trigger_id"]
        row = await self.outcome(step, trigger_id)
        calls = [(c["name"], c["ok"]) for c in json.loads(row["tool_calls"] or "[]")]
        replies = self.agent_for(await self.messages(step), trigger_id)
        self.check(step, row["outcome"] == "replied", f"outcome {row['outcome']} (error {row['error']})")
        if self.strict:
            self.check(step, calls == [("schedule_create", True), ("send_chat", True)], f"tool calls {calls}")
        else:
            self.check(step, ("schedule_create", True) in calls, f"no successful schedule_create in {calls}")
        self.check(step, [m["kind"] for m in replies] == ["reply"], f"expected one reply in the fake chat, got {replies}")
        print(f"STEP chat: ok trigger {trigger_id} outcome replied, tool calls {calls}, reply {replies[0]['text']!r}", flush=True)
        return trigger_id

    async def step_schedule_list(self, wake_at: datetime) -> dict:
        step = "schedule_list"
        response = await self.harness.get("/harness/v1/schedules", headers={"Authorization": f"Bearer token-{self.user}"})
        self.check(step, response.status_code == 200, f"list answered {response.status_code}: {response.text[:200]}")
        schedules = response.json()["schedules"]
        self.check(step, len(schedules) == 1, f"expected one schedule, got {schedules}")
        [item] = schedules
        if self.strict:
            expected = ("아침 7시 기상", "once", format_time(wake_at), True)
            self.check(step, (item["title"], item["repeat"], item["next_at"], item["enabled"]) == expected, f"schedule {item}")
        else:
            self.check(step, datetime.fromisoformat(item["next_at"]) > datetime.now(KST), f"schedule is not in the future: {item}")
        print(f"STEP schedule_list: ok {item['schedule_id']} {item['title']!r} next_at {item['next_at']}", flush=True)
        return item

    def aom_body(self) -> dict:
        now = datetime.now(KST)
        return {
            "type": "aom", "event_id": "e_demo_" + self.user.removeprefix("u_"), "kind": "event", "category": "schedule",
            "when": {"start": format_time(now - timedelta(seconds=20)), "end": format_time(now - timedelta(seconds=3))},
            "context": {"who": "동료", "where": "회의실", "what": "내일 일정이 어떻게 되는지 물었다", "how": "대화 중", "why": "미상"},
            "current_state": "회의 중",
            "reason": "내일 일정에 관한 대화",
            "prompt": "동료가 유저에게 내일 일정을 물었다. 일정을 알려 줄지 판단하라.",
        }

    async def step_aom(self, body: dict) -> str:
        step = "aom"
        response = await self.trigger(body)
        self.check(step, response.status_code == 202, f"trigger answered {response.status_code}: {response.text[:200]}")
        trigger_id = response.json()["trigger_id"]
        row = await self.outcome(step, trigger_id)
        sent = self.agent_for(await self.messages(step), trigger_id)
        if self.strict:
            self.check(step, row["outcome"] == "replied", f"outcome {row['outcome']} (error {row['error']})")
            self.check(step, [m["kind"] for m in sent] == ["proactive"], f"expected one proactive message, got {sent}")
        else:
            self.check(step, row["outcome"] in ("replied", "silent"), f"outcome {row['outcome']} (error {row['error']})")
            self.check(step, all(m["kind"] == "proactive" for m in sent) and (row["outcome"] == "replied") == bool(sent),
                       f"outcome {row['outcome']} with messages {sent}")
        print(f"STEP aom: ok trigger {trigger_id} outcome {row['outcome']} ({len(sent)} proactive message(s))", flush=True)
        return trigger_id

    async def step_aom_duplicate(self, body: dict, trigger_id: str) -> None:
        step = "aom_duplicate"
        async with self.pool.acquire() as connection:
            runs_before = await connection.fetchval("SELECT count(*) FROM harness.runs WHERE user_id = $1", self.user)
        before = await self.messages(step)
        response = await self.trigger(body)
        self.check(step, response.status_code == 200, f"duplicate answered {response.status_code}: {response.text[:200]}")
        self.check(step, response.json() == {"trigger_id": trigger_id, "duplicate": True}, f"duplicate body {response.json()}")
        async with self.pool.acquire() as connection:
            runs_after = await connection.fetchval("SELECT count(*) FROM harness.runs WHERE user_id = $1", self.user)
            triggers = await connection.fetchval("SELECT count(*) FROM harness.triggers WHERE user_id = $1 AND type = 'aom'", self.user)
        self.check(step, (runs_after, triggers) == (runs_before, 1), f"runs {runs_before}->{runs_after}, aom triggers {triggers}")
        self.check(step, await self.messages(step) == before, "the fake chat changed after a duplicate trigger")
        print(f"STEP aom_duplicate: ok 200 duplicate true, same trigger {trigger_id}, no new run", flush=True)

    async def step_tick(self, item: dict) -> None:
        step = "tick"
        response = await self.harness.post("/harness/dev/tick", params={"now": item["next_at"]})
        self.check(step, response.status_code == 200, f"tick answered {response.status_code}: {response.text[:200]}")
        fired = [f["trigger_id"] for f in response.json()["fired"] if f["user_id"] == self.user]
        self.check(step, len(fired) == 1, f"expected one fired trigger for {self.user}, got {response.json()}")
        trigger_id = fired[0]
        async with self.pool.acquire() as connection:
            trigger = await connection.fetchrow(
                "SELECT type, body->>'schedule_id' AS schedule_id, body->>'fired_at' AS fired_at FROM harness.triggers "
                "WHERE user_id = $1 AND trigger_id = $2", self.user, trigger_id,
            )
        self.check(step, tuple(trigger) == ("schedule", item["schedule_id"], item["next_at"]), f"fired trigger {dict(trigger)}")
        row = await self.outcome(step, trigger_id)
        sent = self.agent_for(await self.messages(step), trigger_id)
        self.check(step, row["outcome"] == "replied", f"outcome {row['outcome']} (error {row['error']})")
        if self.strict:
            self.check(step, [m["kind"] for m in sent] == ["proactive"], f"expected one proactive message, got {sent}")
        else:
            self.check(step, sent and all(m["kind"] == "proactive" for m in sent), f"expected proactive messages, got {sent}")
        print(f"STEP tick: ok now {item['next_at']} fired {trigger_id} outcome replied, proactive {sent[0]['text']!r}", flush=True)

    async def print_chat_log(self) -> None:
        try:
            messages = (await self.chat.get("/_test/messages", params={"user_id": self.user})).json()["messages"]
        except (httpx2.TransportError, ValueError, KeyError):
            print("fake chat log: unavailable", flush=True)
            return
        print(f"fake chat log for {self.user}:", flush=True)
        for m in messages:
            label = m["role"] if m["role"] == "user" else f"agent/{m.get('kind')} {m.get('trigger_id')}"
            print(f"  #{m['id']} {m['at']} {label}: {m['text']}", flush=True)


async def run(options: argparse.Namespace, children: Children) -> None:
    ports = [options.port_base, options.port_base + 1, options.port_base + 2]
    busy = [port for port in ports if not port_is_free(port)]
    if busy:
        raise StepFailed("start", f"ports already in use: {busy} (another demo or server is running)")
    await ensure_database(options.database_url)
    user_id = f"{USER_PREFIX}{time.time_ns() // 1000 % 10**13:013d}"
    wake_at = tomorrow_0700(datetime.now(KST))
    async with asyncpg.create_pool(options.database_url, min_size=1, max_size=3, timeout=5, command_timeout=10) as pool:
        async with pool.acquire() as connection:
            await store.migrate(connection)
            removed = await reset_demo_rows(connection)
        print(f"database {urlsplit(options.database_url).path.lstrip('/')}: removed {removed} earlier demo run(s); user {user_id}; wake at {format_time(wake_at)}", flush=True)
        script = write_script(children.log_dir, wake_at) if options.provider == "scripted" else None
        demo = Demo(options, children, pool, user_id)
        try:
            await demo.start(script)
            try:
                await demo.step_chat()
                item = await demo.step_schedule_list(wake_at)
                body = demo.aom_body()
                trigger_id = await demo.step_aom(body)
                await demo.step_aom_duplicate(body, trigger_id)
                await demo.step_tick(item)
            finally:
                await demo.print_chat_log()
        finally:
            await demo.close()


def raise_interrupted(signum: int, frame: object) -> None:
    raise Interrupted()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--provider", choices=["scripted", "openai", "anthropic"], default="scripted")
    parser.add_argument("--port-base", type=int, default=18000,
                        help="harness on N, fake chat on N+1, fake backend on N+2 (default 18000)")
    parser.add_argument("--break", dest="break_target", choices=["chat"],
                        help="chat: do not start the fake chat (the demo must fail at its first step)")
    options = parser.parse_args()
    if not 1 <= options.port_base <= 65533:
        parser.error("--port-base must be 1-65533")
    options.break_chat = options.break_target == "chat"
    options.database_url = os.environ.get("HARNESS_DEMO_DATABASE_URL", DEFAULT_DATABASE)
    if options.provider != "scripted" and not os.environ.get(KEYS[options.provider]):
        print(f"DEMO SKIP no {KEYS[options.provider]}")
        return 0
    signal.signal(signal.SIGTERM, raise_interrupted)
    failed: str | None = None
    log_dir = Path(tempfile.mkdtemp(prefix="harness-demo-"))
    children = Children(log_dir)
    try:
        asyncio.run(run(options, children))
    except StepFailed as error:
        print(f"step {error.step} failed: {error}", flush=True)
        failed = error.step
    except (KeyboardInterrupt, Interrupted):
        print("interrupted", flush=True)
        failed = "interrupted"
    except Exception as error:
        print(f"unexpected error: {type(error).__name__}: {error}", flush=True)
        failed = "error"
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        running = children.stop_all()
        leftovers = leftover_processes([options.port_base, options.port_base + 1, options.port_base + 2])
        print(f"stopped {sorted(children.started)}; still running: {running or 'none'}; pgrep leftovers: {leftovers or 'none'}", flush=True)
        if running or leftovers:
            failed = failed or "cleanup"
        if failed:
            print(f"logs: {log_dir}", flush=True)
    print(f"DEMO FAIL {failed}" if failed else "DEMO PASS", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
