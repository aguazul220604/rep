/* Sección "Gestión de reportes" de la Standard webapp de Reporte de Incidentes. */

const state = {
  role: "viewer",
  secciones: [],
  gate: { datasets: [], secciones: {}, error: null },
  busy: false,
  view: "dashboard",
  viewRid: null,
  processWatchTimer: null,
};

const POLL_MS = 2000;
const POLL_MAX_ATTEMPTS = 450;
const GRID_COLUMNS = 12;
const GRID_ROW_HEIGHT = 64;
const DASH_REFRESH_MS = 30000;

const dashState = {
  rid: null,
  dashboard: null,
  datasets: [],
  columnsByDataset: {},
  studioDataset: null,
  columns: [],
  selectedColumns: null,
  search: "",
  chartEditId: null,
  filters: { values: {}, dates: {} },
  filtersByDataset: {},
  filterDefs: [],
  filtersTimer: null,
  table: { page: 1, page_size: 25, sort: null, dir: "asc", total: 0, pages: 1 },
  dirty: false,
  renderToken: 0,
  activePageId: null,
  studioOpen: false,
  selectedWidgetId: null,
  inspectorTab: "datos",
  history: [],
  future: [],
  crossFilter: {},
  refreshTimer: null,
  lastVersion: null,
};

const DASHBOARD_THEME_DEFAULTS = {
  fondo: "#001114",
  superficie: "#04191F",
  texto: "#FFFFFF",
  acento: "#F2133C",
};

