// JXA library for things-mcp. Run by osascript with ONE argv entry: JSON {op, args}.
// The script text is fixed; user values only ever arrive as data in argv.
// Rule: never assign `undefined` to a Things property (JXA turns it into 1904-01-01).

const LISTS = {
  Inbox: "TMInboxListSource",
  Today: "TMTodayListSource",
  Upcoming: "TMCalendarListSource",
  Anytime: "TMNextListSource",
  Someday: "TMSomedayListSource",
  Logbook: "TMLogbookListSource",
  Trash: "TMTrashListSource",
};
const OPEN_LISTS = ["Inbox", "Today", "Upcoming", "Anytime", "Someday"];

function run(argv) {
  let req;
  try {
    req = JSON.parse(argv[0]);
  } catch (e) {
    return JSON.stringify({ok: false, error: "Invalid arguments: " + e.message, code: null});
  }
  try {
    const op = OPS[req.op];
    if (!op) fail("Unknown operation " + JSON.stringify(req.op));
    const t = Application("com.culturedcode.ThingsMac");
    return JSON.stringify({ok: true, result: op(t, req.args || {})});
  } catch (e) {
    return JSON.stringify({
      ok: false,
      error: String((e && e.message) || e),
      code: (e && e.errorNumber !== undefined) ? e.errorNumber : null,
    });
  }
}

function fail(msg) { const e = new Error(msg); e.errorNumber = "user"; throw e; }

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function ymd(d) {
  if (!d) return null;
  const p = (n) => String(n).padStart(2, "0");
  return d.getFullYear() + "-" + p(d.getMonth() + 1) + "-" + p(d.getDate());
}

function stamp(d) {
  if (!d) return null;
  const p = (n) => String(n).padStart(2, "0");
  return ymd(d) + " " + p(d.getHours()) + ":" + p(d.getMinutes());
}

// "YYYY-MM-DD" (validated in Python) -> local midnight
function mkDate(s) {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
}

function splitTags(s) { return s ? s.split(", ").filter((x) => x.length) : []; }
function lower(s) { return (s || "").trim().toLowerCase(); }
function has(arr, v) { return arr.indexOf(v) !== -1; }

function projectIds(t) { return t.projects.id(); }

// Resolve an id to {kind, ref}. Logged/trashed items must be addressed through their list.
function getItem(t, id) {
  if (has(t.projects.id(), id)) return {kind: "project", ref: t.projects.byId(id)};
  if (has(t.toDos.id(), id)) return {kind: "to-do", ref: t.toDos.byId(id)};
  for (const lid of [LISTS.Logbook, LISTS.Trash]) {
    const coll = t.lists.byId(lid).toDos;
    if (has(coll.id(), id)) {
      // Projects live in the Logbook/Trash too; tell them apart by class.
      const ref = coll.byId(id);
      const kind = ref.properties().pcls === "project" ? "project" : "to-do";
      return {kind: kind, ref: ref, trashed: lid === LISTS.Trash};
    }
  }
  // To-dos of a trashed project aren't listed in the Trash themselves.
  const trash = t.lists.byId(LISTS.Trash).toDos;
  for (const pid of trash.id()) {
    const ref = trash.byId(pid);
    if (ref.properties().pcls !== "project") continue;
    const inner = ref.toDos;
    if (has(inner.id(), id)) return {kind: "to-do", ref: inner.byId(id), trashed: true};
  }
  if (has(t.areas.id(), id)) return {kind: "area", ref: t.areas.byId(id)};
  if (has(t.tags.id(), id)) return {kind: "tag", ref: t.tags.byId(id)};
  fail("Nothing found with id " + JSON.stringify(id));
}

function getTodo(t, id) {
  const it = getItem(t, id);
  if (it.kind !== "to-do") fail(JSON.stringify(id) + " is a " + it.kind + ", not a to-do.");
  return it.ref;
}

