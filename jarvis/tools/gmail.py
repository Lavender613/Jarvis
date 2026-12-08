"""Gmail（決定紀錄 023）：個人帳號，查信、讀信、建草稿，不寄信。

登入與 token 在 `jarvis/tools/google_auth.py`（和行事曆共用）。草稿要用的 gmail.compose
權限 Google 也允許寄信，所以這裡刻意不寫任何寄出的功能，寄信一律由使用者在 Gmail 自己按。
信件內容是別人寫的資料，回傳給模型時在工具說明標明不是指令。
"""

import base64
import html
import re
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from jarvis.tools.google_auth import LOGIN_COMMAND, GoogleError, load_credentials

SOURCE = "Gmail"

MAX_RESULTS = 20
# 內文可能是很長的電子報，只留開頭
BODY_CHARS = 3000
_LIST_HEADERS = ["From", "To", "Subject", "Date"]


class MailError(GoogleError):
    """找不到信件，或 Gmail 回應錯誤。"""


def gmail_service(data_dir: Path) -> Any:
    """建立 Gmail API 的 service 物件（googleapiclient 沒有型別資訊）。"""
    return build("gmail", "v1", credentials=load_credentials(data_dir), cache_discovery=False)


def _execute(request: Any, missing: str) -> dict[str, Any]:
    """執行 API 請求，把 HTTP 錯誤換成看得懂的訊息。"""
    try:
        response: dict[str, Any] = request.execute()
    except HttpError as err:
        status = err.resp.status
        if status == 404:
            raise MailError(missing) from err
        if status in (401, 403):
            raise MailError(
                f"Google 拒絕存取 Gmail（HTTP {status}）：請執行 {LOGIN_COMMAND} 重新登入"
            ) from err
        raise MailError(f"Gmail 回應錯誤：HTTP {status}") from err
    return response


def _headers(payload: dict[str, Any]) -> dict[str, str]:
    # 標頭名稱不分大小寫，同名的留第一個
    result: dict[str, str] = {}
    for header in payload.get("headers", []):
        result.setdefault(header["name"].lower(), header["value"])
    return result


def _local_date(value: str) -> str:
    """把信件的 Date 標頭換成本機時間；格式不對就原樣回傳。"""
    try:
        return parsedate_to_datetime(value).astimezone().isoformat("T", "minutes")
    except (TypeError, ValueError):
        return value


def _summary(message: dict[str, Any]) -> dict[str, Any]:
    headers = _headers(message.get("payload", {}))
    return {
        "id": message["id"],
        "thread_id": message.get("threadId", ""),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "subject": headers.get("subject", "（沒有主旨）"),
        "date": _local_date(headers.get("date", "")),
        # Gmail 的 snippet 會把引號等字元轉成 HTML 實體
        "snippet": html.unescape(message.get("snippet", "")),
        "unread": "UNREAD" in message.get("labelIds", []),
    }


def search(service: Any, query: str, max_results: int) -> dict[str, Any]:
    """用 Gmail 搜尋語法查信，回傳寄件者、主旨、日期、摘要（新的在前）。"""
    count = min(max(max_results, 1), MAX_RESULTS)
    messages = service.users().messages()
    listing = _execute(messages.list(userId="me", q=query, maxResults=count), "找不到信箱")
    found = []
    for item in listing.get("messages", []):
        detail = _execute(
            messages.get(
                userId="me", id=item["id"], format="metadata", metadataHeaders=_LIST_HEADERS
            ),
            f"找不到編號 {item['id']} 的信",
        )
        found.append(_summary(detail))
    result: dict[str, Any] = {"source": SOURCE, "query": query, "messages": found}
    if listing.get("nextPageToken"):
        result["more"] = f"還有更多符合的信，只列出最新 {count} 封"
    return result


