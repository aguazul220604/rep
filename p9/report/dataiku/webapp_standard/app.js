/* Sección "Gestión de reportes" de la Standard webapp de Reporte de Incidentes. */

const state = {
  role: "viewer",
  secciones: [],
  busy: false,
  view: "carga",
  viewRid: null,
};

const POLL_MS = 2000;
const POLL_MAX_ATTEMPTS = 450;
const GRID_COLUMNS = 12;
const GRID_ROW_HEIGHT = 64;

const dashState = {
  rid: null,
  dashboard: null,
  columns: [],
  filterOptions: {},
  selectedColumns: null,
  filters: { values: {}, dates: {}, search: "" },
  table: { page: 1, page_size: 25, sort: null, dir: "asc", total: 0, pages: 1 },
  dirty: false,
  renderToken: 0,
};

const enviosState = {
  correos: null,
  secciones: [],
  scenarios: [],
  artefactos: {},
  estado: {},
  dirty: false,
  loading: false,
};

/* --------------------------------------------------------------- Utilidades */
function backendUrl(path) {
  if (typeof getWebAppBackendUrl === "function") {
    return getWebAppBackendUrl(path);
  }
  if (window.dataiku && typeof window.dataiku.getWebAppBackendUrl === "function") {
    return window.dataiku.getWebAppBackendUrl(path);
  }
  return path;
}

let plotlyPromise = null;

function ensurePlotly() {
  if (window.Plotly) return Promise.resolve();
  if (!plotlyPromise) {
    plotlyPromise = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = backendUrl("/vendor/plotly.js");
      script.onload = () => resolve();
      script.onerror = () => {
        plotlyPromise = null;
        reject(new Error("No se pudo cargar Plotly."));
      };
      document.head.appendChild(script);
    });
  }
  return plotlyPromise;
}

async function api(url, options = {}) {
  const response = await fetch(backendUrl(url), { credentials: "same-origin", ...options });
  let data = null;
  try {
    data = await response.json();
  } catch (err) {
    data = null;
  }
  if (!response.ok) {
    const message = (data && data.error) || `Error HTTP ${response.status}`;
    const error = new Error(message);
    error.status = response.status;
    error.data = data;
    throw error;
  }
  return data || {};
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function setDate() {
  const target = document.getElementById("header-date");
  const now = new Date();
  const text = now.toLocaleDateString("es-MX", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });
  target.textContent = text;
}

function isEditor() {
  return state.role === "editor";
}

/* -------------------------------------------------------------------- Modal */
function showModal({ title, body, actions = [], html = false }) {
  const overlay = document.getElementById("modal-overlay");
  const titleNode = document.getElementById("modal-title");
  const bodyNode = document.getElementById("modal-body");
  const actionsNode = document.getElementById("modal-actions");

  titleNode.textContent = title || "";
  if (html) {
    bodyNode.innerHTML = body || "";
  } else {
    bodyNode.textContent = body || "";
  }
  actionsNode.innerHTML = "";

  actions.forEach((action) => {
    const button = el("button", `btn ${action.className || ""}`.trim(), action.label);
    button.type = "button";
    button.addEventListener("click", () => action.onClick && action.onClick());
    actionsNode.appendChild(button);
  });

  overlay.hidden = false;
}

function closeModal() {
  document.getElementById("modal-overlay").hidden = true;
}

function showProcessModal(rid) {
  showModal({
    title: "Procesamiento en curso",
    html: true,
    body: `<div class="process-line"><span class="spinner"></span><strong>${escapeAttr(sectionLabel(rid))}</strong></div>`,
    actions: [],
  });
}

function updateProcessModal(text) {
  const body = document.getElementById("modal-body");
  body.innerHTML = `<div class="process-line"><span class="spinner"></span><span>${text}</span></div>`;
}

function showUploadModal(section, file) {
  const nombre = (section && (section.nombre || section.seccion_id)) || "";
  showModal({
    title: "Carga de archivo en curso",
    html: true,
    body:
      `<div class="process-line"><span class="spinner"></span>` +
      `<span>Se está cargando <strong>${escapeAttr(file.name)}</strong>` +
      (nombre ? ` en <strong>${escapeAttr(nombre)}</strong>` : "") +
      `…</span></div>`,
    actions: [],
  });
}

function showError(message) {
  showModal({
    title: "No se pudo completar la acción",
    body: message,
    actions: [{ label: "Cerrar", className: "btn--danger", onClick: closeModal }],
  });
}

/* ----------------------------------------------------------------- Sección */
async function loadSections() {
  const data = await api("/api/sections");
  state.role = data.role || state.role;
  state.secciones = data.secciones || [];
  renderNavReports();
  renderGrid();
  updateFooterButton();
  const footerRole = document.getElementById("footer-role");
  footerRole.textContent = isEditor() ? "Modo editor" : "Modo lectura";
  const enviosNav = document.querySelector('[data-nav="envios"]');
  if (enviosNav) enviosNav.hidden = !isEditor();
  if (state.view === "pre-dashboard") renderPreDashboard();
}

function sectionById(rid) {
  return state.secciones.find((section) => section.seccion_id === rid);
}

function sectionLabel(rid) {
  const section = sectionById(rid);
  return (section && section.nombre) || rid;
}

function applyEstado(rid, estado) {
  const section = sectionById(rid);
  if (!section) return;
  if (estado.status) section.estado = estado.status;
  if ("file_name" in estado) section.file_name = estado.file_name;
  if ("message" in estado) section.message = estado.message;
  if ("dataset_terminal" in estado) section.dataset_terminal = estado.dataset_terminal;
  if ("resolution" in estado) section.resolution = estado.resolution;
  if ("rows" in estado) section.rows = estado.rows;
  renderGrid();
  updateFooterButton();
}

/* ------------------------------------------------------------------- Render */
function renderNavReports() {
  const container = document.getElementById("nav-reports");
  container.innerHTML = "";
  state.secciones
    .filter((section) => section.activo !== false)
    .forEach((section) => {
      const button = el("button", "nav-item", section.nombre || section.seccion_id);
      button.type = "button";
      button.dataset.nav = section.seccion_id;
      button.title = section.nombre || section.seccion_id;
      button.addEventListener("click", () => {
        if (section.estado === "listo") {
          openDashboard(section.seccion_id);
          return;
        }
        openPreDashboard(section.seccion_id);
      });
      container.appendChild(button);
    });
}

function dropzoneLabel(section) {
  switch (section.estado) {
    case "listo":
      return "Archivo procesado";
    case "procesando":
      return "Procesando…";
    default:
      return "Cargar archivo";
  }
}

function statusText(section) {
  switch (section.estado) {
    case "sin_archivo":
      return "Sin archivo cargado.";
    case "cargado":
      return section.file_name || "Archivo listo para ejecutar";
    case "procesando":
      return section.file_name ? `Procesando ${section.file_name}` : "Procesando…";
    case "listo":
      return section.file_name || "Archivo procesado";
    case "error":
      return section.message || "Ocurrió un error en el procesamiento";
    default:
      return "Sin archivo cargado.";
  }
}

function actionFor(section) {
  const editor = isEditor();
  if (section.activo === false) {
    return { label: "Inactivo", disabled: true, danger: false };
  }
  switch (section.estado) {
    case "sin_archivo":
      return { label: "Ejecutar proceso", disabled: true, danger: false };
    case "cargado":
      return { label: "Ejecutar proceso", disabled: !editor, danger: false };
    case "procesando":
      return { label: "Procesando…", disabled: true, danger: false };
    case "listo":
      return { label: "Gestionar Dashboard", disabled: !editor, danger: true };
    case "error":
      return { label: "Reintentar", disabled: !editor, danger: false };
    default:
      return { label: "Ejecutar proceso", disabled: true, danger: false };
  }
}

function buildDropzone(section, { large = false } = {}) {
  const dropzone = el("div", large ? "dropzone dropzone--lg" : "dropzone");
  dropzone.appendChild(el("span", null, dropzoneLabel(section)));
  const canUpload =
    isEditor() &&
    section.activo !== false &&
    section.estado !== "procesando";
  if (!canUpload) {
    dropzone.classList.add("is-static");
    return dropzone;
  }

  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".csv,.xlsx";
  input.hidden = true;
  input.addEventListener("change", () => {
    if (input.files && input.files[0]) {
      uploadFile(section.seccion_id, input.files[0]);
    }
    input.value = "";
  });
  dropzone.appendChild(input);
  dropzone.addEventListener("click", () => input.click());
  dropzone.addEventListener("dragover", (event) => {
    event.preventDefault();
    dropzone.classList.add("is-over");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("is-over"));
  dropzone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropzone.classList.remove("is-over");
    if (event.dataTransfer.files && event.dataTransfer.files[0]) {
      uploadFile(section.seccion_id, event.dataTransfer.files[0]);
    }
  });
  return dropzone;
}

function buildSectionAction(section) {
  const action = actionFor(section);
  const button = el(
    "button",
    `btn ${action.danger ? "btn--danger" : ""}`.trim(),
    action.label
  );
  button.type = "button";
  button.disabled = action.disabled || state.busy;
  button.addEventListener("click", () => onCardAction(section));
  return button;
}

function renderGrid() {
  const grid = document.getElementById("report-grid");
  grid.innerHTML = "";

  state.secciones.forEach((section) => {
    const card = el("article", "report-card");
    card.dataset.rid = section.seccion_id;

    const namePill = el("div", "name-pill", section.nombre || section.seccion_id);
    card.appendChild(namePill);

    if (isEditor()) {
      const edit = el("button", "edit-name", "Editar nombre");
      edit.type = "button";
      edit.addEventListener("click", () => renameSection(section));
      card.appendChild(edit);
    }

    card.appendChild(buildDropzone(section));

    const status = el("p", "card-status", statusText(section));
    if (section.estado === "error") status.classList.add("is-error");
    card.appendChild(status);

    if (isEditor() && section.dataset_terminal) {
      card.appendChild(
        el("p", "card-terminal", `Dataset final: ${section.dataset_terminal}`)
      );
    }

    if (isEditor()) {
      const actions = el("div", "card-actions");
      actions.appendChild(buildSectionAction(section));
      card.appendChild(actions);
    }

    grid.appendChild(card);
  });
}

function openPreDashboard(rid) {
  const section = sectionById(rid);
  if (!section) return;
  if (section.estado === "listo") {
    openDashboard(rid);
    return;
  }
  state.viewRid = rid;
  showView("pre-dashboard");
  renderPreDashboard();
}

function renderPreDashboard() {
  const section = state.viewRid ? sectionById(state.viewRid) : null;
  if (!section) {
    showView("carga");
    return;
  }
  if (section.estado === "listo") {
    openDashboard(section.seccion_id);
    return;
  }

  document.getElementById("pre-dash-title").textContent =
    section.nombre || section.seccion_id;
  const body = document.getElementById("pre-dash-body");
  body.innerHTML = "";
  body.appendChild(buildDropzone(section, { large: true }));

  const status = el("p", "pre-dash-status", statusText(section));
  if (section.estado === "error") status.classList.add("is-error");
  body.appendChild(status);

  if (isEditor()) {
    const actions = el("div", "pre-dash-actions");
    actions.appendChild(buildSectionAction(section));
    body.appendChild(actions);
  }
}

/* --------------------------------------------------------------- Operaciones */
function onCardAction(section) {
  if (section.estado === "listo") {
    openDashboard(section.seccion_id);
    return;
  }
  runExecute(section.seccion_id);
}

async function uploadFile(rid, file) {
  const section = sectionById(rid);
  if (!section) return;
  state.busy = true;
  renderGrid();
  showUploadModal(section, file);
  try {
    const form = new FormData();
    form.append("file", file);
    await api(`/api/upload/${rid}`, { method: "POST", body: form });
    closeModal();
    await loadSections();
  } catch (error) {
    closeModal();
    showError(error.message);
  } finally {
    state.busy = false;
    renderGrid();
    if (state.view === "pre-dashboard") renderPreDashboard();
  }
}

function promptTerminalChoice(rid, candidates) {
  return new Promise((resolve) => {
    const options = (candidates || [])
      .map(
        (name) =>
          `<option value="${escapeAttr(name)}">${escapeAttr(name)}</option>`
      )
      .join("");
    showModal({
      title: "Selección de dataset final",
      html: true,
      body: `<p>Se detectaron varios datasets finales para <strong>${escapeAttr(
        rid
      )}</strong>.</p><select id="terminal-select">${options}</select>`,
      actions: [
        {
          label: "Cancelar",
          className: "btn--ghost",
          onClick: () => {
            closeModal();
            resolve(null);
          },
        },
        {
          label: "Usar el seleccionado",
          className: "btn--danger",
          onClick: () => {
            const select = document.getElementById("terminal-select");
            const value = select ? select.value : null;
            closeModal();
            resolve(value);
          },
        },
      ],
    });
  });
}

