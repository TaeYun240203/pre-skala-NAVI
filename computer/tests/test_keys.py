import asyncio
import os
from string import ascii_lowercase, digits

import keys
import pytest
import screen_linux
import screen_mac
import wire


def test_y1_aliases():
    assert [keys.XDOTOOL_KEYS[name.lower()] for name in ("enter", "ESC", "cmd", "option", "control", "meta")] == [
        "Return", "Escape", "super", "alt", "ctrl", "super",
    ]


def test_y2_combos():
    assert keys.parse_combo("ctrl+s") == (["ctrl"], "s")
    assert keys.parse_combo("cmd+shift+4") == (["super", "shift"], "4")
    assert keys.parse_combo("Page_Down") == ([], "Page_Down")
    assert keys.parse_combo("F12") == ([], "F12")


def test_y3_reject_invalid_combos():
    for text in ("", "ctrl", "ctrl+ctrl+s", "hyper+a", "ctrl++", "a+b", "ctrl +s", "ctrl+control+s"):
        with pytest.raises(keys.KeyNameError):
            keys.parse_combo(text)
        with pytest.raises(wire.ArgProblem) as error:
            wire.check_args("input", {"action": "key", "text": text})
        assert error.value.code == "bad_argument"


def test_y4_all_keys():
    supported = {
        *ascii_lowercase, *digits, *(f"f{n}" for n in range(1, 13)),
        "ctrl", "control", "alt", "option", "shift", "cmd", "super", "meta",
        "minus", "equal", "comma", "period", "slash", "space", "return", "enter",
        "tab", "escape", "esc", "backspace", "delete", "up", "down", "left",
        "right", "home", "end", "page_up", "page_down",
    }
    assert set(keys.XDOTOOL_KEYS) == supported
    for name in supported:
        linux_name = keys.XDOTOOL_KEYS[name]
        if linux_name in keys.MODIFIERS:
            modifiers, key = keys.parse_combo(f"{name}+a")
            assert modifiers == [linux_name]
            assert modifiers[0] in screen_mac.MAC_FLAGS
            assert key == "a"
        else:
            modifiers, key = keys.parse_combo(name)
            assert modifiers == []
            assert key in keys.MAC_KEYCODES


def test_y5_mac_keycodes():
    names = ("a", "s", "4", "Return", "Tab", "space", "BackSpace", "Escape", "Delete", "Up", "F12", "Page_Up")
    expected = (0x00, 0x01, 0x15, 0x24, 0x30, 0x31, 0x33, 0x35, 0x75, 0x7E, 0x6F, 0x74)
    assert tuple(keys.MAC_KEYCODES[name] for name in names) == expected


def test_y6_linux_type_and_environment(monkeypatch):
    calls = []

    class FakeProcess:
        returncode = 0

        def __init__(self, args):
            self.args = args

        async def communicate(self, input=None):
            calls.append((self.args, input))
            return b"", b""

    async def spawn(*args, env, **kwargs):
        assert "ACCESS_TOKEN" not in env
        assert "SERVER_URL" not in env
        assert env["DISPLAY"] == ":1"
        if args[0] == "xclip":
            assert kwargs["stdout"] == kwargs["stderr"] == asyncio.subprocess.DEVNULL
        return FakeProcess(args)

    async def sleep(seconds):
        calls.append(seconds)

    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("ACCESS_TOKEN", "시험값")
    monkeypatch.setenv("SERVER_URL", "https://example.com")
    monkeypatch.setattr(screen_linux.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(screen_linux.asyncio, "sleep", sleep)

    async def type_text(text):
        await screen_linux.perform({"action": "type", "text": text}, None)

    ascii_text = "a" * 50 + "b" * 50 + "c"
    asyncio.run(type_text(ascii_text))
    prefix = ("xdotool", "type", "--delay", "12", "--")
    assert calls == [
        (prefix + (ascii_text[:50],), None),
        (prefix + (ascii_text[50:100],), None),
        (prefix + (ascii_text[100:],), None),
    ]
    calls.clear()
    mixed = "ABC 한글"
    asyncio.run(type_text(mixed))
    clip = ("xclip", "-selection", "clipboard")
    assert calls == [(clip, mixed.encode()), (("xdotool", "key", "--", "ctrl+v"), None), 0.2, (clip, b"")]


@pytest.mark.anyio
async def test_screen_command_env_is_allowlist(monkeypatch, tmp_path):
    seen = []

    class FakeProcess:
        returncode = 0

        async def communicate(self, input=None):
            return b"1280 800", b""

    async def spawn(*args, env, **kwargs):
        seen.append(env)
        return FakeProcess()

    for name in ("ACCESS_TOKEN", "OPENAI_API_KEY", "VAULT_URL", "WORKSPACE_PROVISION_TOKEN", "SERVER_URL"):
        monkeypatch.setenv(name, "시험값")
    monkeypatch.setenv("LANG", "C.UTF-8")
    monkeypatch.setenv("DISPLAY", ":2")
    monkeypatch.setenv("SEAT_XAUTHORITY", "/run/seats/2/Xauthority")
    monkeypatch.setenv("SEAT_TMPDIR", str(tmp_path))
    monkeypatch.setattr(screen_linux.asyncio, "create_subprocess_exec", spawn)
    assert await screen_linux.real_size() == (1280, 800)
    assert seen == [{
        "PATH": os.environ["PATH"], "LANG": "C.UTF-8", "DISPLAY": ":2",
        "XAUTHORITY": "/run/seats/2/Xauthority", "TMPDIR": str(tmp_path),
    }]
