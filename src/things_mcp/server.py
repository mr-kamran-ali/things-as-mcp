"""Things 3 MCP server that works only through AppleScript/JXA and things:/// URLs.

It never reads the Things database, so it needs no Full Disk Access: only the
Automation permission to control Things, granted to the app that runs it.
"""

from __future__ import annotations

import json
import re
import time
from datetime import date, timedelta
from typing import Annotated, Any, Literal, TypedDict

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field

from . import osa

mcp = MCPServer(
    "things",
    instructions=(
        "Things 3 to-do manager. Every item has an id; get one from get_list, search or get_item, then pass it "
        "to update/delete tools. Checklists, headings, This Evening and reminder times can be set but not "
        "read back. Dates are YYYY-MM-DD in the Mac's local time. Tags must exist before use "
        "(add_tag creates them). Deleting to-dos and projects moves them to the Trash. Calendar events and "
        "reminder times that Things shows are not readable through this server."
    ),
)

LIST_IDS = {
    "Inbox": "TMInboxListSource",
    "Today": "TMTodayListSource",
    "Upcoming": "TMCalendarListSource",
    "Anytime": "TMNextListSource",
    "Someday": "TMSomedayListSource",
    "Logbook": "TMLogbookListSource",
    "Trash": "TMTrashListSource",
}

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _require(value: str | None, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ToolError(f"{field} must be a non-empty string.")
    return value.strip()


def _parse_date(value: str, field: str) -> date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ToolError(f"{field} must be YYYY-MM-DD, got {value!r}.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ToolError(f"{field} {value!r} is not a valid date.") from None


def _parse_when(when: str) -> dict[str, str]:
    """-> {"schedule": YYYY-MM-DD} | {"list": list id} | {"url": things URL `when` value}.

    "url" means only the things:/// URL scheme can set it (This Evening, reminder times).
    """
    raw = when.strip().lower()
    day, _, at = raw.partition("@")
    today = date.today()
    if at:
        if not re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", at):
            raise ToolError(f"Reminder time must be HH:MM (24h), got {at!r}.")
        if day not in {"today", "tomorrow", "evening"} and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise ToolError("A reminder time needs a day: today@HH:MM, tomorrow@HH:MM or YYYY-MM-DD@HH:MM.")
    if day == "evening":
        return {"url": raw}
    if day in {"today", "tomorrow"}:
        if at:
            return {"url": raw}
        return {"schedule": (today if day == "today" else today + timedelta(days=1)).isoformat()}
    if day in {"anytime", "someday"} and not at:
        return {"list": LIST_IDS[day.capitalize()]}
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        d = _parse_date(day, "when")
        if d < today:
            raise ToolError(f"when {day!r} is in the past. Use 'today' or a later date.")
        return {"url": raw} if at else {"schedule": d.isoformat()}
    raise ToolError(
        "when must be today, evening, tomorrow, anytime, someday or YYYY-MM-DD, "
        f"optionally with a reminder like today@18:00; got {when!r}."
    )


def _check_tags(tags: list[str] | None, field: str = "tags") -> list[str] | None:
    if tags is None:
        return None
    for tag in tags:
        if not isinstance(tag, str) or not tag.strip():
            raise ToolError(f"{field} must be non-empty strings.")
        if "," in tag:
            raise ToolError(f"Tag names can't contain commas: {tag!r}.")
    return [tag.strip() for tag in tags]


def _check_lines(items: list[str] | None, field: str) -> list[str] | None:
    if items is None:
        return None
    out = []
    for item in items:
        if not isinstance(item, str) or not item.strip() or "\n" in item:
            raise ToolError(f"Each {field} entry must be a non-empty single line.")
        out.append(item.strip())
    return out


def _deadline(value: str | None, allow_none: bool) -> str | None:
    if value is None:
        return None
    if allow_none and value.strip().lower() == "none":
        return "none"
    _parse_date(value.strip(), "deadline")
    return value.strip()


def _since_ms() -> int:
    # Things stores creation dates to the second; leave a second of slack.
    return (int(time.time()) - 1) * 1000


async def _get(item_id: str, include_completed: bool = False) -> dict[str, Any]:
    return await osa.jxa("get", {"id": item_id, "includeCompleted": include_completed})


# ---------------------------------------------------------------------------
# Parameter types
# ---------------------------------------------------------------------------

ItemId = Annotated[str, Field(description="The item's Things id, as returned by get_list, search or get_item.")]
When = Annotated[
    str | None,
    Field(
        description=(
            "When to work on it: today, evening (This Evening), tomorrow, anytime, someday, or YYYY-MM-DD "
            "(today or later; future dates go to Upcoming). Add @HH:MM for a reminder, e.g. today@18:00 or "
            "2027-01-15@09:30. evening and reminders on existing items need THINGS_AUTH_TOKEN."
        )
    ),
]
Tags = Annotated[
    list[str] | None,
    Field(description="Tag names; they must already exist (case-insensitive). Replaces all tags; [] removes them."),
]
AddTags = Annotated[list[str] | None, Field(description="Tags to add, keeping the existing ones.")]
RemoveTags = Annotated[list[str] | None, Field(description="Tags to remove.")]
Status = Annotated[
    Literal["open", "completed", "canceled"] | None,
    Field(description="Set the status: open (reopen), completed or canceled."),
]


class Heading(TypedDict):
    title: Annotated[str, Field(description="Heading title.")]
    todos: Annotated[list[str], Field(description="Titles of the to-dos under this heading.")]


# ---------------------------------------------------------------------------
# Read tools
# ---------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def get_list(
    list_name: Annotated[
        Literal["Inbox", "Today", "Upcoming", "Anytime", "Someday", "Logbook", "Trash"],
        Field(description="Which Things list to read."),
    ],
    limit: Annotated[int, Field(description="Maximum items to return.", ge=1, le=1000)] = 200,
    offset: Annotated[int, Field(description="Items to skip, for paging.", ge=0)] = 0,
) -> dict[str, Any]:
    """Read a Things list: Inbox, Today, Upcoming, Anytime, Someday, Logbook or Trash.

    Returns {total, items}. Each item: {id, type (to-do|project), title, notes, start_date, deadline,
    tags, project, area, status}; Logbook and Trash items also have closed_at. Open lists only show
    open items. Items come in Things' own order (Logbook: most recent first).
    """
    return await osa.jxa("list", {"list": list_name, "limit": limit, "offset": offset})


@mcp.tool(annotations=READ)
async def get_item(
    id: ItemId,
    include_completed: Annotated[
        bool, Field(description="For a project or area, also return its completed and canceled to-dos.")
    ] = False,
) -> dict[str, Any]:
    """Get one to-do, project or area by id, with full detail.

    To-do: id, type, title, notes, status, list, start_date, deadline, tags, project, project_id, area,
    created_at, modified_at, completed_at, canceled_at.
    Project: the same fields plus items (its to-dos).
    Checklists, headings, This Evening and reminder times can be set but not read back: Things
    doesn't expose them to scripts.
    Area: {id, type, title, tags, collapsed, projects, items}.
    """
    return await _get(_require(id, "id"), include_completed)


@mcp.tool(annotations=READ)
async def search(
    query: Annotated[str, Field(description="Text to find in titles and notes (case-insensitive). '' matches everything.")] = "",
    type: Annotated[Literal["to-do", "project"] | None, Field(description="Only to-dos or only projects.")] = None,
    tag: Annotated[str | None, Field(description="Only items with this tag.")] = None,
    area: Annotated[str | None, Field(description="Only items in this area (name or id).")] = None,
    project: Annotated[str | None, Field(description="Only to-dos in this project (name).")] = None,
    include_completed: Annotated[bool, Field(description="Also search completed and canceled items (Logbook).")] = False,
    limit: Annotated[int, Field(description="Maximum results.", ge=1, le=500)] = 50,
) -> dict[str, Any]:
    """Search to-dos and projects by text, with optional type, tag, area and project filters.

    Use it to find an id, or to check for a duplicate before adding. Trashed items are never returned.
    Returns {results, truncated}; results have the get_list fields plus closed_at.
    """
    if not query.strip() and tag is None and area is None and project is None and type is None:
        raise ToolError("Give a query or at least one filter (type, tag, area, project).")
    return await osa.jxa(
        "search",
        {
            "query": query.strip(),
            "type": type,
            "tag": tag,
            "area": area,
            "project": project,
            "includeCompleted": include_completed,
            "limit": limit,
        },
    )


@mcp.tool(annotations=READ)
async def get_projects(
    status: Annotated[
        Literal["open", "completed", "canceled", "all"], Field(description="Which projects to list.")
    ] = "open",
    area: Annotated[str | None, Field(description="Only projects in this area (name or id).")] = None,
) -> list[dict[str, Any]]:
    """List projects. Returns [{id, title, status, area, start_date, deadline, tags}]."""
    return await osa.jxa("projects", {"status": status, "area": area})


@mcp.tool(annotations=READ)
async def get_areas() -> list[dict[str, Any]]:
    """List areas. Returns [{id, title, tags, collapsed}]. Use get_item on an area id for its contents."""
    return await osa.jxa("areas")


@mcp.tool(annotations=READ)
async def get_tags() -> list[dict[str, Any]]:
    """List tags. Returns [{id, title, parent, shortcut}]; parent is the parent tag's name or null."""
    return await osa.jxa("tags")


@mcp.tool(annotations=READ)
async def get_tagged_items(
    tag: Annotated[str, Field(description="Tag name or id.")],
    include_completed: Annotated[bool, Field(description="Also return completed and canceled items.")] = False,
    limit: Annotated[int, Field(description="Maximum items.", ge=1, le=1000)] = 200,
) -> dict[str, Any]:
    """List the to-dos and projects that carry a tag. Returns {tag, total, items}."""
    return await osa.jxa(
        "tagged", {"tag": _require(tag, "tag"), "includeCompleted": include_completed, "limit": limit}
    )


# ---------------------------------------------------------------------------
# To-dos
# ---------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def add_todo(
    title: Annotated[str, Field(description="The to-do's title.")],
    notes: Annotated[str | None, Field(description="Notes (Markdown is fine).")] = None,
    list: Annotated[
        str,
        Field(description="Where it goes: Inbox (default), Today, Anytime, Someday, or a project or area (name or id)."),
    ] = "Inbox",
    when: When = None,
    deadline: Annotated[str | None, Field(description="Deadline as YYYY-MM-DD.")] = None,
    tags: Tags = None,
    checklist: Annotated[list[str] | None, Field(description="Checklist items, in order.")] = None,
    heading: Annotated[str | None, Field(description="Put it under this existing heading of the project in list.")] = None,
) -> dict[str, Any]:
    """Create a to-do. Returns it in the get_item shape.

    Don't combine list=Today/Anytime/Someday with when; they set the same thing.
    """
    title = _require(title, "title")
    list_name = _require(list, "list")
    deadline = _deadline(deadline, allow_none=False)
    tags = _check_tags(tags)
    checklist = _check_lines(checklist, "checklist")
    sched = _parse_when(when) if when else {}
    builtin = list_name.lower() in {"today", "anytime", "someday"}
    if sched and builtin:
        raise ToolError(f"Give either list={list_name!r} or when={when!r}, not both.")
    if heading is not None:
        _require(heading, "heading")

    check = await osa.jxa("precheck", {"list": list_name, "tags": tags})
    dest = check["destination"]
    if heading is not None and dest["kind"] != "project":
        raise ToolError("heading needs list to be a project.")

    if "url" in sched or checklist or heading:
        # Only the URL scheme can do these; creating via URL needs no auth token.
        params: dict[str, Any] = {
            "title": title,
            "notes": notes or None,
            "when": sched.get("url") or sched.get("schedule") or (list_name.lower() if builtin else None),
            "deadline": deadline,
            "tags": ",".join(tags) if tags else None,
            "checklist-items": "\n".join(checklist) if checklist else None,
            "list-id": dest["id"] if dest["kind"] in {"project", "area"} else None,
            "heading": heading,
        }
        if "list" in sched:
            params["when"] = "anytime" if sched["list"] == LIST_IDS["Anytime"] else "someday"
        since = _since_ms()
        await osa.open_url("add", params)
        return await _get(await osa.find_new("to-do", title, since))

    created = await osa.jxa(
        "addTodo",
        {
            "title": title,
            "notes": notes or "",
            "list": list_name,
            "deadline": deadline,
            "tags": tags,
            "schedule": sched.get("schedule"),
        },
    )
    todo_id = created["id"]
    move_to = sched.get("list") or (dest["id"] if dest["kind"] == "list" and dest["id"] != LIST_IDS["Inbox"] else None)
    if move_to:
        try:
            await osa.move_to_list(todo_id, move_to)
        except ToolError as e:
            raise ToolError(f"{e} The to-do was created ({todo_id}) but left in the Inbox.") from None
    return await _get(todo_id)