const enviosState = {
  correos: null,
  secciones: [],
  scenarios: [],
  artefactos: {},
  estado: {},
  autorizados: {},
  tags: [],
  canalCorreo: {canales: null, override: "", resuelto: "", error: ""},
  dirty: false,
  saving: false,
  sending: false,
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

function showError(message) {
  showModal({
    title: "No se pudo completar la acción",
    body: message,
    actions: [{ label: "Cerrar", className: "btn--danger", onClick: closeModal }],
  });
}

/* ----------------------------------------------------------------- Sección */
async function loadGateSources() {
  if (!isEditor()) {
    state.gate = { datasets: [], secciones: {}, error: null };
    return;
  }
  try {
    const data = await api("/api/gate-sources");
    state.gate = {
      datasets: data.datasets || [],
      secciones: data.secciones || {},
      error: null,
    };
  } catch (error) {
    state.gate = { datasets: [], secciones: {}, error: error.message };
  }
}

function gateInfo(rid) {
  const gate = state.gate || {};
  return (gate.secciones && gate.secciones[rid]) || {};
}

function gateEffectiveDataset(rid) {
  const section = sectionById(rid);
  const info = gateInfo(rid);
  const saved =
    (section &&
      (section.dataset_gate ||
        (section.source === "datagate" && section.file_name))) ||
    info.seleccionado;
  if (saved) return saved;
  return (info.auto && info.auto.name) || null;
}

function gateOptions(rid) {
  const info = gateInfo(rid);
  const section = sectionById(rid);
  const names = [];
  const add = (name) => {
    if (name && !names.includes(name)) names.push(name);
  };
  add(info.seleccionado);
  add(section && section.dataset_gate);
  add(section && section.source === "datagate" && section.file_name);
  add(info.auto && info.auto.name);
  (info.coincidencias || []).forEach((item) => add(item.name));
  ((state.gate && state.gate.datasets) || []).forEach((item) => add(item.name));
  return names.map((name) => ({
    name,
    auto: Boolean(info.auto && info.auto.name === name),
  }));
}

async function loadSections() {
  const data = await api("/api/sections");
  state.role = data.role || state.role;
  state.secciones = data.secciones || [];
  await loadGateSources();
  const manager = document.getElementById("report-manager");
  if (manager) manager.hidden = !isEditor();
  renderNavReports();
  renderGrid();
  updateFooterButton();
  const enviosNav = document.querySelector('[data-nav="envios"]');
  if (enviosNav) enviosNav.hidden = !isEditor();
  watchProcessingSections();
}

function watchProcessingSections() {
  if (state.processWatchTimer) {
    clearTimeout(state.processWatchTimer);
    state.processWatchTimer = null;
  }
  if (!isEditor()) return;
  const rids = state.secciones
    .filter((section) => section.estado === "procesando")
    .map((section) => section.seccion_id);
  if (!rids.length) return;
  state.processWatchTimer = setTimeout(() => {
    state.processWatchTimer = null;
    reconcileProcessingSections(rids);
  }, POLL_MS);
}

async function reconcileProcessingSections(rids) {
  if (state.busy) {
    watchProcessingSections();
    return;
  }
  let changed = false;
  for (const rid of rids) {
    const section = sectionById(rid);
    if (!section || section.estado !== "procesando") continue;
    try {
      const estado = await api(`/api/status/${rid}`);
      if (estado && estado.status && estado.status !== "procesando") {
        applyEstado(rid, estado);
        changed = true;
      }
    } catch (error) {
      // Se reintenta en el siguiente ciclo.
    }
  }
  if (changed) {
    await loadSections();
    maybeRefreshDashboard();
  } else {
    watchProcessingSections();
  }
}

function sectionById(rid) {
  return state.secciones.find((section) => section.seccion_id === rid);
}

function sectionLabel(rid) {
  const section = sectionById(rid);
  return (section && section.nombre) || rid;
}

function datasetById(rid) {
  return dashState.datasets.find((item) => item.seccion_id === rid) || null;
}

function datasetLabel(rid) {
  const dataset = datasetById(rid);
  return (dataset && (dataset.nombre || dataset.seccion_id)) || rid || "—";
}

function datasetColumns(rid) {
  if (!rid) return [];
  if (!dashState.columnsByDataset[rid]) dashState.columnsByDataset[rid] = [];
  return dashState.columnsByDataset[rid];
}

function storeDatasetColumns(rid, columns) {
  if (!rid) return;
  dashState.columnsByDataset[rid] = Array.isArray(columns) ? columns : [];
}

function readyDatasets() {
  return dashState.datasets.filter(
    (item) => item.estado === "listo" && item.activo !== false
  );
}

function firstReadyDataset() {
  const ready = readyDatasets();
  return ready.length ? ready[0].seccion_id : null;
}

function fallbackDataset() {
  return firstReadyDataset() || (dashState.datasets[0] || {}).seccion_id || null;
}

function datasetFilters(rid) {
  if (!rid) return { values: {}, dates: {} };
  if (!dashState.filtersByDataset[rid]) {
    dashState.filtersByDataset[rid] = { values: {}, dates: {} };
  }
  return dashState.filtersByDataset[rid];
}

function crossFilterFor(rid) {
  if (!rid) return { values: {} };
  if (!dashState.crossFilter[rid]) dashState.crossFilter[rid] = { values: {} };
  return dashState.crossFilter[rid];
}

function datasetFilterPayload(rid) {
  const filters = datasetFilters(rid);
  const cross = crossFilterFor(rid);
  return {
    values: Object.assign({}, filters.values, cross.values),
    dates: Object.assign({}, filters.dates),
  };
}

function activeFiltersPayload() {
  const result = {};
  const ids = new Set([
    ...Object.keys(dashState.filtersByDataset || {}),
    ...Object.keys(dashState.crossFilter || {}),
  ]);
  ids.forEach((rid) => {
    const payload = datasetFilterPayload(rid);
    if (
      Object.keys(payload.values).length ||
      Object.keys(payload.dates).length
    ) {
      result[rid] = payload;
    }
  });
  return result;
}

function syncColumnsFor(rid) {
  const columns = datasetColumns(rid);
  const changed = dashState.columns !== columns;
  dashState.columns = columns;
  if (changed) {
    dashState.selectedColumns = null;
  }
  return changed;
}

function currentStudioDataset(widget) {
  if (widget && isDataWidget(widget) && widget.dataset) return widget.dataset;
  return (
    dashState.studioDataset ||
    dashState.rid ||
    fallbackDataset()
  );
}

function syncStudioColumns(widget) {
  return syncColumnsFor(currentStudioDataset(widget));
}

function applyEstado(rid, estado) {
  const section = sectionById(rid);
  if (!section) return;
  if (estado.status) section.estado = estado.status;
  if ("file_name" in estado) section.file_name = estado.file_name;
  if ("dataset_gate" in estado) section.dataset_gate = estado.dataset_gate;
  if ("source" in estado) section.source = estado.source;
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
  if (!container) return;
  container.innerHTML = "";
  state.secciones
    .filter((section) => section.activo !== false)
    .forEach((section) => {
      const button = el("button", "nav-item", section.nombre || section.seccion_id);
      button.type = "button";
      button.dataset.nav = section.seccion_id;
      button.title = section.nombre || section.seccion_id;
      button.addEventListener("click", () => {
        openDashboard(section.seccion_id).catch((error) =>
          showError(error.message)
        );
      });
      container.appendChild(button);
    });
}

function statusText(section) {
  const effective = gateEffectiveDataset(section.seccion_id);
  switch (section.estado) {
    case "sin_archivo":
      return effective
        ? `Dataset detectado: ${effective}`
        : "Sin dataset aprobado seleccionado.";
    case "cargado":
      return (
        section.dataset_gate ||
        section.file_name ||
        "Dataset de Data Gate listo para ejecutar"
      );
    case "procesando":
      return section.dataset_gate || section.file_name
        ? `Procesando ${section.dataset_gate || section.file_name}`
        : "Procesando…";
    case "listo":
      return section.dataset_gate || section.file_name || "Dataset procesado";
    case "error":
      return section.message || "Ocurrió un error en el procesamiento";
    case "pendiente_seleccion":
      return effective
        ? `Selección pendiente. Dataset detectado: ${effective}`
        : "Selecciona el dataset aprobado para procesar.";
    default:
      return "Sin dataset aprobado seleccionado.";
  }
}

function actionFor(section) {
  const editor = isEditor();
  if (section.activo === false) {
    return { label: "Inactivo", disabled: true, danger: false };
  }
  switch (section.estado) {
    case "sin_archivo":
      return {
        label: "Ejecutar proceso",
        disabled: !editor || !gateEffectiveDataset(section.seccion_id),
        danger: false,
      };
    case "cargado":
      return { label: "Ejecutar proceso", disabled: !editor, danger: false };
    case "procesando":
      return { label: "Procesando…", disabled: true, danger: false };
    case "listo":
      return null;
    case "error":
      return { label: "Reintentar", disabled: !editor, danger: false };
    case "pendiente_seleccion":
      return {
        label: "Confirmar y procesar",
        disabled: !editor || gateOptions(section.seccion_id).length === 0,
        danger: false,
      };
    default:
      return { label: "Ejecutar proceso", disabled: true, danger: false };
  }
}

function buildGatePicker(section, { large = false } = {}) {
  const wrap = el(
    "div",
    `gate-picker${large ? " gate-picker--lg" : ""}`
  );
  const options = gateOptions(section.seccion_id);
  const current = gateEffectiveDataset(section.seccion_id) || "";
  wrap.appendChild(
    el("span", "gate-picker-label", "Dataset aprobado en Data Gate")
  );

  if (!isEditor()) {
    wrap.appendChild(
      el(
        "span",
        "gate-picker-note",
        current || "Sin dataset aprobado seleccionado."
      )
    );
    return wrap;
  }

  const select = document.createElement("select");
  select.id = `gate-select-${section.seccion_id}`;
  select.className = "gate-picker-select";
  const editable =
    section.activo !== false && section.estado !== "procesando";
  select.disabled = !editable || options.length === 0;
  if (options.length === 0) {
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent =
      state.gate && state.gate.error
        ? "Data Gate no disponible"
        : "Sin datasets aprobados";
    select.appendChild(empty);
  } else {
    options.forEach((option) => {
      const node = document.createElement("option");
      node.value = option.name;
      node.textContent = option.auto
        ? `${option.name} (detectado)`
        : option.name;
      if (option.name === current) node.selected = true;
      select.appendChild(node);
    });
    if (!current && options[0]) select.value = options[0].name;
  }
  if (editable && options.length > 0) {
    select.addEventListener("change", () => {
      onGateSelectChange(section.seccion_id, select);
    });
  }
  wrap.appendChild(select);

  let noteText = "Solo se muestran datasets dg_* aterrizados en Landing Zone (hdfs_work).";
  if (state.gate && state.gate.error) {
    noteText = state.gate.error;
  } else if (options.length === 0) {
    noteText = "Sube el archivo en Data Gate y espera su aprobación y landing.";
  }
  wrap.appendChild(el("span", "gate-picker-note", noteText));
  return wrap;
}

function promptDatasetChange(rid, dataset) {
  return new Promise((resolve) => {
    const current = gateEffectiveDataset(rid) || "el dataset actual";
    showModal({
      title: "Cambiar dataset del reporte",
      html: true,
      body: `<p>Se procesará el dataset <strong>${escapeAttr(
        dataset
      )}</strong> para <strong>${escapeAttr(
        sectionLabel(rid)
      )}</strong>.</p><p>Esto reemplazará los datos activos (actual: ${escapeAttr(
        current
      )}).</p>`,
      actions: [
        {
          label: "Cancelar",
          className: "btn--ghost",
          onClick: () => {
            closeModal();
            resolve(false);
          },
        },
        {
          label: "Confirmar y procesar",
          className: "btn--danger",
          onClick: () => {
            closeModal();
            resolve(true);
          },
        },
      ],
    });
  });
}

async function onGateSelectChange(rid, select) {
  const section = sectionById(rid);
  if (!section || state.busy || !select) return;
  const dataset = select.value;
  if (!dataset) return;
  if (section.estado === "pendiente_seleccion") return;
  const info = gateInfo(rid);
  const current =
    section.dataset_gate ||
    (info && info.seleccionado) ||
    (info && info.auto && info.auto.name) ||
    "";
  if (dataset === current) return;
  const confirmed = await promptDatasetChange(rid, dataset);
  if (!confirmed) {
    renderGrid();
    return;
  }
  await confirmDatasetProcess(rid, dataset);
}

function confirmPendingSelection(section) {
  const rid = section.seccion_id;
  const select = document.getElementById(`gate-select-${rid}`);
  const dataset = (select && select.value) || gateEffectiveDataset(rid);
  if (!dataset) {
    showError(
      "No hay un dataset aprobado de Data Gate disponible para este reporte."
    );
    return;
  }
  promptDatasetChange(rid, dataset).then((confirmed) => {
    if (confirmed) confirmDatasetProcess(rid, dataset);
    else renderGrid();
  });
}

async function confirmDatasetProcess(rid, dataset) {
  if (state.busy) return;
  state.busy = true;
  renderGrid();
  updateFooterButton();
  showProcessModal(rid);
  try {
    await api(`/api/gate-select/${rid}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ dataset, confirm: true }),
    });
    const final = await pollUntilDone(rid);
    closeModal();
    await loadSections();
    if (final && final.status === "error") {
      showError(final.message || `El proceso de ${rid} falló.`);
    }
    maybeRefreshDashboard();
  } catch (error) {
    closeModal();
    showError(error.message);
    await loadSections();
  } finally {
    state.busy = false;
    renderGrid();
    updateFooterButton();
  }
}

function resetSection(section) {
  if (state.busy || !isEditor()) return;
  const rid = section.seccion_id;
  showModal({
    title: "Reiniciar reporte",
    html: true,
    body: `<p>Se limpiará el estado y la selección de <strong>${escapeAttr(
      section.nombre || rid
    )}</strong>.</p><p>El procesamiento automático quedará en pausa hasta que confirmes un dataset.</p>`,
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Reiniciar",
        className: "btn--danger",
        onClick: async () => {
          closeModal();
          if (state.busy) return;
          state.busy = true;
          renderGrid();
          updateFooterButton();
          try {
            await api(`/api/reset/${rid}`, { method: "POST" });
          } catch (error) {
            showError(error.message);
          } finally {
            state.busy = false;
            await loadSections();
          }
        },
      },
    ],
  });
}

function buildSectionAction(section) {
  const action = actionFor(section);
  if (!action) return null;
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
  if (!grid) return;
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

    card.appendChild(buildGatePicker(section));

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
      const actionButton = buildSectionAction(section);
      if (actionButton) actions.appendChild(actionButton);
      const resetButton = el("button", "btn btn--ghost btn--sm", "Reiniciar");
      resetButton.type = "button";
      resetButton.disabled = state.busy || section.estado === "procesando";
      resetButton.addEventListener("click", () => resetSection(section));
      actions.appendChild(resetButton);
      if (actions.children.length) card.appendChild(actions);
    }

    grid.appendChild(card);
  });
}

/* --------------------------------------------------------------- Operaciones */
function onCardAction(section) {
  if (section.estado === "pendiente_seleccion") {
    confirmPendingSelection(section);
    return;
  }
  if (section.estado === "listo") {
    openDashboard(section.seccion_id);
    return;
  }
  runExecute(section.seccion_id);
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
    maybeRefreshDashboard();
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
      (section.estado === "cargado" ||
        section.estado === "error" ||
        (section.estado === "sin_archivo" &&
          Boolean(gateEffectiveDataset(section.seccion_id))))
  );
}

function updateFooterButton() {
  const button = document.getElementById("btn-execute-all");
  const eligibles = eligibleForExecution();

  button.classList.remove("btn--danger");
  button.textContent = "Ejecutar todos los procesos";
  button.disabled = !isEditor() || state.busy || eligibles.length === 0;

  const resetButton = document.getElementById("btn-reset-all");
  if (resetButton) {
    resetButton.hidden = !isEditor();
    resetButton.disabled = !isEditor() || state.busy || !state.secciones.length;
  }

  const dashboardButton = document.getElementById("btn-open-dashboard");
  if (dashboardButton) {
    const hayListos = state.secciones.some(
      (section) => section.activo !== false && section.estado === "listo"
    );
    dashboardButton.disabled = !isEditor() || state.busy || !hayListos;
  }
}

async function onExecuteAll() {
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
      body: "No hay secciones con dataset aprobado de Data Gate y receta disponible.",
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

function onResetAll() {
  if (state.busy || !isEditor()) return;
  showModal({
    title: "Reiniciar los procesos",
    body:
      "Se limpiarán el estado y la selección de todas las secciones. " +
      "Cada reporte quedará pendiente de selección y el procesamiento " +
      "automático se pausará hasta que confirmes un dataset. " +
      "Los jobs activos en Dataiku no se cancelan.",
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Reiniciar",
        className: "btn--danger",
        onClick: () => {
          closeModal();
          forceResetAll();
        },
      },
    ],
  });
}

async function forceResetAll() {
  if (state.busy || !isEditor()) return;
  state.busy = true;
  updateFooterButton();
  try {
    await api("/api/reset-all", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force: true }),
    });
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
  if (!isEditor() && name !== "dashboard") return;
  const dashboardView = document.getElementById("view-dashboard");
  const deckView = document.getElementById("view-presentacion");
  const enviosView = document.getElementById("view-envios");
  const slidesView = document.getElementById("view-slides");
  if (dashboardView) dashboardView.hidden = name !== "dashboard";
  if (deckView) deckView.hidden = name !== "presentacion";
  if (enviosView) enviosView.hidden = name !== "envios";
  if (slidesView) slidesView.hidden = name !== "slides";
  if (name !== "dashboard") stopDashboardRefresh();
  document.querySelectorAll(".sidebar-nav .nav-item").forEach((button) => {
    const nav = button.dataset.nav;
    let active = false;
    if (name === "dashboard") active = nav === "dashboard";
    else if (name === "presentacion") active = nav === "diapositivas";
    else if (name === "slides") active = nav === "slides";
    else if (name === "envios") active = nav === "envios";
    button.classList.toggle("nav-item--active", active);
  });
  state.view = name;
}

function activePage() {
  if (!dashState.dashboard || !Array.isArray(dashState.dashboard.pages)) {
    return null;
  }
  const pages = dashState.dashboard.pages;
  if (!pages.length) {
    pages.push({ id: "p1", titulo: "Resumen", widgets: [] });
  }
  let page = pages.find((item) => item.id === dashState.activePageId);
  if (!page) {
    page = pages[0];
    dashState.activePageId = page.id;
  }
  if (!Array.isArray(page.widgets)) page.widgets = [];
  return page;
}

function dashboardWidgets() {
  const page = activePage();
  return page ? page.widgets : [];
}

function widgetById(id) {
  return dashboardWidgets().find((widget) => widget.id === id);
}

function isStaticWidget(widget) {
  return (
    widget &&
    ["text", "title", "divider", "shape"].indexOf(widget.tipo) >= 0
  );
}

function isDataWidget(widget) {
  return (
    widget &&
    ["chart", "kpi", "table", "insights"].indexOf(widget.tipo) >= 0
  );
}

function uniqueWidgetId() {
  return (
    "w" +
    Date.now().toString(36) +
    Math.random().toString(36).slice(2, 6)
  );
}

function applyGridStyle(node, grid) {
  node.style.gridColumn = `${grid.x + 1} / span ${grid.w}`;
  node.style.gridRow = `${grid.y + 1} / span ${grid.h}`;
}

function dashboardHexToRgb(value) {
  const match = /^#([0-9a-f]{6})$/i.exec(String(value || "").trim());
  if (!match) return null;
  const num = parseInt(match[1], 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function dashboardMixHex(primary, secondary, primaryWeight) {
  const first =
    dashboardHexToRgb(primary) || dashboardHexToRgb(DASHBOARD_THEME_DEFAULTS.texto);
  const second =
    dashboardHexToRgb(secondary) || dashboardHexToRgb(DASHBOARD_THEME_DEFAULTS.fondo);
  const weight = Math.max(0, Math.min(1, Number(primaryWeight)));
  const rgb = first.map((channel, index) =>
    Math.round(channel * weight + second[index] * (1 - weight))
  );
  return (
    "#" +
    rgb.map((channel) => channel.toString(16).padStart(2, "0")).join("").toUpperCase()
  );
}

function dashboardRgba(hex, alpha) {
  const rgb = dashboardHexToRgb(hex);
  if (!rgb) return `rgba(255, 255, 255, ${alpha})`;
  return `rgba(${rgb[0]}, ${rgb[1]}, ${rgb[2]}, ${alpha})`;
}

function dashboardRelativeLuminance(hex) {
  const rgb = dashboardHexToRgb(hex);
  if (!rgb) return 0;
  const channels = rgb.map((channel) => {
    const value = channel / 255;
    return value <= 0.03928
      ? value / 12.92
      : Math.pow((value + 0.055) / 1.055, 2.4);
  });
  return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2];
}

function dashboardTheme() {
  const saved = (dashState.dashboard && dashState.dashboard.tema) || {};
  const theme = {};
  Object.keys(DASHBOARD_THEME_DEFAULTS).forEach((key) => {
    theme[key] = dashboardHexToRgb(saved[key])
      ? String(saved[key]).toUpperCase()
      : DASHBOARD_THEME_DEFAULTS[key];
  });
  return theme;
}

function dashboardThemeIsCustom(theme) {
  return Object.keys(DASHBOARD_THEME_DEFAULTS).some(
    (key) => theme[key] !== DASHBOARD_THEME_DEFAULTS[key]
  );
}

function applyDashboardTheme() {
  const node = document.querySelector("#studio-overlay .studio-canvas-wrap");
  if (!node) return;
  const theme = dashboardTheme();
  const keys = ["--dash-fondo", "--dash-superficie", "--dash-texto", "--dash-acento"];
  if (!dashboardThemeIsCustom(theme)) {
    node.removeAttribute("data-dash-theme");
    keys.forEach((key) => node.style.removeProperty(key));
    return;
  }
  node.setAttribute("data-dash-theme", "1");
  node.style.setProperty("--dash-fondo", theme.fondo);
  node.style.setProperty("--dash-superficie", theme.superficie);
  node.style.setProperty("--dash-texto", theme.texto);
  node.style.setProperty("--dash-acento", theme.acento);
}

function applyDashboardFigureTheme(figure) {
  if (!figure) return figure;
  const theme = dashboardTheme();
  const light = dashboardRelativeLuminance(theme.superficie) > 0.4;
  const muted = dashboardMixHex(theme.texto, theme.superficie, 0.68);
  const grid = dashboardRgba(theme.texto, light ? 0.14 : 0.1);
  const line = dashboardRgba(theme.texto, light ? 0.32 : 0.22);
  const layout = JSON.parse(JSON.stringify(figure.layout || {}));
  layout.paper_bgcolor = "rgba(0,0,0,0)";
  layout.plot_bgcolor = "rgba(0,0,0,0)";
  layout.font = Object.assign({}, layout.font || {}, { color: theme.texto });
  if (layout.title) {
    const title = Object.assign({}, layout.title);
    title.font = Object.assign({}, title.font || {}, { color: theme.texto });
    if (typeof title.text === "string") {
      title.text = title.text
        .replace(/#9BB8BD/gi, muted)
        .replace(/#8FAEB4/gi, muted);
    }
    layout.title = title;
  }
  layout.legend = Object.assign({}, layout.legend || {}, {
    font: Object.assign(
      {},
      (layout.legend && layout.legend.font) || {},
      { color: muted }
    ),
    bgcolor: "rgba(0,0,0,0)",
  });
  layout.hoverlabel = Object.assign({}, layout.hoverlabel || {}, {
    bgcolor: theme.superficie,
    bordercolor: line,
    font: Object.assign(
      {},
      (layout.hoverlabel && layout.hoverlabel.font) || {},
      { color: theme.texto }
    ),
  });
  Object.keys(layout).forEach((key) => {
    if (!/^[xy]axis\d*$/.test(key) || !layout[key] || typeof layout[key] !== "object") {
      return;
    }
    const axis = Object.assign({}, layout[key]);
    axis.gridcolor = grid;
    axis.linecolor = line;
    axis.zerolinecolor = grid;
    axis.tickfont = Object.assign({}, axis.tickfont || {}, { color: muted });
    const title =
      axis.title && typeof axis.title === "object"
        ? axis.title
        : { text: axis.title || "" };
    axis.title = Object.assign({}, title, {
      font: Object.assign({}, title.font || {}, { color: muted }),
    });
    layout[key] = axis;
  });
  if (Array.isArray(layout.annotations)) {
    layout.annotations = layout.annotations.map((annotation) =>
      Object.assign({}, annotation, {
        font: Object.assign({}, annotation.font || {}, { color: muted }),
      })
    );
  }
  return Object.assign({}, figure, { layout });
}

async function openDashboard(datasetId) {
  dashState.rid = datasetId || null;
  dashState.dashboard = null;
  applyDashboardTheme();
  dashState.datasets = [];
  dashState.columnsByDataset = {};
  dashState.studioDataset = null;
  dashState.columns = [];
  dashState.selectedColumns = null;
  dashState.search = "";
  dashState.chartEditId = null;
  dashState.filters = { values: {}, dates: {} };
  dashState.filtersByDataset = {};
  dashState.filterDefs = [];
  dashState.table = {
    page: 1,
    page_size: 25,
    sort: null,
    dir: "asc",
    total: 0,
    pages: 1,
  };
  dashState.dirty = false;
  dashState.activePageId = null;
  dashState.studioOpen = false;
  dashState.selectedWidgetId = null;
  dashState.inspectorTab = "datos";
  dashState.history = [];
  dashState.future = [];
  dashState.crossFilter = {};
  dashState.lastVersion = null;
  const studioOverlay = document.getElementById("studio-overlay");
  if (studioOverlay) {
    studioOverlay.hidden = true;
    studioOverlay.classList.remove("is-preview", "is-readonly");
  }
  document.body.classList.remove("studio-open");
  document.getElementById("dash-report-id").textContent = "Análisis";
  const editor = isEditor();
  const editButton = document.getElementById("btn-edit-dashboard");
  if (editButton) editButton.hidden = !editor;
  const editNote = document.getElementById("dash-edit-note");
  if (editNote) editNote.hidden = !editor;
  const tableSearch = document.getElementById("table-search");
  if (tableSearch) tableSearch.value = "";
  const tablePageSize = document.getElementById("table-page-size");
  if (tablePageSize) tablePageSize.value = "25";
  showView("dashboard");
  if (editor && !state.secciones.length) {
    try {
      await loadSections();
    } catch (error) {
      showError(error.message);
    }
  }
  try {
    const [catalog, data] = await Promise.all([
      api("/api/datasets"),
      api("/api/dashboard"),
    ]);
    dashState.datasets = catalog.datasets || [];
    dashState.datasets.forEach((dataset) => {
      storeDatasetColumns(dataset.seccion_id, dataset.columns || []);
    });
    dashState.dashboard = data.dashboard;
    applyDashboardTheme();
    const preferred =
      (datasetId && datasetById(datasetId) ? datasetId : null) ||
      firstReadyDataset() ||
      fallbackDataset();
    dashState.rid = preferred;
    dashState.studioDataset = preferred;
    syncColumnsFor(preferred);
    activePage();
    if (editor && preferred && (datasetById(preferred) || {}).estado === "listo") {
      await loadTable(1);
    } else if (editor) {
      renderTable({
        rows: [],
        columns: [],
        selected: [],
        page: 1,
        pages: 1,
        total: 0,
      });
      renderColumnList();
    }
    await loadDashboardFilters();
    renderExplorer();
    if (!editor) openStudio();
    startDashboardRefresh();
  } catch (error) {
    showError(error.message);
  }
}

let dashVisibilityHandler = null;

function setDashRefreshStatus(text) {
  const node = document.getElementById("dash-refresh-status");
  if (node) node.textContent = text || "";
}

function stopDashboardRefresh() {
  if (dashState.refreshTimer) {
    clearInterval(dashState.refreshTimer);
    dashState.refreshTimer = null;
  }
  if (dashVisibilityHandler) {
    document.removeEventListener("visibilitychange", dashVisibilityHandler);
    dashVisibilityHandler = null;
  }
}

async function reloadDatasetsCatalog() {
  const data = await api("/api/datasets");
  dashState.datasets = data.datasets || [];
  dashState.datasets.forEach((dataset) => {
    storeDatasetColumns(dataset.seccion_id, dataset.columns || []);
  });
  renderDatasetList();
}

async function checkDashboardVersion() {
  if (
    state.view !== "dashboard" ||
    document.visibilityState === "hidden"
  ) {
    return;
  }
  try {
    const data = await api("/api/dashboard/version");
    const signature = JSON.stringify(data.version || {});
    if (dashState.lastVersion === null) {
      dashState.lastVersion = signature;
      setDashRefreshStatus("Actualizado " + new Date().toLocaleTimeString("es-MX"));
      return;
    }
    if (signature !== dashState.lastVersion) {
      dashState.lastVersion = signature;
      if (isEditor()) {
        try {
          await loadSections();
        } catch (error) {
          // Se reintenta en el siguiente ciclo.
        }
      }
      await reloadDatasetsCatalog();
      await loadDashboardFilters();
      if (dashState.rid) {
        const active = datasetById(dashState.rid);
        if (!active || active.estado !== "listo") {
          dashState.rid = firstReadyDataset() || fallbackDataset();
          dashState.studioDataset = dashState.rid;
          syncColumnsFor(dashState.rid);
          renderDatasetList();
          renderColumnList();
        }
        if (isEditor()) await loadTable(1);
      }
      renderCrossFilterChips();
      renderSchemaWarning();
      await renderWidgets();
      if (dashState.studioOpen) {
        renderStudioPages();
      }
      setDashRefreshStatus("Actualizado " + new Date().toLocaleTimeString("es-MX"));
    }
  } catch (error) {
    setDashRefreshStatus("Sin conexión");
  }
}

function maybeRefreshDashboard() {
  if (state.view === "dashboard" && dashState.dashboard) {
    checkDashboardVersion().catch(() => {});
  }
}

function startDashboardRefresh() {
  stopDashboardRefresh();
  setDashRefreshStatus("");
  dashState.refreshTimer = setInterval(checkDashboardVersion, DASH_REFRESH_MS);
  dashVisibilityHandler = () => {
    if (document.visibilityState === "visible") checkDashboardVersion();
  };
  document.addEventListener("visibilitychange", dashVisibilityHandler);
  checkDashboardVersion();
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
  if (dashState.search) {
    params.set("search", dashState.search);
  }
  if (dashState.selectedColumns && dashState.selectedColumns.length) {
    params.set("columns", dashState.selectedColumns.join(","));
  }
  const filters = datasetFilterPayload(dashState.rid);
  if (
    (filters.values && Object.keys(filters.values).length) ||
    (filters.dates && Object.keys(filters.dates).length) ||
    filters.search
  ) {
    params.set("filters", JSON.stringify(filters));
  }
  const data = await api(`/api/table/${dashState.rid}?${params.toString()}`);
  storeDatasetColumns(dashState.rid, data.columns || []);
  dashState.columns = datasetColumns(dashState.rid);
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
  if (
    dashState.dashboard &&
    Array.isArray(dashState.dashboard.derived_fields)
  ) {
    dashState.dashboard.derived_fields
      .filter(
        (field) =>
          !field.dataset || field.dataset === dashState.rid
      )
      .forEach(registerDerivedColumn);
  }
  renderTable(data);
  renderColumnList();
  return data;
}

async function loadDashboardFilters() {
  try {
    const data = await api("/api/dashboard/filters");
    dashState.filterDefs = data.filters || [];
    if (dashState.dashboard && Array.isArray(dashState.dashboard.derived_fields)) {
      dashState.dashboard.derived_fields
        .filter(
          (field) =>
            !field.dataset || field.dataset === dashState.rid
        )
        .forEach(registerDerivedColumn);
    }
    dashState.filterDefs.forEach((def) => {
      const rid = def.dataset || dashState.rid;
      const scoped = datasetFilters(rid);
      const valid = new Set(
        dashState.filterDefs
          .filter((item) => (item.dataset || dashState.rid) === rid)
          .map((item) => item.field)
      );
      Object.keys(scoped.values).forEach((field) => {
        if (!valid.has(field)) delete scoped.values[field];
      });
      Object.keys(scoped.dates).forEach((field) => {
        if (!valid.has(field)) delete scoped.dates[field];
      });
    });
  } catch (error) {
    dashState.filterDefs = [];
  }
  renderDashboardFilters();
}

function syncStudioDashboardChrome() {
  const chrome = document.getElementById("studio-dashboard-chrome");
  if (!chrome) return;
  const nodes = [
    document.getElementById("dash-crossfilters"),
    document.getElementById("dash-filters"),
    document.getElementById("dash-warning"),
  ];
  chrome.hidden = !nodes.some((node) => node && !node.hidden);
}

function renderDashboardFilters() {
  const container = document.getElementById("dash-filters");
  if (!container) return;
  container.innerHTML = "";
  if (!dashState.filterDefs.length) {
    container.hidden = true;
    syncStudioDashboardChrome();
    return;
  }
  container.hidden = false;
  dashState.filterDefs.forEach((def) => {
    const rid = def.dataset || dashState.rid;
    const scoped = datasetFilters(rid);
    const wrap = el("label", "dash-filter");
    wrap.appendChild(
      el(
        "span",
        "dash-filter-label",
        `${datasetLabel(rid)} · ${def.label || def.field}`
      )
    );
    if (def.tipo === "date_range") {
      const current = scoped.dates[def.field] || {};
      const from = document.createElement("input");
      from.type = "date";
      from.value = current.from || "";
      const to = document.createElement("input");
      to.type = "date";
      to.value = current.to || "";
      const update = () => {
        scoped.dates[def.field] = {
          from: from.value,
          to: to.value,
        };
        scheduleDashboardRefresh();
      };
      from.addEventListener("change", update);
      to.addEventListener("change", update);
      wrap.appendChild(from);
      wrap.appendChild(el("span", "dash-filter-sep", "a"));
      wrap.appendChild(to);
    } else if (def.tipo === "search") {
      const input = document.createElement("input");
      input.type = "search";
      input.placeholder = "Buscar";
      input.value = (scoped.values[def.field] || [])[0] || "";
      input.addEventListener("input", () => {
        if (input.value) {
          scoped.values[def.field] = [input.value];
        } else {
          delete scoped.values[def.field];
        }
        scheduleDashboardRefresh();
      });
      wrap.appendChild(input);
    } else {
      const select = document.createElement("select");
      select.multiple = true;
      select.size = Math.min(4, Math.max(2, (def.options || []).length));
      const active = new Set(
        (scoped.values[def.field] || []).map(String)
      );
      (def.options || []).forEach((option) => {
        const item = document.createElement("option");
        item.value = String(option);
        item.textContent = String(option);
        if (active.has(String(option))) item.selected = true;
        select.appendChild(item);
      });
      select.addEventListener("change", () => {
        const picked = Array.from(select.selectedOptions).map(
          (option) => option.value
        );
        if (picked.length) {
          scoped.values[def.field] = picked;
        } else {
          delete scoped.values[def.field];
        }
        scheduleDashboardRefresh();
      });
      wrap.appendChild(select);
    }
    container.appendChild(wrap);
  });
  const reset = el("button", "btn btn--ghost btn--sm", "Limpiar filtros");
  reset.type = "button";
  reset.addEventListener("click", () => {
    dashState.filtersByDataset = {};
    dashState.crossFilter = {};
    renderDashboardFilters();
    renderCrossFilterChips();
    scheduleDashboardRefresh(true);
  });
  container.appendChild(reset);
  syncStudioDashboardChrome();
}

function scheduleDashboardRefresh(immediate) {
  if (dashState.filtersTimer) clearTimeout(dashState.filtersTimer);
  dashState.filtersTimer = setTimeout(() => {
    dashState.filtersTimer = null;
    refreshDashboardData();
  }, immediate ? 0 : 250);
}

function renderCrossFilterChips() {
  const container = document.getElementById("dash-crossfilters");
  if (!container) return;
  const entries = [];
  Object.keys(dashState.crossFilter || {}).forEach((rid) => {
    const values =
      (dashState.crossFilter[rid] &&
        dashState.crossFilter[rid].values) ||
      {};
    Object.keys(values).forEach((field) => {
      entries.push({ rid, field, values: values[field] });
    });
  });
  if (!entries.length) {
    container.hidden = true;
    container.innerHTML = "";
    syncStudioDashboardChrome();
    return;
  }
  container.hidden = false;
  container.innerHTML = "";
  container.appendChild(el("span", "dash-filter-label", "Cruce:"));
  entries.forEach((entry) => {
    const chip = el(
      "button",
      "dash-chip",
      `${datasetLabel(entry.rid)} · ${entry.field}: ${(entry.values || []).join(
        ", "
      )} ×`
    );
    chip.type = "button";
    chip.addEventListener("click", () => {
      const cross = crossFilterFor(entry.rid);
      delete cross.values[entry.field];
      scheduleDashboardRefresh(true);
    });
    container.appendChild(chip);
  });
  const clear = el("button", "btn btn--ghost btn--sm", "Limpiar cruce");
  clear.type = "button";
  clear.addEventListener("click", () => {
    dashState.crossFilter = {};
    scheduleDashboardRefresh(true);
  });
  container.appendChild(clear);
  syncStudioDashboardChrome();
}

function applyCrossFilter(rid, field, value) {
  if (!field || value === undefined || value === null || value === "") return;
  const cross = crossFilterFor(rid || dashState.rid);
  const selected = (cross.values[field] || []).map(String);
  const text = String(value);
  const next = selected.includes(text)
    ? selected.filter((item) => item !== text)
    : selected.concat(text);
  if (next.length) {
    cross.values[field] = next;
  } else {
    delete cross.values[field];
  }
  renderCrossFilterChips();
  scheduleDashboardRefresh(true);
}

function formatCell(value, formato) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "boolean") return value ? "Sí" : "No";
  if (typeof value === "number") {
    if (formato) return formatNumber(value, formato);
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

  const info = document.getElementById("table-info");
  const badge = document.getElementById("table-sample");
  const matches = Number(data.total) || 0;
  const sampleSize = Number(data.sample_size) || matches;
  const datasetTotal = Number(data.dataset_total) || 0;
  const fmt = (value) => Number(value || 0).toLocaleString("es-MX");
  if (data.is_sample) {
    if (badge) badge.hidden = false;
    const base = datasetTotal
      ? `Muestra de ${fmt(sampleSize)} de ${fmt(datasetTotal)} registros`
      : `Muestra de ${fmt(sampleSize)} registros`;
    info.textContent = dashState.search
      ? `${base} · ${fmt(matches)} coincidencias`
      : base;
  } else {
    if (badge) badge.hidden = true;
    info.textContent = `${fmt(matches)} registros`;
  }
  document.getElementById("table-page-label").textContent = `Página ${
    data.page
  } de ${data.pages}`;
  document.getElementById("table-prev").disabled = data.page <= 1;
  document.getElementById("table-next").disabled = data.page >= data.pages;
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

function renderExplorer() {
  if (!dashState.dashboard) return;
  activePage();
  syncColumnsFor(dashState.rid);
  document.getElementById("dash-report-id").textContent = dashState.rid
    ? datasetLabel(dashState.rid)
    : "Análisis";
  const editButton = document.getElementById("btn-edit-dashboard");
  if (editButton) editButton.hidden = !isEditor();
  const editNote = document.getElementById("dash-edit-note");
  if (editNote) editNote.hidden = !isEditor();
  renderDatasetList();
  renderColumnList();
}

function renderDatasetList() {
  const container = document.getElementById("dataset-list");
  if (!container) return;
  container.innerHTML = "";
  if (!dashState.datasets.length) {
    container.appendChild(el("p", "dash-hint", "Sin datasets disponibles."));
    return;
  }
  dashState.datasets.forEach((dataset) => {
    const card = el("button", "dataset-card");
    card.type = "button";
    const active = dataset.seccion_id === dashState.rid;
    if (active) {
      card.classList.add("is-active");
    }
    card.setAttribute("aria-pressed", String(active));
    card.disabled =
      dataset.estado !== "listo" || dataset.activo === false;
    card.appendChild(
      el("span", "dataset-name", dataset.nombre || dataset.seccion_id)
    );
    const badge = el(
      "span",
      "dataset-badge",
      dataset.estado || "sin_archivo"
    );
    if (dataset.estado === "listo") badge.classList.add("is-ready");
    card.appendChild(badge);
    const meta = [];
    if (dataset.dataset_terminal) meta.push(dataset.dataset_terminal);
    if (dataset.rows !== undefined && dataset.rows !== null) {
      meta.push(
        `${Number(dataset.rows).toLocaleString("es-MX")} filas`
      );
    }
    meta.push(`${(dataset.columns || []).length} columnas`);
    card.appendChild(el("span", "dataset-meta", meta.join(" · ")));
    card.addEventListener("click", () =>
      setActiveDataset(dataset.seccion_id).catch((error) =>
        showError(error.message)
      )
    );
    container.appendChild(card);
  });
  const label = document.getElementById("dataset-active-label");
  if (label) {
    label.textContent = dashState.rid ? datasetLabel(dashState.rid) : "—";
  }
}

async function setActiveDataset(rid) {
  const dataset = datasetById(rid);
  if (!dataset) return;
  if (dataset.estado !== "listo" || dataset.activo === false) {
    showError("El dataset todavía no está listo.");
    return;
  }
  dashState.rid = rid;
  dashState.studioDataset = rid;
  syncColumnsFor(rid);
  dashState.selectedColumns = null;
  dashState.table.page = 1;
  const header = document.getElementById("dash-report-id");
  if (header) header.textContent = datasetLabel(rid);
  renderDatasetList();
  renderColumnList();
  try {
    await loadTable(1);
  } catch (error) {
    showError(error.message);
  }
}

function missingWidgetColumns() {
  const missing = new Set();
  dashboardWidgets().forEach((widget) => {
    if (!isDataWidget(widget)) return;
    const rid = widget.dataset || dashState.rid;
    const available = new Set(
      datasetColumns(rid).map((column) => column.name)
    );
    const spec = widget.spec || {};
    ["x", "y", "color", "field", "measure", "rows", "columns"].forEach(
      (key) => {
        const value = spec[key];
        if (value && !available.has(value)) missing.add(value);
      }
    );
    (spec.measures || []).forEach((measure) => {
      const value =
        typeof measure === "string" ? measure : measure && measure.field;
      if (value && !available.has(value)) missing.add(value);
    });
    const unpivot = spec.unpivot || {};
    (unpivot.fields || []).forEach((value) => {
      if (value && !available.has(value)) missing.add(value);
    });
  });
  return Array.from(missing);
}

function renderSchemaWarning() {
  const node = document.getElementById("dash-warning");
  if (!node) return;
  const missing = missingWidgetColumns();
  if (!missing.length) {
    node.hidden = true;
    node.textContent = "";
    syncStudioDashboardChrome();
    return;
  }
  node.hidden = false;
  node.textContent = `Atención: el layout referencia columnas que ya no existen en el dataset terminal: ${missing.join(
    ", "
  )}. Ajusta o elimina esos widgets.`;
  syncStudioDashboardChrome();
}

function widgetTitle(widget) {
  const styleTitle =
    widget.style && widget.style.titulo ? widget.style.titulo.texto : "";
  if (styleTitle) return styleTitle;
  if (widget.tipo === "title") return widget.texto || "T\u00edtulo";
  if (widget.tipo === "divider") return "Divisor";
  if (widget.tipo === "shape") return "Forma";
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

function widgetSpec(widget) {
  const spec = Object.assign({}, widget.spec || {});
  if (widget.tipo === "kpi" || widget.tipo === "table") {
    spec.tipo = widget.tipo;
  }
  return spec;
}

async function renderWidgetPayload(widget, body, payload) {
  if (!payload) {
    body.innerHTML = "";
    body.appendChild(el("p", "widget-error", "Sin datos para este widget."));
    return;
  }
  if (payload.kind === "insights") {
    renderInsights(body, payload);
  } else if (widget.tipo === "kpi" || payload.kind === "kpi") {
    renderKpi(body, payload, widget.formato);
  } else if (payload.kind === "table") {
    renderTableWidget(body, payload, widget.formato);
  } else {
    await renderFigure(body, payload.figure, widget);
  }
}

function crossFilterFromPoint(widget, point) {
  const spec = (widget && widget.spec) || {};
  if (!point) return null;
  if (spec.tipo === "pie" || spec.tipo === "doughnut") {
    return { field: spec.x, value: point.label };
  }
  if (spec.color && point.data && point.data.name) {
    return { field: spec.color, value: point.data.name };
  }
  if (spec.x) {
    return { field: spec.x, value: point.x };
  }
  return null;
}

async function renderWidgetNodes(container, options = {}) {
  if (!container) return;
  const editable = options.editable === true;
  const studio = options.studio === true;
  container.innerHTML = "";
  const widgets = dashboardWidgets();
  const token = ++dashState.renderToken;
  if (!widgets.length) {
    const guide = el("div", "widget-guide");
    const editable = isEditor() && !studio;
    if (studio) {
      guide.appendChild(
        el(
          "h3",
          "widget-guide-title",
          isEditor() ? "Lienzo del dashboard" : "Dashboard en construcción"
        )
      );
      guide.appendChild(
        el(
          "p",
          "widget-guide-text",
          isEditor()
            ? "Utilizar el panel «Elementos» para agregar indicadores, gráficas, tablas, matrices, filtros y campos calculados."
            : "El equipo de Reportes aún no ha publicado contenido para este dashboard. Una vez configurado, este espacio permitirá consultar los indicadores y gráficos del reporte."
        )
      );
    } else {
      guide.appendChild(
        el(
          "h3",
          "widget-guide-title",
          editable
            ? "Espacio de construcción del dashboard"
            : "Dashboard en construcción"
        )
      );
      guide.appendChild(
        el(
          "p",
          "widget-guide-text",
          editable
            ? "Este apartado está destinado a la creación de indicadores, gráficas, tablas y matrices del reporte, conforme a las necesidades de análisis."
            : "El equipo de Reportes aún no ha publicado contenido para este dashboard. Una vez configurado, este espacio permitirá consultar los indicadores y gráficos del reporte."
        )
      );
      if (editable) {
        guide.appendChild(
          el(
            "p",
            "widget-guide-text",
            "Para iniciar, ejecutar el reporte, seleccionar «Editar dashboard» y utilizar el panel «Elementos». Los cambios se conservan mediante «Guardar cambios»."
          )
        );
        const button = el("button", "btn btn--danger", "Editar dashboard");
        button.type = "button";
        button.addEventListener("click", openStudio);
        guide.appendChild(button);
      }
    }
    container.appendChild(guide);
    return;
  }

  const bodies = new Map();
  widgets.forEach((widget) => {
    const node = el("article", "widget");
    node.dataset.widgetId = widget.id;
    applyGridStyle(node, widget.grid);
    if (widget.z !== undefined && widget.z !== null) {
      node.style.zIndex = String(widget.z);
    }
    if (widget.locked) node.classList.add("is-locked");
    if (studio && widget.id === dashState.selectedWidgetId) {
      node.classList.add("is-selected");
    }

    const head = el("div", "widget-head");
    head.appendChild(el("span", "widget-title", widgetTitle(widget)));
    if (isDataWidget(widget)) {
      head.appendChild(
        el(
          "span",
          "widget-dataset",
          datasetLabel(widget.dataset || dashState.rid)
        )
      );
    }
    if (editable) {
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
    if (!isStaticWidget(widget)) {
      node.appendChild(head);
    }

    const body = el("div", "widget-body");
    node.appendChild(body);
    bodies.set(widget.id, body);
    applyWidgetCardStyle(node, widget);

    if (editable) {
      ["se", "e", "s"].forEach((direction) => {
        const handle = el("span", `resize-handle resize-${direction}`);
        handle.dataset.dir = direction;
        node.appendChild(handle);
      });
      bindWidgetInteractions(node, widget, { studio });
    }

    if (isStaticWidget(widget)) {
      renderStaticWidget(widget, body);
    }
    if (studio && isEditor()) {
      node.addEventListener("pointerdown", () => selectWidget(widget.id));
    }

    container.appendChild(node);
  });

  const chartWidgets = widgets.filter(isDataWidget);
  if (!chartWidgets.length) return;

  const request = chartWidgets.map((widget) => ({
    id: widget.id,
    tipo: widget.tipo,
    dataset: widget.dataset || dashState.rid,
    spec: widgetSpec(widget),
  }));
  try {
    const data = await api("/api/dashboard/charts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        widgets: request,
        filters: activeFiltersPayload(),
        derived_fields: (dashState.dashboard && dashState.dashboard.derived_fields) || [],
      }),
    });
    if (token !== dashState.renderToken) return;
    const results = data.results || {};
    await Promise.all(
      chartWidgets.map(async (widget) => {
        const body = bodies.get(widget.id);
        if (!body) return;
        const result = results[widget.id];
        if (!result || !result.ok) {
          body.innerHTML = "";
          body.appendChild(
            el(
              "p",
              "widget-error",
              (result && result.error) || "No se pudo calcular el widget."
            )
          );
          return;
        }
        await renderWidgetPayload(widget, body, result.payload);
      })
    );
  } catch (error) {
    if (token !== dashState.renderToken) return;
    await Promise.all(
      chartWidgets.map((widget) =>
        renderWidgetBody(widget, bodies.get(widget.id), token)
      )
    );
  }
}

async function renderWidgets() {
  if (dashState.studioOpen) {
    await renderStudioWidgets();
  }
}

async function renderStudioWidgets() {
  await renderWidgetNodes(document.getElementById("studio-grid"), {
    editable: isEditor(),
    studio: true,
  });
}

function applyWidgetCardStyle(node, widget) {
  const style = widget.style || {};
  if (style.background) {
    node.style.background = style.background;
  }
  const body = node.querySelector(".widget-body");
  if (body && typeof style.padding === "number") {
    body.style.padding = `${style.padding}px`;
  }
  if (style.border) {
    const border = style.border;
    if (border.color && border.width) {
      node.style.border = `${border.width}px solid ${border.color}`;
    } else if (border.width === 0) {
      node.style.border = "0";
    }
    if (typeof border.radius === "number") {
      node.style.borderRadius = `${border.radius}px`;
    }
  }
}

function renderStaticWidget(widget, body) {
  body.innerHTML = "";
  const style = widget.style || {};
  const shape = style.shape || {};
  if (widget.tipo === "divider") {
    const line = el("div", "widget-divider");
    line.style.borderTop = `${shape.thickness || 2}px solid ${
      shape.fill || "#7fafbc"
    }`;
    body.appendChild(line);
    return;
  }
  if (widget.tipo === "shape") {
    const box = el("div", "widget-shape");
    box.style.background = shape.fill || "#0e6b72";
    body.appendChild(box);
    return;
  }
  const isTitle = widget.tipo === "title";
  const block = el(
    isTitle ? "h3" : "p",
    isTitle ? "widget-static-title" : "widget-static-text"
  );
  block.textContent = widget.texto || "";
  const titulo = style.titulo || {};
  const align = style.align || titulo.align || "left";
  block.style.textAlign = align;
  if (titulo.size) block.style.fontSize = `${titulo.size}px`;
  if (titulo.color) block.style.color = titulo.color;
  if (titulo.weight) block.style.fontWeight = String(titulo.weight);
  if (!isTitle) block.style.whiteSpace = "pre-wrap";
  body.appendChild(block);
}

async function renderWidgetBody(widget, body, token) {
  if (!body) return;
  if (widget.tipo === "text") {
    body.textContent = widget.texto || "";
    return;
  }
  if (widget.tipo === "insights") {
    const rid = widget.dataset || dashState.rid;
    try {
      const rules = ((widget.spec && widget.spec.rules) || []).map(
        (rule) => Object.assign({}, rule, { dataset: rid })
      );
      const data = await api("/api/dashboard/insights", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          rules,
          dataset: rid,
          filters: activeFiltersPayload(),
          derived_fields:
            (dashState.dashboard && dashState.dashboard.derived_fields) || [],
        }),
      });
      if (token !== dashState.renderToken) return;
      await renderWidgetPayload(widget, body, {
        kind: "insights",
        items: data.items || [],
      });
    } catch (error) {
      if (token !== dashState.renderToken) return;
      body.innerHTML = "";
      body.appendChild(el("p", "widget-error", error.message));
    }
    return;
  }
  const rid = widget.dataset || dashState.rid;
  try {
    const payload = await api("/api/chart", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        rid,
        spec: widgetSpec(widget),
        filters: datasetFilterPayload(rid),
        derived_fields: (
          (dashState.dashboard && dashState.dashboard.derived_fields) || []
        ).filter((field) => !field.dataset || field.dataset === rid),
      }),
    });
    if (token !== dashState.renderToken) return;
    await renderWidgetPayload(widget, body, payload);
  } catch (error) {
    if (token !== dashState.renderToken) return;
    body.innerHTML = "";
    body.appendChild(el("p", "widget-error", error.message));
  }
}

function formatNumber(value, formato) {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return String(value);
  const options =
    formato && Number.isInteger(Number(formato.decimales))
      ? {
          minimumFractionDigits: Number(formato.decimales),
          maximumFractionDigits: Number(formato.decimales),
        }
      : Number.isInteger(numeric)
        ? { maximumFractionDigits: 0 }
        : { maximumFractionDigits: 2 };
  if (formato && formato.miles === false) options.useGrouping = false;
  const text = numeric.toLocaleString("es-MX", options);
  if (!formato) return text;
  return `${formato.prefijo || ""}${text}${formato.sufijo || ""}`;
}

function renderKpi(body, payload, formato) {
  body.innerHTML = "";
  body.appendChild(el("div", "kpi-value", formatNumber(payload.value, formato)));
  body.appendChild(el("div", "kpi-label", payload.label || ""));
}

function renderInsights(body, payload) {
  body.innerHTML = "";
  const items = payload.items || [];
  if (!items.length) {
    body.appendChild(el("p", "dash-hint", "Sin hallazgos para los filtros actuales."));
    return;
  }
  const list = el("ul", "insight-list");
  items.forEach((item) => {
    const row = el("li", "insight-item");
    row.classList.add(`insight-${item.severidad || "info"}`);
    row.appendChild(el("strong", "insight-title", item.titulo || "Hallazgo"));
    row.appendChild(el("span", "insight-text", item.texto || ""));
    list.appendChild(row);
  });
  body.appendChild(list);
}

function renderTableWidget(body, payload, formato) {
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
      const columnFormat = (payload.formato || {})[name] || formato;
      cell.textContent = formatCell(record[name], columnFormat);
      row.appendChild(cell);
    });
    tbody.appendChild(row);
  });
  table.appendChild(tbody);
  body.appendChild(table);
}

async function renderFigure(body, figure, widget) {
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
  const themed = applyDashboardFigureTheme(figure);
  const layout = Object.assign({}, themed.layout || {}, { autosize: true });
  window.Plotly.newPlot(plot, themed.data || [], layout, {
    responsive: true,
    displayModeBar: false,
  });
  if (widget) {
    plot.on("plotly_click", (event) => {
      const point = event.points && event.points[0];
      const target = crossFilterFromPoint(widget, point);
      if (target) {
        applyCrossFilter(
          widget.dataset || dashState.rid,
          target.field,
          target.value
        );
      }
    });
  }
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

function bindWidgetInteractions(node, widget, options = {}) {
  const head = node.querySelector(".widget-head");
  if (head) {
    head.addEventListener("pointerdown", (event) => {
      if (event.target.closest("button")) return;
      startWidgetDrag(event, node, widget, "move");
    });
  } else if (options.studio) {
    node.addEventListener("pointerdown", (event) => {
      if (
        event.target.closest("button") ||
        event.target.closest(".resize-handle")
      ) {
        return;
      }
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
  const grid =
    node.closest(".widget-grid") || document.getElementById("studio-grid");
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
    dashPushHistory();
    widget.grid = Object.assign({}, current);
    resolveMovedWidget(dashboardWidgets(), widget.id);
    markDirty();
    renderWidgets();
    renderStudioInspector();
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
  const studioSave = document.getElementById("studio-save");
  if (studioSave) studioSave.classList.add("is-dirty");
}

async function saveDashboard(silent) {
  if (!isEditor() || !dashState.dashboard) return;
  const payload = JSON.parse(JSON.stringify(dashState.dashboard));
  delete payload.persisted;
  try {
    const data = await api("/api/dashboard", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    dashState.dashboard = data.dashboard;
    dashState.dirty = false;
    applyDashboardTheme();
    const studioSave = document.getElementById("studio-save");
    if (studioSave) studioSave.classList.remove("is-dirty");
    activePage();
    await loadDashboardFilters();
    renderCrossFilterChips();
    renderSchemaWarning();
    if (dashState.studioOpen) {
      renderStudioPages();
      await renderStudioWidgets();
      renderStudioInspector();
    }
    if (!silent) {
      showModal({
        title: "Cambios guardados",
        body: "Los cambios se guardaron correctamente.",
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

async function refreshDashboardData() {
  try {
    if (dashState.studioOpen) {
      renderCrossFilterChips();
      renderSchemaWarning();
      await renderStudioWidgets();
    } else if (isEditor()) {
      await loadTable(1);
    }
  } catch (error) {
    showError(error.message);
  }
}

function columnOptions(selected) {
  return dashState.columns
    .map((column) => {
      const isSelected = selected && column.name === selected;
      return `<option value="${escapeAttr(column.name)}"${
        isSelected ? " selected" : ""
      }>${escapeAttr(column.name)} (${escapeAttr(column.kind)})</option>`;
    })
    .join("");
}

function chartFormHtml(spec) {
  const current = spec || {};
  const selectedType = current.tipo || "bar";
  const selectedAgg = current.agg || "count";
  const x = current.x || "";
  const y = current.y || current.field || "";
  const color = current.color || "";
  const title = current.titulo || current.label || "";
  const subtitle = current.subtitulo || "";
  const top = current.top_n || "";
  const order = current.orden || "";
  const colorBase = current.color_base || "#E1251B";
  const legend = current.leyenda === true;
  const labels = current.etiquetas !== false;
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
      .map(
        ([value, label]) =>
          `<option value="${value}"${
            value === selectedType ? " selected" : ""
          }>${label}</option>`
      )
      .join("")}</select></label>
    <label>Título<input id="chart-title" type="text" placeholder="Título del widget" value="${escapeAttr(
      title
    )}"></label>
    <label>Subtítulo<input id="chart-subtitle" type="text" placeholder="Opcional" value="${escapeAttr(
      subtitle
    )}"></label>
    <label>Eje X<select id="chart-x"><option value="">(ninguno)</option>${columnOptions(
      x
    )}</select></label>
    <label>Medida / Y<select id="chart-y"><option value="">(ninguno)</option>${columnOptions(
      y
    )}</select></label>
    <label>Color / serie<select id="chart-color"><option value="">(ninguno)</option>${columnOptions(
      color
    )}</select></label>
    <label>Agregación<select id="chart-agg">${aggs
      .map(
        (value) =>
          `<option value="${value}"${
            value === selectedAgg ? " selected" : ""
          }>${value}</option>`
      )
      .join("")}</select></label>
    <label>Top N<input id="chart-top" type="number" min="1" max="50" placeholder="Opcional" value="${escapeAttr(
      top
    )}"></label>
    <label>Orden<select id="chart-order">
      <option value="">Automático</option>
      <option value="asc"${order === "asc" ? " selected" : ""}>Ascendente</option>
      <option value="desc"${order === "desc" ? " selected" : ""}>Descendente</option>
    </select></label>
    <label>Color base<input id="chart-base-color" type="color" value="${escapeAttr(
      colorBase
    )}"></label>
    <label class="chart-check"><input id="chart-legend" type="checkbox"${
      legend ? " checked" : ""
    }> Mostrar leyenda</label>
    <label class="chart-check"><input id="chart-labels" type="checkbox"${
      labels ? " checked" : ""
    }> Mostrar etiquetas</label>
    <div id="chart-preview" class="chart-preview">Seleccionar las opciones y oprimir “Previsualizar”.</div>
  </div>`;
}

function readChartForm() {
  const value = (id) => {
    const node = document.getElementById(id);
    return node ? node.value : "";
  };
  const checked = (id) => {
    const node = document.getElementById(id);
    return node ? node.checked : false;
  };
  const tipo = value("chart-type") || "bar";
  const spec = {
    tipo,
    agg: value("chart-agg") || "count",
    titulo: value("chart-title").trim(),
    subtitulo: value("chart-subtitle").trim(),
    orden: value("chart-order") || null,
    color_base: value("chart-base-color") || null,
    leyenda: checked("chart-legend"),
    etiquetas: checked("chart-labels"),
  };
  const x = value("chart-x");
  const y = value("chart-y");
  const color = value("chart-color");
  const top = value("chart-top");
  if (tipo === "kpi") {
    spec.field = y || null;
    spec.label = spec.titulo || null;
    delete spec.titulo;
    delete spec.subtitulo;
    delete spec.orden;
    delete spec.color_base;
    delete spec.leyenda;
    delete spec.etiquetas;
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
        filters: activeFiltersPayload(),
        derived_fields: (dashState.dashboard && dashState.dashboard.derived_fields) || [],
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
  if (dashState.chartEditId) {
    const widget = widgetById(dashState.chartEditId);
    if (widget) {
      dashPushHistory();
      widget.tipo = isKpi ? "kpi" : "chart";
      widget.spec = spec;
      dashState.chartEditId = null;
      dashState.selectedWidgetId = widget.id;
      closeModal();
      markDirty();
      renderWidgets();
      renderStudioInspector();
      return;
    }
  }
  const width = isKpi ? 3 : 6;
  const height = isKpi ? 2 : 4;
  const widget = {
    id: uniqueWidgetId(),
    tipo: isKpi ? "kpi" : "chart",
    grid: nextGridPosition(widgets, width, height),
    spec,
  };
  dashPushHistory();
  widgets.push(widget);
  dashState.selectedWidgetId = widget.id;
  closeModal();
  markDirty();
  renderWidgets();
  renderStudioInspector();
}

function openEditChart(widget) {
  if (!isEditor() || !widget) return;
  dashState.chartEditId = widget.id;
  showModal({
    title: "Editar gráfica",
    html: true,
    body: chartFormHtml(widget.spec || {}),
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      { label: "Previsualizar", className: "btn--ghost", onClick: previewChart },
      { label: "Guardar", className: "btn--danger", onClick: confirmAddChart },
    ],
  });
}

function openWidgetSettings(id) {
  const widget = widgetById(id);
  if (!widget) return;
  const grid = widget.grid;
  const actions = [];
  if (widget.tipo === "chart" || widget.tipo === "kpi") {
    actions.push({
      label: "Editar gráfica",
      className: "btn--ghost",
      onClick: () => {
        closeModal();
        openEditChart(widget);
      },
    });
  }
  actions.push(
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
    }
  );
  showModal({
    title: "Ajustes del widget",
    html: true,
    body: `<div class="grid-form">
      <label>X<input id="grid-x" type="number" min="0" max="11" value="${grid.x}"></label>
      <label>Y<input id="grid-y" type="number" min="0" value="${grid.y}"></label>
      <label>Ancho<input id="grid-w" type="number" min="1" max="12" value="${grid.w}"></label>
      <label>Alto<input id="grid-h" type="number" min="1" max="40" value="${grid.h}"></label>
    </div>`,
    actions,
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
  dashPushHistory();
  widget.grid = { x, y, w, h };
  resolveMovedWidget(dashboardWidgets(), id);
  closeModal();
  markDirty();
  renderWidgets();
  renderStudioInspector();
}

function duplicateWidget(id) {
  const widget = widgetById(id);
  if (!widget) return;
  const copy = JSON.parse(JSON.stringify(widget));
  copy.id = uniqueWidgetId();
  copy.grid = nextGridPosition(dashboardWidgets(), copy.grid.w, copy.grid.h);
  dashPushHistory();
  dashboardWidgets().push(copy);
  dashState.selectedWidgetId = copy.id;
  closeModal();
  markDirty();
  renderWidgets();
  renderStudioInspector();
}

function deleteWidget(id) {
  const widgets = dashboardWidgets();
  const index = widgets.findIndex((widget) => widget.id === id);
  if (index < 0) return;
  dashPushHistory();
  widgets.splice(index, 1);
  if (dashState.selectedWidgetId === id) {
    dashState.selectedWidgetId = null;
  }
  closeModal();
  markDirty();
  renderWidgets();
  renderStudioInspector();
}

/* --------------------------------------------------------- Dashboard Studio */
const STUDIO_CHART_TYPES = [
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
  ["pivot", "Matriz"],
];
const STUDIO_AGGS = ["count", "sum", "avg", "min", "max", "median", "nunique"];

function dashSnapshot() {
  if (!dashState.dashboard) return null;
  const payload = JSON.parse(JSON.stringify(dashState.dashboard));
  delete payload.persisted;
  return JSON.stringify(payload);
}

function dashPushHistory() {
  if (!dashState.dashboard) return;
  const snapshot = dashSnapshot();
  if (!snapshot) return;
  const last = dashState.history[dashState.history.length - 1];
  if (last === snapshot) return;
  dashState.history.push(snapshot);
  if (dashState.history.length > 50) dashState.history.shift();
  dashState.future = [];
  updateUndoButtons();
}

function dashApplySnapshot(snapshot) {
  if (!snapshot) return;
  dashState.dashboard = JSON.parse(snapshot);
  applyDashboardTheme();
  activePage();
  if (dashState.selectedWidgetId && !widgetById(dashState.selectedWidgetId)) {
    dashState.selectedWidgetId = null;
  }
  if (dashState.studioOpen) {
    renderStudioPages();
    renderSchemaWarning();
    renderStudioWidgets();
    renderStudioInspector();
  }
  updateUndoButtons();
}

function dashUndo() {
  if (!isEditor() || !dashState.history.length) return;
  const current = dashSnapshot();
  const previous = dashState.history.pop();
  if (current) dashState.future.push(current);
  dashApplySnapshot(previous);
  markDirty();
}

function dashRedo() {
  if (!isEditor() || !dashState.future.length) return;
  const current = dashSnapshot();
  const next = dashState.future.pop();
  if (current) dashState.history.push(current);
  dashApplySnapshot(next);
  markDirty();
}

function updateUndoButtons() {
  const undo = document.getElementById("studio-undo");
  const redo = document.getElementById("studio-redo");
  if (undo) undo.disabled = !dashState.history.length;
  if (redo) redo.disabled = !dashState.future.length;
}

function openStudio() {
  if (!dashState.dashboard) return;
  const editor = isEditor();
  applyDashboardTheme();
  activePage();
  dashState.studioOpen = true;
  dashState.selectedWidgetId = null;
  dashState.inspectorTab = "datos";
  dashState.history = [];
  dashState.future = [];
  dashState.studioDataset =
    dashState.studioDataset || dashState.rid || fallbackDataset();
  const overlay = document.getElementById("studio-overlay");
  if (overlay) {
    overlay.hidden = false;
    overlay.classList.toggle("is-readonly", !editor);
    overlay.classList.toggle("is-preview", !editor);
  }
  document.body.classList.add("studio-open");
  document.getElementById("studio-report-name").textContent = "Dashboard";
  const save = document.getElementById("studio-save");
  if (save) save.classList.remove("is-dirty");
  const preview = document.getElementById("studio-preview");
  if (preview) preview.textContent = "Vista previa";
  renderStudioDatasetPicker();
  renderStudioPages();
  renderStudioAdd();
  syncStudioColumns();
  renderStudioFields();
  renderDashboardFilters();
  renderCrossFilterChips();
  renderSchemaWarning();
  renderStudioWidgets();
  renderStudioInspector();
  updateUndoButtons();
}

function renderStudioDatasetPicker() {
  const container = document.getElementById("studio-dataset");
  if (!container) return;
  container.innerHTML = "";
  const options = readyDatasets().map((dataset) => [
    dataset.seccion_id,
    dataset.nombre || dataset.seccion_id,
  ]);
  if (!options.length) {
    container.appendChild(
      el("p", "studio-hint", "Sin datasets listos.")
    );
    return;
  }
  const select = studioSelect(
    options,
    currentStudioDataset(),
    (value) => {
      dashState.studioDataset = value;
      syncStudioColumns();
      renderStudioFields();
      renderStudioInspector();
    }
  );
  container.appendChild(select);
}

function closeStudio(force) {
  if (!isEditor()) return;
  if (!force && dashState.dirty) {
    showModal({
      title: "Cambios sin guardar",
      body: "Hay cambios en el dashboard que aún no se han guardado.",
      actions: [
        { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
        {
          label: "Salir sin guardar",
          className: "btn--ghost",
          onClick: () => {
            closeModal();
            finishStudioClose();
          },
        },
        {
          label: "Guardar y salir",
          className: "btn--danger",
          onClick: () => {
            closeModal();
            saveDashboard(true).then((ok) => {
              if (ok) finishStudioClose();
            });
          },
        },
      ],
    });
    return;
  }
  finishStudioClose();
}

function finishStudioClose() {
  if (!isEditor()) return;
  dashState.studioOpen = false;
  dashState.selectedWidgetId = null;
  const overlay = document.getElementById("studio-overlay");
  if (overlay) {
    overlay.hidden = true;
    overlay.classList.remove("is-preview", "is-readonly");
  }
  const preview = document.getElementById("studio-preview");
  if (preview) preview.textContent = "Vista previa";
  document.body.classList.remove("studio-open");
  dashState.renderToken += 1;
  renderExplorer();
  if (dashState.rid) {
    loadTable(1).catch((error) => showError(error.message));
  }
}

function toggleStudioPreview() {
  if (!isEditor()) return;
  const overlay = document.getElementById("studio-overlay");
  const button = document.getElementById("studio-preview");
  if (!overlay) return;
  const preview = overlay.classList.toggle("is-preview");
  if (button) {
    button.textContent = preview ? "Salir de vista previa" : "Vista previa";
  }
}

function selectWidget(id) {
  dashState.selectedWidgetId = id;
  document.querySelectorAll("#studio-grid .widget").forEach((node) => {
    node.classList.toggle("is-selected", node.dataset.widgetId === id);
  });
  const widget = widgetById(id);
  if (widget && isDataWidget(widget) && widget.dataset) {
    dashState.studioDataset = widget.dataset;
    renderStudioDatasetPicker();
  }
  syncStudioColumns(widget);
  renderStudioFields();
  renderStudioInspector();
}

function renderStudioPages() {
  const container = document.getElementById("studio-pages");
  if (!container) return;
  container.innerHTML = "";
  const pages = (dashState.dashboard && dashState.dashboard.pages) || [];
  const select = document.createElement("select");
  select.id = "studio-page-select";
  select.className = "studio-page-select";
  select.setAttribute("aria-label", "Página del dashboard");
  pages.forEach((page) => {
    const option = document.createElement("option");
    option.value = page.id;
    option.textContent = (page.titulo || "").trim() || page.id || "Página";
    if (page.id === dashState.activePageId) option.selected = true;
    select.appendChild(option);
  });
  select.addEventListener("change", () => {
    dashState.activePageId = select.value;
    dashState.selectedWidgetId = null;
    renderStudioWidgets();
    if (isEditor()) renderStudioInspector();
  });
  container.appendChild(select);
  if (!isEditor()) return;
  const add = el("button", "btn btn--ghost btn--sm", "+ Página");
  add.type = "button";
  add.addEventListener("click", addStudioPage);
  container.appendChild(add);
  const rename = el("button", "btn btn--ghost btn--sm", "Renombrar");
  rename.type = "button";
  rename.addEventListener("click", renameStudioPage);
  container.appendChild(rename);
  const remove = el("button", "btn btn--ghost btn--sm", "Eliminar");
  remove.type = "button";
  remove.disabled = pages.length <= 1;
  remove.addEventListener("click", deleteStudioPage);
  container.appendChild(remove);
}

function addStudioPage() {
  if (!dashState.dashboard) return;
  dashPushHistory();
  const pages = dashState.dashboard.pages;
  const id = "p" + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
  pages.push({ id, titulo: `Página ${pages.length + 1}`, widgets: [] });
  dashState.activePageId = id;
  dashState.selectedWidgetId = null;
  markDirty();
  renderStudioPages();
  renderStudioWidgets();
  renderStudioInspector();
}

function renameStudioPage() {
  const page = activePage();
  if (!page) return;
  showModal({
    title: "Renombrar página",
    html: true,
    body: `<label class="studio-prompt"><span>Nombre</span><input id="studio-page-name" type="text" value="${escapeAttr(
      page.titulo || ""
    )}"></label>`,
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Guardar",
        className: "btn--danger",
        onClick: () => {
          const input = document.getElementById("studio-page-name");
          const name = input ? input.value.trim() : "";
          if (!name) return;
          dashPushHistory();
          page.titulo = name;
          closeModal();
          markDirty();
          renderStudioPages();
        },
      },
    ],
  });
}

function deleteStudioPage() {
  if (!dashState.dashboard) return;
  const pages = dashState.dashboard.pages;
  if (pages.length <= 1) {
    showError("El dashboard debe tener al menos una página.");
    return;
  }
  const page = activePage();
  if (!page) return;
  showModal({
    title: "Eliminar página",
    body: `¿Eliminar la página "${page.titulo || page.id}" y todos sus widgets?`,
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Eliminar",
        className: "btn--danger",
        onClick: () => {
          const index = pages.findIndex((item) => item.id === page.id);
          if (index < 0) {
            closeModal();
            return;
          }
          dashPushHistory();
          pages.splice(index, 1);
          dashState.activePageId = pages[Math.max(0, index - 1)].id;
          dashState.selectedWidgetId = null;
          closeModal();
          markDirty();
          renderStudioPages();
          renderStudioWidgets();
          renderStudioInspector();
        },
      },
    ],
  });
}

function renderStudioAdd() {
  const container = document.getElementById("studio-add");
  if (!container) return;
  container.innerHTML = "";
  const items = [
    ["title", "Título"],
    ["text", "Texto"],
    ["divider", "Divisor"],
    ["shape", "Forma"],
    ["kpi", "KPI"],
    ["chart", "Gráfica"],
    ["pivot", "Matriz"],
    ["table", "Tabla"],
    ["insights", "Hallazgos"],
    ["filter", "Filtro"],
  ];
  items.forEach(([tipo, label]) => {
    const button = el("button", "studio-add-btn", label);
    button.type = "button";
    button.addEventListener("click", () => createStudioWidget(tipo));
    container.appendChild(button);
  });
}

function renderStudioFields() {
  const container = document.getElementById("studio-fields");
  if (!container) return;
  syncStudioColumns(widgetById(dashState.selectedWidgetId));
  container.innerHTML = "";
  if (!dashState.columns.length) {
    container.appendChild(
      el("p", "studio-hint", "Sin columnas. Ejecuta el reporte.")
    );
    return;
  }
  dashState.columns.forEach((column) => {
    const item = el("button", "studio-field", column.name);
    item.type = "button";
    item.draggable = true;
    item.title = `${column.name} (${column.kind})`;
    item.addEventListener("dragstart", (event) => {
      event.dataTransfer.setData("text/plain", column.name);
      event.dataTransfer.effectAllowed = "copy";
    });
    item.addEventListener("click", () => assignFieldToSelected(column.name));
    container.appendChild(item);
  });
}

function createStudioWidget(tipo) {
  if (!isEditor()) return;
  syncStudioColumns();
  const datasetId = currentStudioDataset();
  const dataTypes = ["kpi", "table", "chart", "pivot", "insights"];
  if (dataTypes.indexOf(tipo) >= 0 && !datasetId) {
    showError("Primero carga y ejecuta un dataset.");
    return;
  }
  const widgets = dashboardWidgets();
  let widget = null;
  if (tipo === "title") {
    widget = {
      id: uniqueWidgetId(),
      tipo: "title",
      grid: nextGridPosition(widgets, 6, 1),
      texto: "Título",
    };
  } else if (tipo === "text") {
    widget = {
      id: uniqueWidgetId(),
      tipo: "text",
      grid: nextGridPosition(widgets, 6, 2),
      texto: "Escribe aquí tu texto.",
    };
  } else if (tipo === "divider") {
    widget = {
      id: uniqueWidgetId(),
      tipo: "divider",
      grid: nextGridPosition(widgets, 12, 1),
    };
  } else if (tipo === "shape") {
    widget = {
      id: uniqueWidgetId(),
      tipo: "shape",
      grid: nextGridPosition(widgets, 4, 3),
      style: { shape: { fill: "#0E6B72", thickness: 0 } },
    };
  } else if (tipo === "kpi") {
    widget = {
      id: uniqueWidgetId(),
      tipo: "kpi",
      dataset: datasetId,
      grid: nextGridPosition(widgets, 3, 2),
      spec: { tipo: "kpi", agg: "count", label: "KPI" },
    };
  } else if (tipo === "table") {
    widget = {
      id: uniqueWidgetId(),
      tipo: "table",
      dataset: datasetId,
      grid: nextGridPosition(widgets, 6, 4),
      spec: { tipo: "table" },
    };
  } else if (tipo === "chart") {
    if (!dashState.columns.length) {
      showError("Primero ejecuta el reporte para obtener las columnas.");
      return;
    }
    const categorical =
      dashState.columns.find((column) => column.kind === "categorical") ||
      dashState.columns[0];
    widget = {
      id: uniqueWidgetId(),
      tipo: "chart",
      dataset: datasetId,
      grid: nextGridPosition(widgets, 6, 4),
      spec: {
        tipo: "bar",
        agg: "count",
        x: categorical.name,
        titulo: "Gráfica",
      },
    };
  } else if (tipo === "pivot") {
    if (!dashState.columns.length) {
      showError("Primero ejecuta el reporte para obtener las columnas.");
      return;
    }
    const categorical =
      dashState.columns.find((column) => column.kind === "categorical") ||
      dashState.columns[0];
    widget = {
      id: uniqueWidgetId(),
      tipo: "chart",
      dataset: datasetId,
      grid: nextGridPosition(widgets, 6, 4),
      spec: {
        tipo: "pivot",
        agg: "count",
        rows: categorical.name,
        measures: [],
        titulo: "Matriz",
      },
    };
  } else if (tipo === "insights") {
    if (!dashState.columns.length) {
      showError("Primero ejecuta el reporte para obtener las columnas.");
      return;
    }
    const categorical =
      dashState.columns.find((column) => column.kind === "categorical") ||
      dashState.columns[0];
    const numeric = dashState.columns.find(
      (column) => column.kind === "numeric"
    );
    const dateColumn = dashState.columns.find(
      (column) => column.kind === "date"
    );
    const rules = [];
    if (categorical) {
      rules.push({
        id: "top",
        tipo: "top_n",
        dimension: categorical.name,
        n: 3,
      });
      rules.push({
        id: "share",
        tipo: "share",
        dimension: categorical.name,
        min_share: 0.4,
      });
    }
    if (dateColumn) {
      rules.push({
        id: "trend",
        tipo: "trend",
        date_field: dateColumn.name,
        grain: "month",
      });
    }
    if (categorical && numeric) {
      rules.push({
        id: "outlier",
        tipo: "outlier",
        group: categorical.name,
        measure: numeric.name,
        agg: "avg",
        k: 2,
      });
    }
    widget = {
      id: uniqueWidgetId(),
      tipo: "insights",
      dataset: datasetId,
      grid: nextGridPosition(widgets, 6, 4),
      spec: { rules },
    };
  } else if (tipo === "filter") {
    addDashboardFilter();
    return;
  }
  if (!widget) return;
  dashPushHistory();
  widgets.push(widget);
  dashState.selectedWidgetId = widget.id;
  dashState.inspectorTab = "datos";
  markDirty();
  renderStudioWidgets();
  renderStudioInspector();
}

function studioMultiSelect(options, values, onChange) {
  const select = document.createElement("select");
  select.multiple = true;
  select.size = Math.min(5, Math.max(2, options.length));
  const active = new Set((values || []).map(String));
  options.forEach(([value, text]) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    if (active.has(String(value))) option.selected = true;
    select.appendChild(option);
  });
  select.addEventListener("change", () =>
    onChange(Array.from(select.selectedOptions).map((item) => item.value))
  );
  return select;
}

