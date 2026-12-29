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
  document.body.classList.add("confirm-open");

  return new Promise((resolve) => {
    function finish(result) {
      modal.hidden = true;
      document.body.classList.remove("confirm-open");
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
  server: { known: true, can_edit: true, nickname: "—", environment: "—" },
  settings: {},
  cycle: {},
  backups: { projects: [], months: [], runs: [], block_reason: "" },
  backupJob: { active: false, progress: {}, message: "" },
  backupSort: "project",
  purgeBlockReason: "",
  purgeJob: { active: false, message: "" },
  latestToDelete: new Set(), // últimas versiones elegidas; no se guarda, solo aplica al botón
  conservedCount: 0,
  mode: "preview",
  deadline: "",
  bundles: [],
  recent: [],
  projects: {},
  conserved: [],
  scanTs: "",
  recentSort: "project",
  seenBackupRun: "", // último respaldo incluido en los datos en pantalla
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
      const [status, bundles] = await Promise.all([
        getJson(API.status),
        getJson(API.bundles + (refresh ? "?refresh=1" : "")),
      ]);
      this.applyData(status, bundles);
      this.latestToDelete.clear();
      if (this.section === "CONSERVADOS") await this.loadConserved();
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
    this.deadline = bundles.deadline || "";
    this.bundles = bundles.bundles || [];
    this.recent = bundles.recent || [];
    this.projects = bundles.projects || {};
    this.purgeBlockReason = bundles.purge_block_reason || "";
    this.scanTs = bundles.scan_ts || "";
    this.seenBackupRun = bundles.backup_run || "";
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
    let status, bundles, backups, stamp;
    do {
      stamp = this.changes;
      [status, bundles] = await Promise.all([getJson(API.status), getJson(API.bundles + query)]);
      // Después de /bundles, para aprovechar el escaneo que acaba de hacer.
      backups = await getJson(API.backups);
    } while (stamp !== this.changes);
    this.applyData(status, bundles);
    this.backups = backups;
    // Una versión elegida que ya no es la última deja de estar elegida.
    const latest = new Set(keptVersions().filter((b) => b.razon === "ultima_version").map((b) => b.id));
    for (const id of [...this.latestToDelete]) if (!latest.has(id)) this.latestToDelete.delete(id);
    renderAll();
  },

  async loadConserved() {
    const data = await getJson(API.conserved);
    this.conserved = data.bundles || [];
  },

  async loadBackups({ refresh = false } = {}) {
    this.backups = await getJson(API.backups + (refresh ? "?refresh=1" : ""));
    // Retoma el avance si alguien más ya lanzó un respaldo.
    if (!this.backupJob.active) resumeBackupJob();
  },

  async switchSection(section) {
    this.section = section;
    syncHash();
    if (section === "CONSERVADOS") {
      try {
        this.isLoading = true;
        renderAll();
        await this.loadConserved();
      } catch (error) {
        showError(`No fue posible cargar los conservados: ${error.message || error}`);
      } finally {
        this.isLoading = false;
      }
    }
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
  const visible = Boolean(window.AppState.isLoading);
  if (visible && text) {
    const txt = $("#preloader-text");
    if (txt) txt.textContent = text;
  }
  node.hidden = !visible;
}

function renderAll() {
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

function cycleDescription(s) {
  const meses = Number(s.ciclo_meses) || 0;
  const cada = meses === 1 ? "cada mes" : `cada ${meses} meses`;
  const regla = REGLA_LABELS[s.aviso_regla] || s.aviso_regla || "—";
  return `Aviso ${cada}, el ${regla}`;
}

function renderHeaderStats() {
  const s = window.AppState.settings || {};
  const set = (id, v) => {
    const n = document.getElementById(id);
    if (n) n.textContent = v;
  };
  const dias = Number(s.retencion_dias) || 180;
  const antiguedad = dias % 30 === 0 ? `${dias / 30} meses` : `${dias} días`;
  set("stat-periodo-top", s.proximo_aviso ? `Próximo aviso: ${s.proximo_aviso}` : "—");
  set("stat-criterio-top", `> ${antiguedad}`);
  set("guide-criterio", antiguedad);
  set("guide-ciclo", cycleDescription(s).replace("Aviso cada", "Cada"));
  set("guide-ventana", Number(s.ventana_dias_habiles || 1) === 1 ? "1 día hábil" : `${s.ventana_dias_habiles} días hábiles`);
}

function renderContextHeader() {
  const s = window.AppState.server || {};
  const scopeItem = s.shared_pool
    ? `<span class="context-sep" aria-hidden="true">·</span>
    <span class="context-item"><span class="context-label">Alcance</span><strong>PROD/COB compartido</strong></span>`
    : "";
  const dry = window.AppState.settings?.dry_run
    ? `<span class="context-sep" aria-hidden="true">·</span>
    <span class="context-item"><span class="context-label">Modo</span><strong>Simulación</strong></span>`
    : "";
  return `<div class="context-bar">
    <span class="context-item"><span class="context-label">Ambiente</span><strong>${escHtml(s.environment || "—")}</strong></span>
    <span class="context-sep" aria-hidden="true">·</span>
    <span class="context-item"><span class="context-label">Servidor</span><strong>${escHtml(s.nickname || s.hostname || "—")}</strong></span>
    <span class="context-sep" aria-hidden="true">·</span>
    <span class="context-item"><span class="context-label">Folder</span><strong>${escHtml(s.folder || "—")}</strong></span>${scopeItem}${dry}
  </div>`;
}

function renderTabs() {
  const tabs = [
    ["CICLO", "Ciclo de depuración"],
    ["CONSERVADOS", `Conservados (${window.AppState.conservedCount})`],
    ["RESPALDOS", "Respaldos y reportes"],
  ];
  return `<div class="view-tabs" role="tablist">${tabs
    .map(
      ([id, label]) =>
        `<button class="viewnav-tab" type="button" role="tab" aria-selected="${
          window.AppState.section === id
        }" data-section="${id}">${escHtml(label)}</button>`,
    )
    .join("")}</div>`;
}

function slipOpen(title, ref) {
  return `<article class="slip"><header class="slip-head"><h2 class="slip-title">${escHtml(title)}</h2><p class="slip-ref">${escHtml(ref)}</p></header>`;
}
function slipClose(left, right) {
  return `<footer class="slip-foot"><span>${escHtml(left)}</span><span>${escHtml(right)}</span></footer></article>`;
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
    host.innerHTML = `${slipOpen("Consulta en curso", "S3")}
      <div class="skeleton is-tall"></div><div class="skeleton"></div><div class="skeleton is-short"></div>
      ${slipClose("Consulta del ciclo y del pool de S3", "…")}`;
    return;
  }
  if (app.section === "CONSERVADOS") host.innerHTML = renderConservados();
  else if (app.section === "RESPALDOS") host.innerHTML = renderRespaldos();
  else host.innerHTML = renderCiclo();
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

function actionBtn(b) {
  const disabled = window.AppState.canEdit && !window.AppState.busy ? "" : " disabled";
  if (b.conservado) {
    return `<button class="status-toggle-btn conservado" type="button" data-action="release" data-id="${escAttr(b.id)}"${disabled} aria-label="Liberar ${escAttr(b.bundle_name)}"><span class="icon" aria-hidden="true">✔</span><span>Conservar</span></button>`;
  }
  if (b.pospuesto) {
    return `<button class="status-toggle-btn conservado" type="button" data-action="conserve" data-id="${escAttr(b.id)}"${disabled} title="Liberado durante este ciclo: no se elimina ahora, pasa al siguiente aviso" aria-label="Conservar ${escAttr(b.bundle_name)}, liberado para el siguiente aviso"><span class="icon" aria-hidden="true">✔</span><span>Siguiente aviso</span></button>`;
  }
  return `<button class="status-toggle-btn descartado" type="button" data-action="conserve" data-id="${escAttr(b.id)}"${disabled} aria-label="Conservar ${escAttr(b.bundle_name)}"><span class="icon" aria-hidden="true">✖</span><span>Se eliminará</span></button>`;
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
      const motivo = row?.conservado ? "Conservado" : row?.pospuesto ? "Siguiente aviso" : v.motivo;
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
    return { level: "alto", left, reason: "El proyecto no aparece en Dataiku (fue eliminado o la webapp no tiene acceso), por lo que es posible que no se pueda generar otro respaldo." };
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
    ? "Última versión: se eliminará únicamente mediante «Eliminación inmediata»"
    : b.conservado
    ? "Conservado: no se eliminará"
    : b.pospuesto
      ? "Pasa al siguiente aviso"
      : "Se eliminará si no se marca como Conservar";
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
    document.body.classList.remove("confirm-open");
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
  document.body.classList.add("confirm-open");
  modal.addEventListener("click", onClick);
  document.addEventListener("keydown", onKeyDown);
  closeBtn.focus();
}

function renderCycleBanner() {
  const app = window.AppState;
  const s = app.settings || {};
  const dry = s.dry_run
    ? `<p class="state-sub"><strong>Modo simulación activo:</strong> los scenarios calculan y reportan, pero no cargan ni eliminan archivos.</p>`
    : "";
  const role =
    app.server.shared_pool && !app.server.cleanup
      ? `<p class="state-sub">Este servidor comparte el pool con PROD. Las marcas realizadas aquí aplican para ambos; la depuración la ejecuta PROD.</p>`
      : "";
  if (app.mode === "pending" && !app.cycle.notice_sent_at) {
    return `<div class="state-block cycle-banner is-pending">
      <p class="state-word">Ciclo ${escHtml(app.cycle.cycle_id || "")}: aviso sin confirmar</p>
      <p class="state-sub">El envío del correo está pendiente de confirmación. Mientras no se confirme, no se elimina ningún bundle; el siguiente día hábil se reenvía con un nuevo plazo. Los bundles pueden marcarse como <strong>Conservar</strong> desde este momento.</p>${role}${dry}
    </div>`;
  }
  if (app.mode === "pending") {
    return `<div class="state-block cycle-banner is-pending">
      <p class="state-word">Ciclo ${escHtml(app.cycle.cycle_id || "")} en curso</p>
      <p class="state-sub">Los bundles marcados <strong>Se eliminará</strong> se borrarán automáticamente el <strong>${escHtml(app.deadline)}</strong> a las 09:00. Para evitarlo, deben marcarse como <strong>Conservar</strong>. Si no se realiza ninguna acción, la depuración procede.</p>${role}${dry}
    </div>`;
  }
  return `<div class="state-block cycle-banner">
    <p class="state-word">Sin ciclo en curso</p>
    <p class="state-sub">Próximo aviso: <strong>${escHtml(s.proximo_aviso || "—")}</strong>. Vista previa de los bundles que se incluirían en ese aviso; pueden marcarse como <strong>Conservar</strong> desde este momento.</p>${role}${dry}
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

/* La última versión se conserva salvo que el usuario la elija para "Eliminación inmediata". */
function keptAction(b) {
  const app = window.AppState;
  if (b.razon !== "ultima_version" || b.conservado) {
    return `<span class="kept-badge"><span aria-hidden="true">✔</span> ${escHtml(b.motivo)}${b.conservado ? " · Conservada" : ""}</span>`;
  }
  const off = app.purgeBlockReason || app.busy || app.purgeJob.active ? " disabled" : "";
  const chosen = app.latestToDelete.has(b.id);
  return `<button class="status-toggle-btn ${chosen ? "descartado" : "conservado"}" type="button" data-latest="${escAttr(b.id)}" aria-pressed="${chosen}"${off} aria-label="Eliminar también la última versión, ${escAttr(b.bundle_name)}"><span class="icon" aria-hidden="true">${chosen ? "✖" : "✔"}</span><span>${chosen ? "Se eliminará" : "Última versión"}</span></button>`;
}

function renderPurgeJob() {
  const app = window.AppState;
  const dry = app.settings?.dry_run;
  const n = bundlesToDelete().length;
  const reason = app.purgeBlockReason;
  const off = reason || app.purgeJob.active || app.busy || !n ? " disabled" : "";
  const text = dry
    ? "Simula la eliminación de los bundles marcados como «Se eliminará» y genera el reporte. No se elimina ningún archivo."
    : "Elimina de S3, de forma inmediata, los bundles marcados como «Se eliminará». Al finalizar se envía un correo con el resultado. Esta acción es irreversible.";
  return `<div class="backup-head"><div><h3 class="field-label">${dry ? "Simular eliminación" : "Eliminación inmediata"}</h3><p class="state-sub">${text}</p></div>
    <button class="btn btn-danger" type="button" id="btn-purge"${off}>${app.purgeJob.active ? "En curso…" : `${dry ? "Simular" : "Eliminar"} (${n})`}</button></div>
    <p class="state-sub">Para incluir la última versión de un proyecto, se debe seleccionar <strong>Última versión</strong> en el renglón correspondiente. La selección no se conserva: la depuración automática nunca elimina la última versión.</p>
    ${reason ? `<p class="guard-note">${escHtml(reason)}</p>` : ""}
    ${app.purgeJob.message ? `<p class="guard-note">${escHtml(app.purgeJob.message)}</p>` : ""}`;
}

function renderCiclo() {
  const app = window.AppState;
  const items = app.bundles || [];
  const kept = keptVersions();
  let rows = "";
  if (items.length === 0) {
    rows = `<tr><td colspan="5">${escHtml(
      app.mode === "pending"
        ? "La lista congelada está vacía."
        : "No hay bundles que cumplan la regla de retención en este momento.",
    )}</td></tr>`;
  }
  if (items.length + kept.length > 0) {
    const all = [...items, ...kept].sort(
      // Dentro de cada proyecto, la más reciente primero (mismo criterio que retention.py).
      (a, b) =>
        String(a.proyecto).localeCompare(String(b.proyecto)) ||
        String(b.fecha).localeCompare(String(a.fecha)) ||
        String(b.bundle_name).localeCompare(String(a.bundle_name)),
    );
    const keptIds = new Set(kept.map((b) => b.id));
    rows += [...groupByProject(all).entries()]
      .map(([proyecto, versions]) =>
        versions
          .map((b, idx) => {
            const cell =
              idx === 0
                ? `<td class="project-cell" rowspan="${versions.length}">${escHtml(proyecto)}</td>`
                : "";
            const isKept = keptIds.has(b.id);
            const green = isKept && !app.latestToDelete.has(b.id);
            const cls = [idx === 0 ? "project-start" : "", green ? "is-kept" : ""].join(" ").trim();
            const action = isKept ? keptAction(b) : actionBtn(b);
            return `<tr class="${cls}">${cell}<td title="${escAttr(b.s3_path)}"><div class="version-cell"><span>${escHtml(b.bundle_name)}</span>${green ? "" : infoBtn(b)}</div></td><td class="cell-date">${escHtml(fmtText(b.fecha))}</td><td class="cell-size">${escHtml(fmtSize(b.size_mb))}</td><td>${action}</td></tr>`;
          })
          .join(""),
      )
      .join("");
  }
  const allConserved = items.length > 0 && items.every((b) => b.conservado);
  const disabled = items.length === 0 || !app.canEdit ? " disabled" : "";
  const title = app.mode === "pending" ? "Lista congelada del ciclo" : "Vista previa del próximo aviso";
  const toDelete = bundlesToDelete().length;
  return `${slipOpen(title, "ciclo")}
    ${renderContextHeader()}
    ${renderTabs()}
    ${renderCycleBanner()}
    <section class="state-block" id="purge-job" aria-live="polite">${renderPurgeJob()}</section>
    <div class="table-wrap"><table class="table" aria-label="${escAttr(title)}">
      <thead><tr><th scope="col">Proyecto</th><th scope="col">Versión</th><th scope="col">Fecha del bundle</th><th scope="col">Tamaño</th><th scope="col" class="status-col-head"><label class="select-all"><input type="checkbox" class="select-all-check"${allConserved ? " checked" : ""}${disabled} aria-label="Conservar todos" title="Conservar todos"><span class="visually-hidden">Conservar todos</span></label><span class="status-col-label">Acción</span></th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    ${slipClose(`${items.length} candidatos · ${toDelete} se eliminarán · en verde, lo que no se elimina`, "BN-01")}`;
}

function renderConservados() {
  const app = window.AppState;
  const items = app.conserved || [];
  const disabled = app.canEdit && !app.busy ? "" : " disabled";
  const rows =
    items.length === 0
      ? `<tr><td colspan="6">No hay bundles conservados.</td></tr>`
      : items
          .map(
            (b) =>
              `<tr><td class="project-cell">${escHtml(fmtText(b.proyecto))}</td><td title="${escAttr(b.s3_path)}">${escHtml(fmtText(b.bundle_name))}</td><td class="cell-date">${escHtml(fmtText(b.fecha))}</td><td>${escHtml(fmtText(b.por))}<br><span class="cell-date">${escHtml(fmtText(b.fecha_marca))}</span></td><td>${escHtml(fmtText(b.motivo))}</td><td><button class="btn btn-secondary" type="button" data-action="release" data-id="${escAttr(b.id)}"${disabled}>Liberar</button></td></tr>`,
          )
          .join("");
  return `${slipOpen("Bundles conservados", "conservados")}
    ${renderContextHeader()}
    ${renderTabs()}
    <div class="state-block"><p class="state-sub">Los bundles conservados no se eliminan en ningún ciclo. Al <strong>Liberar</strong> uno, queda sujeto nuevamente a la regla de retención y se elimina en el <strong>siguiente</strong> aviso si la cumple (nunca en el ciclo en curso).</p></div>
    <div class="table-wrap"><table class="table" aria-label="Conservados">
      <thead><tr><th scope="col">Proyecto</th><th scope="col">Versión</th><th scope="col">Fecha del bundle</th><th scope="col">Marcado por</th><th scope="col">Motivo</th><th scope="col">Acción</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>
    ${slipClose(`${items.length} bundles conservados`, "BN-02")}`;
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
    <p class="state-sub">Exporta a S3 los bundles de todos los proyectos del servidor ${escHtml(app.server.nickname || "—")}. No incluye datos, conexiones, code envs ni plugins.</p>
    <div class="btn-row"><button class="btn btn-highlight" type="button" id="btn-backup"${reason || job.active ? " disabled" : ""}>${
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

function renderBackupChart(months) {
  const max = Math.max(0, ...months.map((m) => m.total));
  if (!max) return emptyBlock("Sin respaldos", "No hay respaldos en S3 de los últimos 12 meses.");
  const peak = months.findIndex((m) => m.total === max);
  const bars = months
    .map((m, i) => {
      const text = `${monthLabel(m.mes)}: ${m.total}`;
      const label = i === peak || i === months.length - 1 ? m.total : "";
      return `<li class="backup-col" tabindex="0" data-tip="${escAttr(text)}" aria-label="${escAttr(text)}">
        <span class="backup-plot"><span class="backup-value">${label}</span><span class="backup-bar" style="height:${((m.total / max) * 82).toFixed(1)}%"></span></span>
        <span class="backup-month">${escHtml(monthLabel(m.mes).slice(0, 3))}<br>${escHtml(m.mes.slice(2, 4))}</span></li>`;
    })
    .join("");
  return `<ul class="backup-chart" aria-label="Respaldos vigentes en S3 por mes">${bars}</ul>
    <details class="backup-data"><summary>Ver datos en tabla</summary><div class="table-wrap"><table class="table">
      <thead><tr><th scope="col">Mes</th><th scope="col">Respaldos</th></tr></thead>
      <tbody>${months.map((m) => `<tr><td>${escHtml(monthLabel(m.mes))}</td><td>${m.total}</td></tr>`).join("")}</tbody>
    </table></div></details>`;
}

function renderBackupProjects(projects) {
  const items = [...projects];
  if (window.AppState.backupSort === "age") {
    const age = (p) => p.dias ?? Number.MAX_SAFE_INTEGER;
    items.sort((a, b) => age(b) - age(a) || a.proyecto.localeCompare(b.proyecto));
  }
  const ago = (d) => (d === null || d === undefined ? "—" : d === 0 ? "Hoy" : d === 1 ? "1 día" : `${d} días`);
  const rows = items
    .map(
      (p) =>
        `<tr><td class="project-cell">${escHtml(p.proyecto)}</td><td class="cell-date">${escHtml(fmtText(p.fecha))}</td><td>${ago(p.dias)}</td><td>${p.versiones}</td><td title="${escAttr(p.s3_path || "")}">${escHtml(fmtText(p.bundle_name))}</td><td>${p.error ? `✖ Error en el último intento: ${escHtml(p.error)}` : p.aviso ? `⚠ Respaldado como exportación de proyecto; no se pudo generar el bundle: ${escHtml(p.aviso)}` : "✔ Respaldado"}</td></tr>`,
    )
    .join("");
  return `<div class="table-wrap backup-scroll"><table class="table" aria-label="Último respaldo por proyecto">
    <thead><tr><th scope="col">Proyecto</th><th scope="col">Último respaldo</th><th scope="col">Antigüedad</th><th scope="col">Versiones en S3</th><th scope="col">Bundle</th><th scope="col">Estado</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="6">No hay respaldos en S3.</td></tr>`}</tbody></table></div>`;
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
      const origin = r.origen === "webapp" ? `Manual · ${fmtText(r.usuario)}` : "Programado";
      return `<tr><td class="cell-date">${escHtml(fmtText(r.inicio))}</td><td class="cell-date">${escHtml(fmtText(r.fin))}</td><td>${escHtml(fmtText(r.servidor))}</td><td>${escHtml(origin)}${r.dry_run ? " (simulación)" : ""}</td><td>${st.subidos ?? 0}</td><td>${st.sin_cambios ?? st.omitidos_existentes ?? 0}</td><td>${escHtml(runDetail(r))}</td></tr>`;
    })
    .join("");
  return `<div class="table-wrap backup-scroll"><table class="table" aria-label="Historial de ejecuciones">
    <thead><tr><th scope="col">Inicio</th><th scope="col">Fin</th><th scope="col">Servidor</th><th scope="col">Origen</th><th scope="col">Subidos</th><th scope="col">Sin cambios / existentes</th><th scope="col">Resultado</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="7">El historial se genera a partir de la primera ejecución de esta versión.</td></tr>`}</tbody></table></div>`;
}

function renderRespaldos() {
  const app = window.AppState;
  const b = app.backups || {};
  const lr = (app.cycle || {}).last_result || {};
  const s = app.settings || {};
  const cycleBlock = lr.ciclo
    ? `<div class="amount-foot">${kv("Ciclo", lr.ciclo)}${kv("Fecha", lr.fecha)}${kv("Eliminados", lr.eliminados ?? 0)}${kv(
        "Conservados",
        lr.conservados ?? 0,
      )}${kv("Pospuestos", lr.pospuestos ?? 0)}${kv("Errores", lr.errores ?? 0)}</div>`
    : emptyBlock("Sin depuraciones registradas", "No se ha completado ningún ciclo.");
  return `${slipOpen("Respaldos y reportes", "operación")}
    ${renderContextHeader()}
    ${renderTabs()}
    <section class="state-block" id="backup-job" aria-live="polite">${renderBackupJob()}</section>
    <section class="state-block"><h3 class="field-label">Respaldos vigentes en S3 por mes</h3>
      <p class="state-sub">Últimos 12 meses. No se incluyen los respaldos depurados.</p>${renderBackupChart(b.months || [])}</section>
    <section class="state-block"><div class="backup-head"><h3 class="field-label">Último respaldo por proyecto (${(b.projects || []).length})</h3>
      <button class="btn btn-secondary" type="button" id="btn-backup-sort">${app.backupSort === "age" ? "Ordenar por proyecto" : "Ordenar por antigüedad"}</button></div>${renderBackupProjects(b.projects || [])}</section>
    <section class="state-block"><h3 class="field-label">Historial de ejecuciones (últimas 30)</h3>${renderBackupRuns(b.runs || [])}</section>
    <section class="state-block"><h3 class="field-label">Última depuración</h3>${cycleBlock}</section>
    <section class="state-block"><h3 class="field-label">Configuración vigente</h3>
      <div class="amount-foot">${kv("Retención", `${s.retencion_dias} días`)}${kv("Ciclo", cycleDescription(s))}${kv(
        "Ventana",
        `${s.ventana_dias_habiles} día(s) hábil(es)`,
      )}${kv("Próximo aviso", s.proximo_aviso)}${kv("Modo", s.dry_run ? "Simulación" : "Real")}</div>
    </section>
    ${slipClose("Los respaldos y la depuración los ejecutan los scenarios RESPALDO y AVISO_DEPURACION", "BN-03")}`;
}

function renderSummary() {
  const app = window.AppState;
  const items = app.bundles || [];
  const toDelete = bundlesToDelete();
  const mb = toDelete.reduce((acc, b) => acc + (Number(b.size_mb) || 0), 0);
  const set = (id, v) => {
    const n = document.getElementById(id);
    if (n) n.textContent = v;
  };
  set("stat-total", `${items.length + app.latestToDelete.size} bundles`);
  set("stat-liberar", `${toDelete.length} · ${mb > 0 ? `${mb.toFixed(2)} MB` : "—"}`);
  set("stat-resultante", `${app.conservedCount}`);
  set(
    "stat-periodo",
    app.mode === "pending"
      ? !app.cycle.notice_sent_at
        ? `Ciclo ${app.cycle.cycle_id || ""} · aviso sin confirmar`
        : `Ciclo ${app.cycle.cycle_id || ""} · depuración el ${app.deadline} 09:00`
      : `Sin ciclo en curso · próximo aviso ${app.settings?.proximo_aviso || "—"}`,
  );
  const sizeNote = $("#size-note");
  if (sizeNote) sizeNote.hidden = !app.sizesApprox;
  set("stat-criterio", app.scanTs ? `Escaneo de S3: ${app.scanTs}` : "");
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
    contextEl.textContent = `Servidor: ${app.server.nickname || "—"}${app.scanTs ? ` · Escaneo S3: ${app.scanTs}` : ""}`;
  }
  if (sortBtn) {
    sortBtn.textContent = app.recentSort === "proximity" ? "Ordenar por proyecto" : "Ordenar por proximidad";
  }
  const items = app.recent.filter((b) => b.razon === "reciente");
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
          return `<tr class="${idx === 0 ? "project-start" : ""}">${cell}<td title="${escAttr(b.s3_path)}">${escHtml(b.bundle_name)}</td><td class="cell-date">${escHtml(fmtText(b.fecha))}</td><td class="cell-size">${escHtml(fmtSize(b.size_mb))}</td><td>${escHtml(
            b.dias_para_limpieza !== undefined ? formatRemaining(b.dias_para_limpieza) : "—",
          )}</td></tr>`;
        })
        .join(""),
    )
    .join("");
  contentEl.innerHTML = `<div class="table-wrap"><table class="table" aria-label="Bundles recientes">
    <thead><tr><th scope="col">Proyecto</th><th scope="col">Versión</th><th scope="col">Fecha del bundle</th><th scope="col">Tamaño</th><th scope="col">Días para entrar a la regla</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

/* =====================================================================
   ACTIONS
   ===================================================================== */
function setBusy(busy) {
  window.AppState.busy = busy;
  for (const id of ["btn-global", "btn-last-report", "btn-refresh"]) {
    const btn = document.getElementById(id);
    if (btn) btn.disabled = busy;
  }
}

async function changeConserved(action, ids) {
  const app = window.AppState;
  if (app.busy || !ids.length) return;
  if (!app.canEdit) {
    showError(app.server.block_reason || "Este servidor es solo de consulta.");
    return;
  }
  if (action === "release") {
    const ok = await window.confirmAction({
      title: "Liberar bundle",
      message:
        ids.length === 1
          ? "El bundle dejará de estar protegido y se eliminará en el siguiente aviso si cumple la regla de retención."
          : `${ids.length} bundles dejarán de estar protegidos y se eliminarán en el siguiente aviso si cumplen la regla de retención.`,
      confirmLabel: "Liberar",
    });
    if (!ok) return;
  }
  hideError();
  try {
    setBusy(true);
    await postJson(action === "release" ? API.release : API.conserve, { ids });
    app.changes += 1;
    const set = new Set(ids);
    for (const b of app.bundles) {
      if (!set.has(b.id)) continue;
      b.conservado = action === "conserve";
      b.pospuesto = action === "release" && app.mode === "pending";
    }
    if (action === "release") app.conserved = app.conserved.filter((b) => !set.has(b.id));
    app.conservedCount = Math.max(0, app.conservedCount + (action === "conserve" ? ids.length : -ids.length));
    $("#action-result").textContent =
      action === "conserve" ? `${ids.length} bundle(s) marcados como Conservar.` : `${ids.length} bundle(s) liberados.`;
    if (action === "release" || app.section === "CONSERVADOS") {
      const status = await getJson(API.status).catch(() => null);
      if (status) app.conservedCount = status.conserved_count || 0;
    }
  } catch (error) {
    showError(`No fue posible guardar el cambio: ${error.message || error}`);
  } finally {
    setBusy(false);
    renderAll();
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
    else if (last && last !== app.seenBackupRun) await app.refreshQuietly();
  } catch (error) {
    console.warn("No se pudo comprobar si hay respaldos nuevos", error);
  } finally {
    backupWatching = false;
  }
}

async function startBackup() {
  const app = window.AppState;
  if (app.backupJob.active || app.backups.block_reason) return;
  const ok = await window.confirmAction({
    title: "Ejecutar respaldo",
    message: `Se exportarán a S3 los bundles de todos los proyectos del servidor ${app.server.nickname}. El proceso puede tardar varios minutos; no es necesario mantener esta página abierta.`,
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
        const what = r.dry_run ? "Simulación terminada: se eliminarían" : "Eliminación terminada:";
        const parts = [plural(r.eliminados, "bundle", "bundles")];
        if (r.conservados) parts.push(`${r.conservados} conservados`);
        if (r.omitidos) parts.push(`${r.omitidos} omitidos por no cumplir la regla`);
        if (r.errores) parts.push(`${r.errores} con error`);
        return `${what} ${parts.join(" · ")}. El detalle está disponible en «Reporte de la última depuración».`;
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

async function startPurge() {
  const app = window.AppState;
  const targets = bundlesToDelete();
  if (app.busy || app.purgeJob.active || app.purgeBlockReason || !targets.length) return;
  const dry = app.settings?.dry_run;
  const count = plural(targets.length, "bundle", "bundles");
  const empty = projectsLeftEmpty();
  const names = empty.slice(0, 5).join(", ") + (empty.length > 5 ? ` y ${empty.length - 5} más` : "");
  const isLatest = (b) => app.latestToDelete.has(b.id);
  const latest = targets.filter(isLatest).length;
  const ok = await window.confirmAction({
    title: dry ? "Simular eliminación" : "Eliminación inmediata",
    message:
      (dry
        ? `Se simulará la eliminación de ${count}. No se eliminará ningún archivo de S3.`
        : `Se eliminarán de S3 ${count} de forma definitiva, sin aviso previo a los usuarios.`) +
      (latest ? ` ${latest} ${latest === 1 ? "es la última versión de su proyecto" : "son la última versión de su proyecto"}.` : "") +
      (empty.length ? ` Sin ningún respaldo en S3: ${names}.` : ""),
    confirmLabel: dry ? "Simular" : "Eliminar",
  });
  if (!ok || app.purgeJob.active) return;
  hideError();
  app.purgeJob = { active: true, message: "" };
  renderAll();
  let message = "";
  try {
    const res = await postJson(API.purgeRun, {
      confirm: true,
      ids: targets.filter((b) => !isLatest(b)).map((b) => b.id),
      ultimas: targets.filter(isLatest).map((b) => b.id),
    });
    message = await followPurge(res.solicitud);
  } catch (error) {
    app.purgeJob = { active: false, message: "" };
    renderAll();
    showError(`No fue posible iniciar la eliminación: ${error.message || error}`, true);
    return;
  }
  app.purgeJob = { active: false, message };
  await app.loadAll({ refresh: true });
}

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
}

window.triggerGlobalReport = async function () {
  if (window.AppState.busy) return;
  hideError();
  const format = ($("#global-format")?.value || "csv").toLowerCase() === "xlsx" ? "xlsx" : "csv";
  try {
    setBusy(true);
    const stamp = new Date().toISOString().slice(0, 10).replace(/-/g, "");
    await downloadFrom(`${API.globalReport}?format=${format}`, `Consulta_Global_S3_${stamp}.${format}`);
    $("#action-result").textContent = `Se generó la consulta global (${format === "xlsx" ? "Excel" : "CSV"}).`;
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
  try {
    setBusy(true);
    await downloadFrom(API.lastReport, "Reporte_Limpieza.csv");
    $("#action-result").textContent = "Se descargó el reporte de la última depuración.";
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
  if (h.includes("conservados")) window.AppState.section = "CONSERVADOS";
  else if (h.includes("respaldos")) window.AppState.section = "RESPALDOS";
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
  if (e.target?.closest?.("#btn-backup-sort")) {
    const app = window.AppState;
    app.backupSort = app.backupSort === "age" ? "project" : "age";
    renderMain();
    return;
  }
  const latest = e.target?.closest?.("[data-latest]");
  if (latest && !latest.disabled) {
    const chosen = window.AppState.latestToDelete;
    const id = latest.dataset.latest;
    if (!chosen.delete(id)) chosen.add(id);
    renderMain();
    renderSummary();
    $(`[data-latest="${CSS.escape(id)}"]`)?.focus();
    return;
  }
  const info = e.target?.closest?.("[data-info]");
  if (info) {
    openBundleInfo(info.dataset.info, info);
    return;
  }
  const btn = e.target?.closest?.("[data-action]");
  if (btn && btn.dataset.id && !btn.disabled) {
    changeConserved(btn.dataset.action, [btn.dataset.id]);
  }
});

document.addEventListener("change", (e) => {
  if (!e.target?.classList?.contains("select-all-check")) return;
  const app = window.AppState;
  const conserve = e.target.checked;
  const ids = app.bundles.filter((b) => Boolean(b.conservado) !== conserve).map((b) => b.id);
  changeConserved(conserve ? "conserve" : "release", ids);
});

document.addEventListener("DOMContentLoaded", () => {
  tickClock();
  setInterval(tickClock, 1000);
  applyHash();
  $("#app-alert-retry")?.addEventListener("click", () => {
    hideError();
    window.AppState.loadAll({ refresh: true });
  });
  $("#btn-refresh")?.addEventListener("click", () => window.AppState.loadAll({ refresh: true }));
  $("#recent-sort-btn")?.addEventListener("click", () => {
    const app = window.AppState;
    app.recentSort = app.recentSort === "proximity" ? "project" : "proximity";
    renderRecentSection();
  });
  setInterval(watchBackups, BACKUP_WATCH_MS);
  document.addEventListener("visibilitychange", watchBackups);
  window.AppState.init();
});
