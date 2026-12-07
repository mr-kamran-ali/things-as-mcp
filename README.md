<div align="center">

# Things as MCP

**Let Claude read and manage your [Things 3](https://culturedcode.com/things/) to-dos, without Full Disk Access.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.14](https://img.shields.io/badge/python-3.14-3776AB?logo=python&logoColor=white)
![macOS](https://img.shields.io/badge/platform-macOS-000000?logo=apple&logoColor=white)
[![MCP](https://img.shields.io/badge/MCP-2.3-8A2BE2)](https://modelcontextprotocol.io)

</div>

---

Most Things integrations read Things' SQLite database directly. Since macOS Sonoma that database sits
in a protected app container, so those servers need **Full Disk Access**, and they break whenever
the Python binary behind them changes.

**Things as MCP** never touches the database. It talks to Things the way Apple intends:

- **AppleScript / JXA** for every read and most writes
- **Things URLs** (`things:///`) for the few things AppleScript can't do: checklists, headings,
  This Evening and reminder times

The only permission it needs is **Automation → Things**, granted once to the app that runs it.

## Features

| | Tools |
| --- | --- |
| **Read** | `get_list` · `get_item` · `search` · `get_projects` · `get_areas` · `get_tags` · `get_tagged_items` |
| **To-dos** | `add_todo` · `update_todo` |
| **Projects** | `add_project` · `update_project` |
| **Areas** | `add_area` · `update_area` · `delete_area` |
| **Tags** | `add_tag` · `update_tag` · `delete_tag` |
| **App** | `delete_item` · `show` · `log_completed` · `empty_trash` |

- **Every list:** Inbox, Today, Upcoming, Anytime, Someday, Logbook and Trash, with paging
- **Search** by text, with filters for type, tag, area and project, optionally including the Logbook
- **To-dos:** title, notes (replace, append, prepend), list, project or area, schedule, deadline,
  tags (replace, add, remove), complete, cancel or reopen, checklists, headings
- **Projects** with to-dos and headings, moved between areas, completed or canceled
- **Areas and nested tags**, including tag keyboard shortcuts
- **Scheduling:** `today`, `evening`, `tomorrow`, `anytime`, `someday` or `YYYY-MM-DD`, with optional
  reminders such as `today@18:00` or `2027-01-15@09:30`
- **Safe by default:** deleting moves items to the Trash, unknown tags are rejected instead of
  silently created, and destructive tools are marked as such for the client

## Requirements

- macOS with [Things 3](https://culturedcode.com/things/)
- [uv](https://docs.astral.sh/uv/) (`brew install uv`)

## Installation

```sh
git clone https://github.com/mr-kamran-ali/things-as-mcp.git
cd things-as-mcp
uv sync
```

## Set up Things

1. Open **Things → Settings → General**.
2. Turn on **Enable Things URLs**. It's needed to create to-dos with checklists, headings,
   This Evening or reminders.
3. Optional: click **Manage** next to it and copy the **auth token**. Things requires it to change
   checklists, headings, This Evening or reminders on items that already exist. Everything else
   works without it.

## Add to Claude Desktop

Open **Claude → Settings → Developer → Edit Config**, or edit
`~/Library/Application Support/Claude/claude_desktop_config.json`, and add the server under
`mcpServers`:

```json
{
  "mcpServers": {
    "things": {
      "command": "/opt/homebrew/bin/uv",
      "args": [
        "run",
        "--directory", "/ABSOLUTE/PATH/TO/things-as-mcp",
        "--frozen",
        "things-mcp"
      ],
      "env": {
        "THINGS_AUTH_TOKEN": "paste-your-things-auth-token"
      }
    }
  }
}
```

- Replace `/ABSOLUTE/PATH/TO/things-as-mcp` with the folder you cloned into.
- Use the full path to `uv` (`which uv`). Claude Desktop doesn't load your shell's `PATH`.
- Leave out `env` if you skipped the auth token.

Quit Claude Desktop completely (**⌘Q**) and reopen it. The first time Claude uses a Things tool,
macOS asks whether **Claude** may control **Things3**. Click **Allow**.

### Claude Code

```sh
claude mcp add things -e THINGS_AUTH_TOKEN=your-token -- \
  uv run --directory /ABSOLUTE/PATH/TO/things-as-mcp --frozen things-mcp
```

## Examples

> What's on my Today list?
>
> Add "Renew passport" to my Personal area with a deadline of 15 March and a checklist: photos, form, fee.
>
> Create a project "Website relaunch" in Work with headings Design and Build, each with a few to-dos.
>
> Move everything tagged Errand to tomorrow.
>
> What did I complete last week?

## Limitations

Things only exposes part of its data to scripts:

- Checklists, headings, This Evening and reminder times can be **set**, but not read back.
- Calendar events and Apple Reminders shown inside Things aren't available.
- Repeating to-dos can't be created or edited.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| *Automation permission for Things is missing* | **System Settings → Privacy & Security → Automation →** Claude → turn on **Things3**. Then restart Claude. |
| *Things didn't confirm the new to-do* | Turn on **Enable Things URLs** in Things settings. |
| *This change needs Things' URL auth token* | Add `THINGS_AUTH_TOKEN` to the server's `env` and restart Claude. |
| Server doesn't start in Claude Desktop | Use the absolute path to `uv`. Check `~/Library/Logs/Claude/mcp-server-things.log`. |

## How it works

```
Claude ──MCP (stdio)──▶ things-mcp ──osascript (JXA/AppleScript)──▶ Things 3
                                   └──open -g things:///…──────────▶
```

- Every script is a fixed string shipped with the server. Your input travels only as data: a JSON
  argument for JXA, positional arguments for AppleScript, percent-encoded values for URLs. It's
  never spliced into script code.
- Lists are read with one Apple event per property, not one per item, so even large lists are quick.
- The server makes no network requests and has a single dependency, the official
  [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk).

## Development

```sh
uv sync
uv run scripts/live_test.py                          # live test against Things
THINGS_AUTH_TOKEN=... uv run scripts/live_test.py    # also tests token-only edits
```

The live test runs the server over MCP against the real Things app. It only creates items prefixed
`zz-mcp-test-`, moves them to the Trash afterwards, removes its test area and tags, and never prints
your own to-dos.

## Credits

The core approach (fixed JXA scripts with JSON arguments, AppleScript for moves) builds on
[runeb/things-applescript-mcp](https://github.com/runeb/things-applescript-mcp).

## License

[MIT](LICENSE). Not affiliated with Cultured Code. Things is a trademark of Cultured Code GmbH & Co. KG.
