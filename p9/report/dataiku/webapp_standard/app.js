/* Sección "Carga" de la Standard webapp de Reporte de Incidentes. */

const state = {
  role: "viewer",
  secciones: [],
  busy: false,
};

const POLL_MS = 2000;

/* --------------------------------------------------------------- Utilidades */
async function api(url, options = {}) {
  const response = await fetch(url, { credentials: "same-origin", ...options });
  let data = null;
  try {
    data = await response.json();
  } catch (err) {
    data = null;
  }
  if (!response.ok) {
    const message = (data && data.error) || `Error HTTP ${response.status}`;
    throw new Error(message);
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
    title: "Ejecutando procesamiento:",
    html: true,
    body: `<div class="process-line"><span class="spinner"></span><strong>${rid}</strong></div>`,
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
async function loadSections() {
  const data = await api("/api/sections");
  state.role = data.role || state.role;
  state.secciones = data.secciones || [];
  renderNavReports();
  renderGrid();
  updateFooterButton();
  const footerRole = document.getElementById("footer-role");
  footerRole.textContent = isEditor() ? "Modo editor" : "Modo lectura";
}

function sectionById(rid) {
  return state.secciones.find((section) => section.seccion_id === rid);
}

function applyEstado(rid, estado) {
  const section = sectionById(rid);
  if (!section) return;
  if (estado.status) section.estado = estado.status;
  if ("file_name" in estado) section.file_name = estado.file_name;
  if ("message" in estado) section.message = estado.message;
  renderGrid();
  updateFooterButton();
}

/* ------------------------------------------------------------------- Render */
function renderNavReports() {
  const container = document.getElementById("nav-reports");
  container.innerHTML = "";
  state.secciones.forEach((section) => {
    const button = el("button", "nav-item", section.seccion_id);
    button.type = "button";
    button.addEventListener("click", () => {
      const card = document.querySelector(`[data-rid="${section.seccion_id}"]`);
      if (card) card.scrollIntoView({ behavior: "smooth", block: "center" });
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
      return "Sin archivo cargado...";
    case "cargado":
      return section.file_name || "Archivo listo para ejecutar";
    case "procesando":
      return section.file_name ? `Procesando ${section.file_name}` : "Procesando…";
    case "listo":
      return section.file_name || "Archivo procesado";
    case "error":
      return section.message || "Ocurrió un error en el procesamiento";
    default:
      return "Sin archivo cargado...";
  }
}

function actionFor(section) {
  const editor = isEditor();
  switch (section.estado) {
    case "sin_archivo":
      return { label: "Ejecutar proceso", disabled: true, danger: false };
    case "cargado":
      if (!section.tiene_receta) {
        return { label: "Sin receta", disabled: true, danger: false };
      }
      return { label: "Ejecutar proceso", disabled: !editor, danger: false };
    case "procesando":
      return { label: "Procesando…", disabled: true, danger: false };
    case "listo":
      return { label: "Gestionar Dashboard", disabled: !editor, danger: true };
    case "error":
      if (!section.tiene_receta) {
        return { label: "Sin receta", disabled: true, danger: false };
      }
      return { label: "Reintentar", disabled: !editor, danger: false };
    default:
      return { label: "Ejecutar proceso", disabled: true, danger: false };
  }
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

    const dropzone = el("div", "dropzone");
    dropzone.appendChild(el("span", null, dropzoneLabel(section)));
    const canUpload = isEditor() && section.estado !== "procesando";
    if (!canUpload) {
      dropzone.classList.add("is-static");
    } else {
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
    }
    card.appendChild(dropzone);

    const status = el("p", "card-status", statusText(section));
    if (section.estado === "error") status.classList.add("is-error");
    card.appendChild(status);

    if (isEditor()) {
      const action = actionFor(section);
      const actions = el("div", "card-actions");
      const button = el("button", `btn ${action.danger ? "btn--danger" : ""}`.trim(), action.label);
      button.type = "button";
      button.disabled = action.disabled || state.busy;
      button.addEventListener("click", () => onCardAction(section));
      actions.appendChild(button);
      card.appendChild(actions);
    }

    grid.appendChild(card);
  });
}

/* --------------------------------------------------------------- Operaciones */
function onCardAction(section) {
  if (section.estado === "listo") {
    showModal({
      title: "Gestión de Dashboard",
      body: "La construcción del dashboard estará disponible en la siguiente sección.",
      actions: [{ label: "Cerrar", className: "btn--danger", onClick: closeModal }],
    });
    return;
  }
  runExecute(section.seccion_id);
}

async function uploadFile(rid, file) {
  const section = sectionById(rid);
  if (!section) return;
  state.busy = true;
  renderGrid();
  try {
    const form = new FormData();
    form.append("file", file);
    await api(`/api/upload/${rid}`, { method: "POST", body: form });
    await loadSections();
  } catch (error) {
    showError(error.message);
  } finally {
    state.busy = false;
    renderGrid();
  }
}

async function runExecute(rid) {
  if (state.busy) return;
  state.busy = true;
  showProcessModal(rid);
  try {
    await api(`/api/execute/${rid}`, { method: "POST" });
    const final = await pollUntilDone(rid);
    closeModal();
    await loadSections();
    if (final && final.status === "error") {
      showError(final.message || `El proceso de ${rid} falló.`);
    }
  } catch (error) {
    closeModal();
    showError(error.message);
  } finally {
    state.busy = false;
  }
}

async function pollUntilDone(rid) {
  for (;;) {
    await sleep(POLL_MS);
    const estado = await api(`/api/status/${rid}`);
    updateProcessModal(`${rid}: ${labelEstado(estado.status)}`);
    if (estado.status === "listo" || estado.status === "error") {
      applyEstado(rid, estado);
      return estado;
    }
  }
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
      section.tiene_receta &&
      (section.estado === "cargado" || section.estado === "error")
  );
}

function updateFooterButton() {
  const button = document.getElementById("btn-execute-all");
  const eligibles = eligibleForExecution();
  const completadas = state.secciones.some(
    (section) => section.tiene_receta && (section.estado === "listo" || section.estado === "error")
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
      showProcessModal(rid);
      await api(`/api/execute/${rid}`, { method: "POST" });
      const final = await pollUntilDone(rid);
      closeModal();
      await loadSections();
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

/* -------------------------------------------------------------------- Init */
function bindShell() {
  const sidebar = document.getElementById("sidebar");
  document.getElementById("hamburger").addEventListener("click", () => {
    sidebar.classList.toggle("is-collapsed");
  });
  document.getElementById("btn-execute-all").addEventListener("click", onExecuteAll);
  document.getElementById("modal-overlay").addEventListener("click", (event) => {
    if (event.target.id === "modal-overlay" && document.getElementById("modal-actions").children.length > 0) {
      closeModal();
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  setDate();
  bindShell();
  try {
    await loadSections();
  } catch (error) {
    showError(error.message);
  }
});
