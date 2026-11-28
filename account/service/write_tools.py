from typing import Annotated

from fastapi.concurrency import run_in_threadpool
from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from pydantic import Field

Title = Annotated[str, Field(min_length=1, max_length=200)]
Location = Annotated[str, Field(max_length=500)]
Description = Annotated[str, Field(max_length=4000)]
EventId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,1024}$")]
DedupeKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,200}$")]
Address = Annotated[str, Field(min_length=3, max_length=320, pattern="@")]
Recipients = Annotated[list[Address], Field(min_length=1, max_length=10)]
Copies = Annotated[list[Address], Field(max_length=10)]
Subject = Annotated[str, Field(max_length=300)]
Body = Annotated[str, Field(min_length=1, max_length=20000)]
MessageId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
DraftId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,256}$")]


def register_write_tools(server, execute, calendar, gmail):
    from .harness import ToolResult

    change = ToolAnnotations(readOnlyHint=False, destructiveHint=False)
    destructive = ToolAnnotations(readOnlyHint=False, destructiveHint=True)

    @server.tool(annotations=change)
    async def calendar_create_event(
        ctx: Context, title: Title, start: str, end: str, all_day: bool = False,
        location: Location | None = None, description: Description | None = None,
        dedupe_key: DedupeKey | None = None,
    ) -> ToolResult:
        """일정을 만듭니다. 종일 일정의 종료일은 포함하지 않습니다."""
        return await run_in_threadpool(execute, ctx, calendar.create, {
            "title": title, "start": start, "end": end, "all_day": all_day,
            "location": location, "description": description, "dedupe_key": dedupe_key,
        })

    @server.tool(annotations=change)
    async def calendar_update_event(
        ctx: Context, event_id: EventId, title: Title | None = None,
        start: str | None = None, end: str | None = None, all_day: bool | None = None,
        location: Location | None = None, description: Description | None = None,
        approved_at: str | None = None,
    ) -> ToolResult:
        """보낸 필드만 수정합니다. 사용자 일정은 채팅 승인이 필요합니다."""
        supplied = ctx.request_context.params["arguments"]
        changes = {
            name: value for name, value in {
                "title": title, "start": start, "end": end, "all_day": all_day,
                "location": location, "description": description,
            }.items() if name in supplied
        }
        return await run_in_threadpool(execute, ctx, calendar.update, {
            "event_id": event_id, "approved_at": approved_at, **changes,
        })

    @server.tool(annotations=destructive)
    async def calendar_delete_event(
        ctx: Context, event_id: EventId, approved_at: str | None = None,
    ) -> ToolResult:
        """일정을 삭제합니다. 사용자 일정은 채팅 승인이 필요합니다."""
        return await run_in_threadpool(execute, ctx, calendar.delete, {
            "event_id": event_id, "approved_at": approved_at,
        })

    @server.tool(annotations=change)
    async def gmail_create_draft(
        ctx: Context, to: Recipients, body: Body, cc: Copies = [],
        subject: Subject = "", reply_to_message_id: MessageId | None = None,
        dedupe_key: DedupeKey | None = None,
    ) -> ToolResult:
        """메일 초안을 만듭니다. 보낼 내용은 사용자에게 보여 주세요."""
        return await run_in_threadpool(execute, ctx, gmail.create, {
            "to": to, "body": body, "cc": cc, "subject": subject,
            "reply_to_message_id": reply_to_message_id, "dedupe_key": dedupe_key,
        })

    @server.tool(annotations=destructive)
    async def gmail_send_draft(
        ctx: Context, draft_id: DraftId, approved_at: str | None = None,
        dedupe_key: DedupeKey | None = None,
    ) -> ToolResult:
        """이전 차례에서 만든 초안을 사용자가 채팅에서 승인한 뒤 보냅니다."""
        return await run_in_threadpool(execute, ctx, gmail.send, {
            "draft_id": draft_id, "approved_at": approved_at, "dedupe_key": dedupe_key,
        })