@mcp.tool(annotations=WRITE)
async def update_todo(
    id: ItemId,
    title: Annotated[str | None, Field(description="New title.")] = None,
    notes: Annotated[str | None, Field(description="Replace the notes ('' clears them).")] = None,
    append_notes: Annotated[str | None, Field(description="Add to the end of the notes, on a new line.")] = None,
    prepend_notes: Annotated[str | None, Field(description="Add to the start of the notes, on a new line.")] = None,
    list: Annotated[
        str | None,
        Field(description="Move it: Inbox, Today, Anytime, Someday, or a project or area (name or id)."),
    ] = None,
    when: When = None,
    deadline: Annotated[str | None, Field(description="YYYY-MM-DD, or 'none' to remove it.")] = None,
    tags: Tags = None,
    add_tags: AddTags = None,
    remove_tags: RemoveTags = None,
    status: Status = None,
    checklist: Annotated[
        list[str] | None, Field(description="Replace the checklist with these items (needs THINGS_AUTH_TOKEN).")
    ] = None,
    append_checklist: Annotated[
        list[str] | None, Field(description="Add these checklist items at the end (needs THINGS_AUTH_TOKEN).")
    ] = None,
    heading: Annotated[
        str | None, Field(description="Move it under this heading of its project (needs THINGS_AUTH_TOKEN).")
    ] = None,
) -> dict[str, Any]:
    """Change a to-do. Only the fields you pass change. Returns it in the get_item shape."""
    item_id = _require(id, "id")
    changes = (title, notes, append_notes, prepend_notes, list, when, deadline, tags, add_tags, remove_tags,
               status, checklist, append_checklist, heading)
    if all(v is None for v in changes):
        raise ToolError("Nothing to update: pass at least one field.")
    if notes is not None and (append_notes is not None or prepend_notes is not None):
        raise ToolError("Pass notes (replace) or append_notes/prepend_notes, not both.")
    if tags is not None and (add_tags is not None or remove_tags is not None):
        raise ToolError("Pass tags (replace) or add_tags/remove_tags, not both.")
    if checklist is not None and append_checklist is not None:
        raise ToolError("Pass checklist (replace) or append_checklist, not both.")
    if title is not None:
        title = _require(title, "title")
    deadline = _deadline(deadline, allow_none=True)
    tags, add_tags = _check_tags(tags), _check_tags(add_tags, "add_tags")
    remove_tags = _check_tags(remove_tags, "remove_tags")
    checklist = _check_lines(checklist, "checklist")
    append_checklist = _check_lines(append_checklist, "append_checklist")
    sched = _parse_when(when) if when is not None else {}
    if sched and list is not None and list.strip().lower() in {"today", "anytime", "someday"}:
        raise ToolError(f"Give either list={list!r} or when={when!r}, not both.")

    url_params: dict[str, Any] = {}
    if "url" in sched:
        url_params["when"] = sched["url"]
    if checklist is not None:
        url_params["checklist-items"] = "\n".join(checklist)
    if append_checklist is not None:
        url_params["append-checklist-items"] = "\n".join(append_checklist)
    if heading is not None:
        url_params["heading"] = _require(heading, "heading")
    token = osa.auth_token() if url_params else None  # fail before changing anything

    check = await osa.jxa("precheck", {"id": item_id, "list": list, "tags": tags, "addTags": add_tags})
    dest = check["destination"]
    await osa.jxa(
        "updateTodo",
        {
            "id": item_id,
            "title": title,
            "notes": notes,
            "appendNotes": append_notes,
            "prependNotes": prepend_notes,
            "list": list if dest and dest["kind"] != "list" else None,
            "deadline": deadline,
            "tags": tags,
            "addTags": add_tags,
            "removeTags": remove_tags,
            "schedule": sched.get("schedule"),
            "status": status,
        },
    )
    move_to = sched.get("list") or (dest["id"] if dest and dest["kind"] == "list" else None)
    if move_to:
        await osa.move_to_list(item_id, move_to)
    if url_params:
        await osa.open_url("update", {"id": item_id, "auth-token": token, **url_params})
    return await _get(item_id)


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def add_project(
    title: Annotated[str, Field(description="The project's title.")],
    notes: Annotated[str | None, Field(description="Notes.")] = None,
    area: Annotated[str | None, Field(description="Area to put it in (name or id).")] = None,
    when: When = None,
    deadline: Annotated[str | None, Field(description="Deadline as YYYY-MM-DD.")] = None,
    tags: Tags = None,
    todos: Annotated[list[str] | None, Field(description="To-do titles to create in it (above any headings).")] = None,
    headings: Annotated[list[Heading] | None, Field(description="Headings, each with its own to-dos.")] = None,
) -> dict[str, Any]:
    """Create a project, optionally with to-dos and headings. Returns it in the get_item shape."""
    title = _require(title, "title")
    deadline = _deadline(deadline, allow_none=False)
    tags = _check_tags(tags)
    todos = _check_lines(todos, "todos")
    for h in headings or []:
        _require(h.get("title"), "heading title")
        _check_lines(h.get("todos") or [], "heading todos")
    sched = _parse_when(when) if when else {}
    if area is not None:
        await osa.jxa("precheck", {"area": area, "tags": tags})
    elif tags:
        await osa.jxa("precheck", {"tags": tags})

    if headings or "url" in sched:
        area_id = None
        if area is not None:
            area_id = next(a["id"] for a in await osa.jxa("areas")
                           if a["id"] == area or a["title"].lower() == area.strip().lower())
        items: list[dict[str, Any]] = [{"type": "to-do", "attributes": {"title": t}} for t in todos or []]
        for h in headings or []:
            items.append({"type": "heading", "attributes": {"title": h["title"].strip()}})
            items += [{"type": "to-do", "attributes": {"title": t.strip()}} for t in h.get("todos") or []]
        attrs: dict[str, Any] = {"title": title, "items": items}
        if notes:
            attrs["notes"] = notes
        if area_id:
            attrs["area-id"] = area_id
        if deadline:
            attrs["deadline"] = deadline
        if tags:
            attrs["tags"] = tags
        if sched:
            attrs["when"] = sched.get("url") or sched.get("schedule") or (
                "anytime" if sched.get("list") == LIST_IDS["Anytime"] else "someday"
            )
        since = _since_ms()
        await osa.open_url("json", {"data": json.dumps([{"type": "project", "attributes": attrs}])})
        return await _get(await osa.find_new("project", title, since))

    created = await osa.jxa(
        "addProject",
        {
            "title": title,
            "notes": notes or "",
            "area": area,
            "deadline": deadline,
            "tags": tags,
            "schedule": sched.get("schedule"),
            "todos": todos,
        },
    )
    if "list" in sched:
        await osa.move_to_list(created["id"], sched["list"])
    return await _get(created["id"])


