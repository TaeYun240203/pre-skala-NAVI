import base64
import hashlib
import re
from datetime import date, datetime

from .google_access import GoogleFailure, write_api
from .google_writes import WriteFailure, approval_time
from .workspace import KST, event_result

EVENTS = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def event_times(start: str, end: str, all_day: bool):
    try:
        if all_day:
            if not all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in (start, end)):
                raise WriteFailure("bad_argument", "종일 일정은 YYYY-MM-DD 형식이어야 합니다.")
            first, last = date.fromisoformat(start), date.fromisoformat(end)
        else:
            first, last = datetime.fromisoformat(start), datetime.fromisoformat(end)
            if first.tzinfo is None or last.tzinfo is None:
                raise WriteFailure("bad_argument", "일정 시각에 UTC 오프셋이 필요합니다.")
        if last <= first:
            raise WriteFailure("bad_argument", "종료는 시작보다 뒤여야 합니다. 종일 일정의 종료일은 포함하지 않습니다.")
    except ValueError:
        raise WriteFailure("bad_argument", "일정의 시작과 종료 형식을 확인해 주세요.") from None
    field = "date" if all_day else "dateTime"
    return {
        "start": {field: start, "timeZone": KST.key},
        "end": {field: end, "timeZone": KST.key},
    }


class CalendarWrites:
    def __init__(self, google, ledger):
        self.google = google
        self.ledger = ledger

    def create(self, owner: int, args):
        body = {
            "summary": args["title"],
            **event_times(args["start"], args["end"], args["all_day"]),
            "extendedProperties": {"private": {"skala": "1"}},
        }
        for name in ("location", "description"):
            if args[name] is not None:
                body[name] = args[name]
        key = args["dedupe_key"]
        if key:
            digest = hashlib.sha256(f"{owner}|{key}".encode()).digest()
            body["id"] = ("sk" + base64.b32hexencode(digest).decode().lower().rstrip("="))[:32]
        token = self.google.for_service(owner, "calendar", write=True)
        with self.ledger.transaction(owner) as conn:
            duplicate = False
            try:
                event = write_api("POST", EVENTS, token, body)
            except GoogleFailure as exc:
                if exc.status != 409 or key is None:
                    raise
                event = write_api("GET", f"{EVENTS}/{body['id']}", token)
                duplicate = True
            result = {**event_result(event), "duplicate": duplicate}
            self.ledger.record(conn, owner, key or f"event:{event['id']}", "event", event["id"], result)
            return result

    def existing(self, token: str, event_id: str, approved_at: str | None):
        approved = approval_time(approved_at)
        event = write_api("GET", f"{EVENTS}/{event_id}", token)
        if event.get("status") == "cancelled":
            raise GoogleFailure(410, "삭제된 일정입니다.")
        by_skala = event.get("extendedProperties", {}).get("private", {}).get("skala") == "1"
        if not by_skala and approved is None:
            raise WriteFailure("needs_approval", "사용자가 만든 일정을 변경하려면 채팅에서 승인이 필요합니다.")
        return event

    def update(self, owner: int, args):
        if any(name in args and args[name] is None for name in ("title", "start", "end", "all_day")):
            raise WriteFailure("bad_argument", "제목과 일정 시각에는 null을 넣을 수 없습니다.")
        token = self.google.for_service(owner, "calendar", write=True)
        try:
            event = self.existing(token, args["event_id"], args["approved_at"])
            patch = {
                ("summary" if name == "title" else name): value
                for name, value in args.items()
                if name in {"title", "location", "description"}
            }
            if any(name in args for name in ("start", "end", "all_day")):
                current = event_result(event)
                all_day = args.get("all_day", current["all_day"])
                points = event_times(args.get("start", current["start"]), args.get("end", current["end"]), all_day)
                for name in ("start", "end"):
                    if name in args or all_day != current["all_day"]:
                        patch[name] = points[name]
                        if all_day != current["all_day"]:
                            patch[name]["dateTime" if all_day else "date"] = None
            if not patch:
                return event_result(event)
            return event_result(write_api("PATCH", f"{EVENTS}/{args['event_id']}", token, patch))
        except GoogleFailure as exc:
            if exc.status in {404, 410}:
                raise WriteFailure("not_found", "일정을 찾을 수 없습니다.") from None
            raise

    def delete(self, owner: int, args):
        token = self.google.for_service(owner, "calendar", write=True)
        duplicate = False
        try:
            self.existing(token, args["event_id"], args["approved_at"])
            write_api("DELETE", f"{EVENTS}/{args['event_id']}", token)
        except GoogleFailure as exc:
            if exc.status not in {404, 410}:
                raise
            duplicate = True
        return {"id": args["event_id"], "deleted": True, "duplicate": duplicate}
