"use strict";
// Warehouse Finder CRM screens. Every value from the API is untrusted (it comes
// from the web): it reaches the page only through textContent or safeLink().
// This file never parses strings as HTML.

const PAGE_SIZE = 20;
const OSM_TYPES = new Set(["node", "way", "relation"]);

const state = {
  csrfToken: null,
  warehouseOffset: 0,
  contactOffset: 0,
  selectedWarehouseId: null,
};

const byId = (identifier) => document.getElementById(identifier);

// ---- DOM helpers: text only ----

function element(tagName, text, className) {
  const node = document.createElement(tagName);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function cell(content) {
  const tableCell = document.createElement("td");
  if (content instanceof Node) tableCell.append(content);
  else tableCell.textContent = content ?? "";
  return tableCell;
}

// A clickable link only for http(s) URLs; anything else is shown as plain text.
function safeLink(address, label) {
  const text = label ?? address ?? "";
  if (typeof address !== "string" || !/^https?:\/\//i.test(address.trim())) {
    return element("span", text, "unsafe-link");
  }
  const anchor = element("a", text);
  anchor.href = address.trim();
  anchor.rel = "noopener noreferrer";
  anchor.target = "_blank";
  return anchor;
}

function openStreetMapLink(warehouse) {
  const osmType = String(warehouse.osm_type);
  const osmId = Number(warehouse.osm_id);
  if (!OSM_TYPES.has(osmType) || !Number.isSafeInteger(osmId)) return element("span", "");
  return safeLink(`https://www.openstreetmap.org/${osmType}/${osmId}`, "View on OpenStreetMap");
}

function statusBadge(status) {
  return element("span", status, `status status-${String(status).replace(/[^a-z]/g, "")}`);
}

function formatDate(value) {
  return value ? new Date(value).toLocaleString() : "";
}

function showMessage(text, isInfo = false) {
  const box = byId("message");
  box.textContent = text;
  box.className = isInfo ? "info" : "";
}

// ---- API ----

class LoginRequired extends Error {}

async function api(method, path, body) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && state.csrfToken) headers["X-CSRF-Token"] = state.csrfToken;
  const response = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
  });
  if (response.status === 401 && path !== "/login") {
    showLogin("Please log in.");
    throw new LoginRequired();
  }
  if (response.status === 204) return null;
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = payload && payload.detail;
    throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status})`);
  }
  return payload;
}

// Runs an action and reports its error, except a login redirect which already happened.
async function guarded(action) {
  try {
    await action();
  } catch (error) {
    if (!(error instanceof LoginRequired)) showMessage(error.message);
  }
}

// ---- login / logout ----

function showLogin(text = "") {
  state.csrfToken = null;
  byId("app-view").hidden = true;
  byId("user-box").hidden = true;
  byId("login-view").hidden = false;
  showMessage(text);
  byId("login-form").elements.username.focus();
}

function showApp(session) {
  state.csrfToken = session.csrf_token;
  byId("current-user").textContent = session.username;
  byId("login-view").hidden = true;
  byId("user-box").hidden = false;
  byId("app-view").hidden = false;
  showMessage("");
  selectTab("warehouses");
}

byId("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    const session = await api("POST", "/login", {
      username: form.elements.username.value,
      password: form.elements.password.value,
    });
    form.reset();
    showApp(session);
  } catch (error) {
    form.elements.password.value = "";
    showMessage(error.message);
  }
});

byId("logout-button").addEventListener("click", () =>
  guarded(async () => {
    await api("POST", "/logout");
    showLogin("Logged out.");
  })
);

// ---- tabs ----

const tabLoaders = {
  warehouses: () => loadWarehouses(),
  contacts: () => loadContactFilter().then(loadContacts),
  searches: () => loadSearches(),
};

function selectTab(name) {
  for (const tabButton of document.querySelectorAll("[data-tab]")) {
    const isActive = tabButton.dataset.tab === name;
    tabButton.setAttribute("aria-selected", String(isActive));
    byId(`tab-${tabButton.dataset.tab}`).hidden = !isActive;
  }
  guarded(tabLoaders[name]);
}

for (const tabButton of document.querySelectorAll("[data-tab]")) {
  tabButton.addEventListener("click", () => selectTab(tabButton.dataset.tab));
}

function updatePager(name, offset, rowCount) {
  const pager = document.querySelector(`[data-pager="${name}"]`);
  pager.querySelector(".page-label").textContent = `Page ${offset / PAGE_SIZE + 1}`;
  pager.querySelector('[data-step="-1"]').disabled = offset === 0;
  pager.querySelector('[data-step="1"]').disabled = rowCount < PAGE_SIZE;
}

function pagerHandler(name, offsetKey, loader) {
  document.querySelector(`[data-pager="${name}"]`).addEventListener("click", (event) => {
    const step = Number(event.target.dataset.step);
    if (!step) return;
    state[offsetKey] = Math.max(0, state[offsetKey] + step * PAGE_SIZE);
    guarded(loader);
  });
}

function emptyRow(columnCount, text) {
  const tableRow = document.createElement("tr");
  const tableCell = cell(text);
  tableCell.colSpan = columnCount;
  tableCell.className = "empty";
  tableRow.append(tableCell);
  return tableRow;
}

function reviewButtons(onDecision) {
  const box = element("div", null, "actions");
  for (const [decision, label] of [["verified", "Verify"], ["rejected", "Reject"]]) {
    const button = element("button", label, decision === "verified" ? "verify" : "reject");
    button.type = "button";
    button.addEventListener("click", () => guarded(() => onDecision(decision)));
    box.append(button);
  }
  return box;
}

// ---- warehouses ----

async function loadWarehouses() {
  const filters = byId("warehouse-filters").elements;
  const query = new URLSearchParams({ limit: PAGE_SIZE, offset: state.warehouseOffset });
  if (filters.status.value) query.set("status", filters.status.value);
  if (filters.city.value.trim()) query.set("city", filters.city.value.trim());
  const warehouses = await api("GET", `/warehouses?${query}`);
  const body = byId("warehouse-table").tBodies[0];
  body.replaceChildren(
    ...(warehouses.length ? warehouses.map(warehouseRow) : [emptyRow(6, "No warehouses found.")])
  );
  updatePager("warehouses", state.warehouseOffset, warehouses.length);
}

function warehouseRow(warehouse) {
  const tableRow = document.createElement("tr");
  tableRow.dataset.warehouseId = warehouse.warehouse_id;
  if (warehouse.warehouse_id === state.selectedWarehouseId) tableRow.classList.add("selected");
  tableRow.append(
    cell(warehouse.name || "(unnamed)"),
    cell(warehouse.city),
    cell(statusBadge(warehouse.status)),
    cell(warehouse.confidence ?? ""),
    cell(`OSM ${warehouse.osm_type} ${warehouse.osm_id}`),
    cell(formatDate(warehouse.created_at))
  );
  tableRow.addEventListener("click", () => guarded(() => showWarehouse(warehouse.warehouse_id)));
  return tableRow;
}

async function showWarehouse(warehouseId) {
  state.selectedWarehouseId = warehouseId;
  const warehouse = await api("GET", `/warehouses/${encodeURIComponent(warehouseId)}`);
  const panel = byId("warehouse-detail");
  const details = element("dl", null, "detail-list");
  for (const [label, value] of [
    ["City", warehouse.city],
    ["Address", warehouse.address],
    ["Status", warehouse.status],
    ["Confidence", warehouse.confidence],
    ["Area (sq ft)", warehouse.area_sqft],
    ["Verified by", warehouse.verified_by],
    ["Verified at", formatDate(warehouse.verified_at)],
    ["Notes", warehouse.notes],
  ]) {
    details.append(element("dt", label), element("dd", value ?? ""));
  }
  const contactList = element("div");
  if (!warehouse.contacts.length) contactList.append(element("p", "No contacts yet.", "empty"));
  for (const contact of warehouse.contacts) {
    const card = element("div", null, "contact-card");
    card.append(
      element("strong", contact.name || contact.company || "(no name)"),
      element("div", [contact.role, contact.phone, contact.email].filter(Boolean).join(" · ")),
      safeLink(contact.source_url, "Source"),
      element("div", null),
      statusBadge(contact.status)
    );
    contactList.append(card);
  }
  panel.replaceChildren(
    element("h2", warehouse.name || "(unnamed)"),
    openStreetMapLink(warehouse),
    details,
    reviewButtons(async (decision) => {
      await api("POST", `/warehouses/${encodeURIComponent(warehouseId)}/review`, { status: decision });
      showMessage(`Warehouse marked ${decision}.`, true);
      await loadWarehouses();
      await showWarehouse(warehouseId);
    }),
    element("h3", "Contacts"),
    contactList
  );
  panel.hidden = false;
  for (const tableRow of byId("warehouse-table").tBodies[0].rows) {
    tableRow.classList.toggle("selected", tableRow.dataset.warehouseId === warehouseId);
  }
}

byId("warehouse-filters").addEventListener("submit", (event) => {
  event.preventDefault();
  state.warehouseOffset = 0;
  guarded(loadWarehouses);
});
pagerHandler("warehouses", "warehouseOffset", loadWarehouses);

// ---- contacts ----

async function loadContactFilter() {
  const select = byId("contact-filters").elements.warehouse_id;
  const chosen = select.value;
  const warehouses = await api("GET", "/warehouses?limit=100");
  const options = [element("option", "All warehouses")];
  options[0].value = "";
  for (const warehouse of warehouses) {
    const option = element("option", `${warehouse.name || "(unnamed)"} · ${warehouse.city || ""}`);
    option.value = warehouse.warehouse_id;
    options.push(option);
  }
  select.replaceChildren(...options);
  select.value = chosen;
}

async function loadContacts() {
  const query = new URLSearchParams({ limit: PAGE_SIZE, offset: state.contactOffset });
  const warehouseId = byId("contact-filters").elements.warehouse_id.value;
  if (warehouseId) query.set("warehouse_id", warehouseId);
  const contacts = await api("GET", `/contacts?${query}`);
  byId("contact-table").tBodies[0].replaceChildren(
    ...(contacts.length ? contacts.map(contactRow) : [emptyRow(8, "No contacts found.")])
  );
  updatePager("contacts", state.contactOffset, contacts.length);
}

function contactRow(contact) {
  const tableRow = document.createElement("tr");
  tableRow.dataset.contactId = contact.contact_id;
  tableRow.append(
    cell(contact.name),
    cell(contact.company),
    cell(contact.role),
    cell(contact.phone),
    cell(contact.email),
    cell(safeLink(contact.source_url, contact.source_url)),
    cell(statusBadge(contact.status)),
    cell(
      reviewButtons(async (decision) => {
        await api("POST", `/contacts/${encodeURIComponent(contact.contact_id)}/review`, { status: decision });
        showMessage(`Contact marked ${decision}.`, true);
        await loadContacts();
      })
    )
  );
  return tableRow;
}

byId("contact-filters").addEventListener("submit", (event) => {
  event.preventDefault();
  state.contactOffset = 0;
  guarded(loadContacts);
});
pagerHandler("contacts", "contactOffset", loadContacts);

// ---- search runs ----

async function loadSearches() {
  const searchRuns = await api("GET", `/search-runs?limit=${PAGE_SIZE}`);
  byId("search-table").tBodies[0].replaceChildren(
    ...(searchRuns.length
      ? searchRuns.map((searchRun) => {
          const tableRow = document.createElement("tr");
          tableRow.append(
            cell(searchRun.query),
            cell(searchRun.area),
            cell(statusBadge(searchRun.status)),
            cell(searchRun.result_count ?? ""),
            cell(formatDate(searchRun.created_at))
          );
          return tableRow;
        })
      : [emptyRow(5, "No searches yet.")])
  );
}

byId("search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  guarded(async () => {
    const area = form.elements.area.value.trim();
    await api("POST", "/search-runs", { query: form.elements.query.value, area: area || null });
    form.reset();
    showMessage("Search queued.", true);
    await loadSearches();
  });
});
byId("refresh-searches").addEventListener("click", () => guarded(loadSearches));

// ---- start: resume an existing session, or ask for a login ----

guarded(async () => showApp(await api("GET", "/session")));