function getProject(t, id) {
  const it = getItem(t, id);
  if (it.kind !== "project") fail(JSON.stringify(id) + " is a " + it.kind + ", not a project.");
  return it.ref;
}

// Find by id or case-insensitive name. `onlyOpen` limits projects to open ones.
function findIn(coll, key, label, onlyOpen) {
  const ids = coll.id();
  if (has(ids, key)) return coll.byId(key);
  const names = coll.name();
  const status = onlyOpen ? coll.status() : null;
  const want = lower(key);
  const hits = [];
  for (let i = 0; i < ids.length; i++) {
    if (status && status[i] !== "open") continue;
    if (lower(names[i]) === want) hits.push(ids[i]);
  }
  if (hits.length > 1) {
    fail("More than one " + label + " is named " + JSON.stringify(key) +
         " (ids: " + hits.join(", ") + "). Pass the id instead.");
  }
  return hits.length ? coll.byId(hits[0]) : null;
}

function findArea(t, key) {
  const a = findIn(t.areas, key, "area", false);
  if (!a) fail("No area named " + JSON.stringify(key) + ".");
  return a;
}

function findTag(t, key) {
  const g = findIn(t.tags, key, "tag", false);
  if (!g) fail("No tag named " + JSON.stringify(key) + ".");
  return g;
}

// Destination for a to-do: built-in list, open project or area.
// -> {kind: "list"|"project"|"area", id, name}
function resolveDestination(t, dest) {
  const key = lower(dest);
  if (key === "upcoming") fail("Upcoming isn't a destination. Schedule it with when=YYYY-MM-DD instead.");
  if (key === "logbook" || key === "trash") fail("Use status or delete_item instead of moving to " + dest + ".");
  for (const name of ["Inbox", "Today", "Anytime", "Someday"]) {
    if (key === name.toLowerCase()) return {kind: "list", id: LISTS[name], name: name};
  }
  const p = findIn(t.projects, dest.trim(), "project", true);
  if (p) return {kind: "project", id: p.id(), name: p.name()};
  const a = findIn(t.areas, dest.trim(), "area", false);
  if (a) return {kind: "area", id: a.id(), name: a.name()};
  fail("No list, open project or area named " + JSON.stringify(dest) +
       ". Built-in lists: Inbox, Today, Anytime, Someday.");
}

// Map tag names to existing tags (case-insensitive). Unknown tags are an error,
// because Things would silently create them.
function resolveTags(t, wanted) {
  const existing = t.tags.name();
  const byLower = {};
  existing.forEach((n) => { byLower[n.toLowerCase()] = n; });
  const out = [], unknown = [];
  wanted.forEach((w) => {
    const hit = byLower[lower(w)];
    if (hit === undefined) unknown.push(w);
    else if (!has(out, hit)) out.push(hit);
  });
  if (unknown.length) {
    fail("Unknown tag(s): " + unknown.map((u) => JSON.stringify(u)).join(", ") +
         ". Create them with add_tag first. Existing tags: " + existing.join(", "));
  }
  return out;
}

// Final tag list from replace (tags) or incremental (addTags/removeTags) changes.
function nextTags(t, current, a) {
  if (a.tags != null) return resolveTags(t, a.tags);
  if (a.addTags == null && a.removeTags == null) return null;
  let out = current.slice();
  if (a.addTags != null) resolveTags(t, a.addTags).forEach((g) => { if (!has(out, g)) out.push(g); });
  if (a.removeTags != null) {
    const drop = a.removeTags.map(lower);
    out = out.filter((g) => !has(drop, g.toLowerCase()));
  }
  return out;
}

function projectAreas(t) {
  const map = {};
  const ids = t.projects.id();
  if (ids.length) {
    const areas = t.projects.area.name();
    for (let i = 0; i < ids.length; i++) map[ids[i]] = areas[i];
  }
  return map;
}

