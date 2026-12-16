/* Angband Forge - editor UI */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const S = {
  meta: null,
  types: [],
  schemas: {},
  type: null,
  schema: null,
  items: [],
  index: null,
  record: null,
  tab: "fields",
  map: null,
  mapBrush: null,
  scripts: [],
  scriptType: null,
  scriptName: null,
  scenarios: [],
  scenario: null,
  scenarioIsNew: false,
  rawNames: [],
  rawName: null,
  buildTimer: null,
  buildSeenRunning: false,
};

/* ------------------------------------------------------------------ */
/* utilities                                                           */
/* ------------------------------------------------------------------ */

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  let data = null;
  try {
    data = await res.json();
  } catch (e) {
    data = { error: `HTTP ${res.status}` };
  }
  if (!res.ok) {
    const err = new Error(data && data.error ? data.error : `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") {
      node.addEventListener(k.slice(2), v);
    } else if (k === "html") node.innerHTML = v;
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, v);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function toast(message, kind = "") {
  const wrap = $("#toasts");
  const node = h("div", { class: `toast ${kind}` }, message);
  wrap.append(node);
  setTimeout(() => {
    node.style.transition = "opacity .3s";
    node.style.opacity = "0";
    setTimeout(() => node.remove(), 320);
  }, 3200);
}

function openModal(title, body, buttons = []) {
  $("#modal-title").textContent = title;
  const bodyNode = $("#modal-body");
  bodyNode.innerHTML = "";
  if (body instanceof Node) bodyNode.append(body);
  else bodyNode.innerHTML = String(body);
  const foot = $("#modal-foot");
  foot.innerHTML = "";
  for (const b of buttons) {
    foot.append(h("button", { class: `btn ${b.cls || ""}`,
      onclick: () => b.onClick && b.onClick() }, b.label));
  }
  $("#modal").hidden = false;
}

function closeModal() {
  $("#modal").hidden = true;
}

function confirmDialog(title, message, actionLabel = "Confirm") {
  return new Promise((resolve) => {
    openModal(title, message, [
      { label: "Cancel", cls: "ghost", onClick: () => { closeModal(); resolve(false); } },
      { label: actionLabel, cls: "danger", onClick: () => { closeModal(); resolve(true); } },
    ]);
  });
}

function escapeHtml(s) {
  return String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/* ------------------------------------------------------------------ */
/* boot                                                                */
/* ------------------------------------------------------------------ */

async function boot() {
  bindEvents();
  try {
    S.meta = await api("/api/meta");
  } catch (err) {
    document.body.innerHTML =
      `<div style="padding:40px;color:#e04b4b;font-family:monospace">
        Could not reach the editor server.<br><br>${escapeHtml(err.message)}</div>`;
    return;
  }
  $("#tree-path").textContent = S.meta.root;
  S.types = S.meta.types;
  renderSidebar();
  renderFoot();
  await selectType("object");
  refreshBuild();
}

function renderSidebar() {
  const ul = $("#type-list");
  ul.innerHTML = "";
  for (const t of S.types) {
    ul.append(h("li", {},
      h("button", {
        class: "nav-btn",
        dataset: { type: t.id },
        onclick: () => selectType(t.id),
      },
        h("span", { class: "ico" }, glyphFor(t.id)),
        t.label,
        h("span", { class: "n" }, String(t.count ?? "")))));
  }
}

function glyphFor(type) {
  return {
    object: "\u2694", object_base: "\u{1F5E1}", ego_item: "\u2728",
    artifact: "\u{1F48E}", monster: "\u{1F409}", monster_base: "\u{1F43E}",
    monster_spell: "\u2726", trap: "\u26A0", vault: "\u{1F5FA}",
    room_template: "\u{1F3DB}", dungeon_profile: "\u{1F3E0}",
    quest: "\u{1F4DC}", activation: "\u26A1", terrain: "\u26F0",
  }[type] || "\u25CF";
}

function renderFoot() {
  const m = S.meta;
  $("#meta-foot").innerHTML =
    `${escapeHtml(m.gamedata)}<br>` +
    `${m.objects} objects &middot; ${m.monsters} monsters<br>` +
    `${m.tvals} tvals &middot; ${m.effects} effects`;
}

function showView(name) {
  for (const v of ["records", "scripts", "scenarios", "raw", "validate", "help"]) {
    $(`#view-${v}`).hidden = v !== name;
  }
  $$(".nav-btn").forEach((b) => b.classList.remove("active"));
}

function activateNav(predicate) {
  $$(".nav-btn").forEach((b) => b.classList.toggle("active", predicate(b)));
}

/* ------------------------------------------------------------------ */
/* records                                                             */
/* ------------------------------------------------------------------ */

