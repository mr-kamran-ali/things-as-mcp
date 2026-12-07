# things-mcp

A local [MCP](https://modelcontextprotocol.io) server for [Things 3](https://culturedcode.com/things/) on macOS.

It talks to Things only through `osascript` (JXA and AppleScript) and `things:///` URLs. It never
reads the Things database, so it needs **no Full Disk Access**. The only permission is
*Automation → Things*, which macOS asks for once for the app that runs the server (e.g. Claude).
Reinstalling Python or clearing the uv cache doesn't break it.

## Tools

| Area | Tools |
| --- | --- |
| Read | `get_list` (Inbox, Today, Upcoming, Anytime, Someday, Logbook, Trash), `get_item`, `search`, `get_projects`, `get_areas`, `get_tags`, `get_tagged_items` |
| To-dos | `add_todo`, `update_todo` (title, notes, move, when, deadline, tags, status, checklist, heading) |
| Projects | `add_project` (with to-dos and headings), `update_project` |
| Areas | `add_area`, `update_area`, `delete_area` |
| Tags | `add_tag`, `update_tag`, `delete_tag` |
| App | `delete_item` (to Trash), `show`, `log_completed`, `empty_trash` |

`when` takes `today`, `evening`, `tomorrow`, `anytime`, `someday` or `YYYY-MM-DD`, with an optional
reminder: `today@18:00`, `2027-01-15@09:30`.

### What Things doesn't expose to scripts

- Checklists, headings, This Evening and reminder times can be **set** but not read back.
- Calendar events and Reminders that Things shows in Today/Upcoming aren't available at all.
- Repeating to-dos can't be created or changed.

## How it works

- **AppleScript/JXA** does all reads and most writes. Every script is a fixed string; your values
  travel as data (a JSON argv entry), never as script text.
- **Things URLs** do what AppleScript can't: checklists, headings, This Evening and reminders.
  Creating with them needs no token. Changing those on an existing item needs the Things URL auth
  token in `THINGS_AUTH_TOKEN` (Things → Settings → General → Enable Things URLs → Manage).

## Setup

Requires macOS, Things 3 and [uv](https://docs.astral.sh/uv/).

```sh
cd ~/Projects/things-mcp && uv sync
```

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
"things": {
  "command": "/opt/homebrew/bin/uv",
  "args": ["run", "--directory", "/Users/kamranali/Projects/things-mcp", "--frozen", "things-mcp"],
  "env": { "THINGS_AUTH_TOKEN": "<optional, from Things settings>" }
}
```

On the first tool call macOS asks whether Claude may control Things: allow it. To change it later:
System Settings → Privacy & Security → Automation → Claude → Things3.

## Testing

`scripts/live_test.py` drives the server over MCP against the real Things app. It only creates
items prefixed `zz-mcp-test-`, moves them to the Trash afterwards and deletes its test area and
tags. It prints pass/fail and counts, never your own to-dos.

```sh
uv run scripts/live_test.py
THINGS_AUTH_TOKEN=... uv run scripts/live_test.py   # also tests edits that need the token
```

## Credits

The approach (fixed JXA scripts with JSON arguments, AppleScript for moves) is based on
[runeb/things-applescript-mcp](https://github.com/runeb/things-applescript-mcp) (MIT).
