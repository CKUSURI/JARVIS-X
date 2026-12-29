"""Diagnostic only. The host supplies an already trusted local stdio MCP session."""
import asyncio
import re

from app_tools import APPS


async def window_hint(local_session, alias, *, allow_title_scan=False):
    """Return a possible title match or None. Never authorize actions with this."""
    if allow_title_scan is not True or alias not in ("блокнот", "калькулятор"):
        return None
    if APPS.get(alias) not in ("notepad", "calculator"):
        return None
    try:
        result = await asyncio.wait_for(local_session.call_tool("WaitFor", arguments={
            "condition": "window_exists", "window_name": alias.capitalize(),
            "timeout": 1.0, "interval": 0.25, "use_dom": False,
        }), timeout=2.0)
        if result.isError is not False or len(result.content) != 1:
            return None
        item = result.content[0]
        if item.type != "text" or not isinstance(item.text, str) or len(item.text) > 2048:
            return None
        match = re.fullmatch(
            r"WaitFor condition 'window_exists' satisfied after [0-9]+\.[0-9]{2}s and "
            r"[1-9][0-9]* attempt\(s\): window (.+) is open\.", item.text)
        if match and alias in match[1].casefold():
            return "possible_match"
    except Exception:
        # Errors may contain private titles. asyncio cancellation still propagates.
        return None
    return None
