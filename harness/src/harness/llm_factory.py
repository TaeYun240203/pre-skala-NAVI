"""Build the LLM for `HARNESS_LLM_PROVIDER`.

`scripted` replays the JSON file named by `HARNESS_SCRIPT_PATH` (unset = empty script, so
every turn ends silent). The file is a JSON list of model replies, consumed in order across
all turns and users; once it runs out every further step replies with no tool calls:

    [
      {"text": null, "tool_calls": [{"id": "c1", "name": "send_chat", "args": {"text": "hi"}}]},
      {"text": "done", "tool_calls": []}
    ]

Each reply may also set the other `LLMReply` fields (`raw_assistant_content`, `tokens_in`,
`tokens_out`, `stop`); omitted fields take their defaults.

`openai` / `anthropic` construct `OpenAILLM(settings)` / `AnthropicLLM(settings)` from
`harness.adapters.llm` (todo 10). `none` (no provider chosen and no key) builds
`UnconfiguredLLM`, whose every call raises `LLMNotConfigured`.
"""

import os
from pathlib import Path

from pydantic import TypeAdapter

from harness.adapters.llm import LLM, LLMReply, UnconfiguredLLM
from harness.config import ConfigurationError, Settings
from harness.fakes.scripted_llm import ScriptedLLM

SCRIPT = TypeAdapter(list[LLMReply])
PROVIDER_CLASSES = {"openai": "OpenAILLM", "anthropic": "AnthropicLLM"}


def load_script(path: str | None) -> list[LLMReply]:
    if not path:
        return []
    try:
        return SCRIPT.validate_json(Path(path).read_bytes())
    except (OSError, ValueError) as error:
        raise ConfigurationError(f"HARNESS_SCRIPT_PATH={path} is not a readable reply script: {error}") from error


def build_llm(settings: Settings) -> LLM:
    if settings.llm_provider == "scripted":
        return ScriptedLLM(load_script(os.environ.get("HARNESS_SCRIPT_PATH")))
    if settings.llm_provider == "none":
        return UnconfiguredLLM()
    name = PROVIDER_CLASSES[settings.llm_provider]
    from harness.adapters import llm as adapters  # lazy: provider SDKs load only when selected

    provider = getattr(adapters, name, None)
    if provider is None:
        raise ConfigurationError(
            f"HARNESS_LLM_PROVIDER={settings.llm_provider} needs harness.adapters.llm.{name}, "
            "which is not implemented yet (plan todo 10)"
        )
    return provider(settings)