function categoryColumns() {
  return dashState.columns.filter(
    (column) => column.kind === "categorical" || column.kind === "text"
  );
}

function addDashboardFilter() {
  if (!dashState.dashboard) return;
  syncStudioColumns();
  const datasetId = currentStudioDataset();
  const existing = new Set(
    (dashState.dashboard.filters || [])
      .filter((item) => (item.dataset || dashState.rid) === datasetId)
      .map((item) => item.field)
  );
  const column = categoryColumns().find((item) => !existing.has(item.name));
  if (!column) {
    showError("No hay columnas categóricas disponibles para filtrar.");
    return;
  }
  dashPushHistory();
  dashState.dashboard.filters = dashState.dashboard.filters || [];
  dashState.dashboard.filters.push({
    id: "f_" + Math.random().toString(36).slice(2, 7),
    dataset: datasetId,
    field: column.name,
    tipo: "multi",
    label: column.name,
  });
  markDirty();
  renderStudioInspector();
  loadDashboardFilters().catch((error) => showError(error.message));
}

function removeDashboardFilter(index) {
  if (!dashState.dashboard || !Array.isArray(dashState.dashboard.filters)) return;
  dashPushHistory();
  dashState.dashboard.filters.splice(index, 1);
  markDirty();
  renderStudioInspector();
  loadDashboardFilters().catch((error) => showError(error.message));
}