async function executeOne(rid) {
  showProcessModal(rid);
  try {
    await api(`/api/execute/${rid}`, { method: "POST" });
  } catch (error) {
    const candidates =
      error.status === 409 && error.data ? error.data.candidates : null;
    if (!candidates || candidates.length === 0) {
      throw error;
    }
    closeModal();
    const chosen = await promptTerminalChoice(rid, candidates);
    if (!chosen) throw new Error("Ejecución cancelada.");
    await api(`/api/terminal/${rid}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dataset_terminal: chosen }),
    });
    showProcessModal(rid);
    await api(`/api/execute/${rid}`, { method: "POST" });
  }
  const final = await pollUntilDone(rid);
  closeModal();
  await loadSections();
  return final;
}

async function runExecute(rid) {
  if (state.busy) return;
  state.busy = true;
  try {
    const final = await executeOne(rid);
    if (final && final.status === "error") {
      showError(final.message || `El proceso de ${rid} falló.`);
    }
  } catch (error) {
    closeModal();
    showError(error.message);
  } finally {
    state.busy = false;
    renderGrid();
    updateFooterButton();
    if (state.view === "pre-dashboard") renderPreDashboard();
  }
}

async function pollUntilDone(rid) {
  for (let attempt = 0; attempt < POLL_MAX_ATTEMPTS; attempt += 1) {
    await sleep(POLL_MS);
    const estado = await api(`/api/status/${rid}`);
    updateProcessModal(`${escapeAttr(sectionLabel(rid))}: ${labelEstado(estado.status)}`);
    if (estado.status === "listo" || estado.status === "error") {
      applyEstado(rid, estado);
      return estado;
    }
  }
  throw new Error(`El proceso de ${rid} superó el tiempo máximo de espera.`);
}

function labelEstado(status) {
  switch (status) {
    case "procesando":
      return "procesando…";
    case "listo":
      return "completado";
    case "error":
      return "error";
    default:
      return status || "en espera";
  }
}

function eligibleForExecution() {
  return state.secciones.filter(
    (section) =>
      section.activo !== false &&
      (section.estado === "cargado" || section.estado === "error")
  );
}

function updateFooterButton() {
  const button = document.getElementById("btn-execute-all");
  const eligibles = eligibleForExecution();
  const completadas = state.secciones.some(
    (section) =>
      section.activo !== false &&
      (section.estado === "listo" || section.estado === "error")
  );

  button.classList.remove("btn--danger");
  if (eligibles.length > 0) {
    button.textContent = "Ejecutar todos los procesos";
    button.disabled = !isEditor() || state.busy;
    button.dataset.mode = "execute";
  } else if (completadas) {
    button.textContent = "Reiniciar procesos";
    button.classList.add("btn--danger");
    button.disabled = !isEditor() || state.busy;
    button.dataset.mode = "reset";
  } else {
    button.textContent = "Ejecutar todos los procesos";
    button.disabled = true;
    button.dataset.mode = "execute";
  }
}

async function onExecuteAll() {
  const button = document.getElementById("btn-execute-all");
  if (button.dataset.mode === "reset") {
    return resetAll();
  }
  if (state.busy) return;

  let plan = [];
  try {
    const data = await api("/api/execute-all", { method: "POST" });
    plan = data.secciones || [];
  } catch (error) {
    showError(error.message);
    return;
  }

  if (plan.length === 0) {
    showModal({
      title: "Nada por ejecutar",
      body: "No hay secciones con archivo cargado y receta disponible.",
      actions: [{ label: "Cerrar", className: "btn--danger", onClick: closeModal }],
    });
    return;
  }

  state.busy = true;
  updateFooterButton();
  try {
    for (const rid of plan) {
      const final = await executeOne(rid);
      if (final && final.status === "error") {
        showError(final.message || `El proceso de ${rid} falló.`);
      }
      await sleep(800);
    }
  } catch (error) {
    closeModal();
    showError(error.message);
  } finally {
    state.busy = false;
    await loadSections();
  }
}

async function resetAll() {
  if (state.busy) return;
  state.busy = true;
  updateFooterButton();
  try {
    await api("/api/reset-all", { method: "POST" });
    await loadSections();
  } catch (error) {
    showError(error.message);
  } finally {
    state.busy = false;
    await loadSections();
  }
}

function renameSection(section) {
  showModal({
    title: "Editar nombre",
    html: true,
    body: `<input type="text" id="rename-input" value="${escapeAttr(section.nombre || section.seccion_id)}">`,
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Guardar",
        className: "btn--danger",
        onClick: () => submitRename(section.seccion_id),
      },
    ],
  });
  const input = document.getElementById("rename-input");
  if (input) {
    input.focus();
    input.select();
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") submitRename(section.seccion_id);
    });
  }
}

async function submitRename(rid) {
  const input = document.getElementById("rename-input");
  if (!input) return;
  const nombre = input.value.trim();
  if (!nombre) return;
  try {
    await api("/api/sections", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ seccion_id: rid, nombre }),
    });
    closeModal();
    await loadSections();
  } catch (error) {
    showError(error.message);
  }
}

function escapeAttr(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function showView(name) {
  const carga = document.getElementById("view-carga");
  const preDashView = document.getElementById("view-pre-dashboard");
  const dashboardView = document.getElementById("view-dashboard");
  const deckView = document.getElementById("view-presentacion");
  const enviosView = document.getElementById("view-envios");
  carga.hidden = name !== "carga";
  if (preDashView) preDashView.hidden = name !== "pre-dashboard";
  dashboardView.hidden = name !== "dashboard";
  if (deckView) deckView.hidden = name !== "presentacion";
  if (enviosView) enviosView.hidden = name !== "envios";
  document.querySelectorAll(".sidebar-nav .nav-item").forEach((button) => {
    const nav = button.dataset.nav;
    let active = false;
    if (name === "carga") active = nav === "carga";
    else if (name === "pre-dashboard") active = nav === state.viewRid;
    else if (name === "dashboard") active = nav === dashState.rid;
    else if (name === "presentacion") active = nav === "diapositivas";
    else if (name === "envios") active = nav === "envios";
    button.classList.toggle("nav-item--active", active);
  });
  state.view = name;
}

function currentFilters() {
  return {
    values: dashState.filters.values,
    dates: dashState.filters.dates,
  };
}

function dashboardWidgets() {
  if (!dashState.dashboard || !Array.isArray(dashState.dashboard.pages)) {
    return [];
  }
  const page = dashState.dashboard.pages[0];
  if (!page || !Array.isArray(page.widgets)) return [];
  return page.widgets;
}

function widgetById(id) {
  return dashboardWidgets().find((widget) => widget.id === id);
}

function applyGridStyle(node, grid) {
  node.style.gridColumn = `${grid.x + 1} / span ${grid.w}`;
  node.style.gridRow = `${grid.y + 1} / span ${grid.h}`;
}

async function openDashboard(rid) {
  const section = sectionById(rid);
  dashState.rid = rid;
  dashState.dashboard = null;
  dashState.columns = [];
  dashState.selectedColumns = null;
  dashState.filterOptions = {};
  dashState.filters = { values: {}, dates: {}, search: "" };
  dashState.table = {
    page: 1,
    page_size: 25,
    sort: null,
    dir: "asc",
    total: 0,
    pages: 1,
  };
  dashState.dirty = false;
  document.getElementById("dash-report-id").textContent = section
    ? section.nombre || rid
    : rid;
  document.getElementById("btn-save-dashboard").hidden = !isEditor();
  document.getElementById("btn-add-chart").hidden = !isEditor();
  document.getElementById("table-search").value = "";
  document.getElementById("table-page-size").value = "25";
  showView("dashboard");
  try {
    const data = await api(`/api/dashboard/${rid}`);
    dashState.dashboard = data.dashboard;
    await loadTable(1);
    renderDashboard();
  } catch (error) {
    showError(error.message);
    showView("carga");
  }
}

async function loadTable(page) {
  if (!dashState.rid) return null;
  const params = new URLSearchParams();
  params.set("page", String(page || dashState.table.page || 1));
  params.set("page_size", String(dashState.table.page_size));
  if (dashState.table.sort) {
    params.set("sort", dashState.table.sort);
    params.set("dir", dashState.table.dir);
  }
  if (dashState.filters.search) {
    params.set("search", dashState.filters.search);
  }
  if (dashState.selectedColumns && dashState.selectedColumns.length) {
    params.set("columns", dashState.selectedColumns.join(","));
  }
  params.set("filters", JSON.stringify(currentFilters()));
  const data = await api(`/api/table/${dashState.rid}?${params.toString()}`);
  dashState.columns = data.columns || [];
  dashState.filterOptions = data.filter_options || {};
  if (dashState.selectedColumns && dashState.selectedColumns.length) {
    const available = new Set(dashState.columns.map((column) => column.name));
    const valid = dashState.selectedColumns.filter((name) => available.has(name));
    dashState.selectedColumns = valid.length
      ? valid
      : (data.selected || []).slice();
  } else {
    dashState.selectedColumns = (data.selected || []).slice();
  }
  dashState.table.page = data.page || 1;
  dashState.table.pages = data.pages || 1;
  dashState.table.total = data.total || 0;
  renderTable(data);
  renderFilters();
  renderColumnList();
  return data;
}

function formatCell(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Sí" : "No";
  if (typeof value === "number") {
    return value.toLocaleString("es-MX", { maximumFractionDigits: 2 });
  }
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}T/.test(value)) {
    return value.slice(0, 19).replace("T", " ");
  }
  return String(value);
}

function renderTable(data) {
  const table = document.getElementById("data-table");
  table.innerHTML = "";
  const columns =
    dashState.selectedColumns && dashState.selectedColumns.length
      ? dashState.selectedColumns
      : data.selected || [];

  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  columns.forEach((name) => {
    const th = document.createElement("th");
    th.textContent = name;
    if (dashState.table.sort === name) {
      th.classList.add("is-sorted");
      th.textContent = `${name} ${dashState.table.dir === "desc" ? "▼" : "▲"}`;
    }
    th.addEventListener("click", () => {
      if (dashState.table.sort === name) {
        dashState.table.dir = dashState.table.dir === "asc" ? "desc" : "asc";
      } else {
        dashState.table.sort = name;
        dashState.table.dir = "asc";
      }
      loadTable(1).catch((error) => showError(error.message));
    });
    headRow.appendChild(th);
  });
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  if (!data.rows || data.rows.length === 0) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = Math.max(1, columns.length);
    cell.className = "table-empty";
    cell.textContent = "Sin resultados para los filtros actuales.";
    row.appendChild(cell);
    tbody.appendChild(row);
  } else {
    data.rows.forEach((record) => {
      const row = document.createElement("tr");
      columns.forEach((name) => {
        const cell = document.createElement("td");
        cell.textContent = formatCell(record[name]);
        cell.title = cell.textContent;
        row.appendChild(cell);
      });
      tbody.appendChild(row);
    });
  }
  table.appendChild(tbody);

  document.getElementById("table-info").textContent = `${data.total.toLocaleString(
    "es-MX"
  )} registros`;
  document.getElementById("table-page-label").textContent = `Página ${
    data.page
  } de ${data.pages}`;
  document.getElementById("table-prev").disabled = data.page <= 1;
  document.getElementById("table-next").disabled = data.page >= data.pages;
}

function renderFilters() {
  const container = document.getElementById("dash-filters");
  container.innerHTML = "";
  const filters = (dashState.dashboard && dashState.dashboard.global_filters) || [];
  if (filters.length === 0) {
    container.appendChild(el("span", "dash-hint", "Sin filtros configurados."));
    return;
  }

  filters.forEach((filter) => {
    const field = filter.field;
    if (!field) return;
    const wrapper = el("div", "filter");
    wrapper.appendChild(el("label", "filter-label", field));
    const meta = dashState.columns.find((column) => column.name === field);
    if (filter.tipo === "date_range" || (meta && meta.kind === "date")) {
      const values = dashState.filters.dates[field] || {};
      const from = document.createElement("input");
      from.type = "date";
      from.value = values.from || "";
      from.addEventListener("change", () => {
        dashState.filters.dates[field] = {
          from: from.value,
          to: (dashState.filters.dates[field] || {}).to || "",
        };
        refreshDashboardData();
      });
      const to = document.createElement("input");
      to.type = "date";
      to.value = values.to || "";
      to.addEventListener("change", () => {
        dashState.filters.dates[field] = {
          from: (dashState.filters.dates[field] || {}).from || "",
          to: to.value,
        };
        refreshDashboardData();
      });
      const row = el("div", "filter-dates");
      row.appendChild(from);
      row.appendChild(to);
      wrapper.appendChild(row);
    } else {
      const options = dashState.filterOptions[field] || [];
      const select = document.createElement("select");
      select.multiple = true;
      select.size = Math.min(4, Math.max(2, options.length || 2));
      const selected = dashState.filters.values[field] || [];
      options.forEach((value) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = value;
        option.selected = selected.includes(value);
        select.appendChild(option);
      });
      select.addEventListener("change", () => {
        const values = Array.from(select.selectedOptions).map(
          (option) => option.value
        );
        if (values.length) {
          dashState.filters.values[field] = values;
        } else {
          delete dashState.filters.values[field];
        }
        refreshDashboardData();
      });
      wrapper.appendChild(select);
    }
    container.appendChild(wrapper);
  });

  const clear = el("button", "btn btn--ghost btn--sm", "Limpiar filtros");
  clear.type = "button";
  clear.addEventListener("click", () => {
    dashState.filters = { values: {}, dates: {}, search: "" };
    document.getElementById("table-search").value = "";
    refreshDashboardData();
  });
  container.appendChild(clear);
}

function renderColumnList() {
  const container = document.getElementById("column-list");
  container.innerHTML = "";
  if (!dashState.columns.length) {
    container.appendChild(el("p", "dash-hint", "Sin columnas disponibles."));
    return;
  }
  const selected = new Set(dashState.selectedColumns || []);
  dashState.columns.forEach((column) => {
    const label = el("label", "column-item");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = selected.has(column.name);
    input.addEventListener("change", () => {
      const next = new Set(dashState.selectedColumns || []);
      if (input.checked) next.add(column.name);
      else next.delete(column.name);
      dashState.selectedColumns = Array.from(next);
      loadTable(1).catch((error) => showError(error.message));
    });
    label.appendChild(input);
    label.appendChild(el("span", null, column.name));
    container.appendChild(label);
  });
}

function renderDashboard() {
  if (!dashState.dashboard) return;
  document.getElementById("dash-report-id").textContent =
    (sectionById(dashState.rid) || {}).nombre || dashState.rid;
  document.getElementById("btn-save-dashboard").hidden = !isEditor();
  document.getElementById("btn-add-chart").hidden = !isEditor();
  renderFilters();
  renderColumnList();
  renderWidgets();
}

function widgetTitle(widget) {
  const spec = widget.spec || {};
  if (widget.tipo === "kpi") return spec.label || spec.titulo || "KPI";
  if (widget.tipo === "chart") {
    return (
      spec.titulo ||
      spec.title ||
      `${spec.tipo || spec.chart || "Gráfica"} · ${spec.x || ""}`.trim()
    );
  }
  if (widget.tipo === "table") return "Tabla";
  return "Texto";
}

function renderWidgets() {
  const container = document.getElementById("widget-grid");
  container.innerHTML = "";
  const widgets = dashboardWidgets();
  const token = ++dashState.renderToken;
  if (!widgets.length) {
    container.appendChild(
      el("p", "widget-empty", "Aún no se han añadido widgets. Pueden incorporarse mediante “Añadir gráfico”.")
    );
    return;
  }

  widgets.forEach((widget) => {
    const node = el("article", "widget");
    node.dataset.widgetId = widget.id;
    applyGridStyle(node, widget.grid);

    const head = el("div", "widget-head");
    head.appendChild(el("span", "widget-title", widgetTitle(widget)));
    if (isEditor()) {
      const actions = el("div", "widget-actions");
      const settings = el("button", "icon-btn", "⚙");
      settings.type = "button";
      settings.title = "Ajustes";
      settings.addEventListener("click", () => openWidgetSettings(widget.id));
      const remove = el("button", "icon-btn icon-btn--danger", "✕");
      remove.type = "button";
      remove.title = "Eliminar";
      remove.addEventListener("click", () => deleteWidget(widget.id));
      actions.appendChild(settings);
      actions.appendChild(remove);
      head.appendChild(actions);
    }
    node.appendChild(head);

    const body = el("div", "widget-body");
    node.appendChild(body);

    if (isEditor()) {
      ["se", "e", "s"].forEach((direction) => {
        const handle = el("span", `resize-handle resize-${direction}`);
        handle.dataset.dir = direction;
        node.appendChild(handle);
      });
      bindWidgetInteractions(node, widget);
    }

    container.appendChild(node);
    renderWidgetBody(widget, body, token);
  });
}

async function renderWidgetBody(widget, body, token) {
  if (widget.tipo === "text") {
    body.textContent = widget.texto || "";
    return;
  }
  const spec = Object.assign({}, widget.spec || {});
  if (widget.tipo === "kpi" || widget.tipo === "table") {
    spec.tipo = widget.tipo;
  }
  try {
    const payload = await api("/api/chart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        rid: dashState.rid,
        spec,
        filters: currentFilters(),
      }),
    });
    if (token !== dashState.renderToken) return;
    if (widget.tipo === "kpi" || payload.kind === "kpi") {
      renderKpi(body, payload);
    } else if (payload.kind === "table") {
      renderTableWidget(body, payload);
    } else {
      await renderFigure(body, payload.figure);
    }
  } catch (error) {
    if (token !== dashState.renderToken) return;
    body.innerHTML = "";
    body.appendChild(el("p", "widget-error", error.message));
  }
}

function formatNumber(value) {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return String(value);
  const options = Number.isInteger(numeric)
    ? { maximumFractionDigits: 0 }
    : { maximumFractionDigits: 2 };
  return numeric.toLocaleString("es-MX", options);
}

function renderKpi(body, payload) {
  body.innerHTML = "";
  body.appendChild(el("div", "kpi-value", formatNumber(payload.value)));
  body.appendChild(el("div", "kpi-label", payload.label || ""));
}

function renderTableWidget(body, payload) {
  body.innerHTML = "";
  const rows = payload.rows || [];
  if (!rows.length) {
    body.appendChild(el("p", "dash-hint", "Sin datos."));
    return;
  }
  const columns = Object.keys(rows[0]);
  const table = el("table", "data-table data-table--mini");
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  columns.forEach((name) => {
    const th = document.createElement("th");
    th.textContent = name;
    headRow.appendChild(th);
  });
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = document.createElement("tbody");
  rows.forEach((record) => {
    const row = document.createElement("tr");
    columns.forEach((name) => {
      const cell = document.createElement("td");
      cell.textContent = formatCell(record[name]);
      row.appendChild(cell);
    });
    tbody.appendChild(row);
  });
  table.appendChild(tbody);
  body.appendChild(table);
}

async function renderFigure(body, figure) {
  try {
    await ensurePlotly();
  } catch (error) {
    body.innerHTML = "";
    body.appendChild(el("p", "widget-error", error.message));
    return;
  }
  if (!window.Plotly) {
    body.innerHTML = "";
    body.appendChild(el("p", "widget-error", "Plotly no está disponible."));
    return;
  }
  body.innerHTML = "";
  const plot = el("div", "plot");
  body.appendChild(plot);
  const layout = Object.assign({}, figure.layout || {}, { autosize: true });
  window.Plotly.newPlot(plot, figure.data || [], layout, {
    responsive: true,
    displayModeBar: false,
  });
}

function overlaps(a, b) {
  return (
    a.grid.x < b.grid.x + b.grid.w &&
    b.grid.x < a.grid.x + a.grid.w &&
    a.grid.y < b.grid.y + b.grid.h &&
    b.grid.y < a.grid.y + a.grid.h
  );
}

function resolveMovedWidget(widgets, movedId) {
  const moved = widgets.find((widget) => widget.id === movedId);
  if (!moved) return;
  const queue = [moved];
  let guard = 0;
  while (queue.length && guard < 200) {
    guard += 1;
    const current = queue.shift();
    widgets.forEach((other) => {
      if (other.id === current.id) return;
      if (!overlaps(current, other)) return;
      if (other.grid.y >= current.grid.y) {
        other.grid.y = current.grid.y + current.grid.h;
        queue.push(other);
      } else {
        current.grid.y = other.grid.y + other.grid.h;
        queue.push(current);
      }
    });
  }
}

function bindWidgetInteractions(node, widget) {
  const head = node.querySelector(".widget-head");
  if (head) {
    head.addEventListener("pointerdown", (event) => {
      if (event.target.closest("button")) return;
      startWidgetDrag(event, node, widget, "move");
    });
  }
  node.querySelectorAll(".resize-handle").forEach((handle) => {
    handle.addEventListener("pointerdown", (event) => {
      event.stopPropagation();
      startWidgetDrag(event, node, widget, handle.dataset.dir);
    });
  });
}

function startWidgetDrag(event, node, widget, direction) {
  if (event.button !== undefined && event.button !== 0) return;
  event.preventDefault();
  const grid = document.getElementById("widget-grid");
  const rect = grid.getBoundingClientRect();
  const gap = 12;
  const columnStep = (rect.width + gap) / GRID_COLUMNS;
  const rowStep = GRID_ROW_HEIGHT + gap;
  const origin = Object.assign({}, widget.grid);
  const current = Object.assign({}, widget.grid);
  const startX = event.clientX;
  const startY = event.clientY;

  const onMove = (moveEvent) => {
    const deltaColumns = Math.round((moveEvent.clientX - startX) / columnStep);
    const deltaRows = Math.round((moveEvent.clientY - startY) / rowStep);
    if (direction === "move") {
      current.x = Math.max(
        0,
        Math.min(origin.x + deltaColumns, GRID_COLUMNS - origin.w)
      );
      current.y = Math.max(0, origin.y + deltaRows);
    } else {
      if (direction.includes("e")) {
        current.w = Math.max(
          1,
          Math.min(origin.w + deltaColumns, GRID_COLUMNS - current.x)
        );
      }
      if (direction.includes("s")) {
        current.h = Math.max(1, origin.h + deltaRows);
      }
    }
    applyGridStyle(node, current);
    node.classList.add("is-dragging");
  };

  const onUp = () => {
    document.removeEventListener("pointermove", onMove);
    document.removeEventListener("pointerup", onUp);
    node.classList.remove("is-dragging");
    widget.grid = Object.assign({}, current);
    resolveMovedWidget(dashboardWidgets(), widget.id);
    markDirty();
    renderWidgets();
  };

  document.addEventListener("pointermove", onMove);
  document.addEventListener("pointerup", onUp);
}

function nextGridPosition(widgets, width, height) {
  const w = Math.max(1, Math.min(width, GRID_COLUMNS));
  const overlapsAt = (x, y) =>
    widgets.some((widget) => {
      const grid = widget.grid || {};
      return (
        x < (grid.x || 0) + (grid.w || 1) &&
        (grid.x || 0) < x + w &&
        y < (grid.y || 0) + (grid.h || 1) &&
        (grid.y || 0) < y + height
      );
    });
  for (let y = 0; y < 80; y += 1) {
    for (let x = 0; x <= GRID_COLUMNS - w; x += 1) {
      if (!overlapsAt(x, y)) return { x, y, w, h: height };
    }
  }
  return { x: 0, y: 0, w, h: height };
}

function markDirty() {
  dashState.dirty = true;
  const button = document.getElementById("btn-save-dashboard");
  if (isEditor()) button.hidden = false;
}

async function saveDashboard() {
  if (!isEditor() || !dashState.dashboard) return;
  const payload = JSON.parse(JSON.stringify(dashState.dashboard));
  delete payload.persisted;
  try {
    const data = await api(`/api/dashboard/${dashState.rid}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    dashState.dashboard = data.dashboard;
    dashState.dirty = false;
    refreshDashboardData();
    showModal({
      title: "Cambios guardados",
      body: "Los cambios se guardaron correctamente.",
      actions: [{ label: "Cerrar", className: "btn--danger", onClick: closeModal }],
    });
  } catch (error) {
    showError(error.message);
  }
}

async function refreshDashboardData() {
  try {
    await loadTable(1);
    renderWidgets();
  } catch (error) {
    showError(error.message);
  }
}

function columnOptions() {
  return dashState.columns
    .map(
      (column) =>
        `<option value="${escapeAttr(column.name)}">${escapeAttr(
          column.name
        )} (${escapeAttr(column.kind)})</option>`
    )
    .join("");
}

function chartFormHtml() {
  const types = [
    ["bar", "Barras"],
    ["bar_stacked", "Barras apiladas"],
    ["bar_100", "Barras 100%"],
    ["bar_horizontal", "Barras horizontales"],
    ["line", "Línea"],
    ["area", "Área"],
    ["pie", "Pastel"],
    ["doughnut", "Dona"],
    ["scatter", "Dispersión"],
    ["histogram", "Histograma"],
    ["box", "Caja"],
    ["heatmap", "Mapa de calor"],
    ["kpi", "KPI"],
  ];
  const aggs = ["count", "sum", "avg", "min", "max", "median", "nunique"];
  return `<div class="chart-form">
    <label>Tipo<select id="chart-type">${types
      .map(([value, label]) => `<option value="${value}">${label}</option>`)
      .join("")}</select></label>
    <label>Título<input id="chart-title" type="text" placeholder="Título del widget"></label>
    <label>Eje X<select id="chart-x"><option value="">(ninguno)</option>${columnOptions()}</select></label>
    <label>Medida / Y<select id="chart-y"><option value="">(ninguno)</option>${columnOptions()}</select></label>
    <label>Color / serie<select id="chart-color"><option value="">(ninguno)</option>${columnOptions()}</select></label>
    <label>Agregación<select id="chart-agg">${aggs
      .map((value) => `<option value="${value}">${value}</option>`)
      .join("")}</select></label>
    <label>Top N<input id="chart-top" type="number" min="1" max="50" placeholder="Opcional"></label>
    <div id="chart-preview" class="chart-preview">Seleccionar las opciones y oprimir “Previsualizar”.</div>
  </div>`;
}

function readChartForm() {
  const value = (id) => {
    const node = document.getElementById(id);
    return node ? node.value : "";
  };
  const tipo = value("chart-type") || "bar";
  const spec = {
    tipo,
    agg: value("chart-agg") || "count",
    titulo: value("chart-title").trim(),
  };
  const x = value("chart-x");
  const y = value("chart-y");
  const color = value("chart-color");
  const top = value("chart-top");
  if (tipo === "kpi") {
    spec.field = y || null;
    spec.label = spec.titulo || null;
    delete spec.titulo;
  } else {
    spec.x = x || null;
    spec.y = y || null;
    spec.color = color || null;
    if (top) spec.top_n = Number(top);
  }
  return spec;
}

async function previewChart() {
  const preview = document.getElementById("chart-preview");
  const spec = readChartForm();
  if (!preview) return;
  preview.innerHTML = '<span class="spinner"></span>Calculando…';
  try {
    const payload = await api("/api/chart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        rid: dashState.rid,
        spec,
        filters: currentFilters(),
      }),
    });
    preview.innerHTML = "";
    if (payload.kind === "kpi") {
      preview.appendChild(el("div", "kpi-value", formatNumber(payload.value)));
      preview.appendChild(el("div", "kpi-label", payload.label || "KPI"));
    } else if (payload.kind === "table") {
      renderTableWidget(preview, payload);
    } else if (payload.kind === "figure" && window.Plotly) {
      const plot = el("div", "plot");
      preview.appendChild(plot);
      const layout = Object.assign({}, payload.figure.layout || {}, {
        autosize: true,
        height: 280,
      });
      window.Plotly.newPlot(plot, payload.figure.data || [], layout, {
        responsive: true,
        displayModeBar: false,
      });
    } else {
      preview.appendChild(el("p", "widget-error", "Vista previa no disponible."));
    }
  } catch (error) {
    preview.innerHTML = "";
    preview.appendChild(el("p", "widget-error", error.message));
  }
}

