import re
import unicodedata
from urllib.parse import urlsplit


class SiteError(ValueError):
    pass


def to_origin(value: str, add_scheme: bool) -> str:
    if not isinstance(value, str) or not (value := value.strip()):
        raise SiteError("주소가 비어 있거나 문자열이 아닙니다.")
    if "://" not in value and add_scheme:
        value = "https://" + value
    scheme, separator, rest = value.partition("://")
    scheme = scheme.lower()
    if not separator or scheme not in {"https", "http"}:
        raise SiteError("HTTP 주소가 필요합니다.")

    authority = re.split(r"[/#?]", rest, maxsplit=1)[0].rsplit("@", 1)[-1]
    raw_host, colon, raw_port = authority.partition(":")
    if (
        not raw_host
        or raw_host.startswith("[")
        or "*" in raw_host
        or any(char.isspace() for char in raw_host)
    ):
        raise SiteError("호스트 형식이 잘못되었습니다.")

    try:
        host = (urlsplit(value).hostname or "").removesuffix(".")
        if not host.isascii():
            host = host.encode("idna").decode("ascii")
    except ValueError:
        raise SiteError("호스트를 읽을 수 없습니다.") from None
    if not host:
        raise SiteError("호스트가 비어 있습니다.")

    origin = f"{scheme}://{host}"
    if colon:
        digits = raw_port.lstrip("0")
        if len(digits) > 5 or not digits or not re.fullmatch(r"[0-9]+", raw_port):
            raise SiteError("포트 형식이 잘못되었습니다.")
        port = int(digits)
        if port > 65535:
            raise SiteError("포트가 허용 범위를 벗어났습니다.")
        if port != (443 if scheme == "https" else 80):
            origin += f":{port}"
    return origin


def check_site(value: object) -> bool:
    if (
        not isinstance(value, str)
        or len(value) > 255
        or not value.startswith("https://")
    ):
        return False
    if any(char in "/?#@\0" or char.isspace() for char in value[8:]):
        return False
    try:
        to_origin(value, False)
    except SiteError:
        return False
    return True


def _unsafe_for_matching(value: str) -> bool:
    return any(char in "\\%" or unicodedata.category(char) == "Cc" for char in value)


def matches(site: str, origin: str) -> bool:
    if _unsafe_for_matching(site):
        return False
    try:
        normalized = to_origin(site, False)
        if _unsafe_for_matching(normalized):
            return False
        pattern = urlsplit(normalized)
        target = urlsplit(origin)
        return (
            pattern.scheme == target.scheme
            and pattern.hostname == target.hostname
            and (pattern.port is None or pattern.port == target.port)
        )
    except ValueError:
        return False
