const API = {
  status: "/status",
  bundles: "/bundles",
  conserved: "/conserved",
  conserve: "/conserve",
  release: "/release",
  globalReport: "/global-report",
  lastReport: "/last-report",
  backups: "/backups",
  backupStatus: "/backup/status",
  backupRun: "/backup/run",
  purgeStatus: "/purge/status",
  purgeRun: "/purge/run",
};

function apiUrl(path) {
  if (typeof getWebAppBackendUrl === "function") {
    try {
      return getWebAppBackendUrl(path);
    } catch {
      return path;
    }
  }
  return path;
}

async function fetchWithTimeout(url, options = {}, timeoutMs = 90000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

function isAbortError(error) {
  return Boolean(error && (error.name === "AbortError" || error.code === 20));
}

/* =====================================================================
   HELPERS
   ===================================================================== */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function escHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function escAttr(value) {
  return escHtml(value).replace(/'/g, "&#39;");
}


function showError(message, allowRetry = false) {
  const box = $("#app-alert");
  const txt = $("#app-alert-text");
  const retry = $("#app-alert-retry");
  if (!box || !txt) {
    alert(message);
    return;
  }
  txt.textContent = message;
  box.classList.remove("alert-warn");
  box.classList.add("alert-error");
  box.hidden = false;
  if (retry) retry.hidden = !allowRetry;
}

function showWarning(message) {
  const box = $("#app-alert");
  const txt = $("#app-alert-text");
  const retry = $("#app-alert-retry");
  if (!box || !txt) {
    console.warn(message);
    return;
  }
  txt.textContent = message;
  box.classList.remove("alert-error");
  box.classList.add("alert-warn");
  box.hidden = false;
  if (retry) retry.hidden = true;
}

function hideError() {
  const box = $("#app-alert");
  const retry = $("#app-alert-retry");
  if (box) box.hidden = true;
  if (retry) retry.hidden = true;
}

function confirmAction(options = {}) {
  const message =
    options.message || "Se solicita confirmación para continuar.";
  const modal = $("#confirm-modal");
  if (!modal) return Promise.resolve(window.confirm(message));

  const title = $("#confirm-modal-title");
  const text = $("#confirm-modal-text");
  const confirmBtn = modal.querySelector("[data-modal-confirm]");
  const cancelBtn = modal.querySelector("button[data-modal-cancel]");
  const cancelEls = modal.querySelectorAll("[data-modal-cancel]");
  const previouslyFocused = document.activeElement;

  if (title) title.textContent = options.title || "Confirmar acción";
  if (text) text.textContent = message;
  if (confirmBtn) confirmBtn.textContent = options.confirmLabel || "Confirmar";

  modal.hidden = false;
  syncModalLock();

  return new Promise((resolve) => {
    function finish(result) {
      modal.hidden = true;
      syncModalLock();
      modal.removeEventListener("keydown", onKeyDown);
      confirmBtn?.removeEventListener("click", onConfirm);
      cancelEls.forEach((el) => el.removeEventListener("click", onCancel));
      if (previouslyFocused && typeof previouslyFocused.focus === "function") {
        previouslyFocused.focus();
      }
      resolve(result);
    }
    function onConfirm() {
      finish(true);
    }
    function onCancel() {
      finish(false);
    }
    function onKeyDown(event) {
      if (event.key === "Escape") {
        event.preventDefault();
        finish(false);
      }
    }
    confirmBtn?.addEventListener("click", onConfirm);
    cancelEls.forEach((el) => el.addEventListener("click", onCancel));
    modal.addEventListener("keydown", onKeyDown);
    if (cancelBtn) cancelBtn.focus();
    else if (confirmBtn) confirmBtn.focus();
  });
}
window.confirmAction = confirmAction;

function tickClock() {
  const node = $("#topbar-clock");
  if (!node) return;
  try {
    const d = new Date();
    const fmt = new Intl.DateTimeFormat("es-MX", {
      weekday: "long",
      year: "numeric",
      month: "long",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
    node.textContent = fmt.format(d);
  } catch {
    node.textContent = new Date().toLocaleString();
  }
}

/* =====================================================================
   STATE
   ===================================================================== */
const SIZES_RETRY_MS = 5000;

window.AppState = {
  section: "CICLO",
  isLoading: false,
  busy: false,
  server: { known: true, can_edit: true, environment: "—" },
  settings: {},
  cycle: {},
  backups: { projects: [], months: [], runs: [], block_reason: "" },
  backupJob: { active: false, progress: {}, message: "" },
  backupSort: "project",
  backupShowDeleted: false,
  purgeBlockReason: "",
  purgeJob: { active: false, message: "" },
  openDetails: new Set(), // colapsables abiertos: se conservan al volver a dibujar
  latestToDelete: new Set(), // últimas versiones elegidas; no se guarda, solo aplica al botón
  conservedCount: 0,
  mode: "preview",
  deadline: "",
  bundles: [],
  recent: [],
  projects: {},
  conserved: [],
  released: new Map(), // liberados en esta sesión: siguen a la vista hasta recargar
  scanTs: "",
  recentSort: "project",
  seenRevision: "", // respaldo, aviso o depuración más reciente incluido en pantalla
  sizesApprox: false,
  sizesTimer: null,
  changes: 0, // aumenta con cada carga o marca; evita pintar datos ya superados

  async init() {
    await this.loadAll();
  },

  async loadAll({ refresh = false } = {}) {
    this.isLoading = true;
    this.changes += 1;
    hideError();
    renderPreloader("Consultando el ciclo y el pool de S3…");
    renderAll();
    try {
      const [status, bundles, conserved] = await Promise.all([
        getJson(API.status),
        getJson(API.bundles + (refresh ? "?refresh=1" : "")),
        getJson(API.conserved),
      ]);
      this.applyData(status, bundles);
      this.latestToDelete.clear();
      this.released.clear();
      this.applyConserved(conserved);
      if (this.section === "RESPALDOS") await this.loadBackups();
    } catch (error) {
      console.error(error);
      showError(
        isAbortError(error)
          ? "La consulta de S3 excedió el tiempo de espera. Se solicita reintentar."
          : `No fue posible cargar la información: ${error.message || error}`,
        true,
      );
    } finally {
      this.isLoading = false;
      renderPreloader();
      renderAll();
    }
  },

  applyData(status, bundles) {
    this.server = status.server || this.server;
    this.settings = status.settings || {};
    this.cycle = status.cycle || {};
    this.conservedCount = status.conserved_count || 0;
    this.mode = bundles.mode;
    // Las últimas versiones no venían en el aviso: no se eligen con un ciclo en curso.
    if (this.mode === "pending") this.latestToDelete.clear();
    this.deadline = bundles.deadline || "";
    this.bundles = bundles.bundles || [];
    this.recent = bundles.recent || [];
    this.projects = bundles.projects || {};
    this.purgeBlockReason = bundles.purge_block_reason || "";
    this.scanTs = bundles.scan_ts || "";
    this.seenRevision = bundles.revision || "";
    this.sizesApprox = Boolean(bundles.sizes_approx);
    // El backend limita el tiempo por consulta: los tamaños que falten se piden después.
    clearTimeout(this.sizesTimer);
    if (bundles.sizes_pending) {
      this.sizesTimer = setTimeout(() => {
        this.refreshQuietly({ fullSizes: true }).catch((error) => console.warn("No se completaron los tamaños", error));
      }, SIZES_RETRY_MS);
    }
  },

  /* Actualiza todas las secciones sin pantalla de carga ni perder lo que el usuario eligió. */
  async refreshQuietly({ refresh = false, fullSizes = false } = {}) {
    const query = refresh ? "?refresh=1" : fullSizes ? "?sizes=full" : "";
    let status, bundles, conserved, backups, stamp;
    do {
      stamp = this.changes;
      [status, bundles, conserved] = await Promise.all([
        getJson(API.status),
        getJson(API.bundles + query),
        getJson(API.conserved),
      ]);
      // Después de /bundles, para aprovechar el escaneo que acaba de hacer.
      backups = await getJson(API.backups);
    } while (stamp !== this.changes);
    this.applyData(status, bundles);
    this.applyConserved(conserved);
    this.backups = backups;
    // Una versión elegida que ya no es la última deja de estar elegida.
    const latest = new Set(keptVersions().filter((b) => b.razon === "ultima_version").map((b) => b.id));
    for (const id of [...this.latestToDelete]) if (!latest.has(id)) this.latestToDelete.delete(id);
    renderAll();
  },

  async loadConserved() {
    this.applyConserved(await getJson(API.conserved));
  },

  applyConserved(data) {
    this.conserved = data.bundles || [];
    this.conservedCount = this.conserved.length;
    for (const b of this.conserved) this.released.delete(b.id);
  },

  /* Vuelve a clasificar los bundles después de liberar uno que no estaba en la
     lista. Los que se conservaron en esta sesión no se quitan de "Ciclo". */
  async reclassify() {
    const kept = this.bundles.filter((b) => b.conservado);
    const [status, bundles] = await Promise.all([getJson(API.status), getJson(API.bundles)]);
    this.applyData(status, bundles);
    const listed = new Set(this.bundles.map((b) => b.id));
    const still = new Set(this.recent.filter((b) => b.razon === "conservado").map((b) => b.id));
    this.bundles.push(...kept.filter((b) => !listed.has(b.id) && still.has(b.id)));
  },

  async loadBackups({ refresh = false } = {}) {
    this.backups = await getJson(API.backups + (refresh ? "?refresh=1" : ""));
    // Retoma el avance si alguien más ya lanzó un respaldo.
    if (!this.backupJob.active) resumeBackupJob();
  },

  async switchSection(section) {
    this.section = section;
    syncHash();
    if (section === "RESPALDOS") {
      try {
        this.isLoading = true;
        renderAll();
        await this.loadBackups();
      } catch (error) {
        showError(`No fue posible cargar los respaldos: ${error.message || error}`);
      } finally {
        this.isLoading = false;
      }
    }
    renderAll();
  },

  get canEdit() {
    return this.server.known !== false && this.server.can_edit !== false;
  },
};

async function getJson(path, timeoutMs = 90000) {
  const response = await fetchWithTimeout(apiUrl(path), {}, timeoutMs);
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.status !== "success") {
    throw new Error(data.message || `HTTP ${response.status}`);
  }
  return data;
}

async function postJson(path, body) {
  const response = await fetchWithTimeout(
    apiUrl(path),
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
    60000,
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.status !== "success") {
    throw new Error(data.message || `HTTP ${response.status}`);
  }
  return data;
}

/* =====================================================================
   RENDER
   ===================================================================== */
function renderPreloader(text) {
  const node = $("#preloader");
  if (!node) return;
  const purging = window.AppState.purgeJob.active;
  const visible = Boolean(window.AppState.isLoading || purging);
  if (visible && text) {
    const txt = $("#preloader-text");
    if (txt) txt.textContent = text;
  }
  node.hidden = !visible;
  // Durante la eliminación, lo que queda detrás tampoco se usa con el teclado.
  for (const block of $$(".topband, .page")) block.inert = purging;
}

/* Bloques fijos de index.html: el resumen es de Depuración; los recientes, de Respaldos. */
function renderSectionBlocks() {
  const { section } = window.AppState;
  const backups = section === "RESPALDOS";
  for (const tab of $$(".viewnav-tab")) {
    if (tab.dataset.section === section) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  $("#actions-slip").hidden = backups;
  $("#recent-slip").hidden = !backups;
}

function renderAll() {
  renderSectionBlocks();
  renderHeaderStats();
  renderMain();
  renderSummary();
  renderRecentSection();
}

const REGLA_LABELS = {
  primer_dia_habil: "primer día hábil",
  primer_lunes: "primer lunes",
  primer_martes: "primer martes",
  primer_miercoles: "primer miércoles",
  primer_jueves: "primer jueves",
  primer_viernes: "primer viernes",
};

function cycleFrequency(s) {
  const meses = Number(s.ciclo_meses) || 1;
  return meses === 1 ? "cada mes" : `cada ${meses} meses`;
}

function cycleDescription(s) {
  const regla = REGLA_LABELS[s.aviso_regla] || s.aviso_regla || "—";
  return `Aviso ${cycleFrequency(s)}, el ${regla}`;
}

function renderHeaderStats() {
  const s = window.AppState.settings || {};
  const set = (id, v) => {
    const n = document.getElementById(id);
    if (n) n.textContent = v;
  };
  const dias = Number(s.retencion_dias) || 180;
  const antiguedad = dias % 30 === 0 ? plural(dias / 30, "mes", "meses") : plural(dias, "día", "días");
  set("stat-periodo-top", s.proximo_aviso ? `Próximo aviso: ${s.proximo_aviso}` : "Próximo aviso: —");
  set("stat-criterio-top", `Retención: ${antiguedad}`);
  $("#server-context").innerHTML = renderContextHeader();
  set("guide-ciclo", cycleFrequency(s).replace("cada", "Cada"));
  set("guide-ventana", Number(s.ventana_dias_habiles || 1) === 1 ? "1 día hábil" : `${s.ventana_dias_habiles} días hábiles`);
}

function serverName() {
  const s = window.AppState.server || {};
  return String(s.hostname || "—").split(".")[0];
}

function renderContextHeader() {
  const s = window.AppState.server || {};
  const item = (label, value) => `<span>${label}: <strong>${escHtml(value)}</strong></span>`;
  return `${item("Ambiente", s.environment || "—")}${item("Servidor", serverName())}${
    s.shared_pool ? item("Alcance", "PROD/COB compartido") : ""
  }`;
}

/* Tamaño total: en GB cuando los MB dejan de leerse bien. */
function fmtTotalSize(mb) {
  if (!(mb > 0)) return "—";
  return mb >= 1024 ? `${(mb / 1024).toFixed(2)} GB` : `${mb.toFixed(2)} MB`;
}

/* Cifras del ciclo: lo primero que se consulta antes de revisar la lista. */
function renderCycleStats() {
  const app = window.AppState;
  const toDelete = bundlesToDelete();
  const mb = toDelete.reduce((acc, b) => acc + (Number(b.size_mb) || 0), 0);
  const next =
    app.mode !== "pending"
      ? ["Próximo aviso", app.settings?.proximo_aviso || "—"]
      : ["Fecha de depuración", app.cycle.notice_sent_at ? `${app.deadline} 09:00` : "Por confirmar"];
  const stat = ([label, value], cls = "") => `<div class="${cls}"><dt>${escHtml(label)}</dt><dd>${escHtml(value)}</dd></div>`;
  return `<dl class="cycle-stats">
    ${stat(["Se eliminarán", plural(toDelete.length, "bundle", "bundles")], toDelete.length ? "is-delete" : "")}
    ${stat([app.sizesApprox ? "Espacio por liberar (aprox.)" : "Espacio por liberar", fmtTotalSize(mb)])}
    ${stat(["Conservados (total)", app.conservedCount])}
    ${stat(next)}
  </dl>`;
}

function slipOpen(title) {
  return `<article class="slip"><header class="slip-head"><h2 class="slip-title">${escHtml(title)}</h2></header>`;
}
function slipClose(text) {
  return `<footer class="slip-foot">${escHtml(text)}</footer></article>`;
}
function emptyBlock(word, text) {
  return `<div class="state-block"><p class="state-word">${escHtml(word)}</p><p class="state-sub">${escHtml(text)}</p></div>`;
}
function fmtSize(value) {
  const size = Number(value);
  return Number.isFinite(size) && size > 0 ? `${size.toFixed(2)} MB` : "—";
}
function fmtText(value) {
  const text = String(value ?? "").trim();
  return text && !["nan", "nat", "none", "null"].includes(text.toLowerCase()) ? text : "—";
}

function renderMain() {
  const host = $("#main-content-container");
  if (!host) return;
  const app = window.AppState;
  if (app.isLoading) {
    host.innerHTML = `${slipOpen("Consulta en curso")}
      <div class="skeleton is-tall"></div><div class="skeleton"></div><div class="skeleton is-short"></div>
      ${slipClose("Consulta del ciclo y del pool de S3")}`;
    return;
  }
  // Al volver a dibujar la misma sección, cada tabla conserva su desplazamiento.
  const scrolls = host.dataset.shown === app.section ? $$(".table-wrap", host).map((n) => [n.scrollTop, n.scrollLeft]) : [];
  if (app.section === "RESPALDOS") host.innerHTML = renderRespaldos();
  else host.innerHTML = renderCiclo();
  host.dataset.shown = app.section;
  $$(".table-wrap", host).forEach((n, i) => {
    if (scrolls[i]) [n.scrollTop, n.scrollLeft] = scrolls[i];
  });
  renderTableModal();
}

function groupByProject(items) {
  const groups = new Map();
  for (const b of items) {
    const key = b.proyecto || "—";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(b);
  }
  return groups;
}

/* El proyecto ya no existe en Dataiku, según el último respaldo con API key. */
function isInactive(proyecto) {
  return window.AppState.projects[proyecto]?.existe === false;
}

/* Colapsable de proyectos no vigentes, cerrado por defecto. */
function inactiveDetails(key, count, meta, note, content) {
  if (!count) return "";
  return `<section class="state-block"><details class="recent-details" data-keep="${key}"${window.AppState.openDetails.has(key) ? " open" : ""}>
    <summary class="recent-summary"><h3 class="field-label inactive-title">Proyectos no vigentes en Dataiku (${count})</h3><span class="recent-summary-meta">${escHtml(meta)}</span></summary>
    <div class="recent-body"><p class="recent-note">${note}</p>${content}</div></details></section>`;
}

/* El botón dice lo que hace; lo que pasará con la versión está en "Estado". */
function actionBtn(b, action) {
  const disabled = window.AppState.canEdit && !window.AppState.busy ? "" : " disabled";
  const label = action === "release" ? "Liberar" : "Conservar";
  return `<button class="status-toggle-btn" type="button" data-action="${action}" data-id="${escAttr(b.id)}"${disabled} aria-label="${label}: ${escAttr(b.bundle_name)}">${label}</button>`;
}

/* Qué pasa si se elimina un bundle. Solo informa: la depuración no lo usa. */
const IMPACT_NEW_DAYS = 30; // la última versión es tan nueva que quizá no se ha probado
const IMPACT_GAP_DAYS = 90; // salto grande hasta la siguiente versión que queda
const RISK_LABELS = { alto: "Riesgo alto", medio: "Riesgo medio", bajo: "Riesgo bajo" }; // solo en el modal

function parseDate(text) {
  return new Date(String(text || "").replace(" ", "T"));
}
function daysBetween(from, to) {
  return Math.floor((to - from) / 86400000);
}
function plural(n, one, many) {
  return `${n} ${n === 1 ? one : many}`;
}

/* Versiones del proyecto que quedarían en S3 sin `b` ni lo demás que se eliminará. */
function remainingVersions(b) {
  const app = window.AppState;
  const leaving = new Set(bundlesToDelete().map((x) => x.id));
  const marked = new Map(app.bundles.map((x) => [x.id, x]));
  return (app.projects[b.proyecto]?.versiones || [])
    .filter((v) => v.id !== b.id && !leaving.has(v.id))
    .map((v) => {
      const row = marked.get(v.id);
      const motivo = row?.conservado ? "Conservado" : row?.pospuesto ? "Siguiente ciclo" : v.motivo;
      return { ...v, motivo };
    });
}

function deleteImpact(b) {
  const info = window.AppState.projects[b.proyecto];
  if (!info) return null;
  const left = remainingVersions(b);
  const created = parseDate(b.fecha);
  const newer = left.filter((v) => parseDate(v.fecha) >= created);
  if (info.existe === false) {
    return { level: "alto", left, reason: "El proyecto no está vigente en Dataiku, por lo que es posible que no se pueda generar otro respaldo." };
  }
  if (left.length === 0) {
    return { level: "alto", left, reason: "Si se elimina, no quedará ningún respaldo del proyecto en S3." };
  }
  if (newer.length === 0) {
    return { level: "alto", left, reason: `Es la versión más reciente del proyecto. Si se elimina, la más reciente disponible será la del ${left[0].fecha.slice(0, 10)}.` };
  }
  if (left.length === 1) {
    const age = daysBetween(parseDate(left[0].fecha), new Date());
    if (age < IMPACT_NEW_DAYS) {
      return { level: "alto", left, reason: `Si se elimina, solo quedará una versión, creada hace ${plural(Math.max(0, age), "día", "días")}. Si esa versión presenta un problema, no habrá otra disponible para restaurar.` };
    }
    return { level: "medio", left, reason: "Si se elimina, solo quedará una versión del proyecto en S3." };
  }
  if (newer.length < 2) {
    return { level: "medio", left, reason: "Si se elimina, solo quedará una versión más reciente que esta; las demás son anteriores." };
  }
  const gap = daysBetween(created, parseDate(newer[newer.length - 1].fecha));
  if (gap > IMPACT_GAP_DAYS) {
    return { level: "medio", left, reason: `La siguiente versión que quedará se creó ${gap} días después. Los cambios intermedios no tendrán respaldo.` };
  }
  return { level: "bajo", left, reason: `Quedarán ${newer.length} versiones más recientes; la más cercana se creó ${plural(gap, "día", "días")} después.` };
}

function infoBtn(b) {
  if (!window.AppState.projects[b.proyecto]) return "";
  return `<button class="info-btn" type="button" data-info="${escAttr(b.id)}" aria-haspopup="dialog" title="Ver detalle" aria-label="Ver detalle de ${escAttr(b.bundle_name)}"><span class="info-icon" aria-hidden="true">i</span></button>`;
}

const INFO_MAX_VERSIONS = 5;

function openBundleInfo(id, opener) {
  const modal = $("#info-modal");
  const b = [...window.AppState.bundles, ...keptVersions()].find((x) => x.id === id);
  const impact = b && deleteImpact(b);
  if (!modal || !impact) return;
  const info = window.AppState.projects[b.proyecto];
  const exists = info.existe === null ? "No se evalúa en este servidor" : info.existe ? "Sí" : "No aparece";
  const estado = window.AppState.latestToDelete.has(b.id)
    ? "Versión más reciente: se eliminará únicamente mediante «Eliminación inmediata»"
    : b.conservado
    ? "Conservado: no se eliminará"
    : b.pospuesto
      ? "Pasa al siguiente ciclo de depuración"
      : "Se eliminará si no se conserva";
  const facts = [
    ["Proyecto", b.proyecto],
    ["Creación", b.fecha],
    ["Antigüedad", plural(daysBetween(parseDate(b.fecha), new Date()), "día", "días")],
    ["Tamaño", fmtSize(b.size_mb)],
    ["Proyecto en Dataiku", exists],
    ["Versiones en S3", info.versiones.length],
    ["Estado", estado],
  ];
  const shown = impact.left.slice(0, INFO_MAX_VERSIONS);
  const more = impact.left.length - shown.length;
  $("#info-modal-title").textContent = b.bundle_name;
  $("#info-modal-body").innerHTML = `
    <div class="info-summary"><p class="info-level">${RISK_LABELS[impact.level]} al eliminarlo</p><p>${escHtml(impact.reason)}</p></div>
    <dl class="info-facts">${facts.map(([k, v]) => `<div><dt>${escHtml(k)}</dt><dd>${escHtml(fmtText(v))}</dd></div>`).join("")}</dl>
    <h3 class="field-label">Versiones que permanecerían (${impact.left.length})</h3>
    <ul class="info-versions">${shown.map((v) => `<li><span>${escHtml(v.bundle_name)}</span><span>${escHtml(v.motivo || "Permanece")}</span></li>`).join("") || "<li>Ninguna</li>"}${more > 0 ? `<li>y ${more} más</li>` : ""}</ul>
    <p class="info-note">El nivel se calcula con fechas y número de versiones, no con el contenido del bundle. Riesgo bajo no garantiza que sea seguro eliminarlo.</p>`;

  const closeBtn = modal.querySelector("button[data-info-close]");
  function close() {
    modal.hidden = true;
    syncModalLock();
    modal.removeEventListener("click", onClick);
    document.removeEventListener("keydown", onKeyDown);
    opener?.focus?.();
  }
  function onClick(event) {
    if (event.target.closest("[data-info-close]")) close();
  }
  function onKeyDown(event) {
    if (event.key === "Escape") close();
    // "Cerrar" es el único control del modal: el foco no debe salir de él.
    if (event.key === "Tab") {
      event.preventDefault();
      closeBtn.focus();
    }
  }
  modal.hidden = false;
  syncModalLock();
  modal.addEventListener("click", onClick);
  document.addEventListener("keydown", onKeyDown);
  closeBtn.focus();
}

function renderCycleBanner() {
  const app = window.AppState;
  const s = app.settings || {};
  const role =
    app.server.shared_pool && !app.server.cleanup
      ? `<p class="state-sub">Este servidor comparte el pool con PROD. Las marcas realizadas aquí aplican para ambos; la depuración la ejecuta PROD.</p>`
      : "";
  if (app.mode === "pending" && !app.cycle.notice_sent_at) {
    return `<div class="state-block cycle-banner is-pending">
      <p class="state-word">Ciclo ${escHtml(app.cycle.cycle_id || "")}: aviso sin confirmar</p>
      <p class="state-sub">El envío del correo está pendiente de confirmación. Mientras no se confirme, no se elimina ningún bundle; el siguiente día hábil se reenvía con un nuevo plazo. Los bundles pueden protegerse con el botón <strong>Conservar</strong> desde este momento.</p>${role}
    </div>`;
  }
  if (app.mode === "pending") {
    return `<div class="state-block cycle-banner is-pending">
      <p class="state-word">Ciclo ${escHtml(app.cycle.cycle_id || "")} en curso</p>
      <p class="state-sub">Los bundles con estado <strong>Se eliminará</strong> se borrarán automáticamente el <strong>${escHtml(app.deadline)}</strong> a las 09:00. Para evitarlo, se usa el botón <strong>Conservar</strong>. Al terminar la revisión, el botón <strong>Eliminar</strong> los borra en ese momento y cierra el ciclo. Si no se realiza ninguna acción, la depuración automática procede.</p>${role}
    </div>`;
  }
  return `<div class="state-block cycle-banner">
    <p class="state-word">Sin ciclo en curso</p>
    <p class="state-sub">Próximo aviso: <strong>${escHtml(s.proximo_aviso || "—")}</strong>. Estos bundles se incluirían en ese ciclo; pueden protegerse con el botón <strong>Conservar</strong> desde este momento.</p>${role}
  </div>`;
}

/* Versiones que se muestran en verde junto a los candidatos: la última de cada
   proyecto y las que se retienen porque su último respaldo falló. */
function keptVersions() {
  const app = window.AppState;
  const listed = new Set(app.bundles.map((b) => b.id));
  return app.recent.filter((b) => ["ultima_version", "ultimo_respaldo_fallido"].includes(b.razon) && !listed.has(b.id));
}

function bundlesToDelete() {
  const app = window.AppState;
  return [
    ...app.bundles.filter((b) => !b.conservado && !b.pospuesto),
    ...keptVersions().filter((b) => app.latestToDelete.has(b.id)),
  ];
}

/* Proyectos que se quedarían sin ningún respaldo en S3. */
function projectsLeftEmpty() {
  const targets = bundlesToDelete();
  return [...new Set(targets.filter((b) => remainingVersions(b).length === 0).map((b) => b.proyecto))];
}

/* Columna "Estado": qué pasará con la versión. Solo informa. */
function stateLabel(b) {
  const badge = (cls, icon, text, note = "") =>
    `<span class="state-badge ${cls}">${icon ? `<span aria-hidden="true">${icon}</span> ` : ""}${escHtml(text)}</span>${note ? `<span class="latest-note">${escHtml(note)}</span>` : ""}`;
  if (window.AppState.latestToDelete.has(b.id)) return badge("is-delete", "✖", "Se eliminará", "Con «Eliminación inmediata»");
  if (b.razon === "ultima_version") return badge("is-safe", "✔", b.conservado ? "Conservada" : "Protegida", "Versión más reciente");
  if (b.razon) return badge("is-safe", "✔", b.conservado ? "Conservada" : "Protegida", b.motivo);
  if (b.conservado) return badge("is-safe", "✔", "Conservada");
  if (b.pospuesto) return badge("is-later", "", "Siguiente ciclo");
  return badge("is-delete", "✖", "Se eliminará");
}

/* La última versión no se elimina salvo que el usuario la elija para "Eliminación
   inmediata". Si además está conservada, se libera en "Versiones conservadas". */
function keptAction(b) {
  const app = window.AppState;
  if (b.razon !== "ultima_version" || b.conservado) return "—";
  const block = app.purgeBlockReason || (app.mode === "pending" ? "Con un ciclo en curso no se eliminan las versiones más recientes" : "");
  const off = block || app.busy || app.purgeJob.active ? " disabled" : "";
  const chosen = app.latestToDelete.has(b.id);
  const label = chosen ? "Conservar" : "Descartar";
  const tip = chosen
    ? "Deja de estar elegida para «Eliminación inmediata»"
    : block || "La elige para «Eliminación inmediata»; no se borra hasta ejecutarla";
  return `<button class="status-toggle-btn${chosen ? "" : " is-danger"}" type="button" data-latest="${escAttr(b.id)}"${off} title="${escAttr(tip)}" aria-label="${label}: ${escAttr(b.bundle_name)}, versión más reciente">${label}</button>`;
}

function renderPurgeJob() {
  const app = window.AppState;
  const n = bundlesToDelete().length;
  const reason = app.purgeBlockReason;
  const off = reason || app.purgeJob.active || app.busy || !n ? " disabled" : "";
  return `<h3 class="field-label">Eliminación inmediata</h3>
    <div class="backup-head"><p class="state-sub">Depuración bajo demanda de respaldos en S3 con estado <strong>Se eliminará</strong>, ${app.mode === "pending" ? "sin esperar a la fecha límite. Cierra el ciclo en curso" : "sin esperar al próximo ciclo"}. Esta acción es irreversible.</p>
    <button class="btn btn-danger" type="button" id="btn-purge"${off}>Eliminar (${n})</button></div>
    ${reason ? `<p class="guard-note">${escHtml(reason)}</p>` : ""}
    ${app.purgeJob.message ? `<p class="guard-note">${escHtml(app.purgeJob.message)}</p>` : ""}`;
}

/* Dentro de cada proyecto, la más reciente primero (mismo criterio que retention.py). */
function byProjectNewest(a, b) {
  return (
    String(a.proyecto).localeCompare(String(b.proyecto)) ||
    String(b.fecha).localeCompare(String(a.fecha)) ||
    String(b.bundle_name).localeCompare(String(a.bundle_name))
  );
}

function existsInS3(b) {
  return (window.AppState.projects[b.proyecto]?.versiones || []).some((v) => v.id === b.id);
}

/* Reparte las versiones entre las dos partes de la tabla. Cada una tiene un solo
   botón: lo conservado va a "Versiones conservadas" y lo demás a "Acción". La
   última versión siempre se ve a la izquierda, aunque esté conservada. */
function cycleRows() {
  const app = window.AppState;
  const conservedIds = new Set(app.conserved.map((b) => b.id));
  const left = [...app.bundles.filter((b) => !(b.conservado && conservedIds.has(b.id))), ...keptVersions()];
  const leftIds = new Set(left.map((b) => b.id));
  // Un liberado que no aparece a la izquierda (p. ej. uno reciente) sigue en su columna.
  const right = [...app.conserved, ...[...app.released.values()].filter((b) => !leftIds.has(b.id))];
  const current = (b) => !isInactive(b.proyecto); // los demás van en su propio colapsable
  return { left: left.filter(current).sort(byProjectNewest), right: right.filter(current).sort(byProjectNewest) };
}

/* Todas las versiones en S3 de los proyectos no vigentes, también las recientes. */
function inactiveVersions() {
  const app = window.AppState;
  const known = new Map([...app.recent, ...app.bundles].map((b) => [b.id, b]));
  return Object.entries(app.projects)
    .filter(([, info]) => info.existe === false)
    .flatMap(([proyecto, info]) =>
      info.versiones.map((v) => ({ conservado: v.motivo === "Conservado", ...v, proyecto, ...known.get(v.id), listed: known.has(v.id) })),
    )
    .sort(byProjectNewest);
}

function renderInactiveVersions() {
  const items = inactiveVersions();
  const groups = groupByProject(items);
  const leaving = new Set(bundlesToDelete().map((b) => b.id));
  const n = items.filter((b) => leaving.has(b.id)).length;
  const rows = [...groups.entries()]
    .map(([proyecto, versions]) =>
      versions
        .map((b, idx) => {
          const cell = idx === 0 ? `<td class="project-cell" rowspan="${versions.length}">${escHtml(proyecto)}<span class="project-count">${plural(versions.length, "versión", "versiones")}</span></td>` : "";
          // La más reciente ya está protegida: solo se puede descartar o, si está conservada, liberar.
          const action = b.razon === "ultima_version" && !b.conservado ? keptAction(b) : actionBtn(b, b.conservado ? "release" : "conserve");
          const state = b.listed || b.conservado ? stateLabel(b) : `<span class="state-badge">Siguiente ciclo</span>`;
          return `<tr class="${idx === 0 ? "project-start" : ""}">${cell}<td title="${escAttr(b.s3_path || "")}">${escHtml(b.bundle_name)}</td><td class="cell-date">${escHtml(fmtText(b.fecha))}</td><td class="cell-size">${escHtml(fmtSize(b.size_mb))}</td><td class="state-cell">${state}</td><td>${action}</td></tr>`;
        })
        .join(""),
    )
    .join("");
  return inactiveDetails(
    "inactive-cycle",
    groups.size,
    `${plural(items.length, "versión", "versiones")}${n ? ` · ${n} se ${n === 1 ? "eliminará" : "eliminarán"}` : ""}`,
    "Proyectos eliminados de Dataiku, o creados de nuevo con otra clave, que aún tienen respaldos en S3. La depuración automática les aplica la misma regla y conserva su última versión. Para borrarla, se usa <strong>Descartar</strong> y después <strong>Eliminación inmediata</strong>.",
    `<div class="table-wrap"><table class="table" aria-label="Versiones de proyectos no vigentes">
      <thead><tr><th scope="col">Proyecto</th><th scope="col">Versión</th><th scope="col">Fecha del bundle</th><th scope="col" class="cell-size">Tamaño</th><th scope="col">Estado</th><th scope="col">Acción</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`,
  );
}

/* Botón y nota de una versión en la columna "Versiones conservadas". */
function conservedAction(b) {
  const app = window.AppState;
  const exists = existsInS3(b);
  if (!app.released.has(b.id)) return { button: actionBtn(b, "release"), note: exists ? "" : "Ya no existe en S3" };
  if (!exists) return { button: "", note: "Liberada · ya no existe en S3" };
  const other = app.recent.find((x) => x.id === b.id);
  let note = "Liberada";
  if (other) note += ` · ${other.razon === "reciente" ? "aún no cumple la antigüedad mínima" : other.motivo}`;
  else if (app.mode === "pending") note += " · pasa al siguiente ciclo";
  return { button: actionBtn(b, "conserve"), note };
}

function renderConservedCell(versions, rowspan) {
  const entries = versions
    .map((b) => {
      const { button, note } = conservedAction(b);
      const tip = `Fecha del bundle: ${fmtText(b.fecha)}\nFecha de marca: ${fmtText(b.fecha_marca)}\n${b.s3_path || ""}`;
      return `<li data-move="R:${escAttr(b.id)}" title="${escAttr(tip)}"><div class="conserved-info"><span>${escHtml(fmtText(b.bundle_name))}</span><span class="conserved-by">Marcado por ${escHtml(fmtText(b.por))}</span>${note ? `<span class="latest-note">${escHtml(note)}</span>` : ""}</div>${button}</li>`;
    })
    .join("");
  return `<td class="conserved-cell" rowspan="${rowspan}">${entries ? `<ul class="conserved-list">${entries}</ul>` : "—"}</td>`;
}

/* Liberadas en esta sesión que se pueden volver a conservar juntas. */
function releasedToRestore() {
  return [...window.AppState.released.values()].filter(existsInS3);
}

/* Botones en bloque de los encabezados: sobre qué versiones actúa cada uno. */
const BULK = {
  cycle: { action: "conserve", label: "Conservar todos", none: "No hay candidatos por conservar", list: () => window.AppState.bundles.filter((b) => !b.conservado) },
  conserved: { action: "release", label: "Liberar todas", none: "No hay versiones conservadas", list: () => window.AppState.conserved },
  restore: { action: "conserve", label: "Volver a conservar", none: "No hay versiones liberadas", list: releasedToRestore },
};

function bulkBtn(scope) {
  const app = window.AppState;
  const { label, none, list } = BULK[scope];
  const n = list().length;
  const reason = !app.canEdit
    ? app.server.block_reason || "Este servidor es solo de consulta."
    : app.busy
      ? "Se está guardando un cambio"
      : n
        ? ""
        : none;
  return `<button class="status-toggle-btn" type="button" data-bulk="${scope}"${reason ? ` disabled title="${escAttr(reason)}"` : ""}>${label} (${n})</button>`;
}

function cycleTableTitle() {
  const { left, right } = cycleRows();
  return `Versiones por proyecto (${new Set([...left, ...right].map((b) => b.proyecto)).size})`;
}

/* Tabla de los proyectos vigentes: se usa en la página y en el modal. */
function renderCycleTable() {
  const app = window.AppState;
  const items = app.bundles || [];
  const { left, right } = cycleRows();
  const leftGroups = groupByProject(left);
  const rightGroups = groupByProject(right);
  const projects = [...new Set([...leftGroups.keys(), ...rightGroups.keys()])].sort((a, b) => a.localeCompare(b));
  let rows = "";
  if (!items.some((b) => !isInactive(b.proyecto))) {
    rows = `<tr><td colspan="7">${escHtml(
      app.mode === "pending"
        ? "No hay bundles en el ciclo en curso."
        : "No hay bundles que cumplan la regla de retención en este momento.",
    )}</td></tr>`;
  }
  const keptIds = new Set(keptVersions().map((b) => b.id));
  rows += projects
    .map((proyecto) => {
      const versions = leftGroups.get(proyecto) || [];
      const span = Math.max(1, versions.length);
      const projectCell = `<td class="project-cell" data-move="P:${escAttr(proyecto)}" rowspan="${span}">${escHtml(proyecto)}</td>`;
      const conservedCell = renderConservedCell(rightGroups.get(proyecto) || [], span);
      if (!versions.length) return `<tr class="project-start">${projectCell}<td>—</td><td>—</td><td class="cell-size">—</td><td>—</td><td>—</td>${conservedCell}</tr>`;
      return versions
        .map((b, idx) => {
          const isKept = keptIds.has(b.id);
          const green = isKept && !app.latestToDelete.has(b.id);
          const cls = [idx === 0 ? "project-start" : "", green ? "is-kept" : ""].join(" ").trim();
          const action = isKept ? keptAction(b) : actionBtn(b, b.conservado ? "release" : "conserve");
          return `<tr class="${cls}" data-move="L:${escAttr(b.id)}">${idx === 0 ? projectCell : ""}<td title="${escAttr(b.s3_path)}"><div class="version-cell"><span>${escHtml(b.bundle_name)}</span>${green ? "" : infoBtn(b)}</div></td><td class="cell-date">${escHtml(fmtText(b.fecha))}</td><td class="cell-size">${escHtml(fmtSize(b.size_mb))}</td><td class="state-cell">${stateLabel(b)}</td><td>${action}</td>${idx === 0 ? conservedCell : ""}</tr>`;
        })
        .join("");
    })
    .join("");
  return `<div class="table-wrap list-scroll" tabindex="0"><table class="table cycle-table" aria-label="Versiones por proyecto">
      <thead><tr><th scope="col">Proyecto</th><th scope="col">Versión</th><th scope="col">Fecha del bundle</th><th scope="col" class="cell-size">Tamaño</th><th scope="col">Estado</th><th scope="col">Acción<div class="bulk-actions">${bulkBtn("cycle")}</div></th><th scope="col">Versiones conservadas<div class="bulk-actions">${bulkBtn("conserved")}${releasedToRestore().length ? bulkBtn("restore") : ""}</div></th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
}

function renderCiclo() {
  const app = window.AppState;
  const items = app.bundles || [];
  const toDelete = bundlesToDelete().length;
  const candidates = items.filter((b) => !b.conservado).length;
  return `${slipOpen("PROCESO DE DEPURACIÓN DE RESPALDOS")}
    ${renderCycleBanner()}
    ${renderCycleStats()}
    <section class="state-block" id="purge-job" aria-label="Eliminación inmediata" aria-live="polite">${renderPurgeJob()}</section>
    <div class="backup-head"><h3 class="field-label">${cycleTableTitle()}</h3>${expandBtn("cycle")}</div>
    ${renderCycleTable()}
    ${renderInactiveVersions()}
    ${slipClose(`${plural(candidates, "candidato", "candidatos")} · ${toDelete} se ${toDelete === 1 ? "eliminará" : "eliminarán"} · ${plural(app.conserved.length, "conservado", "conservados")} · en verde, lo que no se elimina${app.scanTs ? ` · escaneo de S3: ${app.scanTs}` : ""}`)}`;
}

function kv(label, value) {
  return `<div class="date-box"><span class="field-label">${escHtml(label)}</span><span>${escHtml(fmtText(value))}</span></div>`;
}

const MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];

function monthLabel(key) {
  const [y, m] = String(key).split("-");
  return `${MESES[Number(m) - 1] || m} ${y}`;
}

function renderBackupJob() {
  const app = window.AppState;
  const job = app.backupJob;
  const reason = app.backups.block_reason || "";
  const p = job.progress || {};
  const total = Number(p.total) || 0;
  const done = Number(p.hechos) || 0;
  const progress = !job.active
    ? ""
    : total
      ? `<div class="backup-progress" role="progressbar" aria-valuemin="0" aria-valuemax="${total}" aria-valuenow="${done}" aria-label="Avance del respaldo"><span class="backup-progress-fill" style="width:${Math.min(100, (done / total) * 100).toFixed(1)}%"></span></div>
        <p class="state-sub backup-progress-text">${done} de ${total} proyectos · respaldando ${escHtml(fmtText(p.proyecto))} · errores: ${Number(p.stats?.errores) || 0}</p>`
      : `<p class="state-sub">Respaldo solicitado; iniciando…</p>`;
  return `<h3 class="field-label">Respaldo bajo demanda</h3>
    <div class="backup-head"><p class="state-sub">Exporta a S3 los bundles de todos los proyectos del servidor ${escHtml(serverName())}.</p>
    <button class="btn btn-success" type="button" id="btn-backup"${reason || job.active ? " disabled" : ""}>${
      job.active ? "Respaldo en curso…" : "Ejecutar respaldo"
    }</button></div>
    ${progress}
    ${reason ? `<p class="guard-note">${escHtml(reason)}</p>` : ""}
    ${job.message && !job.active ? `<p class="guard-note">${escHtml(job.message)}</p>` : ""}`;
}

function updateBackupJob() {
  const node = $("#backup-job");
  if (!node) return;
  const next = document.createElement("div");
  next.innerHTML = renderBackupJob();
  const bar = node.querySelector(".backup-progress");
  const nextBar = next.querySelector(".backup-progress");
  if (!bar || !nextBar) {
    node.innerHTML = next.innerHTML;
    return;
  }
  /* Con la barra ya en pantalla solo se actualiza el avance: recrearla reiniciaría la animación. */
  for (const attr of ["aria-valuemax", "aria-valuenow"]) bar.setAttribute(attr, nextBar.getAttribute(attr));
  bar.firstElementChild.style.width = nextBar.firstElementChild.style.width;
  node.querySelector(".backup-progress-text").textContent = next.querySelector(".backup-progress-text").textContent;
}

function renderBackupChartHead() {
  const app = window.AppState;
  const undated = app.backups.deleted_undated;
  const available = Number.isInteger(undated);
  const on = app.backupShowDeleted && available;
  const legend = on
    ? `<span class="backup-key"><span class="backup-swatch"></span>Vigentes</span><span class="backup-key"><span class="backup-swatch is-deleted"></span>Eliminados</span>${
        undated ? `<span>${undated === 1 ? "1 eliminado sin fecha no se muestra" : `${undated} eliminados sin fecha no se muestran`}</span>` : ""
      }`
    : "";
  return `<h3 class="field-label">${on ? "Respaldos por mes: vigentes y eliminados" : "Respaldos vigentes en S3 por mes"}</h3>
      <div class="backup-options"><label class="backup-toggle"${available ? "" : ' title="El registro de eliminados no está disponible"'}><input type="checkbox" id="backup-show-deleted"${on ? " checked" : ""}${available ? "" : " disabled"}>Incluir eliminados</label>${legend}</div>${renderBackupChart(app.backups.months || [], on)}`;
}

/* Cada mes agrupa por fecha de respaldo, también los eliminados. */
function renderBackupChart(months, showDeleted) {
  const gone = (m) => (showDeleted ? m.eliminados : 0);
  const sum = (m) => m.total + gone(m);
  const max = Math.max(0, ...months.map(sum));
  if (!max) return emptyBlock("Sin respaldos", "No hay respaldos en S3 de los últimos 12 meses.");
  const height = (n) => `${((n / max) * 82).toFixed(1)}%`;
  const bars = months
    .map((m) => {
      const text = showDeleted
        ? `${monthLabel(m.mes)}: ${plural(m.total, "vigente", "vigentes")} · ${plural(m.eliminados, "eliminado", "eliminados")}`
        : `${monthLabel(m.mes)}: ${m.total}`;
      const label = sum(m) || "";
      const deletedBar = gone(m) ? `<span class="backup-bar is-deleted" style="height:${height(gone(m))}"></span>` : "";
      return `<li class="backup-col" tabindex="0" data-tip="${escAttr(text)}" aria-label="${escAttr(text)}">
        <span class="backup-plot"><span class="backup-value">${label}</span>${deletedBar}<span class="backup-bar" style="height:${height(m.total)}"></span></span>
        <span class="backup-month">${escHtml(monthLabel(m.mes).slice(0, 3))}<br>${escHtml(m.mes.slice(2, 4))}</span></li>`;
    })
    .join("");
  return `<ul class="backup-chart" aria-label="${showDeleted ? "Respaldos por mes: vigentes y eliminados" : "Respaldos vigentes en S3 por mes"}">${bars}</ul>
    <details class="backup-data"><summary>Ver datos en tabla</summary><div class="table-wrap"><table class="table">
      <thead><tr><th scope="col">Mes</th>${showDeleted ? '<th scope="col">Vigentes</th><th scope="col">Eliminados</th><th scope="col">Total</th>' : '<th scope="col">Respaldos</th>'}</tr></thead>
      <tbody>${months.map((m) => `<tr><td>${escHtml(monthLabel(m.mes))}</td><td>${m.total}</td>${showDeleted ? `<td>${m.eliminados}</td><td>${sum(m)}</td>` : ""}</tr>`).join("")}</tbody>
    </table></div></details>`;
}

function renderBackupProjects(projects) {
  const items = [...projects];
  if (window.AppState.backupSort === "age") {
    const age = (p) => p.dias ?? Number.MAX_SAFE_INTEGER;
    items.sort((a, b) => age(b) - age(a) || a.proyecto.localeCompare(b.proyecto));
  }
  const ago = (d) => (d === null || d === undefined ? "—" : d === 0 ? "Hoy" : d === 1 ? "1 día" : `${d} días`);
  const state = (cls, icon, text, note = "") =>
    `<span class="state-badge ${cls}"><span aria-hidden="true">${icon}</span> ${text}</span>${note ? `<span class="latest-note">${escHtml(note)}</span>` : ""}`;
  const rows = items
    .map(
      (p) =>
        `<tr><td class="project-cell">${escHtml(p.proyecto)}</td><td class="cell-date">${escHtml(fmtText(p.fecha))}</td><td class="cell-size">${ago(p.dias)}</td><td class="cell-size">${p.versiones}</td><td class="cell-id" title="${escAttr(p.s3_path || "")}">${escHtml(fmtText(p.bundle_name))}</td><td class="state-cell">${
          p.vigente === false
            ? state("", "", "Proyecto no vigente")
            : p.error
            ? state("is-delete", "✖", "Error en el último intento", p.error)
            : p.aviso
              ? state("is-warn", "⚠", "Respaldado como exportación de proyecto", `No se pudo generar el bundle: ${p.aviso}`)
              : state("is-safe", "✔", "Respaldado")
        }</td></tr>`,
    )
    .join("");
  return `<div class="table-wrap backup-scroll" tabindex="0"><table class="table" aria-label="Último respaldo por proyecto">
    <thead><tr><th scope="col">Proyecto</th><th scope="col">Último respaldo</th><th scope="col" class="cell-size">Antigüedad</th><th scope="col" class="cell-size">Versiones en S3</th><th scope="col">Bundle</th><th scope="col">Estado</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="6">No hay respaldos en S3.</td></tr>`}</tbody></table></div>`;
}

/* Los proyectos no vigentes van en su propio colapsable. */
function currentBackups() {
  return (window.AppState.backups.projects || []).filter((p) => p.vigente !== false);
}

function backupSortLabel() {
  return window.AppState.backupSort === "age" ? "Ordenar por proyecto" : "Ordenar por antigüedad";
}

function backupTableTitle() {
  return `Último respaldo por proyecto (${currentBackups().length})`;
}

const EXPAND_ICON = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M14 4h6v6M20 4l-7 7M10 20H4v-6M4 20l7-7"/></svg>`;

/* Tablas que se pueden ampliar; todas comparten el mismo modal. */
const TABLE_MODALS = {
  backups: { title: backupTableTitle, body: () => renderBackupProjects(currentBackups()) },
  cycle: { title: cycleTableTitle, body: renderCycleTable },
};

function expandBtn(kind) {
  return `<button class="btn btn-secondary btn-icon" type="button" data-expand="${kind}" aria-haspopup="dialog" title="Ampliar tabla" aria-label="Ampliar tabla">${EXPAND_ICON}</button>`;
}

/* Dónde está la tabla que se ve: el modal, si está abierto, o la página. */
function activeTableRoot() {
  return $("#table-modal:not([hidden])") || $("#main-content-container");
}

/* La página no se desplaza mientras quede algún modal abierto. */
function syncModalLock() {
  document.body.classList.toggle("confirm-open", Boolean($(".confirm:not([hidden])")));
}

/* Contenido del modal. Los botones del encabezado no se redibujan, para no perder el foco. */
function renderTableModal() {
  const modal = $("#table-modal");
  if (!modal || modal.hidden) return;
  const { title, body } = TABLE_MODALS[modal.dataset.kind];
  const old = $(".table-wrap", modal);
  const [top, left] = old ? [old.scrollTop, old.scrollLeft] : [0, 0];
  $("#table-modal-title").textContent = title();
  const sort = $("[data-backup-sort]", modal);
  sort.hidden = modal.dataset.kind !== "backups";
  sort.textContent = backupSortLabel();
  $("#table-modal-body").innerHTML = body();
  const wrap = $(".table-wrap", modal);
  [wrap.scrollTop, wrap.scrollLeft] = [top, left];
}

function openTableModal(kind) {
  const modal = $("#table-modal");
  if (!modal || !modal.hidden) return;
  const closeBtn = $("button[data-table-close]", modal);
  // El aviso de error se muestra dentro del modal: en la página quedaría tapado.
  const alertBox = $("#app-alert");
  const alertHome = document.createComment("app-alert");
  alertBox?.replaceWith(alertHome);
  if (alertBox) $("#table-modal-body").before(alertBox);
  function close() {
    modal.hidden = true;
    $("#table-modal-body").innerHTML = "";
    if (alertBox) alertHome.replaceWith(alertBox);
    syncModalLock();
    modal.removeEventListener("click", onClick);
    document.removeEventListener("keydown", onKeyDown);
    // La página pudo redibujarse: se busca el botón actual.
    $(`[data-expand="${kind}"]`)?.focus({ preventScroll: true });
  }
  function onClick(event) {
    if (event.target.closest("[data-table-close]")) close();
  }
  function onKeyDown(event) {
    // Con el detalle o una confirmación encima, el teclado es de ese modal.
    if (event.defaultPrevented || $(".confirm:not([hidden]):not(#table-modal)")) return;
    if (event.key === "Escape") close();
    if (event.key === "Tab") {
      // El foco circula entre los controles del modal.
      const stops = $$("button, .table-wrap", modal).filter((n) => !n.disabled && n.offsetParent);
      const at = stops.indexOf(document.activeElement);
      const next = at < 0 ? 0 : (at + (event.shiftKey ? -1 : 1) + stops.length) % stops.length;
      event.preventDefault();
      stops[next].focus();
    }
  }
  modal.dataset.kind = kind;
  modal.hidden = false;
  syncModalLock();
  renderTableModal();
  modal.addEventListener("click", onClick);
  document.addEventListener("keydown", onKeyDown);
  closeBtn.focus();
}

function runDetail(r) {
  if (r.fallo) return `✖ ${r.fallo}`;
  const errors = (r.errores || []).map((e) => `${e.proyecto || e.archivo}: ${e.error}`);
  const alt = Number(r.stats?.alternos) || 0;
  const note = alt ? ` · ⚠ ${alt} como exportación de proyecto` : "";
  return (errors.length ? `✖ ${errors.join(" · ")}` : "✔ Sin errores") + note;
}

function renderBackupRuns(runs) {
  const rows = runs
    .map((r) => {
      const st = r.stats || {};
      const origin = r.origen === "webapp" ? `Manual · ${fmtText(r.usuario)}` : r.origen === "manual" ? "Manual · DSS" : "Programado";
      return `<tr><td class="cell-date">${escHtml(fmtText(r.inicio))}</td><td class="cell-date">${escHtml(fmtText(r.fin))}</td><td>${escHtml(fmtText(r.servidor))}</td><td>${escHtml(origin)}</td><td class="cell-size">${st.subidos ?? 0}</td><td class="cell-size">${st.sin_cambios ?? st.omitidos_existentes ?? 0}</td><td class="${r.fallo || (r.errores || []).length ? "is-failed" : ""}">${escHtml(runDetail(r))}</td></tr>`;
    })
    .join("");
  return `<div class="table-wrap backup-scroll"><table class="table" aria-label="Historial de ejecuciones">
    <thead><tr><th scope="col">Inicio</th><th scope="col">Fin</th><th scope="col">Servidor</th><th scope="col">Origen</th><th scope="col" class="cell-size">Subidos</th><th scope="col" class="cell-size">Sin cambios / existentes</th><th scope="col">Resultado</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="7">El historial se genera a partir de la primera ejecución de esta versión.</td></tr>`}</tbody></table></div>`;
}

function renderRespaldos() {
  const app = window.AppState;
  const b = app.backups || {};
  const inactive = (b.projects || []).filter((p) => p.vigente === false);
  return `${slipOpen("GESTIÓN DE CREACIÓN DE RESPALDOS")}
    <section class="state-block" id="backup-job" aria-live="polite">${renderBackupJob()}</section>
    <section class="state-block">${renderBackupChartHead()}</section>
    <section class="state-block"><div class="backup-head"><h3 class="field-label">${backupTableTitle()}</h3>
      <div class="backup-tools"><button class="btn btn-secondary" type="button" data-backup-sort>${backupSortLabel()}</button>
      ${expandBtn("backups")}</div></div>${renderBackupProjects(currentBackups())}</section>
    ${inactiveDetails(
      "inactive-backups",
      inactive.length,
      plural(inactive.reduce((n, p) => n + p.versiones, 0), "versión en S3", "versiones en S3"),
      "Proyectos eliminados de Dataiku, o creados de nuevo con otra clave, que aún tienen respaldos en S3. Ya no se generan respaldos nuevos de ellos. Sus bundles se administran en la sección de depuración.",
      renderBackupProjects(inactive),
    )}
    <section class="state-block"><h3 class="field-label">Historial de ejecuciones (últimas 30)</h3>${renderBackupRuns(b.runs || [])}</section>
    </article>`;
}

function renderLastPurge() {
  const lr = (window.AppState.cycle || {}).last_result || {};
  return lr.ciclo
    ? `<div class="amount-foot">${kv("Ciclo", lr.ciclo)}${kv("Fecha", lr.fecha)}${kv("Ejecutada por", lr.usuario || "Automática")}${kv("Eliminados", lr.eliminados ?? 0)}${kv(
        "Conservados",
        lr.conservados ?? 0,
      )}${kv("Pospuestos", lr.pospuestos ?? 0)}${kv("Errores", lr.errores ?? 0)}</div>`
    : emptyBlock("Sin depuraciones registradas", "No se ha completado ningún ciclo.");
}

function renderCycleConfig() {
  const s = window.AppState.settings || {};
  if (!s.retencion_dias) return emptyBlock("Sin datos", "La configuración no está disponible.");
  return `<div class="amount-foot">${kv("Retención", plural(s.retencion_dias, "día", "días"))}${kv("Ciclo", cycleDescription(s))}${kv(
    "Ventana",
    plural(s.ventana_dias_habiles, "día hábil", "días hábiles"),
  )}${kv("Próximo aviso", s.proximo_aviso)}</div>`;
}

function renderSummary() {
  const app = window.AppState;
  for (const note of $$(".size-note")) note.hidden = !app.sizesApprox;
  const lastPurge = $("#last-purge");
  if (lastPurge) lastPurge.innerHTML = renderLastPurge();
  const config = $("#cycle-config");
  if (config) config.innerHTML = renderCycleConfig();
  const guard = $("#authorize-guard");
  if (guard) {
    const reason = app.server.block_reason;
    guard.hidden = !reason;
    guard.textContent = reason || "";
  }
  const lastBtn = $("#btn-last-report");
  if (lastBtn) lastBtn.disabled = app.busy || !(app.cycle?.last_result || {}).reporte;
}

function formatRemaining(value) {
  const dias = Number(value);
  if (!Number.isFinite(dias)) return "—";
  if (dias <= 0) return "Hoy";
  return dias === 1 ? "1 día" : `${dias} días`;
}

function renderRecentSection() {
  const app = window.AppState;
  const countEl = $("#recent-count");
  const contentEl = $("#recent-content");
  const contextEl = $("#recent-context");
  const sortBtn = $("#recent-sort-btn");
  if (contextEl) {
    contextEl.textContent = `Servidor: ${serverName()}${app.scanTs ? ` · Escaneo S3: ${app.scanTs}` : ""}`;
  }
  if (sortBtn) {
    sortBtn.textContent = app.recentSort === "proximity" ? "Ordenar por proyecto" : "Ordenar por proximidad";
  }
  const items = app.recent.filter((b) => b.razon === "reciente" && !isInactive(b.proyecto));
  if (countEl) countEl.textContent = app.isLoading ? "Cargando…" : `${items.length} bundles`;
  if (!contentEl) return;
  if (app.isLoading) {
    contentEl.innerHTML = `<div class="skeleton is-tall"></div><div class="skeleton"></div>`;
    return;
  }
  if (items.length === 0) {
    contentEl.innerHTML = emptyBlock("Sin recientes", "Ningún bundle está esperando cumplir la antigüedad mínima.");
    return;
  }
  const big = Number.MAX_SAFE_INTEGER;
  const days = (b) => (Number.isFinite(Number(b.dias_para_limpieza)) && b.dias_para_limpieza !== undefined ? Number(b.dias_para_limpieza) : big);
  const byProject = (a, b) => String(a.proyecto).localeCompare(String(b.proyecto));
  const newestFirst = (a, b) => String(b.fecha).localeCompare(String(a.fecha)) || String(b.bundle_name).localeCompare(String(a.bundle_name));
  // Por proximidad, los proyectos se ordenan según su versión más cercana a la regla.
  items.sort(
    app.recentSort === "proximity"
      ? (a, b) => days(a) - days(b) || byProject(a, b) || newestFirst(b, a)
      : (a, b) => byProject(a, b) || newestFirst(a, b),
  );
  const groups = groupByProject(items);
  if (countEl) countEl.textContent = `${items.length} bundles · ${groups.size} ${groups.size === 1 ? "proyecto" : "proyectos"}`;
  const rows = [...groups.entries()]
    .map(([proyecto, versions]) =>
      versions
        .map((b, idx) => {
          const cell =
            idx === 0
              ? `<td class="project-cell" rowspan="${versions.length}">${escHtml(proyecto)}<span class="project-count">${versions.length} ${versions.length === 1 ? "versión" : "versiones"}</span></td>`
              : "";
          return `<tr class="${idx === 0 ? "project-start" : ""}">${cell}<td class="cell-id" title="${escAttr(b.s3_path)}">${escHtml(b.bundle_name)}</td><td class="cell-date">${escHtml(fmtText(b.fecha))}</td><td class="cell-size">${escHtml(fmtSize(b.size_mb))}</td><td>${escHtml(
            b.dias_para_limpieza !== undefined ? formatRemaining(b.dias_para_limpieza) : "—",
          )}</td></tr>`;
        })
        .join(""),
    )
    .join("");
  contentEl.innerHTML = `<div class="table-wrap"><table class="table" aria-label="Bundles recientes">
    <thead><tr><th scope="col">Proyecto</th><th scope="col">Versión</th><th scope="col">Fecha del bundle</th><th scope="col" class="cell-size">Tamaño</th><th scope="col">Días para entrar al ciclo</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

/* =====================================================================
   ACTIONS
   ===================================================================== */
function setBusy(busy) {
  window.AppState.busy = busy;
  for (const id of ["btn-global", "btn-last-report"]) {
    const btn = document.getElementById(id);
    if (btn) btn.disabled = busy;
  }
}

/* Los cambios en bloque se confirman; los de una sola versión son reversibles y no. */
function bulkConfirm(scope, n) {
  if (scope === "cycle") {
    return {
      title: "Conservar todos",
      message: `${n === 1 ? "Se conservará 1 versión y no se eliminará" : `Se conservarán ${n} versiones y no se eliminarán`} hasta que alguien ${n === 1 ? "la" : "las"} libere.`,
      confirmLabel: "Conservar",
    };
  }
  return {
    title: "Liberar todas",
    message: `${n === 1 ? "1 versión dejará de estar protegida y podrá eliminarse" : `${n} versiones dejarán de estar protegidas y podrán eliminarse`} en un ciclo posterior o con «Eliminación inmediata».\n\nIncluye las que conservaron otros usuarios.`,
    confirmLabel: "Liberar",
  };
}

async function changeBulk(scope) {
  const app = window.AppState;
  const { action, list } = BULK[scope];
  const ids = list().map((b) => b.id);
  if (app.busy || !app.canEdit || !ids.length) return;
  // "Volver a conservar" solo deshace una liberación: no se confirma.
  if (scope !== "restore" && !(await window.confirmAction(bulkConfirm(scope, ids.length)))) return;
  await changeConserved(action, ids, scope);
}

/* ---- Transición entre "Acción" y "Versiones conservadas" ----------------
   La tabla se dibuja de nuevo con cada cambio: se comparan las posiciones de
   antes y después para que las versiones se deslicen en lugar de saltar.
   data-move: "L:" fila de la izquierda, "R:" versión conservada, "P:" proyecto. */
const MOVE_MS = 320;
const FLASH_MS = 1200;

/* Celdas propias de la fila, sin las que comparte todo el proyecto. */
function ownCells(row) {
  return [...row.cells].filter((c) => !c.matches(".project-cell, .conserved-cell"));
}

function movePositions() {
  const nodes = new Map();
  for (const node of $$(".cycle-table [data-move]", activeTableRoot())) {
    const box = (node.tagName === "TR" ? ownCells(node)[0] : node).getBoundingClientRect();
    nodes.set(node.dataset.move, { node, left: box.left, top: box.top, bottom: box.bottom });
  }
  return nodes;
}

function animateMoves(before, ids, action) {
  const wrap = $(".cycle-table", activeTableRoot())?.closest(".table-wrap");
  if (!wrap || !wrap.animate) return;
  const after = movePositions(); // todas las lecturas antes de animar
  const view = wrap.getBoundingClientRect();
  const visible = (p) => p.bottom > Math.max(0, view.top) && p.top < Math.min(innerHeight, view.bottom);
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const slide = (node, dx, dy) =>
    node.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], { duration: MOVE_MS, easing: "cubic-bezier(0.16, 1, 0.3, 1)" });
  const cellsOf = (node) => (node.tagName === "TR" ? ownCells(node) : [node]);

  if (!still && ids.length === 1) {
    const shift = (key) => (before.has(key) && after.has(key) ? before.get(key).top - after.get(key).top : 0);
    for (const [key, now] of after) {
      const old = before.get(key);
      if (!old || !(visible(now) || visible(old))) continue;
      const side = key.slice(0, 2);
      const dy = old.top - now.top;
      if (side === "P:") {
        // Sin versiones a la izquierda la fila no tiene "L:": se mueve completa.
        const row = now.node.parentElement;
        if (dy) for (const cell of row.querySelectorAll(row.dataset.move ? ".project-cell, .conserved-cell" : "td")) slide(cell, 0, dy);
      } else if (side === "L:") {
        if (dy) for (const cell of ownCells(now.node)) slide(cell, 0, dy);
      } else {
        // Su celda ya se desliza con el proyecto: solo falta la diferencia.
        const own = dy - shift(now.node.closest("tr").querySelector(".project-cell").dataset.move);
        if (own) slide(now.node, 0, own);
      }
    }
    // La versión que cambió de columna parte de donde estaba.
    const [from, to] = action === "conserve" ? ["L:", "R:"] : ["R:", "L:"];
    const origin = before.get(from + ids[0]);
    const target = after.get(to + ids[0]);
    if (origin && target && !before.has(to + ids[0])) {
      const [first, ...rest] = cellsOf(target.node);
      slide(first.querySelector(".version-cell") || first, origin.left - target.left, origin.top - target.top);
      for (const cell of rest) cell.animate([{ opacity: 0 }, { opacity: 1 }], { duration: MOVE_MS });
    }
  }

  const color = `color-mix(in srgb, var(${action === "conserve" ? "--ok" : "--ink"}) 32%, transparent)`;
  for (const id of ids) {
    const target = action === "conserve" ? after.get(`R:${id}`) : after.get(`L:${id}`) || after.get(`R:${id}`);
    if (!target || !visible(target)) continue;
    for (const cell of cellsOf(target.node)) cell.animate([{ backgroundColor: color, offset: 0 }], { duration: FLASH_MS, easing: "ease-out" });
  }
}

/* Deshabilita los botones sin redibujar la tabla e indica cuál se está guardando. */
function showSaving(selector) {
  for (const btn of $$(".status-toggle-btn, #btn-purge")) btn.disabled = true;
  const pressed = $(selector, activeTableRoot());
  if (!pressed) return;
  pressed.style.minWidth = `${pressed.offsetWidth}px`;
  pressed.textContent = "Guardando…";
}

/* Al redibujar se pierde el foco: vuelve al botón de la versión que cambió. */
function restoreFocus(ids, scope) {
  if (document.activeElement && document.activeElement !== document.body) return;
  const id = CSS.escape(ids[0]);
  const options = scope ? [`[data-bulk="${scope}"]`, "[data-bulk]"] : [`[data-action][data-id="${id}"]`, `[data-latest="${id}"]`];
  for (const sel of options) {
    const btn = $$(sel, activeTableRoot()).find((b) => !b.disabled);
    if (btn) {
      btn.focus({ preventScroll: true });
      return;
    }
  }
}

/* `scope`: el botón en bloque que originó el cambio, si fue uno. */
async function changeConserved(action, ids, scope = "") {
  const app = window.AppState;
  if (app.busy || !ids.length) return;
  if (!app.canEdit) {
    showError(app.server.block_reason || "Este servidor es solo de consulta.");
    return;
  }
  hideError();
  let saved = false;
  try {
    setBusy(true);
    showSaving(scope ? `[data-bulk="${scope}"]` : `[data-action][data-id="${CSS.escape(ids[0])}"]`);
    await postJson(action === "release" ? API.release : API.conserve, { ids });
    saved = true;
    app.changes += 1;
    const set = new Set(ids);
    if (action === "release") {
      for (const b of app.conserved) if (set.has(b.id)) app.released.set(b.id, b);
    }
    for (const b of app.recent) if (set.has(b.id)) b.conservado = action === "conserve";
    // Una versión conservada no puede seguir elegida para "Eliminación inmediata".
    if (action === "conserve") for (const id of ids) app.latestToDelete.delete(id);
    for (const b of app.bundles) {
      if (!set.has(b.id)) continue;
      b.conservado = action === "conserve";
      b.pospuesto = action === "release" && app.mode === "pending";
    }
    if (action === "release") app.conserved = app.conserved.filter((b) => !set.has(b.id));
    app.conservedCount = Math.max(0, app.conservedCount + (action === "conserve" ? ids.length : -ids.length));
    try {
      const listed = new Set(app.bundles.map((b) => b.id));
      const known = new Set(app.recent.filter((b) => b.razon !== "conservado").map((b) => b.id));
      if (action === "release" && ids.some((id) => !listed.has(id) && !known.has(id))) {
        await app.reclassify();
      } else if (action === "release") {
        app.conservedCount = (await getJson(API.status)).conserved_count || 0;
      }
      if (action === "conserve") await app.loadConserved();
    } catch (error) {
      showError(`El cambio se guardó, pero no fue posible actualizar la lista: ${error.message || error}`, true);
    }
  } catch (error) {
    showError(`No fue posible guardar el cambio: ${error.message || error}`);
  } finally {
    setBusy(false);
    const before = movePositions();
    renderAll();
    if (saved) animateMoves(before, ids, action);
    restoreFocus(ids, scope);
  }
}

const BACKUP_POLL_MS = 5000;
const BACKUP_START_WAIT_MS = 120000;
let backupPolling = false;

async function resumeBackupJob() {
  try {
    const st = await getJson(API.backupStatus);
    if (st.running) followBackup((st.last_run || {}).id || "", st.progress);
  } catch (error) {
    console.warn("Estado del respaldo no disponible", error);
  }
}

/* Consulta el avance hasta que aparezca una corrida distinta a `previousRun`. */
async function followBackup(previousRun, progress = {}) {
  if (backupPolling) return;
  backupPolling = true;
  const app = window.AppState;
  app.backupJob = { active: true, progress, message: "" };
  updateBackupJob();
  const startedAt = Date.now();
  let seenRunning = Boolean(progress.id);
  let failures = 0;
  let idle = 0;
  let message = "";
  while (true) {
    await new Promise((resolve) => setTimeout(resolve, BACKUP_POLL_MS));
    try {
      const st = await getJson(API.backupStatus);
      failures = 0;
      const last = st.last_run || {};
      if (st.running) {
        seenRunning = true;
        idle = 0;
        app.backupJob.progress = st.progress || {};
        updateBackupJob();
        continue;
      }
      if (last.id && last.id !== previousRun) {
        const n = Number(last.stats?.errores) || 0;
        const result = last.fallo ? `no se completó: ${last.fallo}` : n ? `terminó con ${n} ${n === 1 ? "error" : "errores"}` : "terminó sin errores";
        message = `El respaldo ${result}. Proyectos subidos: ${last.stats?.subidos ?? 0}.`;
        break;
      }
      idle += 1;
      if (seenRunning && idle >= 3) {
        message = "La ejecución terminó sin registrar un resultado; es posible que se haya interrumpido. Se recomienda consultar el log del scenario en DSS.";
        break;
      }
      if (!seenRunning && Date.now() - startedAt > BACKUP_START_WAIT_MS) {
        message = "El scenario no inició. Se recomienda verificar en DSS que exista y esté disponible.";
        break;
      }
    } catch (error) {
      failures += 1;
      if (failures >= 5) {
        message = "Se perdió la conexión al consultar el avance. Es posible que el respaldo continúe en curso; se requiere actualizar la página.";
        break;
      }
    }
  }
  app.backupJob = { active: false, progress: {}, message };
  backupPolling = false;
  try {
    await app.refreshQuietly({ refresh: true });
  } catch (error) {
    showError(`No fue posible actualizar los respaldos: ${error.message || error}`);
    if (app.section === "RESPALDOS" && !app.isLoading) renderMain();
  }
}

/* Detecta respaldos que no se lanzaron desde esta página (calendario u otro usuario). */
const BACKUP_WATCH_MS = 60000;
let backupWatching = false;

async function watchBackups() {
  const app = window.AppState;
  const idle = () => !document.hidden && !app.isLoading && !app.busy && !app.backupJob.active && !app.purgeJob.active;
  if (backupWatching || !idle()) return;
  backupWatching = true;
  try {
    const st = await getJson(API.backupStatus);
    const last = (st.last_run || {}).id || "";
    if (!idle()) return;
    if (st.running) followBackup(last, st.progress);
    else if (st.revision && st.revision !== app.seenRevision) await app.refreshQuietly();
  } catch (error) {
    console.warn("No se pudo comprobar si hay cambios", error);
  } finally {
    backupWatching = false;
  }
}

async function startBackup() {
  const app = window.AppState;
  if (app.backupJob.active || app.backups.block_reason) return;
  const ok = await window.confirmAction({
    title: "Ejecutar respaldo",
    message: `Se exportarán a S3 los bundles de todos los proyectos del servidor ${serverName()}. El proceso puede tardar varios minutos; no es necesario mantener esta página abierta.`,
    confirmLabel: "Respaldar",
  });
  if (!ok || app.backupJob.active) return;
  hideError();
  app.backupJob = { active: true, progress: {}, message: "" };
  updateBackupJob();
  try {
    const res = await postJson(API.backupRun, { confirm: true });
    followBackup(res.previous_run || "");
  } catch (error) {
    app.backupJob = { active: false, progress: {}, message: "" };
    updateBackupJob();
    showError(`No fue posible iniciar el respaldo: ${error.message || error}`);
    resumeBackupJob();
  }
}

/* Espera el resultado de la solicitud lanzada con "Eliminación inmediata". */
async function followPurge(requestId) {
  const startedAt = Date.now();
  let seenRunning = false;
  let failures = 0;
  let idle = 0;
  while (true) {
    await new Promise((resolve) => setTimeout(resolve, BACKUP_POLL_MS));
    try {
      const st = await getJson(API.purgeStatus);
      failures = 0;
      const r = st.last_result || {};
      if (r.solicitud === requestId) {
        const parts = [plural(r.eliminados, "bundle", "bundles")];
        if (r.conservados) parts.push(`${r.conservados} conservados`);
        if (r.omitidos) parts.push(`${r.omitidos} omitidos por no cumplir la regla`);
        if (r.errores) parts.push(`${r.errores} con error`);
        return `Eliminación terminada: ${parts.join(" · ")}. El detalle está disponible en «Reporte de la última depuración».`;
      }
      if (st.running) {
        seenRunning = true;
        idle = 0;
        continue;
      }
      idle += 1;
      if (seenRunning && idle >= 3) return "La ejecución terminó sin registrar un resultado. Se recomienda consultar el log del scenario en DSS.";
      if (!seenRunning && Date.now() - startedAt > BACKUP_START_WAIT_MS) {
        return "No se obtuvo resultado del scenario. Se recomienda verificar en DSS que exista y consultar su log.";
      }
    } catch (error) {
      failures += 1;
      if (failures >= 5) return "Se perdió la conexión al consultar el resultado. Se requiere actualizar la página.";
    }
  }
}

/* Una idea por párrafo; las advertencias solo aparecen cuando aplican. */
function purgeMessage(total, latest, empty, pending) {
  const names = empty.slice(0, 5).join(", ") + (empty.length > 5 ? ` y ${empty.length - 5} más` : "");
  return [
    total === 1 ? "Se eliminará 1 bundle almacenado en S3." : `Se eliminarán ${total} bundles almacenados en S3.`,
    pending
      ? "Esta acción es irreversible y cierra el ciclo en curso, sin esperar a la fecha límite."
      : "Esta acción es irreversible y se realiza sin aviso previo a los usuarios.",
    latest ? `Incluye la última versión de ${plural(latest, "proyecto", "proyectos")}.` : "",
    empty.length ? `${empty.length === 1 ? "Quedará" : "Quedarán"} sin respaldo en S3: ${names}.` : "",
  ].filter(Boolean).join("\n\n");
}

async function startPurge() {
  const app = window.AppState;
  const targets = bundlesToDelete();
  if (app.busy || app.purgeJob.active || app.purgeBlockReason || !targets.length) return;
  const isLatest = (b) => app.latestToDelete.has(b.id);
  const latest = targets.filter(isLatest).length;
  const ok = await window.confirmAction({
    title: "Eliminación inmediata",
    message: purgeMessage(targets.length, latest, projectsLeftEmpty(), app.mode === "pending"),
    confirmLabel: "Eliminar",
  });
  if (!ok || app.purgeJob.active) return;
  await runPurge(targets.length, {
    ids: targets.filter((b) => !isLatest(b)).map((b) => b.id),
    ultimas: targets.filter(isLatest).map((b) => b.id),
  });
}

async function runPurge(count, body) {
  const app = window.AppState;
  hideError();
  app.purgeJob = { active: true, message: "" };
  renderPreloader(
    `Eliminando ${plural(count, "bundle", "bundles")} de S3… Puede tardar varios minutos. El proceso continúa aunque se cierre esta página.`,
  );
  renderAll();
  let message = "";
  try {
    const res = await postJson(API.purgeRun, { confirm: true, ...body });
    message = await followPurge(res.solicitud);
  } catch (error) {
    app.purgeJob = { active: false, message: "" };
    renderPreloader();
    renderAll();
    showError(`No fue posible iniciar la eliminación: ${error.message || error}`, true);
    return;
  }
  app.purgeJob = { active: false, message };
  await app.loadAll({ refresh: true });
}

function selectedFormat() {
  return $("#global-format")?.value === "xlsx" ? "xlsx" : "csv";
}

/* Según el archivo recibido: si el Excel falla, el servidor entrega CSV. */
function formatLabel(filename) {
  return /\.xlsx$/i.test(filename) ? "Excel" : "CSV";
}

/* Descarga el archivo y devuelve su nombre. */
async function downloadFrom(path, fallbackName) {
  const response = await fetchWithTimeout(apiUrl(path), {}, 180000);
  if (!response.ok) {
    let msg = `HTTP ${response.status}`;
    try {
      const err = await response.json();
      if (err && err.message) msg = err.message;
    } catch (_) {}
    throw new Error(msg);
  }
  const blob = await response.blob();
  const disposition = response.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^";]+)"?/);
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = match ? match[1] : fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
  return a.download;
}

window.triggerGlobalReport = async function () {
  if (window.AppState.busy) return;
  hideError();
  $("#action-result").textContent = "";
  const format = selectedFormat();
  try {
    setBusy(true);
    const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, "");
    const filename = await downloadFrom(`${API.globalReport}?format=${format}`, `Consulta_Global_S3_${stamp}.${format}`);
    $("#action-result").textContent = `Se generó la consulta global (${formatLabel(filename)}).`;
  } catch (error) {
    showError(`No fue posible generar la consulta global. ${error.message || ""}`);
  } finally {
    setBusy(false);
    renderSummary();
  }
};