function confirmAddChart() {
  const spec = readChartForm();
  if (spec.tipo !== "kpi" && !spec.x) {
    const preview = document.getElementById("chart-preview");
    if (preview) {
      preview.innerHTML = "";
      preview.appendChild(el("p", "widget-error", "Seleccionar el eje X."));
    }
    return;
  }
  const widgets = dashboardWidgets();
  const isKpi = spec.tipo === "kpi";
  const width = isKpi ? 3 : 6;
  const height = isKpi ? 2 : 4;
  const widget = {
    id: `w${Date.now().toString(36)}`,
    tipo: isKpi ? "kpi" : "chart",
    grid: nextGridPosition(widgets, width, height),
    spec,
  };
  widgets.push(widget);
  closeModal();
  markDirty();
  renderWidgets();
}

function openAddChart() {
  if (!isEditor() || !dashState.dashboard) return;
  if (!dashState.columns.length) {
    showError("Primero se debe ejecutar el reporte para obtener las columnas.");
    return;
  }
  showModal({
    title: "Añadir gráfico",
    html: true,
    body: chartFormHtml(),
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      { label: "Previsualizar", className: "btn--ghost", onClick: previewChart },
      { label: "Añadir", className: "btn--danger", onClick: confirmAddChart },
    ],
  });
}

function openWidgetSettings(id) {
  const widget = widgetById(id);
  if (!widget) return;
  const grid = widget.grid;
  showModal({
    title: "Ajustes del widget",
    html: true,
    body: `<div class="grid-form">
      <label>X<input id="grid-x" type="number" min="0" max="11" value="${grid.x}"></label>
      <label>Y<input id="grid-y" type="number" min="0" value="${grid.y}"></label>
      <label>Ancho<input id="grid-w" type="number" min="1" max="12" value="${grid.w}"></label>
      <label>Alto<input id="grid-h" type="number" min="1" max="40" value="${grid.h}"></label>
    </div>`,
    actions: [
      {
        label: "Eliminar",
        className: "btn--ghost",
        onClick: () => deleteWidget(id),
      },
      {
        label: "Duplicar",
        className: "btn--ghost",
        onClick: () => duplicateWidget(id),
      },
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Guardar",
        className: "btn--danger",
        onClick: () => saveWidgetSettings(id),
      },
    ],
  });
}

function saveWidgetSettings(id) {
  const widget = widgetById(id);
  if (!widget) return;
  const number = (nodeId, fallback) => {
    const node = document.getElementById(nodeId);
    const value = node ? Number(node.value) : fallback;
    return Number.isFinite(value) ? Math.round(value) : fallback;
  };
  const x = Math.max(0, Math.min(number("grid-x", widget.grid.x), GRID_COLUMNS - 1));
  const y = Math.max(0, number("grid-y", widget.grid.y));
  const w = Math.max(1, Math.min(number("grid-w", widget.grid.w), GRID_COLUMNS - x));
  const h = Math.max(1, number("grid-h", widget.grid.h));
  widget.grid = { x, y, w, h };
  resolveMovedWidget(dashboardWidgets(), id);
  closeModal();
  markDirty();
  renderWidgets();
}

function duplicateWidget(id) {
  const widget = widgetById(id);
  if (!widget) return;
  const copy = JSON.parse(JSON.stringify(widget));
  copy.id = `w${Date.now().toString(36)}`;
  copy.grid = nextGridPosition(dashboardWidgets(), copy.grid.w, copy.grid.h);
  dashboardWidgets().push(copy);
  closeModal();
  markDirty();
  renderWidgets();
}

function deleteWidget(id) {
  const widgets = dashboardWidgets();
  const index = widgets.findIndex((widget) => widget.id === id);
  if (index < 0) return;
  widgets.splice(index, 1);
  closeModal();
  markDirty();
  renderWidgets();
}

/* ------------------------------------------------------------ Presentación */
const EMU_PER_STAGE_PX = 9525;
const DECK_STAGE_W = 1280;
const DECK_STAGE_H = 720;
const DECK_MIN_W = 180000;
const DECK_MIN_H = 120000;

const deckState = {
  deck: null,
  estado: null,
  screens: [],
  tab: "general",
  index: 0,
  selectedId: null,
  zoom: 1,
  scale: 1,
  dirty: false,
  dashboards: {},
  history: [],
  future: [],
  presenting: false,
  savedIndex: null,
  pendingImage: null,
  paletteWidgets: [],
  paletteToken: 0,
  renderToken: 0,
};

