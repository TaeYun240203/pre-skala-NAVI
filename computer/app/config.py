import os
from dataclasses import dataclass

DEFAULT_BACKEND_URL = "http://account"
DEFAULT_SUPERVISOR_URL = "http://workspace:8100"
DEFAULT_START_WAIT_S = 20.0


@dataclass(frozen=True)
class Settings:
    backend_url: str
    app_token: str | None
    internal_token: str | None
    workspace_supervisor_url: str = DEFAULT_SUPERVISOR_URL
    workspace_provision_token: str | None = None
    workspace_start_wait_s: float = DEFAULT_START_WAIT_S


def load_settings():
    backend_url = os.environ.get("BACKEND_URL", "").strip().rstrip("/").strip()
    supervisor_url = os.environ.get("WORKSPACE_SUPERVISOR_URL", "").strip().rstrip("/").strip()
    wait_s = os.environ.get("WORKSPACE_START_WAIT_S", "").strip()
    return Settings(
        backend_url or DEFAULT_BACKEND_URL,
        os.environ.get("APP_TOKEN") or None,
        os.environ.get("INTERNAL_TOKEN") or None,
        supervisor_url or DEFAULT_SUPERVISOR_URL,
        os.environ.get("WORKSPACE_PROVISION_TOKEN") or None,
        float(wait_s) if wait_s else DEFAULT_START_WAIT_S,
    )
