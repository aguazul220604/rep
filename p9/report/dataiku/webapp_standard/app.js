/* Sección "Gestión de reportes" de la Standard webapp de Reporte de Incidentes. */

const state = {
  role: "viewer",
  secciones: [],
  gate: { datasets: [], secciones: {}, error: null },
  automation: null,
  automationBusy: false,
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
  studioMode: "dashboard",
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
  presentacionConfig: {},
  presentacionSyncError: "",
  catalogo: [],
  ultimas: [],
  canalCorreo: {canales: null, override: "", resuelto: "", error: ""},
  viewerUrl: "",
  viewerUrlError: "",
  dirty: false,
  saving: false,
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
function showModal({ title, body, actions = [], html = false, className = "" }) {
  const overlay = document.getElementById("modal-overlay");
  const dialog = overlay.querySelector(".modal");
  const titleNode = document.getElementById("modal-title");
  const bodyNode = document.getElementById("modal-body");
  const actionsNode = document.getElementById("modal-actions");

  dialog.className = ["modal"]
    .concat(actions.length >= 3 ? ["modal--wide"] : [])
    .concat(className ? [className] : [])
    .join(" ");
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
  watchProcessingSections();
  loadAutomationStatus();
}

const AUTOMATION_LABELS = {
  no_autorizada: "Automatización desactivada · diapositivas y envíos en pausa",
  autorizada: "Automatización activa",
  requiere_atencion: "Automatización con pendientes por revisar",
};

async function loadAutomationStatus() {
  if (!isEditor()) {
    renderAutomation();
    return;
  }
  try {
    const data = await api("/api/automation/status");
    state.automation = data;
  } catch (error) {
    // El estado de automatizacion no bloquea la gestion de reportes.
  }
  renderAutomation();
}

function renderAutomation() {
  const bar = document.getElementById("automation-bar");
  const badge = document.getElementById("automation-status");
  const button = document.getElementById("btn-automation-authorize");
  if (!bar && !badge && !button) return;
  const data = state.automation;
  if (!isEditor() || !data) {
    if (bar) bar.hidden = true;
    if (badge) badge.hidden = true;
    if (button) button.hidden = true;
    return;
  }
  if (bar) bar.hidden = false;
  const stateId =
    data.state || (data.autorizado ? "autorizada" : "no_autorizada");
  if (badge) {
    badge.hidden = false;
    badge.textContent = AUTOMATION_LABELS[stateId] || stateId;
    badge.classList.toggle("is-authorized", stateId === "autorizada");
    badge.classList.toggle("is-warning", stateId !== "autorizada");
  }
  if (button) {
    button.hidden = false;
    button.textContent = data.autorizado
      ? "Revisar automatización"
      : "Autorizar automatización";
    button.disabled = Boolean(state.automationBusy);
  }
}

async function openAutomationModal() {
  if (!isEditor()) return;
  await loadAutomationStatus();
  const data = state.automation || {};
  const checks = data.checks || [];
  const alerts = data.alerts || [];
  const statusLabels = { ok: "OK", warn: "Aviso", error: "Bloqueante" };
  const checksHtml = checks
    .map((item) => {
      const status = item.status || "warn";
      const label = `${item.area ? item.area + " · " : ""}${
        item.label || ""
      } [${statusLabels[status] || status}]`;
      return `<li class="is-${escapeAttr(status)}"><span class="automation-check-label">${escapeAttr(
        label
      )}</span><span class="automation-check-detail">${escapeAttr(
        item.detail || ""
      )}</span></li>`;
    })
    .join("");
  const alertsHtml = alerts.length
    ? `<p class="automation-meta">Alertas recientes</p><ul class="automation-alerts">${alerts
        .map(
          (alert) =>
            `<li>${escapeAttr(
              [alert.area, alert.message].filter(Boolean).join(": ")
            )}</li>`
        )
        .join("")}</ul>`
    : "";
  const meta = data.autorizado
    ? `<p class="automation-meta">Autorizada por ${escapeAttr(
        data.autorizado_por || "-"
      )} el ${escapeAttr(data.autorizado_at || "-")}. ${
        data.autorizado
          ? "Al revocar se desactiva la publicación automática; el auto-proceso de datasets continúa."
          : ""
      }</p>`
    : `<p class="automation-meta">Al autorizar se activa la publicación automática de diapositivas y los envíos programados.</p>`;
  const body = `${meta}<ul class="automation-checklist">${
    checksHtml ||
    '<li><span class="automation-check-detail">Sin verificaciones.</span></li>'
  }</ul>${alertsHtml}`;
  const actions = data.autorizado
    ? [
        {
          label: "Revocar automatización",
          className: "btn--danger",
          onClick: () => setAutomationAuthorized(false),
        },
        { label: "Cerrar", className: "btn--ghost", onClick: closeModal },
      ]
    : [
        { label: "Cerrar", className: "btn--ghost", onClick: closeModal },
        {
          label: "Autorizar automatización",
          className: "btn--danger",
          onClick: () => setAutomationAuthorized(true),
        },
      ];
  showModal({
    title: "Automatización de reportes",
    body,
    html: true,
    actions,
    className: "modal--automation",
  });
}

async function setAutomationAuthorized(enabled) {
  if (!isEditor() || state.automationBusy) return;
  state.automationBusy = true;
  renderAutomation();
  try {
    const data = await api("/api/automation/authorize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ authorized: Boolean(enabled) }),
    });
    state.automation = data.automation || state.automation;
    const syncError = data.slides_sync_error || "";
    renderAutomation();
    showModal({
      title: enabled ? "Automatización autorizada" : "Automatización revocada",
      body: enabled
        ? syncError
          ? `La automatización quedó autorizada, pero no se pudo publicar automáticamente la presentación: ${syncError}`
          : "La automatización quedó autorizada. Las diapositivas y los envíos programados se actualizarán automáticamente."
        : "La automatización quedó revocada. El auto-proceso de datasets continúa activo; las diapositivas y envíos programados quedan en pausa.",
      actions: [
        { label: "Cerrar", className: "btn--danger", onClick: closeModal },
      ],
    });
  } catch (error) {
    showError(error.message);
  } finally {
    state.automationBusy = false;
    renderAutomation();
  }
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
  const dashboardView = document.getElementById("view-dashboard");
  if (dashboardView) dashboardView.hidden = false;
  state.view = "dashboard";
}