async function openPresentation() {
  showView("presentacion");
  try {
    const data = await api("/api/deck");
    deckState.deck = data.deck;
    deckState.estado = data.estado || {};
    deckState.screens = deckScreens();
    deckState.tab = "general";
    deckState.index = 0;
    deckState.selectedId = null;
    deckState.zoom = 1;
    deckState.dirty = false;
    deckState.history = [];
    deckState.future = [];
    deckState.dashboards = {};
    renderDeck();
  } catch (error) {
    showError(error.message);
    showView("carga");
  }
}

function deckScreens() {
  const deck = deckState.deck;
  if (!deck) return [];
  const screens = [{ kind: "portada", label: "Portada" }];
  (deck.secciones || []).forEach((section, si) => {
    screens.push({
      kind: "divider",
      si,
      label: section.nombre || section.seccion_id,
    });
    (section.slides || []).forEach((slide, li) => {
      screens.push({
        kind: "slide",
        si,
        li,
        label: slide.titulo || `Diapositiva ${li + 1}`,
      });
    });
  });
  return screens;
}

function currentScreen() {
  return deckState.screens[deckState.index] || null;
}

function deckSectionId(si) {
  if (si === undefined || si === null || !deckState.deck) return null;
  const section = (deckState.deck.secciones || [])[si];
  return section ? section.seccion_id : null;
}

function deckScopeIndices() {
  const screens = deckState.screens || [];
  if (deckState.tab === "general") {
    return screens.map((_, index) => index);
  }
  return screens
    .map((screen, index) => ({ screen, index }))
    .filter(({ screen }) => deckSectionId(screen.si) === deckState.tab)
    .map(({ index }) => index);
}

function deckScope() {
  return deckScopeIndices();
}

function deckContentEditable() {
  return isEditor() && !deckState.presenting && deckState.tab !== "general";
}

function deckSetTab(tab) {
  if (!deckState.deck) return;
  deckState.tab = tab;
  deckState.selectedId = null;
  let scope = deckScope();
  if (!scope.length) {
    deckState.tab = "general";
    scope = deckScope();
  }
  if (deckState.tab !== "general") {
    const firstSlide = scope.find(
      (index) => deckState.screens[index] && deckState.screens[index].kind === "slide"
    );
    deckState.index = firstSlide !== undefined ? firstSlide : scope[0] || 0;
  } else {
    deckState.index = scope[0] || 0;
  }
  renderDeck();
}

function deckOrderEditable() {
  return isEditor() && !deckState.presenting;
}

function deckHasTransferType(event, type) {
  const types = event.dataTransfer && event.dataTransfer.types;
  if (!types) return false;
  return Array.prototype.indexOf.call(types, type) !== -1;
}

function deckMoveSection(from, to) {
  if (!deckOrderEditable()) return;
  const sections = (deckState.deck && deckState.deck.secciones) || [];
  if (
    from === to ||
    from < 0 ||
    to < 0 ||
    from >= sections.length ||
    to >= sections.length
  ) {
    return;
  }
  const moved = sections[from];
  deckPushHistory();
  sections.splice(from, 1);
  sections.splice(to, 0, moved);
  deckState.screens = deckScreens();
  const target = deckState.screens.findIndex(
    (screen) =>
      screen.kind === "divider" &&
      deckSectionId(screen.si) === moved.seccion_id
  );
  deckState.index = target >= 0 ? target : 0;
  deckState.selectedId = null;
  deckMarkDirty();
  renderDeck();
}

function deckMoveSlide(si, from, to) {
  if (!deckOrderEditable()) return;
  const section = ((deckState.deck && deckState.deck.secciones) || [])[si];
  if (!section || !Array.isArray(section.slides)) return;
  const slides = section.slides;
  if (
    from === to ||
    from < 0 ||
    to < 0 ||
    from >= slides.length ||
    to >= slides.length
  ) {
    return;
  }
  deckPushHistory();
  const [moved] = slides.splice(from, 1);
  slides.splice(to, 0, moved);
  deckState.screens = deckScreens();
  const target = deckState.screens.findIndex(
    (screen) => screen.kind === "slide" && screen.si === si && screen.li === to
  );
  if (target >= 0) deckState.index = target;
  deckState.selectedId = null;
  deckMarkDirty();
  renderDeck();
}

function deckDeleteSlide(si, li) {
  if (!deckContentEditable()) return;
  const section = ((deckState.deck && deckState.deck.secciones) || [])[si];
  if (!section || !Array.isArray(section.slides)) return;
  if (li < 0 || li >= section.slides.length) return;
  deckPushHistory();
  section.slides.splice(li, 1);
  deckState.screens = deckScreens();
  const target = deckState.screens.findIndex(
    (screen) => screen.kind === "divider" && screen.si === si
  );
  deckState.index = target >= 0 ? target : 0;
  deckState.selectedId = null;
  deckMarkDirty();
  renderDeck();
}

function deckConfirmDeleteCurrentSlide() {
  const screen = currentScreen();
  if (!screen || screen.kind !== "slide") return;
  const section = ((deckState.deck && deckState.deck.secciones) || [])[screen.si];
  const slide = section && section.slides ? section.slides[screen.li] : null;
  if (!slide) return;
  showModal({
    title: "Eliminar diapositiva",
    body: `¿Eliminar "${slide.titulo || "esta diapositiva"}"?`,
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Eliminar",
        className: "btn--danger",
        onClick: () => {
          closeModal();
          deckDeleteSlide(screen.si, screen.li);
        },
      },
    ],
  });
}

function deckWidgetElement(widget) {
  if (!widget || !widget.tipo) return null;
  if (widget.tipo === "chart") return { tipo: "chart", widget_id: widget.id };
  if (widget.tipo === "table") return { tipo: "tabla", widget_id: widget.id };
  if (widget.tipo === "kpi") {
    return { tipo: "kpi", spec: JSON.parse(JSON.stringify(widget.spec || {})) };
  }
  if (widget.tipo === "text") return { tipo: "texto", texto: widget.texto || "" };
  return null;
}

function deckWidgetLabel(widget) {
  const spec = widget.spec || {};
  return spec.titulo || spec.label || widget.texto || widget.id;
}

function deckInsertWidget(rid, widgetId, point) {
  if (!deckContentEditable()) return;
  if (deckState.tab !== rid) return;
  const surface = currentSurface();
  if (!surface || surface.kind !== "slide" || surface.rid !== rid) {
    showError("Seleccionar una diapositiva de este reporte para colocar la gráfica.");
    return;
  }
  const widget = (deckState.paletteWidgets || []).find(
    (item) => item.id === widgetId
  );
  if (!widget || !widget.element) return;
  const tipo = widget.element.tipo;
  const base = Object.assign(
    {
      id: `e${Math.random().toString(36).slice(2, 8)}`,
      rot: 0,
      z: surface.elements.length + 1,
      estilo: {},
    },
    deckNextGeometry(tipo),
    JSON.parse(JSON.stringify(widget.element))
  );
  if (point) {
    base.x = Math.round(point.x * EMU_PER_STAGE_PX - base.w / 2);
    base.y = Math.round(point.y * EMU_PER_STAGE_PX - base.h / 2);
  }
  clampDeckElement(base);
  deckPushHistory();
  surface.elements.push(base);
  deckState.selectedId = base.id;
  deckMarkDirty();
  renderDeck();
}

async function renderDeckPalette() {
  const container = document.getElementById("deck-palette");
  const list = document.getElementById("deck-palette-list");
  if (!container || !list) return;
  const rid = deckState.tab;
  const token = ++deckState.paletteToken;
  const visible = isEditor() && rid !== "general";
  container.hidden = !visible;
  if (!visible) {
    deckState.paletteWidgets = [];
    return;
  }
  list.innerHTML = "";
  list.appendChild(el("p", "dash-hint", "Cargando gráficos…"));
  try {
    const dashboard = await deckDashboard(rid);
    if (token !== deckState.paletteToken) return;
    const widgets = [];
    (dashboard.pages || []).forEach((page) => {
      (page.widgets || []).forEach((widget) => {
        const element = deckWidgetElement(widget);
        if (!element) return;
        widgets.push({
          id: widget.id,
          tipo: widget.tipo,
          label: deckWidgetLabel(widget),
          element,
        });
      });
    });
    deckState.paletteWidgets = widgets;
    list.innerHTML = "";
    if (!widgets.length) {
      list.appendChild(
        el("p", "dash-hint", "El dashboard de este reporte no tiene widgets.")
      );
      return;
    }
    widgets.forEach((widget) => {
      const item = el("button", "deck-palette-item");
      item.type = "button";
      item.draggable = true;
      item.title = "Arrastrar a la diapositiva o hacer clic para insertar";
      item.appendChild(el("span", "deck-palette-label", widget.label));
      item.appendChild(el("span", "deck-palette-type", widget.tipo));
      item.addEventListener("click", () => deckInsertWidget(rid, widget.id, null));
      item.addEventListener("dragstart", (event) => {
        event.dataTransfer.setData(
          "application/x-deck-widget",
          JSON.stringify({ rid, widgetId: widget.id })
        );
        event.dataTransfer.effectAllowed = "copy";
      });
      list.appendChild(item);
    });
  } catch (error) {
    if (token !== deckState.paletteToken) return;
    list.innerHTML = "";
    list.appendChild(el("p", "dash-hint", error.message));
  }
}