window.triggerLastReport = async function () {
  if (window.AppState.busy) return;
  hideError();
  $("#action-result").textContent = "";
  const format = selectedFormat();
  try {
    setBusy(true);
    const filename = await downloadFrom(`${API.lastReport}?format=${format}`, `Reporte_Limpieza.${format}`);
    $("#action-result").textContent = `Se descargó el reporte de la última depuración (${formatLabel(filename)}).`;
  } catch (error) {
    showError(`No fue posible descargar el reporte. ${error.message || ""}`);
  } finally {
    setBusy(false);
    renderSummary();
  }
};

/* =====================================================================
   VIEW SWITCH / BOOT
   ===================================================================== */
function syncHash() {
  const hash = `#/${window.AppState.section.toLowerCase()}`;
  if (location.hash !== hash) history.replaceState(null, "", hash);
}

function applyHash() {
  const h = (location.hash || "").toLowerCase();
  if (h.includes("respaldos")) window.AppState.section = "RESPALDOS";
  else window.AppState.section = "CICLO";
}

document.addEventListener("click", (e) => {
  const tab = e.target?.closest?.("[data-section]");
  if (tab) {
    window.AppState.switchSection(tab.dataset.section);
    return;
  }
  if (e.target?.closest?.("#btn-backup")) {
    startBackup();
    return;
  }
  if (e.target?.closest?.("#btn-purge")) {
    startPurge();
    return;
  }
  const expand = e.target?.closest?.("[data-expand]");
  if (expand) {
    openTableModal(expand.dataset.expand);
    return;
  }
  const sort = e.target?.closest?.("[data-backup-sort]");
  if (sort) {
    const app = window.AppState;
    app.backupSort = app.backupSort === "age" ? "project" : "age";
    renderMain();
    // El botón del modal no se redibuja; el de la página sí.
    if (!sort.isConnected) $("#main-content-container [data-backup-sort]")?.focus({ preventScroll: true });
    return;
  }
  const latest = e.target?.closest?.("[data-latest]");
  if (latest && !latest.disabled) {
    const chosen = window.AppState.latestToDelete;
    const id = latest.dataset.latest;
    if (!chosen.delete(id)) chosen.add(id);
    renderMain();
    renderSummary();
    $(`[data-latest="${CSS.escape(id)}"]`, activeTableRoot())?.focus({ preventScroll: true });
    return;
  }
  const info = e.target?.closest?.("[data-info]");
  if (info) {
    openBundleInfo(info.dataset.info, info);
    return;
  }
  const bulk = e.target?.closest?.("[data-bulk]");
  if (bulk && !bulk.disabled) {
    changeBulk(bulk.dataset.bulk);
    return;
  }
  const btn = e.target?.closest?.("[data-action]");
  if (btn && btn.dataset.id && !btn.disabled) {
    changeConserved(btn.dataset.action, [btn.dataset.id]);
  }
});

