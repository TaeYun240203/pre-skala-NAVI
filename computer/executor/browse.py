import asyncio
import json
import os
import pwd
import re
import signal
import urllib.error
import urllib.request
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

CHILD_DEADLINE_S = 590
RESOLVE_TIMEOUT_S = 15
REPLY_LIMIT = 1_048_576
CHILD_COMMAND = ["/opt/skala/browse-venv/bin/python", str(Path(__file__).with_name("browse_child.py"))]
PLACEHOLDER = re.compile(
    r"\{\{vault:(v_[0-9]{1,18})\."
    r"(username|password|totp|payment_password|card_number|card_expiry|card_cvc|card_holder)\}\}"
)
MASK = "***"


class BrowseError(Exception):
    pass


def to_origin(site):
    # vault/app/sites.py의 to_origin(site, add_scheme=True)와 같은 규칙입니다.
    value = site.strip()
    if "://" not in value:
        value = "https://" + value
    scheme, _, rest = value.partition("://")
    scheme = scheme.lower()
    if scheme not in ("https", "http"):
        raise BrowseError("site에는 HTTP 주소가 필요합니다.")
    authority = re.split(r"[/#?]", rest, maxsplit=1)[0].rsplit("@", 1)[-1]
    raw_host, colon, raw_port = authority.partition(":")
    if not raw_host or raw_host.startswith("[") or "*" in raw_host or any(c.isspace() for c in raw_host):
        raise BrowseError("site의 호스트 형식이 잘못되었습니다.")
    try:
        host = (urlsplit(value).hostname or "").removesuffix(".")
        if not host.isascii():
            host = host.encode("idna").decode("ascii")
    except ValueError:
        raise BrowseError("site의 호스트를 읽을 수 없습니다.") from None
    if not host:
        raise BrowseError("site의 호스트가 비어 있습니다.")
    origin = f"{scheme}://{host}"
    if colon:
        digits = raw_port.lstrip("0")
        if len(digits) > 5 or not digits or not re.fullmatch(r"[0-9]+", raw_port) or int(digits) > 65535:
            raise BrowseError("site의 포트 형식이 잘못되었습니다.")
        if int(digits) != (443 if scheme == "https" else 80):
            origin += f":{int(digits)}"
    return origin


def secret_name(placeholder):
    match = PLACEHOLDER.fullmatch(placeholder)
    if match is None:
        raise BrowseError("placeholders에는 {{vault:v_N.field}} 형식만 넣을 수 있습니다.")
    return f"{match[1]}_{match[2]}"


def agent_task(task, names):
    # browser-use 1.0.8은 이름만 받고 값은 type_secret(name)으로 입력합니다(repl/session.py:57).
    return PLACEHOLDER.sub(
        lambda match: f"<secret>{names[match[0]]}</secret>" if match[0] in names else match[0], task
    )


def _post_resolve(url, token, body):
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=RESOLVE_TIMEOUT_S) as response:
        return json.loads(response.read(REPLY_LIMIT))


async def resolve(origin, placeholders):
    vault_url = os.environ.get("VAULT_URL", "").rstrip("/")
    token = os.environ.get("ACCESS_TOKEN", "")
    if not vault_url or not token:
        raise BrowseError("볼트 주소나 토큰이 설정되지 않았습니다.")
    body = {"origin": origin, "placeholders": placeholders}
    try:
        reply = await asyncio.to_thread(_post_resolve, f"{vault_url}/vault/v1/resolve", token, body)
    except urllib.error.HTTPError as error:
        error.close()
        raise BrowseError(f"볼트가 값을 내주지 않았습니다. (HTTP {error.code})") from None
    except (OSError, ValueError):
        raise BrowseError("볼트에 연결하지 못했습니다.") from None
    values = reply.get("values") if isinstance(reply, dict) else None
    if not isinstance(values, dict) or not all(isinstance(values.get(p), str) for p in placeholders):
        raise BrowseError("볼트의 응답 형식이 올바르지 않습니다.")
    return {p: values[p] for p in placeholders}


def mask(text, values):
    for value in sorted((v for v in values if v), key=len, reverse=True):
        text = text.replace(value, MASK)
    return text