@mcp.tool(annotations=WRITE)
async def update_project(
    id: ItemId,
    title: Annotated[str | None, Field(description="New title.")] = None,
    notes: Annotated[str | None, Field(description="Replace the notes ('' clears them).")] = None,
    append_notes: Annotated[str | None, Field(description="Add to the end of the notes, on a new line.")] = None,
    prepend_notes: Annotated[str | None, Field(description="Add to the start of the notes, on a new line.")] = None,
    area: Annotated[str | None, Field(description="Move it to this area (name or id), or 'none' to remove it.")] = None,
    when: When = None,
    deadline: Annotated[str | None, Field(description="YYYY-MM-DD, or 'none' to remove it.")] = None,
    tags: Tags = None,
    add_tags: AddTags = None,
    remove_tags: RemoveTags = None,
    status: Status = None,
) -> dict[str, Any]:
    """Change a project. Only the fields you pass change. Completing or canceling a project does the
    same to its open to-dos, as in Things. Returns it in the get_item shape."""
    item_id = _require(id, "id")
    changes = (title, notes, append_notes, prepend_notes, area, when, deadline, tags, add_tags, remove_tags, status)
    if all(v is None for v in changes):
        raise ToolError("Nothing to update: pass at least one field.")
    if notes is not None and (append_notes is not None or prepend_notes is not None):
        raise ToolError("Pass notes (replace) or append_notes/prepend_notes, not both.")
    if tags is not None and (add_tags is not None or remove_tags is not None):
        raise ToolError("Pass tags (replace) or add_tags/remove_tags, not both.")
    if title is not None:
        title = _require(title, "title")
    deadline = _deadline(deadline, allow_none=True)
    tags, add_tags = _check_tags(tags), _check_tags(add_tags, "add_tags")
    remove_tags = _check_tags(remove_tags, "remove_tags")
    sched = _parse_when(when) if when is not None else {}
    token = osa.auth_token() if "url" in sched else None

    await osa.jxa(
        "precheck",
        {"id": item_id, "tags": tags, "addTags": add_tags,
         "area": area if area is not None and area.strip().lower() != "none" else None},
    )
    await osa.jxa(
        "updateProject",
        {
            "id": item_id,
            "title": title,
            "notes": notes,
            "appendNotes": append_notes,
            "prependNotes": prepend_notes,
            "area": area.strip() if area is not None else None,
            "deadline": deadline,
            "tags": tags,
            "addTags": add_tags,
            "removeTags": remove_tags,
            "schedule": sched.get("schedule"),
            "status": status,
        },
    )
    if "list" in sched:
        await osa.move_to_list(item_id, sched["list"])
    if token:
        await osa.open_url("update-project", {"id": item_id, "auth-token": token, "when": sched["url"]})
    return await _get(item_id)


