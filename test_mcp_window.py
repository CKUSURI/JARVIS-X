import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from mcp_window import window_hint


class WindowTests(unittest.IsolatedAsyncioTestCase):
    async def test_denied(self):
        session = AsyncMock()
        await window_hint(session, "блокнот")
        await window_hint(session, "PowerShell", allow_title_scan=True)
        session.call_tool.assert_not_called()

    async def test_hint_only(self):
        session = AsyncMock()
        item = SimpleNamespace(type="text", text="WaitFor condition 'window_exists' satisfied after "
                               "0.02s and 1 attempt(s): window 'private — Блокнот' is open.")
        session.call_tool.return_value = SimpleNamespace(isError=False, content=[item])
        self.assertEqual(await window_hint(session, "блокнот", allow_title_scan=True), "possible_match")
        session.call_tool.assert_awaited_once_with("WaitFor", arguments={
            "condition": "window_exists", "window_name": "Блокнот", "timeout": 1.0,
            "interval": 0.25, "use_dom": False})
        item.text = "Click"
        self.assertIsNone(await window_hint(session, "блокнот", allow_title_scan=True))
        session.call_tool.side_effect = TimeoutError("private")
        self.assertIsNone(await window_hint(session, "блокнот", allow_title_scan=True))