def _browse_home(account, as_root):
    tmpdir = os.environ.get("SEAT_TMPDIR")
    if not tmpdir:
        raise BrowseError("SEAT_TMPDIR가 설정되지 않았습니다.")
    # 자리의 홈과 TMPDIR은 seat<n>만 들어갈 수 있으므로 browse 계정의 집은 root 소유 /run/seats/<n> 아래에 둡니다.
    home = Path(tmpdir).parent / "browse"
    for path in (home, home / "tmp"):
        path.mkdir(mode=0o700, exist_ok=True)
        if as_root:
            os.chown(path, account.pw_uid, account.pw_gid, follow_symlinks=False)
            os.chmod(path, 0o700, follow_symlinks=False)
    return home


def _child_env(home):
    env = {"HOME": str(home), "TMPDIR": str(home / "tmp")}
    seat = {"XAUTHORITY": os.environ.get("SEAT_XAUTHORITY")}
    for name in ("PATH", "LANG", "DISPLAY", "XAUTHORITY", "OPENAI_API_KEY", "BROWSE_MODEL"):
        value = seat.get(name) or os.environ.get(name)
        if value:
            env[name] = value
    # Browser Use Cloud와 PyPI로 나가는 사용 통계와 업데이트 확인을 끕니다.
    env.update(ANONYMIZED_TELEMETRY="false", BROWSER_USE_NO_UPDATE_CHECK="1")
    return env


async def _kill_group(process):
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    await process.wait()


async def _sweep_user(uid):
    # 브라우저와 browser-use 데몬은 따로 세션을 열기 때문에 browse 계정의 프로세스를 모두 끝냅니다.
    with suppress(OSError):
        sweeper = await asyncio.create_subprocess_exec(
            "pkill", "-KILL", "-U", str(uid),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await sweeper.wait()


async def _run_child(request, account):
    as_root = os.geteuid() == 0
    switch = account.pw_uid != os.geteuid()
    home = _browse_home(account, as_root)
    identity = {}
    if switch:
        identity.update(user=account.pw_uid, group=account.pw_gid, extra_groups=[])
    process = await asyncio.create_subprocess_exec(
        *CHILD_COMMAND,
        cwd=str(home), env=_child_env(home), start_new_session=True,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=REPLY_LIMIT,
        **identity,
    )
    line = (json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8")
    try:
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(line), CHILD_DEADLINE_S)
        except TimeoutError:
            raise BrowseError(f"브라우저 작업이 {CHILD_DEADLINE_S}초 안에 끝나지 않았습니다.") from None
    finally:
        if process.returncode is None:
            await _kill_group(process)
        if switch and as_root:
            await _sweep_user(account.pw_uid)
    try:
        reply = json.loads(stdout.split(b"\n", 1)[0])
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        raise BrowseError("브라우저 작업의 결과를 읽지 못했습니다.")
    if reply.get("ok") is True and isinstance(reply.get("result"), str):
        return reply["result"]
    message = reply.get("message")
    raise BrowseError(message if isinstance(message, str) and message else "브라우저 작업에 실패했습니다.")


async def run(args):
    values = {}
    try:
        user = os.environ.get("SEAT_BROWSE_USER")
        if not user:
            raise BrowseError("browse 계정이 설정되지 않았습니다.")
        try:
            account = pwd.getpwnam(user)
        except KeyError:
            raise BrowseError("browse 계정을 찾을 수 없습니다.") from None
        origin = to_origin(args["site"])
        placeholders = list(dict.fromkeys(args["placeholders"]))
        names = {placeholder: secret_name(placeholder) for placeholder in placeholders}
        if placeholders:
            values = await resolve(origin, placeholders)
        secrets = {names[p]: value for p, value in values.items()}
        request = {"task": agent_task(args["task"], names), "origin": origin, "secrets": secrets}
        result = await _run_child(request, account)
        return {"ok": True, "data": {"result": mask(result, values.values())}}
    except BrowseError as error:
        return {"ok": False, "error": "failed", "message": mask(str(error), values.values())}
    finally:
        values.clear()