function deckBindSlideDrag(button, si, li) {
  if (!deckOrderEditable()) return;
  button.draggable = true;
  button.addEventListener("dragstart", (event) => {
    event.dataTransfer.setData(
      "application/x-deck-slide",
      JSON.stringify({ si, li })
    );
    event.dataTransfer.effectAllowed = "move";
  });
  button.addEventListener("dragover", (event) => {
    if (!deckHasTransferType(event, "application/x-deck-slide")) {
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    button.classList.add("is-drop-target");
  });
  button.addEventListener("dragleave", () => {
    button.classList.remove("is-drop-target");
  });
  button.addEventListener("drop", (event) => {
    button.classList.remove("is-drop-target");
    const raw = event.dataTransfer.getData("application/x-deck-slide");
    if (!raw) return;
    event.preventDefault();
    let payload = null;
    try {
      payload = JSON.parse(raw);
    } catch (err) {
      payload = null;
    }
    if (!payload || payload.si !== si) {
      showError("Solo es posible reordenar diapositivas dentro de su mismo reporte.");
      return;
    }
    deckMoveSlide(si, payload.li, li);
  });
}

function deckBindSectionDrag(button, si) {
  if (!deckOrderEditable()) return;
  button.draggable = true;
  button.addEventListener("dragstart", (event) => {
    event.dataTransfer.setData("application/x-deck-section", String(si));
    event.dataTransfer.effectAllowed = "move";
  });
  button.addEventListener("dragover", (event) => {
    if (!deckHasTransferType(event, "application/x-deck-section")) {
      return;
    }
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    button.classList.add("is-drop-target");
  });
  button.addEventListener("dragleave", () => {
    button.classList.remove("is-drop-target");
  });
  button.addEventListener("drop", (event) => {
    button.classList.remove("is-drop-target");
    const raw = event.dataTransfer.getData("application/x-deck-section");
    if (raw === "") return;
    event.preventDefault();
    const from = Number(raw);
    if (!Number.isFinite(from) || from === si) return;
    deckMoveSection(from, si);
  });
}

function currentSurface() {
  const screen = currentScreen();
  if (!screen || !deckState.deck) return null;
  if (screen.kind === "portada") {
    const data = deckState.deck.portada || {};
    if (!Array.isArray(data.elementos)) data.elementos = [];
    return { kind: "portada", data, elements: data.elementos, rid: null };
  }
  const section = (deckState.deck.secciones || [])[screen.si];
  if (!section) return null;
  if (screen.kind === "divider") {
    const data = section.divider || {};
    if (!Array.isArray(data.elementos)) data.elementos = [];
    return {
      kind: "divider",
      data,
      elements: data.elementos,
      rid: section.seccion_id,
      section,
    };
  }
  const slide = (section.slides || [])[screen.li];
  if (!slide) return null;
  if (!Array.isArray(slide.elementos)) slide.elementos = [];
  return {
    kind: "slide",
    data: slide,
    elements: slide.elementos,
    rid: section.seccion_id,
    section,
  };
}

function deckSlideEmu() {
  const size = (deckState.deck && deckState.deck.size) || {};
  return {
    w: Number(size.w) || 12192000,
    h: Number(size.h) || 6858000,
  };
}

function deckSetStatus() {
  const node = document.getElementById("deck-status");
  if (!node) return;
  const estado = deckState.estado || {};
  const parts = [];
  if (deckState.dirty) parts.push("Cambios sin guardar");
  if (estado.desactualizado) parts.push("Desactualizado");
  if (estado.estado === "autorizado" && estado.version_autorizada) {
    parts.push(`Autorizada: ${estado.version_autorizada}`);
  } else if (estado.version_actual) {
    parts.push(`Versión: ${estado.version_actual}`);
  }
  node.textContent = parts.join(" · ");
}

function deckMarkDirty() {
  deckState.dirty = true;
  deckSetStatus();
}

function deckSnapshot() {
  return JSON.stringify(deckState.deck);
}

function deckPushHistory() {
  deckState.history.push(deckSnapshot());
  if (deckState.history.length > 50) deckState.history.shift();
  deckState.future = [];
}

function deckUndo() {
  if (!deckState.history.length || !isEditor()) return;
  deckState.future.push(deckSnapshot());
  deckState.deck = JSON.parse(deckState.history.pop());
  deckState.screens = deckScreens();
  if (deckState.index >= deckState.screens.length) deckState.index = 0;
  deckState.selectedId = null;
  deckState.dashboards = {};
  deckMarkDirty();
  renderDeck();
}

function deckRedo() {
  if (!deckState.future.length || !isEditor()) return;
  deckState.history.push(deckSnapshot());
  deckState.deck = JSON.parse(deckState.future.pop());
  deckState.screens = deckScreens();
  if (deckState.index >= deckState.screens.length) deckState.index = 0;
  deckState.selectedId = null;
  deckState.dashboards = {};
  deckMarkDirty();
  renderDeck();
}

function deckGo(delta) {
  deckState.screens = deckScreens();
  const scope = deckScope();
  if (!scope.length) return;
  const position = scope.indexOf(deckState.index);
  if (position === -1) {
    deckState.index = scope[0];
  } else {
    const next = position + delta;
    if (next < 0 || next >= scope.length) return;
    deckState.index = scope[next];
  }
  deckState.selectedId = null;
  renderDeck();
}

function applyDeckRole() {
  const editor = isEditor();
  const general = deckState.tab === "general";
  ["btn-deck-save", "btn-deck-generate", "btn-deck-authorize"].forEach((id) => {
    const node = document.getElementById(id);
    if (node) node.hidden = !editor;
  });
  const addSlide = document.getElementById("btn-deck-add-slide");
  if (addSlide) addSlide.hidden = !editor || general;
  const deleteSlide = document.getElementById("btn-deck-delete-slide");
  if (deleteSlide) {
    const screen = currentScreen();
    deleteSlide.hidden =
      !editor || general || !screen || screen.kind !== "slide";
  }
  const deleteElement = document.getElementById("btn-deck-delete-element");
  if (deleteElement) deleteElement.hidden = !editor || general;
  document.querySelectorAll("#deck-toolbar [data-add]").forEach((button) => {
    button.hidden = !editor || general;
  });
  const download = document.getElementById("btn-deck-download");
  if (download) {
    download.hidden =
      !editor || !(deckState.estado && deckState.estado.version_actual);
  }
  const exportSection = document.getElementById("btn-deck-export-section");
  if (exportSection) exportSection.hidden = !editor || general;
  const upload = document.getElementById("btn-deck-upload");
  if (upload) upload.hidden = !editor;
  const envios = document.getElementById("btn-deck-envios");
  if (envios) {
    envios.hidden =
      !editor || !(deckState.estado && deckState.estado.version_actual);
  }
}

function renderDeck() {
  if (!deckState.deck) return;
  deckState.screens = deckScreens();
  let scope = deckScope();
  if (!scope.length) {
    deckState.tab = "general";
    scope = deckScope();
  }
  if (scope.length && !scope.includes(deckState.index)) {
    deckState.index = scope[0];
  }
  applyDeckRole();
  renderDeckTabs();
  renderDeckThemeControls();
  renderDeckHint();
  renderDeckThumbs();
  renderDeckCarousel();
  renderDeckPalette();
  renderDeckStage();
  renderDeckInspector();
  deckSetStatus();
  fitDeckStage();
}

function renderDeckTabs() {
  const container = document.getElementById("deck-tabs");
  if (!container) return;
  container.innerHTML = "";
  const addTab = (id, label) => {
    const button = el("button", "deck-tab", label);
    button.type = "button";
    button.setAttribute("role", "tab");
    const active = deckState.tab === id;
    button.setAttribute("aria-selected", active ? "true" : "false");
    if (active) button.classList.add("is-active");
    button.addEventListener("click", () => deckSetTab(id));
    container.appendChild(button);
  };
  addTab("general", "Visualización general");
  (deckState.deck.secciones || []).forEach((section) => {
    addTab(section.seccion_id, section.nombre || section.seccion_id);
  });
}

function renderDeckHint() {
  const hint = document.getElementById("deck-tab-hint");
  if (!hint) return;
  hint.textContent =
    deckState.tab === "general"
      ? "Vista consolidada: permite editar portada, divisores y tema. Los reportes o diapositivas se reordenan arrastrándolos."
      : "Las diapositivas se reordenan arrastrándolas; la paleta permite insertar gráficas del dashboard.";
}

function renderDeckThemeControls() {
  const container = document.getElementById("deck-theme-controls");
  if (!container) return;
  container.innerHTML = "";
  const visible = isEditor() && deckState.tab === "general";
  container.hidden = !visible;
  if (!visible) return;
  const theme = deckState.deck.theme || {};
  const commit = (key, value) => {
    deckPushHistory();
    deckState.deck.theme = Object.assign({}, deckState.deck.theme || {}, {
      [key]: value,
    });
    deckMarkDirty();
    renderDeck();
  };
  const addColor = (key, label) => {
    const wrap = el("label", "deck-theme-field");
    wrap.appendChild(el("span", null, label));
    const input = document.createElement("input");
    input.type = "color";
    input.value = theme[key] || "#ffffff";
    input.addEventListener("change", () => commit(key, input.value));
    wrap.appendChild(input);
    container.appendChild(wrap);
  };
  addColor("fondo", "Fondo");
  addColor("titulo", "Título");
  addColor("acento", "Acento");

  const fontWrap = el("label", "deck-theme-field");
  fontWrap.appendChild(el("span", null, "Fuente"));
  const font = document.createElement("input");
  font.type = "text";
  font.value = theme.fuente || "Segoe UI";
  font.addEventListener("change", () => commit("fuente", font.value || "Segoe UI"));
  fontWrap.appendChild(font);
  container.appendChild(fontWrap);
}

function deckFocusSection(si) {
  const index = deckState.screens.findIndex(
    (screen) => screen.kind === "divider" && screen.si === si
  );
  if (index < 0) return;
  deckState.index = index;
  deckState.selectedId = null;
  renderDeck();
}

function renderDeckGeneralList(list) {
  const sections = (deckState.deck && deckState.deck.secciones) || [];
  const portadaIndex = deckState.screens.findIndex(
    (screen) => screen.kind === "portada"
  );
  if (portadaIndex >= 0) {
    const button = el("button", "deck-thumb deck-thumb--portada");
    button.type = "button";
    button.appendChild(el("span", "deck-thumb-index", "P"));
    button.appendChild(el("span", "deck-thumb-label", "Portada"));
    if (portadaIndex === deckState.index) button.classList.add("is-active");
    button.addEventListener("click", () => {
      deckState.index = portadaIndex;
      deckState.selectedId = null;
      renderDeck();
    });
    list.appendChild(button);
  }

  sections.forEach((section, si) => {
    const group = el("div", "deck-report-group");
    const header = el("button", "deck-thumb deck-report-head");
    header.type = "button";
    header.appendChild(el("span", "deck-thumb-index", "§"));
    header.appendChild(
      el("span", "deck-thumb-label", section.nombre || section.seccion_id)
    );
    const dividerIndex = deckState.screens.findIndex(
      (screen) => screen.kind === "divider" && screen.si === si
    );
    if (dividerIndex === deckState.index) header.classList.add("is-active");
    header.addEventListener("click", () => deckFocusSection(si));
    deckBindSectionDrag(header, si);
    group.appendChild(header);

    (section.slides || []).forEach((slide, li) => {
      const globalIndex = deckState.screens.findIndex(
        (screen) => screen.kind === "slide" && screen.si === si && screen.li === li
      );
      if (globalIndex < 0) return;
      const button = el("button", "deck-thumb deck-thumb--nested");
      button.type = "button";
      button.appendChild(el("span", "deck-thumb-index", String(li + 1)));
      button.appendChild(
        el("span", "deck-thumb-label", slide.titulo || `Diapositiva ${li + 1}`)
      );
      if (globalIndex === deckState.index) button.classList.add("is-active");
      button.addEventListener("click", () => {
        deckState.index = globalIndex;
        deckState.selectedId = null;
        renderDeck();
      });
      deckBindSlideDrag(button, si, li);
      group.appendChild(button);
    });

    list.appendChild(group);
  });
}

function renderDeckThumbs() {
  const list = document.getElementById("deck-thumb-list");
  if (!list) return;
  list.innerHTML = "";
  if (deckState.tab === "general") {
    renderDeckGeneralList(list);
    return;
  }
  deckScope().forEach((index, position) => {
    const screen = deckState.screens[index];
    if (!screen) return;
    const button = el("button", "deck-thumb");
    button.type = "button";
    button.appendChild(el("span", "deck-thumb-index", String(position + 1)));
    button.appendChild(el("span", "deck-thumb-label", screen.label));
    if (index === deckState.index) button.classList.add("is-active");
    button.addEventListener("click", () => {
      deckState.index = index;
      deckState.selectedId = null;
      renderDeck();
    });
    if (screen.kind === "slide") {
      deckBindSlideDrag(button, screen.si, screen.li);
    }
    list.appendChild(button);
  });
}

function renderDeckCarousel() {
  const container = document.getElementById("deck-carousel");
  if (!container) return;
  container.innerHTML = "";
  deckScope().forEach((index, position) => {
    const screen = deckState.screens[index];
    if (!screen) return;
    const button = el("button", "deck-carousel-item", String(position + 1));
    button.type = "button";
    button.title = screen.label;
    if (index === deckState.index) button.classList.add("is-active");
    button.addEventListener("click", () => {
      deckState.index = index;
      deckState.selectedId = null;
      renderDeck();
    });
    container.appendChild(button);
  });
}

function deckAddChrome(stage, surface) {
  const theme = deckState.deck.theme || {};
  const dark = surface.kind !== "slide";
  const color = dark ? "#FFFFFF" : "#002A34";
  const muted = dark ? "#9BB8BD" : "#5F7A83";
  const hasTitle = surface.elements.some((item) => item.tipo === "titulo");
  const title =
    surface.kind === "portada"
      ? surface.data.titulo || "Reporte de Incidentes"
      : surface.kind === "divider"
      ? surface.data.titulo || (surface.section ? surface.section.nombre : "")
      : surface.data.titulo || "";
  if (title && !hasTitle) {
    const node = el("div", "deck-chrome-title", title);
    node.style.color = color;
    node.style.fontFamily = theme.fuente || "Segoe UI";
    stage.appendChild(node);
  }
  const subtitle = surface.kind === "slide" ? "" : surface.data.subtitulo || "";
  if (subtitle) {
    const node = el("div", "deck-chrome-subtitle", subtitle);
    node.style.color = muted;
    node.style.fontFamily = theme.fuente || "Segoe UI";
    stage.appendChild(node);
  }
  if (surface.kind === "portada" && surface.data.periodo) {
    const node = el("div", "deck-chrome-period", surface.data.periodo);
    node.style.color = muted;
    stage.appendChild(node);
  }
}

function renderDeckStage() {
  const stage = document.getElementById("deck-stage");
  if (!stage) return;
  stage.innerHTML = "";
  const token = ++deckState.renderToken;
  const surface = currentSurface();
  if (!surface) return;
  const theme = deckState.deck.theme || {};
  stage.style.background =
    surface.kind === "slide" ? theme.fondo || "#FFFFFF" : theme.titulo || "#002A34";
  deckAddChrome(stage, surface);
  surface.elements
    .slice()
    .sort((a, b) => (a.z || 0) - (b.z || 0))
    .forEach((data) => {
      stage.appendChild(deckElementNode(data, surface, token));
    });
}

function deckApplyGeometry(node, data) {
  node.style.left = `${data.x / EMU_PER_STAGE_PX}px`;
  node.style.top = `${data.y / EMU_PER_STAGE_PX}px`;
  node.style.width = `${data.w / EMU_PER_STAGE_PX}px`;
  node.style.height = `${data.h / EMU_PER_STAGE_PX}px`;
  node.style.transform = `rotate(${data.rot || 0}deg)`;
}

function deckElementNode(data, surface, token) {
  const node = el("div", `deck-el deck-el--${data.tipo}`);
  node.dataset.id = data.id;
  deckApplyGeometry(node, data);
  node.style.zIndex = String(data.z || 1);
  if (data.id === deckState.selectedId) node.classList.add("is-selected");
  const body = el("div", "deck-el-body");
  node.appendChild(body);
  deckRenderElementContent(data, body, surface, token);
  if (deckContentEditable()) {
    if (data.tipo === "chart" || data.tipo === "tabla") {
      node.appendChild(el("span", "deck-el-shield"));
    }
    bindDeckElement(node, data);
  }
  return node;
}

async function deckRenderElementContent(data, body, surface, token) {
  const estilo = data.estilo || {};
  const dark = surface.kind !== "slide";
  if (data.tipo === "texto" || data.tipo === "titulo") {
    body.textContent = data.texto || "";
    const size = Number(estilo.size || (data.tipo === "titulo" ? 32 : 18));
    body.style.fontSize = `${(size * 4) / 3}px`;
    body.style.color = estilo.color || (dark ? "#FFFFFF" : "#1B2B30");
    body.style.fontWeight = estilo.bold || data.tipo === "titulo" ? "700" : "400";
    body.style.textAlign = estilo.align || "left";
    return;
  }
  if (data.tipo === "forma") {
    const theme = deckState.deck.theme || {};
    body.style.background = estilo.color || theme.acento || "#E1251B";
    if (data.forma === "oval") body.style.borderRadius = "50%";
    if (data.texto) {
      body.textContent = data.texto;
      body.style.color = "#FFFFFF";
    }
    return;
  }
  if (data.tipo === "imagen") {
    const image = document.createElement("img");
    image.className = "deck-image";
    image.src = backendUrl(data.asset || "");
    body.appendChild(image);
    return;
  }
  if (data.tipo === "kpi") {
    if (!surface.rid) {
      body.appendChild(el("p", "deck-placeholder", "Requiere una sección."));
      return;
    }
    try {
      const payload = await api("/api/chart", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          rid: surface.rid,
          spec: data.spec || { tipo: "kpi", agg: "count" },
          filters: {},
        }),
      });
      if (token !== deckState.renderToken) return;
      renderKpi(body, payload);
    } catch (error) {
      if (token === deckState.renderToken) {
        body.appendChild(el("p", "deck-placeholder", error.message));
      }
    }
    return;
  }
  if (data.tipo === "chart" || data.tipo === "tabla") {
    if (!surface.rid) {
      body.appendChild(el("p", "deck-placeholder", "Requiere una sección."));
      return;
    }
    const widget = await resolveDeckWidget(surface.rid, data.widget_id);
    if (token !== deckState.renderToken) return;
    if (!widget) {
      body.appendChild(el("p", "deck-placeholder", "Referencia no disponible."));
      return;
    }
    const spec = Object.assign({}, widget.spec || {});
    if (data.tipo === "tabla") spec.tipo = "table";
    try {
      const payload = await api("/api/chart", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rid: surface.rid, spec, filters: {} }),
      });
      if (token !== deckState.renderToken) return;
      if (payload.kind === "kpi") renderKpi(body, payload);
      else if (payload.kind === "table") renderTableWidget(body, payload);
      else await deckRenderFigure(body, payload.figure, dark);
    } catch (error) {
      if (token === deckState.renderToken) {
        body.appendChild(el("p", "deck-placeholder", error.message));
      }
    }
  }
}

async function deckRenderFigure(body, figure, dark) {
  try {
    await ensurePlotly();
  } catch (error) {
    body.appendChild(el("p", "deck-placeholder", error.message));
    return;
  }
  if (!window.Plotly) {
    body.appendChild(el("p", "deck-placeholder", "Plotly no disponible."));
    return;
  }
  body.innerHTML = "";
  const plot = el("div", "plot");
  body.appendChild(plot);
  const layout = Object.assign({}, figure.layout || {}, {
    autosize: true,
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
  });
  const textColor = dark ? "#E8F1F2" : "#1B2B30";
  const muted = dark ? "#9BB8BD" : "#5F7A83";
  layout.font = Object.assign({}, layout.font || {}, { color: textColor });
  ["xaxis", "yaxis"].forEach((key) => {
    layout[key] = Object.assign({}, layout[key] || {}, {
      tickfont: { color: muted },
      title_font: { color: muted },
      gridcolor: dark ? "rgba(255,255,255,0.10)" : "rgba(0,0,0,0.08)",
    });
  });
  window.Plotly.newPlot(plot, figure.data || [], layout, {
    responsive: true,
    displayModeBar: false,
  });
}

async function deckDashboard(rid) {
  if (deckState.dashboards[rid]) return deckState.dashboards[rid];
  try {
    const data = await api(`/api/dashboard/${rid}`);
    deckState.dashboards[rid] = data.dashboard || { pages: [] };
  } catch (error) {
    deckState.dashboards[rid] = { pages: [] };
  }
  return deckState.dashboards[rid];
}