function applyDashboardThemeChange(mutator) {
  if (!dashState.dashboard) return;
  dashPushHistory();
  const next = Object.assign(
    {},
    dashboardTheme(),
    dashState.dashboard.tema || {}
  );
  mutator(next);
  Object.keys(next).forEach((key) => {
    next[key] = String(next[key]).toUpperCase();
  });
  dashState.dashboard.tema = next;
  if (!dashboardThemeIsCustom(dashboardTheme())) {
    delete dashState.dashboard.tema;
  }
  markDirty();
  applyDashboardTheme();
  renderStudioWidgets();
  renderStudioInspector();
}

function renderDashboardThemeSection(body) {
  const dashboard = dashState.dashboard;
  if (!dashboard) return;
  const theme = dashboardTheme();
  body.appendChild(el("div", "panel-title", "Diseño del dashboard"));
  body.appendChild(
    el(
      "p",
      "studio-hint",
      "Colores del lienzo: fondo, tarjetas y texto. Se guardan con el dashboard para todos los usuarios."
    )
  );
  const form = el("div", "studio-theme-form");
  [
    ["fondo", "Fondo"],
    ["superficie", "Superficie"],
    ["texto", "Texto"],
    ["acento", "Acento"],
  ].forEach(([key, label]) => {
    form.appendChild(
      studioRow(
        label,
        studioInput(theme[key], "color", (value) => {
          if (!dashboardHexToRgb(value)) return;
          applyDashboardThemeChange((next) => {
            next[key] = value;
          });
        })
      )
    );
  });
  const reset = el("button", "btn btn--ghost btn--sm", "Restablecer");
  reset.type = "button";
  reset.addEventListener("click", () => {
    if (!dashboard.tema) return;
    dashPushHistory();
    delete dashboard.tema;
    markDirty();
    applyDashboardTheme();
    renderStudioWidgets();
    renderStudioInspector();
  });
  form.appendChild(reset);
  body.appendChild(form);
}

function renderStudioDashboardSettings(body) {
  const dashboard = dashState.dashboard;
  if (!dashboard) return;

  if (isEditor()) {
    renderDashboardThemeSection(body);
  }

  body.appendChild(el("div", "panel-title", "Filtros del dashboard"));
  const filters = dashboard.filters || [];
  if (!filters.length) {
    body.appendChild(
      el("p", "studio-hint", "Aún no hay filtros configurados.")
    );
  }
  filters.forEach((filter, index) => {
    const row = el("div", "studio-derived-row");
    row.appendChild(
      el(
        "span",
        "studio-derived-label",
        `${datasetLabel(filter.dataset || dashState.rid)} · ${
          filter.label || filter.field
        } (${filter.tipo})`
      )
    );
    const remove = el("button", "btn btn--ghost btn--sm", "Quitar");
    remove.type = "button";
    remove.addEventListener("click", () => removeDashboardFilter(index));
    row.appendChild(remove);
    body.appendChild(row);
  });
  const filterForm = el("div", "studio-derived-form");
  const fieldSelect = studioColumnSelect("", () => {});
  const typeSelect = studioSelect(
    [
      ["multi", "Lista"],
      ["date_range", "Rango de fechas"],
      ["search", "Búsqueda"],
    ],
    "multi",
    () => {}
  );
  filterForm.appendChild(studioRow("Columna", fieldSelect));
  filterForm.appendChild(studioRow("Tipo", typeSelect));
  const addFilter = el(
    "button",
    "btn btn--danger btn--sm",
    "Agregar filtro"
  );
  addFilter.type = "button";
  addFilter.addEventListener("click", () => {
    if (!fieldSelect.value) {
      showError("Selecciona una columna.");
      return;
    }
    dashPushHistory();
    dashboard.filters = filters;
    filters.push({
      id: "f_" + Math.random().toString(36).slice(2, 7),
      field: fieldSelect.value,
      tipo: typeSelect.value,
      label: fieldSelect.value,
    });
    markDirty();
    renderStudioInspector();
    loadDashboardFilters().catch((error) => showError(error.message));
  });
  filterForm.appendChild(addFilter);
  body.appendChild(filterForm);

  body.appendChild(el("div", "panel-title", "Campos calculados"));
  const derived = dashboard.derived_fields || [];
  if (!derived.length) {
    body.appendChild(
      el("p", "studio-hint", "Aún no hay campos calculados.")
    );
  }
  derived.forEach((field, index) => {
    const row = el("div", "studio-derived-row");
    row.appendChild(
      el(
        "span",
        "studio-derived-label",
        `${datasetLabel(field.dataset || dashState.rid)} · ${
          field.label || field.id
        } (${field.tipo})`
      )
    );
    const save = el("button", "btn btn--ghost btn--sm", "Biblioteca");
    save.type = "button";
    save.addEventListener("click", () => {
      api("/api/derived-fields", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ fields: [field] }),
      })
        .then(() => showModal({
          title: "Biblioteca",
          body: "Campo guardado en la biblioteca.",
          actions: [{ label: "Cerrar", className: "btn--danger", onClick: closeModal }],
        }))
        .catch((error) => showError(error.message));
    });
    const remove = el("button", "btn btn--ghost btn--sm", "Quitar");
    remove.type = "button";
    remove.addEventListener("click", () => {
      dashPushHistory();
      derived.splice(index, 1);
      markDirty();
      renderStudioInspector();
    });
    row.appendChild(save);
    row.appendChild(remove);
    body.appendChild(row);
  });

  const form = el("div", "studio-derived-form");
  const typeSelectDerived = studioSelect(
    [
      ["date_diff", "Diferencia de fechas"],
      ["date_part", "Parte de fecha"],
      ["arithmetic", "Aritmética"],
      ["concat", "Concatenar"],
      ["text", "Texto"],
      ["if_else", "Condición"],
      ["copy", "Copia"],
      ["map", "Mapear / lookup"],
      ["contains_map", "Clasificar por texto"],
      ["regex_map", "Clasificar por regex"],
      ["case", "Caso múltiple"],
      ["coalesce", "Coalescer"],
      ["bucket", "Bucket"],
    ],
    "date_diff",
    () => {
      renderDerivedFields(fieldsContainer, typeSelectDerived.value);
    }
  );
  typeSelectDerived.id = "derived-type";
  form.appendChild(studioRow("Tipo", typeSelectDerived));
  const idInput = studioInput("", "text", () => {});
  idInput.id = "derived-id";
  form.appendChild(studioRow("Id", idInput));
  const labelInput = studioInput("", "text", () => {});
  labelInput.id = "derived-label";
  form.appendChild(studioRow("Etiqueta", labelInput));
  const fieldsContainer = el("div", "studio-derived-fields");
  form.appendChild(fieldsContainer);
  renderDerivedFields(fieldsContainer, "date_diff");
  const addDerived = el(
    "button",
    "btn btn--danger btn--sm",
    "Agregar campo"
  );
  addDerived.type = "button";
  addDerived.addEventListener("click", () => addDerivedField());
  form.appendChild(addDerived);
  const preview = el(
    "button",
    "btn btn--ghost btn--sm",
    "Vista previa"
  );
  preview.type = "button";
  preview.addEventListener("click", () => previewDerivedField());
  form.appendChild(preview);
  const library = el(
    "button",
    "btn btn--ghost btn--sm",
    "Importar de biblioteca"
  );
  library.type = "button";
  library.addEventListener("click", importDerivedLibrary);
  form.appendChild(library);
  body.appendChild(form);
}

function derivedFieldControl(id, control) {
  control.id = id;
  return control;
}

function renderDerivedFields(container, type) {
  container.innerHTML = "";
  if (type === "date_diff") {
    container.appendChild(
      studioRow(
        "Inicio",
        derivedFieldControl("derived-start", studioColumnSelect("", () => {}))
      )
    );
    container.appendChild(
      studioRow(
        "Fin",
        derivedFieldControl("derived-end", studioColumnSelect("", () => {}))
      )
    );
    container.appendChild(
      studioRow(
        "Unidad",
        derivedFieldControl(
          "derived-unit",
          studioSelect(
            [
              ["hours", "Horas"],
              ["days", "Días"],
              ["minutes", "Minutos"],
              ["seconds", "Segundos"],
            ],
            "hours",
            () => {}
          )
        )
      )
    );
  } else if (type === "date_part") {
    container.appendChild(
      studioRow(
        "Campo",
        derivedFieldControl("derived-field", studioColumnSelect("", () => {}))
      )
    );
    container.appendChild(
      studioRow(
        "Parte",
        derivedFieldControl(
          "derived-part",
          studioSelect(
            [
              ["year", "Año"],
              ["month", "Mes"],
              ["day", "Día"],
              ["hour", "Hora"],
              ["weekday", "Día de semana"],
              ["week", "Semana"],
            ],
            "month",
            () => {}
          )
        )
      )
    );
  } else if (type === "arithmetic") {
    container.appendChild(
      studioRow(
        "Operación",
        derivedFieldControl(
          "derived-op",
          studioSelect(
            [
              ["add", "Sumar"],
              ["subtract", "Restar"],
              ["multiply", "Multiplicar"],
              ["divide", "Dividir"],
            ],
            "add",
            () => {}
          )
        )
      )
    );
    container.appendChild(
      studioRow(
        "Columna izquierda",
        derivedFieldControl("derived-left", studioColumnSelect("", () => {}))
      )
    );
    container.appendChild(
      studioRow(
        "Columna derecha",
        derivedFieldControl("derived-right", studioColumnSelect("", () => {}))
      )
    );
    const constant = studioInput("", "number", () => {});
    constant.id = "derived-constant";
    container.appendChild(studioRow("Constante", constant));
  } else if (type === "concat") {
    container.appendChild(
      studioRow(
        "Campos",
        derivedFieldControl(
          "derived-fields",
          studioMultiSelect(
            dashState.columns.map((column) => [column.name, column.name]),
            [],
            () => {}
          )
        )
      )
    );
    const separator = studioInput("", "text", () => {});
    separator.id = "derived-separator";
    container.appendChild(studioRow("Separador", separator));
  } else if (type === "text") {
    container.appendChild(
      studioRow(
        "Campo",
        derivedFieldControl("derived-field", studioColumnSelect("", () => {}))
      )
    );
    container.appendChild(
      studioRow(
        "Operación",
        derivedFieldControl(
          "derived-op",
          studioSelect(
            [
              ["upper", "Mayúsculas"],
              ["lower", "Minúsculas"],
              ["trim", "Recortar"],
              ["length", "Longitud"],
            ],
            "upper",
            () => {}
          )
        )
      )
    );
  } else if (type === "if_else") {
    container.appendChild(
      studioRow(
        "Campo",
        derivedFieldControl("derived-cfield", studioColumnSelect("", () => {}))
      )
    );
    container.appendChild(
      studioRow(
        "Operador",
        derivedFieldControl(
          "derived-cop",
          studioSelect(
            [
              ["==", "Igual"],
              ["!=", "Distinto"],
              [">", "Mayor"],
              [">=", "Mayor o igual"],
              ["<", "Menor"],
              ["<=", "Menor o igual"],
              ["contains", "Contiene"],
            ],
            "==",
            () => {}
          )
        )
      )
    );
    const value = studioInput("", "text", () => {});
    value.id = "derived-cvalue";
    container.appendChild(studioRow("Valor", value));
    const thenValue = studioInput("", "text", () => {});
    thenValue.id = "derived-then";
    container.appendChild(studioRow("Si cumple", thenValue));
    const elseValue = studioInput("", "text", () => {});
    elseValue.id = "derived-else";
    container.appendChild(studioRow("Si no cumple", elseValue));
  } else if (type === "copy") {
    container.appendChild(
      studioRow(
        "Origen",
        derivedFieldControl("derived-source", studioColumnSelect("", () => {}))
      )
    );
  } else if (type === "map" || type === "lookup") {
    container.appendChild(
      studioRow(
        "Campo",
        derivedFieldControl("derived-field", studioColumnSelect("", () => {}))
      )
    );
    const mapping = studioTextarea("", 4, () => {});
    mapping.id = "derived-mapping";
    mapping.placeholder = '{"valor_origen": "valor_destino"}';
    container.appendChild(studioRow("Mapeo (JSON)", mapping));
    const def = studioInput("", "text", () => {});
    def.id = "derived-default";
    hiddenInput("derived-default", def, container);
  } else if (type === "contains_map" || type === "regex_map") {
    container.appendChild(
      studioRow(
        "Campo",
        derivedFieldControl("derived-field", studioColumnSelect("", () => {}))
      )
    );
    const rules = studioTextarea("", 4, () => {});
    rules.id = "derived-rules";
    rules.placeholder =
      type === "contains_map"
        ? '[{"contains": "texto", "value": "Categoria"}]'
        : '[{"pattern": "regex", "value": "Categoria"}]';
    container.appendChild(studioRow("Reglas (JSON)", rules));
    const def = studioInput("", "text", () => {});
    def.id = "derived-default";
    hiddenInput("derived-default", def, container);
  } else if (type === "case") {
    const branches = studioTextarea("", 4, () => {});
    branches.id = "derived-branches";
    branches.placeholder =
      '[{"condition": {"field": "col", "op": "==", "value": "x"}, "then": "A"}]';
    container.appendChild(studioRow("Ramas (JSON)", branches));
    const elseValue = studioInput("", "text", () => {});
    elseValue.id = "derived-else";
    hiddenInput("derived-else", elseValue, container);
  } else if (type === "coalesce") {
    container.appendChild(
      studioRow(
        "Campos",
        derivedFieldControl(
          "derived-fields",
          studioMultiSelect(
            dashState.columns.map((column) => [column.name, column.name]),
            [],
            () => {}
          )
        )
      )
    );
    const def = studioInput("", "text", () => {});
    def.id = "derived-default";
    hiddenInput("derived-default", def, container);
  } else if (type === "bucket") {
    container.appendChild(
      studioRow(
        "Campo",
        derivedFieldControl("derived-field", studioColumnSelect("", () => {}))
      )
    );
    const edges = studioInput("30,60,90", "text", () => {});
    edges.id = "derived-edges";
    container.appendChild(studioRow("Cortes", edges));
    const labels = studioInput("0-30,31-60,61-90,>90", "text", () => {});
    labels.id = "derived-labels";
    container.appendChild(studioRow("Etiquetas", labels));
  }
}