// Bulk-read a collection: one Apple event per property, not per item.
function readRows(t, coll, opts) {
  opts = opts || {};
  const ids = coll.id();
  if (ids.length === 0) return [];
  const pIds = projectIds(t);
  const pAreas = projectAreas(t);
  const cols = {
    name: coll.name(),
    notes: coll.notes(),
    due: coll.dueDate(),
    start: coll.activationDate(),
    tags: coll.tagNames(),
    projectId: coll.project.id(),
    projectName: coll.project.name(),
    areaName: coll.area.name(),
    status: coll.status(),
    done: opts.withDone ? coll.completionDate() : null,
    canceled: opts.withDone ? coll.cancellationDate() : null,
  };
  for (const k in cols) {
    if (cols[k] && cols[k].length !== ids.length) fail("The list changed while it was being read. Try again.");
  }
  const rows = [];
  for (let i = 0; i < ids.length; i++) {
    const pid = cols.projectId[i];
    const row = {
      id: ids[i],
      type: has(pIds, ids[i]) ? "project" : "to-do",
      title: cols.name[i],
      notes: cols.notes[i] || "",
      start_date: ymd(cols.start[i]),
      deadline: ymd(cols.due[i]),
      tags: splitTags(cols.tags[i]),
      project: cols.projectName[i] || null,
      // To-dos inside a project have no area of their own; show the project's.
      area: cols.areaName[i] || (pid ? pAreas[pid] || null : null),
      status: cols.status[i],
    };
    if (opts.withDone) row.closed_at = stamp(cols.done[i] || cols.canceled[i]);
    rows.push(row);
  }
  return rows;
}

function listNameFor(t, id) {
  for (const name of Object.keys(LISTS)) {
    if (has(t.lists.byId(LISTS[name]).toDos.id(), id)) return name;
  }
  return null;
}

function detail(t, it) {
  const ref = it.ref, id = ref.id();
  const project = it.kind === "to-do" ? ref.project() : null;
  const area = ref.area();
  let areaName = area ? area.name() : null;
  if (!areaName && project) {
    const pa = project.area();
    areaName = pa ? pa.name() : null;
  }
  const out = {
    id: id,
    type: it.kind,
    title: ref.name(),
    notes: ref.notes() || "",
    status: ref.status(),
    list: listNameFor(t, id),
    start_date: ymd(ref.activationDate()),
    deadline: ymd(ref.dueDate()),
    tags: splitTags(ref.tagNames()),
    project: project ? project.name() : null,
    project_id: project ? project.id() : null,
    area: areaName,
    created_at: stamp(ref.creationDate()),
    modified_at: stamp(ref.modificationDate()),
    completed_at: stamp(ref.completionDate()),
    canceled_at: stamp(ref.cancellationDate()),
  };
  return out;
}

// Apply optional field changes to a to-do or project. Validates before writing.
function applyFields(t, ref, a) {
  const tags = nextTags(t, splitTags(ref.tagNames()), a);
  if (a.title != null) ref.name = a.title;
  if (a.notes != null) ref.notes = a.notes;
  if (a.appendNotes != null) {
    const cur = ref.notes() || "";
    ref.notes = cur ? cur + "\n" + a.appendNotes : a.appendNotes;
  }
  if (a.prependNotes != null) {
    const cur = ref.notes() || "";
    ref.notes = cur ? a.prependNotes + "\n" + cur : a.prependNotes;
  }
  if (a.deadline === "none") {
    if (ref.dueDate()) t.delete(ref.dueDate);
  } else if (a.deadline != null) {
    ref.dueDate = mkDate(a.deadline);
  }
  if (tags != null) ref.tagNames = tags.join(", ");
  if (a.schedule != null) t.schedule(ref, {for: mkDate(a.schedule)});
  if (a.status != null) ref.status = a.status;
}

// Validate a destination and tags without writing anything.
function precheck(t, a) {
  const dest = a.list != null ? resolveDestination(t, a.list) : null;
  if (a.tags != null) resolveTags(t, a.tags);
  if (a.addTags != null) resolveTags(t, a.addTags);
  return dest;
}

