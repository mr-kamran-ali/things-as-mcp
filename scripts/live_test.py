"""Live test against the real Things app, over MCP stdio, the way Claude runs it.

Only touches items it creates (titles start with "zz-mcp-test-"); they end up in the Trash,
and the test area and tags are deleted. Never prints your own to-dos: reads are checked by
shape and counts only.

    uv run scripts/live_test.py            # everything that needs no auth token
    THINGS_AUTH_TOKEN=... uv run scripts/live_test.py   # also checklist/heading/evening edits
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import string
import sys
from datetime import date, timedelta
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent.parent
TAG = "zz-mcp-test-" + "".join(random.choices(string.ascii_lowercase, k=5))
failures: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        failures.append(name)
        # Details only come from test-owned items or error text.
        print("     ", str(detail)[:300])


async def call(s: ClientSession, tool: str, **args):
    r = await s.call_tool(tool, args)
    text = "".join(c.text for c in r.content if getattr(c, "text", None))
    if r.is_error:
        return None, text
    if r.structured_content is not None:
        data = r.structured_content
        return (data["result"] if set(data) == {"result"} else data), None
    return json.loads(text), None


async def main() -> int:
    env = {k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "THINGS_AUTH_TOKEN"}}
    params = StdioServerParameters(command="uv", args=["run", "--directory", str(ROOT), "things-mcp"], env=env)
    token = bool(os.environ.get("THINGS_AUTH_TOKEN"))
    created: list[str] = []
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = {t.name for t in (await s.list_tools()).tools}
        check("21 tools", len(tools) == 21, sorted(tools))

        # ---------- reads (shape only)
        for name in ["Inbox", "Today", "Upcoming", "Anytime", "Someday", "Logbook", "Trash"]:
            res, err = await call(s, "get_list", list_name=name, limit=5)
            ok = res is not None and isinstance(res["items"], list) and len(res["items"]) <= 5
            check(f"get_list {name} (total {res and res['total']})", ok, err)
        for tool in ["get_projects", "get_areas", "get_tags"]:
            res, err = await call(s, tool)
            check(f"{tool} ({res is not None and len(res)})", isinstance(res, list), err)
        res, err = await call(s, "get_projects", status="all")
        check("get_projects all", isinstance(res, list), err)
        res, err = await call(s, "search", query="e", limit=3)
        check("search", res is not None and len(res["results"]) <= 3, err)
        res, err = await call(s, "get_list", list_name="Bogus")
        check("get_list rejects unknown list", res is None, res)

        # ---------- tags and area
        tag, err = await call(s, "add_tag", title=TAG)
        check("add_tag", tag and tag["title"] == TAG, err)
        child, err = await call(s, "add_tag", title=TAG + "-child", parent=TAG)
        check("add_tag with parent", child and child["parent"] == TAG, err)
        res, err = await call(s, "update_tag", id=child["id"], parent="none")
        check("update_tag un-nest", res and res["parent"] is None, err or res)
        area, err = await call(s, "add_area", title=TAG + " area", tags=[TAG])
        check("add_area", area and area["id"], err)
        res, err = await call(s, "update_area", id=area["id"], title=TAG + " area2", collapsed=False)
        check("update_area", res and res["title"] == TAG + " area2", err)

        # ---------- to-dos
        t1, err = await call(s, "add_todo", title=TAG + " one", notes="n1", tags=[TAG],
                             deadline=(date.today() + timedelta(days=9)).isoformat())
        check("add_todo inbox", t1 and t1["list"] == "Inbox" and t1["tags"] == [TAG], err or t1)
        if t1:
            created.append(t1["id"])
        res, err = await call(s, "add_todo", title=TAG + " bad", tags=["zz-no-such-tag-xyz"])
        check("add_todo rejects unknown tag", res is None, res)

        t2, err = await call(s, "add_todo", title=TAG + " two", list="Someday")
        check("add_todo someday", t2 and t2["list"] == "Someday", err or t2)
        if t2:
            created.append(t2["id"])
        t3, err = await call(s, "add_todo", title=TAG + " three", when="tomorrow", list=area["id"])
        check("add_todo tomorrow in area", t3 and t3["list"] == "Upcoming" and t3["area"] == TAG + " area2", err or t3)
        if t3:
            created.append(t3["id"])

        if t1:
            res, err = await call(s, "update_todo", id=t1["id"], title=TAG + " one!", append_notes="more",
                                  when="today", deadline="none", remove_tags=[TAG])
            ok = res and res["title"] == TAG + " one!" and res["notes"] == "n1\nmore" and res["list"] == "Today" \
                and res["deadline"] is None and res["tags"] == []
            check("update_todo fields + today", ok, err or res)
            res, err = await call(s, "update_todo", id=t1["id"], list="Anytime", add_tags=[TAG])
            check("update_todo move anytime + add tag", res and res["list"] == "Anytime" and res["tags"] == [TAG], err or res)
            res, err = await call(s, "update_todo", id=t1["id"], status="completed")
            check("update_todo complete", res and res["status"] == "completed", err or res)
            res, err = await call(s, "update_todo", id=t1["id"], status="open")
            check("update_todo reopen", res and res["status"] == "open", err or res)
            res, err = await call(s, "update_todo", id=t1["id"], status="canceled")
            check("update_todo cancel", res and res["status"] == "canceled", err or res)
            res, err = await call(s, "get_item", id=t1["id"])
            check("get_item to-do", res and res["type"] == "to-do" and res["created_at"], err or res)

        # ---------- projects
        p, err = await call(s, "add_project", title=TAG + " proj", area=area["id"], todos=["a", "b"], tags=[TAG])
        check("add_project with to-dos", p and p["type"] == "project" and len(p["items"]) == 2, err or p)
        if p:
            created.append(p["id"])
            if t2:
                res, err = await call(s, "update_todo", id=t2["id"], list=p["id"])
                check("update_todo move into project", res and res["project"] == TAG + " proj", err or res)
            res, err = await call(s, "update_project", id=p["id"], title=TAG + " proj!", append_notes="pn",
                                  when="someday", area="none")
            check("update_project", res and res["title"] == TAG + " proj!" and res["area"] is None, err or res)
            res, err = await call(s, "get_projects", status="open")
            check("get_projects sees new project", res and any(x["id"] == p["id"] for x in res), err)
            res, err = await call(s, "search", query=TAG, type="project")
            check("search type=project", res and [x["id"] for x in res["results"]] == [p["id"]], err or res)
            res, err = await call(s, "get_tagged_items", tag=TAG)
            check("get_tagged_items", res and any(x["id"] == p["id"] for x in res["items"]), err or res)
            res, err = await call(s, "get_item", id=area["id"])
            check("get_item area", res and res["type"] == "area", err or res)

        # ---------- URL scheme (create needs no token; needs Things URLs enabled)
        u1, err = await call(s, "add_todo", title=TAG + " url", when="evening", checklist=["c1", "c2"])
        check("add_todo evening + checklist (URL)", u1 and u1["list"] == "Today", err or u1)
        if u1:
            created.append(u1["id"])
        hp, err = await call(s, "add_project", title=TAG + " hproj",
                             headings=[{"title": "H1", "todos": ["x"]}], todos=["top"])
        check("add_project with headings (URL)", hp and len(hp["items"]) == 2, err or hp)
        if hp:
            created.append(hp["id"])
            res, err = await call(s, "add_todo", title=TAG + " under", list=hp["id"], heading="H1")
            check("add_todo under heading (URL)", res and res["project"] == TAG + " hproj", err or res)
            if res:
                created.append(res["id"])
        if u1:
            res, err = await call(s, "update_todo", id=u1["id"], append_checklist=["c3"])
            if token:
                check("update_todo append_checklist (token)", res is not None, err)
            else:
                check("update_todo checklist asks for token", res is None and "THINGS_AUTH_TOKEN" in err, err)

        # ---------- cleanup
        for i in reversed(created):  # children before their project
            res, err = await call(s, "delete_item", id=i)
            check(f"delete_item {i[:6]}", res and res["moved_to"] == "Trash", err)
        for name in (TAG + "-child", TAG):
            res, err = await call(s, "delete_tag", id=name)
            check("delete_tag", res and res["deleted"], err)
        res, err = await call(s, "delete_area", id=area["id"])
        check("delete_area", res and res["deleted"], err)

    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
