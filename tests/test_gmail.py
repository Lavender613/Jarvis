import asyncio
import base64
import email
from email import policy
from email.message import EmailMessage
from typing import Any

import pytest
from googleapiclient.errors import HttpError
from httplib2 import Response

import jarvis.tools.server as server_module
from jarvis.config import Settings
from jarvis.tools import gmail
from jarvis.tools.server import draft_mail, read_mail, search_mail, server


def _b64(text: str, charset: str = "utf-8") -> str:
    return base64.urlsafe_b64encode(text.encode(charset)).decode("ascii").rstrip("=")


def _headers(**values: str) -> list[dict[str, str]]:
    return [{"name": name.replace("_", "-"), "value": value} for name, value in values.items()]


class _Request:
    def __init__(self, result: dict[str, Any] | None = None, error: int | None = None):
        self.result = result or {}
        self.error = error

    def execute(self) -> dict[str, Any]:
        if self.error is not None:
            raise HttpError(Response({"status": self.error}), b"{}")
        return self.result


class FakeGmail:
    """模擬 googleapiclient 的 service.users().messages()／drafts()。"""

    def __init__(
        self,
        messages: dict[str, dict[str, Any]] | None = None,
        next_page: bool = False,
        error: int | None = None,
    ):
        self.messages_by_id = messages or {}
        self.next_page = next_page
        self.error = error
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def users(self) -> "FakeGmail":
        return self

    def messages(self) -> "FakeGmail":
        return self

    def drafts(self) -> "FakeGmail":
        return self

    def list(self, **kwargs: Any) -> _Request:
        self.calls.append(("list", kwargs))
        result: dict[str, Any] = {"messages": [{"id": i} for i in self.messages_by_id]}
        if self.next_page:
            result["nextPageToken"] = "next"
        return _Request(result, self.error)

    def get(self, **kwargs: Any) -> _Request:
        self.calls.append(("get", kwargs))
        message = self.messages_by_id.get(kwargs["id"])
        return _Request(message, self.error if message else 404)

    def create(self, **kwargs: Any) -> _Request:
        self.calls.append(("create", kwargs))
        return _Request({"id": "draft-1"}, self.error)


def _message(msg_id: str = "m1", **extra: Any) -> dict[str, Any]:
    message: dict[str, Any] = {
        "id": msg_id,
        "threadId": "t1",
        "labelIds": ["INBOX", "UNREAD"],
        "snippet": "明天的會議改到 &quot;三點&quot;",
        "payload": {
            "mimeType": "text/plain",
            "headers": _headers(
                From="王小明 <ming@example.com>",
                To="me@example.com",
                Subject="會議時間",
                Date="Tue, 08 Dec 2026 09:30:00 +0800",
                Message_ID="<abc@example.com>",
            ),
            "body": {"data": _b64("明天的會議改到三點。")},
        },
    }
    message.update(extra)
    return message


def test_search_returns_summaries_newest_first() -> None:
    service = FakeGmail({"m1": _message()}, next_page=True)
    result = gmail.search(service, "is:unread", 50)
    [found] = result["messages"]
    assert found["from"] == "王小明 <ming@example.com>"
    assert found["subject"] == "會議時間"
    assert found["snippet"] == '明天的會議改到 "三點"'
    assert found["unread"] is True
    # 換成本機時間，格式到分鐘
    assert found["date"].startswith("2026-12-") and len(found["date"]) == len(
        "2026-12-08T09:30+08:00"
    )
    assert "more" in result
    # 數量上限是 MAX_RESULTS，只取標頭
    assert service.calls[0] == ("list", {"userId": "me", "q": "is:unread", "maxResults": 20})
    assert service.calls[1][1]["format"] == "metadata"


def test_read_prefers_plain_text_and_lists_attachments() -> None:
    payload = {
        "mimeType": "multipart/mixed",
        "headers": _headers(From="a@example.com", Subject="報價", Cc="b@example.com"),
        "parts": [
            {
                "mimeType": "multipart/alternative",
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": _b64("純文字版本")}},
                    {"mimeType": "text/html", "body": {"data": _b64("<p>HTML 版本</p>")}},
                ],
            },
            {"mimeType": "application/pdf", "filename": "報價單.pdf", "body": {}},
        ],
    }
    result = gmail.read(FakeGmail({"m1": _message(payload=payload)}), "m1")
    assert result["body"] == "純文字版本"
    assert result["attachments"] == ["報價單.pdf"]
    assert result["cc"] == "b@example.com"