function activePage() {
  if (!dashState.dashboard || !Array.isArray(dashState.dashboard.pages)) {
    return null;
  }
  const pages = dashState.dashboard.pages;
  if (!pages.length) {
    pages.push({ id: "p1", titulo: "Página 1", widgets: [] });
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

function applyDashboardFigureTheme(figure, themeOverride) {
  if (!figure) return figure;
  const theme = themeOverride || dashboardTheme();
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
  const columns = payload.campos || Object.keys(rows[0]);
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
  if (studioSave && dashState.studioMode === "dashboard") {
    studioSave.classList.add("is-dirty");
  }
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
    loadAutomationStatus();
    if (
      window.SlidesStudio &&
      typeof window.SlidesStudio.refreshDashboard === "function"
    ) {
      window.SlidesStudio.refreshDashboard(dashState.dashboard);
    }
    applyDashboardTheme();
    const studioSave = document.getElementById("studio-save");
    if (studioSave) studioSave.classList.remove("is-dirty");
    activePage();
    await loadDashboardFilters();
    renderCrossFilterChips();
    renderSchemaWarning();
    updateStudioSaveState();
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
      label: "Duplicar",
      className: "btn--ghost",
      onClick: () => duplicateWidget(id),
    },
    {
      label: "Eliminar",
      className: "btn--ghost",
      onClick: () => deleteWidget(id),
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

function removeWidget(id) {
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

function deleteWidget(id) {
  const usage =
    window.SlidesStudio &&
    typeof window.SlidesStudio.widgetUsage === "function"
      ? window.SlidesStudio.widgetUsage(id)
      : 0;
  if (usage > 0) {
    showModal({
      title: "Widget usado en diapositivas",
      body: `Este widget se usa en ${usage} elemento(s) de diapositivas. Al eliminarlo, esas referencias se quitarán al guardar la presentación.`,
      actions: [
        { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
        {
          label: "Eliminar",
          className: "btn--danger",
          onClick: () => {
            closeModal();
            removeWidget(id);
          },
        },
      ],
    });
    return;
  }
  removeWidget(id);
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

function openStudio(mode) {
  if (!dashState.dashboard) return;
  const editor = isEditor();
  applyDashboardTheme();
  activePage();
  dashState.studioOpen = true;
  dashState.studioMode = "dashboard";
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
  applyStudioMode();
  if (mode === "envios") {
    switchStudioMode("envios");
  }
}

function studioSlidesDirty() {
  return Boolean(
    window.SlidesStudio &&
      typeof window.SlidesStudio.isDirty === "function" &&
      window.SlidesStudio.isDirty()
  );
}

function studioEnviosDirty() {
  return Boolean(enviosState.dirty);
}

function studioHasUnsaved() {
  return (
    Boolean(dashState.dirty) || studioSlidesDirty() || studioEnviosDirty()
  );
}

function updateStudioSaveState() {
  const save = document.getElementById("studio-save");
  if (!save) return;
  let dirty = Boolean(dashState.dirty);
  if (dashState.studioMode === "slides") dirty = studioSlidesDirty();
  else if (dashState.studioMode === "envios") dirty = studioEnviosDirty();
  save.classList.toggle("is-dirty", dirty);
}

function applyStudioMode() {
  const slidesMode = dashState.studioMode === "slides";
  const enviosMode = dashState.studioMode === "envios";
  const body = document.getElementById("studio-body");
  const slidesBody = document.getElementById("studio-slides-body");
  const enviosBody = document.getElementById("studio-envios-body");
  const pages = document.getElementById("studio-pages");
  if (body) body.hidden = slidesMode || enviosMode;
  if (slidesBody) slidesBody.hidden = !slidesMode;
  if (enviosBody) enviosBody.hidden = !enviosMode;
  if (pages) pages.hidden = slidesMode || enviosMode;
  ["studio-undo", "studio-redo", "studio-preview"].forEach((id) => {
    const button = document.getElementById(id);
    if (button) button.hidden = slidesMode || enviosMode;
  });
  document.querySelectorAll("[data-studio-mode]").forEach((button) => {
    const active = button.dataset.studioMode === dashState.studioMode;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-selected", String(active));
  });
  const overlay = document.getElementById("studio-overlay");
  if (overlay) {
    overlay.classList.toggle("studio-mode-slides", slidesMode);
    overlay.classList.toggle("studio-mode-envios", enviosMode);
  }
  updateStudioSaveState();
  if (slidesMode) {
    requestAnimationFrame(() => {
      if (
        window.SlidesStudio &&
        typeof window.SlidesStudio.resize === "function"
      ) {
        window.SlidesStudio.resize();
      }
    });
  }
}

async function enterStudioEnviosMode() {
  if (!isEditor()) return false;
  dashState.studioMode = "envios";
  applyStudioMode();
  try {
    await openEnvios();
    applyStudioMode();
    return true;
  } catch (error) {
    dashState.studioMode = "dashboard";
    applyStudioMode();
    renderStudioWidgets();
    renderStudioInspector();
    showError(error.message);
    return false;
  }
}

async function enterStudioSlidesMode() {
  if (!isEditor()) return false;
  if (!window.SlidesStudio || typeof window.SlidesStudio.open !== "function") {
    showError("El editor de diapositivas no está disponible.");
    return false;
  }
  dashState.studioMode = "slides";
  applyStudioMode();
  try {
    const loaded =
      typeof window.SlidesStudio.isLoaded === "function" &&
      window.SlidesStudio.isLoaded();
    if (loaded) {
      window.SlidesStudio.refreshDashboard(dashState.dashboard);
    } else {
      await window.SlidesStudio.open();
    }
    applyStudioMode();
    return true;
  } catch (error) {
    dashState.studioMode = "dashboard";
    applyStudioMode();
    renderStudioWidgets();
    renderStudioInspector();
    showError(error.message);
    return false;
  }
}

function switchStudioMode(mode) {
  if (!dashState.studioOpen || !isEditor()) return;
  if (mode === dashState.studioMode) return;
  if (mode === "slides") {
    if (dashState.dirty) {
      showModal({
        title: "Guarda el dashboard antes de continuar",
        body: "Las diapositivas se validan contra el dashboard guardado. Guarda los cambios para continuar.",
        actions: [
          { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
          {
            label: "Guardar y continuar",
            className: "btn--danger",
            onClick: () => {
              closeModal();
              saveDashboard(true).then((ok) => {
                if (ok) enterStudioSlidesMode();
              });
            },
          },
        ],
      });
      return;
    }
    enterStudioSlidesMode();
    return;
  }
  if (mode === "envios") {
    if (dashState.dirty || studioSlidesDirty() || studioEnviosDirty()) {
      showModal({
        title: "Guarda los cambios antes de continuar",
        body: "Envíos usa el catálogo de audiencias y las versiones autorizadas guardadas. Guarda los cambios para continuar.",
        actions: [
          { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
          {
            label: "Guardar y continuar",
            className: "btn--danger",
            onClick: () => {
              closeModal();
              saveStudioAll().then((ok) => {
                if (ok) enterStudioEnviosMode();
              });
            },
          },
        ],
      });
      return;
    }
    enterStudioEnviosMode();
    return;
  }
  dashState.studioMode = "dashboard";
  applyStudioMode();
  renderStudioWidgets();
  renderStudioInspector();
}

async function saveStudioAll() {
  let ok = true;
  if (dashState.dirty) {
    ok = await saveDashboard(true);
  }
  if (!ok) return false;
  if (studioSlidesDirty() && window.SlidesStudio) {
    ok = await window.SlidesStudio.save(false);
  }
  if (!ok) return false;
  if (studioEnviosDirty()) {
    ok = await saveEnvios(true);
  }
  return Boolean(ok);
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
  if (!force && studioHasUnsaved()) {
    showModal({
      title: "Cambios sin guardar",
      body: "Hay cambios en el Studio que aún no se han guardado.",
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
            saveStudioAll().then((ok) => {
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
  if (window.SlidesStudio && typeof window.SlidesStudio.close === "function") {
    window.SlidesStudio.close();
  }
  dashState.studioOpen = false;
  dashState.studioMode = "dashboard";
  dashState.selectedWidgetId = null;
  const overlay = document.getElementById("studio-overlay");
  if (overlay) {
    overlay.hidden = true;
    overlay.classList.remove(
      "is-preview",
      "is-readonly",
      "studio-mode-slides",
      "studio-mode-envios"
    );
  }
  const body = document.getElementById("studio-body");
  const slidesBody = document.getElementById("studio-slides-body");
  const enviosBody = document.getElementById("studio-envios-body");
  if (body) body.hidden = false;
  if (slidesBody) slidesBody.hidden = true;
  if (enviosBody) enviosBody.hidden = true;
  enviosState.dirty = false;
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

function showDashboardSettings() {
  if (!dashState.dashboard) return;
  dashState.selectedWidgetId = null;
  dashState.inspectorTab = "dashboard";
  document.querySelectorAll("#studio-grid .widget").forEach((node) => {
    node.classList.remove("is-selected");
  });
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
  pages.forEach((page, index) => {
    const option = document.createElement("option");
    option.value = page.id;
    option.textContent =
      (page.titulo || "").trim() || page.id || `Página ${index + 1}`;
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

function nextPageTitle(pages) {
  let max = 0;
  pages.forEach((page) => {
    const match = /^Página\s+(\d+)$/i.exec(
      String((page && page.titulo) || "").trim()
    );
    if (match) max = Math.max(max, Number(match[1]));
  });
  return `Página ${Math.max(max, pages.length) + 1}`;
}

function addStudioPage() {
  if (!dashState.dashboard) return;
  dashPushHistory();
  const pages = dashState.dashboard.pages;
  const id = "p" + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
  pages.push({ id, titulo: nextPageTitle(pages), widgets: [] });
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
  dashPushHistory();
  widget.spec = widget.spec || {};
  if (widget.tipo === "table") {
    const fields = widget.spec.campos || [];
    widget.spec.campos = fields.includes(name) ? fields : fields.concat(name);
  } else if (widget.tipo === "kpi") {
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
  container.hidden = false;
  const fixedTabs = [
    ["datos", "Datos"],
    ["diseno", "Diseño"],
    ["formato", "Formato"],
  ];
  const enabledTabs = !widget
    ? []
    : fixedTabs
        .filter(([id]) => {
          if (id === "datos" || id === "formato") return isDataWidget(widget);
          return true;
        })
        .map(([id]) => id);
  if (!widget) {
    dashState.inspectorTab = "dashboard";
  } else if (enabledTabs.indexOf(dashState.inspectorTab) < 0) {
    dashState.inspectorTab = enabledTabs[0];
  }
  container.classList.toggle("studio-tabs--fixed", Boolean(widget));
  const tabs = widget ? fixedTabs : [["dashboard", "Dashboard"]];
  tabs.forEach(([id, label]) => {
    const button = el(
      "button",
      "studio-tab" + (id === "dashboard" ? " studio-tab--dashboard" : ""),
      label
    );
    button.type = "button";
    button.setAttribute("role", "tab");
    const disabled = Boolean(widget) && enabledTabs.indexOf(id) < 0;
    if (disabled) {
      button.disabled = true;
      button.title = "No aplica para este tipo de widget";
    }
    const active = id === dashState.inspectorTab;
    button.setAttribute("aria-selected", String(active));
    if (active) button.classList.add("is-active");
    button.addEventListener("click", () => {
      if (id === "dashboard") {
        showDashboardSettings();
        return;
      }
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
          if (item.dataset !== value && item.spec) delete item.spec.campos;
          item.dataset = value;
        });
        renderStudioDatasetPicker();
        renderStudioFields();
      }
    )
  );
}

function renderTableFieldsEditor(body, widget) {
  const hint = el("p", "studio-hint");
  const list = el("div", "column-list table-fields");
  const toggle = el("button", "btn btn--ghost btn--sm");
  toggle.type = "button";
  const selected = () => (widget.spec && widget.spec.campos) || [];
  const names = dashState.columns.map((column) => column.name);
  // Columnas guardadas que ya no estan en el dataset: visibles para quitarlas.
  const options = names.concat(selected().filter((name) => !names.includes(name)));
  const sync = () => {
    const current = selected();
    hint.textContent = current.length
      ? `Los visitantes ven ${current.length} columna(s), en el orden en que las marcaste.`
      : "Marca las columnas que verán los visitantes. Sin selección, ellos no ven esta tabla.";
    toggle.textContent = current.length ? "Quitar todas" : "Seleccionar todas";
    list.querySelectorAll("input").forEach((input) => {
      input.checked = current.includes(input.value);
    });
  };
  // No se redibuja el inspector para conservar el scroll de la lista.
  const update = (fields) => {
    dashPushHistory();
    widget.spec = widget.spec || {};
    if (fields.length) widget.spec.campos = fields;
    else delete widget.spec.campos;
    markDirty();
    renderStudioWidgets();
    sync();
  };
  options.forEach((name) => {
    const label = el("label", "column-item");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = name;
    input.addEventListener("change", () => {
      const rest = selected().filter((item) => item !== name);
      update(input.checked ? rest.concat(name) : rest);
    });
    label.appendChild(input);
    label.appendChild(el("span", null, name));
    list.appendChild(label);
  });
  toggle.addEventListener("click", () =>
    update(selected().length ? [] : names.slice())
  );
  sync();
  body.appendChild(hint);
  body.appendChild(toggle);
  body.appendChild(list);
}

function renderInspectorData(body, widget) {
  body.appendChild(renderWidgetDatasetRow(widget));
  if (widget.tipo === "insights") {
    renderInsightsEditor(body, widget);
    return;
  }
  const spec = widget.spec || {};
  if (widget.tipo === "table") {
    renderTableFieldsEditor(body, widget);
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

/* ------------------------------------------------------------------- Envíos */
function enviosPptAudienceTags(group) {
  const tags = [];
  const add = (value) => {
    const clean = String(value || "").trim();
    if (clean && clean !== "general" && tags.indexOf(clean) < 0) {
      tags.push(clean);
    }
  };
  (enviosState.catalogo || []).forEach(add);
  if (group) add(group.audiencia);
  return tags;
}

function enviosPptSelection(group) {
  const adjuntos = (group && group.adjuntos) || [];
  if (adjuntos.includes("ppt_general")) {
    return {enabled: true, mode: "general", tag: "general"};
  }
  if (adjuntos.includes("ppt_tag")) {
    const raw = String((group && group.audiencia) || "general").trim();
    const tag = raw || "general";
    if (tag === "general") {
      return {enabled: true, mode: "general", tag: "general"};
    }
    return {enabled: true, mode: "tag", tag};
  }
  return {enabled: false, mode: "", tag: ""};
}

function enviosSetAttachments(group, mutate) {
  const selected = new Set(group.adjuntos || []);
  mutate(selected);
  const allowed = [
    "ppt_general",
    "ppt_tag",
    "excel_seccion",
    "excel_consolidado",
  ];
  group.adjuntos = allowed.filter((key) => selected.has(key));
}

function enviosSetPpt(group, value) {
  enviosSetAttachments(group, (selected) => {
    selected.delete("ppt_general");
    selected.delete("ppt_tag");
    if (value === "general") {
      selected.add("ppt_general");
      group.audiencia = "general";
    } else if (String(value).indexOf("ppt_tag:") === 0) {
      const tag = String(value).slice("ppt_tag:".length).trim() || "general";
      if (tag === "general") {
        selected.add("ppt_general");
        group.audiencia = "general";
      } else {
        selected.add("ppt_tag");
        group.audiencia = tag;
      }
    } else {
      group.audiencia = "general";
    }
  });
}

function enviosSetAttachment(group, key, enabled) {
  enviosSetAttachments(group, (selected) => {
    if (enabled) selected.add(key);
    else selected.delete(key);
  });
}

function enviosGroupHasAttachments(group) {
  const adjuntos = (group && group.adjuntos) || [];
  return adjuntos.some(
    (tipo) =>
      tipo === "ppt_general" ||
      tipo === "ppt_tag" ||
      tipo === "excel_seccion" ||
      tipo === "excel_consolidado"
  );
}

function enviosGroupValidationError(group) {
  if (!enviosGroupHasAttachments(group)) {
    const label = (group && (group.nombre || group.id)) || "Grupo";
    return `El grupo '${label}' no tiene adjuntos seleccionados.`;
  }
  return "";
}

function enviosSectionLabel(seccionId) {
  const found = (enviosState.secciones || []).find(
    (item) => item.seccion_id === seccionId
  );
  return (found && (found.nombre || found.seccion_id)) || seccionId || "reporte";
}

function enviosAttachmentLabels(group) {
  const labels = [];
  const ppt = enviosPptSelection(group);
  if (ppt.enabled) {
    labels.push(
      ppt.mode === "general" ? "PPT general" : `PPT ${ppt.tag}`
    );
  }
  const adjuntos = (group && group.adjuntos) || [];
  if (adjuntos.includes("excel_seccion")) {
    labels.push(
      `Excel por reporte (${enviosSectionLabel(group.seccion_id)})`
    );
  }
  if (adjuntos.includes("excel_consolidado")) {
    labels.push("Excel consolidado");
  }
  return labels;
}

function enviosAdjuntosLabel(group) {
  return enviosAttachmentLabels(group).join(", ");
}

async function openEnvios() {
  if (!isEditor()) {
    throw new Error("La configuración de envíos es exclusiva de los editores.");
  }
  const data = await api("/api/correos");
  enviosState.correos = data.correos || {global: {}, grupos: []};
  enviosState.secciones = data.secciones || [];
  enviosState.scenarios = data.scenarios || [];
  enviosState.artefactos = data.artefactos || {};
  enviosState.estado = data.estado || {};
  enviosState.autorizados = data.autorizados || {};
  enviosState.presentacionConfig = data.presentacion_config || {};
  enviosState.presentacionSyncError = data.slides_sync_error || "";
  enviosState.catalogo = data.catalogo || [];
  enviosState.ultimas = data.ultimas_ejecuciones || [];
  enviosState.canalCorreo = {
    canales: Array.isArray(data.canales_correo)
      ? data.canales_correo
      : null,
    override: data.canal_correo_override || "",
    resuelto: data.canal_correo_resuelto || "",
    error: data.canal_correo_error || "",
  };
  enviosState.viewerUrl = data.viewer_url || "";
  enviosState.viewerUrlError = data.viewer_url_error || "";
  enviosState.dirty = false;
  enviosState.saving = false;
  renderEnvios();
  if (enviosState.presentacionSyncError) {
    showError(enviosState.presentacionSyncError);
  }
}

function enviosMarkDirty() {
  enviosState.dirty = true;
  enviosSetStatus();
  updateStudioSaveState();
}

function enviosSetStatus() {
  const node = document.getElementById("envios-status");
  if (!node) return;
  const estado = enviosState.estado || {};
  const autorizados = enviosState.autorizados || {};
  const keys = Object.keys(autorizados);
  const canal = enviosState.canalCorreo || {};
  const parts = [];
  const autoPublish = Boolean(
    (enviosState.presentacionConfig || {}).auto_publicar
  );
  if (enviosState.dirty) parts.push("Cambios sin guardar");
  if (autoPublish) parts.push("Publicación automática activa");
  if (keys.length) {
    parts.push(`PPT autorizado: ${keys.join(", ")}`);
  } else {
    parts.push("Sin PPT autorizado");
  }
  if (estado.desactualizado) {
    parts.push(
      autoPublish ? "Se regenerará al enviar" : "Presentación desactualizada"
    );
  }
  if (enviosState.presentacionSyncError) {
    parts.push("Error al generar presentación automática");
  }
  if (canal.error) parts.push("Canal de correo DSS pendiente");
  if (enviosState.viewerUrlError) parts.push("Enlace al visor no configurado");
  if (enviosState.ultimas && enviosState.ultimas.length) {
    const last = enviosState.ultimas[0] || {};
    const stamp = last.ts ? String(last.ts) : "";
    const label = last.event || "actividad";
    parts.push(`Última actividad: ${[label, stamp].filter(Boolean).join(" ")}`);
  }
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

function renderEnvios() {
  applyEnviosRole();
  renderEnviosGlobal();
  renderEnviosGroups();
  enviosSetStatus();
  updateStudioSaveState();
}

function applyEnviosRole() {
  const editor = isEditor();
  const addButton = document.getElementById("btn-envios-add-group");
  if (addButton) addButton.hidden = !editor;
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
  sender.wrapper.classList.add("envios-field--wide");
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
    });
    container.appendChild(channel.wrapper);
    if (info.error) {
      container.appendChild(el("p", "envios-hint", info.error));
    }
  }

  if (enviosState.viewerUrlError) {
    container.appendChild(
      el("p", "envios-hint envios-hint--warn", enviosState.viewerUrlError)
    );
  }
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
  name.wrapper.classList.add("envios-field--group-name");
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

  const hasViewerUrl = Boolean(enviosState.viewerUrl);
  const linkFlag = enviosField(
    "Incluir enlace al visor",
    "checkbox",
    Boolean(group.link_viewer) && hasViewerUrl
  );
  linkFlag.input.disabled = !editor || !hasViewerUrl;
  linkFlag.input.title = hasViewerUrl
    ? "Agrega el enlace configurado del visor al cuerpo del correo."
    : enviosState.viewerUrlError ||
      "El enlace al visor no está configurado en el backend.";
  linkFlag.input.addEventListener("change", () => {
    group.link_viewer = linkFlag.input.checked;
    enviosMarkDirty();
  });
  flags.appendChild(linkFlag.wrapper);
  head.appendChild(flags);

  if (editor) {
    const remove = el("button", "btn btn--ghost btn--sm", "Eliminar");
    remove.type = "button";
    remove.addEventListener("click", () => enviosConfirmRemoveGroup(group));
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

  const adjuntos = group.adjuntos || [];
  const sectionOptions = enviosState.secciones.map((item) => ({
    value: item.seccion_id,
    label: item.nombre || item.seccion_id,
  }));
  if (!sectionOptions.length) {
    sectionOptions.push({ value: "", label: "Sin reportes" });
  }
  const hasSections = enviosState.secciones.length > 0;

  const attachments = el("div", "envios-attachments envios-field--wide");
  const attHead = el("div", "envios-attachments-head");
  attHead.appendChild(el("span", "envios-field-label", "Adjuntos"));
  attachments.appendChild(attHead);

  const ppt = enviosPptSelection(group);
  const pptCard = el("div", "envios-attachment-group");
  const pptToggle = enviosField(
    "Incluir presentación (PPT)",
    "checkbox",
    ppt.enabled
  );
  pptToggle.wrapper.classList.add("envios-attachment-toggle");
  pptToggle.input.disabled = !editor;
  pptToggle.input.addEventListener("change", () => {
    enviosSetPpt(group, pptToggle.input.checked ? "general" : "");
    enviosMarkDirty();
    renderEnviosGroups();
  });
  pptCard.appendChild(pptToggle.wrapper);

  if (ppt.enabled) {
    const pptOptions = [
      {value: "general", label: "PPT general"},
    ].concat(
      enviosPptAudienceTags(group).map((tag) => ({
        value: `ppt_tag:${tag}`,
        label: `PPT ${tag}`,
      }))
    );
    const currentPpt =
      ppt.mode === "general" ? "general" : `ppt_tag:${ppt.tag}`;
    const variant = enviosSelect("Variante", pptOptions, currentPpt);
    variant.select.disabled = !editor;
    variant.select.addEventListener("change", () => {
      enviosSetPpt(group, variant.select.value);
      enviosMarkDirty();
      renderEnviosGroups();
    });
    pptCard.appendChild(variant.wrapper);

    const versionTag = ppt.mode === "general" ? "general" : ppt.tag;
    const authorized = enviosState.autorizados[versionTag];
    pptCard.appendChild(
      el(
        "p",
        authorized
          ? "envios-badge envios-badge--ok"
          : "envios-badge envios-badge--warn",
        authorized
          ? `Versión autorizada: ${authorized}`
          : `Sin versión autorizada para '${versionTag}'.`
      )
    );
  }
  attachments.appendChild(pptCard);

  const excelCard = el("div", "envios-attachment-group");
  excelCard.appendChild(el("span", "envios-field-label", "Excel"));
  const excelOptions = el("div", "envios-attachment-options");

  const excelConsolidado = enviosField(
    "Excel consolidado",
    "checkbox",
    adjuntos.includes("excel_consolidado")
  );
  excelConsolidado.wrapper.classList.add("envios-attachment-option");
  excelConsolidado.input.disabled = !editor;
  excelConsolidado.input.addEventListener("change", () => {
    enviosSetAttachment(
      group,
      "excel_consolidado",
      excelConsolidado.input.checked
    );
    enviosMarkDirty();
    renderEnviosGroups();
  });
  excelConsolidado.wrapper.appendChild(
    el("span", "envios-attachment-desc", "Un libro con todos los reportes.")
  );
  excelOptions.appendChild(excelConsolidado.wrapper);

  const excelSeccion = enviosField(
    "Excel por reporte",
    "checkbox",
    adjuntos.includes("excel_seccion")
  );
  excelSeccion.wrapper.classList.add("envios-attachment-option");
  excelSeccion.input.disabled = !editor || !hasSections;
  excelSeccion.input.addEventListener("change", () => {
    enviosSetAttachment(
      group,
      "excel_seccion",
      excelSeccion.input.checked
    );
    if (excelSeccion.input.checked) {
      const firstSection = sectionOptions[0].value;
      if (!group.seccion_id || group.seccion_id === "consolidado") {
        group.seccion_id = firstSection;
      }
    }
    enviosMarkDirty();
    renderEnviosGroups();
  });
  excelSeccion.wrapper.appendChild(
    el(
      "span",
      "envios-attachment-desc",
      hasSections
        ? "Solo el reporte seleccionado."
        : "No hay reportes disponibles."
    )
  );
  excelOptions.appendChild(excelSeccion.wrapper);

  if (adjuntos.includes("excel_seccion")) {
    const currentSection =
      group.seccion_id && group.seccion_id !== "consolidado"
        ? group.seccion_id
        : sectionOptions[0].value;
    if (group.seccion_id !== currentSection) {
      group.seccion_id = currentSection;
    }
    const section = enviosSelect(
      "Reporte para Excel por reporte",
      sectionOptions,
      currentSection
    );
    section.select.disabled = !editor || !hasSections;
    section.select.addEventListener("change", () => {
      group.seccion_id = section.select.value;
      enviosMarkDirty();
      renderEnviosGroups();
    });
    excelOptions.appendChild(section.wrapper);
  }
  excelCard.appendChild(excelOptions);
  attachments.appendChild(excelCard);

  const attachmentLabels = enviosAttachmentLabels(group);
  attachments.appendChild(
    el(
      "p",
      attachmentLabels.length
        ? "envios-attachments-summary"
        : "envios-error",
      attachmentLabels.length
        ? `Se adjuntará: ${attachmentLabels.join(" · ")}`
        : "Selecciona al menos un adjunto."
    )
  );
  attachments.appendChild(
    el(
      "p",
      "envios-hint",
      "Máximo 20 MB por grupo; si se excede no se envía."
    )
  );
  grid.appendChild(attachments);
  card.classList.toggle("is-invalid", !attachmentLabels.length);

  card.appendChild(grid);

  return card;
}

function enviosConfirmRemoveGroup(group) {
  if (!isEditor() || !group) return;
  const label = group.nombre || group.id || "Grupo";
  showModal({
    title: "Eliminar grupo",
    body: `¿Eliminar el grupo "${label}"? El cambio se aplicará al guardar la configuración.`,
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      {
        label: "Eliminar",
        className: "btn--danger",
        onClick: () => {
          const groups = (enviosState.correos && enviosState.correos.grupos) || [];
          const index = groups.indexOf(group);
          if (index >= 0) {
            groups.splice(index, 1);
            enviosMarkDirty();
            renderEnviosGroups();
          }
          closeModal();
        },
      },
    ],
  });
}

function enviosAskNewGroup() {
  if (!isEditor() || !enviosState.correos) return;
  const submit = () => {
    const input = document.getElementById("envios-new-group-name");
    const error = document.getElementById("envios-new-group-error");
    const name = String((input && input.value) || "").trim();
    if (!name) {
      if (error) {
        error.textContent = "Escribe un nombre para el grupo.";
        error.hidden = false;
      }
      if (input) input.focus();
      return;
    }
    closeModal();
    addEnviosGroup(name);
  };
  showModal({
    title: "Nuevo grupo de envío",
    html: true,
    body:
      '<label class="envios-field envios-field--group-name">' +
      '<span class="envios-field-label">Nombre del grupo</span>' +
      '<input id="envios-new-group-name" type="text" maxlength="80" autocomplete="off">' +
      "</label>" +
      '<p class="envios-error" id="envios-new-group-error" hidden></p>',
    actions: [
      { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      { label: "Crear grupo", className: "btn--danger", onClick: submit },
    ],
  });
  const input = document.getElementById("envios-new-group-name");
  if (input) {
    input.focus();
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        submit();
      }
    });
  }
}

function addEnviosGroup(name) {
  if (!isEditor()) return;
  if (!enviosState.correos) return;
  const cleanName = String(name || "").trim().slice(0, 80);
  if (!cleanName) return;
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
  const audiencia = "general";
  const sectionId =
    (enviosState.secciones[0] || {}).seccion_id || "reporte_1";
  enviosState.correos.grupos.push({
    id: `g_${Date.now()}`,
    scenario: first.id || "sc_excel",
    audiencia,
    seccion_id: sectionId,
    nombre: cleanName,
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
  const addButton = document.getElementById("btn-envios-add-group");
  if (addButton) addButton.disabled = busy;
  document.querySelectorAll(".envios-group button").forEach((button) => {
    button.disabled = busy;
  });
}

async function saveEnvios(silent) {
  if (!isEditor() || !enviosState.correos || enviosState.saving) return false;
  const invalid = (enviosState.correos.grupos || [])
    .map(enviosGroupValidationError)
    .find(Boolean);
  if (invalid) {
    showError(invalid);
    return false;
  }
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
    loadAutomationStatus();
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

function bindEnviosShell() {
  const add = document.getElementById("btn-envios-add-group");
  if (add) add.addEventListener("click", enviosAskNewGroup);
}

/* -------------------------------------------------------------------- Init */
function bindShell() {
  document.getElementById("btn-execute-all").addEventListener("click", onExecuteAll);
  const resetAllButton = document.getElementById("btn-reset-all");
  if (resetAllButton) resetAllButton.addEventListener("click", onResetAll);
  const automationButton = document.getElementById(
    "btn-automation-authorize"
  );
  if (automationButton) {
    automationButton.addEventListener("click", () => {
      openAutomationModal().catch((error) => showError(error.message));
    });
  }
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
  const editDashboard = document.getElementById("btn-edit-dashboard");
  if (editDashboard) {
    editDashboard.addEventListener("click", () => openStudio());
  }
  const studioClose = document.getElementById("studio-close");
  if (studioClose) studioClose.addEventListener("click", () => closeStudio());
  const studioSave = document.getElementById("studio-save");
  if (studioSave) {
    studioSave.addEventListener("click", () => {
      if (dashState.studioMode === "envios") {
        saveEnvios();
      } else if (dashState.studioMode === "slides") {
        if (
          window.SlidesStudio &&
          typeof window.SlidesStudio.save === "function"
        ) {
          window.SlidesStudio.save(true);
        }
      } else {
        saveDashboard(false);
      }
    });
  }
  document.querySelectorAll("[data-studio-mode]").forEach((button) => {
    button.addEventListener("click", () =>
      switchStudioMode(button.dataset.studioMode)
    );
  });
  const studioUndo = document.getElementById("studio-undo");
  if (studioUndo) studioUndo.addEventListener("click", dashUndo);
  const studioRedo = document.getElementById("studio-redo");
  if (studioRedo) studioRedo.addEventListener("click", dashRedo);
  const studioPreview = document.getElementById("studio-preview");
  if (studioPreview) studioPreview.addEventListener("click", toggleStudioPreview);
  const studioCanvas = document.querySelector("#studio-overlay .studio-canvas");
  const studioGrid = document.getElementById("studio-grid");
  if (studioCanvas) {
    studioCanvas.addEventListener("pointerdown", (event) => {
      if (!dashState.studioOpen || !isEditor()) return;
      if (dashState.studioMode !== "dashboard") return;
      if (event.target !== studioCanvas && event.target !== studioGrid) return;
      if (!dashState.selectedWidgetId) return;
      showDashboardSettings();
    });
  }
  document.addEventListener("keydown", (event) => {
    if (!dashState.studioOpen || !isEditor()) return;
    const modal = document.getElementById("modal-overlay");
    if (modal && !modal.hidden) return;
    const tag = event.target && event.target.tagName;
    const editing =
      tag === "INPUT" ||
      tag === "TEXTAREA" ||
      tag === "SELECT" ||
      Boolean(event.target && event.target.isContentEditable);
    if (event.key === "Escape") {
      if (
        (dashState.studioMode === "slides" ||
          dashState.studioMode === "envios") &&
        editing
      ) {
        return;
      }
      closeStudio();
      return;
    }
    if (editing) return;
    if (
      dashState.studioMode === "dashboard" &&
      (event.ctrlKey || event.metaKey) &&
      event.key.toLowerCase() === "z"
    ) {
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
      await openDashboard();
      return;
    }
    bindEnviosShell();
    loadAutomationStatus();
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
    config: {},
    dashboard: null,
    widgetMap: {},
    slideId: null,
    elementId: null,
    zoom: 1,
    scale: 1,
    snap: true,
    dirty: false,
    loaded: false,
    busy: false,
    syncError: "",
    dragSlideId: null,
    renderToken: 0,
  };

  const THEME_DEFAULTS = {
    fondo: "#001114",
    superficie: "#04191F",
    texto: "#FFFFFF",
    acento: "#F2133C",
  };
  const LIGHT_THEME = {
    fondo: "#FFFFFF",
    superficie: "#FFFFFF",
    texto: "#002A34",
    acento: "#E1251B",
  };
  const GRID_COLUMNS = 12;
  const DASH_COL_UNIT = 96;
  const DASH_ROW_UNIT = 64;
  const DASH_GAP = 12;
  const DASH_PAD = 16;
  const SLIDE_SAFE_MARGIN = 24;

  function hexValid(value) {
    return /^#[0-9a-fA-F]{6}$/.test(String(value || "").trim());
  }

  function normalizeHex(value, fallback) {
    return hexValid(value)
      ? String(value).trim().toUpperCase()
      : fallback;
  }

  function hexRgb(value) {
    const match = /^#([0-9a-fA-F]{6})$/.exec(String(value || "").trim());
    if (!match) return null;
    const number = parseInt(match[1], 16);
    return [(number >> 16) & 255, (number >> 8) & 255, number & 255];
  }

  function mixHex(primary, secondary, weight) {
    const first = hexRgb(primary) || hexRgb(THEME_DEFAULTS.texto);
    const second = hexRgb(secondary) || hexRgb(THEME_DEFAULTS.fondo);
    const ratio = Math.max(0, Math.min(1, Number(weight)));
    const rgb = first.map((channel, index) =>
      Math.round(channel * ratio + second[index] * (1 - ratio))
    );
    return (
      "#" +
      rgb
        .map((channel) => channel.toString(16).padStart(2, "0"))
        .join("")
        .toUpperCase()
    );
  }

  function effectiveDashboardTheme(dashboard) {
    const tema = (dashboard && dashboard.tema) || {};
    return {
      fondo: normalizeHex(tema.fondo, THEME_DEFAULTS.fondo),
      superficie: normalizeHex(tema.superficie, THEME_DEFAULTS.superficie),
      texto: normalizeHex(tema.texto, THEME_DEFAULTS.texto),
      acento: normalizeHex(tema.acento, THEME_DEFAULTS.acento),
    };
  }

  function slideThemeOf(slide) {
    const tema = slide && slide.tema;
    if (tema && typeof tema === "object") {
      return {
        fondo: normalizeHex(tema.fondo, LIGHT_THEME.fondo),
        superficie: normalizeHex(tema.superficie, LIGHT_THEME.superficie),
        texto: normalizeHex(tema.texto, LIGHT_THEME.texto),
        acento: normalizeHex(tema.acento, LIGHT_THEME.acento),
      };
    }
    return Object.assign({}, LIGHT_THEME);
  }

  function cloneJson(value) {
    if (value === undefined) return undefined;
    return JSON.parse(JSON.stringify(value));
  }

  function hashText(text) {
    let hash = 5381;
    const value = String(text || "");
    for (let index = 0; index < value.length; index += 1) {
      hash = ((hash << 5) + hash) ^ value.charCodeAt(index);
    }
    return (hash >>> 0).toString(16);
  }

  function elementHash(element) {
    return hashText(JSON.stringify(element || null));
  }

  function ensureDeckSync() {
    if (!state.deck) return { version: 1, pages: {} };
    if (!state.deck.sync || typeof state.deck.sync !== "object") {
      state.deck.sync = { version: 1, pages: {} };
    }
    if (!state.deck.sync.pages || typeof state.deck.sync.pages !== "object") {
      state.deck.sync.pages = {};
    }
    return state.deck.sync;
  }

  function hasSyncRegistry() {
    const sync = state.deck && state.deck.sync;
    return Boolean(
      sync &&
        sync.pages &&
        typeof sync.pages === "object" &&
        Object.keys(sync.pages).length
    );
  }

  function slideSyncMeta(slide) {
    return {
      slide_id: slide.id,
      nombre: slide.nombre || "",
      fondo: slide.fondo || "",
      tema: slide.tema ? cloneJson(slide.tema) : null,
    };
  }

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

  function modal(title, body, actions, options = {}) {
    const className = options.className || "";
    if (typeof showModal === "function") {
      showModal({ title, body, html: true, actions: actions || [], className });
      return;
    }
    const overlay = document.getElementById("modal-overlay");
    if (!overlay) return;
    const dialog = overlay.querySelector(".modal");
    if (dialog) {
      dialog.className = ["modal"]
        .concat((actions || []).length >= 3 ? ["modal--wide"] : [])
        .concat(className ? [className] : [])
        .join(" ");
    }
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
        if (["chart", "kpi", "table", "insights"].indexOf(tipo) < 0) return;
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

  function cleanAudienceTags(values) {
    const result = [];
    if (!Array.isArray(values)) return result;
    values.forEach((raw) => {
      const clean = String(raw || "").trim().slice(0, 60);
      if (clean && result.indexOf(clean) < 0) result.push(clean);
    });
    return result;
  }

  function deckCatalog() {
    if (!state.deck) return [];
    if (!Array.isArray(state.deck.audiencias)) state.deck.audiencias = [];
    return state.deck.audiencias;
  }

  function globalAudiencias() {
    return cleanAudienceTags(deckCatalog());
  }

  function isWidgetElement(element) {
    return (
      Boolean(element) &&
      String(element.tipo || "").toLowerCase() === "widget"
    );
  }

  function hasWidgetAudienceOverride(element) {
    return (
      isWidgetElement(element) &&
      Object.prototype.hasOwnProperty.call(element, "audiencias") &&
      Array.isArray(element.audiencias)
    );
  }

  function slideBaseTags(slide) {
    return cleanAudienceTags(slide && slide.tags);
  }

  function elementAudiencias(element, slide) {
    if (!isWidgetElement(element)) return [];
    if (hasWidgetAudienceOverride(element)) {
      return cleanAudienceTags(element.audiencias);
    }
    return slideBaseTags(slide);
  }

  function slideAudiencias(slide) {
    const elements = ((slide && slide.elementos) || []).filter(Boolean);
    let hasWidgets = false;
    let hasNonWidget = false;
    elements.forEach((element) => {
      if (isWidgetElement(element)) hasWidgets = true;
      else hasNonWidget = true;
    });
    const tags =
      !hasWidgets || hasNonWidget ? slideBaseTags(slide) : [];
    elements.forEach((element) => {
      if (!isWidgetElement(element)) return;
      elementAudiencias(element, slide).forEach((tag) => {
        if (tag && tags.indexOf(tag) < 0) tags.push(tag);
      });
    });
    return tags;
  }

  function stripAudienceFromSlides(tag) {
    const clean = String(tag || "").trim();
    if (!clean) return 0;
    let changed = 0;
    slides().forEach((slide) => {
      if (Array.isArray(slide.tags)) {
        const next = slide.tags.filter((item) => String(item || "").trim() !== clean);
        if (next.length !== slide.tags.length) {
          slide.tags = next;
          changed += 1;
        }
      }
      (slide.elementos || []).forEach((element) => {
        if (!isWidgetElement(element) || !hasWidgetAudienceOverride(element)) return;
        const next = element.audiencias.filter(
          (item) => String(item || "").trim() !== clean
        );
        if (next.length !== element.audiencias.length) {
          if (next.length) element.audiencias = next;
          else delete element.audiencias;
          changed += 1;
        }
      });
    });
    return changed;
  }

  function pageTitle(pageId) {
    if (!pageId) return "";
    const pages = (state.dashboard && state.dashboard.pages) || [];
    const page = pages.find((item) => item.id === pageId);
    return page ? page.titulo || page.id : `Hoja eliminada (${pageId})`;
  }

  function widgetPageTitle(widgetId) {
    const pages = (state.dashboard && state.dashboard.pages) || [];
    for (let i = 0; i < pages.length; i += 1) {
      const page = pages[i];
      if (
        (page.widgets || []).some(
          (widget) => widget && widget.id === widgetId
        )
      ) {
        return page.titulo || page.id || "";
      }
    }
    return "";
  }

  function slideTitle(slide, index) {
    const name = String((slide && slide.nombre) || "").trim().replace(/\s+/g, " ");
    if (name) {
      return name.length > 42 ? name.slice(0, 42) + "…" : name;
    }
    const text = ((slide && slide.elementos) || []).find(
      (item) => item.tipo === "texto" && String(item.texto || "").trim()
    );
    if (text) {
      const raw = String(text.texto).trim().replace(/\s+/g, " ");
      return raw.length > 42 ? raw.slice(0, 42) + "…" : raw;
    }
    return `Diapositiva ${index + 1}`;
  }

  function notifyStudioDirty() {
    if (typeof window.updateStudioSaveState === "function") {
      window.updateStudioSaveState();
    }
  }

  function markDirty() {
    state.dirty = true;
    renderStatus();
    renderActions();
    notifyStudioDirty();
  }

  function setBusy(busy) {
    state.busy = Boolean(busy);
    renderStatus();
    renderActions();
  }

  /* ----------------------------------------------------------------- render */
  function render() {
    renderStatus();
    renderSlides();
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
    if (state.config && state.config.auto_publicar) {
      parts.push("Publicación automática activa");
    }
    if (estado.desactualizado) parts.push("Desactualizado");
    if (state.syncError) parts.push("Error de generación automática");
    if (state.dirty) parts.push("Cambios sin guardar");
    if (state.busy) parts.push("Generando…");
    target.textContent = parts.join(" · ");
  }

  function renderActions() {
    const editor = state.role === "editor";
    const hasSlides = slides().length > 0;
    const estado = state.estado || {};
    const canDownload = editor && hasSlides && !state.busy;
    const set = (id, hidden) => {
      const item = document.getElementById(id);
      if (item) item.hidden = hidden;
    };
    const downloadButton = document.getElementById("sl-download");
    if (downloadButton) {
      downloadButton.hidden = !editor;
      downloadButton.disabled = !canDownload;
      downloadButton.title = !hasSlides
        ? "Agrega al menos una diapositiva para descargar."
        : estado.desactualizado || state.dirty
        ? "Guarda los cambios y descarga la presentación."
        : "Descargar presentación autorizada.";
    }
    set("sl-add-slide", !editor);
    set("sl-sync", !editor);
    set("sl-audiences", !editor);
    document.querySelectorAll("[data-sl-add]").forEach((button) => {
      button.hidden = !editor;
    });
    set("sl-delete", !editor);
  }

  function moveSlide(from, to) {
    const list = slides();
    if (
      from === to ||
      from < 0 ||
      to < 0 ||
      from >= list.length ||
      to >= list.length
    ) {
      return;
    }
    const moved = list.splice(from, 1)[0];
    list.splice(to, 0, moved);
    markDirty();
    render();
  }

  function bindSlideReorder(item, slide, index) {
    item.addEventListener("dragstart", (event) => {
      if (state.role !== "editor") return;
      state.dragSlideId = slide.id;
      item.classList.add("is-dragging");
      if (event.dataTransfer) {
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", slide.id);
      }
    });
    item.addEventListener("dragend", () => {
      state.dragSlideId = null;
      item.classList.remove("is-dragging");
      document
        .querySelectorAll("#sl-slides .sl-drop-target")
        .forEach((target) => target.classList.remove("sl-drop-target"));
    });
    item.addEventListener("dragover", (event) => {
      if (!state.dragSlideId || state.dragSlideId === slide.id) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
      item.classList.add("sl-drop-target");
    });
    item.addEventListener("dragleave", () => {
      item.classList.remove("sl-drop-target");
    });
    item.addEventListener("drop", (event) => {
      event.preventDefault();
      item.classList.remove("sl-drop-target");
      const sourceId =
        (event.dataTransfer && event.dataTransfer.getData("text/plain")) ||
        state.dragSlideId;
      if (!sourceId || sourceId === slide.id) return;
      const list = slides();
      const from = list.findIndex((entry) => entry.id === sourceId);
      const to = list.findIndex((entry) => entry.id === slide.id);
      if (from < 0 || to < 0) return;
      state.dragSlideId = null;
      moveSlide(from, to);
    });
    item.addEventListener("keydown", (event) => {
      if (event.altKey && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
        event.preventDefault();
        moveSlide(index, event.key === "ArrowUp" ? index - 1 : index + 1);
      }
    });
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
    const editable = state.role === "editor";
    slides().forEach((slide, index) => {
      const item = node("div", "sl-slide-item");
      item.dataset.slideId = slide.id;
      item.draggable = editable;
      item.setAttribute("role", "button");
      item.tabIndex = 0;
      if (slide.id === state.slideId) item.classList.add("is-active");
      if (editable) {
        const handle = node("span", "sl-slide-handle", "⋮⋮");
        handle.title = "Arrastrar para reordenar (Alt+↑/↓)";
        item.appendChild(handle);
      }
      item.appendChild(node("span", "sl-slide-title", slideTitle(slide, index)));
      const effectiveAudiencias = slideAudiencias(slide);
      if (effectiveAudiencias.length) {
        item.appendChild(
          node("span", "sl-slide-tags", effectiveAudiencias.join(" · "))
        );
      }
      const selectSlide = () => {
        state.slideId = slide.id;
        state.elementId = null;
        render();
      };
      item.addEventListener("click", selectSlide);
      item.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          selectSlide();
        }
      });
      if (editable) bindSlideReorder(item, slide, index);
      host.appendChild(item);
    });
  }

  function panelScale() {
    const wrap = document.getElementById("sl-stage-wrap");
    if (!wrap) return 1;
    const available = Math.max(320, wrap.clientWidth - 48);
    return Math.min(1, available / STAGE_W);
  }

  function applyStageTheme(stage, theme) {
    if (!stage) return;
    const values = {
      "--ink": theme.texto,
      "--ink-mid": mixHex(theme.texto, theme.fondo, 0.76),
      "--ink-soft": mixHex(theme.texto, theme.fondo, 0.64),
      "--paper": theme.fondo,
      "--paper-raised": theme.superficie,
      "--paper-inset": mixHex(theme.superficie, theme.fondo, 0.78),
      "--rule": mixHex(theme.texto, theme.fondo, 0.26),
      "--rule-strong": mixHex(theme.texto, theme.fondo, 0.55),
      "--rule-light": mixHex(theme.texto, theme.fondo, 0.12),
      "--signal": theme.acento,
    };
    Object.keys(values).forEach((key) => {
      stage.style.setProperty(key, values[key]);
    });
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
    applyStageTheme(stage, slide ? slideThemeOf(slide) : LIGHT_THEME);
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

  function applyElementCardStyle(wrapper, element) {
    const style = element.estilo || {};
    if (style.background === "transparent") {
      wrapper.style.background = "transparent";
    } else if (hexValid(style.background)) {
      wrapper.style.background = normalizeHex(style.background, "#FFFFFF");
    }
    const border = style.border && typeof style.border === "object" ? style.border : {};
    const width = Number(border.width);
    if (Number.isFinite(width) && width > 0) {
      wrapper.style.border = `${width}px solid ${normalizeHex(
        border.color,
        "#7FAFBC"
      )}`;
    } else if (Number.isFinite(width) && width === 0) {
      wrapper.style.border = "0";
    }
    const radius = Number(border.radius);
    if (Number.isFinite(radius) && radius > 0) {
      wrapper.style.borderRadius = `${radius}px`;
    }
    const padding = Number(style.padding);
    if (Number.isFinite(padding) && padding > 0) {
      wrapper.style.padding = `${padding}px`;
    }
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
    applyElementCardStyle(wrapper, element);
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
      const style = element.estilo || {};
      if (element.forma === "divisor") {
        const line = node("div", "sl-divider");
        line.style.borderTopStyle = "solid";
        line.style.borderTopColor = style.color || "#7FAFBC";
        line.style.borderTopWidth = `${Math.max(
          1,
          Number(style.thickness) || 2
        )}px`;
        wrapper.appendChild(line);
      } else {
        const shape = node("div", "sl-shape");
        shape.style.background = style.color || "#002E3A";
        if (element.forma === "oval") shape.style.borderRadius = "50%";
        wrapper.appendChild(shape);
      }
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
    const slideTheme = slideThemeOf(currentSlide());
    const formato =
      element.formato && typeof element.formato === "object"
        ? element.formato
        : widget.formato;
    const spec = Object.assign({}, widget.spec || {});
    if (widget.tipo === "kpi") spec.tipo = "kpi";
    if (widget.tipo === "table") spec.tipo = "table";
    if (widget.tipo === "insights") {
      try {
        const rules = ((widget.spec && widget.spec.rules) || []).map(
          (rule) => Object.assign({}, rule, { dataset })
        );
        const data = await api("/api/dashboard/insights", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            rules,
            dataset,
            filters: {},
            derived_fields: derivedFor(dataset),
          }),
        });
        if (body.dataset.token !== String(token)) return;
        body.innerHTML = "";
        const items = data.items || [];
        if (!items.length) {
          body.textContent = "Sin hallazgos para los datos actuales.";
          return;
        }
        const list = node("ul", "insight-list");
        items.forEach((item) => {
          const row = node(
            "li",
            "insight-item insight-" + (item.severidad || "info")
          );
          row.appendChild(
            node("strong", "insight-title", item.titulo || "Hallazgo")
          );
          row.appendChild(node("span", "insight-text", item.texto || ""));
          list.appendChild(row);
        });
        body.appendChild(list);
      } catch (error) {
        if (body.dataset.token === String(token)) {
          body.textContent = error.message;
        }
      }
      return;
    }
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
          formatValue(payload.value, formato)
        );
        value.style.fontSize = "1.1rem";
        value.style.fontWeight = "700";
        value.style.color = slideTheme.texto;
        body.appendChild(value);
        const label = node("div", "kpi-label", payload.label || "");
        label.style.fontSize = "0.65rem";
        label.style.color = mixHex(slideTheme.texto, slideTheme.fondo, 0.68);
        body.appendChild(label);
        return;
      }
      if (payload.kind === "table") {
        body.innerHTML = "";
        const rows = payload.rows || [];
        const columns = rows.length
          ? (payload.campos || Object.keys(rows[0])).slice(0, 6)
          : [];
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
              (payload.formato || {})[name] || formato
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
        const themed = applyDashboardFigureTheme(payload.figure, slideTheme);
        const layout = Object.assign({}, themed.layout || {}, {
          autosize: true,
          margin: { l: 16, r: 16, t: 28, b: 24 },
        });
        window.Plotly.newPlot(
          plot,
          themed.data || [],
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
        slideAudiencias(slide).length
          ? `Audiencias: ${slideAudiencias(slide).join(", ")}`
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
      if (isWidgetElement(element)) {
        const audiencias = elementAudiencias(element, slide);
        host.appendChild(node("div", "sl-panel-title", "Audiencias del widget"));
        host.appendChild(
          node(
            "p",
            "sl-empty",
            hasWidgetAudienceOverride(element)
              ? audiencias.length
                ? `Personalizadas: ${audiencias.join(", ")}`
                : "Personalizadas: sin audiencias."
              : audiencias.length
              ? `Hereda de la diapositiva: ${audiencias.join(", ")}`
              : "Hereda de la diapositiva (sin audiencias)."
          )
        );
      }
    }
    host.appendChild(node("p", "sl-empty", "Modo lectura."));
  }

  function renderWidgetAudienceControls(host, slide, element) {
    if (!isWidgetElement(element)) return;
    host.appendChild(node("div", "sl-panel-title", "Audiencias del widget"));
    const catalog = globalAudiencias();
    const override = hasWidgetAudienceOverride(element);
    const effective = elementAudiencias(element, slide);
    if (!override) {
      host.appendChild(
        node(
          "p",
          "sl-empty",
          effective.length
            ? `Hereda de la diapositiva: ${effective.join(", ")}.`
            : "Hereda de la diapositiva (sin audiencias)."
        )
      );
      if (effective.length) {
        const inheritedHost = node("div", "sl-tags");
        effective.forEach((tag) => {
          const chip = node("span", "sl-tag is-inherited", tag);
          chip.title = "Heredada de la diapositiva";
          inheritedHost.appendChild(chip);
        });
        host.appendChild(inheritedHost);
      }
      const customize = node(
        "button",
        "btn btn--ghost btn--sm",
        "Personalizar"
      );
      customize.type = "button";
      customize.disabled = !catalog.length;
      customize.title = catalog.length
        ? "Definir audiencias propias para este widget"
        : "Crea primero una audiencia con Administrar audiencias";
      customize.addEventListener("click", () => {
        element.audiencias = effective.slice();
        markDirty();
        render();
      });
      host.appendChild(customize);
      return;
    }
    host.appendChild(node("p", "sl-empty", "Personalizadas para este widget."));
    if (!catalog.length) {
      host.appendChild(
        node(
          "p",
          "sl-empty",
          "Sin audiencias en el catálogo. Créalas con Administrar audiencias."
        )
      );
    }
    const toggles = node("div", "sl-tags");
    catalog.forEach((tag) => {
      const active = effective.indexOf(tag) >= 0;
      const chip = node(
        "button",
        "sl-tag" + (active ? " is-active" : ""),
        tag
      );
      chip.type = "button";
      chip.setAttribute("aria-pressed", String(active));
      chip.title = "Aplicar/quitar a este widget";
      chip.addEventListener("click", () => {
        const current = cleanAudienceTags(element.audiencias);
        const index = current.indexOf(tag);
        if (index >= 0) current.splice(index, 1);
        else current.push(tag);
        element.audiencias = current;
        markDirty();
        render();
      });
      toggles.appendChild(chip);
    });
    host.appendChild(toggles);
    const reset = node(
      "button",
      "btn btn--ghost btn--sm",
      "Volver a heredar"
    );
    reset.type = "button";
    reset.addEventListener("click", () => {
      delete element.audiencias;
      markDirty();
      render();
    });
    host.appendChild(reset);
  }

  function clampElement(element) {
    element.w = Math.max(MIN_W, Math.min(element.w || MIN_W, STAGE_W * EMU));
    element.h = Math.max(MIN_H, Math.min(element.h || MIN_H, STAGE_H * EMU));
    element.x = Math.max(0, Math.min(element.x || 0, STAGE_W * EMU - element.w));
    element.y = Math.max(0, Math.min(element.y || 0, STAGE_H * EMU - element.h));
  }

  function cardStyleControls(element) {
    const host = node("div");
    const style = element.estilo || (element.estilo = {});
    host.appendChild(node("div", "sl-panel-title", "Tarjeta"));
    const grid = node("div", "sl-grid2");
    grid.appendChild(
      row(
        "Fondo tarjeta",
        input(
          hexValid(style.background) ? style.background : "#04191F",
          "color",
          (value) => {
            style.background = normalizeHex(value, "#04191F");
            markDirty();
            renderStage();
            renderInspector();
          }
        )
      )
    );
    const transparent = document.createElement("input");
    transparent.type = "checkbox";
    transparent.checked = style.background === "transparent";
    transparent.addEventListener("change", () => {
      if (transparent.checked) {
        style.background = "transparent";
      } else {
        style.background = hexValid(style.background)
          ? style.background
          : "#04191F";
      }
      markDirty();
      renderStage();
      renderInspector();
    });
    const transparentWrap = node("label", "sl-check");
    transparentWrap.appendChild(transparent);
    transparentWrap.appendChild(node("span", null, "Transparente"));
    grid.appendChild(row("Fondo", transparentWrap));
    host.appendChild(grid);

    const currentBorder =
      style.border && typeof style.border === "object" ? style.border : {};
    const setBorder = (patch) => {
      style.border = Object.assign(
        { color: "#7FAFBC", width: 0, radius: 0 },
        style.border && typeof style.border === "object" ? style.border : {},
        patch
      );
      markDirty();
      renderStage();
      renderInspector();
    };
    const borderGrid = node("div", "sl-grid2");
    borderGrid.appendChild(
      row(
        "Color borde",
        input(
          hexValid(currentBorder.color) ? currentBorder.color : "#7FAFBC",
          "color",
          (value) => setBorder({ color: normalizeHex(value, "#7FAFBC") })
        )
      )
    );
    borderGrid.appendChild(
      row(
        "Grosor borde",
        input(
          currentBorder.width === undefined ? 0 : currentBorder.width,
          "number",
          (value) =>
            setBorder({
              width: Math.max(0, Math.min(12, Number(value) || 0)),
            }),
          { min: "0", max: "12" }
        )
      )
    );
    borderGrid.appendChild(
      row(
        "Radio",
        input(
          currentBorder.radius === undefined ? 0 : currentBorder.radius,
          "number",
          (value) =>
            setBorder({
              radius: Math.max(0, Math.min(48, Number(value) || 0)),
            }),
          { min: "0", max: "48" }
        )
      )
    );
    host.appendChild(borderGrid);
    host.appendChild(
      row(
        "Padding",
        input(
          style.padding === undefined ? 0 : style.padding,
          "number",
          (value) => {
            style.padding = Math.max(0, Math.min(64, Number(value) || 0));
            markDirty();
            renderStage();
            renderInspector();
          },
          { min: "0", max: "64" }
        )
      )
    );
    return host;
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
    host.appendChild(
      row(
        "Nombre",
        input(slide.nombre || "", "text", (value) => {
          slide.nombre = String(value || "").trim().slice(0, 80);
          markDirty();
          renderSlides();
        })
      )
    );
    const pageOptions = [["", "Sin hoja"]].concat(
      ((state.dashboard && state.dashboard.pages) || []).map((page) => [
        page.id,
        page.titulo || page.id,
      ])
    );
    host.appendChild(
      row(
        "Hoja (sección)",
        select(pageOptions, slide.page_id || "", (value) => {
          slide.page_id = value || null;
          markDirty();
          renderSlides();
          renderInspector();
        })
      )
    );
    host.appendChild(
      node("div", "sl-panel-title", "Audiencias de la diapositiva (opcional)")
    );
    host.appendChild(
      node(
        "p",
        "sl-empty",
        "Los widgets de esta diapositiva heredan estas audiencias; puedes personalizar cada widget."
      )
    );
    const tagsHost = node("div", "sl-tags");
    const catalog = globalAudiencias();
    if (!catalog.length) {
      tagsHost.appendChild(
        node(
          "p",
          "sl-empty",
          "Sin audiencias. Créalas con Administrar audiencias."
        )
      );
    }
    catalog.forEach((tag) => {
      const active = (slide.tags || []).indexOf(tag) >= 0;
      const chip = node(
        "button",
        "sl-tag" + (active ? " is-active" : ""),
        tag
      );
      chip.type = "button";
      chip.setAttribute("aria-pressed", String(active));
      chip.title = "Aplicar/quitar a la diapositiva completa";
      chip.addEventListener("click", () => {
        slide.tags = slide.tags || [];
        const index = slide.tags.indexOf(tag);
        if (index >= 0) slide.tags.splice(index, 1);
        else slide.tags.push(tag);
        markDirty();
        render();
      });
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
      renderWidgetAudienceControls(host, slide, element);
      host.appendChild(geometryControls(element));
      host.appendChild(typeControls(element));
      host.appendChild(cardStyleControls(element));
      host.appendChild(layerControls(element));
      if (element.origen_widget_id) {
        const resetElement = node(
          "button",
          "btn btn--ghost btn--sm",
          "Restablecer elemento desde hoja"
        );
        resetElement.type = "button";
        resetElement.addEventListener("click", () => {
          resetElementFromSheet(element.id);
        });
        host.appendChild(resetElement);
      }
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
      copy.page_id = null;
      if (copy.nombre) copy.nombre = `${copy.nombre} (copia)`;
      (copy.elementos || []).forEach((item) => {
        item.id = uid("e");
        delete item.origen_widget_id;
      });
      copy.tags = (copy.tags || []).slice();
      slides().push(copy);
      state.slideId = copy.id;
      state.elementId = null;
      markDirty();
      render();
    });
    host.appendChild(duplicate);
    if (pageForSlide(slide)) {
      const resetSlide = node(
        "button",
        "btn btn--ghost btn--sm",
        "Restablecer diapositiva desde hoja"
      );
      resetSlide.type = "button";
      resetSlide.addEventListener("click", () => {
        resetSlideFromSheet(slide.id);
      });
      host.appendChild(resetSlide);
    }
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
              ["divisor", "Divisor / Línea"],
            ],
            element.forma || "rect",
            (value) => {
              element.forma = value;
              markDirty();
              renderStage();
              renderInspector();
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
      if (element.forma === "divisor") {
        host.appendChild(
          row(
            "Grosor",
            input(
              style.thickness === undefined ? 2 : style.thickness,
              "number",
              (value) => {
                style.thickness = Math.max(
                  1,
                  Math.min(24, Number(value) || 2)
                );
                markDirty();
                renderStage();
              },
              { min: "1", max: "24" }
            )
          )
        );
      }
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
    const zRow = row(
      "Capa (z)",
      input(element.z || 0, "number", (value) => {
        element.z = Math.round(Number(value) || 0);
        markDirty();
        renderStage();
      })
    );
    zRow.classList.add("sl-grid-span");
    host.appendChild(zRow);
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
    host.appendChild(back);
    host.appendChild(front);
    return host;
  }

  /* ------------------------------------------------------------- element add */
  function addSlide() {
    const slide = {
      id: uid("s"),
      nombre: "",
      page_id: null,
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

  function audienceUsageText(tag) {
    let slideCount = 0;
    let widgetCount = 0;
    slides().forEach((slide) => {
      if (slideAudiencias(slide).indexOf(tag) >= 0) slideCount += 1;
      (slide.elementos || []).forEach((element) => {
        if (!isWidgetElement(element)) return;
        if (elementAudiencias(element, slide).indexOf(tag) >= 0) {
          widgetCount += 1;
        }
      });
    });
    const parts = [];
    if (slideCount) parts.push(`${slideCount} diapositiva(s)`);
    if (widgetCount) parts.push(`${widgetCount} widget(s)`);
    return parts.length
      ? `Usada en ${parts.join(" y ")}.`
      : "Sin uso en diapositivas.";
  }

  function deleteDeckAudience(tag) {
    const clean = String(tag || "").trim();
    if (!clean || state.role !== "editor" || !state.deck) return;
    modal(
      "Eliminar audiencia",
      escapeHtml(
        `¿Eliminar la audiencia "${clean}"? ${audienceUsageText(clean)} ` +
          "Si está en uso en Envíos, no se podrá guardar hasta reasignar sus grupos."
      ),
      [
        { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
        {
          label: "Eliminar",
          className: "btn--danger",
          onClick: () => {
            closeModal();
            state.deck.audiencias = globalAudiencias().filter(
              (item) => item !== clean
            );
            stripAudienceFromSlides(clean);
            markDirty();
            render();
            openAudiencesManager();
          },
        },
      ]
    );
  }

  function openAudiencesManager() {
    if (state.role !== "editor" || !state.deck) return;
    modal("Administrar audiencias", "", [
      { label: "Cerrar", className: "btn--ghost", onClick: closeModal },
    ]);
    const body = document.getElementById("modal-body");
    if (!body) return;
    const renderManager = () => {
      body.innerHTML = "";
      body.appendChild(
        node(
          "p",
          "sl-empty",
          "Catálogo de audiencias de las diapositivas. Los grupos de Envíos usan este catálogo."
        )
      );
      const host = node("div", "sl-tags");
      const catalog = globalAudiencias();
      if (!catalog.length) {
        host.appendChild(node("p", "sl-empty", "Aún no hay audiencias."));
      }
      catalog.forEach((tag) => {
        const chip = node("span", "sl-tag is-active", tag);
        chip.title = audienceUsageText(tag);
        const remove = node("button", null, "×");
        remove.type = "button";
        remove.title = "Eliminar audiencia";
        remove.addEventListener("click", () => deleteDeckAudience(tag));
        chip.appendChild(remove);
        host.appendChild(chip);
      });
      body.appendChild(node("div", "sl-panel-title", "Audiencias"));
      body.appendChild(host);
      body.appendChild(node("div", "sl-panel-title", "Agregar audiencia"));
      const input = document.createElement("input");
      input.type = "text";
      input.placeholder = "Nueva audiencia (Enter)";
      const addAudience = () => {
        const clean = String(input.value || "").trim().slice(0, 60);
        if (!clean) return;
        if (globalAudiencias().indexOf(clean) >= 0) {
          showError("La audiencia ya existe.");
          return;
        }
        deckCatalog().push(clean);
        markDirty();
        input.value = "";
        renderManager();
        render();
      };
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault();
          addAudience();
        }
      });
      body.appendChild(input);
      const addButton = node(
        "button",
        "btn btn--ghost btn--sm",
        "Añadir audiencia"
      );
      addButton.type = "button";
      addButton.addEventListener("click", addAudience);
      body.appendChild(addButton);
    };
    renderManager();
  }

  function openWidgetPicker() {
    const widgets = Object.keys(state.widgetMap).map(
      (id) => state.widgetMap[id]
    );
    if (!widgets.length) {
      showError("No hay widgets disponibles en el Dashboard.");
      return;
    }
    const grid = node("div", "sl-picker");
    widgets.forEach((widget) => {
      const button = node("button", "sl-picker-item");
      button.type = "button";
      button.appendChild(node("strong", null, widgetLabel(widget)));
      const hoja = widgetPageTitle(widget.id);
      const details = [
        widget.tipo,
        hoja ? `Hoja: ${hoja}` : "",
      ].filter(Boolean);
      button.appendChild(node("span", null, details.join(" · ")));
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
  function pruneOrphanWidgetElements() {
    let removed = 0;
    slides().forEach((slide) => {
      const before = (slide.elementos || []).length;
      slide.elementos = (slide.elementos || []).filter((item) => {
        if (!item || item.tipo !== "widget") return true;
        return Boolean(state.widgetMap[item.widget_id]);
      });
      removed += before - slide.elementos.length;
    });
    return removed;
  }

  function widgetReadingOrder(widgets) {
    return widgets
      .map((widget, index) => ({ widget, index }))
      .sort((a, b) => {
        const ga = a.widget.grid || {};
        const gb = b.widget.grid || {};
        const ay = Number(ga.y) || 0;
        const by = Number(gb.y) || 0;
        if (ay !== by) return ay - by;
        const ax = Number(ga.x) || 0;
        const bx = Number(gb.x) || 0;
        if (ax !== bx) return ax - bx;
        return a.index - b.index;
      })
      .map((entry) => entry.widget);
  }

  function slideLayoutForWidgets(widgets) {
    const maxBottom = widgets.reduce((max, widget) => {
      const grid = widget.grid || {};
      return Math.max(
        max,
        (Number(grid.y) || 0) + Math.max(1, Number(grid.h) || 1)
      );
    }, 1);
    const naturalW =
      DASH_PAD * 2 +
      GRID_COLUMNS * DASH_COL_UNIT +
      (GRID_COLUMNS - 1) * DASH_GAP;
    const naturalH =
      DASH_PAD * 2 +
      maxBottom * DASH_ROW_UNIT +
      Math.max(0, maxBottom - 1) * DASH_GAP;
    const scale = Math.max(
      0.000001,
      Math.min(
        (STAGE_W - SLIDE_SAFE_MARGIN * 2) / naturalW,
        (STAGE_H - SLIDE_SAFE_MARGIN * 2) / naturalH
      )
    );
    const renderedW = naturalW * scale;
    return {
      scale,
      marginX: Math.max(SLIDE_SAFE_MARGIN, (STAGE_W - renderedW) / 2),
      marginY: SLIDE_SAFE_MARGIN,
      maxBottom,
    };
  }

  function slideRectFromGrid(grid, layout) {
    const gx = Math.max(0, Number(grid && grid.x) || 0);
    const gy = Math.max(0, Number(grid && grid.y) || 0);
    const gw = Math.max(1, Number(grid && grid.w) || 4);
    const gh = Math.max(1, Number(grid && grid.h) || 3);
    const scale = layout.scale;
    const x =
      layout.marginX +
      scale * (DASH_PAD + gx * (DASH_COL_UNIT + DASH_GAP));
    const y =
      layout.marginY +
      scale * (DASH_PAD + gy * (DASH_ROW_UNIT + DASH_GAP));
    const w = scale * (gw * DASH_COL_UNIT + (gw - 1) * DASH_GAP);
    const h = scale * (gh * DASH_ROW_UNIT + (gh - 1) * DASH_GAP);
    return {
      x: Math.max(0, Math.floor(x * EMU)),
      y: Math.max(0, Math.floor(y * EMU)),
      w: Math.max(1, Math.floor(w * EMU)),
      h: Math.max(1, Math.floor(h * EMU)),
    };
  }

  function scaledLayoutPx(value, layout, fallback) {
    const numeric = Number(value);
    const base = Number.isFinite(numeric) ? numeric : fallback;
    return Number((base * layout.scale).toFixed(2));
  }

  function cardStyleFromWidget(widget, layout, theme) {
    const style = (widget && widget.style) || {};
    const border =
      style.border && typeof style.border === "object" ? style.border : {};
    const background =
      style.background === "transparent"
        ? "transparent"
        : normalizeHex(style.background, theme.superficie);
    const borderColor = normalizeHex(
      border.color,
      mixHex(theme.texto, theme.fondo, 0.26)
    );
    return {
      background,
      border: {
        color: borderColor,
        width: scaledLayoutPx(border.width, layout, 1),
        radius: scaledLayoutPx(border.radius, layout, 0),
      },
      padding: scaledLayoutPx(style.padding, layout, 12),
    };
  }

  function slideElementFromWidget(widget, layout, order, theme) {
    const rect = slideRectFromGrid(widget.grid, layout);
    const base = {
      id: "sync_" + widget.id,
      origen_widget_id: widget.id,
      x: rect.x,
      y: rect.y,
      w: rect.w,
      h: rect.h,
      rot: 0,
      z:
        widget.z !== undefined &&
        widget.z !== null &&
        Number.isFinite(Number(widget.z))
          ? Number(widget.z)
          : order,
      estilo: {},
    };
    const tipo = String(widget.tipo || "").toLowerCase();
    const style = widget.style || {};
    const card = cardStyleFromWidget(widget, layout, theme);
    if (tipo === "title" || tipo === "text") {
      const titulo = style.titulo || {};
      const weight = Number(titulo.weight) || (tipo === "title" ? 700 : 400);
      const baseSize = Number.isFinite(Number(titulo.size))
        ? Number(titulo.size)
        : tipo === "title"
        ? 22
        : 13;
      return Object.assign(base, {
        tipo: "texto",
        texto: widget.texto || (tipo === "title" ? "Título" : ""),
        estilo: Object.assign({}, card, {
          size: scaledLayoutPx(baseSize, layout, baseSize),
          color: normalizeHex(titulo.color, theme.texto),
          bold: weight >= 600,
          align: style.align || titulo.align || "left",
          fuente:
            String(style.titulo && style.titulo.fuente ? style.titulo.fuente : "") ||
            "Segoe UI",
        }),
      });
    }
    if (tipo === "divider") {
      const shape = style.shape || {};
      const thickness = Number.isFinite(Number(shape.thickness))
        ? Number(shape.thickness)
        : 2;
      return Object.assign(base, {
        tipo: "forma",
        forma: "divisor",
        estilo: Object.assign({}, card, {
          color: normalizeHex(shape.fill, "#7FAFBC"),
          thickness: scaledLayoutPx(thickness, layout, 2),
        }),
      });
    }
    if (tipo === "shape") {
      const shape = style.shape || {};
      return Object.assign(base, {
        tipo: "forma",
        forma: "rect",
        estilo: Object.assign({}, card, {
          color: normalizeHex(shape.fill, "#0E6B72"),
        }),
      });
    }
    if (["chart", "kpi", "table", "insights"].indexOf(tipo) >= 0) {
      const result = Object.assign(base, {
        tipo: "widget",
        widget_id: widget.id,
        widget_tipo: tipo,
        dataset: widget.dataset || "",
        estilo: Object.assign({}, card),
      });
      if (widget.formato && typeof widget.formato === "object") {
        result.formato = cloneJson(widget.formato);
      }
      return result;
    }
    return null;
  }

  function pageTitleForSync(page) {
    return String((page && (page.titulo || page.id)) || "Hoja").slice(0, 80);
  }

  function widgetsForPage(page) {
    return ((page && page.widgets) || []).filter((widget) => widget && widget.id);
  }

  function freshElementsForPage(page, layout, theme) {
    return widgetsForPage(page)
      .map((widget, index) =>
        slideElementFromWidget(widget, layout, index + 1, theme)
      )
      .filter(Boolean);
  }

  function browserSlide(page, theme, builtElements) {
    const widgets = widgetsForPage(page);
    const layout = slideLayoutForWidgets(widgets);
    const elementos =
      builtElements || freshElementsForPage(page, layout, theme);
    const slide = {
      id: uid("s"),
      nombre: pageTitleForSync(page),
      page_id: page.id || null,
      notas: "",
      tags: [],
      fondo: theme.fondo,
      tema: cloneJson(theme),
      elementos,
    };
    const entry = Object.assign({}, slideSyncMeta(slide), {
      elements: {},
      omitted: {},
    });
    elementos.forEach((element) => {
      entry.elements[element.id] = { hash: elementHash(element) };
    });
    return { slide, entry };
  }

  function pageForSlide(slide) {
    if (!slide || !slide.page_id) return null;
    return (
      ((state.dashboard && state.dashboard.pages) || []).find(
        (page) => page.id === slide.page_id
      ) || null
    );
  }

  function removeElementById(list, id) {
    const index = (list || []).findIndex((item) => item && item.id === id);
    if (index >= 0) {
      list.splice(index, 1);
      return true;
    }
    return false;
  }

  function syncPartialPages(theme, stats) {
    const pages = (state.dashboard && state.dashboard.pages) || [];
    const registry = ensureDeckSync();
    pages.forEach((page) => {
      const widgets = widgetsForPage(page);
      const layout = slideLayoutForWidgets(widgets);
      const fresh = freshElementsForPage(page, layout, theme);
      const freshById = new Map(fresh.map((element) => [element.id, element]));
      let entry = registry.pages[page.id] || null;
      let slide = slides().find((item) => item.page_id === page.id) || null;
      if (!slide && entry && entry.slide_id) {
        slide =
          slides().find((item) => item.id === entry.slide_id) || null;
      }
      if (!slide) {
        if (entry) {
          stats.omittedPages += 1;
          return;
        }
        const built = browserSlide(page, theme, fresh);
        slides().push(built.slide);
        registry.pages[page.id] = built.entry;
        stats.createdSlides += 1;
        stats.addedElements += built.slide.elementos.length;
        return;
      }
      if (entry && entry.slide_id !== slide.id) entry = null;
      const beforeSlide = JSON.stringify(slide);
      const title = pageTitleForSync(page);
      if (!entry) {
        slide.nombre = title;
        slide.fondo = theme.fondo;
        slide.tema = cloneJson(theme);
      } else {
        if ((slide.nombre || "") === (entry.nombre || "")) {
          slide.nombre = title;
        } else {
          stats.preservedMeta += 1;
        }
        if (
          String(slide.fondo || "").toUpperCase() ===
          String(entry.fondo || "").toUpperCase()
        ) {
          slide.fondo = theme.fondo;
        } else {
          stats.preservedMeta += 1;
        }
        if (
          JSON.stringify(slide.tema || null) ===
          JSON.stringify(entry.tema || null)
        ) {
          slide.tema = cloneJson(theme);
        } else {
          stats.preservedMeta += 1;
        }
      }
      const prevElements = (entry && entry.elements) || {};
      const omitted = Object.assign({}, (entry && entry.omitted) || {});
      const currentList = Array.isArray(slide.elementos)
        ? slide.elementos.slice()
        : [];
      const currentManaged = currentList.filter(
        (item) => item && item.origen_widget_id
      );
      const managedById = new Map(
        currentManaged.map((item) => [item.id, item])
      );
      // Elementos gestionados que el usuario eliminó: quedan omitidos.
      Object.keys(prevElements).forEach((id) => {
        if (!managedById.has(id) && freshById.has(id) && !omitted[id]) {
          omitted[id] = true;
          stats.omittedElements += 1;
        }
      });
      Object.keys(omitted).forEach((id) => {
        if (!freshById.has(id)) delete omitted[id];
      });
      const nextElements = Object.assign({}, prevElements);
      const finalList = currentList.slice();
      fresh.forEach((freshElement) => {
        const id = freshElement.id;
        if (omitted[id]) {
          if (removeElementById(finalList, id)) stats.removedElements += 1;
          delete nextElements[id];
          return;
        }
        const existing = managedById.get(id) || null;
        const previous = prevElements[id];
        if (existing) {
          const edited = previous
            ? elementHash(existing) !== previous.hash
            : true;
          if (edited) {
            stats.preservedElements += 1;
            nextElements[id] = previous || { hash: elementHash(existing) };
            return;
          }
          const freshHash = elementHash(freshElement);
          if (previous && previous.hash === freshHash) {
            nextElements[id] = previous;
            return;
          }
          const position = finalList.findIndex(
            (item) => item && item.id === id
          );
          if (position >= 0) finalList[position] = freshElement;
          else finalList.push(freshElement);
          nextElements[id] = { hash: freshHash };
          stats.updatedElements += 1;
        } else {
          finalList.push(freshElement);
          nextElements[id] = { hash: elementHash(freshElement) };
          stats.addedElements += 1;
        }
      });
      // Widgets que ya no existen en la hoja.
      Object.keys(prevElements).forEach((id) => {
        if (freshById.has(id)) return;
        const existing = managedById.get(id) || null;
        delete nextElements[id];
        delete omitted[id];
        if (!existing) return;
        const edited = elementHash(existing) !== prevElements[id].hash;
        if (edited && existing.tipo !== "widget") {
          delete existing.origen_widget_id;
          stats.detachedElements += 1;
        } else if (removeElementById(finalList, id)) {
          stats.removedElements += 1;
        }
      });
      // Elementos gestionados huérfanos sin registro previo.
      currentManaged.forEach((element) => {
        if (freshById.has(element.id)) return;
        if (prevElements[element.id]) return;
        if (removeElementById(finalList, element.id)) {
          stats.removedElements += 1;
        }
      });
      slide.elementos = finalList;
      registry.pages[page.id] = Object.assign({}, slideSyncMeta(slide), {
        elements: nextElements,
        omitted,
      });
      if (beforeSlide !== JSON.stringify(slide)) stats.updatedSlides += 1;
    });
  }

  function collectTotalSyncAudiencePreservation() {
    const allowed = {};
    globalAudiencias().forEach((tag) => {
      allowed[tag] = true;
    });
    const filterTags = (values) =>
      cleanAudienceTags(values).filter((tag) => allowed[tag]);
    const registry =
      (state.deck &&
        state.deck.sync &&
        state.deck.sync.pages &&
        typeof state.deck.sync.pages === "object"
        ? state.deck.sync.pages
        : {}) || {};
    const linkedIds = {};
    Object.keys(registry).forEach((pageId) => {
      const entry = registry[pageId] || {};
      if (entry.slide_id) linkedIds[entry.slide_id] = true;
    });
    const pageTags = {};
    const overrides = {};
    const linkedWidgets = {};
    slides().forEach((slide) => {
      if (!slide || !linkedIds[slide.id]) return;
      if (slide.page_id) pageTags[slide.page_id] = filterTags(slide.tags);
    });
    slides().forEach((slide) => {
      if (!slide || !linkedIds[slide.id]) return;
      (slide.elementos || []).forEach((element) => {
        if (!isWidgetElement(element)) return;
        const widgetId = String(element.widget_id || "");
        if (!widgetId) return;
        linkedWidgets[widgetId] = true;
        if (hasWidgetAudienceOverride(element)) {
          overrides[widgetId] = filterTags(element.audiencias);
        }
      });
    });
    slides().forEach((slide) => {
      if (!slide || linkedIds[slide.id] || !slide.page_id) return;
      if (!Object.prototype.hasOwnProperty.call(pageTags, slide.page_id)) {
        pageTags[slide.page_id] = filterTags(slide.tags);
      }
      (slide.elementos || []).forEach((element) => {
        if (!isWidgetElement(element)) return;
        const widgetId = String(element.widget_id || "");
        if (!widgetId || linkedWidgets[widgetId]) return;
        if (
          !Object.prototype.hasOwnProperty.call(overrides, widgetId) &&
          hasWidgetAudienceOverride(element)
        ) {
          overrides[widgetId] = filterTags(element.audiencias);
        }
      });
    });
    return { pageTags, overrides };
  }

  function runTotalSync(theme, preserveAudiences) {
    const pages = (state.dashboard && state.dashboard.pages) || [];
    const previousSlides = slides().slice();
    const preserved =
      preserveAudiences === false
        ? { pageTags: {}, overrides: {} }
        : collectTotalSyncAudiencePreservation();
    const nextSlides = [];
    const registry = { version: 1, pages: {} };
    let elements = 0;
    pages.forEach((page) => {
      const built = browserSlide(page, theme);
      if (
        Object.prototype.hasOwnProperty.call(preserved.pageTags, page.id)
      ) {
        built.slide.tags = preserved.pageTags[page.id].slice();
      }
      built.slide.elementos.forEach((element) => {
        if (!isWidgetElement(element)) return;
        const widgetId = String(element.widget_id || "");
        if (
          widgetId &&
          Object.prototype.hasOwnProperty.call(preserved.overrides, widgetId)
        ) {
          element.audiencias = preserved.overrides[widgetId].slice();
        }
        built.entry.elements[element.id] = { hash: elementHash(element) };
      });
      nextSlides.push(built.slide);
      registry.pages[page.id] = built.entry;
      elements += built.slide.elementos.length;
    });
    state.deck.slides = nextSlides;
    state.deck.sync = registry;
    state.slideId = nextSlides.length ? nextSlides[0].id : null;
    state.elementId = null;
    return {
      createdSlides: nextSlides.length,
      removedSlides: previousSlides.length,
      elements,
      preservedAudiences: preserveAudiences !== false,
      preservedPageAudiences: Object.keys(preserved.pageTags).length,
      preservedWidgetAudiences: Object.keys(preserved.overrides).length,
    };
  }

  function syncSummaryBody(mode, stats, changed) {
    if (mode === "total") {
      const audienceNote =
        stats.preservedAudiences !== false
          ? "<p>Se conservaron el catálogo de audiencias, las audiencias de diapositivas y los overrides de widgets.</p>"
          : "<p>Se eliminaron los tags de diapositivas y los overrides de widgets.</p>";
      return (
        `<p>Sincronización total aplicada: las diapositivas se reconstruyeron desde las hojas del dashboard.</p>` +
        `<p>Diapositivas creadas: ${stats.createdSlides} · anteriores reemplazadas: ${stats.removedSlides} · elementos generados: ${stats.elements}.</p>` +
        "<p>Se eliminaron los elementos manuales y las notas de las diapositivas sincronizadas.</p>" +
        audienceNote +
        "<p>Los cambios quedan pendientes de guardar.</p>"
      );
    }
    if (!changed) {
      return "<p>No hay cambios: las diapositivas ya reflejan las hojas y tus ajustes manuales se conservaron.</p>";
    }
    const details = [
      `Diapositivas creadas: ${stats.createdSlides} · actualizadas: ${stats.updatedSlides}`,
      `Elementos nuevos: ${stats.addedElements} · actualizados: ${stats.updatedElements} · conservados por edición: ${stats.preservedElements}`,
      `Elementos eliminados: ${stats.removedElements} · desvinculados: ${stats.detachedElements}`,
    ];
    const extra = [];
    if (stats.omittedElements) extra.push(`elementos omitidos: ${stats.omittedElements}`);
    if (stats.omittedPages) extra.push(`hojas omitidas: ${stats.omittedPages}`);
    if (stats.preservedMeta) extra.push(`metadatos preservados: ${stats.preservedMeta}`);
    return (
      "<p>Sincronización parcial aplicada. Se respetaron tus ediciones y lo agregado manualmente.</p>" +
      `<ul>${details.map((line) => `<li>${line}</li>`).join("")}</ul>` +
      (extra.length ? `<p>${extra.join(" · ")}.</p>` : "") +
      "<p>Los cambios quedan pendientes de guardar.</p>"
    );
  }

  async function syncFromSheets(mode, preserveAudiences) {
    if (state.role !== "editor" || !state.deck) return;
    if (!state.dashboard) {
      showError("El dashboard no está disponible para sincronizar.");
      return;
    }
    if (!((state.dashboard.pages || []).length)) {
      showError("El dashboard no tiene hojas para sincronizar.");
      return;
    }
    state.widgetMap = widgetMapFromDashboard(state.dashboard);
    const syncMode = mode === "partial" ? "partial" : "total";
    const keepTotalAudiences = preserveAudiences !== false;
    const theme = effectiveDashboardTheme(state.dashboard);
    const stats = {
      createdSlides: 0,
      updatedSlides: 0,
      preservedMeta: 0,
      addedElements: 0,
      updatedElements: 0,
      removedElements: 0,
      preservedElements: 0,
      detachedElements: 0,
      omittedElements: 0,
      omittedPages: 0,
      removedSlides: 0,
      elements: 0,
      preservedAudiences: true,
    };
    let changed = false;
    if (syncMode === "total") {
      Object.assign(stats, runTotalSync(theme, keepTotalAudiences));
      changed = true;
    } else {
      const beforeSlides = JSON.stringify(slides());
      const beforeSync = JSON.stringify(state.deck.sync || null);
      stats.removedElements += pruneOrphanWidgetElements();
      syncPartialPages(theme, stats);
      changed =
        beforeSlides !== JSON.stringify(slides()) ||
        beforeSync !== JSON.stringify(state.deck.sync || null);
    }
    if (changed) {
      markDirty();
      render();
    }
    const actions = [{ label: "Cerrar", className: "btn--ghost", onClick: closeModal }];
    if (syncMode === "partial" && stats.omittedPages > 0) {
      actions.unshift({
        label: "Restaurar hojas omitidas",
        className: "btn--ghost",
        onClick: () => {
          closeModal();
          const restored = restoreOmittedPages();
          modal(
            "Hojas restauradas",
            restored
              ? `<p>Se restauraron ${restored} diapositiva(s) desde sus hojas.</p>`
              : "<p>No hay hojas omitidas por restaurar.</p>",
            [{ label: "Cerrar", className: "btn--ghost", onClick: closeModal }]
          );
        },
      });
    }
    modal(
      "Sincronizar desde hojas",
      syncSummaryBody(syncMode, stats, changed),
      actions
    );
  }

  function requestSync() {
    if (state.role !== "editor" || !state.deck) return;
    if (!hasSyncRegistry()) {
      syncFromSheets("total", true);
      return;
    }
    modal(
      "Sincronizar desde hojas",
      "<p>Ya existe una sincronización previa. ¿Cómo quieres sincronizar?</p>" +
        "<ul>" +
        "<li><strong>Parcial (recomendada):</strong> conserva tus ediciones, elementos y diapositivas manuales, notas, tags y lo eliminado.</li>" +
        "<li><strong>Total:</strong> reconstruye todas las diapositivas desde las hojas. Elimina elementos manuales, notas y diapositivas manuales o duplicadas.</li>" +
        "</ul>" +
        '<label class="sl-check"><input type="checkbox" id="sync-preserve-audiences" checked /> Conservar audiencias (recomendado): catálogo, tags de diapositivas y overrides de widgets</label>',
      [
        {
          label: "Parcial (recomendada)",
          className: "btn--danger",
          onClick: () => {
            closeModal();
            syncFromSheets("partial", true);
          },
        },
        {
          label: "Total",
          className: "btn--ghost",
          onClick: () => {
            const checkbox = document.getElementById(
              "sync-preserve-audiences"
            );
            const preserve = !checkbox || checkbox.checked;
            closeModal();
            syncFromSheets("total", preserve);
          },
        },
        { label: "Cancelar", className: "btn--ghost", onClick: closeModal },
      ]
    );
  }

  function resetElementFromSheet(elementId) {
    if (state.role !== "editor" || !state.deck) return false;
    const slide = currentSlide();
    if (!slide) return false;
    const list = slide.elementos || [];
    const index = list.findIndex((item) => item && item.id === elementId);
    if (index < 0) return false;
    const existing = list[index];
    const page = pageForSlide(slide);
    const widgetId = existing.origen_widget_id;
    if (!page || !widgetId) {
      showError("Este elemento no está vinculado a una hoja del dashboard.");
      return false;
    }
    const widgets = widgetsForPage(page);
    const widgetIndex = widgets.findIndex((widget) => widget.id === widgetId);
    if (widgetIndex < 0) {
      showError("El widget de origen ya no existe en la hoja.");
      return false;
    }
    const theme = effectiveDashboardTheme(state.dashboard);
    const layout = slideLayoutForWidgets(widgets);
    const fresh = slideElementFromWidget(
      widgets[widgetIndex],
      layout,
      widgetIndex + 1,
      theme
    );
    if (!fresh) {
      showError("No se pudo reconstruir este elemento desde la hoja.");
      return false;
    }
    if (hasWidgetAudienceOverride(existing)) {
      fresh.audiencias = cleanAudienceTags(existing.audiencias);
    }
    list[index] = fresh;
    const registry = ensureDeckSync();
    const entry = registry.pages[page.id] || Object.assign({}, slideSyncMeta(slide), {
      elements: {},
      omitted: {},
    });
    entry.elements = entry.elements || {};
    entry.omitted = entry.omitted || {};
    entry.elements[fresh.id] = { hash: elementHash(fresh) };
    delete entry.omitted[fresh.id];
    registry.pages[page.id] = entry;
    state.elementId = fresh.id;
    state.slideId = slide.id;
    markDirty();
    render();
    return true;
  }

  function resetSlideFromSheet(slideId) {
    if (state.role !== "editor" || !state.deck) return false;
    const slide = slides().find((item) => item.id === slideId);
    if (!slide) return false;
    const page = pageForSlide(slide);
    if (!page) {
      showError("Esta diapositiva no está vinculada a una hoja del dashboard.");
      return false;
    }
    const theme = effectiveDashboardTheme(state.dashboard);
    const widgets = widgetsForPage(page);
    const layout = slideLayoutForWidgets(widgets);
    const fresh = freshElementsForPage(page, layout, theme);
    const previousOverrides = {};
    (slide.elementos || []).forEach((element) => {
      if (!isWidgetElement(element) || !hasWidgetAudienceOverride(element)) {
        return;
      }
      const widgetId = String(element.widget_id || "");
      if (
        widgetId &&
        !Object.prototype.hasOwnProperty.call(previousOverrides, widgetId)
      ) {
        previousOverrides[widgetId] = cleanAudienceTags(element.audiencias);
      }
    });
    fresh.forEach((element) => {
      if (!isWidgetElement(element)) return;
      const widgetId = String(element.widget_id || "");
      if (
        widgetId &&
        Object.prototype.hasOwnProperty.call(previousOverrides, widgetId)
      ) {
        element.audiencias = previousOverrides[widgetId].slice();
      }
    });
    const manual = (slide.elementos || []).filter(
      (item) => item && !item.origen_widget_id
    );
    slide.elementos = manual.concat(fresh);
    slide.nombre = pageTitleForSync(page);
    slide.fondo = theme.fondo;
    slide.tema = cloneJson(theme);
    const registry = ensureDeckSync();
    const entry = Object.assign({}, slideSyncMeta(slide), {
      elements: {},
      omitted: {},
    });
    fresh.forEach((element) => {
      entry.elements[element.id] = { hash: elementHash(element) };
    });
    registry.pages[page.id] = entry;
    state.slideId = slide.id;
    state.elementId = null;
    markDirty();
    render();
    return true;
  }

  function restoreOmittedPages() {
    if (state.role !== "editor" || !state.deck) return 0;
    const dashboard = state.dashboard || {};
    const pages = dashboard.pages || [];
    const theme = effectiveDashboardTheme(dashboard);
    const registry = ensureDeckSync();
    let restored = 0;
    pages.forEach((page) => {
      const entry = registry.pages[page.id];
      if (!entry) return;
      const hasSlide =
        slides().some((slide) => slide.id === entry.slide_id) ||
        slides().some((slide) => slide.page_id === page.id);
      if (hasSlide) return;
      const built = browserSlide(page, theme);
      slides().push(built.slide);
      registry.pages[page.id] = built.entry;
      restored += 1;
    });
    if (restored > 0) {
      markDirty();
      render();
    }
    return restored;
  }

  async function open() {
    if (
      (typeof isEditor === "function" && !isEditor()) ||
      document.body.classList.contains("is-viewer")
    ) {
      throw new Error("Solo los editores pueden abrir diapositivas.");
    }
    const status = document.getElementById("sl-status");
    if (status) status.textContent = "Cargando…";
    const data = await api("/api/presentation");
    state.role = data.role || "viewer";
    state.deck = data.deck || { slides: [] };
    if (!Array.isArray(state.deck.audiencias)) state.deck.audiencias = [];
    (state.deck.slides || []).forEach((slide) => {
      if (slide && Array.isArray(slide.elementos)) {
        slide.elementos = slide.elementos.filter(
          (item) => !item || String(item.tipo || "").toLowerCase() !== "logo"
        );
      }
    });
    state.estado = data.estado || {};
    state.config = data.config || {};
    state.syncError = data.slides_sync_error || "";
    state.dashboard = data.dashboard || { pages: [] };
    state.widgetMap = widgetMapFromDashboard(state.dashboard);
    const removed = pruneOrphanWidgetElements();
    state.slideId = slides().length ? slides()[0].id : null;
    state.elementId = null;
    state.dirty = removed > 0;
    state.zoom = 1;
    state.loaded = true;
    render();
    if (state.syncError) showError(state.syncError);
    notifyStudioDirty();
  }

  async function save(showFeedback) {
    if (state.role !== "editor" || !state.deck) return false;
    const wasDirty = Boolean(state.dirty);
    const hadAuthorized =
      Object.keys((state.estado && state.estado.versiones_autorizadas) || {})
        .length > 0;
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
      if (data.estado && typeof data.estado === "object") {
        state.estado = data.estado;
      } else if (wasDirty && hadAuthorized) {
        state.estado = Object.assign({}, state.estado || {}, {
          desactualizado: true,
        });
      }
      if (data.config) state.config = data.config;
      state.syncError = data.slides_sync_error || "";
      notifyStudioDirty();
      render();
      loadAutomationStatus();
      if (state.syncError && !showFeedback) showError(state.syncError);
      if (showFeedback) {
        const body = state.syncError
          ? `La presentación se guardó, pero no se pudo publicar automáticamente: ${state.syncError}`
          : "La presentación se guardó correctamente.";
        modal("Cambios guardados", body, [
          { label: "Cerrar", className: "btn--danger", onClick: closeModal },
        ]);
      }
      return true;
    } catch (error) {
      showError(error.message);
      return false;
    }
  }

  async function generateSlides() {
    if (state.role !== "editor") return null;
    if (!slides().length) {
      showError("Agrega al menos una diapositiva.");
      return null;
    }
    if (state.dirty && !(await save(false))) return null;
    const data = await api("/api/presentation/generate", {
      method: "POST",
    });
    state.estado = data.estado || state.estado;
    render();
    return data;
  }

  async function download() {
    if (state.role !== "editor" || state.busy) return;
    setBusy(true);
    try {
      if (state.dirty && !(await save(false))) return;
      let data = await api("/api/presentation/versions");
      state.estado = data.estado || state.estado || {};
      let estado = state.estado || {};
      let map = estado.versiones_autorizadas || {};
      let keys = Object.keys(map);
      if (!keys.length || estado.desactualizado) {
        const generated = await generateSlides();
        if (!generated) return;
        const authorized = await api("/api/presentation/authorize", {
          method: "POST",
        });
        state.estado = authorized.estado || state.estado || {};
        estado = state.estado;
        map = estado.versiones_autorizadas || {};
        keys = Object.keys(map);
      }
      render();
      loadAutomationStatus();
      if (!keys.length) {
        showError("No hay versiones autorizadas para descargar.");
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
    } catch (error) {
      showError(error.message);
    } finally {
      setBusy(false);
      render();
    }
  }

  /* ------------------------------------------------------------------- bind */
  function bind() {
    const addSlideButton = document.getElementById("sl-add-slide");
    if (addSlideButton) addSlideButton.addEventListener("click", addSlide);
    const syncButton = document.getElementById("sl-sync");
    if (syncButton) syncButton.addEventListener("click", requestSync);
    const audiencesButton = document.getElementById("sl-audiences");
    if (audiencesButton) {
      audiencesButton.addEventListener("click", openAudiencesManager);
    }
    document.querySelectorAll("[data-sl-add]").forEach((button) => {
      button.addEventListener("click", () => addElement(button.dataset.slAdd));
    });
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
      if (!state.deck || !state.loaded) return;
      const wrap = document.getElementById("sl-stage-wrap");
      if (wrap && wrap.clientWidth) renderStage();
    });
  }

  window.SlidesStudio = {
    open,
    close() {
      state.loaded = false;
      state.deck = null;
      state.estado = {};
      state.config = {};
      state.dashboard = null;
      state.widgetMap = {};
      state.slideId = null;
      state.elementId = null;
      state.dirty = false;
      state.busy = false;
      state.syncError = "";
      state.dragSlideId = null;
      notifyStudioDirty();
    },
    isLoaded() {
      return Boolean(state.loaded);
    },
    isDirty() {
      return Boolean(state.dirty);
    },
    save,
    resize() {
      if (state.deck && state.loaded) renderStage();
    },
    refreshDashboard(dashboard) {
      state.dashboard = dashboard || { pages: [] };
      state.widgetMap = widgetMapFromDashboard(state.dashboard);
      if (state.loaded) {
        const removed = pruneOrphanWidgetElements();
        if (removed > 0) markDirty();
        render();
      }
    },
    syncFromSheets: requestSync,
    syncAudiencias() {
      const allowed = {};
      globalAudiencias().forEach((tag) => {
        allowed[tag] = true;
      });
      let removed = 0;
      slides().forEach((slide) => {
        const current = Array.isArray(slide.tags) ? slide.tags : [];
        const next = current.filter((tag) =>
          allowed.hasOwnProperty(String(tag || "").trim())
        );
        if (next.length !== current.length) {
          removed += current.length - next.length;
          slide.tags = next;
        }
        (slide.elementos || []).forEach((element) => {
          if (!hasWidgetAudienceOverride(element)) return;
          const previous = element.audiencias;
          const filtered = cleanAudienceTags(previous).filter(
            (tag) => allowed[tag]
          );
          if (filtered.length !== previous.length) {
            removed += previous.length - filtered.length;
            if (filtered.length) element.audiencias = filtered;
            else delete element.audiencias;
          }
        });
      });
      if (removed > 0 && state.loaded) render();
      return removed;
    },
    audiencias() {
      return globalAudiencias();
    },
    widgetUsage(widgetId) {
      let count = 0;
      slides().forEach((slide) => {
        (slide.elementos || []).forEach((element) => {
          if (
            element &&
            element.tipo === "widget" &&
            element.widget_id === widgetId
          ) {
            count += 1;
          }
        });
      });
      return count;
    },
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bind);
  } else {
    bind();
  }
})();