@mcp.tool(annotations=DESTRUCTIVE)
async def delete_item(id: ItemId) -> dict[str, Any]:
    """Move a to-do or project to the Trash (restorable from there until the Trash is emptied).
    Returns {id, type, title, moved_to}."""
    return await osa.jxa("deleteItem", {"id": _require(id, "id")})


# ---------------------------------------------------------------------------
# Areas and tags
# ---------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def add_area(
    title: Annotated[str, Field(description="The area's title.")],
    tags: Tags = None,
) -> dict[str, Any]:
    """Create an area. Returns {id, title}."""
    return await osa.jxa("addArea", {"title": _require(title, "title"), "tags": _check_tags(tags)})


@mcp.tool(annotations=WRITE)
async def update_area(
    id: Annotated[str, Field(description="Area id or name.")],
    title: Annotated[str | None, Field(description="New title.")] = None,
    tags: Tags = None,
    add_tags: AddTags = None,
    remove_tags: RemoveTags = None,
    collapsed: Annotated[bool | None, Field(description="Collapse or expand it in the sidebar.")] = None,
) -> dict[str, Any]:
    """Rename an area, change its tags or collapse it. Returns {id, title, tags, collapsed}."""
    if all(v is None for v in (title, tags, add_tags, remove_tags, collapsed)):
        raise ToolError("Nothing to update: pass at least one field.")
    if tags is not None and (add_tags is not None or remove_tags is not None):
        raise ToolError("Pass tags (replace) or add_tags/remove_tags, not both.")
    return await osa.jxa(
        "updateArea",
        {
            "id": _require(id, "id"),
            "title": _require(title, "title") if title is not None else None,
            "tags": _check_tags(tags),
            "addTags": _check_tags(add_tags, "add_tags"),
            "removeTags": _check_tags(remove_tags, "remove_tags"),
            "collapsed": collapsed,
        },
    )