async function resolveDeckWidget(rid, widgetId) {
  const dashboard = await deckDashboard(rid);
  for (const page of dashboard.pages || []) {
    for (const widget of page.widgets || []) {
      if (widget.id === widgetId) return widget;
    }
  }
  return null;
}

function collectDeckWidgets(dashboard, tipo) {
  const wanted = tipo === "tabla" ? "table" : "chart";
  const matched = [];
  const all = [];
  (dashboard.pages || []).forEach((page) => {
    (page.widgets || []).forEach((widget) => {
      all.push(widget);
      if (widget.tipo === wanted) matched.push(widget);
    });
  });
  return matched.length ? matched : all;
}

function selectDeckElement(id) {
  deckState.selectedId = id;
  document.querySelectorAll(".deck-el").forEach((node) => {
    node.classList.toggle("is-selected", node.dataset.id === id);
  });
  renderDeckInspector();
}

function bindDeckElement(node, data) {
  node.addEventListener("pointerdown", (event) => {
    if (event.target.closest(".deck-resize") || event.target.closest(".deck-rotate")) {
      return;
    }
    selectDeckElement(data.id);
    startDeckTransform(event, node, data, "move");
  });
  ["e", "s", "se"].forEach((direction) => {
    const handle = el("span", `deck-resize deck-resize--${direction}`);
    handle.dataset.dir = direction;
    handle.addEventListener("pointerdown", (event) => {
      event.stopPropagation();
      selectDeckElement(data.id);
      startDeckTransform(event, node, data, direction);
    });
    node.appendChild(handle);
  });
  const rotate = el("span", "deck-rotate", "↻");
  rotate.addEventListener("pointerdown", (event) => {
    event.stopPropagation();
    selectDeckElement(data.id);
    startDeckTransform(event, node, data, "rotate");
  });
  node.appendChild(rotate);
}

function clampDeckElement(data) {
  const size = deckSlideEmu();
  data.w = Math.max(DECK_MIN_W, Math.min(Number(data.w) || DECK_MIN_W, size.w));
  data.h = Math.max(DECK_MIN_H, Math.min(Number(data.h) || DECK_MIN_H, size.h));
  data.x = Math.max(0, Math.min(Number(data.x) || 0, size.w - data.w));
  data.y = Math.max(0, Math.min(Number(data.y) || 0, size.h - data.h));
}

function startDeckTransform(event, node, data, direction) {
  if (!deckContentEditable()) return;
  if (event.button !== undefined && event.button !== 0) return;
  event.preventDefault();
  const size = deckSlideEmu();
  const scale = deckState.scale || 1;
  const origin = { x: data.x, y: data.y, w: data.w, h: data.h };
  const before = deckSnapshot();
  const startX = event.clientX;
  const startY = event.clientY;
  let moved = false;

  const onMove = (moveEvent) => {
    moved = true;
    if (direction === "rotate") {
      const rect = node.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const angle =
        (Math.atan2(moveEvent.clientY - cy, moveEvent.clientX - cx) * 180) /
          Math.PI +
        90;
      data.rot = Math.round(angle);
      node.style.transform = `rotate(${data.rot}deg)`;
      return;
    }
    const dx = ((moveEvent.clientX - startX) / scale) * EMU_PER_STAGE_PX;
    const dy = ((moveEvent.clientY - startY) / scale) * EMU_PER_STAGE_PX;
    if (direction === "move") {
      data.x = Math.max(0, Math.min(origin.x + dx, size.w - origin.w));
      data.y = Math.max(0, Math.min(origin.y + dy, size.h - origin.h));
    } else {
      if (direction.includes("e")) {
        data.w = Math.max(DECK_MIN_W, Math.min(origin.w + dx, size.w - data.x));
      }
      if (direction.includes("s")) {
        data.h = Math.max(DECK_MIN_H, Math.min(origin.h + dy, size.h - data.y));
      }
    }
    deckApplyGeometry(node, data);
  };

  const onUp = () => {
    document.removeEventListener("pointermove", onMove);
    document.removeEventListener("pointerup", onUp);
    if (!moved) return;
    deckState.history.push(before);
    if (deckState.history.length > 50) deckState.history.shift();
    deckState.future = [];
    deckMarkDirty();
    renderDeckStage();
    renderDeckInspector();
  };

  document.addEventListener("pointermove", onMove);
  document.addEventListener("pointerup", onUp);
}

function deckField(label, node) {
  const row = el("label", "deck-field");
  row.appendChild(el("span", "deck-field-label", label));
  row.appendChild(node);
  return row;
}

function deckNumberInput(valueEmu, onChange) {
  const input = document.createElement("input");
  input.type = "number";
  input.min = "0";
  input.value = String(Math.round(valueEmu / EMU_PER_STAGE_PX));
  input.addEventListener("change", () => {
    const px = Number(input.value);
    if (Number.isFinite(px)) onChange(Math.round(px * EMU_PER_STAGE_PX));
  });
  return input;
}

function mutateDeckElement(mutator) {
  const surface = currentSurface();
  if (!surface) return;
  const data = surface.elements.find((item) => item.id === deckState.selectedId);
  if (!data) return;
  deckPushHistory();
  mutator(data);
  clampDeckElement(data);
  deckMarkDirty();
  renderDeckStage();
  renderDeckInspector();
}

function deckMetadataField(label, value, onChange) {
  const row = el("label", "deck-field");
  row.appendChild(el("span", "deck-field-label", label));
  const input = document.createElement("input");
  input.type = "text";
  input.value = value || "";
  input.addEventListener("change", () => onChange(input.value));
  row.appendChild(input);
  return row;
}

function deckEditScreenInReport() {
  const screen = currentScreen();
  const section =
    screen && screen.si !== undefined
      ? (deckState.deck.secciones || [])[screen.si]
      : null;
  if (!section) return;
  deckState.tab = section.seccion_id;
  deckState.selectedId = null;
  renderDeck();
}

function renderDeckMetadata(body, surface) {
  if (surface.kind === "slide") {
    body.appendChild(
      el(
        "p",
        "dash-hint",
        "El contenido de esta diapositiva se edita en la pestaña de su reporte."
      )
    );
    const screen = currentScreen();
    const section =
      screen && screen.si !== undefined
        ? (deckState.deck.secciones || [])[screen.si]
        : null;
    if (section) {
      const button = el(
        "button",
        "btn btn--ghost btn--sm",
        "Editar contenido en el reporte"
      );
      button.type = "button";
      button.addEventListener("click", deckEditScreenInReport);
      body.appendChild(button);
    }
    return;
  }

  const data = surface.data || {};
  const commit = (key, value) => {
    deckPushHistory();
    surface.data[key] = value;
    deckMarkDirty();
    renderDeck();
  };

  if (surface.kind === "portada") {
    body.appendChild(el("div", "panel-title", "Portada"));
    body.appendChild(deckMetadataField("Título", data.titulo, (value) => commit("titulo", value)));
    body.appendChild(deckMetadataField("Subtítulo", data.subtitulo, (value) => commit("subtitulo", value)));
    body.appendChild(deckMetadataField("Periodo", data.periodo, (value) => commit("periodo", value)));
    return;
  }

  if (surface.kind === "divider") {
    body.appendChild(el("div", "panel-title", "Divisor del reporte"));
    body.appendChild(deckMetadataField("Título", data.titulo, (value) => commit("titulo", value)));
    body.appendChild(deckMetadataField("Subtítulo", data.subtitulo, (value) => commit("subtitulo", value)));
  }
}

function renderDeckInspector() {
  const body = document.getElementById("deck-inspector-body");
  if (!body) return;
  body.innerHTML = "";
  if (!deckState.deck) return;
  if (!isEditor() || deckState.presenting) {
    body.appendChild(el("p", "dash-hint", "Modo lectura."));
    return;
  }
  const surface = currentSurface();
  if (!surface) return;
  if (deckState.tab === "general") {
    renderDeckMetadata(body, surface);
    return;
  }
  if (surface.kind === "divider") {
    body.appendChild(
      el(
        "p",
        "dash-hint",
        "El título y subtítulo del divisor se editan en Visualización general."
      )
    );
  }
  const data = surface.elements.find((item) => item.id === deckState.selectedId);

  if (!data) {
    body.appendChild(el("p", "dash-hint", "Seleccionar un elemento para editarlo."));
  } else {
    body.appendChild(el("div", "deck-inspector-type", data.tipo));
    const geometry = el("div", "deck-field-grid");
    geometry.appendChild(
      deckField("X", deckNumberInput(data.x, (value) =>
        mutateDeckElement((item) => (item.x = value))
      ))
    );
    geometry.appendChild(
      deckField("Y", deckNumberInput(data.y, (value) =>
        mutateDeckElement((item) => (item.y = value))
      ))
    );
    geometry.appendChild(
      deckField("Ancho", deckNumberInput(data.w, (value) =>
        mutateDeckElement((item) => (item.w = value))
      ))
    );
    geometry.appendChild(
      deckField("Alto", deckNumberInput(data.h, (value) =>
        mutateDeckElement((item) => (item.h = value))
      ))
    );
    body.appendChild(geometry);

    const rotation = document.createElement("input");
    rotation.type = "number";
    rotation.value = String(Math.round(data.rot || 0));
    rotation.addEventListener("change", () => {
      mutateDeckElement((item) => (item.rot = Number(rotation.value) || 0));
    });
    body.appendChild(deckField("Rotación (°)", rotation));

    if (data.tipo === "texto" || data.tipo === "titulo" || data.tipo === "forma") {
      const area = document.createElement("textarea");
      area.value = data.texto || "";
      area.addEventListener("change", () => {
        mutateDeckElement((item) => (item.texto = area.value));
      });
      body.appendChild(deckField("Texto", area));
    }

    if (data.tipo === "texto" || data.tipo === "titulo") {
      const estilo = data.estilo || {};
      const size = document.createElement("input");
      size.type = "number";
      size.min = "6";
      size.value = String(Number(estilo.size || (data.tipo === "titulo" ? 32 : 18)));
      size.addEventListener("change", () => {
        mutateDeckElement((item) => {
          item.estilo = Object.assign({}, item.estilo || {}, {
            size: Number(size.value) || 18,
          });
        });
      });
      body.appendChild(deckField("Tamaño (pt)", size));

      const color = document.createElement("input");
      color.type = "color";
      color.value = estilo.color || (surface.kind === "slide" ? "#1b2b30" : "#ffffff");
      color.addEventListener("change", () => {
        mutateDeckElement((item) => {
          item.estilo = Object.assign({}, item.estilo || {}, {
            color: color.value,
          });
        });
      });
      body.appendChild(deckField("Color", color));

      const align = document.createElement("select");
      ["left", "center", "right"].forEach((value) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = value;
        if ((estilo.align || "left") === value) option.selected = true;
        align.appendChild(option);
      });
      align.addEventListener("change", () => {
        mutateDeckElement((item) => {
          item.estilo = Object.assign({}, item.estilo || {}, {
            align: align.value,
          });
        });
      });
      body.appendChild(deckField("Alineación", align));
    }

    if (data.tipo === "kpi") {
      const spec = data.spec || {};
      const label = document.createElement("input");
      label.type = "text";
      label.value = spec.label || "";
      label.addEventListener("change", () => {
        mutateDeckElement((item) => {
          item.spec = Object.assign({}, item.spec || {}, {
            label: label.value,
          });
        });
      });
      body.appendChild(deckField("Etiqueta", label));
    }

    if (data.tipo === "chart" || data.tipo === "tabla") {
      const select = document.createElement("select");
      select.innerHTML = "<option>Cargando…</option>";
      select.addEventListener("change", () => {
        mutateDeckElement((item) => (item.widget_id = select.value));
      });
      body.appendChild(deckField("Widget", select));
      if (surface.rid) {
        deckDashboard(surface.rid).then((dashboard) => {
          const widgets = collectDeckWidgets(dashboard, data.tipo);
          select.innerHTML = "";
          widgets.forEach((widget) => {
            const option = document.createElement("option");
            option.value = widget.id;
            option.textContent = `${widget.id} · ${widget.tipo}`;
            select.appendChild(option);
          });
          select.value = data.widget_id;
        });
      }
    }

    if (data.tipo === "imagen") {
      const path = document.createElement("input");
      path.type = "text";
      path.value = data.asset || "";
      path.disabled = true;
      body.appendChild(deckField("Asset", path));
      const change = el("button", "btn btn--ghost btn--sm", "Cambiar imagen");
      change.type = "button";
      change.addEventListener("click", () => {
        deckState.pendingImage = { type: "replace", id: data.id };
        document.getElementById("deck-image-input").click();
      });
      body.appendChild(change);
    }

    const remove = el("button", "btn btn--danger btn--sm", "Eliminar elemento");
    remove.type = "button";
    remove.addEventListener("click", deleteDeckElement);
    body.appendChild(remove);
  }

  if (surface.kind === "slide") {
    body.appendChild(el("div", "panel-title", "Diapositiva"));
    const title = document.createElement("input");
    title.type = "text";
    title.value = surface.data.titulo || "";
    title.addEventListener("change", () => {
      deckPushHistory();
      surface.data.titulo = title.value;
      deckMarkDirty();
      renderDeck();
    });
    body.appendChild(deckField("Título", title));

    body.appendChild(el("div", "panel-title", "Notas del orador"));
    const notes = document.createElement("textarea");
    notes.value = surface.data.notas || "";
    notes.addEventListener("change", () => {
      deckPushHistory();
      surface.data.notas = notes.value;
      deckMarkDirty();
    });
    body.appendChild(notes);
  }
}

function deleteDeckElement() {
  if (!deckContentEditable()) return;
  const surface = currentSurface();
  if (!surface || !deckState.selectedId) return;
  const index = surface.elements.findIndex(
    (item) => item.id === deckState.selectedId
  );
  if (index < 0) return;
  deckPushHistory();
  surface.elements.splice(index, 1);
  deckState.selectedId = null;
  deckMarkDirty();
  renderDeck();
}

function deckNextGeometry(tipo) {
  const sizes = {
    texto: { w: 600, h: 90 },
    titulo: { w: 900, h: 110 },
    kpi: { w: 300, h: 170 },
    chart: { w: 620, h: 360 },
    tabla: { w: 700, h: 360 },
    imagen: { w: 480, h: 270 },
    forma: { w: 220, h: 140 },
  };
  const size = sizes[tipo] || { w: 400, h: 200 };
  const x = Math.round((DECK_STAGE_W - size.w) / 2);
  const y = Math.round((DECK_STAGE_H - size.h) / 2);
  return {
    x: x * EMU_PER_STAGE_PX,
    y: y * EMU_PER_STAGE_PX,
    w: size.w * EMU_PER_STAGE_PX,
    h: size.h * EMU_PER_STAGE_PX,
  };
}

