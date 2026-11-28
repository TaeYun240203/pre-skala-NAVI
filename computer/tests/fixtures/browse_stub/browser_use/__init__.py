import json
import os
import threading
from pathlib import Path


class ChatOpenAI:
    def __init__(self, model):
        self.model = model


class Browser:
    def __init__(self, kind, **options):
        self.kind, self.options = kind, options


class History:
    def __init__(self, text, error=None):
        self.text, self.error = text, error

    def final_result(self):
        return self.text

    def errors(self):
        return [self.error] if self.error else []


class Agent:
    def __init__(self, task, llm, *, browser, sensitive_data, **options):
        self.task, self.llm, self.browser = task, llm, browser
        self.sensitive_data, self.options = sensitive_data, options

    async def run(self, timeout):
        record = {
            "task": self.task,
            "model": self.llm.model,
            "kind": self.browser.kind,
            "browser": self.browser.options,
            "sensitive_data": self.sensitive_data,
            "options": {k: v for k, v in self.options.items() if k != "workspace"},
            "timeout": timeout,
            "env": sorted(os.environ),
        }
        Path(os.environ["HOME"], "agent.json").write_text(json.dumps(record), encoding="utf-8")
        if "STUB:raise" in self.task:
            raise RuntimeError("stub agent failed")
        if "STUB:hang" in self.task:
            threading.Event().wait()
        if "STUB:incomplete" in self.task:
            return History(None, "stub stopped")
        if "STUB:echo" in self.task:
            values = [v for scoped in self.sensitive_data.values() for v in scoped.values()]
            return History("typed " + " and ".join(values))
        return History("로그인 완료")
