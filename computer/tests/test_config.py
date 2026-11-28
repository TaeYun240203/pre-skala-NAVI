from app.config import DEFAULT_BACKEND_URL, load_settings


def test_c1_defaults_follow_main_services(monkeypatch):
    for name in ("BACKEND_URL", "APP_TOKEN", "INTERNAL_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    settings = load_settings()
    assert settings.backend_url == DEFAULT_BACKEND_URL == "http://account"
    assert settings.app_token is None and settings.internal_token is None


def test_c2_environment_overrides(monkeypatch):
    monkeypatch.setenv("BACKEND_URL", " http://backend.test/ ")
    monkeypatch.setenv("APP_TOKEN", "앱")
    monkeypatch.setenv("INTERNAL_TOKEN", "내부")
    assert load_settings() == load_settings().__class__("http://backend.test", "앱", "내부")