async function deckAddElement(tipo) {
  if (!deckContentEditable()) return;
  const surface = currentSurface();
  if (!surface) return;
  if (
    (tipo === "chart" || tipo === "tabla" || tipo === "kpi") &&
    !surface.rid
  ) {
    showError("Esta diapositiva no pertenece a una sección.");
    return;
  }
  const base = Object.assign(
    {
      id: `e${Math.random().toString(36).slice(2, 8)}`,
      tipo,
      rot: 0,
      z: surface.elements.length + 1,
      estilo: {},
    },
    deckNextGeometry(tipo)
  );
  if (tipo === "texto") base.texto = "Texto";
  else if (tipo === "titulo") base.texto = "Título";
  else if (tipo === "kpi") base.spec = { tipo: "kpi", agg: "count", label: "KPI" };
  else if (tipo === "forma") base.forma = "rect";
  else if (tipo === "chart" || tipo === "tabla") {
    const dashboard = await deckDashboard(surface.rid);
    const widgets = collectDeckWidgets(dashboard, tipo);
    if (!widgets.length) {
      showError("No hay widgets disponibles en el dashboard de la sección.");
      return;
    }
    base.widget_id = widgets[0].id;
  }
  deckPushHistory();
  surface.elements.push(base);
  deckState.selectedId = base.id;
  deckMarkDirty();
  renderDeck();
}

function deckAddSlide() {
  if (!deckContentEditable()) return;
  const screen = currentScreen();
  const sections = deckState.deck.secciones || [];
  const si = screen && screen.si !== undefined ? screen.si : 0;
  const section = sections[si];
  if (!section) return;
  deckPushHistory();
  if (!Array.isArray(section.slides)) section.slides = [];
  const slide = {
    id: `s${Math.random().toString(36).slice(2, 8)}`,
    titulo: "Nueva diapositiva",
    notas: "",
    elementos: [],
  };
  section.slides.push(slide);
  deckState.screens = deckScreens();
  deckState.index = deckState.screens.findIndex(
    (item) => item.kind === "slide" && item.si === si && item.li === section.slides.length - 1
  );
  deckState.selectedId = null;
  deckMarkDirty();
  renderDeck();
}

async function saveDeck(silent) {
  if (!isEditor() || !deckState.deck) return false;
  const payload = JSON.parse(JSON.stringify(deckState.deck));
  delete payload.persisted;
  try {
    const data = await api("/api/deck", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    deckState.deck = data.deck;
    deckState.dirty = false;
    deckSetStatus();
    if (!silent) {
      renderDeck();
      showModal({
        title: "Cambios guardados",
        body: "La presentación se guardó correctamente.",
        actions: [
          { label: "Cerrar", className: "btn--danger", onClick: closeModal },
        ],
      });
    }
    return true;
  } catch (error) {
    showError(error.message);
    return false;
  }
}

async function generateDeck() {
  if (!isEditor()) return;
  if (deckState.dirty && !(await saveDeck(true))) return;
  showModal({
    title: "Generando PowerPoint",
    html: true,
    body:
      '<div class="process-line"><span class="spinner"></span><span>Generando el archivo .pptx…</span></div>',
    actions: [],
  });
  try {
    const data = await api("/api/deck/generate", { method: "POST" });
    deckState.estado = data.estado;
    applyDeckRole();
    deckSetStatus();
    showModal({
      title: "PowerPoint generado",
      body: `Versión generada: ${data.version}. Se debe autorizar la versión para poder enviarla.`,
      actions: [
        {
          label: "Gestionar envío",
          className: "btn--danger",
          onClick: () => {
            closeModal();
            openEnvios();
          },
        },
        {
          label: "Descargar",
          className: "btn--ghost",
          onClick: () => {
            closeModal();
            downloadDeck();
          },
        },
        { label: "Cerrar", className: "btn--ghost", onClick: closeModal },
      ],
    });
  } catch (error) {
    showError(error.message);
  }
}

function downloadDeck() {
  const estado = deckState.estado || {};
  if (!estado.version_actual) {
    showError("Primero se debe generar el archivo .pptx.");
    return;
  }
  const link = document.createElement("a");
  link.href = backendUrl(`/api/download/${encodeURIComponent(estado.version_actual)}`);
  link.download = estado.version_actual;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

async function downloadDeckExport(tipo, rid) {
  const params = new URLSearchParams();
  if (rid) params.set("rid", rid);
  const query = params.toString();
  const url = backendUrl(`/api/export/${tipo}${query ? `?${query}` : ""}`);
  try {
    const response = await fetch(url, { credentials: "same-origin" });
    if (!response.ok) {
      let message = `Error HTTP ${response.status}`;
      try {
        const data = await response.json();
        if (data && data.error) message = data.error;
      } catch (err) {
        message = `Error HTTP ${response.status}`;
      }
      throw new Error(message);
    }
    const blob = await response.blob();
    const filename = rid ? `${rid}.pptx` : "reporte_incidentes.pptx";
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(objectUrl);
  } catch (error) {
    showError(error.message);
  }
}

async function exportDeckSection() {
  if (!isEditor()) return;
  if (!deckState.tab || deckState.tab === "general") return;
  if (deckState.dirty && !(await saveDeck(true))) return;
  downloadDeckExport("ppt_seccion", deckState.tab);
}

function promptDeckVersionUpload() {
  if (!isEditor()) return;
  const estado = deckState.estado || {};
  const warning = estado.version_actual
    ? "Se reemplazará la versión vigente y se desautorizará si estaba autorizada. "
    : "";
  showModal({
    title: "Subir versión editada",
    body: `${warning}Seleccionar un archivo .pptx editado en PowerPoint.`,
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Seleccionar archivo",
        className: "btn--danger",
        onClick: () => {
          closeModal();
          const input = document.getElementById("deck-version-input");
          if (input) input.click();
        },
      },
    ],
  });
}

async function uploadDeckVersion(file) {
  if (!isEditor() || !file) return;
  showModal({
    title: "Carga de versión en curso",
    html: true,
    body:
      '<div class="process-line"><span class="spinner"></span><span>Se está cargando el archivo .pptx…</span></div>',
    actions: [],
  });
  try {
    const form = new FormData();
    form.append("file", file);
    const data = await api("/api/deck/versions", {
      method: "POST",
      body: form,
    });
    deckState.estado = data.estado || deckState.estado;
    applyDeckRole();
    deckSetStatus();
    showModal({
      title: "Versión cargada",
      body: `Se reemplazó la versión vigente por ${data.version}. Se debe autorizar la versión para poder enviarla.`,
      actions: [
        {
          label: "Autorizar",
          className: "btn--danger",
          onClick: () => {
            closeModal();
            authorizeDeck();
          },
        },
        {
          label: "Descargar",
          className: "btn--ghost",
          onClick: () => {
            closeModal();
            downloadDeck();
          },
        },
        { label: "Cerrar", className: "btn--ghost", onClick: closeModal },
      ],
    });
  } catch (error) {
    showError(error.message);
  }
}

function handleDeckVersionInput(event) {
  const file = event.target.files && event.target.files[0];
  event.target.value = "";
  if (file) uploadDeckVersion(file);
}

async function authorizeDeck() {
  if (!isEditor()) return;
  const estado = deckState.estado || {};
  if (!estado.version_actual) {
    showError("Primero se debe generar el archivo .pptx.");
    return;
  }
  try {
    const data = await api("/api/deck/authorize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ version: estado.version_actual }),
    });
    deckState.estado = data.estado;
    applyDeckRole();
    deckSetStatus();
    showModal({
      title: "Versión autorizada",
      body: `Se autorizó la versión ${data.estado.version_autorizada}.`,
      actions: [
        { label: "Cerrar", className: "btn--danger", onClick: closeModal },
      ],
    });
  } catch (error) {
    showError(error.message);
  }
}

async function handleDeckImage(event) {
  const file = event.target.files && event.target.files[0];
  event.target.value = "";
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  try {
    const data = await api("/api/deck/asset", { method: "POST", body: form });
    const surface = currentSurface();
    if (!surface) return;
    const pending = deckState.pendingImage;
    deckState.pendingImage = null;
    if (pending && pending.type === "replace") {
      const target = surface.elements.find((item) => item.id === pending.id);
      if (target) {
        deckPushHistory();
        target.asset = data.asset;
        deckMarkDirty();
        renderDeck();
        return;
      }
    }
    deckPushHistory();
    const base = Object.assign(
      {
        id: `e${Math.random().toString(36).slice(2, 8)}`,
        tipo: "imagen",
        rot: 0,
        z: surface.elements.length + 1,
        estilo: {},
      },
      deckNextGeometry("imagen")
    );
    base.asset = data.asset;
    surface.elements.push(base);
    deckState.selectedId = base.id;
    deckMarkDirty();
    renderDeck();
  } catch (error) {
    showError(error.message);
  }
}

function fitDeckStage() {
  const wrap = document.getElementById("deck-stage-wrap");
  const stage = document.getElementById("deck-stage");
  if (!wrap || !stage) return;
  const availableWidth = Math.max(wrap.clientWidth - 32, 120);
  const availableHeight = Math.max(wrap.clientHeight - 32, 80);
  const base = Math.min(availableWidth / DECK_STAGE_W, availableHeight / DECK_STAGE_H);
  const scale = (base > 0 ? base : 1) * deckState.zoom;
  deckState.scale = scale;
  stage.style.transform = `scale(${scale})`;
  const label = document.getElementById("deck-zoom-label");
  if (label) label.textContent = `${Math.round(deckState.zoom * 100)}%`;
}

function setDeckZoom(delta) {
  deckState.zoom = Math.min(2.5, Math.max(0.3, deckState.zoom + delta));
  fitDeckStage();
}

function enterDeckPresentation() {
  if (deckState.presenting) return;
  deckState.presenting = true;
  deckState.savedIndex = deckState.index;
  deckState.selectedId = null;
  document.body.classList.add("deck-presenting");
  const wrap = document.getElementById("deck-stage-wrap");
  if (wrap && wrap.requestFullscreen) {
    wrap.requestFullscreen().catch(() => {});
  }
  document.addEventListener("keydown", deckPresentationKeys);
  renderDeck();
}

function exitDeckPresentation(fromEvent) {
  if (!deckState.presenting) return;
  deckState.presenting = false;
  document.body.classList.remove("deck-presenting");
  document.removeEventListener("keydown", deckPresentationKeys);
  if (!fromEvent && document.fullscreenElement) {
    document.exitFullscreen().catch(() => {});
  }
  if (deckState.savedIndex !== null) {
    deckState.index = deckState.savedIndex;
    deckState.savedIndex = null;
  }
  renderDeck();
}

function deckPresentationKeys(event) {
  if (!deckState.presenting) return;
  if (event.key === "ArrowRight" || event.key === " " || event.key === "PageDown") {
    event.preventDefault();
    deckGo(1);
  } else if (event.key === "ArrowLeft" || event.key === "PageUp") {
    event.preventDefault();
    deckGo(-1);
  } else if (event.key === "Escape") {
    exitDeckPresentation(false);
  }
}

function bindDeckShell() {
  const nav = document.querySelector('[data-nav="diapositivas"]');
  if (nav) nav.addEventListener("click", () => openPresentation());

  const save = document.getElementById("btn-deck-save");
  if (save) save.addEventListener("click", () => saveDeck(false));
  const generate = document.getElementById("btn-deck-generate");
  if (generate) generate.addEventListener("click", generateDeck);
  const download = document.getElementById("btn-deck-download");
  if (download) download.addEventListener("click", downloadDeck);
  const authorize = document.getElementById("btn-deck-authorize");
  if (authorize) authorize.addEventListener("click", authorizeDeck);
  const exportSection = document.getElementById("btn-deck-export-section");
  if (exportSection) exportSection.addEventListener("click", exportDeckSection);
  const upload = document.getElementById("btn-deck-upload");
  if (upload) upload.addEventListener("click", promptDeckVersionUpload);
  const envios = document.getElementById("btn-deck-envios");
  if (envios) envios.addEventListener("click", openEnvios);
  const versionInput = document.getElementById("deck-version-input");
  if (versionInput) versionInput.addEventListener("change", handleDeckVersionInput);
  const present = document.getElementById("btn-deck-present");
  if (present) {
    present.addEventListener("click", () => {
      if (deckState.presenting) exitDeckPresentation(false);
      else enterDeckPresentation();
    });
  }

  const addSlide = document.getElementById("btn-deck-add-slide");
  if (addSlide) addSlide.addEventListener("click", deckAddSlide);
  const deleteSlide = document.getElementById("btn-deck-delete-slide");
  if (deleteSlide) {
    deleteSlide.addEventListener("click", deckConfirmDeleteCurrentSlide);
  }
  const deleteElement = document.getElementById("btn-deck-delete-element");
  if (deleteElement) deleteElement.addEventListener("click", deleteDeckElement);

  const stage = document.getElementById("deck-stage");
  if (stage) {
    stage.addEventListener("dragover", (event) => {
      if (!isEditor() || deckState.tab === "general") return;
      if (
        !event.dataTransfer.types ||
        !deckHasTransferType(event, "application/x-deck-widget")
      ) {
        return;
      }
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
      stage.classList.add("is-drop-target");
    });
    stage.addEventListener("dragleave", () => {
      stage.classList.remove("is-drop-target");
    });
    stage.addEventListener("drop", (event) => {
      stage.classList.remove("is-drop-target");
      if (!isEditor() || deckState.tab === "general") return;
      const raw = event.dataTransfer.getData("application/x-deck-widget");
      if (!raw) return;
      event.preventDefault();
      let payload = null;
      try {
        payload = JSON.parse(raw);
      } catch (err) {
        payload = null;
      }
      if (!payload) return;
      if (payload.rid !== deckState.tab) {
        showError("La gráfica pertenece a otro reporte.");
        return;
      }
      const rect = stage.getBoundingClientRect();
      const scale = deckState.scale || 1;
      deckInsertWidget(payload.rid, payload.widgetId, {
        x: (event.clientX - rect.left) / scale,
        y: (event.clientY - rect.top) / scale,
      });
    });
  }

  document.querySelectorAll("#deck-toolbar [data-add]").forEach((button) => {
    button.addEventListener("click", () => deckAddElement(button.dataset.add));
  });

  const zoomIn = document.getElementById("deck-zoom-in");
  if (zoomIn) zoomIn.addEventListener("click", () => setDeckZoom(0.1));
  const zoomOut = document.getElementById("deck-zoom-out");
  if (zoomOut) zoomOut.addEventListener("click", () => setDeckZoom(-0.1));

  const imageInput = document.getElementById("deck-image-input");
  if (imageInput) imageInput.addEventListener("change", handleDeckImage);

  window.addEventListener("resize", () => {
    const view = document.getElementById("view-presentacion");
    if (view && !view.hidden) fitDeckStage();
  });

  document.addEventListener("fullscreenchange", () => {
    if (deckState.presenting && !document.fullscreenElement) {
      exitDeckPresentation(true);
    }
    fitDeckStage();
  });

  document.addEventListener("keydown", (event) => {
    const view = document.getElementById("view-presentacion");
    if (!view || view.hidden || deckState.presenting) return;
    if (!(event.ctrlKey || event.metaKey)) return;
    const key = event.key.toLowerCase();
    if (key === "z") {
      event.preventDefault();
      if (event.shiftKey) deckRedo();
      else deckUndo();
    } else if (key === "y") {
      event.preventDefault();
      deckRedo();
    }
  });
}