def test_read_converts_html_only_mail() -> None:
    markup = (
        "<html><head><style>p{color:red}</style></head><body>"
        "<p>第一段&amp;內容</p><script>alert(1)</script><div>第二段</div></body></html>"
    )
    payload = {"mimeType": "text/html", "headers": [], "body": {"data": _b64(markup)}}
    result = gmail.read(FakeGmail({"m1": _message(payload=payload)}), "m1")
    assert result["body"] == "第一段&內容\n\n第二段"


def test_read_decodes_declared_charset() -> None:
    payload = {
        "mimeType": "text/plain",
        "headers": _headers(Content_Type='text/plain; charset="big5"'),
        "body": {"data": _b64("繁體中文", "big5")},
    }
    result = gmail.read(FakeGmail({"m1": _message(payload=payload)}), "m1")
    assert result["body"] == "繁體中文"


def test_read_truncates_long_body() -> None:
    payload = {"mimeType": "text/plain", "headers": [], "body": {"data": _b64("字" * 5000)}}
    result = gmail.read(FakeGmail({"m1": _message(payload=payload)}), "m1")
    assert len(result["body"]) == gmail.BODY_CHARS
    assert "truncated" in result


@pytest.mark.parametrize(
    ("status", "message"),
    [(404, "找不到編號 x"), (403, "重新登入"), (500, "HTTP 500")],
)
def test_http_errors_are_explained(status: int, message: str) -> None:
    service = FakeGmail({"x": _message("x")}, error=status)
    with pytest.raises(gmail.MailError, match=message):
        gmail.read(service, "x")


def _sent_draft(service: FakeGmail) -> tuple[EmailMessage, dict[str, Any]]:
    [(_, kwargs)] = [call for call in service.calls if call[0] == "create"]
    raw = base64.urlsafe_b64decode(kwargs["body"]["message"]["raw"])
    parsed = email.message_from_bytes(raw, policy=policy.default)
    assert isinstance(parsed, EmailMessage)
    return parsed, kwargs["body"]["message"]


def test_new_draft_has_recipient_subject_and_body() -> None:
    service = FakeGmail()
    result = gmail.create_draft(service, "下午三點見。", to="ming@example.com", subject="確認")
    assert result["status"] == "drafted" and result["draft_id"] == "draft-1"
    assert "還沒寄出" in result["note"]
    parsed, message = _sent_draft(service)
    assert parsed["To"] == "ming@example.com" and parsed["Subject"] == "確認"
    assert parsed.get_content().strip() == "下午三點見。"
    assert "threadId" not in message


def test_reply_draft_keeps_thread_and_subject() -> None:
    service = FakeGmail({"m1": _message()})
    gmail.create_draft(service, "好，三點見。", reply_to_id="m1")
    parsed, message = _sent_draft(service)
    assert parsed["To"] == "王小明 <ming@example.com>"
    assert parsed["Subject"] == "Re: 會議時間"
    assert parsed["In-Reply-To"] == "<abc@example.com>"
    assert message["threadId"] == "t1"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"body": "內容"}, "收件者"),
        ({"body": "內容", "to": "不是信箱"}, "不是有效的 email"),
        ({"body": "  ", "to": "a@example.com"}, "不能是空的"),
    ],
)
def test_draft_rejects_bad_input(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        gmail.create_draft(FakeGmail(), **kwargs)


def test_module_has_no_send() -> None:
    # 決定紀錄 023：草稿權限可以寄信，程式裡不能有寄出的呼叫
    source = open(gmail.__file__, encoding="utf-8").read()
    assert ".send(" not in source


def test_mail_tools_use_service(monkeypatch: pytest.MonkeyPatch) -> None:
    service = FakeGmail({"m1": _message()})
    monkeypatch.setattr(server_module, "repo_settings", lambda: Settings())  # type: ignore[call-arg]
    monkeypatch.setattr(server_module, "_mail_service", lambda _settings: service)
    assert search_mail()["messages"][0]["id"] == "m1"
    assert read_mail("m1")["body"] == "明天的會議改到三點。"
    assert draft_mail("收到", reply_to_id="m1")["status"] == "drafted"


def test_mail_tool_permissions() -> None:
    tools = {t.name: t.meta for t in asyncio.run(server.list_tools())}
    assert tools["search_mail"] == {"jarvis/permission": "read"}
    assert tools["read_mail"] == {"jarvis/permission": "read"}
    assert tools["draft_mail"] == {"jarvis/permission": "reversible"}
