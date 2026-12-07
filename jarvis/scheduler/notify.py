"""Windows 通知（決定紀錄 010）：用 PowerShell 呼叫系統內建的 WinRT toast，不需額外套件。"""

import os
import subprocess
from xml.sax.saxutils import escape

# 借用 Windows PowerShell 已註冊的 AppID，通知才會顯示（自訂 AppID 要先在系統註冊）
_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
_TIMEOUT = 15

# 通知內容用環境變數傳入，不拼進指令，避免內容裡的引號或符號被當成 PowerShell 語法
_SCRIPT = f"""
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime]
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($env:JARVIS_TOAST_XML)
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_APP_ID}').Show($toast)
"""  # noqa: E501


def toast_xml(title: str, body: str) -> str:
    return (
        "<toast><visual><binding template='ToastGeneric'>"
        f"<text>{escape(title)}</text><text>{escape(body)}</text>"
        "</binding></visual></toast>"
    )


def show_toast(title: str, body: str) -> None:
    """跳出 Windows 通知；失敗時丟出 RuntimeError。"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
        env={**os.environ, "JARVIS_TOAST_XML": toast_xml(title, body)},
        capture_output=True,
        timeout=_TIMEOUT,
        check=False,
    )
    if proc.returncode != 0:
        error = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Windows 通知失敗（exit code {proc.returncode}）：{error}")
