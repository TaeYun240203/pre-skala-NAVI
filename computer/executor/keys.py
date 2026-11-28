from string import ascii_lowercase, digits

MODIFIERS = {"ctrl", "alt", "shift", "super"}

_KEYS = (
    *ascii_lowercase, *digits,
    "minus", "equal", "comma", "period", "slash", "space",
    "Return", "Tab", "Escape", "BackSpace", "Delete", "Up", "Down", "Left", "Right",
    "Home", "End", "Page_Up", "Page_Down",
    *(f"F{n}" for n in range(1, 13)),
)
XDOTOOL_KEYS = {
    **{name.lower(): name for name in (*_KEYS, *MODIFIERS)},
    "control": "ctrl", "option": "alt", "cmd": "super", "meta": "super",
    "enter": "Return", "esc": "Escape",
}
MAC_KEYCODES = {
    "a": 0x00, "b": 0x0B, "c": 0x08, "d": 0x02, "e": 0x0E, "f": 0x03, "g": 0x05,
    "h": 0x04, "i": 0x22, "j": 0x26, "k": 0x28, "l": 0x25, "m": 0x2E, "n": 0x2D,
    "o": 0x1F, "p": 0x23, "q": 0x0C, "r": 0x0F, "s": 0x01, "t": 0x11, "u": 0x20,
    "v": 0x09, "w": 0x0D, "x": 0x07, "y": 0x10, "z": 0x06,
    "0": 0x1D, "1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15,
    "5": 0x17, "6": 0x16, "7": 0x1A, "8": 0x1C, "9": 0x19,
    "minus": 0x1B, "equal": 0x18, "comma": 0x2B, "period": 0x2F, "slash": 0x2C, "space": 0x31,
    "Return": 0x24, "Tab": 0x30, "Escape": 0x35, "BackSpace": 0x33, "Delete": 0x75,
    "Up": 0x7E, "Down": 0x7D, "Left": 0x7B, "Right": 0x7C,
    "Home": 0x73, "End": 0x77, "Page_Up": 0x74, "Page_Down": 0x79,
    "F1": 0x7A, "F2": 0x78, "F3": 0x63, "F4": 0x76, "F5": 0x60, "F6": 0x61,
    "F7": 0x62, "F8": 0x64, "F9": 0x65, "F10": 0x6D, "F11": 0x67, "F12": 0x6F,
}


class KeyNameError(ValueError):
    pass


def parse_combo(text):
    if not isinstance(text, str) or not text.isascii():
        raise KeyNameError("키 조합을 읽을 수 없습니다.")
    try:
        *modifiers, key = (XDOTOOL_KEYS[name] for name in text.lower().split("+"))
    except KeyError as exc:
        raise KeyNameError("지원하는 이름으로 키 조합을 입력해 주세요.") from exc
    if key in MODIFIERS or not MODIFIERS.issuperset(modifiers) or len(set(modifiers)) != len(modifiers):
        raise KeyNameError("키 하나 앞에 서로 다른 수식 키를 둘 수 있습니다.")
    return modifiers, key
