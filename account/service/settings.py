import os
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def load_local_settings():
    path = ROOT / ".env"
    if not path.is_file():
        return dict(os.environ)
    local = dotenv_values(path, interpolate=False)
    settings = {**local, **os.environ}
    for key in (
        "GOOGLE_SERVER_CLIENT_ID",
        "GOOGLE_IOS_CLIENT_ID",
        "GOOGLE_CLIENT_SECRET",
        "GOOGLE_REDIRECT_URI",
        "SLACK_CLIENT_ID",
        "SLACK_CLIENT_SECRET",
        "SLACK_REDIRECT_URI",
        "ENCRYPTION_KEY",
        "INTERNAL_TOKEN",
    ):
        settings[key] = local.get(key) or ""
    return settings
