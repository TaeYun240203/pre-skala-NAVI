import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

AGENT_TIMEOUT_S = 540
CHROMIUM = "/opt/skala/browse-venv/bin/chromium-no-sandbox"


async def browse(request):
    from browser_use import Agent, Browser, ChatOpenAI

    origin, secrets = request["origin"], request["secrets"]
    home = Path(os.environ["HOME"])
    workspace = tempfile.mkdtemp(prefix="browse-")
    try:
        browser = Browser(
            "chromium",
            executable_path=CHROMIUM,
            headless=False,
            user_data_dir=str(home / "chromium"),
            allowed_domains=[origin],
        )
        agent = Agent(
            request["task"],
            llm=ChatOpenAI(os.environ["BROWSE_MODEL"]),
            browser=browser,
            sensitive_data={origin: secrets} if secrets else None,
            use_vision=False,
            judge=False,
            workspace=workspace,
        )
        history = await agent.run(timeout=AGENT_TIMEOUT_S)
        text = history.final_result()
        if text is None:
            raise RuntimeError("; ".join(history.errors()) or "브라우저 작업을 마치지 못했습니다.")
        return text
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


def main():
    reply_fd = os.dup(1)
    # browser-use와 Chromium이 표준 출력에 쓰는 내용이 결과 줄과 섞이지 않도록 1번을 2번으로 돌립니다.
    os.dup2(2, 1)
    try:
        request = json.loads(sys.stdin.readline())
        reply = {"ok": True, "result": asyncio.run(browse(request))}
    except (OSError, RuntimeError, ValueError, LookupError, TypeError, ImportError) as error:
        reply = {"ok": False, "message": str(error) or type(error).__name__}
    with os.fdopen(reply_fd, "w", encoding="utf-8") as out:
        out.write(json.dumps(reply, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
