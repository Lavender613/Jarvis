"""Google 帳號登入（決定紀錄 022、023）：行事曆與 Gmail 共用同一個 OAuth 用戶端與 token。

OAuth 用戶端（client secret）與登入後的 token 都放在 JARVIS_DATA_DIR，不進版控。
第一次使用、token 失效或權限範圍改變時，在 repo 資料夾執行
`uv run python -m jarvis.tools.google_auth` 登入。
"""

from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

# calendar.events 先為之後的新增、修改行程準備（目前工具只讀）；
# gmail.compose 是建草稿需要的最小權限，但 Google 也允許它寄信，JARVIS 的工具不寫寄信功能
SCOPES = [
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
]
CLIENT_SECRET_FILE = "google_client_secret.json"
TOKEN_FILE = "google_token.json"
LOGIN_COMMAND = "uv run python -m jarvis.tools.google_auth"


class GoogleError(RuntimeError):
    """還沒登入、token 失效、權限不足，或 Google 回應錯誤。"""


def load_credentials(data_dir: Path) -> Credentials:
    """讀登入後的 token；過期就用 refresh token 換新並存回檔案。"""
    token_path = data_dir / TOKEN_FILE
    if not token_path.exists():
        raise GoogleError(f"還沒登入 Google：請在 jarvis 資料夾執行 {LOGIN_COMMAND}")
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    # 讀檔時指定的 SCOPES 不會檢查 token 實際有的權限，舊 token（只有行事曆唯讀）要重新登入
    if not creds.has_scopes(SCOPES):
        raise GoogleError(f"Google 的登入權限不足（新增了 Gmail）：請執行 {LOGIN_COMMAND} 重新登入")
    if creds.valid:
        return creds
    if not creds.refresh_token:
        raise GoogleError(f"Google 的登入已失效：請執行 {LOGIN_COMMAND} 重新登入")
    try:
        creds.refresh(Request())
    except RefreshError as err:
        # OAuth 應用程式停在「測試」狀態時，refresh token 7 天就會失效
        raise GoogleError(f"Google 的登入已失效（{err}）：請執行 {LOGIN_COMMAND} 重新登入") from err
    token_path.write_text(creds.to_json(), encoding="utf-8")
    return creds


def login(data_dir: Path) -> Path:
    """開瀏覽器登入 Google、同意權限，把 token 存到資料夾，回傳 token 路徑。"""
    secret_path = data_dir / CLIENT_SECRET_FILE
    if not secret_path.exists():
        raise GoogleError(
            f"找不到 OAuth 用戶端檔案 {secret_path}："
            "請把 Google Cloud 下載的 JSON 改名放到這裡（決定紀錄 022）"
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
    creds = flow.run_local_server(port=0)
    data_dir.mkdir(parents=True, exist_ok=True)
    token_path = data_dir / TOKEN_FILE
    token_path.write_text(creds.to_json(), encoding="utf-8")
    return token_path


if __name__ == "__main__":
    from jarvis.config import get_settings

    path = login(get_settings().data_dir)
    print(f"已登入 Google（日曆、Gmail），token 存在 {path.resolve()}")
