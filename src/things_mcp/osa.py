"""Talking to Things: osascript (JXA + AppleScript) and things:/// URLs.

Script text is always fixed. User values only travel as data: one JSON argv entry
for JXA, positional argv entries for AppleScript, percent-encoded query values for URLs.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from importlib.resources import files
from typing import Any
from urllib.parse import quote

from mcp.server.mcpserver.exceptions import ToolError

TIMEOUT_S = 90
_JXA = files(__package__).joinpath("things.js").read_text(encoding="utf-8")

# JXA's `move` fails against Things with -1700, so moving to a built-in list uses AppleScript.
# argv = {item id, list id}
_MOVE = """
on run argv
  tell application id "com.culturedcode.ThingsMac"
    move to do id (item 1 of argv) to list id (item 2 of argv)
  end tell
  return "ok"
end run
"""

TOKEN_ENV = "THINGS_AUTH_TOKEN"


def _explain(message: str, code: Any) -> str:
    """Turn an osascript/JXA error into something a person can act on."""
    msg = (message or "").strip()
    if code == -1743 or "Not authorized to send Apple events" in msg or "-1743" in msg:
        return (
            "Automation permission for Things is missing. Open System Settings > Privacy & Security > "
            "Automation, find the app running this server (e.g. Claude) and turn on 'Things3'. "
            "If it isn't listed, call a tool again and accept the macOS prompt."
        )
    if code == -600 or "-600" in msg:
        return "Things 3 isn't running and couldn't be launched. Open Things and try again."
    if "Application can't be found" in msg:
        return "Things 3 doesn't appear to be installed."
    if code == -1712 or "timed out" in msg.lower():
        return "Things didn't respond in time. It may be busy or showing a dialog; try again."
    if code == "user":
        return msg
    return f"Things/AppleScript error: {msg}" + (f" (code {code})" if code is not None else "")


async def _exec(*argv: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), TIMEOUT_S)
    except TimeoutError:
        proc.kill()
        raise ToolError(
            f"Timed out after {TIMEOUT_S}s. macOS may be waiting for you to answer an Automation "
            "permission prompt, or Things is unresponsive."
        ) from None
    if proc.returncode != 0:
        stderr = err.decode(errors="replace").strip()
        m = re.search(r"\((-?\d+)\)\s*$", stderr)
        stderr = re.sub(r"^.*?execution error:\s*", "", stderr)
        raise ToolError(_explain(stderr, int(m.group(1)) if m else None))
    return out.decode(errors="replace")


async def jxa(op: str, args: dict[str, Any] | None = None) -> Any:
    """Run one operation from things.js."""
    stdout = await _exec(
        "/usr/bin/osascript", "-l", "JavaScript", "-e", _JXA, "--", json.dumps({"op": op, "args": args or {}})
    )
    try:
        out = json.loads(stdout)
    except json.JSONDecodeError:
        raise ToolError(f"Unexpected osascript output: {stdout[:300]!r}") from None
    if not out.get("ok"):
        raise ToolError(_explain(out.get("error", ""), out.get("code")))
    return out["result"]


async def move_to_list(item_id: str, list_id: str) -> None:
    await _exec("/usr/bin/osascript", "-l", "AppleScript", "-e", _MOVE, "--", item_id, list_id)


def _url(command: str, params: dict[str, Any]) -> str:
    parts = []
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, bool):
            value = "true" if value else "false"
        parts.append(f"{key}={quote(str(value), safe='')}")
    return f"things:///{command}?" + "&".join(parts)


async def open_url(command: str, params: dict[str, Any]) -> None:
    """Send a things:/// command in the background (-g keeps Things from stealing focus)."""
    await _exec("/usr/bin/open", "-g", _url(command, params))


def auth_token() -> str:
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        raise ToolError(
            f"This change needs Things' URL auth token. In Things open Settings > General > "
            f"Enable Things URLs > Manage, copy the token and set it as {TOKEN_ENV} in the MCP "
            "server's env, then restart the app."
        )
    return token


async def find_new(kind: str, title: str, since_ms: int) -> str:
    """Wait for an item created by a things:/// command to appear and return its id."""
    deadline = time.monotonic() + 8
    while True:
        found = await jxa("findNew", {"kind": kind, "title": title, "since": since_ms})
        if found:
            return found
        if time.monotonic() > deadline:
            raise ToolError(
                f"Things didn't confirm the new {kind}. Check that Things URLs are enabled "
                "(Settings > General > Enable Things URLs) and look for it in Things."
            )
        await asyncio.sleep(0.4)
