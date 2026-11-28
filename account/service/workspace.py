import base64
from datetime import datetime, time, timedelta
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from .google_access import read_api

KST = ZoneInfo("Asia/Seoul")
MAIL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


def timestamp(point):
    if "date" in point:
        return point["date"]
    instant = datetime.fromisoformat(point["dateTime"])
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=ZoneInfo(point.get("timeZone", KST.key)))
    return instant.astimezone(KST).isoformat(timespec="milliseconds")


def event_result(entry):
    return {
        "id": entry["id"],
        "title": entry.get("summary", ""),
        "location": entry.get("location"),
        "start": timestamp(entry["start"]),
        "end": timestamp(entry["end"]),
        "all_day": "date" in entry["start"],
        "by_skala": entry.get("extendedProperties", {}).get("private", {}).get("skala") == "1",
    }


def calendar(token, ahead, back, limit):
    now = datetime.now(KST)
    today = datetime.combine(now.date(), time.min, KST)
    page = read_api(
        "https://www.googleapis.com/calendar/v3/calendars/primary/events",
        token,
        {
            "timeMin": (today - timedelta(days=back)).isoformat(),
            "timeMax": (today + timedelta(days=ahead + 1)).isoformat(),
            "timeZone": KST.key,
            "singleEvents": "true",
            "orderBy": "startTime",
            "maxResults": limit,
        },
    )

    return {
        "now": now.isoformat(timespec="milliseconds"),
        "events": [
            event_result(entry)
            for entry in page.get("items", [])
            if entry.get("start") and entry.get("end")
        ],
    }


def mail_search(token, query, limit):
    page = read_api(MAIL, token, {"q": query, "maxResults": limit})
    messages = []
    for item in page.get("messages", []):
        mail = read_api(
            f"{MAIL}/{item['id']}",
            token,
            {"format": "full", "fields": "id,labelIds,snippet,payload(headers)"},
        )
        headers = {
            h["name"].lower(): h.get("value", "")
            for h in mail["payload"].get("headers", [])
        }
        messages.append(
            {
                "id": mail["id"],
                "subject": headers.get("subject", ""),
                "from": headers.get("from", ""),
                "date": headers.get("date", ""),
                "snippet": mail.get("snippet", ""),
                "unread": "UNREAD" in mail.get("labelIds", []),
            }
        )
    return {"messages": messages}


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.words = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"head", "script", "style"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in {"head", "script", "style"} and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.words.append(data)


def mail_read(token, message_id):
    item = read_api(f"{MAIL}/{message_id}", token, {"format": "raw"})
    encoded = item["raw"]
    message = BytesParser(policy=policy.default).parsebytes(
        base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    )
    part = message.get_body(preferencelist=("plain", "html"))
    body = part.get_content() if part else ""
    if part and part.get_content_subtype() == "html":
        parser = VisibleText()
        parser.feed(body)
        parser.close()
        body = " ".join(" ".join(parser.words).split())
    return {
        "id": message_id,
        "subject": str(message.get("subject", "")),
        "from": str(message.get("from", "")),
        "body": body[:6000],
    }