function hiddenInput(id, input, container) {
  const wrap = studioRow("Valor por defecto", input);
  wrap.hidden = false;
  container.appendChild(wrap);
}

function inputValue(id) {
  const node = document.getElementById(id);
  return node ? node.value : "";
}

function collectDerivedField() {
  const dashboard = dashState.dashboard;
  if (!dashboard) return null;
  const id = String(inputValue("derived-id")).trim();
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(id)) {
    showError("El id debe iniciar con letra o guion bajo y no tener espacios.");
    return;
  }
  const type = inputValue("derived-type");
  const field = {
    id,
    label: String(inputValue("derived-label")).trim() || id,
    tipo: type,
    dataset: currentStudioDataset(),
  };
  if (type === "date_diff") {
    field.start = inputValue("derived-start");
    field.end = inputValue("derived-end");
    field.unit = inputValue("derived-unit") || "hours";
  } else if (type === "date_part") {
    field.field = inputValue("derived-field");
    field.part = inputValue("derived-part") || "month";
  } else if (type === "arithmetic") {
    field.op = inputValue("derived-op") || "add";
    field.left = inputValue("derived-left");
    const right = inputValue("derived-right");
    if (right) {
      field.right = right;
    } else {
      field.constant = Number(inputValue("derived-constant")) || 0;
    }
  } else if (type === "concat") {
    const node = document.getElementById("derived-fields");
    field.fields = node
      ? Array.from(node.selectedOptions).map((option) => option.value)
      : [];
    field.separator = inputValue("derived-separator");
  } else if (type === "text") {
    field.field = inputValue("derived-field");
    field.op = inputValue("derived-op") || "upper";
  } else if (type === "if_else") {
    field.condition = {
      field: inputValue("derived-cfield"),
      op: inputValue("derived-cop") || "==",
      value: inputValue("derived-cvalue"),
    };
    field.then = inputValue("derived-then");
    field.else = inputValue("derived-else");
  } else if (type === "copy") {
    field.source = inputValue("derived-source");
  } else if (type === "map" || type === "lookup") {
    field.field = inputValue("derived-field");
    try {
      field.mapping = JSON.parse(inputValue("derived-mapping") || "{}");
    } catch (error) {
      showError("El mapeo debe ser JSON válido.");
      return;
    }
    field.default = inputValue("derived-default");
    field.case_sensitive = false;
  } else if (type === "contains_map" || type === "regex_map") {
    field.field = inputValue("derived-field");
    try {
      field.rules = JSON.parse(inputValue("derived-rules") || "[]");
    } catch (error) {
      showError("Las reglas deben ser JSON válido.");
      return;
    }
    field.default = inputValue("derived-default");
  } else if (type === "case") {
    try {
      field.branches = JSON.parse(inputValue("derived-branches") || "[]");
    } catch (error) {
      showError("Las ramas deben ser JSON válido.");
      return;
    }
    field.else = inputValue("derived-else");
  } else if (type === "coalesce") {
    const node = document.getElementById("derived-fields");
    field.fields = node
      ? Array.from(node.selectedOptions).map((option) => option.value)
      : [];
    field.default = inputValue("derived-default");
  } else if (type === "bucket") {
    field.field = inputValue("derived-field");
    field.edges = inputValue("derived-edges")
      .split(",")
      .map((value) => Number(value.trim()))
      .filter((value) => Number.isFinite(value));
    field.labels = inputValue("derived-labels")
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean);
  }
  if (
    (type === "date_diff" && (!field.start || !field.end)) ||
    (type === "date_part" && !field.field) ||
    (type === "arithmetic" && !field.left) ||
    (type === "concat" && (!field.fields || !field.fields.length)) ||
    (type === "text" && !field.field) ||
    (type === "if_else" && !field.condition.field) ||
    (type === "copy" && !field.source) ||
    ((type === "map" || type === "lookup") && !field.field) ||
    ((type === "contains_map" || type === "regex_map") &&
      (!field.field || !field.rules || !field.rules.length)) ||
    (type === "case" && (!field.branches || !field.branches.length)) ||
    (type === "coalesce" && (!field.fields || !field.fields.length)) ||
    (type === "bucket" && (!field.field || !field.edges.length))
  ) {
    showError("Completa los campos requeridos.");
    return null;
  }
  return field;
}

function addDerivedField() {
  const field = collectDerivedField();
  if (!field) return;
  dashPushHistory();
  dashState.dashboard.derived_fields =
    dashState.dashboard.derived_fields || [];
  dashState.dashboard.derived_fields.push(field);
  registerDerivedColumn(field);
  markDirty();
  renderStudioInspector();
}

function previewDerivedField() {
  const field = collectDerivedField();
  if (!field || !dashState.rid) return;
  api("/api/dashboard/derived/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ field }),
  })
    .then((data) => {
      const columns = data.columns || [];
      const rows = data.rows || [];
      const head = columns
        .map((name) => `<th>${escapeAttr(name)}</th>`)
        .join("");
      const body = rows.length
        ? rows
            .map(
              (row) =>
                `<tr>${columns
                  .map(
                    (name) =>
                      `<td>${escapeAttr(formatCell(row[name]))}</td>`
                  )
                  .join("")}</tr>`
            )
            .join("")
        : `<tr><td colspan="${Math.max(
            1,
            columns.length
          )}" class="table-empty">Sin filas para previsualizar.</td></tr>`;
      showModal({
        title: "Vista previa del campo calculado",
        html: true,
        body: `<div class="preview-wrap"><table class="data-table preview-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`,
        actions: [
          { label: "Cerrar", className: "btn--ghost", onClick: closeModal },
        ],
      });
    })
    .catch((error) => showError(error.message));
}

function registerDerivedColumn(field) {
  if (!field || !field.id) return;
  const rid = field.dataset || dashState.rid;
  if (!rid) return;
  const columns = datasetColumns(rid);
  if (columns.some((column) => column.name === field.id)) return;
  const numeric = ["date_diff", "arithmetic", "bucket"].indexOf(field.tipo) >= 0;
  columns.push({
    name: field.id,
    dtype: "derived",
    kind: numeric ? "numeric" : "categorical",
    unique: 0,
  });
  if (rid === dashState.rid) {
    dashState.columns = columns;
  }
  renderColumnList();
  renderStudioFields();
}

function importDerivedLibrary() {
  api("/api/derived-fields")
    .then((data) => {
      const fields = data.fields || [];
      if (!fields.length) {
        showError("La biblioteca está vacía.");
        return;
      }
      const options = fields
        .map(
          (field, index) =>
            `<option value="${index}">${escapeAttr(
              field.label || field.id
            )} (${escapeAttr(field.tipo)})</option>`
        )
        .join("");
      showModal({
        title: "Importar campo calculado",
        html: true,
        body: `<select id="derived-library-select">${options}</select>`,
        actions: [
          { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
          {
            label: "Importar",
            className: "btn--danger",
            onClick: () => {
              const select = document.getElementById("derived-library-select");
              const field = fields[Number(select.value)];
              if (!field) return;
              const imported = JSON.parse(JSON.stringify(field));
              imported.dataset = currentStudioDataset();
              dashPushHistory();
              dashState.dashboard.derived_fields =
                dashState.dashboard.derived_fields || [];
              dashState.dashboard.derived_fields.push(imported);
              registerDerivedColumn(imported);
              markDirty();
              closeModal();
              renderStudioInspector();
            },
          },
        ],
      });
    })
    .catch((error) => showError(error.message));
}

function assignFieldToSelected(name) {
  const widget = widgetById(dashState.selectedWidgetId);
  if (!widget || !isDataWidget(widget)) {
    showError("Selecciona una gráfica o KPI en el lienzo.");
    return;
  }
  if (widget.tipo === "table") {
    showError("La tabla no usa ejes. Usa una gráfica o KPI.");
    return;
  }
  dashPushHistory();
  widget.spec = widget.spec || {};
  if (widget.tipo === "kpi") {
    widget.spec.field = name;
    if (!widget.spec.agg || widget.spec.agg === "count") {
      widget.spec.agg = "sum";
    }
  } else if (!widget.spec.x) {
    widget.spec.x = name;
  } else if (!widget.spec.y) {
    widget.spec.y = name;
    if (!widget.spec.agg || widget.spec.agg === "count") {
      widget.spec.agg = "sum";
    }
  } else {
    widget.spec.color = name;
  }
  markDirty();
  renderStudioWidgets();
  renderStudioInspector();
}

function studioRow(label, control) {
  const row = el("div", "studio-row");
  row.appendChild(el("span", "studio-row-label", label));
  row.appendChild(control);
  return row;
}

function studioSelect(options, value, onChange) {
  const select = document.createElement("select");
  options.forEach(([val, text]) => {
    const option = document.createElement("option");
    option.value = val;
    option.textContent = text;
    if (String(value || "") === String(val)) option.selected = true;
    select.appendChild(option);
  });
  select.addEventListener("change", () => onChange(select.value));
  return select;
}

function studioColumnSelect(value, onChange, allowEmpty = true) {
  const options = [];
  if (allowEmpty) options.push(["", "(ninguno)"]);
  dashState.columns.forEach((column) => {
    options.push([column.name, `${column.name} (${column.kind})`]);
  });
  return studioSelect(options, value, onChange);
}

function studioColumnDrop(value, onChange) {
  const select = studioColumnSelect(value, onChange);
  select.addEventListener("dragover", (event) => {
    event.preventDefault();
    select.classList.add("is-drop");
  });
  select.addEventListener("dragleave", () => select.classList.remove("is-drop"));
  select.addEventListener("drop", (event) => {
    event.preventDefault();
    select.classList.remove("is-drop");
    const name = event.dataTransfer.getData("text/plain");
    if (!name) return;
    select.value = name;
    onChange(name);
  });
  return select;
}

function studioInput(value, type, onChange, attrs = {}) {
  const input = document.createElement("input");
  input.type = type || "text";
  input.value = value === null || value === undefined ? "" : String(value);
  Object.entries(attrs).forEach(([key, val]) => input.setAttribute(key, val));
  input.addEventListener("change", () => onChange(input.value));
  return input;
}

function studioTextarea(value, rows, onChange) {
  const area = document.createElement("textarea");
  area.rows = rows || 3;
  area.value = value || "";
  area.addEventListener("change", () => onChange(area.value));
  return area;
}

function studioCheckbox(checked, label, onChange) {
  const wrap = el("label", "studio-check");
  const input = document.createElement("input");
  input.type = "checkbox";
  input.checked = !!checked;
  input.addEventListener("change", () => onChange(input.checked));
  wrap.appendChild(input);
  wrap.appendChild(el("span", null, label));
  return wrap;
}

function editSelectedWidget(mutator) {
  const widget = widgetById(dashState.selectedWidgetId);
  if (!widget) return;
  dashPushHistory();
  mutator(widget);
  markDirty();
  renderStudioWidgets();
  renderStudioInspector();
}

function renderStudioInspectorTabs(container, widget) {
  container.innerHTML = "";
  if (!widget) {
    container.hidden = true;
    return;
  }
  container.hidden = false;
  const tabs = isDataWidget(widget)
    ? [
        ["datos", "Datos"],
        ["diseno", "Diseño"],
        ["formato", "Formato"],
      ]
    : [["diseno", "Diseño"]];
  if (!tabs.some(([id]) => id === dashState.inspectorTab)) {
    dashState.inspectorTab = tabs[0][0];
  }
  tabs.forEach(([id, label]) => {
    const button = el("button", "studio-tab", label);
    button.type = "button";
    if (id === dashState.inspectorTab) button.classList.add("is-active");
    button.addEventListener("click", () => {
      dashState.inspectorTab = id;
      renderStudioInspector();
    });
    container.appendChild(button);
  });
}

function renderStudioInspector() {
  const tabsNode = document.getElementById("studio-inspector-tabs");
  const body = document.getElementById("studio-inspector-body");
  if (!tabsNode || !body) return;
  const widget = widgetById(dashState.selectedWidgetId);
  if (syncStudioColumns(widget)) {
    renderStudioFields();
  }
  renderStudioInspectorTabs(tabsNode, widget);
  body.innerHTML = "";
  if (!widget) {
    renderStudioDashboardSettings(body);
    return;
  }
  if (dashState.inspectorTab === "datos") {
    renderInspectorData(body, widget);
  } else if (dashState.inspectorTab === "diseno") {
    renderInspectorDesign(body, widget);
  } else {
    renderInspectorFormat(body, widget);
  }

  const actions = el("div", "studio-inspector-actions");
  const duplicate = el("button", "btn btn--ghost btn--sm studio-inspector-action--wide", "Duplicar");
  duplicate.type = "button";
  duplicate.addEventListener("click", () => duplicateWidget(widget.id));
  const remove = el("button", "btn btn--ghost btn--sm studio-inspector-action--wide", "Eliminar");
  remove.type = "button";
  remove.addEventListener("click", () => deleteWidget(widget.id));
  const front = el("button", "btn btn--ghost btn--sm", "Al frente");
  front.type = "button";
  front.addEventListener("click", () =>
    editSelectedWidget((item) => {
      const highest = dashboardWidgets().reduce(
        (max, other) => Math.max(max, Number(other.z) || 0),
        0
      );
      item.z = highest + 1;
    })
  );
  const back = el("button", "btn btn--ghost btn--sm", "Al fondo");
  back.type = "button";
  back.addEventListener("click", () =>
    editSelectedWidget((item) => {
      item.z = 0;
    })
  );
  actions.appendChild(duplicate);
  actions.appendChild(front);
  actions.appendChild(back);
  actions.appendChild(remove);
  body.appendChild(actions);
}

function renderInsightsEditor(body, widget) {
  const spec = widget.spec || (widget.spec = {});
  const rules = Array.isArray(spec.rules) ? spec.rules : [];
  const categorical = dashState.columns.find(
    (column) => column.kind === "categorical"
  );
  const numeric = dashState.columns.find((column) => column.kind === "numeric");
  const dateColumn = dashState.columns.find((column) => column.kind === "date");
  body.appendChild(
    el(
      "p",
      "studio-hint",
      "Reglas genéricas: se aplican a las columnas de este reporte."
    )
  );
  const presets = el("div", "studio-presets");
  const addPreset = (label, rule) => {
    const button = el("button", "btn btn--ghost btn--sm", label);
    button.type = "button";
    button.addEventListener("click", () => {
      dashPushHistory();
      rules.push(rule);
      spec.rules = rules;
      markDirty();
      renderStudioInspector();
    });
    presets.appendChild(button);
  };
  if (categorical) {
    addPreset("Top categorías", {
      id: "top",
      tipo: "top_n",
      dimension: categorical.name,
      n: 3,
    });
    addPreset("Participación", {
      id: "share",
      tipo: "share",
      dimension: categorical.name,
      min_share: 0.4,
    });
  }
  if (dateColumn) {
    addPreset("Tendencia", {
      id: "trend",
      tipo: "trend",
      date_field: dateColumn.name,
      grain: "month",
    });
  }
  if (numeric) {
    addPreset("Añejamiento", {
      id: "aging",
      tipo: "aging",
      field: numeric.name,
      buckets: [30, 60, 90],
    });
  }
  addPreset("Calidad de datos", {
    id: "dq",
    tipo: "data_quality",
    fields: dashState.columns.slice(0, 5).map((column) => column.name),
    threshold: 0.05,
  });
  body.appendChild(presets);

  const textarea = studioTextarea(
    JSON.stringify(rules, null, 2),
    10,
    () => {}
  );
  textarea.id = "insights-rules-json";
  body.appendChild(studioRow("Reglas (JSON)", textarea));
  const apply = el("button", "btn btn--danger btn--sm", "Aplicar reglas");
  apply.type = "button";
  apply.addEventListener("click", () => {
    try {
      const parsed = JSON.parse(inputValue("insights-rules-json") || "[]");
      if (!Array.isArray(parsed)) throw new Error("Debe ser una lista.");
      dashPushHistory();
      spec.rules = parsed;
      markDirty();
      renderStudioWidgets();
      renderStudioInspector();
    } catch (error) {
      showError("JSON inválido: " + error.message);
    }
  });
  body.appendChild(apply);
  rules.forEach((rule, index) => {
    const row = el("div", "studio-derived-row");
    row.appendChild(
      el(
        "span",
        "studio-derived-label",
        `${rule.tipo || "regla"} ${rule.id ? "· " + rule.id : ""}`
      )
    );
    const remove = el("button", "btn btn--ghost btn--sm", "Quitar");
    remove.type = "button";
    remove.addEventListener("click", () => {
      dashPushHistory();
      rules.splice(index, 1);
      spec.rules = rules;
      markDirty();
      renderStudioInspector();
    });
    row.appendChild(remove);
    body.appendChild(row);
  });
}

function renderWidgetDatasetRow(widget) {
  const options = readyDatasets().map((dataset) => [
    dataset.seccion_id,
    dataset.nombre || dataset.seccion_id,
  ]);
  return studioRow(
    "Dataset",
    studioSelect(
      options,
      widget.dataset || currentStudioDataset(),
      (value) => {
        dashState.studioDataset = value;
        editSelectedWidget((item) => {
          item.dataset = value;
        });
        renderStudioDatasetPicker();
        renderStudioFields();
      }
    )
  );
}

function renderInspectorData(body, widget) {
  body.appendChild(renderWidgetDatasetRow(widget));
  if (widget.tipo === "insights") {
    renderInsightsEditor(body, widget);
    return;
  }
  const spec = widget.spec || {};
  if (widget.tipo === "table") {
    body.appendChild(
      el(
        "p",
        "studio-hint",
        "La tabla muestra una vista previa del dataset procesado."
      )
    );
    return;
  }
  if (widget.tipo === "kpi") {
    body.appendChild(
      studioRow(
        "Campo",
        studioColumnDrop(spec.field || "", (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.field = value || null;
          })
        )
      )
    );
    body.appendChild(
      studioRow(
        "Agregación",
        studioSelect(
          STUDIO_AGGS.map((agg) => [agg, agg]),
          spec.agg || "count",
          (value) =>
            editSelectedWidget((item) => {
              item.spec = item.spec || {};
              item.spec.agg = value;
            })
        )
      )
    );
    body.appendChild(
      studioRow(
        "Etiqueta",
        studioInput(spec.label || "", "text", (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.label = value;
          })
        )
      )
    );
    return;
  }
  body.appendChild(
    studioRow(
      "Tipo de gráfica",
      studioSelect(STUDIO_CHART_TYPES, spec.tipo || "bar", (value) =>
        editSelectedWidget((item) => {
          item.spec = item.spec || {};
          item.spec.tipo = value;
        })
      )
    )
  );
  body.appendChild(renderUnpivotEditor(widget));
  if (spec.tipo === "pivot") {
    body.appendChild(
      studioRow(
        "Filas",
        studioColumnDrop(spec.rows || "", (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.rows = value || null;
          })
        )
      )
    );
    body.appendChild(
      studioRow(
        "Columnas",
        studioColumnSelect(spec.columns || "", (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.columns = value || null;
          })
        )
      )
    );
    body.appendChild(renderMeasuresEditor(widget));
    body.appendChild(
      studioCheckbox(
        !!spec.include_totals,
        "Incluir fila Total",
        (checked) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.include_totals = checked;
          })
      )
    );
    body.appendChild(
      studioRow(
        "Medida (única)",
        studioColumnDrop(spec.measure || "", (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.measure = value || null;
          })
        )
      )
    );
    body.appendChild(
      studioRow(
        "Agregación",
        studioSelect(
          STUDIO_AGGS.map((agg) => [agg, agg]),
          spec.agg || "count",
          (value) =>
            editSelectedWidget((item) => {
              item.spec = item.spec || {};
              item.spec.agg = value;
            })
        )
      )
    );
    return;
  }
  body.appendChild(
    studioRow(
      "Eje X",
      studioColumnDrop(spec.x || "", (value) =>
        editSelectedWidget((item) => {
          item.spec = item.spec || {};
          item.spec.x = value || null;
        })
      )
    )
  );
  body.appendChild(
    studioRow(
      "Medida / Y",
      studioColumnDrop(spec.y || "", (value) =>
        editSelectedWidget((item) => {
          item.spec = item.spec || {};
          item.spec.y = value || null;
        })
      )
    )
  );
  body.appendChild(
    studioRow(
      "Color / serie",
      studioColumnDrop(spec.color || "", (value) =>
        editSelectedWidget((item) => {
          item.spec = item.spec || {};
          item.spec.color = value || null;
        })
      )
    )
  );
  body.appendChild(
    studioRow(
      "Agregación",
      studioSelect(
        STUDIO_AGGS.map((agg) => [agg, agg]),
        spec.agg || "count",
        (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.agg = value;
          })
      )
    )
  );
  body.appendChild(
    studioRow(
      "Top N",
      studioInput(spec.top_n || "", "number", (value) =>
        editSelectedWidget((item) => {
          item.spec = item.spec || {};
          item.spec.top_n = value ? Number(value) : null;
        })
      , { min: "1", max: "50" })
    )
  );
  body.appendChild(
    studioRow(
      "Orden",
      studioSelect(
        [
          ["", "Automático"],
          ["asc", "Ascendente"],
          ["desc", "Descendente"],
        ],
        spec.orden || "",
        (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.orden = value || null;
          })
      )
    )
  );
}