@mcp.tool(annotations=DESTRUCTIVE)
async def delete_area(id: Annotated[str, Field(description="Area id or name.")]) -> dict[str, Any]:
    """Delete an area. Things moves its projects and to-dos to the Trash. Returns {id, title, deleted}."""
    return await osa.jxa("deleteArea", {"id": _require(id, "id")})


@mcp.tool(annotations=WRITE)
async def add_tag(
    title: Annotated[str, Field(description="The tag's name.")],
    parent: Annotated[str | None, Field(description="Parent tag (name or id) to nest it under.")] = None,
    shortcut: Annotated[str | None, Field(description="Keyboard shortcut letter.")] = None,
) -> dict[str, Any]:
    """Create a tag. Returns {id, title, parent}."""
    title = _require(title, "title")
    if "," in title:
        raise ToolError("Tag names can't contain commas.")
    return await osa.jxa("addTag", {"title": title, "parent": parent, "shortcut": shortcut})


@mcp.tool(annotations=WRITE)
async def update_tag(
    id: Annotated[str, Field(description="Tag id or name.")],
    title: Annotated[str | None, Field(description="New name.")] = None,
    parent: Annotated[str | None, Field(description="New parent tag (name or id), or 'none' to un-nest it.")] = None,
    shortcut: Annotated[str | None, Field(description="Keyboard shortcut letter ('' removes it).")] = None,
) -> dict[str, Any]:
    """Rename a tag, change its parent or shortcut. Returns {id, title, parent, shortcut}."""
    if all(v is None for v in (title, parent, shortcut)):
        raise ToolError("Nothing to update: pass at least one field.")
    if title is not None and "," in title:
        raise ToolError("Tag names can't contain commas.")
    return await osa.jxa(
        "updateTag",
        {
            "id": _require(id, "id"),
            "title": _require(title, "title") if title is not None else None,
            "parent": parent.strip() if parent is not None else None,
            "shortcut": shortcut,
        },
    )


@mcp.tool(annotations=DESTRUCTIVE)
async def delete_tag(id: Annotated[str, Field(description="Tag id or name.")]) -> dict[str, Any]:
    """Delete a tag. It is removed from every item that had it. Returns {id, title, deleted}."""
    return await osa.jxa("deleteTag", {"id": _require(id, "id")})


# ---------------------------------------------------------------------------
# App actions
# ---------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def show(
    target: Annotated[str, Field(description="A list name (Inbox, Today, Upcoming, Anytime, Someday, Logbook, Trash) or an item id.")],
) -> dict[str, Any]:
    """Open a list or item in the Things window."""
    return await osa.jxa("show", {"target": _require(target, "target")})


@mcp.tool(annotations=WRITE)
async def log_completed() -> bool:
    """Move completed and canceled items into the Logbook now."""
    return await osa.jxa("logCompleted")


@mcp.tool(annotations=DESTRUCTIVE)
async def empty_trash() -> dict[str, Any]:
    """Permanently delete everything in the Trash. This can't be undone; confirm with the user first.
    Returns {deleted}: how many items were in the Trash."""
    return await osa.jxa("emptyTrash")


def main() -> None:
    mcp.run()
