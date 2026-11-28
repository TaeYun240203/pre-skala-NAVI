from app.config import DEFAULT_BACKEND_URL, load_settings

ENV_NAMES = (
    "BACKEND_URL", "APP_TOKEN", "INTERNAL_TOKEN",
    "WORKSPACE_SUPERVISOR_URL", "WORKSPACE_PROVISION_TOKEN", "WORKSPACE_START_WAIT_S",
)


def test_c1_defaults_follow_main_services(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    settings = load_settings()
    assert settings.backend_url == DEFAULT_BACKEND_URL == "http://account"
    assert settings.app_token is None and settings.internal_token is None
    assert settings.workspace_supervisor_url == "http://workspace:8100"
    assert settings.workspace_provision_token is None and settings.workspace_start_wait_s == 20


def test_c2_environment_overrides(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BACKEND_URL", " http://backend.test/ ")
    monkeypatch.setenv("APP_TOKEN", "앱")
    monkeypatch.setenv("INTERNAL_TOKEN", "내부")
    assert load_settings() == load_settings().__class__("http://backend.test", "앱", "내부")


def test_c3_workspace_supervisor(monkeypatch):
    monkeypatch.setenv("WORKSPACE_SUPERVISOR_URL", " http://ws.test:8100/ ")
    monkeypatch.setenv("WORKSPACE_PROVISION_TOKEN", "자리")
    monkeypatch.setenv("WORKSPACE_START_WAIT_S", "2.5")
    settings = load_settings()
    assert settings.workspace_supervisor_url == "http://ws.test:8100"
    assert settings.workspace_provision_token == "자리" and settings.workspace_start_wait_s == 2.5