function renderUnpivotEditor(widget) {
  const spec = widget.spec || (widget.spec = {});
  const wrap = el("div", "studio-unpivot");
  const unpivot = spec.unpivot || null;
  const numeric = dashState.columns
    .filter((column) => column.kind === "numeric")
    .map((column) => [column.name, column.name]);
  const fields = studioMultiSelect(
    numeric,
    (unpivot && unpivot.fields) || [],
    () => {}
  );
  fields.id = "unpivot-fields";
  const varInput = studioInput((unpivot && unpivot.var) || "fase", "text", () => {});
  varInput.id = "unpivot-var";
  const valueInput = studioInput(
    (unpivot && unpivot.value) || "duracion",
    "text",
    () => {}
  );
  valueInput.id = "unpivot-value";
  const labelsInput = studioTextarea(
    JSON.stringify((unpivot && unpivot.labels) || {}),
    2,
    () => {}
  );
  labelsInput.id = "unpivot-labels";
  labelsInput.placeholder = '{"fase_repair_hours": "Reparación"}';
  wrap.appendChild(studioRow("Medidas a filas", fields));
  wrap.appendChild(studioRow("Nombre de fila", varInput));
  wrap.appendChild(studioRow("Nombre de valor", valueInput));
  wrap.appendChild(studioRow("Etiquetas (JSON)", labelsInput));
  const apply = el(
    "button",
    "btn btn--ghost btn--sm",
    unpivot ? "Actualizar unpivot" : "Convertir medidas a filas"
  );
  apply.type = "button";
  apply.addEventListener("click", () => {
    const node = document.getElementById("unpivot-fields");
    const selected = node
      ? Array.from(node.selectedOptions).map((option) => option.value)
      : [];
    let labels = {};
    const rawLabels = inputValue("unpivot-labels").trim();
    if (rawLabels) {
      try {
        const parsed = JSON.parse(rawLabels);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          labels = parsed;
        }
      } catch (error) {
        showError("Las etiquetas deben ser un JSON válido.");
        return;
      }
    }
    dashPushHistory();
    if (!selected.length) {
      delete spec.unpivot;
    } else {
      spec.unpivot = {
        fields: selected,
        var: inputValue("unpivot-var") || "fase",
        value: inputValue("unpivot-value") || "duracion",
        labels,
      };
      if (spec.tipo === "pivot") {
        spec.rows = spec.rows || null;
        spec.columns = spec.unpivot.var;
        spec.measure = spec.unpivot.value;
        spec.agg = spec.agg || "avg";
        spec.measures = [];
      } else if (["pie", "doughnut", "bar", "bar_stacked", "bar_100", "bar_horizontal"].indexOf(spec.tipo) >= 0) {
        spec.x = spec.unpivot.var;
        spec.y = spec.unpivot.value;
        spec.agg = spec.agg || "avg";
      }
    }
    markDirty();
    renderStudioWidgets();
    renderStudioInspector();
  });
  const clear = el("button", "btn btn--ghost btn--sm", "Quitar unpivot");
  clear.type = "button";
  clear.addEventListener("click", () => {
    dashPushHistory();
    delete spec.unpivot;
    markDirty();
    renderStudioWidgets();
    renderStudioInspector();
  });
  wrap.appendChild(apply);
  wrap.appendChild(clear);
  return wrap;
}

function renderMeasuresEditor(widget) {
  const wrap = el("div", "studio-measures");
  const spec = widget.spec || (widget.spec = {});
  const measures = (Array.isArray(spec.measures) ? spec.measures : []).map(
    (measure) =>
      typeof measure === "string"
        ? { field: measure, agg: spec.agg || "count", label: measure }
        : measure
  );
  spec.measures = measures;
  if (!measures.length) {
    wrap.appendChild(
      el("p", "studio-hint", "Agrega medidas con su propia agregación.")
    );
  }
  measures.forEach((measure, index) => {
    const block = el("div", "studio-measure-block");
    const row = el("div", "studio-measure-row");
    const field = studioColumnSelect(measure.field || "", (value) => {
      editSelectedWidget((item) => {
        item.spec = item.spec || {};
        item.spec.measures =
          item.spec.measures || [];
        item.spec.measures[index] = Object.assign(
          {},
          item.spec.measures[index],
          { field: value || null }
        );
      });
    });
    const agg = studioSelect(
      STUDIO_AGGS.map((name) => [name, name]),
      measure.agg || "count",
      (value) => {
        editSelectedWidget((item) => {
          item.spec = item.spec || {};
          item.spec.measures = item.spec.measures || [];
          item.spec.measures[index] = Object.assign(
            {},
            item.spec.measures[index],
            { agg: value }
          );
        });
      }
    );
    const label = studioInput(measure.label || "", "text", (value) => {
      editSelectedWidget((item) => {
        item.spec = item.spec || {};
        item.spec.measures = item.spec.measures || [];
        item.spec.measures[index] = Object.assign(
          {},
          item.spec.measures[index],
          { label: value }
        );
      });
    });
    label.placeholder = "Etiqueta";
    const remove = el("button", "icon-btn icon-btn--danger", "✕");
    remove.type = "button";
    remove.title = "Quitar medida";
    remove.addEventListener("click", () => {
      dashPushHistory();
      measures.splice(index, 1);
      markDirty();
      renderStudioWidgets();
      renderStudioInspector();
    });
    row.appendChild(field);
    row.appendChild(agg);
    row.appendChild(label);
    row.appendChild(remove);
    block.appendChild(row);
    block.appendChild(renderMeasureFormat(measure, index));
    wrap.appendChild(block);
  });
  const add = el("button", "btn btn--ghost btn--sm", "Agregar medida");
  add.type = "button";
  add.addEventListener("click", () => {
    dashPushHistory();
    measures.push({ field: null, agg: "count", label: "# Casos" });
    markDirty();
    renderStudioWidgets();
    renderStudioInspector();
  });
  wrap.appendChild(add);
  return wrap;
}

function updateMeasureFormat(index, key, value) {
  editSelectedWidget((item) => {
    item.spec = item.spec || {};
    const list = Array.isArray(item.spec.measures)
      ? item.spec.measures
      : [];
    const measure = Object.assign({}, list[index] || {});
    const formato = Object.assign({}, measure.formato || {});
    if (value === null || value === undefined || value === "") {
      delete formato[key];
    } else {
      formato[key] = value;
    }
    if (Object.keys(formato).length) {
      measure.formato = formato;
    } else {
      delete measure.formato;
    }
    list[index] = measure;
    item.spec.measures = list;
  });
}

function renderMeasureFormat(measure, index) {
  const formato = measure.formato || {};
  const wrap = el("div", "studio-measure-format");
  const decimals = studioInput(
    formato.decimales === undefined ? "" : formato.decimales,
    "number",
    (value) =>
      updateMeasureFormat(
        index,
        "decimales",
        value === ""
          ? null
          : Math.max(0, Math.min(6, Number(value) || 0))
      ),
    { min: "0", max: "6" }
  );
  decimals.placeholder = "Decimales";
  const miles = studioCheckbox(
    formato.miles !== false,
    "Miles",
    (checked) => updateMeasureFormat(index, "miles", checked)
  );
  const prefix = studioInput(formato.prefijo || "", "text", (value) =>
    updateMeasureFormat(index, "prefijo", value)
  );
  prefix.placeholder = "Prefijo";
  const suffix = studioInput(formato.sufijo || "", "text", (value) =>
    updateMeasureFormat(index, "sufijo", value)
  );
  suffix.placeholder = "Sufijo";
  wrap.appendChild(decimals);
  wrap.appendChild(miles);
  wrap.appendChild(prefix);
  wrap.appendChild(suffix);
  return wrap;
}

function renderInspectorDesign(body, widget) {
  const spec = widget.spec || {};
  const style = widget.style || {};
  if (widget.tipo === "text" || widget.tipo === "title") {
    body.appendChild(
      studioRow(
        widget.tipo === "title" ? "Texto del título" : "Texto",
        studioTextarea(widget.texto || "", 3, (value) =>
          editSelectedWidget((item) => {
            item.texto = value;
          })
        )
      )
    );
  }
  if (widget.tipo === "chart") {
    body.appendChild(
      studioRow(
        "Título",
        studioInput(spec.titulo || "", "text", (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.titulo = value;
          })
        )
      )
    );
    body.appendChild(
      studioRow(
        "Subtítulo",
        studioInput(spec.subtitulo || "", "text", (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.subtitulo = value;
          })
        )
      )
    );
  }
  body.appendChild(
    studioRow(
      "Alineación",
      studioSelect(
        [
          ["left", "Izquierda"],
          ["center", "Centro"],
          ["right", "Derecha"],
        ],
        style.align || "left",
        (value) =>
          editSelectedWidget((item) => {
            item.style = item.style || {};
            item.style.align = value;
          })
      )
    )
  );
  const background = el("div", "studio-inline");
  const dashboardSurface = dashboardTheme().superficie;
  const backgroundValue =
    style.background && style.background !== "transparent"
      ? style.background
      : dashboardSurface;
  background.appendChild(
    studioInput(backgroundValue, "color", (value) =>
      editSelectedWidget((item) => {
        item.style = item.style || {};
        if (item.style.background !== "transparent") {
          item.style.background = value;
        }
      })
    )
  );
  background.appendChild(
    studioCheckbox(style.background === "transparent", "Transparente", (checked) =>
      editSelectedWidget((item) => {
        item.style = item.style || {};
        item.style.background = checked ? "transparent" : dashboardTheme().superficie;
      })
    )
  );
  body.appendChild(studioRow("Fondo", background));

  const border = style.border || {};
  body.appendChild(
    studioRow(
      "Color borde",
      studioInput(border.color || "#7FAFBC", "color", (value) =>
        editSelectedWidget((item) => {
          item.style = item.style || {};
          item.style.border = Object.assign(
            { width: 1, radius: 0 },
            item.style.border,
            { color: value }
          );
        })
      )
    )
  );
  body.appendChild(
    studioRow(
      "Grosor borde",
      studioInput(border.width || 0, "number", (value) =>
        editSelectedWidget((item) => {
          item.style = item.style || {};
          item.style.border = Object.assign(
            { color: "#7FAFBC", radius: 0 },
            item.style.border,
            { width: Math.max(0, Math.min(12, Number(value) || 0)) }
          );
        })
      , { min: "0", max: "12" })
    )
  );
  body.appendChild(
    studioRow(
      "Radio",
      studioInput(border.radius || 0, "number", (value) =>
        editSelectedWidget((item) => {
          item.style = item.style || {};
          item.style.border = Object.assign(
            { color: "#7FAFBC", width: 0 },
            item.style.border,
            { radius: Math.max(0, Math.min(48, Number(value) || 0)) }
          );
        })
      , { min: "0", max: "48" })
    )
  );
  body.appendChild(
    studioRow(
      "Padding",
      studioInput(
        style.padding === undefined ? 12 : style.padding,
        "number",
        (value) =>
          editSelectedWidget((item) => {
            item.style = item.style || {};
            item.style.padding = Math.max(0, Math.min(64, Number(value) || 0));
          }),
        { min: "0", max: "64" }
      )
    )
  );

  if (widget.tipo === "text" || widget.tipo === "title") {
    const titulo = style.titulo || {};
    body.appendChild(
      studioRow(
        "Tamaño",
        studioInput(
          titulo.size || (widget.tipo === "title" ? 22 : 13),
          "number",
          (value) =>
            editSelectedWidget((item) => {
              item.style = item.style || {};
              item.style.titulo = Object.assign({}, item.style.titulo, {
                size: Math.max(8, Math.min(72, Number(value) || 13)),
              });
            }),
          { min: "8", max: "72" }
        )
      )
    );
    body.appendChild(
      studioRow(
        "Color texto",
        studioInput(titulo.color || "#FFFFFF", "color", (value) =>
          editSelectedWidget((item) => {
            item.style = item.style || {};
            item.style.titulo = Object.assign({}, item.style.titulo, {
              color: value,
            });
          })
        )
      )
    );
    body.appendChild(
      studioRow(
        "Peso",
        studioSelect(
          [
            ["400", "Normal"],
            ["600", "Semibold"],
            ["700", "Bold"],
            ["800", "Extra bold"],
          ],
          String(titulo.weight || (widget.tipo === "title" ? 700 : 400)),
          (value) =>
            editSelectedWidget((item) => {
              item.style = item.style || {};
              item.style.titulo = Object.assign({}, item.style.titulo, {
                weight: Number(value),
              });
            })
        )
      )
    );
  }

  if (widget.tipo === "shape" || widget.tipo === "divider") {
    const shape = style.shape || {};
    body.appendChild(
      studioRow(
        "Color",
        studioInput(shape.fill || "#7FAFBC", "color", (value) =>
          editSelectedWidget((item) => {
            item.style = item.style || {};
            item.style.shape = Object.assign({}, item.style.shape, {
              fill: value,
            });
          })
        )
      )
    );
    body.appendChild(
      studioRow(
        "Grosor",
        studioInput(shape.thickness || 2, "number", (value) =>
          editSelectedWidget((item) => {
            item.style = item.style || {};
            item.style.shape = Object.assign({}, item.style.shape, {
              thickness: Math.max(0, Math.min(24, Number(value) || 0)),
            });
          })
        , { min: "0", max: "24" })
      )
    );
  }

  if (widget.tipo === "chart") {
    body.appendChild(
      studioRow(
        "Color base",
        studioInput(spec.color_base || "#E1251B", "color", (value) =>
          editSelectedWidget((item) => {
            item.spec = item.spec || {};
            item.spec.color_base = value;
          })
        )
      )
    );
    body.appendChild(
      studioCheckbox(spec.leyenda === true, "Mostrar leyenda", (checked) =>
        editSelectedWidget((item) => {
          item.spec = item.spec || {};
          item.spec.leyenda = checked;
        })
      )
    );
    body.appendChild(
      studioCheckbox(spec.etiquetas !== false, "Mostrar etiquetas", (checked) =>
        editSelectedWidget((item) => {
          item.spec = item.spec || {};
          item.spec.etiquetas = checked;
        })
      )
    );
  }
}

function renderInspectorFormat(body, widget) {
  if (!isDataWidget(widget)) {
    body.appendChild(
      el("p", "studio-hint", "El formato aplica a KPI, tablas y gráficas.")
    );
    return;
  }
  const formato = widget.formato || {};
  body.appendChild(
    studioRow(
      "Decimales",
      studioInput(
        formato.decimales === undefined ? 2 : formato.decimales,
        "number",
        (value) =>
          editSelectedWidget((item) => {
            item.formato = item.formato || {};
            item.formato.decimales = Math.max(
              0,
              Math.min(6, Number(value) || 0)
            );
          }),
        { min: "0", max: "6" }
      )
    )
  );
  body.appendChild(
    studioCheckbox(formato.miles !== false, "Separador de miles", (checked) =>
      editSelectedWidget((item) => {
        item.formato = item.formato || {};
        item.formato.miles = checked;
      })
    )
  );
  body.appendChild(
    studioRow(
      "Prefijo",
      studioInput(formato.prefijo || "", "text", (value) =>
        editSelectedWidget((item) => {
          item.formato = item.formato || {};
          item.formato.prefijo = value;
        })
      )
    )
  );
  body.appendChild(
    studioRow(
      "Sufijo",
      studioInput(formato.sufijo || "", "text", (value) =>
        editSelectedWidget((item) => {
          item.formato = item.formato || {};
          item.formato.sufijo = value;
        })
      )
    )
  );
  if (widget.tipo === "chart") {
    body.appendChild(
      el(
        "p",
        "studio-hint",
        "El formato aplica a KPI y tablas; los ejes de gráfica se ajustan en una fase posterior."
      )
    );
  }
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
  if (!isEditor()) return;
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
    showView("dashboard");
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
        body: JSON.stringify({ rid: surface.rid, spec }),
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
    enviosState.autorizados = data.autorizados || {};
    enviosState.tags = data.tags || [];
    enviosState.canalCorreo = {
      canales: Array.isArray(data.canales_correo)
        ? data.canales_correo
        : null,
      override: data.canal_correo_override || "",
      resuelto: data.canal_correo_resuelto || "",
      error: data.canal_correo_error || "",
    };
    enviosState.dirty = false;
    enviosState.saving = false;
    enviosState.sending = false;
    renderEnvios();
  } catch (error) {
    showError(error.message);
    showView("dashboard");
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
  const autorizados = enviosState.autorizados || {};
  const keys = Object.keys(autorizados);
  const canal = enviosState.canalCorreo || {};
  const parts = [];
  if (enviosState.dirty) parts.push("Cambios sin guardar");
  if (keys.length) {
    parts.push(`PPT autorizado: ${keys.join(", ")}`);
  } else {
    parts.push("Sin PPT autorizado");
  }
  if (estado.desactualizado) parts.push("Presentación desactualizada");
  if (canal.error) parts.push("Canal de correo DSS pendiente");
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

function enviosTextarea(label, value, rows) {
  const wrapper = el("label", "envios-field envios-field--wide");
  wrapper.appendChild(el("span", "envios-field-label", label));
  const area = document.createElement("textarea");
  area.rows = rows || 2;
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

function enviosSendBlockedReason() {
  const info = enviosState.canalCorreo || {};
  if (info.override) return "";
  const canales = Array.isArray(info.canales) ? info.canales : null;
  if (!canales) return "";
  if (!canales.length) {
    return (
      info.error ||
      "No hay canal de correo mail configurado en DSS; no se pueden enviar correos."
    );
  }
  if (!info.override && canales.length > 1) {
    const glob = (enviosState.correos && enviosState.correos.global) || {};
    if (!canales.includes(glob.canal_correo)) {
      return "Selecciona un canal de correo DSS antes de enviar.";
    }
  }
  return "";
}

function enviosUpdateSendButton() {
  const button = document.getElementById("btn-envios-send");
  if (!button) return;
  const blocked = enviosSendBlockedReason();
  button.disabled = enviosState.sending || enviosState.saving || Boolean(blocked);
  button.title = blocked || "";
}

function renderEnvios() {
  applyEnviosRole();
  renderEnviosGlobal();
  renderEnviosGroups();
  enviosSetStatus();
  enviosUpdateSendButton();
}

function applyEnviosRole() {
  const editor = isEditor();
  [
    "btn-envios-save",
    "btn-envios-send",
    "btn-envios-add-group",
  ].forEach((id) => {
    const button = document.getElementById(id);
    if (button) button.hidden = !editor;
  });
  enviosUpdateSendButton();
}

function enviosReadonlyField(label, value) {
  const field = enviosField(label, "text", value);
  field.input.disabled = true;
  return field.wrapper;
}

function renderEnviosGlobal() {
  const container = document.getElementById("envios-global");
  if (!container) return;
  container.innerHTML = "";
  const glob = (enviosState.correos && enviosState.correos.global) || {};
  const editor = isEditor();

  const sender = enviosField("Remitente", "email", glob.remitente);
  sender.input.disabled = !editor;
  sender.input.addEventListener("input", () => {
    glob.remitente = sender.input.value.trim();
    enviosMarkDirty();
  });
  container.appendChild(sender.wrapper);

  const info = enviosState.canalCorreo || {};
  const canales = Array.isArray(info.canales) ? info.canales : null;
  if (info.override) {
    container.appendChild(
      enviosReadonlyField("Canal de correo DSS", info.override)
    );
  } else if (canales === null) {
    if (info.resuelto) {
      container.appendChild(
        enviosReadonlyField("Canal de correo DSS", info.resuelto)
      );
    }
  } else if (!canales.length) {
    container.appendChild(
      el(
        "p",
        "envios-hint",
        info.error ||
          "No hay canal de correo mail configurado en DSS; no se pueden enviar correos."
      )
    );
  } else if (canales.length === 1) {
    container.appendChild(
      enviosReadonlyField("Canal de correo DSS", canales[0])
    );
  } else {
    const selected = canales.includes(glob.canal_correo)
      ? glob.canal_correo
      : "";
    const options = [{ value: "", label: "Selecciona un canal" }].concat(
      canales.map((id) => ({ value: id, label: id }))
    );
    const channel = enviosSelect(
      "Canal de correo DSS",
      options,
      selected
    );
    channel.select.disabled = !editor;
    channel.select.addEventListener("change", () => {
      glob.canal_correo = channel.select.value;
      enviosMarkDirty();
      enviosUpdateSendButton();
    });
    container.appendChild(channel.wrapper);
    if (info.error) {
      container.appendChild(el("p", "envios-hint", info.error));
    }
  }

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

  const subject = enviosField("Asunto", "text", group.asunto);
  subject.input.disabled = !editor;
  subject.input.addEventListener("input", () => {
    group.asunto = subject.input.value;
    enviosMarkDirty();
  });
  grid.appendChild(subject.wrapper);

  const body = enviosTextarea("Cuerpo del correo", group.cuerpo, 4);
  body.area.disabled = !editor;
  body.area.placeholder = "Texto opcional que se incluirá en el cuerpo del correo";
  body.area.addEventListener("input", () => {
    group.cuerpo = body.area.value;
    enviosMarkDirty();
  });
  grid.appendChild(body.wrapper);

  [
    ["to", "Para (to)"],
    ["cc", "Copia (cc)"],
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

  let pptValue = "";
  if ((group.adjuntos || []).includes("ppt_general")) pptValue = "general";
  else if ((group.adjuntos || []).includes("ppt_tag")) {
    pptValue = group.audiencia || "general";
  }
  const pptOptions = [{ value: "", label: "(ninguno)" }];
  if (enviosState.autorizados.general) {
    pptOptions.push({ value: "general", label: "PPT general" });
  }
  enviosState.tags.forEach((tag) => {
    pptOptions.push({ value: tag, label: `PPT ${tag}` });
  });
  if (pptValue && !pptOptions.some((item) => item.value === pptValue)) {
    pptOptions.push({
      value: pptValue,
      label: `PPT ${pptValue} (sin autorizar)`,
    });
  }
  const audiencia = enviosSelect("Audiencia PPT", pptOptions, pptValue);
  audiencia.select.disabled = !editor;
  audiencia.select.addEventListener("change", () => {
    const value = audiencia.select.value;
    const selected = new Set(group.adjuntos || []);
    selected.delete("ppt_general");
    selected.delete("ppt_tag");
    if (value === "general") {
      selected.add("ppt_general");
      group.audiencia = "general";
    } else if (value) {
      selected.add("ppt_tag");
      group.audiencia = value;
    }
    group.adjuntos = Array.from(selected);
    enviosMarkDirty();
    renderEnviosGroups();
  });
  grid.appendChild(audiencia.wrapper);

  if (pptValue) {
    const authorized = enviosState.autorizados[pptValue];
    grid.appendChild(
      el(
        "p",
        "envios-hint",
        authorized
          ? `Versión autorizada: ${authorized}`
          : "Sin versión autorizada para esta audiencia."
      )
    );
  }

  const sectionOptions = enviosState.secciones.map((item) => ({
    value: item.seccion_id,
    label: item.nombre || item.seccion_id,
  }));
  if (!sectionOptions.length) {
    sectionOptions.push({ value: "", label: "Sin reportes" });
  }
  const currentSection =
    group.seccion_id && group.seccion_id !== "consolidado"
      ? group.seccion_id
      : sectionOptions[0].value;
  if (group.seccion_id !== currentSection) {
    group.seccion_id = currentSection;
  }
  const section = enviosSelect(
    "Reporte Excel",
    sectionOptions,
    currentSection
  );
  section.select.disabled = !editor;
  section.select.addEventListener("change", () => {
    group.seccion_id = section.select.value;
    enviosMarkDirty();
  });
  grid.appendChild(section.wrapper);

  const excel = el("div", "envios-field envios-field--wide");
  excel.appendChild(el("span", "envios-field-label", "Excel"));
  const excelList = el("div", "envios-artifacts");
  [
    ["excel_seccion", "Excel por reporte"],
    ["excel_consolidado", "Excel consolidado"],
  ].forEach(([key, label]) => {
    const option = enviosField(
      label,
      "checkbox",
      (group.adjuntos || []).includes(key)
    );
    option.input.disabled = !editor;
    option.input.addEventListener("change", () => {
      const selected = new Set(group.adjuntos || []);
      if (option.input.checked) selected.add(key);
      else selected.delete(key);
      group.adjuntos = Array.from(selected);
      enviosMarkDirty();
    });
    excelList.appendChild(option.wrapper);
  });
  excel.appendChild(excelList);
  grid.appendChild(excel);

  card.appendChild(grid);

  return card;
}

function addEnviosGroup() {
  if (!isEditor()) return;
  if (!enviosState.correos) return;
  if (!Array.isArray(enviosState.correos.grupos)) enviosState.correos.grupos = [];
  const first = enviosState.scenarios[0] || {};
  const allowed = [
    "ppt_general",
    "ppt_tag",
    "excel_seccion",
    "excel_consolidado",
  ];
  let adjuntos = (first.adjuntos || ["excel_consolidado"]).filter((item) =>
    allowed.includes(item)
  );
  if (!adjuntos.length) adjuntos = ["excel_consolidado"];
  let audiencia = "general";
  if (adjuntos.includes("ppt_tag")) {
    audiencia = enviosState.tags[0] || "general";
  }
  const sectionId =
    (enviosState.secciones[0] || {}).seccion_id || "reporte_1";
  enviosState.correos.grupos.push({
    id: `g_${Date.now()}`,
    scenario: first.id || "sc_excel",
    audiencia,
    seccion_id: sectionId,
    nombre: "Nuevo grupo",
    to: [],
    cc: [],
    adjuntos,
    link_viewer: true,
    asunto: "Reporte de Incidentes",
    cuerpo: "",
    activo: false,
  });
  enviosMarkDirty();
  renderEnviosGroups();
}

function enviosBusy(busy) {
  enviosState.saving = busy;
  enviosState.sending = busy;
  [
    "btn-envios-save",
    "btn-envios-send",
    "btn-envios-add-group",
  ].forEach((id) => {
    const button = document.getElementById(id);
    if (button) button.disabled = busy;
  });
  document.querySelectorAll(".envios-group button").forEach((button) => {
    button.disabled = busy;
  });
  if (!busy) enviosUpdateSendButton();
}

async function saveEnvios(silent) {
  if (!isEditor() || !enviosState.correos || enviosState.saving) return false;
  enviosBusy(true);
  try {
    const data = await api("/api/correos", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(enviosState.correos),
    });
    enviosState.correos = data.correos || enviosState.correos;
    enviosState.dirty = false;
    renderEnvios();
    if (!silent) {
      showModal({
        title: "Configuración guardada",
        body: "Los grupos de envío se actualizaron correctamente.",
        actions: [{label: "Cerrar", className: "btn--danger", onClick: closeModal}],
      });
    }
    return true;
  } catch (error) {
    showError(error.message);
    return false;
  } finally {
    enviosBusy(false);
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
      if (item.audiencia) line += ` · audiencia: ${item.audiencia}`;
      if (item.motivo) line += ` (${item.motivo})`;
      if (item.status === "excede_tamano") {
        line += ` · ${item.bytes} / ${item.limite} bytes`;
      }
      if (item.omitidos && item.omitidos.length) {
        line += ` · omitidos: ${item.omitidos
          .map((x) => `${x.tipo} (${x.motivo || "sin motivo"})`)
          .join(", ")}`;
      }
      return line;
    })
    .join("\n");
}

async function doSendEnvios() {
  if (!isEditor() || enviosState.sending) return;
  enviosBusy(true);
  try {
    const data = await api("/api/send", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({correos: enviosState.correos}),
    });
    showModal({
      title: "Resultado del envío",
      html: true,
      body: enviosResultText(data)
        .split("\n")
        .map((line) => `<p>${escapeAttr(line)}</p>`)
        .join(""),
      actions: [{label: "Cerrar", className: "btn--danger", onClick: closeModal}],
    });
  } catch (error) {
    showError(error.message);
  } finally {
    enviosBusy(false);
  }
}

