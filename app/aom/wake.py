"""호출어 "NAVI야" 뒤의 말을 비서에게 직접 한 명령으로 떼어 낸다. LLM을 거치지 않는다."""
import re
from datetime import datetime, timedelta

# STT가 이름을 NAVI·나비·내비·네비로 적는다. 한글은 "야/아"가 붙어야만 부름으로 본다("내비게이션", "나비가" 제외)
WAKE = re.compile(r"(?:^|(?<=[\s,.!?~]))(?:(?i:navi)(?:야|아)?|(?:나비|내비|네비)(?:야|아))(?=[\s,.!?~]|$)")
FOLLOW_S = 8  # "NAVI야"만 말하고 쉬었을 때 다음 문장을 명령으로 기다리는 시간
STRIP = " \t,.!?~"


def split(text: str) -> str | None:
    """호출어가 없으면 None, 있으면 그 뒤의 말(비어 있을 수 있다)."""
    m = WAKE.search(text)
    return None if m is None else text[m.end():].strip(STRIP)


class Listener:
    def __init__(self) -> None:
        self.waiting_until: datetime | None = None

    def hear(self, start: datetime, end: datetime, text: str) -> tuple[bool, str | None]:
        """(명령에 쓴 문장인가, 보낼 명령). 쓴 문장은 개입 판단에 넣지 않는다."""
        command = split(text)
        if command is not None:
            self.waiting_until = None if command else end + timedelta(seconds=FOLLOW_S)
            return True, command or None
        waiting, self.waiting_until = self.waiting_until, None
        rest = text.strip(STRIP)
        if waiting is not None and start <= waiting and rest:
            return True, rest
        return False, None
