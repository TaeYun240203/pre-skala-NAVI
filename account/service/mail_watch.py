import asyncio
import logging
from datetime import datetime
from email.utils import parseaddr

import requests
import sqlalchemy as sa

from .google_access import GoogleFailure, read_api
from .storage import gmail_cursor, permissions, users
from .workspace import KST, MAIL

log = logging.getLogger(__name__)
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
RETRY_STATUSES = {401, 403, 408, 429}  # auth or throttling: keep the cursor and resend later
EXCLUDED = {"SENT", "CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL", "CATEGORY_FORUMS", "SPAM", "TRASH"}


class MailWatch:
    def __init__(self, store, google, env):
        self.store = store
        self.google = google
        self.seconds = float(env.get("MAIL_POLL_SECONDS", "60"))
        self.url = env.get("HARNESS_TRIGGER_URL", "http://harness/harness/v1/triggers")
        self.token = env.get("INTERNAL_TOKEN", "")

    def save_cursor(self, owner, history_id):
        stmt = self.store.insert(gmail_cursor).values(owner=owner, history_id=history_id)
        with self.store.engine.begin() as conn:
            conn.execute(stmt.on_conflict_do_update(
                index_elements=[gmail_cursor.c.owner],
                set_={"history_id": history_id, "updated_at": sa.func.now()},
            ))

    def poll_owner(self, user):
        owner = user["id"]
        access = self.google.for_service(owner, "gmail")
        with self.store.engine.connect() as conn:
            cursor = conn.scalar(sa.select(gmail_cursor.c.history_id).where(
                gmail_cursor.c.owner == owner,
            ))
        if cursor is None:
            self.save_cursor(owner, read_api(f"{GMAIL}/profile", access)["historyId"])
            log.info("mail baseline owner=%s", owner)
            return

        params = {"startHistoryId": cursor, "historyTypes": "messageAdded", "labelId": "INBOX"}
        candidates = set()
        while True:
            try:
                page = read_api(f"{GMAIL}/history", access, params)
            except GoogleFailure as error:
                if error.status != 404:
                    raise
                self.save_cursor(owner, read_api(f"{GMAIL}/profile", access)["historyId"])
                log.info("mail cursor reset owner=%s", owner)
                return
            for record in page.get("history", []):
                for added in record.get("messagesAdded", []):
                    candidates.add(added["message"]["id"])
            if not page.get("nextPageToken"):
                break
            params["pageToken"] = page["nextPageToken"]

        messages = []
        for message_id in sorted(candidates):
            try:
                mail = read_api(f"{MAIL}/{message_id}", access, {
                    "format": "metadata", "metadataHeaders": ["From", "Subject"],
                })
            except GoogleFailure as error:
                if error.status != 404:
                    raise
                continue  # deleted between the history read and this read
            labels = set(mail.get("labelIds", []))
            if not {"INBOX", "UNREAD"} <= labels or EXCLUDED.intersection(labels):
                continue
            headers = {
                header["name"].lower(): header.get("value", "")
                for header in mail.get("payload", {}).get("headers", [])
            }
            sender = headers.get("from", "")
            if user["email"] and parseaddr(sender)[1].casefold() == user["email"].casefold():
                continue
            received = int(mail["internalDate"])
            messages.append((received, {
                "type": "mail", "message_id": mail["id"],
                "thread_id": mail.get("threadId"), "from": sender[:320],
                "subject": headers.get("subject", "")[:300],
                "snippet": mail.get("snippet", "")[:500],
                "received_at": datetime.fromtimestamp(received / 1000, KST).isoformat(timespec="milliseconds"),
            }))

        messages.sort(key=lambda item: item[0], reverse=True)
        sent = 0
        for _, body in messages[:5]:
            try:
                response = requests.post(self.url, json=body, headers={
                    "X-User-Id": user["user_id"], "X-Internal-Token": self.token,
                    "Content-Type": "application/json",
                }, timeout=5, allow_redirects=False)
            except requests.RequestException:
                log.warning("mail delivery failed owner=%s sent=%s", owner, sent)
                return
            if 200 <= response.status_code < 300:
                sent += 1
            elif 400 <= response.status_code < 500 and response.status_code not in RETRY_STATUSES:
                log.warning("mail trigger rejected owner=%s", owner)
            else:
                log.warning("mail delivery failed owner=%s sent=%s", owner, sent)
                return
        self.save_cursor(owner, page["historyId"])
        log.info("mail polled owner=%s candidates=%s sent=%s", owner, len(candidates), sent)

    def cycle(self):
        with self.store.engine.connect() as conn:
            owners = conn.execute(sa.select(users).join(
                permissions, permissions.c.owner == users.c.id,
            ).where(permissions.c.service == "gmail")).mappings().all()
        for user in owners:
            try:
                self.poll_owner(user)
            except Exception as error:
                log.warning("mail owner failed owner=%s error=%s", user["id"], type(error).__name__)
        log.info("mail cycle owners=%s", len(owners))

    async def run(self, stop):
        log.info("mail poller started")
        try:
            while not stop.is_set():
                try:
                    await asyncio.to_thread(self.cycle)
                except Exception as error:
                    log.warning("mail cycle failed error=%s", type(error).__name__)
                try:
                    await asyncio.wait_for(stop.wait(), timeout=self.seconds)
                except TimeoutError:
                    continue
        finally:
            log.info("mail poller stopped")