async function sendEnvios() {
  if (!isEditor() || !enviosState.correos) return;
  const blocked = enviosSendBlockedReason();
  if (blocked) {
    showError(blocked);
    return;
  }
  if (enviosState.estado.desactualizado) {
    showError(
      "La presentación está desactualizada. Regenérala y autorízala antes de enviar."
    );
    return;
  }
  const groups = (enviosState.correos.grupos || []).filter(
    (group) => group.activo
  );
  if (!groups.length) {
    showError("Activa al menos un grupo antes de enviar.");
    return;
  }
  const items = groups
    .map((group) => {
      const destino = (group.to || []).join(", ") || "sin destinatarios";
      return `<li><strong>${escapeAttr(
        group.nombre || group.id
      )}</strong> · ${escapeAttr(group.audiencia || "general")} · ${escapeAttr(
        (group.adjuntos || []).join(", ")
      )}<br><span>${escapeAttr(destino)}</span></li>`;
    })
    .join("");
  showModal({
    title: "Confirmar envío",
    html: true,
    body: `<p>Se enviarán ${groups.length} grupo(s).</p><ul>${items}</ul><p>Envío real.</p>`,
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Enviar",
        className: "btn--danger",
        onClick: () => {
          closeModal();
          doSendEnvios();
        },
      },
    ],
  });
}