/* ------------------------------------------------------------------- Envíos */
async function openEnvios() {
  if (!isEditor()) {
    showError("La configuración de envíos es exclusiva de los editores.");
    return;
  }
  showView("envios");
  try {
    const data = await api("/api/correos");
    enviosState.correos = data.correos || {global: {}, grupos: []};
    enviosState.secciones = data.secciones || [];
    enviosState.scenarios = data.scenarios || [];
    enviosState.artefactos = data.artefactos || {};
    enviosState.estado = data.estado || {};
    enviosState.dirty = false;
    renderEnvios();
  } catch (error) {
    showError(error.message);
    showView("carga");
  }
}

function enviosMarkDirty() {
  enviosState.dirty = true;
  enviosSetStatus();
}

function enviosSetStatus() {
  const node = document.getElementById("envios-status");
  if (!node) return;
  const estado = enviosState.estado || {};
  const glob = (enviosState.correos && enviosState.correos.global) || {};
  const parts = [];
  if (enviosState.dirty) parts.push("Cambios sin guardar");
  if (estado.version_autorizada) {
    parts.push(`PPT autorizado: ${estado.version_autorizada}`);
  } else {
    parts.push("Sin PPT autorizado");
  }
  if (glob.modo_prueba) parts.push("Modo prueba");
  node.textContent = parts.join(" · ");
}

function enviosSplitEmails(value) {
  return String(value || "")
    .split(/[,;\n]+/)
    .map((item) => item.trim())
    .filter(Boolean);
}

function enviosField(label, type, value) {
  const wrapper = el("label", "envios-field");
  wrapper.appendChild(el("span", "envios-field-label", label));
  const input = document.createElement("input");
  input.type = type || "text";
  if (type === "checkbox") input.checked = Boolean(value);
  else input.value = value === undefined || value === null ? "" : value;
  wrapper.appendChild(input);
  return { wrapper, input };
}

function enviosTextarea(label, value) {
  const wrapper = el("label", "envios-field envios-field--wide");
  wrapper.appendChild(el("span", "envios-field-label", label));
  const area = document.createElement("textarea");
  area.rows = 2;
  area.value = Array.isArray(value) ? value.join(", ") : value || "";
  wrapper.appendChild(area);
  return { wrapper, area };
}

function enviosSelect(label, options, value) {
  const wrapper = el("label", "envios-field");
  wrapper.appendChild(el("span", "envios-field-label", label));
  const select = document.createElement("select");
  options.forEach((item) => {
    const option = document.createElement("option");
    if (typeof item === "string") {
      option.value = item;
      option.textContent = item;
    } else {
      option.value = item.value;
      option.textContent = item.label;
    }
    select.appendChild(option);
  });
  select.value = value === undefined || value === null ? "" : String(value);
  wrapper.appendChild(select);
  return { wrapper, select };
}

function renderEnvios() {
  applyEnviosRole();
  renderEnviosGlobal();
  renderEnviosGroups();
  enviosSetStatus();
}

function applyEnviosRole() {
  const editor = isEditor();
  [
    "btn-envios-save",
    "btn-envios-test",
    "btn-envios-send",
    "btn-envios-add-group",
  ].forEach((id) => {
    const button = document.getElementById(id);
    if (button) button.hidden = !editor;
  });
}

function renderEnviosGlobal() {
  const container = document.getElementById("envios-global");
  if (!container) return;
  container.innerHTML = "";
  const glob = (enviosState.correos && enviosState.correos.global) || {};
  const editor = isEditor();

  const mode = enviosField("Modo prueba", "checkbox", glob.modo_prueba);
  mode.input.disabled = !editor;
  mode.input.addEventListener("change", () => {
    glob.modo_prueba = mode.input.checked;
    enviosMarkDirty();
  });
  container.appendChild(mode.wrapper);

  const test = enviosField("Correo de prueba", "email", glob.correo_prueba);
  test.input.disabled = !editor;
  test.input.addEventListener("input", () => {
    glob.correo_prueba = test.input.value.trim();
    enviosMarkDirty();
  });
  container.appendChild(test.wrapper);

  const sender = enviosField("Remitente", "email", glob.remitente);
  sender.input.disabled = !editor;
  sender.input.addEventListener("input", () => {
    glob.remitente = sender.input.value.trim();
    enviosMarkDirty();
  });
  container.appendChild(sender.wrapper);

  const channel = enviosField(
    "Canal de correo DSS",
    "text",
    glob.canal_correo || "mail-reportes"
  );
  channel.input.disabled = !editor;
  channel.input.addEventListener("input", () => {
    glob.canal_correo = channel.input.value.trim();
    enviosMarkDirty();
  });
  container.appendChild(channel.wrapper);

  const link = enviosField("Enlace al visor", "url", glob.link_viewer);
  link.input.disabled = !editor;
  link.input.addEventListener("input", () => {
    glob.link_viewer = link.input.value.trim();
    enviosMarkDirty();
  });
  container.appendChild(link.wrapper);
}

function renderEnviosGroups() {
  const container = document.getElementById("envios-groups");
  if (!container) return;
  container.innerHTML = "";
  const groups = (enviosState.correos && enviosState.correos.grupos) || [];
  if (!groups.length) {
    container.appendChild(
      el("p", "envios-empty", "No hay grupos configurados. Es posible añadir uno para comenzar.")
    );
    return;
  }
  const editor = isEditor();
  groups.forEach((group, index) => {
    container.appendChild(renderEnviosGroup(group, index, editor));
  });
}

function renderEnviosGroup(group, index, editor) {
  const card = el("article", "envios-group");
  const head = el("div", "envios-group-head");

  const title = el("div", "envios-group-title");
  const name = enviosField("Nombre del grupo", "text", group.nombre);
  name.input.disabled = !editor;
  name.input.addEventListener("input", () => {
    group.nombre = name.input.value;
    enviosMarkDirty();
  });
  title.appendChild(name.wrapper);
  head.appendChild(title);

  const flags = el("div", "envios-group-flags");
  const active = enviosField("Activo", "checkbox", group.activo);
  active.input.disabled = !editor;
  active.input.addEventListener("change", () => {
    group.activo = active.input.checked;
    enviosMarkDirty();
  });
  flags.appendChild(active.wrapper);

  const linkFlag = enviosField("Incluir link", "checkbox", group.link_viewer);
  linkFlag.input.disabled = !editor;
  linkFlag.input.addEventListener("change", () => {
    group.link_viewer = linkFlag.input.checked;
    enviosMarkDirty();
  });
  flags.appendChild(linkFlag.wrapper);
  head.appendChild(flags);

  if (editor) {
    const remove = el("button", "btn btn--ghost btn--sm", "Eliminar");
    remove.type = "button";
    remove.addEventListener("click", () => {
      const groups = enviosState.correos.grupos || [];
      groups.splice(index, 1);
      enviosMarkDirty();
      renderEnviosGroups();
    });
    head.appendChild(remove);
  }
  card.appendChild(head);

  const grid = el("div", "envios-group-grid");

  const scenarioOptions = enviosState.scenarios.map((item) => ({
    value: item.id,
    label: item.nombre,
  }));
  const scenario = enviosSelect(
    "Escenario / cadencia",
    scenarioOptions,
    group.scenario
  );
  scenario.select.disabled = !editor;
  scenario.select.addEventListener("change", () => {
    group.scenario = scenario.select.value;
    enviosMarkDirty();
  });
  grid.appendChild(scenario.wrapper);

  const sectionOptions = [{ value: "consolidado", label: "Consolidado" }].concat(
    enviosState.secciones.map((item) => ({
      value: item.seccion_id,
      label: item.nombre || item.seccion_id,
    }))
  );
  const section = enviosSelect(
    "Sección",
    sectionOptions,
    group.seccion_id || "consolidado"
  );
  section.select.disabled = !editor;
  section.select.addEventListener("change", () => {
    group.seccion_id = section.select.value;
    enviosMarkDirty();
  });
  grid.appendChild(section.wrapper);

  const subject = enviosField("Asunto", "text", group.asunto);
  subject.input.disabled = !editor;
  subject.input.addEventListener("input", () => {
    group.asunto = subject.input.value;
    enviosMarkDirty();
  });
  grid.appendChild(subject.wrapper);

  [
    ["to", "Para (to)"],
    ["cc", "Copia (cc)"],
    ["bcc", "Copia oculta (bcc)"],
  ].forEach(([key, label]) => {
    const area = enviosTextarea(label, group[key]);
    area.area.disabled = !editor;
    area.area.placeholder = "correo1@dominio.com, correo2@dominio.com";
    area.area.addEventListener("input", () => {
      group[key] = enviosSplitEmails(area.area.value);
      enviosMarkDirty();
    });
    grid.appendChild(area.wrapper);
  });

  const artifacts = el("div", "envios-field envios-field--wide");
  artifacts.appendChild(el("span", "envios-field-label", "Adjuntos"));
  const artifactList = el("div", "envios-artifacts");
  Object.entries(enviosState.artefactos).forEach(([key, label]) => {
    const option = enviosField(label, "checkbox", (group.adjuntos || []).includes(key));
    option.input.disabled = !editor;
    option.input.addEventListener("change", () => {
      const selected = new Set(group.adjuntos || []);
      if (option.input.checked) selected.add(key);
      else selected.delete(key);
      group.adjuntos = Array.from(selected);
      enviosMarkDirty();
    });
    artifactList.appendChild(option.wrapper);
  });
  artifacts.appendChild(artifactList);
  grid.appendChild(artifacts);

  card.appendChild(grid);
  return card;
}

function addEnviosGroup() {
  if (!isEditor()) return;
  if (!enviosState.correos) return;
  if (!Array.isArray(enviosState.correos.grupos)) enviosState.correos.grupos = [];
  const first = enviosState.scenarios[0];
  enviosState.correos.grupos.push({
    id: `g_${Date.now()}`,
    scenario: first ? first.id : "sc_excel",
    seccion_id: "consolidado",
    nombre: "Nuevo grupo",
    to: [],
    cc: [],
    bcc: [],
    adjuntos: ["excel_consolidado"],
    link_viewer: true,
    asunto: "Reporte de Incidentes",
    activo: false,
  });
  enviosMarkDirty();
  renderEnviosGroups();
}

async function saveEnvios() {
  if (!isEditor() || !enviosState.correos) return;
  try {
    const data = await api("/api/correos", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(enviosState.correos),
    });
    enviosState.correos = data.correos || enviosState.correos;
    enviosState.dirty = false;
    renderEnvios();
    showModal({
      title: "Configuración guardada",
      body: "Los grupos de envío se actualizaron correctamente.",
      actions: [{label: "Cerrar", className: "btn--danger", onClick: closeModal}],
    });
  } catch (error) {
    showError(error.message);
  }
}

async function sendEnviosTest() {
  if (!isEditor() || !enviosState.correos) return;
  try {
    const data = await api("/api/correos/test", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({global: enviosState.correos.global}),
    });
    showModal({
      title: "Prueba enviada",
      body: `Se envió el correo de prueba a: ${(data.to || []).join(", ")}`,
      actions: [{label: "Cerrar", className: "btn--danger", onClick: closeModal}],
    });
  } catch (error) {
    showError(error.message);
  }
}

function enviosResultText(data) {
  const results = (data && data.results) || [];
  if (!results.length) {
    return data && data.message === "sin_destinatarios"
      ? "No hay grupos activos con destinatarios para enviar."
      : "No se realizaron envíos.";
  }
  return results
    .map((item) => {
      let line = `${item.grupo || "Grupo"}: ${item.status}`;
      if (item.motivo) line += ` (${item.motivo})`;
      if (item.omitidos && item.omitidos.length) {
        line += ` · omitidos: ${item.omitidos.map((x) => x.tipo).join(", ")}`;
      }
      return line;
    })
    .join("\n");
}

async function sendEnvios() {
  if (!isEditor()) return;
  try {
    const data = await api("/api/send", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({correos: enviosState.correos}),
    });
    showModal({
      title: "Resultado del envío",
      body: enviosResultText(data),
      actions: [{label: "Cerrar", className: "btn--danger", onClick: closeModal}],
    });
  } catch (error) {
    showError(error.message);
  }
}

function bindEnviosShell() {
  const nav = document.querySelector('[data-nav="envios"]');
  if (nav) nav.addEventListener("click", () => openEnvios());
  const save = document.getElementById("btn-envios-save");
  if (save) save.addEventListener("click", saveEnvios);
  const test = document.getElementById("btn-envios-test");
  if (test) test.addEventListener("click", sendEnviosTest);
  const send = document.getElementById("btn-envios-send");
  if (send) send.addEventListener("click", sendEnvios);
  const add = document.getElementById("btn-envios-add-group");
  if (add) add.addEventListener("click", addEnviosGroup);
}

/* -------------------------------------------------------------------- Init */
function bindShell() {
  const sidebar = document.getElementById("sidebar");
  const sidebarToggle = document.getElementById("sidebar-toggle");
  const syncSidebarToggle = () => {
    const collapsed = sidebar.classList.contains("is-collapsed");
    sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
    const label = collapsed ? "Mostrar menú" : "Ocultar menú";
    sidebarToggle.setAttribute("aria-label", label);
    sidebarToggle.title = label;
  };
  sidebarToggle.addEventListener("click", () => {
    sidebar.classList.toggle("is-collapsed");
    syncSidebarToggle();
  });
  syncSidebarToggle();
  document.getElementById("btn-execute-all").addEventListener("click", onExecuteAll);
  document.getElementById("modal-overlay").addEventListener("click", (event) => {
    if (event.target.id === "modal-overlay" && document.getElementById("modal-actions").children.length > 0) {
      closeModal();
    }
  });

  const cargaNav = document.querySelector('[data-nav="carga"]');
  if (cargaNav) {
    cargaNav.addEventListener("click", () => showView("carga"));
  }
  document.getElementById("btn-gestion-reportes").addEventListener("click", () => {
    showView("carga");
  });
  document.getElementById("btn-save-dashboard").addEventListener("click", saveDashboard);
  document.getElementById("btn-add-chart").addEventListener("click", openAddChart);

  const search = document.getElementById("table-search");
  let searchTimer = null;
  search.addEventListener("input", () => {
    dashState.filters.search = search.value.trim();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      refreshDashboardData();
    }, 350);
  });

  document.getElementById("table-page-size").addEventListener("change", (event) => {
    dashState.table.page_size = Number(event.target.value) || 25;
    loadTable(1).catch((error) => showError(error.message));
  });
  document.getElementById("table-prev").addEventListener("click", () => {
    if (dashState.table.page > 1) {
      loadTable(dashState.table.page - 1).catch((error) => showError(error.message));
    }
  });
  document.getElementById("table-next").addEventListener("click", () => {
    if (dashState.table.page < dashState.table.pages) {
      loadTable(dashState.table.page + 1).catch((error) => showError(error.message));
    }
  });
}

let panelInitialized = false;

async function initPanel() {
  if (panelInitialized) return;
  panelInitialized = true;
  setDate();
  bindShell();
  bindDeckShell();
  bindEnviosShell();
  try {
    await loadSections();
  } catch (error) {
    showError(error.message);
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initPanel);
} else {
  initPanel();
}
