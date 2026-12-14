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
    } else if (element.tipo === "logo") {
      const logo = node("div", "sl-logo");
      logo.innerHTML = logoSvg();
      wrapper.appendChild(logo);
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
    } else if (element.tipo === "logo") {
      host.appendChild(
        node("p", "sl-empty", "Logo del sistema (no editable).")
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
    } else if (tipo === "logo") {
      base.w = 60 * EMU;
      base.h = 60 * EMU;
      base.x = Math.round(STAGE_W - 90) * EMU;
      base.y = 20 * EMU;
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

  function logoSvg() {
    return (
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">' +
      '<g fill="#E1251B"><g transform="translate(32 32)">' +
      '<circle r="21"/>' +
      '<rect x="-4.5" y="-31" width="9" height="15" rx="2.5"/>' +
      '<rect x="-4.5" y="-31" width="9" height="15" rx="2.5" transform="rotate(45)"/>' +
      '<rect x="-4.5" y="-31" width="9" height="15" rx="2.5" transform="rotate(90)"/>' +
      '<rect x="-4.5" y="-31" width="9" height="15" rx="2.5" transform="rotate(135)"/>' +
      '<rect x="-4.5" y="-31" width="9" height="15" rx="2.5" transform="rotate(180)"/>' +
      '<rect x="-4.5" y="-31" width="9" height="15" rx="2.5" transform="rotate(225)"/>' +
      '<rect x="-4.5" y="-31" width="9" height="15" rx="2.5" transform="rotate(270)"/>' +
      '<rect x="-4.5" y="-31" width="9" height="15" rx="2.5" transform="rotate(315)"/>' +
      '</g><circle cx="32" cy="32" r="9" fill="#003B49"/></g></svg>'
    );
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