// "toggle" no burbujea: se escucha en la fase de captura.
document.addEventListener(
  "toggle",
  (e) => {
    const key = e.target?.dataset?.keep;
    if (key) window.AppState.openDetails[e.target.open ? "add" : "delete"](key);
  },
  true,
);

document.addEventListener("change", (e) => {
  if (e.target?.id === "backup-show-deleted") {
    const tableOpen = Boolean($(".backup-data")?.open);
    window.AppState.backupShowDeleted = e.target.checked;
    renderMain();
    if (tableOpen && $(".backup-data")) $(".backup-data").open = true;
    $("#backup-show-deleted")?.focus({ preventScroll: true });
    return;
  }
});

document.addEventListener("DOMContentLoaded", () => {
  tickClock();
  setInterval(tickClock, 1000);
  applyHash();
  $("#app-alert-retry")?.addEventListener("click", () => {
    hideError();
    window.AppState.loadAll({ refresh: true });
  });
  $("#recent-sort-btn")?.addEventListener("click", () => {
    const app = window.AppState;
    app.recentSort = app.recentSort === "proximity" ? "project" : "proximity";
    renderRecentSection();
  });
  setInterval(watchBackups, BACKUP_WATCH_MS);
  document.addEventListener("visibilitychange", watchBackups);
  window.AppState.init();
});