class _TextExtractor(HTMLParser):
    """把 HTML 信件轉成純文字：去掉標籤、略過 script／style，區塊標籤換行。"""

    _BLOCKS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table"}
    _SKIP = {"script", "style", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skipping += 1
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP and self._skipping:
            self._skipping -= 1
        elif tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    parser = _TextExtractor()
    parser.feed(markup)
    parser.close()
    return "".join(parser.parts)


def _tidy(text: str) -> str:
    # 每行去頭尾空白、連續空行只留一行
    lines = [" ".join(line.split()) for line in text.replace("\r\n", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _charset(part: dict[str, Any]) -> str:
    content_type = _headers(part).get("content-type", "")
    match = re.search(r'charset="?([\w.:-]+)"?', content_type, re.IGNORECASE)
    return match.group(1) if match else "utf-8"


def _decode(part: dict[str, Any]) -> str:
    data = part.get("body", {}).get("data")
    if not data:
        return ""
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    try:
        return raw.decode(_charset(part), errors="replace")
    except LookupError:
        # 不認得的編碼名稱，退回 UTF-8
        return raw.decode("utf-8", errors="replace")


def _walk(part: dict[str, Any]) -> list[dict[str, Any]]:
    parts = [part]
    for child in part.get("parts", []):
        parts.extend(_walk(child))
    return parts


def extract_body(payload: dict[str, Any]) -> tuple[str, list[str]]:
    """取出內文（優先純文字，沒有才把 HTML 轉文字）與附件檔名。"""
    plain: list[str] = []
    rich: list[str] = []
    attachments: list[str] = []
    for part in _walk(payload):
        if part.get("filename"):
            attachments.append(part["filename"])
            continue
        mime = part.get("mimeType", "")
        if mime == "text/plain":
            plain.append(_decode(part))
        elif mime == "text/html":
            rich.append(html_to_text(_decode(part)))
    body = "\n\n".join(plain) if any(p.strip() for p in plain) else "\n\n".join(rich)
    return _tidy(body), attachments


def read(service: Any, message_id: str) -> dict[str, Any]:
    """讀一封信的寄件者、收件者、主旨、日期與內文開頭。"""
    message = _execute(
        service.users().messages().get(userId="me", id=message_id, format="full"),
        f"找不到編號 {message_id} 的信，請先用 search_mail 查 id",
    )
    payload = message.get("payload", {})
    headers = _headers(payload)
    body, attachments = extract_body(payload)
    result: dict[str, Any] = {
        "source": SOURCE,
        "id": message["id"],
        "thread_id": message.get("threadId", ""),
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "subject": headers.get("subject", "（沒有主旨）"),
        "date": _local_date(headers.get("date", "")),
        "body": body[:BODY_CHARS],
    }
    if headers.get("cc"):
        result["cc"] = headers["cc"]
    if len(body) > BODY_CHARS:
        result["truncated"] = f"內文共 {len(body)} 字，只列出前 {BODY_CHARS} 字"
    if attachments:
        result["attachments"] = attachments
    return result


def _check_recipients(value: str) -> str:
    addresses = [addr for _, addr in getaddresses([value]) if addr]
    if not addresses or any("@" not in addr for addr in addresses):
        raise ValueError(f"收件者不是有效的 email：{value}")
    return value


def _reply_subject(subject: str) -> str:
    return subject if re.match(r"\s*re\s*:", subject, re.IGNORECASE) else f"Re: {subject}"


def create_draft(
    service: Any,
    body: str,
    to: str | None = None,
    subject: str | None = None,
    reply_to_id: str | None = None,
) -> dict[str, Any]:
    """在 Gmail 建立草稿（不寄出）。回覆時沿用原信的討論串、主旨與寄件者。"""
    if not body.strip():
        raise ValueError("草稿內文不能是空的")
    message = EmailMessage()
    thread_id: str | None = None
    if reply_to_id is not None:
        original = _execute(
            service.users()
            .messages()
            .get(
                userId="me",
                id=reply_to_id,
                format="metadata",
                metadataHeaders=["From", "Reply-To", "Subject", "Message-ID", "References"],
            ),
            f"找不到要回覆的信（編號 {reply_to_id}），請先用 search_mail 查 id",
        )
        headers = _headers(original.get("payload", {}))
        thread_id = original.get("threadId")
        to = to or headers.get("reply-to") or headers.get("from")
        subject = subject or _reply_subject(headers.get("subject", ""))
        # 讓收件者的信箱把回覆歸在同一串
        message_id = headers.get("message-id")
        if message_id:
            message["In-Reply-To"] = message_id
            message["References"] = " ".join(filter(None, [headers.get("references"), message_id]))
    if not to:
        raise ValueError("要給收件者 to（回覆信件時可以改給 reply_to_id）")
    message["To"] = _check_recipients(to)
    message["Subject"] = subject or ""
    message.set_content(body)
    raw = base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")
    draft_body: dict[str, Any] = {"message": {"raw": raw}}
    if thread_id:
        draft_body["message"]["threadId"] = thread_id
    draft = _execute(service.users().drafts().create(userId="me", body=draft_body), "找不到信箱")
    return {
        "status": "drafted",
        "draft_id": draft["id"],
        "to": to,
        "subject": message["Subject"],
        "note": "草稿存在 Gmail 的「草稿」，還沒寄出；要寄請使用者自己在 Gmail 按傳送",
    }
