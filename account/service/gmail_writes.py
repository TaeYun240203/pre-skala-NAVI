import base64
from datetime import UTC
from email.message import EmailMessage

from .google_access import read_api, write_api
from .google_writes import WriteFailure, approval_time
from .workspace import MAIL

DRAFTS = "https://gmail.googleapis.com/gmail/v1/users/me/drafts"


class GmailWrites:
    def __init__(self, google, ledger):
        self.google = google
        self.ledger = ledger

    def create(self, owner: int, args):
        key = args["dedupe_key"]
        if key:
            with self.ledger.store.engine.connect() as conn:
                prior = self.ledger.find(conn, owner, key=key)
                if prior:
                    return self.ledger.replay(prior, "draft")
        token = self.google.for_service(owner, "gmail", write=True)
        with self.ledger.transaction(owner) as conn:
            if key:
                prior = self.ledger.find(conn, owner, key=key)
                if prior:
                    return self.ledger.replay(prior, "draft")
            email = EmailMessage()
            subject = args["subject"]
            message = {}
            reply_id = args["reply_to_message_id"]
            try:
                email["To"] = ", ".join(args["to"])
                if args["cc"]:
                    email["Cc"] = ", ".join(args["cc"])
                if reply_id:
                    original = read_api(f"{MAIL}/{reply_id}", token, {"format": "metadata"})
                    headers = {
                        header["name"].lower(): header.get("value", "")
                        for header in original["payload"].get("headers", [])
                    }
                    email["In-Reply-To"] = headers.get("message-id", "")
                    email["References"] = " ".join(
                        value for value in (headers.get("references"), headers.get("message-id")) if value
                    )
                    message["threadId"] = original["threadId"]
                    if not subject:
                        subject = "Re: " + headers.get("subject", "")
                email["Subject"] = subject
            except ValueError:
                raise WriteFailure("bad_argument", "메일 헤더에 줄바꿈을 넣을 수 없습니다.") from None
            email.set_content(args["body"])
            message["raw"] = base64.urlsafe_b64encode(email.as_bytes()).decode()
            draft = write_api("POST", DRAFTS, token, {"message": message})
            result = {
                "draft_id": draft["id"], "to": args["to"], "cc": args["cc"],
                "subject": subject, "thread_id": draft.get("message", {}).get("threadId"),
                "duplicate": False,
            }
            self.ledger.record(conn, owner, key or f"draft:{draft['id']}", "draft", draft["id"], result)
            return result

    def send_check(self, conn, owner: int, args):
        approved = approval_time(args["approved_at"])
        if approved is None:
            raise WriteFailure("needs_approval", "메일을 보내려면 채팅에서 승인이 필요합니다.")
        draft_id, key = args["draft_id"], args["dedupe_key"]
        draft = self.ledger.find(conn, owner, kind="draft", google_id=draft_id)
        if draft is None:
            raise WriteFailure("not_owned", "이 사용자의 도구로 만든 초안이 아닙니다.")
        created = draft["created_at"]
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        if created >= approved:
            raise WriteFailure("needs_approval", "초안을 사용자에게 보여 주고 이후 대화 차례에서 보내 주세요.")
        prior = self.ledger.find(conn, owner, key=key) if key else None
        prior = prior or self.ledger.find(conn, owner, kind="send", google_id=draft_id)
        if prior:
            return self.ledger.replay(prior, "send")
        return None

    def send(self, owner: int, args):
        with self.ledger.store.engine.connect() as conn:
            prior = self.send_check(conn, owner, args)
            if prior:
                return prior
        token = self.google.for_service(owner, "gmail", write=True)
        draft_id, key = args["draft_id"], args["dedupe_key"]
        with self.ledger.transaction(owner) as conn:
            prior = self.send_check(conn, owner, args)
            if prior:
                return prior
            sent = write_api("POST", f"{DRAFTS}/send", token, {"id": draft_id})
            result = {
                "message_id": sent["id"], "thread_id": sent.get("threadId"),
                "draft_id": draft_id, "duplicate": False,
            }
            self.ledger.record(conn, owner, key or f"send:{draft_id}", "send", draft_id, result)
            return result