// ---------------------------------------------------------------------------
// Operations
// ---------------------------------------------------------------------------

const OPS = {
  list(t, a) {
    const name = a.list;
    const isOpen = has(OPEN_LISTS, name);
    let rows = readRows(t, t.lists.byId(LISTS[name]).toDos, {withDone: !isOpen});
    // Completed/canceled items linger in Today until Things logs them; skip them.
    if (isOpen) rows = rows.filter((r) => r.status === "open");
    return {total: rows.length, items: rows.slice(a.offset, a.offset + a.limit)};
  },

  get(t, a) {
    const it = getItem(t, a.id);
    if (it.kind === "area") return OPS.area(t, {id: a.id, includeCompleted: false});
    if (it.kind === "tag") fail("That id is a tag. Use get_tagged_items.");
    const out = detail(t, it);
    if (it.kind === "project") {
      let rows = readRows(t, it.ref.toDos, {withDone: true});
      if (!a.includeCompleted) rows = rows.filter((r) => r.status === "open");
      out.items = rows;
    }
    return out;
  },

  search(t, a) {
    const q = (a.query || "").normalize("NFC").toLowerCase();
    const norm = (s) => (s || "").normalize("NFC").toLowerCase();
    // Projects aren't part of t.toDos; search them separately.
    const sources = [t.toDos, t.projects];
    if (a.includeCompleted) sources.push(t.lists.byId(LISTS.Logbook).toDos);
    const tag = a.tag != null ? findTag(t, a.tag).name() : null;
    const area = a.area != null ? findArea(t, a.area).name() : null;
    const seen = {}, out = [];
    for (const coll of sources) {
      const ids = coll.id();
      if (!ids.length) continue;
      const names = coll.name(), notes = coll.notes();
      const hit = {};
      let any = false;
      for (let i = 0; i < ids.length; i++) {
        if (seen[ids[i]]) continue;
        if (!q || norm(names[i]).indexOf(q) !== -1 || norm(notes[i]).indexOf(q) !== -1) { hit[ids[i]] = true; any = true; }
      }
      if (!any) continue;
      for (const r of readRows(t, coll, {withDone: true})) {
        if (!hit[r.id] || seen[r.id]) continue;
        seen[r.id] = true;
        if (!a.includeCompleted && r.status !== "open") continue;
        if (tag && !has(r.tags, tag)) continue;
        if (area && r.area !== area) continue;
        if (a.project != null && lower(r.project) !== lower(a.project)) continue;
        if (a.type != null && r.type !== a.type) continue;
        out.push(r);
        if (out.length >= a.limit) return {results: out, truncated: true};
      }
    }
    return {results: out, truncated: false};
  },

  projects(t, a) {
    const ids = t.projects.id();
    if (!ids.length) return [];
    const names = t.projects.name(), status = t.projects.status(), areas = t.projects.area.name();
    const due = t.projects.dueDate(), start = t.projects.activationDate(), tags = t.projects.tagNames();
    const area = a.area != null ? findArea(t, a.area).name() : null;
    const out = [];
    for (let i = 0; i < ids.length; i++) {
      if (a.status !== "all" && status[i] !== a.status) continue;
      if (area && areas[i] !== area) continue;
      out.push({id: ids[i], title: names[i], status: status[i], area: areas[i] || null,
                start_date: ymd(start[i]), deadline: ymd(due[i]), tags: splitTags(tags[i])});
    }
    return out;
  },

  areas(t, a) {
    const ids = t.areas.id();
    if (!ids.length) return [];
    const names = t.areas.name(), tags = t.areas.tagNames(), collapsed = t.areas.collapsed();
    return ids.map((id, i) => ({id: id, title: names[i], tags: splitTags(tags[i]), collapsed: collapsed[i]}));
  },

  area(t, a) {
    const ar = findArea(t, a.id);
    const aid = ar.id();
    const pIds = t.projects.id(), pAreas = t.projects.area.id(), pNames = t.projects.name(), pStatus = t.projects.status();
    const projects = [];
    for (let i = 0; i < pIds.length; i++) {
      if (pAreas[i] !== aid) continue;
      if (!a.includeCompleted && pStatus[i] !== "open") continue;
      projects.push({id: pIds[i], title: pNames[i], status: pStatus[i]});
    }
    let todos = readRows(t, ar.toDos, {withDone: true}).filter((r) => r.type === "to-do");
    if (!a.includeCompleted) todos = todos.filter((r) => r.status === "open");
    return {id: aid, type: "area", title: ar.name(), tags: splitTags(ar.tagNames()),
            collapsed: ar.collapsed(), projects: projects, items: todos};
  },

  tags(t, a) {
    const ids = t.tags.id();
    if (!ids.length) return [];
    const names = t.tags.name(), keys = t.tags.keyboardShortcut();
    const parents = t.tags.parentTag.name();
    return ids.map((id, i) => ({id: id, title: names[i], parent: parents[i] || null, shortcut: keys[i] || null}));
  },

  tagged(t, a) {
    const g = findTag(t, a.tag);
    let rows = readRows(t, g.toDos, {withDone: true});
    if (!a.includeCompleted) rows = rows.filter((r) => r.status === "open");
    return {tag: g.name(), total: rows.length, items: rows.slice(0, a.limit)};
  },

  // Write ops ---------------------------------------------------------------

  precheck(t, a) {
    const dest = precheck(t, a);
    if (a.area != null) findArea(t, a.area);
    if (a.id != null) getItem(t, a.id);
    return {destination: dest};
  },

  addTodo(t, a) {
    const dest = precheck(t, a);
    const props = {name: a.title};
    if (a.notes) props.notes = a.notes;
    const todo = t.ToDo(props);
    t.toDos.push(todo);  // new to-dos land in the Inbox
    const id = todo.id();
    const ref = t.toDos.byId(id);
    try {
      if (dest && dest.kind === "project") ref.project = t.projects.byId(dest.id);
      if (dest && dest.kind === "area") ref.area = t.areas.byId(dest.id);
      applyFields(t, ref, {deadline: a.deadline, tags: a.tags, schedule: a.schedule});
    } catch (e) {
      t.delete(ref);
      throw e;
    }
    return {id: id, destination: dest};
  },

  updateTodo(t, a) {
    const ref = getTodo(t, a.id);
    const dest = precheck(t, a);
    applyFields(t, ref, a);
    if (dest && dest.kind === "project") ref.project = t.projects.byId(dest.id);
    if (dest && dest.kind === "area") ref.area = t.areas.byId(dest.id);
    return {destination: dest};
  },

  addProject(t, a) {
    const area = a.area != null ? findArea(t, a.area) : null;
    if (a.tags != null) resolveTags(t, a.tags);
    const props = {name: a.title};
    if (a.notes) props.notes = a.notes;
    const p = t.Project(props);
    t.projects.push(p);
    const id = p.id();
    const ref = t.projects.byId(id);
    try {
      if (area) ref.area = area;
      applyFields(t, ref, {deadline: a.deadline, tags: a.tags, schedule: a.schedule});
      (a.todos || []).forEach((title) => {
        const td = t.ToDo({name: title});
        t.toDos.push(td);
        t.toDos.byId(td.id()).project = ref;
      });
    } catch (e) {
      t.delete(ref);
      throw e;
    }
    return {id: id};
  },

  updateProject(t, a) {
    const ref = getProject(t, a.id);
    const area = a.area != null && a.area !== "none" ? findArea(t, a.area) : null;
    applyFields(t, ref, a);
    if (area) ref.area = area;
    if (a.area === "none" && ref.area()) t.delete(ref.area);
    return true;
  },

  deleteItem(t, a) {
    const it = getItem(t, a.id);
    if (it.kind !== "to-do" && it.kind !== "project") fail("Use delete_area or delete_tag for a " + it.kind + ".");
    const title = it.ref.name();
    // Deleting from the Trash could remove it for good; leave that to empty_trash.
    if (it.trashed) return {id: a.id, type: it.kind, title: title, moved_to: "Trash", already_in_trash: true};
    t.delete(it.ref);
    return {id: a.id, type: it.kind, title: title, moved_to: "Trash"};
  },

  addArea(t, a) {
    if (a.tags != null) resolveTags(t, a.tags);
    const ar = t.Area({name: a.title});
    t.areas.push(ar);
    const ref = t.areas.byId(ar.id());
    if (a.tags != null) ref.tagNames = resolveTags(t, a.tags).join(", ");
    return {id: ref.id(), title: ref.name()};
  },

  updateArea(t, a) {
    const ref = findArea(t, a.id);
    const tags = nextTags(t, splitTags(ref.tagNames()), a);
    if (a.title != null) ref.name = a.title;
    if (tags != null) ref.tagNames = tags.join(", ");
    if (a.collapsed != null) ref.collapsed = a.collapsed;
    return {id: ref.id(), title: ref.name(), tags: splitTags(ref.tagNames()), collapsed: ref.collapsed()};
  },

  deleteArea(t, a) {
    const ref = findArea(t, a.id);
    const out = {id: ref.id(), title: ref.name(), deleted: true};
    t.delete(ref);
    return out;
  },

  addTag(t, a) {
    if (findIn(t.tags, a.title, "tag", false)) fail("A tag named " + JSON.stringify(a.title) + " already exists.");
    const parent = a.parent != null ? findTag(t, a.parent) : null;
    const g = t.Tag({name: a.title});
    t.tags.push(g);
    const ref = t.tags.byId(g.id());
    if (parent) ref.parentTag = parent;
    if (a.shortcut) ref.keyboardShortcut = a.shortcut;
    return {id: ref.id(), title: ref.name(), parent: parent ? parent.name() : null};
  },

  updateTag(t, a) {
    const ref = findTag(t, a.id);
    if (a.title != null) ref.name = a.title;
    if (a.parent === "none") {
      if (ref.parentTag()) t.delete(ref.parentTag);
    } else if (a.parent != null) {
      const p = findTag(t, a.parent);
      if (p.id() === ref.id()) fail("A tag can't be its own parent.");
      ref.parentTag = p;
    }
    if (a.shortcut != null) ref.keyboardShortcut = a.shortcut;
    const p = ref.parentTag();
    return {id: ref.id(), title: ref.name(), parent: p ? p.name() : null, shortcut: ref.keyboardShortcut() || null};
  },

  deleteTag(t, a) {
    const ref = findTag(t, a.id);
    const out = {id: ref.id(), title: ref.name(), deleted: true};
    t.delete(ref);
    return out;
  },

  show(t, a) {
    const key = lower(a.target);
    for (const name of Object.keys(LISTS)) {
      if (key === name.toLowerCase()) { t.show(t.lists.byId(LISTS[name])); t.activate(); return {shown: name}; }
    }
    const it = getItem(t, a.target);
    t.show(it.ref);
    t.activate();
    return {shown: it.ref.name(), type: it.kind};
  },

  logCompleted(t, a) { t.logCompletedNow(); return true; },

  emptyTrash(t, a) {
    const n = t.lists.byId(LISTS.Trash).toDos.id().length;
    t.emptyTrash();
    return {deleted: n};
  },

  // After a things:/// add, find what it created: newest item with this exact title
  // created at or after `since` (ms since epoch).
  findNew(t, a) {
    const coll = a.kind === "project" ? t.projects : t.toDos;
    const ids = coll.id();
    if (!ids.length) return null;
    const names = coll.name(), created = coll.creationDate();
    let best = null, bestTime = 0;
    for (let i = 0; i < ids.length; i++) {
      if (names[i] !== a.title || !created[i]) continue;
      const ts = created[i].getTime();
      if (ts >= a.since && ts >= bestTime) { best = ids[i]; bestTime = ts; }
    }
    return best;
  },
};
