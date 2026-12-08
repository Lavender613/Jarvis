import json
from pathlib import Path

import pytest

from jarvis.tools import google_auth


def test_missing_token_asks_to_login(tmp_path: Path) -> None:
    with pytest.raises(google_auth.GoogleError, match=r"python -m jarvis\.tools\.google_auth"):
        google_auth.load_credentials(tmp_path)


def test_login_without_client_secret_explains(tmp_path: Path) -> None:
    with pytest.raises(google_auth.GoogleError, match="google_client_secret.json"):
        google_auth.login(tmp_path)


def test_old_calendar_only_token_asks_to_login_again(tmp_path: Path) -> None:
    # 022 的 token 只有行事曆唯讀，加了 Gmail 後要重新登入
    token = {
        "token": "x",
        "refresh_token": "y",
        "client_id": "id",
        "client_secret": "secret",
        "token_uri": "https://oauth2.googleapis.com/token",
        "scopes": ["https://www.googleapis.com/auth/calendar.readonly"],
    }
    (tmp_path / google_auth.TOKEN_FILE).write_text(json.dumps(token), encoding="utf-8")
    with pytest.raises(google_auth.GoogleError, match="重新登入"):
        google_auth.load_credentials(tmp_path)


def test_scopes_cannot_send_beyond_compose() -> None:
    # 不要求完整的 Gmail 權限（mail.google.com）或 gmail.send
    assert "https://mail.google.com/" not in google_auth.SCOPES
    assert "https://www.googleapis.com/auth/gmail.send" not in google_auth.SCOPES