async function selectType(type) {
  S.type = type;
  showView("records");
  activateNav((b) => b.dataset.type === type);
  $("#detail").hidden = true;
  $("#detail-empty").hidden = false;

  try {
    const [schema, list] = await Promise.all([
      S.schemas[type] ? Promise.resolve(S.schemas[type]) : api(`/api/schema/${type}`),
      api(`/api/list/${type}`),
    ]);
    S.schema = schema;
    S.schemas[type] = schema;
    S.items = list.items;
    $("#list-title").textContent = schema.label;
    $("#search").value = "";
    renderList();
    if (S.items.length) {
      await openRecord(0);
    } else {
      S.index = null;
      S.record = null;
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderList() {
  const ul = $("#record-list");
  ul.innerHTML = "";
  const q = $("#search").value.trim().toLowerCase();
  const items = q ? S.items.filter((i) => i.name.toLowerCase().includes(q)) : S.items;
  $("#list-count").textContent = `${items.length} / ${S.items.length}`;
  for (const item of items) {
    const metaParts = [];
    for (const f of S.schema.summary_fields || []) {
      if (item[f] !== undefined && item[f] !== "") metaParts.push(item[f]);
    }
    const li = h("li", {
      class: item.index === S.index ? "active" : "",
      onclick: () => openRecord(item.index),
    },
      h("span", { class: "rname" }, item.name || "(unnamed)"),
      h("span", { class: "rmeta" },
        `#${item.index}` + (metaParts.length ? " · " + metaParts.join(" · ") : "")));
    ul.append(li);
  }
}

async function openRecord(index) {
  try {
    const rec = await api(`/api/record/${S.type}/${index}`);
    S.index = index;
    S.record = rec;
    S.tab = "fields";
    renderList();
    renderDetail();
  } catch (err) {
    toast(err.message, "error");
  }
}

function renderDetail() {
  const rec = S.record;
  if (!rec) {
    $("#detail").hidden = true;
    $("#detail-empty").hidden = false;
    return;
  }
  $("#detail-empty").hidden = true;
  $("#detail").hidden = false;
  $("#detail-title").textContent = rec.name || "(unnamed)";
  $("#detail-crumb").textContent =
    `${S.schema.singular} · index ${rec.index} · ${S.schema.file}`;

  const mapTab = $(`#detail-tabs [data-tab="map"]`);
  mapTab.hidden = !(S.type === "vault" || S.type === "room_template");

  $$("#detail-tabs .tab").forEach((t) =>
    t.classList.toggle("active", t.dataset.tab === S.tab));

  $("#tab-fields").hidden = S.tab !== "fields";
  $("#tab-script").hidden = S.tab !== "script";
  $("#tab-map").hidden = S.tab !== "map";
  $("#tab-raw").hidden = S.tab !== "raw";

  renderFields();
  renderScriptTab();
  renderDirectives();
  if (S.tab === "map") loadMap();
}

function renderFields() {
  const root = $("#tab-fields");
  root.innerHTML = "";
  const rec = S.record;
  const schema = S.schema;
  const bySection = new Map();

  for (const f of schema.fields) {
    const sec = f.section || "General";
    if (!bySection.has(sec)) bySection.set(sec, []);
    bySection.get(sec).push(f);
  }

  for (const [section, fields] of bySection) {
    const sec = h("div", { class: "form-section" }, h("h3", {}, section));
    const grid = h("div", { class: "grid" });
    for (const f of fields) {
      if (f.hidden) continue;
      if (f.kind === "group") {
        grid.append(renderGroup(f));
      } else if (f.kind === "map") {
        continue;
      } else {
        grid.append(renderField(f, rec.values[f.key] || []));
      }
    }
    sec.append(grid);
    root.append(sec);
  }
}

function datalistFor(f) {
  const id = `dl-${S.type || "x"}-${f.key.replace(/[^a-z0-9]/gi, "-")}`;
  let dl = document.getElementById(id);
  if (dl) return id;
  dl = h("datalist", { id });
  for (const opt of f.options || []) dl.append(h("option", { value: opt }));
  document.body.append(dl);
  return id;
}

function renderField(f, values) {
  const wrap = h("div", {
    class: "field" + (f.wide ? " wide" : ""),
    dataset: { field: f.key, kind: f.kind },
  }, h("label", {}, f.label || f.key));

  if (f.kind === "flags") {
    wrap.append(renderFlagBox(f, values));
  } else if (f.kind === "desc") {
    const ta = h("textarea", { class: "desc", spellcheck: "false" });
    ta.value = values.join("\n");
    ta.dataset.value = "1";
    wrap.append(ta);
  } else {
    wrap.append(renderValueList(f, values.length ? values : [""]));
  }

  if (f.help) wrap.append(h("div", { class: "help" }, f.help));
  return wrap;
}

function colorDatalistFor(f) {
  const id = `dlc-${S.type || "x"}-${f.key.replace(/[^a-z0-9]/gi, "-")}`;
  if (document.getElementById(id)) return id;
  const dl = h("datalist", { id });
  const seen = new Set();
  for (const code of f.options || []) {
    if (!seen.has(code)) { dl.append(h("option", { value: code })); seen.add(code); }
  }
  for (const name of Object.values(f.color_names || {})) {
    if (!seen.has(name)) { dl.append(h("option", { value: name })); seen.add(name); }
  }
  document.body.append(dl);
  return id;
}

function renderValueList(f, values) {
  const box = h("div", { class: "inline-list" });
  const addRow = (value = "") => {
    const row = h("div", { class: "inline" });
    let input;
    if (f.kind === "enum" || f.kind === "colorname") {
      const listId = datalistFor(f);
      input = h("input", { type: "text", list: listId, value: value ?? "" });
    } else if (f.kind === "color") {
      input = h("input", { type: "text", list: colorDatalistFor(f), value: value ?? "" });
    } else if (f.kind === "int" || f.kind === "number") {
      input = h("input", { type: "number", value: value ?? "" });
    } else if (f.kind === "char") {
      input = h("input", { type: "text", maxlength: "1", value: value ?? "" });
    } else {
      input = h("input", { type: "text", value: value ?? "" });
    }
    input.dataset.value = "1";
    input.addEventListener("change", () => maybeRefreshGlyphPreview(f, wrap));
    input.addEventListener("input", () => maybeRefreshGlyphPreview(f, wrap));

    const remove = h("button", {
      class: "icon-btn", title: "Remove value",
      onclick: () => { row.remove(); },
    }, "&times;");
    row.append(input, remove);
    if (f.kind === "graphics") {
      row.append(h("span", { class: "swatch", "data-preview": "1" }));
    }
    box.append(row);
    return input;
  };

  const inputs = values.map((v) => addRow(v));
  box.append(h("div", {},
    h("button", {
      class: "btn ghost small", title: "Add another value",
      onclick: () => addRow("").focus(),
    }, "+ value")));

  if (f.kind === "graphics") {
    const upd = () => {
      for (const row of box.querySelectorAll(".inline")) {
        const input = row.querySelector("input[data-value]");
        const sw = row.querySelector("[data-preview]");
        if (!input || !sw) continue;
        const parts = (input.value || "").split(":");
        const char = parts[1] || "";
        const rgb = (f.color_rgb && f.color_rgb[char]) || "#666";
        sw.style.background = rgb;
      }
    };
    box.addEventListener("input", upd);
    queueMicrotask(upd);
  }
  return box;
}

function maybeRefreshGlyphPreview(f, wrap) {
  if (f.kind === "graphics") {
    for (const row of wrap.querySelectorAll(".inline")) {
      const input = row.querySelector("input");
      const sw = row.querySelector("[data-preview]");
      if (!input || !sw) continue;
      const char = (input.value.split(":")[1] || "");
      sw.style.background = (f.color_rgb && f.color_rgb[char]) || "#666";
    }
  }
}

function renderFlagBox(f, values) {
  const box = h("div", {});
  const flags = values.length
    ? values.join(" | ").split("|").map((s) => s.trim()).filter(Boolean)
    : [];
  const chipWrap = h("div", { class: "flag-box" });
  const draw = (list) => {
    chipWrap.innerHTML = "";
    if (!list.length) chipWrap.append(h("span", { class: "hint" }, "none"));
    for (const flag of list) {
      chipWrap.append(h("span", { class: "chip" }, flag,
        h("button", {
          title: "Remove",
          onclick: () => { draw(list.filter((x) => x !== flag)); },
        }, "\u00d7")));
    }
    chipWrap.dataset.flags = list.join(" | ");
  };
  draw(flags);

  const edit = h("button", {
    class: "btn ghost small",
    onclick: () => {
      const current = (chipWrap.dataset.flags || "").split("|")
        .map((s) => s.trim()).filter(Boolean);
      openFlagPicker(f, current, (picked) => draw(picked));
    },
  }, "Choose\u2026");

  box.append(chipWrap, h("div", {}, edit));
  return box;
}

function openFlagPicker(f, current, onSave) {
  const set = new Set(current);
  const search = h("input", { type: "text", placeholder: "Filter flags\u2026" });
  const grid = h("div", { class: "opt-grid" });
  const known = new Set(f.options || []);

  const draw = () => {
    const q = search.value.trim().toLowerCase();
    grid.innerHTML = "";
    const items = (f.options || []).filter((o) => !q || o.toLowerCase().includes(q));
    for (const opt of items) {
      const cb = h("input", { type: "checkbox", value: opt });
      cb.checked = set.has(opt);
      cb.addEventListener("change", () => {
        if (cb.checked) set.add(opt); else set.delete(opt);
      });
      grid.append(h("label", { class: "opt" }, cb, opt));
    }
    if (!items.length) grid.append(h("div", { class: "hint" }, "No matches."));
  };
  search.addEventListener("input", draw);
  draw();

  // Preserve any unknown values so hand-written flags are not lost.
  for (const v of current) {
    if (!known.has(v) && v) {
      const cb = h("input", { type: "checkbox", checked: true });
      cb.addEventListener("change", () => { if (cb.checked) set.add(v); else set.delete(v); });
      grid.append(h("label", { class: "opt" }, cb, `${v} (custom)`));
    }
  }

  const body = h("div", {},
    h("div", { class: "inline", style: "margin-bottom:10px" }, search,
      h("button", { class: "btn ghost small",
        onclick: () => { set.clear(); draw(); } }, "None")),
    grid);

  openModal(`Flags — ${f.label || f.key}`, body, [
    { label: "Cancel", cls: "ghost", onClick: closeModal },
    { label: "Apply", cls: "gold", onClick: () => {
      const ordered = [];
      const all = [...(f.options || [])];
      for (const k of set) if (!all.includes(k)) all.push(k);
      for (const k of all) if (set.has(k)) ordered.push(k);
      onSave(ordered);
      closeModal();
    } },
  ]);
}

function renderGroup(g) {
  const wrap = h("div", { class: "field wide", dataset: { group: g.id } },
    h("label", {}, g.label));
  const table = h("table");
  const head = h("tr");
  for (const f of g.item_fields) head.append(h("th", {}, f.label || f.key));
  head.append(h("th", {}, ""));
  table.append(h("thead", {}, head));
  const tbody = h("tbody");
  table.append(tbody);

  const addRow = (item = {}) => {
    const tr = h("tr");
    for (const f of g.item_fields) {
      let input;
      if (f.kind === "enum" || f.kind === "colorname") {
        input = h("input", { type: "text", list: datalistFor(f), value: item[f.key] || "" });
      } else if (f.kind === "color") {
        input = h("input", { type: "text", list: colorDatalistFor(f), value: item[f.key] || "" });
      } else if (f.kind === "int" || f.kind === "number") {
        input = h("input", { type: "number", value: item[f.key] ?? "" });
      } else {
        input = h("input", { type: "text", value: item[f.key] ?? "" });
      }
      input.dataset.key = f.key;
      tr.append(h("td", {}, input));
    }
    tr.append(h("td", {},
      h("div", { class: "row-actions" },
        h("button", { class: "icon-btn", title: "Move up",
          onclick: () => { const p = tr.previousElementSibling; if (p) p.before(tr); } }, "\u2191"),
        h("button", { class: "icon-btn", title: "Move down",
          onclick: () => { const n = tr.nextElementSibling; if (n) n.after(tr); } }, "\u2193"),
        h("button", { class: "icon-btn", title: "Remove",
          onclick: () => tr.remove() }, "\u00d7"))));
    tbody.append(tr);
  };

  const parsed = (S.record && S.record.groups && S.record.groups[g.id]) || [];
  parsed.forEach(addRow);
  if (!parsed.length) {
    tbody.append(h("tr", {}, h("td", { colspan: g.item_fields.length + 1 },
      h("div", { class: "group-empty" }, "No entries."))));
  }

  wrap.append(
    h("div", { class: "group" }, table,
      h("div", { class: "group-foot" },
        h("button", { class: "btn ghost small",
          onclick: () => {
            const empty = tbody.querySelector(".group-empty");
            if (empty) empty.closest("tr").remove();
            addRow();
          } }, `+ Add ${g.label.toLowerCase()}`))));
  return wrap;
}

function collectForm() {
  const values = {};
  const groups = {};
  for (const f of S.schema.fields) {
    if (f.hidden) continue;
    if (f.kind === "group") {
      const wrap = $(`#tab-fields [data-group="${f.id}"]`);
      if (!wrap) continue;
      const rows = [];
      for (const tr of wrap.querySelectorAll("tbody tr")) {
        const inputs = tr.querySelectorAll("[data-key]");
        if (!inputs.length) continue;
        const item = {};
        inputs.forEach((i) => { item[i.dataset.key] = i.value; });
        rows.push(item);
      }
      groups[f.id] = rows;
      continue;
    }
    if (f.kind === "map") continue;
    const wrap = $(`#tab-fields [data-field="${cssEscape(f.key)}"]`);
    if (!wrap) continue;
    if (f.kind === "flags") {
      const box = wrap.querySelector(".flag-box");
      const raw = (box && box.dataset.flags) || "";
      const flags = raw.split("|").map((s) => s.trim()).filter(Boolean);
      values[f.key] = flags.length ? [flags.join(" | ")] : [];
    } else if (f.kind === "desc") {
      const ta = wrap.querySelector("textarea");
      const lines = (ta ? ta.value : "").split("\n").map((s) => s.replace(/\s+$/, ""));
      while (lines.length && !lines[lines.length - 1]) lines.pop();
      values[f.key] = lines;
    } else {
      const vals = [];
      for (const input of wrap.querySelectorAll("input[data-value], select[data-value]")) {
        if (input.value !== "") vals.push(input.value);
      }
      values[f.key] = vals;
    }
  }
  return { values, groups };
}

function cssEscape(value) {
  return String(value).replace(/["\\]/g, "\\$&");
}

function renderDirectives() {
  const pre = $("#tab-raw");
  pre.innerHTML = "";
  const rec = S.record;
  const lines = [];
  for (const f of rec.fields || []) {
    if (f.is_comment) lines.push(f.raw.replace(/\n$/, ""));
    else lines.push(`${f.key}:${f.value}`);
  }
  pre.append(h("p", { class: "hint" },
    "Read-only view of the directives stored for this record. " +
    "Comments and unknown directives are preserved on save."));
  pre.append(h("pre", { class: "code", style: "padding:12px;background:#0b0d10;border:1px solid #232830;border-radius:6px;overflow:auto" },
    lines.join("\n")));
}

async function saveRecord() {
  if (!S.record) return;
  const { values, groups } = collectForm();
  try {
    const result = await api(`/api/record/${S.type}/${S.index}`, {
      method: "PUT",
      body: JSON.stringify({ values, groups }),
    });
    toast(`Saved ${result.name}`, "ok");
    S.record = result.record;
    S.index = result.index;
    const list = await api(`/api/list/${S.type}`);
    S.items = list.items;
    S.scripts = S.scripts; // unchanged
    renderList();
    renderDetail();
  } catch (err) {
    toast(err.message, "error");
  }
}

async function newRecord() {
  const schema = S.schema;
  const base = `New ${schema.singular}`;
  const names = new Set(S.items.map((i) => i.name));
  let name = base, n = 2;
  while (names.has(name)) name = `${base} ${n++}`;

  const values = { name: [name] };
  for (const f of schema.fields) {
    if (f.kind === "group" || f.hidden || f.kind === "map") continue;
    if (f.required && f.key !== "name") {
      const opts = f.options || [];
      values[f.key] = [opts.length ? opts[0] : ""];
    }
  }
  try {
    const result = await api(`/api/record/${S.type}`, {
      method: "POST",
      body: JSON.stringify({ values, groups: {} }),
    });
    toast(`Created ${result.name}`, "ok");
    const list = await api(`/api/list/${S.type}`);
    S.items = list.items;
    renderList();
    await openRecord(result.index);
    const first = $("#tab-fields input[data-value]");
    if (first) { first.focus(); first.select(); }
  } catch (err) {
    toast(err.message, "error");
  }
}

async function deleteRecord() {
  if (!S.record) return;
  if (!(await confirmDialog("Delete record",
      `Delete <strong>${escapeHtml(S.record.name)}</strong>? This removes the record from ` +
      `<code>${escapeHtml(S.schema.file)}</code> and detaches its script.`,
      "Delete"))) return;
  try {
    await api(`/api/record/${S.type}/${S.index}`, { method: "DELETE" });
    toast("Record deleted", "ok");
    const list = await api(`/api/list/${S.type}`);
    S.items = list.items;
    S.index = null;
    S.record = null;
    renderList();
    $("#detail").hidden = true;
    $("#detail-empty").hidden = false;
    if (S.items.length) await openRecord(0);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function duplicateRecord() {
  if (!S.record) return;
  try {
    const result = await api(`/api/duplicate/${S.type}/${S.index}`, { method: "POST" });
    toast(`Duplicated as ${result.name}`, "ok");
    const list = await api(`/api/list/${S.type}`);
    S.items = list.items;
    renderList();
    await openRecord(result.index);
  } catch (err) {
    toast(err.message, "error");
  }
}

/* ------------------------------------------------------------------ */
/* scripts                                                             */
/* ------------------------------------------------------------------ */

function scriptTemplate(type, name) {
  const header = `-- ${type} script for: ${name}\n`;
  switch (type) {
    case "object":
      return header + `
-- Called when the object is used. Return false to suppress the normal effect.
function on_use(ctx)
    angband.log("used " .. ctx.name)
    angband.msg("The " .. ctx.name .. " pulses with strange light.")
end
`;
    case "monster":
      return header + `
-- Called at the start of this monster's turn. Return false to skip its turn.
function on_turn(ctx)
    if angband.random(20) == 1 then
        angband.msg(ctx.name .. " chants in a forgotten tongue.")
        angband.damage_player(angband.random(6), ctx.name)
    end
end
`;
    case "trap":
      return header + `
-- Called when the trap is triggered. Return false to suppress the trap.
function on_trigger(ctx)
    angband.msg("The " .. (ctx.trap_name or "rune") .. " flares!")
    angband.damage_player(angband.random(8), "a cunning trap")
end
`;
    case "vault":
      return header + `
-- Called after this vault is built.
function on_vault(ctx)
    angband.log("vault built: " .. ctx.vault_name .. " at depth " .. ctx.depth)
end
`;
    case "room":
      return header + `
-- Called after this room template is built.
function on_room(ctx)
    angband.log("room built: " .. ctx.name)
end
`;
    case "scenario":
      return header + `
-- Called after a new level is generated.
function on_level(ctx)
    if ctx.depth ~= 10 then return end
    angband.msg("An unnatural stillness settles over the dungeon.")
end
`;
    case "global":
      return header + `
-- Global scripts receive on_init and on_level.
function on_init(ctx)
    angband.log("game started")
end

function on_level(ctx)
    angband.log("level " .. ctx.depth)
end
`;
    default:
      return header;
  }
}

function renderScriptTab() {
  const root = $("#tab-script");
  root.innerHTML = "";
  const type = S.type;
  const name = S.record.name;
  const supported = ["object", "monster", "trap", "vault", "room_template"]
    .includes(type);
  if (!supported) {
    root.append(h("p", { class: "hint" },
      `Scripts can be attached to objects, NPCs, traps, vaults and rooms. ` +
      `Use the Scenarios view for scenario scripts.`));
    return;
  }
  const scriptType = type === "room_template" ? "room" : type;
  const payload = S.record.script || { text: "" };
  const text = payload.text || scriptTemplate(scriptType, name);
  const existing = !!payload.text;

  const info = h("div", { class: "script-meta" },
    `hook type: ${scriptType} · key: ${name} · ` +
    (existing ? "script attached" : "no script yet (template shown)"));

  const ta = h("textarea", { class: "code", spellcheck: "false" });
  ta.value = text;

  const hint = h("span", { class: "hint" }, existing ? "" : "Saving will attach this script.");

  const bar = h("div", { class: "script-bar" },
    h("button", { class: "btn ghost small", onclick: () => {
      const errors = null;
      api("/api/script/validate", {
        method: "POST",
        body: JSON.stringify({ text: ta.value }),
      }).then((r) => setHint(hint, r.errors));
    } }, "Check syntax"),
    h("button", { class: "btn ghost small", onclick: () => {
      openModal(`Lua API — ${scriptType}`, apiHelpNode());
    } }, "API reference"),
    existing ? h("button", { class: "btn danger small", onclick: async () => {
      if (!(await confirmDialog("Detach script",
        `Remove the script from <strong>${escapeHtml(name)}</strong>?`, "Detach"))) return;
      try {
        await api(`/api/script/${scriptType}/${encodeURIComponent(name)}`, { method: "DELETE" });
        toast("Script removed", "ok");
        S.record.script = { text: "" };
        renderScriptTab();
      } catch (err) { toast(err.message, "error"); }
    } }, "Detach") : null,
    h("span", { class: "spacer" }),
    hint,
    h("button", { class: "btn gold", onclick: async () => {
      try {
        const r = await api(`/api/script/${scriptType}/${encodeURIComponent(name)}`, {
          method: "POST",
          body: JSON.stringify({ text: ta.value, enabled: true }),
        });
        setHint(hint, r.errors, "saved");
        S.record.script = { text: ta.value };
        toast("Script saved", "ok");
      } catch (err) { toast(err.message, "error"); }
    } }, "Save script"));

  root.append(info, ta, bar);
}

function setHint(node, errors, savedLabel) {
  if (savedLabel) {
    node.textContent = savedLabel + " · no syntax errors";
    node.className = "hint ok";
    return;
  }
  if (!errors || !errors.length) {
    node.textContent = "No syntax errors";
    node.className = "hint ok";
  } else {
    node.textContent = errors.join("; ");
    node.className = "hint err";
  }
}

async function loadScripts() {
  try {
    S.scripts = await api("/api/scripts");
    renderScriptList();
  } catch (err) { toast(err.message, "error"); }
}

function renderScriptList() {
  const ul = $("#script-list");
  ul.innerHTML = "";
  const q = $("#script-search").value.trim().toLowerCase();
  const items = q
    ? S.scripts.filter((s) => `${s.type} ${s.name}`.toLowerCase().includes(q))
    : S.scripts;
  $("#script-count").textContent = `${items.length} / ${S.scripts.length}`;
  for (const s of items) {
    ul.append(h("li", {
      class: (s.type === S.scriptType && s.name === S.scriptName) ? "active" : "",
      onclick: () => openScript(s.type, s.name),
    },
      h("span", { class: "rname" }, s.name),
      h("span", { class: "rmeta" },
        `${s.type} · ${s.file}${s.exists ? "" : " · MISSING"}`)));
  }
  if (!items.length) {
    ul.append(h("li", {}, h("span", { class: "rmeta" }, "No scripts yet.")));
  }
}

async function openScript(type, name) {
  S.scriptType = type;
  S.scriptName = name;
  try {
    const data = await api(`/api/script/${type}/${encodeURIComponent(name)}`);
    $("#script-help").hidden = true;
    $("#script-detail").hidden = false;
    $("#script-meta").textContent = `${type} · ${name}`;
    $("#script-text").value = data.text || scriptTemplate(type, name);
    $("#script-hint").textContent = "";
    renderScriptList();
  } catch (err) { toast(err.message, "error"); }
}

async function saveScriptLibrary() {
  if (!S.scriptType) return;
  const text = $("#script-text").value;
  try {
    const r = await api(`/api/script/${S.scriptType}/${encodeURIComponent(S.scriptName)}`, {
      method: "POST",
      body: JSON.stringify({ text, enabled: true }),
    });
    setHint($("#script-hint"), r.errors, "saved");
    toast("Script saved", "ok");
    await loadScripts();
  } catch (err) { toast(err.message, "error"); }
}

async function deleteScriptLibrary() {
  if (!S.scriptType) return;
  if (!(await confirmDialog("Remove script",
    `Delete <strong>${escapeHtml(S.scriptName)}</strong> from the index?`, "Remove"))) return;
  try {
    await api(`/api/script/${S.scriptType}/${encodeURIComponent(S.scriptName)}`,
      { method: "DELETE" });
    toast("Script removed", "ok");
    S.scriptType = null;
    S.scriptName = null;
    $("#script-detail").hidden = true;
    $("#script-help").hidden = false;
    await loadScripts();
  } catch (err) { toast(err.message, "error"); }
}

async function viewScriptLog() {
  try {
    const data = await api("/api/scripts/log");
    openModal("script.log", h("pre", {
      class: "code",
      style: "max-height:60vh;overflow:auto;padding:12px;background:#0b0d10;border:1px solid #232830;border-radius:6px",
    }, data.log || "(empty)"), [{ label: "Close", cls: "ghost", onClick: closeModal }]);
  } catch (err) { toast(err.message, "error"); }
}

async function runScriptHookTest() {
  const btn = $("#btn-script-runtime");
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Testing…";
  try {
    const r = await api("/api/scripts/selftest", { method: "POST" });
    const pre = (text) => h("pre", {
      class: "code",
      style: "max-height:32vh;overflow:auto;padding:10px;background:#0b0d10;border:1px solid #232830;border-radius:6px;margin:6px 0 14px",
    }, text || "(empty)");
    const hookLines = Object.entries(r.hooks || {})
      .map(([key, value]) => `${key}: ${value}`).join("\n");
    const body = h("div", {},
      h("p", { class: "hint" },
        "Runs the game's test frontend once. Temporary test scripts are attached " +
        "to a ration of food, the filthy street urchin, the spiked pit, the Round " +
        "vault and the Tiny hidden room for the run, then removed, so every hook " +
        "fires without touching your own scripts."),
      h("h3", {}, "Hook results"),
      pre(hookLines),
      h("h3", {}, "script.log"),
      pre(r.log),
      h("h3", {}, "Game output"),
      pre(r.stdout + (r.stderr ? "\n" + r.stderr : "")));
    openModal("Script hook test", body,
      [{ label: "Close", cls: "ghost", onClick: closeModal }]);
    toast(r.ran ? "Hook test completed" : "Hook test did not run",
      r.ran ? "ok" : "error");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = label;
  }
}

/* ------------------------------------------------------------------ */
/* map editor                                                          */
/* ------------------------------------------------------------------ */

const MAP_LEGEND = [
  ["%", "outer wall / corridor"], ["#", "granite"], ["@", "impenetrable rock"],
  [".", "floor"], [" ", "empty"], [":", "rubble"], ["`", "lava"], ["/", "water"],
  [";", "tree"], ["&", "treasure / trap"], ["*", "treasure vein"], ["^", "trap"],
  ["+", "secret door"], ["'", "open door"], ["<", "up stairs"], [">", "down stairs"],
  ["$", "gold"], ["~", "chest"], ["]", "armor"], ["|", "weapon"], ["=", "ring"],
  ['"', "amulet"], ["!", "potion"], ["?", "scroll"], ["_", "staff"], ["-", "wand/rod"],
  [",", "food"], ["1", "mixed monster/item"], ["2", "monster"], ["3", "object"],
  ["4", "monster + treasure"], ["5", "object OOD"], ["6", "monster OOD"],
  ["7", "object very OOD"], ["8", "monster + big OOD"], ["9", "monster + treasure"],
  ["0", "monster deep OOD"], ["a", "monster by glyph"], ["A", "monster by glyph"],
];

function mapCellClass(ch) {
  if ("%#@".includes(ch)) return "terrain-wall";
  if (".: `/;".includes(ch)) return "terrain-floor";
  if ("&^*+".includes(ch)) return "trap";
  if ("$~]|=!?_-,".includes(ch)) return "object";
  if (/[0-9a-zA-Z]/.test(ch)) return "monster";
  return "";
}

async function loadMap() {
  if (!(S.type === "vault" || S.type === "room_template")) return;
  try {
    S.map = await api(`/api/map/${S.type}/${S.index}`);
    renderMap();
  } catch (err) { toast(err.message, "error"); }
}

function renderMap() {
  const root = $("#tab-map");
  root.innerHTML = "";
  if (!S.map) { root.append(h("p", { class: "hint" }, "Loading map…")); return; }

  const rowsInput = h("input", { type: "number", value: S.map.rows, min: "1" });
  const colsInput = h("input", { type: "number", value: S.map.columns, min: "1" });

  const grid = h("div", { class: "map-grid" });
  const cellPad = () => {
    const grid2 = S.map.grid;
    const rows = Math.max(1, parseInt(rowsInput.value, 10) || grid2.length);
    const cols = Math.max(1, parseInt(colsInput.value, 10) || (grid2[0] || "").length);
    grid.innerHTML = "";
    for (let y = 0; y < rows; y++) {
      const row = h("div", { class: "map-row" });
      const line = (grid2[y] || "").padEnd(cols, " ").slice(0, cols);
      S.map.grid[y] = line;
      for (let x = 0; x < cols; x++) {
        const ch = line[x] || " ";
        row.append(cell(h, ch, y, x, grid));
      }
      grid.append(row);
    }
    S.map.rows = rows;
    S.map.columns = cols;
    rowsInput.value = rows;
    colsInput.value = cols;
  };

  const toolbar = h("div", { class: "map-toolbar" },
    h("div", { class: "map-size" }, "rows", rowsInput, "columns", colsInput,
      h("button", { class: "btn ghost small", onclick: cellPad }, "Apply size")),
    h("span", { class: "hint" }, "Pick a symbol, then click cells. Keys type directly into the selected cell."),
    h("span", { class: "spacer" }),
    h("button", { class: "btn gold", onclick: saveMap }, "Save map"));

  const legend = h("div", { class: "map-legend" });
  for (const [ch, label] of MAP_LEGEND) {
    legend.append(h("div", {
      class: "legend-item",
      title: label,
      onclick: (e) => {
        S.mapBrush = ch;
        $$(".legend-item", legend).forEach((el2) => (el2.style.borderColor = ""));
        e.currentTarget.style.borderColor = "var(--gold)";
      },
    }, h("span", { class: "g" }, ch === " " ? "\u2423" : ch), label));
  }

  root.append(toolbar, grid, h("p", { class: "hint" },
    "Vault grids are padded to exactly the declared size; saving rewrites the D: lines."),
    legend);
  cellPad();
}

let mapSelected = null;
function cell(h, ch, y, x, grid) {
  const node = h("div", {
    class: `map-cell ${mapCellClass(ch)}`,
    title: `${y},${x}`,
  }, ch === " " ? "\u00b7" : ch);
  node.dataset.y = y;
  node.dataset.x = x;
  node.addEventListener("click", () => {
    mapSelected = { y, x, node };
    const row = Array.from(grid.children)[y];
    $$(".map-cell", row).forEach((c) => c.classList.remove("sel"));
    node.classList.add("sel");
    if (S.mapBrush) setCell(y, x, S.mapBrush, grid);
  });
  return node;
}

function setCell(y, x, ch, grid) {
  const row = Array.from(grid.children)[y];
  if (!row) return;
  const node = Array.from(row.children)[x];
  if (!node) return;
  S.map.grid[y] = (S.map.grid[y] || "").padEnd(x + 1, " ").slice(0, x) + ch +
    (S.map.grid[y] || "").slice(x + 1);
  node.textContent = ch === " " ? "\u00b7" : ch;
  node.className = `map-cell ${mapCellClass(ch)}` + (mapSelected && mapSelected.y === y && mapSelected.x === x ? " sel" : "");
}

function handleMapKey(e) {
  if (S.tab !== "map" || !S.map || !mapSelected) return;
  const target = e.target;
  if (target && /INPUT|TEXTAREA|SELECT/.test(target.tagName)) return;
  if (e.key.length === 1) {
    setCell(mapSelected.y, mapSelected.x, e.key, $("#tab-map .map-grid"));
    e.preventDefault();
  }
}

async function saveMap() {
  if (!S.map) return;
  try {
    const r = await api(`/api/map/${S.type}/${S.index}`, {
      method: "POST",
      body: JSON.stringify({
        rows: S.map.rows,
        columns: S.map.columns,
        grid: S.map.grid,
      }),
    });
    S.map = r.map;
    toast("Map saved", "ok");
    await refreshListOnly();
    renderMap();
  } catch (err) { toast(err.message, "error"); }
}

async function refreshListOnly() {
  const list = await api(`/api/list/${S.type}`);
  S.items = list.items;
  renderList();
}

/* ------------------------------------------------------------------ */
/* scenarios                                                           */
/* ------------------------------------------------------------------ */

const SCENARIO_TEMPLATE = {
  id: "",
  name: "New scenario",
  description: "",
  depth: 10,
  quest: { name: "New quest", level: 10, race: "", number: 1 },
  maps: [],
  monsters: [],
  objects: [],
  traps: [],
  spells: [],
  script: "",
};

async function loadScenarios() {
  try {
    S.scenarios = await api("/api/scenarios");
    renderScenarioList();
  } catch (err) { toast(err.message, "error"); }
}

function renderScenarioList() {
  const ul = $("#scenario-list");
  ul.innerHTML = "";
  $("#scenario-count").textContent = String(S.scenarios.length);
  for (const s of S.scenarios) {
    ul.append(h("li", {
      class: (S.scenario && s.id === S.scenario.id) ? "active" : "",
      onclick: () => openScenario(s.id),
    },
      h("span", { class: "rname" }, s.name || s.id),
      h("span", { class: "rmeta" },
        `${s.id} · depth ${s.depth}${s.deployed ? " · deployed" : ""}`)));
  }
  if (!S.scenarios.length) {
    ul.append(h("li", {}, h("span", { class: "rmeta" }, "No scenarios yet.")));
  }
}

async function openScenario(id) {
  try {
    const data = await api(`/api/scenario/${encodeURIComponent(id)}`);
    S.scenario = data;
    S.scenarioIsNew = false;
    renderScenarioForm();
    renderScenarioList();
  } catch (err) { toast(err.message, "error"); }
}

function newScenario() {
  S.scenario = JSON.parse(JSON.stringify(SCENARIO_TEMPLATE));
  S.scenarioIsNew = true;
  renderScenarioForm();
  $$("#scenario-list li").forEach((li) => li.classList.remove("active"));
}

function multiSelect(label, key, values) {
  const sel = h("select", { multiple: true, class: "multi-select" });
  sel.dataset.chosen = JSON.stringify(values || []);
  const wrap = h("div", { class: "field" }, h("label", {}, label), sel);
  wrap.dataset.multi = key;
  return wrap;
}

function renderScenarioForm() {
  const s = S.scenario;
  $("#scenario-empty").hidden = true;
  $("#scenario-detail").hidden = false;
  $("#scenario-title").textContent = s.name || "(untitled scenario)";
  $("#scenario-crumb").textContent =
    `${s.id || "(unsaved)"} · depth ${s.depth} · ` +
    (s.deployed ? "deployed" : "not deployed");

  const root = $("#scenario-form");
  root.innerHTML = "";
  const grid = h("div", { class: "scenario-grid" });

  const fields = [
    ["id", "Identifier (slug)", "text", s.id],
    ["name", "Name", "text", s.name],
    ["depth", "Depth", "number", s.depth],
    ["quest-name", "Quest name", "text", (s.quest && s.quest.name) || ""],
    ["quest-level", "Quest level", "number", (s.quest && s.quest.level) || 1],
    ["quest-race", "Quest boss", "text", (s.quest && s.quest.race) || ""],
    ["quest-number", "Quest count", "number", (s.quest && s.quest.number) || 1],
  ];
  for (const [key, label, kind, value] of fields) {
    const input = h("input", { type: kind, value: value ?? "" });
    input.dataset.skey = key;
    if (key === "quest-race") input.setAttribute("list", "dl-scenario-monsters");
    grid.append(h("div", { class: "field" }, h("label", {}, label), input));
  }
  grid.append(h("datalist", { id: "dl-scenario-monsters" }));

  const desc = h("textarea", {});
  desc.dataset.skey = "description";
  desc.value = s.description || "";
  grid.append(h("div", { class: "field wide" }, h("label", {}, "Description"), desc));

  const maps = multiSelect("Maps (vaults)", "maps", s.maps || []);
  const monsters = multiSelect("Monsters", "monsters", s.monsters || []);
  const objects = multiSelect("Objects", "objects", s.objects || []);
  const traps = multiSelect("Traps", "traps", s.traps || []);
  grid.append(maps, monsters, objects, traps);

  const script = h("textarea", { class: "code" });
  script.dataset.skey = "script";
  script.placeholder = "Leave empty to generate a default on_level script on deploy.";
  script.value = s.script || "";
  grid.append(h("div", { class: "field wide" }, h("label", {}, "Scenario script"), script));

  root.append(grid,
    h("p", { class: "scenario-note" },
      "Deploying writes the quest into quest.txt (matched by name) and installs the " +
      "script as the scenario hook in lib/custom/scripts/index.txt."));

  // Fill the multi-selects from reference lists.
  fillScenarioOptions();
}

async function fillScenarioOptions() {
  try {
    const [vaults, monsters, objects, traps] = await Promise.all([
      api("/api/list/vault"),
      api("/api/list/monster"),
      api("/api/list/object"),
      api("/api/list/trap"),
    ]);
    const sets = [
      ["maps", vaults.items],
      ["monsters", monsters.items],
      ["objects", objects.items],
      ["traps", traps.items],
    ];
    for (const [key, items] of sets) {
      const wrap = $(`#scenario-form [data-multi="${key}"]`);
      if (!wrap) continue;
      const sel = wrap.querySelector("select");
      const chosen = new Set(JSON.parse(sel.dataset.chosen || "[]"));
      for (const o of Array.from(sel.selectedOptions)) chosen.add(o.value);
      sel.innerHTML = "";
      for (const item of items) {
        const o = h("option", { value: item.name }, item.name);
        if (chosen.has(item.name)) o.selected = true;
        sel.append(o);
      }
    }
    const dl = document.getElementById("dl-scenario-monsters");
    if (dl) {
      dl.innerHTML = "";
      for (const m of monsters.items) dl.append(h("option", { value: m.name }));
    }
  } catch (err) { /* non-fatal */ }
}

function collectScenario() {
  const s = JSON.parse(JSON.stringify(S.scenario || SCENARIO_TEMPLATE));
  const get = (key) => {
    const node = $(`#scenario-form [data-skey="${key}"]`);
    return node ? node.value : "";
  };
  s.id = get("id").trim() || (S.scenario && S.scenario.id) || "";
  s.name = get("name");
  s.depth = parseInt(get("depth"), 10) || 0;
  s.description = get("description");
  s.quest = {
    name: get("quest-name"),
    level: parseInt(get("quest-level"), 10) || 1,
    race: get("quest-race"),
    number: parseInt(get("quest-number"), 10) || 1,
  };
  const multi = (key) => {
    const sel = $(`#scenario-form [data-multi="${cssEscape(key)}"] select`);
    return sel ? Array.from(sel.selectedOptions).map((o) => o.value) : [];
  };
  s.maps = multi("maps");
  s.monsters = multi("monsters");
  s.objects = multi("objects");
  s.traps = multi("traps");
  s.script = get("script");
  return s;
}

async function saveScenario() {
  if (!S.scenario) return;
  try {
    const payload = collectScenario();
    const saved = await api("/api/scenario", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    S.scenario = saved;
    S.scenarioIsNew = false;
    toast("Scenario saved", "ok");
    await loadScenarios();
    renderScenarioForm();
  } catch (err) { toast(err.message, "error"); }
}

async function deployScenario() {
  if (!S.scenario) return;
  try {
    const saved = await api("/api/scenario", {
      method: "POST",
      body: JSON.stringify(collectScenario()),
    });
    S.scenario = saved;
    const result = await api(`/api/scenario/${encodeURIComponent(saved.id)}/deploy`, {
      method: "POST",
      body: JSON.stringify(saved),
    });
    S.scenario = result.scenario;
    toast(result.notes.join(" · "), "ok");
    await loadScenarios();
    renderScenarioForm();
  } catch (err) { toast(err.message, "error"); }
}

async function deleteScenario() {
  if (!S.scenario || !S.scenario.id) return;
  if (!(await confirmDialog("Delete scenario",
    `Delete the scenario bundle <strong>${escapeHtml(S.scenario.id)}</strong>? ` +
    `Deployed quest entries and scripts are left in the game.`, "Delete"))) return;
  try {
    await api(`/api/scenario/${encodeURIComponent(S.scenario.id)}`, { method: "DELETE" });
    S.scenario = null;
    $("#scenario-detail").hidden = true;
    $("#scenario-empty").hidden = false;
    toast("Scenario deleted", "ok");
    await loadScenarios();
  } catch (err) { toast(err.message, "error"); }
}

/* ------------------------------------------------------------------ */
/* raw files                                                           */
/* ------------------------------------------------------------------ */

async function loadRawList() {
  try {
    S.rawNames = await api("/api/raw");
    renderRawList();
  } catch (err) { toast(err.message, "error"); }
}

function renderRawList() {
  const ul = $("#raw-list");
  ul.innerHTML = "";
  const q = $("#raw-search").value.trim().toLowerCase();
  const items = q ? S.rawNames.filter((f) => f.name.toLowerCase().includes(q)) : S.rawNames;
  $("#raw-count").textContent = String(items.length);
  for (const f of items) {
    ul.append(h("li", {
      class: f.name === S.rawName ? "active" : "",
      onclick: () => openRaw(f.name),
    },
      h("span", { class: "rname" }, f.name),
      h("span", { class: "rmeta" }, `${(f.size / 1024).toFixed(1)} kB`)));
  }
}

async function openRaw(name) {
  try {
    const data = await api(`/api/raw/${encodeURIComponent(name)}`);
    S.rawName = name;
    $("#raw-title").textContent = name;
    $("#raw-text").value = data.text;
    renderRawList();
  } catch (err) { toast(err.message, "error"); }
}

async function saveRaw() {
  if (!S.rawName) return;
  try {
    await api(`/api/raw/${encodeURIComponent(S.rawName)}`, {
      method: "POST",
      body: JSON.stringify({ text: $("#raw-text").value }),
    });
    toast(`Saved ${S.rawName}`, "ok");
  } catch (err) { toast(err.message, "error"); }
}

/* ------------------------------------------------------------------ */
/* validation                                                          */
/* ------------------------------------------------------------------ */

async function runValidation() {
  showView("validate");
  activateNav((b) => b.dataset.view === "validate");
  $("#validate-crumb").textContent = "Checking data files…";
  $("#validate-results").innerHTML = "";
  try {
    const data = await api("/api/validate");
    const issues = data.issues || [];
    const errors = issues.filter((i) => i.severity === "error").length;
    const warnings = issues.length - errors;
    $("#validate-crumb").textContent =
      `${errors} error(s), ${warnings} warning(s) across all data files`;
    const root = $("#validate-results");
    if (!issues.length) {
      root.append(h("p", { class: "hint ok" }, "Everything looks consistent."));
    }
    for (const issue of issues) {
      const link = h("a", {
        href: "#",
        onclick: (e) => {
          e.preventDefault();
          if (issue.index >= 0 && S.types.some((t) => t.id === issue.type)) {
            selectType(issue.type).then(() => openRecord(issue.index));
          }
        },
      }, `${issue.type}[${issue.index}]`);
      root.append(h("div", { class: "issue" },
        h("span", { class: `sev ${issue.severity}` }, issue.severity),
        h("span", { class: "loc" }, issue.field || "—"),
        h("span", { class: "msg" }, link, " ", issue.message)));
    }
  } catch (err) {
    toast(err.message, "error");
  }
}

/* ------------------------------------------------------------------ */
/* build                                                               */
/* ------------------------------------------------------------------ */

async function refreshBuild() {
  try {
    const state = await api("/api/build");
    updateBuildUI(state);
    if (state.status === "running") {
      S.buildSeenRunning = true;
      openBuildDrawer();
      scheduleBuildPoll();
    }
  } catch (err) { /* ignore */ }
}

function updateBuildUI(state) {
  const dot = $("#build-dot");
  const label = $("#build-label");
  dot.className = "dot " + (state.status || "");
  label.textContent = state.status === "running"
    ? "building…"
    : (state.binary ? "built" : state.status || "idle");
  const badge = $("#build-drawer-state");
  badge.textContent = state.status || "idle";
  badge.className = "badge " + (state.status || "");
  const log = $("#build-log");
  if (state.log) log.textContent = state.log;
  if (state.status === "running") log.scrollTop = log.scrollHeight;
}

function openBuildDrawer() {
  $("#build-drawer").hidden = false;
}

async function startBuild() {
  openBuildDrawer();
  try {
    const r = await api("/api/build", {
      method: "POST",
      body: JSON.stringify({ clean: $("#build-clean").checked }),
    });
    if (!r.started) toast("A build is already running", "");
    S.buildSeenRunning = true;
    scheduleBuildPoll();
  } catch (err) { toast(err.message, "error"); }
}

function scheduleBuildPoll() {
  if (S.buildTimer) return;
  S.buildTimer = setInterval(async () => {
    try {
      const state = await api("/api/build");
      updateBuildUI(state);
      if (state.status !== "running") {
        clearInterval(S.buildTimer);
        S.buildTimer = null;
        if (state.status === "success") {
          toast(`Build succeeded: ${state.binary}`, "ok");
        } else if (state.status === "failed") {
          toast(`Build failed: ${state.error || "see log"}`, "error");
        }
      }
    } catch (err) {
      clearInterval(S.buildTimer);
      S.buildTimer = null;
    }
  }, 700);
}

/* ------------------------------------------------------------------ */
/* help                                                                */
/* ------------------------------------------------------------------ */

const HELP_HTML = `
<h2>Scripting guide</h2>
<p>Angband Forge attaches real Lua 5.4 scripts to game objects. The game loads
them from <code>lib/custom/scripts/index.txt</code> (one <code>type|name|file</code>
line per script) at startup, so no recompilation is needed when you only change a
script — but the Build button also works.</p>
<p><strong>Run hook test</strong> in the Scripts view starts the game's test
frontend and exercises the object, NPC, trap, vault, room and global hooks with
real data, showing <code>script.log</code> and the dispatch results.</p>

<h3>Hooks</h3>
<table class="api-table">
<tr><th>Hook</th><th>Runs</th><th>Return false to…</th></tr>
<tr><td>on_init(ctx)</td><td>once when a game starts</td><td>—</td></tr>
<tr><td>on_use(ctx)</td><td>when the object is used</td><td>skip the normal effect</td></tr>
<tr><td>on_turn(ctx)</td><td>at the start of an NPC's turn</td><td>skip the NPC's action</td></tr>
<tr><td>on_trigger(ctx)</td><td>when a trap triggers</td><td>skip the trap effect</td></tr>
<tr><td>on_level(ctx)</td><td>after a level is generated</td><td>—</td></tr>
<tr><td>on_vault(ctx)</td><td>after a vault is built</td><td>—</td></tr>
<tr><td>on_room(ctx)</td><td>after a room template is built</td><td>—</td></tr>
</table>

<h3>The context table</h3>
<p>Every hook receives one table. It always has <code>type</code>, <code>name</code>,
<code>depth</code>, <code>player_level</code>, <code>player_hp</code>,
<code>player_max_hp</code>, <code>player_gold</code> and <code>player_food</code>.
Object hooks add <code>object_name</code>, <code>object_tval</code>,
<code>object_sval</code> and <code>object_number</code>; monster hooks add
<code>monster_name</code>, <code>monster_hp</code>, <code>monster_max_hp</code>
and <code>monster_speed</code>; trap hooks add <code>trap_name</code> and
<code>trap_desc</code>; vault and room hooks add <code>vault_name</code>.</p>

<h3>angband API</h3>
<table class="api-table">
<tr><th>Function</th><th>Purpose</th></tr>
<tr><td>angband.msg(text)</td><td>Print a game message.</td></tr>
<tr><td>angband.log(text)</td><td>Append to <code>script.log</code>.</td></tr>
<tr><td>angband.player_hp()</td><td>Current hit points.</td></tr>
<tr><td>angband.player_max_hp()</td><td>Maximum hit points.</td></tr>
<tr><td>angband.player_level()</td><td>Player level.</td></tr>
<tr><td>angband.player_gold()</td><td>Gold carried.</td></tr>
<tr><td>angband.player_food()</td><td>Food value.</td></tr>
<tr><td>angband.player_has(flag)</td><td>True if the player has an object flag, e.g. <code>"RES_FIRE"</code>.</td></tr>
<tr><td>angband.depth()</td><td>Current dungeon depth.</td></tr>
<tr><td>angband.random(n)</td><td>Random integer from 0 to n-1.</td></tr>
<tr><td>angband.damage_player(n, source)</td><td>Damage the player.</td></tr>
<tr><td>angband.heal_player(n)</td><td>Heal the player.</td></tr>
<tr><td>angband.monster_hp()</td><td>Current monster HP (monster hooks).</td></tr>
<tr><td>angband.monster_max_hp()</td><td>Maximum monster HP.</td></tr>
<tr><td>angband.monster_name()</td><td>Monster race name.</td></tr>
<tr><td>angband.object_name()</td><td>Object kind name.</td></tr>
<tr><td>angband.trap_name()</td><td>Trap description.</td></tr>
<tr><td>angband.vault_name()</td><td>Vault or room name.</td></tr>
<tr><td>angband.summon(name)</td><td>Place a monster race near the player; returns true on success.</td></tr>
<tr><td>angband.effect(name, dice, subtype, radius, other, dir)</td><td>Run a game effect. <code>name</code> is from <code>list-effects.h</code>.</td></tr>
</table>

<h3>Examples</h3>
<pre>-- Object: a cursed blade that drinks life
function on_use(ctx)
    if angband.random(3) == 1 then
        angband.msg("The blade drinks your blood!")
        angband.damage_player(8, "the cursed blade")
    else
        angband.msg("The blade hums, disappointed.")
    end
    return false            -- skip the object's normal effect
end</pre>

<pre>-- NPC: a cowardly goblin that sometimes flees
function on_turn(ctx)
    if angband.monster_hp() &lt; angband.monster_max_hp() / 3
       and angband.random(4) == 1 then
        angband.msg(ctx.name .. " shrieks and runs!")
        return false        -- skip its normal turn
    end
end</pre>

<pre>-- Scenario: ambush on depth 20
function on_level(ctx)
    if ctx.depth ~= 20 then return end
    angband.msg("You feel watched.")
    for i = 1, 3 do
        angband.effect("SUMMON", "1", 0, 0, 0, 5)
    end
end</pre>

<h3>Script identity</h3>
<ul>
<li><strong>Objects</strong> match the raw object name, e.g. <code>&amp; Dagger~</code>.</li>
<li><strong>NPCs</strong> match the monster race name, e.g. <code>filthy street urchin</code>.</li>
<li><strong>Traps</strong> match <code>internal:display</code>, e.g. <code>pit:spiked pit</code>.</li>
<li><strong>Vaults / rooms</strong> match the record name.</li>
<li><strong>Scenarios</strong> match the scenario id.</li>
</ul>

<p>Errors are printed in game and appended to
<code>lib/custom/scripts/script.log</code>; a failing hook is disabled for the
rest of the session so it cannot flood the screen.</p>
`;

function apiHelpNode() {
  const node = h("div");
  node.innerHTML = HELP_HTML;
  return node;
}

/* ------------------------------------------------------------------ */
/* events                                                              */
/* ------------------------------------------------------------------ */

function bindEvents() {
  $("#search").addEventListener("input", renderList);
  $("#btn-new").addEventListener("click", newRecord);
  $("#btn-save").addEventListener("click", saveRecord);
  $("#btn-delete").addEventListener("click", deleteRecord);
  $("#btn-duplicate").addEventListener("click", duplicateRecord);

  $$("#detail-tabs .tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      S.tab = tab.dataset.tab;
      $$("#detail-tabs .tab").forEach((t) => t.classList.toggle("active", t === tab));
      $("#tab-fields").hidden = S.tab !== "fields";
      $("#tab-script").hidden = S.tab !== "script";
      $("#tab-map").hidden = S.tab !== "map";
      $("#tab-raw").hidden = S.tab !== "raw";
      if (S.tab === "map") loadMap();
    });
  });

  $$(".nav-btn[data-view]").forEach((b) => {
    b.addEventListener("click", async () => {
      const view = b.dataset.view;
      showView(view);
      activateNav((x) => x === b);
      if (view === "scripts") await loadScripts();
      if (view === "scenarios") await loadScenarios();
      if (view === "raw") await loadRawList();
      if (view === "validate") await runValidation();
      if (view === "help") {
        const body = $("#help-body");
        body.innerHTML = HELP_HTML;
      }
    });
  });

  $("#btn-validate").addEventListener("click", runValidation);
  $("#btn-revalidate").addEventListener("click", runValidation);

  $("#script-search").addEventListener("input", renderScriptList);
  $("#btn-script-save").addEventListener("click", saveScriptLibrary);
  $("#btn-script-delete").addEventListener("click", deleteScriptLibrary);
  $("#btn-script-log").addEventListener("click", viewScriptLog);
  $("#btn-script-runtime").addEventListener("click", runScriptHookTest);
  $("#btn-script-validate").addEventListener("click", async () => {
    try {
      const r = await api("/api/script/validate", {
        method: "POST",
        body: JSON.stringify({ text: $("#script-text").value }),
      });
      setHint($("#script-hint"), r.errors);
    } catch (err) { toast(err.message, "error"); }
  });

  $("#btn-new-scenario").addEventListener("click", newScenario);
  $("#btn-scenario-save").addEventListener("click", saveScenario);
  $("#btn-scenario-deploy").addEventListener("click", deployScenario);
  $("#btn-scenario-delete").addEventListener("click", deleteScenario);

  $("#raw-search").addEventListener("input", renderRawList);
  $("#btn-raw-save").addEventListener("click", saveRaw);

  $("#btn-build").addEventListener("click", startBuild);
  $("#btn-build-close").addEventListener("click", () => { $("#build-drawer").hidden = true; });
  $("#modal-close").addEventListener("click", closeModal);
  $("#modal").addEventListener("click", (e) => {
    if (e.target === $("#modal")) closeModal();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("#modal").hidden) closeModal();
    if ((e.ctrlKey || e.metaKey) && e.key === "s") {
      e.preventDefault();
      if (S.tab === "script" && !$("#tab-script").hidden) {
        const btn = $("#tab-script .btn.gold");
        if (btn) btn.click();
      } else if (!$("#detail").hidden) {
        saveRecord();
      }
    }
    if (S.tab === "map") handleMapKey(e);
  });
}

boot();