function bindEnviosShell() {
  const nav = document.querySelector('[data-nav="envios"]');
  if (nav) nav.addEventListener("click", () => openEnvios());
  const save = document.getElementById("btn-envios-save");
  if (save) save.addEventListener("click", () => saveEnvios());
  const send = document.getElementById("btn-envios-send");
  if (send) send.addEventListener("click", () => sendEnvios());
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
  const resetAllButton = document.getElementById("btn-reset-all");
  if (resetAllButton) resetAllButton.addEventListener("click", onResetAll);
  const openDashboardButton = document.getElementById("btn-open-dashboard");
  if (openDashboardButton) {
    openDashboardButton.addEventListener("click", () => {
      openDashboard(firstReadyDataset()).catch((error) =>
        showError(error.message)
      );
    });
  }
  document.getElementById("modal-overlay").addEventListener("click", (event) => {
    if (event.target.id === "modal-overlay" && document.getElementById("modal-actions").children.length > 0) {
      closeModal();
    }
  });

  const dashboardNav = document.querySelector('[data-nav="dashboard"]');
  if (dashboardNav) {
    dashboardNav.addEventListener("click", () => {
      openDashboard(dashState.rid || null).catch((error) =>
        showError(error.message)
      );
    });
  }
  const gestionButton = document.getElementById("btn-gestion-reportes");
  if (gestionButton) {
    gestionButton.addEventListener("click", () => {
      const scrollManager = () => {
        const manager = document.getElementById("report-manager");
        if (manager) {
          manager.scrollIntoView({ behavior: "smooth", block: "start" });
        }
      };
      if (state.view !== "dashboard" || !dashState.dashboard) {
        openDashboard(dashState.rid || null)
          .then(scrollManager)
          .catch((error) => showError(error.message));
      } else {
        scrollManager();
      }
    });
  }
  const editDashboard = document.getElementById("btn-edit-dashboard");
  if (editDashboard) editDashboard.addEventListener("click", openStudio);
  const studioClose = document.getElementById("studio-close");
  if (studioClose) studioClose.addEventListener("click", () => closeStudio());
  const studioSave = document.getElementById("studio-save");
  if (studioSave) studioSave.addEventListener("click", () => saveDashboard(false));
  const studioUndo = document.getElementById("studio-undo");
  if (studioUndo) studioUndo.addEventListener("click", dashUndo);
  const studioRedo = document.getElementById("studio-redo");
  if (studioRedo) studioRedo.addEventListener("click", dashRedo);
  const studioPreview = document.getElementById("studio-preview");
  if (studioPreview) studioPreview.addEventListener("click", toggleStudioPreview);
  document.addEventListener("keydown", (event) => {
    if (!dashState.studioOpen || !isEditor()) return;
    const modal = document.getElementById("modal-overlay");
    if (modal && !modal.hidden) return;
    if (event.key === "Escape") {
      closeStudio();
      return;
    }
    const tag = event.target && event.target.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
      event.preventDefault();
      if (event.shiftKey) dashRedo();
      else dashUndo();
    }
  });

  const search = document.getElementById("table-search");
  let searchTimer = null;
  search.addEventListener("input", () => {
    dashState.search = search.value.trim();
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
  try {
    const data = await api("/api/session");
    state.role = data.role || "viewer";
    const editor = isEditor();
    document.body.classList.toggle("is-viewer", !editor);
    document.body.classList.toggle("is-editor", editor);
    if (!editor) {
      const gestionButton = document.getElementById("btn-gestion-reportes");
      if (gestionButton) gestionButton.hidden = true;
      await openDashboard();
      return;
    }
    bindDeckShell();
    bindEnviosShell();
    await openDashboard();
  } catch (error) {
    showError(error.message);
  }
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initPanel);
} else {
  initPanel();
}
/* Gestión de diapositivas v3: deck plano, posiciones libres, widgets referenciados. */
(function () {
  "use strict";
  if (window.__slidesV3Loaded) return;
  window.__slidesV3Loaded = true;

  const EMU = 9525;
  const STAGE_W = 1280;
  const STAGE_H = 720;
  const MIN_W = 180000;
  const MIN_H = 120000;
  const SNAP_PX = 10;

  const state = {
    role: "viewer",
    deck: null,
    estado: {},
    dashboard: null,
    widgetMap: {},
    slideId: null,
    elementId: null,
    zoom: 1,
    scale: 1,
    snap: true,
    dirty: false,
    renderToken: 0,
  };

  function backendUrl(path) {
    if (typeof getWebAppBackendUrl === "function") {
      return getWebAppBackendUrl(path);
    }
    if (window.dataiku && typeof window.dataiku.getWebAppBackendUrl === "function") {
      return window.dataiku.getWebAppBackendUrl(path);
    }
    return path;
  }

  async function api(path, options) {
    const response = await fetch(backendUrl(path), {
      credentials: "same-origin",
      ...(options || {}),
    });
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    if (!response.ok) {
      const message = (data && data.error) || `Error HTTP ${response.status}`;
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return data || {};
  }

  function node(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined && text !== null) item.textContent = text;
    return item;
  }

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/"/g, "&quot;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function uid(prefix) {
    return (
      prefix +
      Date.now().toString(36) +
      Math.random().toString(36).slice(2, 6)
    );
  }

  function modal(title, body, actions) {
    if (typeof showModal === "function") {
      showModal({ title, body, html: true, actions: actions || [] });
      return;
    }
    const overlay = document.getElementById("modal-overlay");
    if (!overlay) return;
    document.getElementById("modal-title").textContent = title || "";
    document.getElementById("modal-body").innerHTML = body || "";
    const holder = document.getElementById("modal-actions");
    holder.innerHTML = "";
    (actions || []).forEach((action) => {
      const button = node(
        "button",
        `btn ${action.className || ""}`.trim(),
        action.label
      );
      button.type = "button";
      button.addEventListener("click", () => {
        if (action.onClick) action.onClick();
      });
      holder.appendChild(button);
    });
    overlay.hidden = false;
  }

  function closeModal() {
    if (typeof window.closeModal === "function") {
      window.closeModal();
      return;
    }
    const overlay = document.getElementById("modal-overlay");
    if (overlay) overlay.hidden = true;
  }

  function showError(message) {
    modal("No se pudo completar la acción", escapeHtml(message), [
      { label: "Cerrar", className: "btn--danger", onClick: closeModal },
    ]);
  }

  function showViewSlides() {
    if (typeof showView === "function") {
      showView("slides");
      return;
    }
    document.querySelectorAll(".view").forEach((view) => {
      view.hidden = view.id !== "view-slides";
    });
    document.querySelectorAll(".sidebar-nav .nav-item").forEach((button) => {
      button.classList.toggle(
        "nav-item--active",
        button.dataset.nav === "slides"
      );
    });
  }

  /* --------------------------------------------------------------- estado */
  function slides() {
    return (state.deck && state.deck.slides) || [];
  }

  function currentSlide() {
    return slides().find((slide) => slide.id === state.slideId) || null;
  }

  function currentElement() {
    const slide = currentSlide();
    if (!slide) return null;
    return (slide.elementos || []).find((item) => item.id === state.elementId) || null;
  }

  function widgetMapFromDashboard(dashboard) {
    const result = {};
    (dashboard && dashboard.pages ? dashboard.pages : []).forEach((page) => {
      (page.widgets || []).forEach((widget) => {
        if (!widget || !widget.id) return;
        const tipo = String(widget.tipo || "").toLowerCase();
        if (["chart", "kpi", "table"].indexOf(tipo) < 0) return;
        result[widget.id] = widget;
      });
    });
    return result;
  }

  function widgetLabel(widget) {
    const spec = (widget && widget.spec) || {};
    return (
      spec.titulo ||
      spec.title ||
      spec.label ||
      `${widget.tipo || "widget"} · ${widget.id}`
    );
  }

  function datasetOf(widget) {
    return (widget && widget.dataset) || "";
  }

  function derivedFor(dataset) {
    const fields =
      (state.dashboard && state.dashboard.derived_fields) || [];
    return fields.filter(
      (field) => !field.dataset || field.dataset === dataset
    );
  }

  function allTags() {
    const seen = {};
    slides().forEach((slide) => {
      (slide.tags || []).forEach((tag) => {
        seen[tag] = (seen[tag] || 0) + 1;
      });
    });
    return seen;
  }

  function slideTitle(slide, index) {
    const text = (slide.elementos || []).find(
      (item) => item.tipo === "texto" && String(item.texto || "").trim()
    );
    if (text) {
      const raw = String(text.texto).trim().replace(/\s+/g, " ");
      return raw.length > 42 ? raw.slice(0, 42) + "…" : raw;
    }
    return `Diapositiva ${index + 1}`;
  }

  function markDirty() {
    state.dirty = true;
    renderStatus();
    renderActions();
  }

  /* ----------------------------------------------------------------- render */
  function render() {
    renderStatus();
    renderSlides();
    renderTags();
    renderActions();
    renderStage();
    renderInspector();
  }

  function renderStatus() {
    const target = document.getElementById("sl-status");
    if (!target) return;
    const estado = state.estado || {};
    const parts = [estado.estado || "borrador"];
    if (estado.version_actual) parts.push(`Actual: ${estado.version_actual}`);
    if (estado.version_autorizada) {
      parts.push(`Autorizada: ${estado.version_autorizada}`);
    }
    if (estado.desactualizado) parts.push("Desactualizado");
    if (state.dirty) parts.push("Cambios sin guardar");
    target.textContent = parts.join(" · ");
  }

  function renderActions() {
    const editor = state.role === "editor";
    const set = (id, hidden) => {
      const item = document.getElementById(id);
      if (item) item.hidden = hidden;
    };
    set("sl-save", !editor);
    set("sl-generate", !editor || !slides().length);
    set("sl-authorize", !editor || !Object.keys(state.estado.versiones || {}).length);
    set("sl-download", !editor || !Object.keys(
      state.estado.versiones_autorizadas || state.estado.versiones || {}
    ).length);
    set("sl-add-slide", !editor);
    document.querySelectorAll("[data-sl-add]").forEach((button) => {
      button.hidden = !editor;
    });
    set("sl-delete", !editor);
  }

  function renderSlides() {
    const host = document.getElementById("sl-slides");
    if (!host) return;
    host.innerHTML = "";
    if (!slides().length) {
      host.appendChild(
        node("p", "sl-empty", "Aún no hay diapositivas. Agrega la primera.")
      );
      return;
    }
    slides().forEach((slide, index) => {
      const item = node("button", "sl-slide-item");
      item.type = "button";
      if (slide.id === state.slideId) item.classList.add("is-active");
      item.appendChild(node("span", "sl-slide-title", slideTitle(slide, index)));
      const meta = [];
      if ((slide.tags || []).length) meta.push(slide.tags.join(", "));
      meta.push(`${(slide.elementos || []).length} elementos`);
      item.appendChild(node("span", "sl-slide-meta", meta.join(" · ")));
      item.addEventListener("click", () => {
        state.slideId = slide.id;
        state.elementId = null;
        render();
      });
      host.appendChild(item);
    });
  }

  function renderTags() {
    const host = document.getElementById("sl-tags");
    if (!host) return;
    host.innerHTML = "";
    const tags = allTags();
    const names = Object.keys(tags);
    if (!names.length) {
      host.appendChild(
        node("p", "sl-empty", "Sin audiencias. Agrega tags en la diapositiva.")
      );
      return;
    }
    names.forEach((tag) => {
      const chip = node(
        "button",
        "sl-tag",
        `${tag} (${tags[tag]})`
      );
      chip.type = "button";
      chip.title = "Aplicar/quitar a la diapositiva actual";
      chip.addEventListener("click", () => {
        const slide = currentSlide();
        if (!slide || state.role !== "editor") return;
        slide.tags = slide.tags || [];
        const index = slide.tags.indexOf(tag);
        if (index >= 0) slide.tags.splice(index, 1);
        else slide.tags.push(tag);
        markDirty();
        render();
      });
      host.appendChild(chip);
    });
  }

  function panelScale() {
    const wrap = document.getElementById("sl-stage-wrap");
    if (!wrap) return 1;
    const available = Math.max(320, wrap.clientWidth - 48);
    return Math.min(1, available / STAGE_W);
  }

  function renderStage() {
    const stage = document.getElementById("sl-stage");
    if (!stage) return;
    state.scale = panelScale() * (state.zoom || 1);
    stage.style.width = `${STAGE_W}px`;
    stage.style.height = `${STAGE_H}px`;
    stage.style.transform = `scale(${state.scale})`;
    stage.style.transformOrigin = "top left";
    stage.style.background = "#ffffff";
    stage.innerHTML = "";
    const zoomLabel = document.getElementById("sl-zoom-label");
    if (zoomLabel) zoomLabel.textContent = `${Math.round(state.zoom * 100)}%`;

    const slide = currentSlide();
    if (!slide) {
      stage.appendChild(
        node("p", "sl-empty", "Agrega una diapositiva para comenzar.")
      );
      return;
    }
    stage.style.background = slide.fondo || "#ffffff";
    const elements = (slide.elementos || []).slice().sort(
      (a, b) => (a.z || 0) - (b.z || 0)
    );
    elements.forEach((element) => {
      stage.appendChild(buildElementNode(element));
    });
    stage.onpointerdown = (event) => {
      if (event.target === stage) {
        state.elementId = null;
        renderStage();
        renderInspector();
      }
    };
  }

  function buildElementNode(element) {
    const wrapper = node("div", "sl-element");
    wrapper.dataset.eid = element.id;
    wrapper.style.left = `${(element.x || 0) / EMU}px`;
    wrapper.style.top = `${(element.y || 0) / EMU}px`;
    wrapper.style.width = `${(element.w || 0) / EMU}px`;
    wrapper.style.height = `${(element.h || 0) / EMU}px`;
    wrapper.style.zIndex = String(element.z || 0);
    if (element.rot) wrapper.style.transform = `rotate(${element.rot}deg)`;
    if (element.id === state.elementId) wrapper.classList.add("is-selected");
    const editor = state.role === "editor";

    if (element.tipo === "texto") {
      const text = node("div", "sl-text", element.texto || "");
      const style = element.estilo || {};
      text.style.fontSize = `${Number(style.size) || 18}px`;
      text.style.color = style.color || "#002A34";
      text.style.fontWeight = style.bold ? "700" : "400";
      text.style.textAlign = style.align || "left";
      if (editor) {
        text.addEventListener("dblclick", (event) => {
          event.stopPropagation();
          text.contentEditable = "true";
          text.focus();
          const range = document.createRange();
          range.selectNodeContents(text);
          const selection = window.getSelection();
          selection.removeAllRanges();
          selection.addRange(range);
        });
        text.addEventListener("blur", () => {
          text.contentEditable = "false";
          element.texto = text.innerText;
          markDirty();
          renderStage();
          renderInspector();
        });
      }
      wrapper.appendChild(text);
    } else if (element.tipo === "forma") {
      const shape = node("div", "sl-shape");
      const style = element.estilo || {};
      shape.style.background = style.color || "#002E3A";
      if (element.forma === "oval") shape.style.borderRadius = "50%";
      wrapper.appendChild(shape);
    } else if (element.tipo === "widget") {
      const body = node("div", "sl-widget");
      wrapper.appendChild(body);
      const token = ++state.renderToken;
      body.dataset.token = String(token);
      renderWidget(body, element, token);
    } else {
      wrapper.appendChild(node("div", "sl-empty", "Elemento no soportado"));
    }

    if (editor) {
      wrapper.addEventListener("pointerdown", (event) => {
        if (event.target && event.target.isContentEditable) return;
        state.elementId = element.id;
        if (event.target === wrapper || !event.target.closest(".sl-handle")) {
          startTransform(event, element, "move");
        }
        selectElement(element.id);
      });
      if (element.id === state.elementId) {
        addHandles(wrapper, element);
      }
    }
    return wrapper;
  }

  function addHandles(wrapper, element) {
    ["nw", "n", "ne", "e", "se", "s", "sw", "w"].forEach((dir) => {
      const handle = node("span", "sl-handle");
      handle.dataset.dir = dir;
      handle.addEventListener("pointerdown", (event) => {
        startTransform(event, element, dir);
      });
      wrapper.appendChild(handle);
    });
    const rotate = node("span", "sl-rotate");
    rotate.title = "Rotar";
    rotate.addEventListener("pointerdown", (event) => {
      startTransform(event, element, "rotate");
    });
    wrapper.appendChild(rotate);
  }

  function selectElement(id) {
    state.elementId = id;
    document.querySelectorAll("#sl-stage .sl-element").forEach((item) => {
      item.classList.toggle("is-selected", item.dataset.eid === id);
    });
    renderInspector();
  }

  /* --------------------------------------------------------------- drag/resize */
  function snapPx(value) {
    if (!state.snap) return value;
    return Math.round(value / SNAP_PX) * SNAP_PX;
  }

  function startTransform(event, element, mode) {
    if (state.role !== "editor") return;
    event.preventDefault();
    event.stopPropagation();
    const stage = document.getElementById("sl-stage");
    if (!stage) return;
    const scale = state.scale || 1;
    const start = {
      x: event.clientX,
      y: event.clientY,
      el: {
        x: element.x || 0,
        y: element.y || 0,
        w: element.w || MIN_W,
        h: element.h || MIN_H,
        rot: element.rot || 0,
      },
    };
    const wrapper = stage.querySelector(`[data-eid="${element.id}"]`);
    const onMove = (moveEvent) => {
      const dx = (moveEvent.clientX - start.x) / scale;
      const dy = (moveEvent.clientY - start.y) / scale;
      if (mode === "move") {
        let x = snapPx(start.el.x / EMU + dx);
        let y = snapPx(start.el.y / EMU + dy);
        x = Math.max(0, Math.min(STAGE_W - start.el.w / EMU, x));
        y = Math.max(0, Math.min(STAGE_H - start.el.h / EMU, y));
        element.x = Math.round(x * EMU);
        element.y = Math.round(y * EMU);
      } else if (mode === "rotate") {
        const rect = wrapper.getBoundingClientRect();
        const cx = rect.left + rect.width / 2;
        const cy = rect.top + rect.height / 2;
        const angle =
          (Math.atan2(moveEvent.clientY - cy, moveEvent.clientX - cx) * 180) /
            Math.PI +
          90;
        element.rot = Math.round(angle);
      } else {
        let x = start.el.x;
        let y = start.el.y;
        let w = start.el.w;
        let h = start.el.h;
        if (mode.indexOf("e") >= 0) w += dx * EMU;
        if (mode.indexOf("s") >= 0) h += dy * EMU;
        if (mode.indexOf("w") >= 0) {
          x += dx * EMU;
          w -= dx * EMU;
        }
        if (mode.indexOf("n") >= 0) {
          y += dy * EMU;
          h -= dy * EMU;
        }
        if (w < MIN_W) {
          if (mode.indexOf("w") >= 0) x -= MIN_W - w;
          w = MIN_W;
        }
        if (h < MIN_H) {
          if (mode.indexOf("n") >= 0) y -= MIN_H - h;
          h = MIN_H;
        }
        x = Math.max(0, Math.min(STAGE_W * EMU - w, Math.round(x)));
        y = Math.max(0, Math.min(STAGE_H * EMU - h, Math.round(y)));
        w = Math.min(w, STAGE_W * EMU - x);
        h = Math.min(h, STAGE_H * EMU - y);
        element.x = x;
        element.y = y;
        element.w = Math.round(w);
        element.h = Math.round(h);
      }
      if (wrapper) {
        wrapper.style.left = `${element.x / EMU}px`;
        wrapper.style.top = `${element.y / EMU}px`;
        wrapper.style.width = `${element.w / EMU}px`;
        wrapper.style.height = `${element.h / EMU}px`;
        wrapper.style.transform = element.rot
          ? `rotate(${element.rot}deg)`
          : "";
      }
    };
    const onUp = () => {
      document.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerup", onUp);
      markDirty();
      renderStage();
      renderInspector();
    };
    document.addEventListener("pointermove", onMove);
    document.addEventListener("pointerup", onUp);
  }

  /* ------------------------------------------------------------- widget preview */
  let plotlyPromise = null;

  function ensurePlotly() {
    if (window.Plotly) return Promise.resolve();
    if (typeof window.ensurePlotly === "function") {
      return window.ensurePlotly();
    }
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

  function formatValue(value, formato) {
    if (typeof window.formatCell === "function") {
      return window.formatCell(value, formato);
    }
    if (value === null || value === undefined) return "—";
    if (typeof value === "number") {
      return value.toLocaleString("es-MX", { maximumFractionDigits: 2 });
    }
    return String(value);
  }

  async function renderWidget(body, element, token) {
    const widget = state.widgetMap[element.widget_id];
    if (!widget) {
      body.textContent = "Widget no disponible.";
      return;
    }
    const dataset = widget.dataset || element.dataset;
    const spec = Object.assign({}, widget.spec || {});
    if (widget.tipo === "kpi") spec.tipo = "kpi";
    if (widget.tipo === "table") spec.tipo = "table";
    try {
      const payload = await api("/api/chart", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          rid: dataset,
          spec,
          filters: {},
          derived_fields: derivedFor(dataset),
        }),
      });
      if (body.dataset.token !== String(token)) return;
      if (payload.kind === "kpi") {
        body.innerHTML = "";
        const value = node(
          "div",
          "kpi-value",
          formatValue(payload.value, element.formato)
        );
        value.style.fontSize = "1.1rem";
        value.style.fontWeight = "700";
        body.appendChild(value);
        const label = node("div", "kpi-label", payload.label || "");
        label.style.fontSize = "0.65rem";
        label.style.color = "#5F7A83";
        body.appendChild(label);
        return;
      }
      if (payload.kind === "table") {
        body.innerHTML = "";
        const rows = payload.rows || [];
        const columns = rows.length ? Object.keys(rows[0]).slice(0, 6) : [];
        if (!rows.length) {
          body.textContent = "Sin datos.";
          return;
        }
        const table = node("table", "data-table data-table--mini");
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
        rows.slice(0, 10).forEach((record) => {
          const row = document.createElement("tr");
          columns.forEach((name) => {
            const cell = document.createElement("td");
            cell.textContent = formatValue(
              record[name],
              (payload.formato || {})[name]
            );
            row.appendChild(cell);
          });
          tbody.appendChild(row);
        });
        table.appendChild(tbody);
        body.appendChild(table);
        return;
      }
      if (payload.figure) {
        await ensurePlotly();
        if (body.dataset.token !== String(token) || !body.isConnected) return;
        body.innerHTML = "";
        const plot = node("div");
        plot.style.width = "100%";
        plot.style.height = "100%";
        body.appendChild(plot);
        const layout = Object.assign({}, payload.figure.layout || {}, {
          autosize: true,
          margin: { l: 16, r: 16, t: 28, b: 24 },
        });
        window.Plotly.newPlot(
          plot,
          payload.figure.data || [],
          layout,
          { responsive: true, displayModeBar: false }
        );
        return;
      }
      body.textContent = "Sin datos.";
    } catch (error) {
      if (body.dataset.token === String(token)) {
        body.textContent = error.message;
      }
    }
  }

  /* ---------------------------------------------------------------- inspector */
  function row(label, control) {
    const wrap = node("label", "sl-row");
    wrap.appendChild(node("span", null, label));
    wrap.appendChild(control);
    return wrap;
  }

  function input(value, type, onChange, attrs) {
    const item = document.createElement("input");
    item.type = type || "text";
    item.value = value === null || value === undefined ? "" : String(value);
    Object.entries(attrs || {}).forEach(([key, val]) =>
      item.setAttribute(key, val)
    );
    item.addEventListener("change", () => onChange(item.value));
    return item;
  }

  function select(options, value, onChange) {
    const item = document.createElement("select");
    options.forEach(([val, text]) => {
      const option = document.createElement("option");
      option.value = val;
      option.textContent = text;
      if (String(value || "") === String(val)) option.selected = true;
      item.appendChild(option);
    });
    item.addEventListener("change", () => onChange(item.value));
    return item;
  }

  function renderReadonlyInspector(host, slide) {
    host.appendChild(node("div", "sl-panel-title", "Diapositiva"));
    host.appendChild(
      node(
        "p",
        "sl-empty",
        (slide.tags || []).length
          ? `Audiencias: ${slide.tags.join(", ")}`
          : "Sin audiencias."
      )
    );
    if (slide.notas) {
      host.appendChild(row("Notas del orador", node("p", "sl-empty", slide.notas)));
    }
    const element = currentElement();
    if (element) {
      host.appendChild(
        node("div", "sl-panel-title", `Elemento · ${element.tipo}`)
      );
      host.appendChild(
        node(
          "p",
          "sl-empty",
          element.tipo === "texto"
            ? element.texto || ""
            : element.tipo === "widget"
            ? widgetLabel(state.widgetMap[element.widget_id] || {})
            : "Modo lectura."
        )
      );
    }
    host.appendChild(node("p", "sl-empty", "Modo lectura."));
  }

  function clampElement(element) {
    element.w = Math.max(MIN_W, Math.min(element.w || MIN_W, STAGE_W * EMU));
    element.h = Math.max(MIN_H, Math.min(element.h || MIN_H, STAGE_H * EMU));
    element.x = Math.max(0, Math.min(element.x || 0, STAGE_W * EMU - element.w));
    element.y = Math.max(0, Math.min(element.y || 0, STAGE_H * EMU - element.h));
  }

  function renderInspector() {
    const host = document.getElementById("sl-inspector");
    if (!host) return;
    host.innerHTML = "";
    const slide = currentSlide();
    if (!slide) {
      host.appendChild(
        node("p", "sl-empty", "Agrega una diapositiva para comenzar.")
      );
      return;
    }
    if (state.role !== "editor") {
      renderReadonlyInspector(host, slide);
      return;
    }
    host.appendChild(node("div", "sl-panel-title", "Diapositiva"));
    const tagInput = input("", "text", (value) => {
      const clean = String(value || "").trim();
      if (!clean) return;
      slide.tags = slide.tags || [];
      if (slide.tags.indexOf(clean) < 0) slide.tags.push(clean);
      markDirty();
      render();
    });
    tagInput.placeholder = "Nueva audiencia (Enter)";
    tagInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        tagInput.dispatchEvent(new Event("change"));
      }
    });
    host.appendChild(row("Agregar tag", tagInput));
    const tagsHost = node("div", "sl-tags");
    (slide.tags || []).forEach((tag) => {
      const chip = node("span", "sl-tag", tag);
      const remove = node("button", null, "×");
      remove.type = "button";
      remove.addEventListener("click", () => {
        slide.tags = (slide.tags || []).filter((item) => item !== tag);
        markDirty();
        render();
      });
      chip.appendChild(remove);
      tagsHost.appendChild(chip);
    });
    host.appendChild(tagsHost);

    host.appendChild(
      row(
        "Notas del orador",
        (() => {
          const area = document.createElement("textarea");
          area.rows = 3;
          area.value = slide.notas || "";
          area.addEventListener("change", () => {
            slide.notas = area.value;
            markDirty();
          });
          return area;
        })()
      )
    );
    host.appendChild(
      row(
        "Fondo",
        input(slide.fondo || "#FFFFFF", "color", (value) => {
          slide.fondo = value;
          markDirty();
          renderStage();
        })
      )
    );

    const element = currentElement();
    if (element) {
      host.appendChild(node("div", "sl-panel-title", `Elemento · ${element.tipo}`));
      host.appendChild(geometryControls(element));
      host.appendChild(typeControls(element));
      host.appendChild(layerControls(element));
      const remove = node("button", "btn btn--danger btn--sm", "Eliminar elemento");
      remove.type = "button";
      remove.addEventListener("click", () => {
        slide.elementos = (slide.elementos || []).filter(
          (item) => item.id !== element.id
        );
        state.elementId = null;
        markDirty();
        render();
      });
      host.appendChild(remove);
    } else {
      host.appendChild(
        node("p", "sl-empty", "Selecciona un elemento del lienzo para editarlo.")
      );
    }

    const duplicate = node("button", "btn btn--ghost btn--sm", "Duplicar diapositiva");
    duplicate.type = "button";
    duplicate.addEventListener("click", () => {
      const copy = JSON.parse(JSON.stringify(slide));
      copy.id = uid("s");
      (copy.elementos || []).forEach((item) => {
        item.id = uid("e");
      });
      copy.tags = (copy.tags || []).slice();
      slides().push(copy);
      state.slideId = copy.id;
      state.elementId = null;
      markDirty();
      render();
    });
    host.appendChild(duplicate);
    const removeSlide = node("button", "btn btn--ghost btn--sm", "Eliminar diapositiva");
    removeSlide.type = "button";
    removeSlide.addEventListener("click", () => {
      const index = slides().findIndex((item) => item.id === slide.id);
      if (index < 0) return;
      slides().splice(index, 1);
      state.slideId = slides().length
        ? slides()[Math.max(0, index - 1)].id
        : null;
      state.elementId = null;
      markDirty();
      render();
    });
    host.appendChild(removeSlide);
  }

  function geometryControls(element) {
    const host = node("div");
    const grid = node("div", "sl-grid2");
    [
      ["X", "x", STAGE_W],
      ["Y", "y", STAGE_H],
      ["Ancho", "w", STAGE_W],
      ["Alto", "h", STAGE_H],
    ].forEach(([label, key, max]) => {
      const px = Math.round((element[key] || 0) / EMU);
      grid.appendChild(
        row(
          `${label} (px)`,
          input(px, "number", (value) => {
            element[key] = Math.max(0, Math.round(Number(value) || 0)) * EMU;
            clampElement(element);
            markDirty();
            renderStage();
            renderInspector();
          }, { min: "0", max: String(max) })
        )
      );
    });
    host.appendChild(grid);
    host.appendChild(
      row(
        "Rotación",
        input(element.rot || 0, "number", (value) => {
          element.rot = Math.round(Number(value) || 0);
          markDirty();
          renderStage();
        })
      )
    );
    return host;
  }

  function typeControls(element) {
    const host = node("div");
    if (element.tipo === "texto") {
      const area = document.createElement("textarea");
      area.rows = 3;
      area.value = element.texto || "";
      area.addEventListener("change", () => {
        element.texto = area.value;
        markDirty();
        renderStage();
      });
      host.appendChild(row("Texto", area));
      const style = element.estilo || (element.estilo = {});
      const grid = node("div", "sl-grid2");
      grid.appendChild(
        row(
          "Tamaño",
          input(style.size || 18, "number", (value) => {
            style.size = Math.max(6, Math.round(Number(value) || 18));
            markDirty();
            renderStage();
          }, { min: "6", max: "120" })
        )
      );
      grid.appendChild(
        row(
          "Color",
          input(style.color || "#002A34", "color", (value) => {
            style.color = value;
            markDirty();
            renderStage();
          })
        )
      );
      host.appendChild(grid);
      host.appendChild(
        row(
          "Alineación",
          select(
            [
              ["left", "Izquierda"],
              ["center", "Centro"],
              ["right", "Derecha"],
            ],
            style.align || "left",
            (value) => {
              style.align = value;
              markDirty();
              renderStage();
            }
          )
        )
      );
      const bold = document.createElement("input");
      bold.type = "checkbox";
      bold.checked = !!style.bold;
      bold.addEventListener("change", () => {
        style.bold = bold.checked;
        markDirty();
        renderStage();
      });
      const boldRow = node("label", "sl-check");
      boldRow.appendChild(bold);
      boldRow.appendChild(node("span", null, "Negrita"));
      host.appendChild(boldRow);
    } else if (element.tipo === "forma") {
      const style = element.estilo || (element.estilo = {});
      host.appendChild(
        row(
          "Forma",
          select(
            [
              ["rect", "Rectángulo"],
              ["oval", "Óvalo"],
            ],
            element.forma || "rect",
            (value) => {
              element.forma = value;
              markDirty();
              renderStage();
            }
          )
        )
      );
      host.appendChild(
        row(
          "Color",
          input(style.color || "#002E3A", "color", (value) => {
            style.color = value;
            markDirty();
            renderStage();
          })
        )
      );
    } else if (element.tipo === "widget") {
      const options = Object.keys(state.widgetMap).map((id) => {
        const widget = state.widgetMap[id];
        return [id, `${widgetLabel(widget)} · ${widget.tipo}`];
      });
      if (options.length) {
        host.appendChild(
          row(
            "Widget",
            select(options, element.widget_id, (value) => {
              const widget = state.widgetMap[value];
              if (!widget) return;
              element.widget_id = value;
              element.dataset = widget.dataset;
              element.widget_tipo = widget.tipo;
              markDirty();
              renderStage();
              renderInspector();
            })
          )
        );
      }
      const widget = state.widgetMap[element.widget_id];
      host.appendChild(
        node(
          "p",
          "sl-empty",
          widget
            ? `Dataset: ${datasetOf(widget) || "—"}`
            : "Widget no disponible."
        )
      );
    }
    return host;
  }

  function layerControls(element) {
    const host = node("div", "sl-grid2");
    host.appendChild(
      row(
        "Capa (z)",
        input(element.z || 0, "number", (value) => {
          element.z = Math.round(Number(value) || 0);
          markDirty();
          renderStage();
        })
      )
    );
    const front = node("button", "btn btn--ghost btn--sm", "Al frente");
    front.type = "button";
    front.addEventListener("click", () => {
      const max = (currentSlide().elementos || []).reduce(
        (top, item) => Math.max(top, Number(item.z) || 0),
        0
      );
      element.z = max + 1;
      markDirty();
      renderStage();
    });
    const back = node("button", "btn btn--ghost btn--sm", "Al fondo");
    back.type = "button";
    back.addEventListener("click", () => {
      element.z = 0;
      markDirty();
      renderStage();
    });
    host.appendChild(front);
    host.appendChild(back);
    return host;
  }

  /* ------------------------------------------------------------- element add */
  function addSlide() {
    const slide = {
      id: uid("s"),
      notas: "",
      tags: [],
      fondo: "#FFFFFF",
      elementos: [],
    };
    slides().push(slide);
    state.slideId = slide.id;
    state.elementId = null;
    markDirty();
    render();
  }

  function nextZ(slide) {
    return (slide.elementos || []).reduce(
      (top, item) => Math.max(top, Number(item.z) || 0),
      0
    ) + 1;
  }

  function addElement(tipo) {
    const slide = currentSlide();
    if (!slide) {
      showError("Agrega una diapositiva primero.");
      return;
    }
    if (state.role !== "editor") return;
    if (tipo === "widget") {
      openWidgetPicker();
      return;
    }
    const base = {
      id: uid("e"),
      tipo,
      x: 0,
      y: 0,
      w: 400 * EMU,
      h: 60 * EMU,
      rot: 0,
      z: nextZ(slide),
      estilo: {},
    };
    if (tipo === "texto") {
      base.texto = "Texto";
      base.estilo = { size: 18, color: "#002A34", bold: false, align: "left" };
      base.x = Math.round((STAGE_W - 400) / 2) * EMU;
      base.y = Math.round((STAGE_H - 60) / 2) * EMU;
    } else if (tipo === "forma") {
      base.forma = "rect";
      base.w = 300 * EMU;
      base.h = 150 * EMU;
      base.estilo = { color: "#002E3A" };
      base.x = Math.round((STAGE_W - 300) / 2) * EMU;
      base.y = Math.round((STAGE_H - 150) / 2) * EMU;
    }
    slide.elementos.push(base);
    state.elementId = base.id;
    markDirty();
    render();
  }

  function openWidgetPicker() {
    const widgets = Object.keys(state.widgetMap).map(
      (id) => state.widgetMap[id]
    );
    if (!widgets.length) {
      showError(
        "El Dashboard aún no tiene widgets. Crea gráficas/KPIs/tablas primero."
      );
      return;
    }
    const grid = node("div", "sl-picker");
    widgets.forEach((widget) => {
      const button = node("button", "sl-picker-item");
      button.type = "button";
      button.appendChild(node("strong", null, widgetLabel(widget)));
      button.appendChild(
        node(
          "span",
          null,
          `${widget.tipo} · ${datasetOf(widget) || "sin dataset"}`
        )
      );
      button.addEventListener("click", () => {
        insertWidget(widget);
        closeModal();
      });
      grid.appendChild(button);
    });
    modal("Elegir widget del Dashboard", "", [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
    ]);
    const body = document.getElementById("modal-body");
    if (body) {
      body.innerHTML = "";
      body.appendChild(grid);
    }
  }

  function insertWidget(widget) {
    const slide = currentSlide();
    if (!slide) return;
    const tipo = widget.tipo;
    const w = tipo === "kpi" ? 260 : 560;
    const h = tipo === "kpi" ? 140 : 320;
    const element = {
      id: uid("e"),
      tipo: "widget",
      widget_id: widget.id,
      widget_tipo: tipo,
      dataset: widget.dataset,
      x: Math.round((STAGE_W - w) / 2) * EMU,
      y: Math.round((STAGE_H - h) / 2) * EMU,
      w: w * EMU,
      h: h * EMU,
      rot: 0,
      z: nextZ(slide),
      estilo: {},
    };
    slide.elementos.push(element);
    state.elementId = element.id;
    markDirty();
    render();
  }

  /* ------------------------------------------------------------- publishing */
  async function open() {
    if (
      (typeof isEditor === "function" && !isEditor()) ||
      document.body.classList.contains("is-viewer")
    ) {
      return;
    }
    showViewSlides();
    const status = document.getElementById("sl-status");
    if (status) status.textContent = "Cargando…";
    try {
      const data = await api("/api/presentation");
      state.role = data.role || "viewer";
      state.deck = data.deck || { slides: [] };
      (state.deck.slides || []).forEach((slide) => {
        if (slide && Array.isArray(slide.elementos)) {
          slide.elementos = slide.elementos.filter(
            (item) => !item || String(item.tipo || "").toLowerCase() !== "logo"
          );
        }
      });
      state.estado = data.estado || {};
      state.dashboard = data.dashboard || { pages: [] };
      state.widgetMap = widgetMapFromDashboard(state.dashboard);
      state.slideId = slides().length ? slides()[0].id : null;
      state.elementId = null;
      state.dirty = false;
      state.zoom = 1;
      render();
    } catch (error) {
      showError(error.message);
    }
  }

  async function save(showFeedback) {
    if (state.role !== "editor" || !state.deck) return false;
    const payload = JSON.parse(JSON.stringify(state.deck));
    delete payload.persisted;
    try {
      const data = await api("/api/presentation", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      state.deck = data.deck;
      state.dirty = false;
      render();
      if (showFeedback) {
        modal("Cambios guardados", "La presentación se guardó correctamente.", [
          { label: "Cerrar", className: "btn--danger", onClick: closeModal },
        ]);
      }
      return true;
    } catch (error) {
      showError(error.message);
      return false;
    }
  }

  async function generate() {
    if (state.role !== "editor") return;
    if (state.dirty && !(await save(false))) return;
    if (!slides().length) {
      showError("Agrega al menos una diapositiva.");
      return;
    }
    try {
      const data = await api("/api/presentation/generate", {
        method: "POST",
      });
      state.estado = data.estado || state.estado;
      render();
      const versions = data.versiones || {};
      const rows = Object.keys(versions)
        .map(
          (key) =>
            `<li><strong>${escapeHtml(key)}</strong>: ${escapeHtml(
              versions[key]
            )}</li>`
        )
        .join("");
      modal(
        "Presentación generada",
        `<p>Se generaron ${Object.keys(versions).length} archivo(s):</p><ul>${rows}</ul>`,
        [
          {
            label: "Descargar",
            className: "btn--ghost",
            onClick: () => {
              closeModal();
              download();
            },
          },
          {
            label: "Autorizar",
            className: "btn--danger",
            onClick: () => {
              closeModal();
              authorize();
            },
          },
          { label: "Cerrar", className: "btn--ghost", onClick: closeModal },
        ]
      );
    } catch (error) {
      showError(error.message);
    }
  }

  async function authorize() {
    if (state.role !== "editor") return;
    try {
      const data = await api("/api/presentation/authorize", {
        method: "POST",
      });
      state.estado = data.estado || state.estado;
      render();
      modal("Presentación autorizada", "La versión generada quedó autorizada.", [
        { label: "Cerrar", className: "btn--danger", onClick: closeModal },
      ]);
    } catch (error) {
      showError(error.message);
    }
  }

  function download() {
    const estado = state.estado || {};
    const map =
      estado.versiones_autorizadas &&
      Object.keys(estado.versiones_autorizadas).length
        ? estado.versiones_autorizadas
        : estado.versiones || {};
    const keys = Object.keys(map);
    if (!keys.length) {
      showError("Genera la presentación antes de descargar.");
      return;
    }
    const grid = node("div", "sl-picker");
    keys.forEach((key) => {
      const button = node("button", "sl-picker-item");
      button.type = "button";
      button.appendChild(node("strong", null, key));
      button.appendChild(node("span", null, map[key]));
      button.addEventListener("click", () => {
        window.open(
          backendUrl(
            "/api/presentation/download/" + encodeURIComponent(map[key])
          ),
          "_blank"
        );
      });
      grid.appendChild(button);
    });
    modal("Descargar presentación", "", [
      { label: "Cerrar", className: "btn--ghost", onClick: closeModal },
    ]);
    const body = document.getElementById("modal-body");
    if (body) {
      body.innerHTML = "";
      body.appendChild(grid);
    }
  }

  /* ------------------------------------------------------------------- bind */
  function bind() {
    const nav = document.querySelector('[data-nav="slides"]');
    if (nav) nav.addEventListener("click", open);
    const addSlideButton = document.getElementById("sl-add-slide");
    if (addSlideButton) addSlideButton.addEventListener("click", addSlide);
    document.querySelectorAll("[data-sl-add]").forEach((button) => {
      button.addEventListener("click", () => addElement(button.dataset.slAdd));
    });
    const saveButton = document.getElementById("sl-save");
    if (saveButton) saveButton.addEventListener("click", () => save(true));
    const generateButton = document.getElementById("sl-generate");
    if (generateButton) generateButton.addEventListener("click", generate);
    const authorizeButton = document.getElementById("sl-authorize");
    if (authorizeButton) authorizeButton.addEventListener("click", authorize);
    const downloadButton = document.getElementById("sl-download");
    if (downloadButton) downloadButton.addEventListener("click", download);
    const snap = document.getElementById("sl-snap");
    if (snap) {
      snap.addEventListener("change", () => {
        state.snap = snap.checked;
      });
    }
    const zoomOut = document.getElementById("sl-zoom-out");
    if (zoomOut) {
      zoomOut.addEventListener("click", () => {
        state.zoom = Math.max(0.5, state.zoom - 0.1);
        renderStage();
      });
    }
    const zoomIn = document.getElementById("sl-zoom-in");
    if (zoomIn) {
      zoomIn.addEventListener("click", () => {
        state.zoom = Math.min(2, state.zoom + 0.1);
        renderStage();
      });
    }
    const deleteButton = document.getElementById("sl-delete");
    if (deleteButton) {
      deleteButton.addEventListener("click", () => {
        const slide = currentSlide();
        const element = currentElement();
        if (element && slide) {
          slide.elementos = slide.elementos.filter(
            (item) => item.id !== element.id
          );
          state.elementId = null;
          markDirty();
          render();
        }
      });
    }
    window.addEventListener("resize", () => {
      if (state.deck) renderStage();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bind);
  } else {
    bind();
  }
})();
