/* NGPowers Offline Kanban Board UI (Wave 1.5 — brand header, audit, config, epics accordion, Ops drill-down, mobile) */
(function () {
  "use strict";

  var API_TOKEN = window.__NGP_BOARD_TOKEN__ || "";
  var I18N = window.NGPBoardI18n;
  var state = {
    snapshot: null,
    activeTab: "kanban",
    opsSubTab: "services",
    loading: true,
    error: "",
    sseOnline: false,
    selectedTaskId: "",
    draggingTaskId: "",
    draggingKind: "",
    draggingFromCol: "",
    plugins: {},
    cardPositions: {},
    search: "",
    typeFilter: "tasks",
    staleOnly: false,
    showCancelled: false,
    doneMode: "10",
    doneLimit: 10,
    doneCollapsed: false,
    expandedEpics: {},
    showStandaloneDone: false,
    modalCloseOnBackdrop: true,
    highlightId: ""
  };
  var _highlightTimer = null;

  var _BOOL_PROPS = { hidden: true, selected: true, disabled: true, checked: true, open: true };

  function appendChildSafe(parent, child) {
    if (child == null || child === false || child === true) return;
    if (Array.isArray(child)) {
      for (var i = 0; i < child.length; i += 1) {
        appendChildSafe(parent, child[i]);
      }
      return;
    }
    if (typeof Node !== "undefined" && child instanceof Node) {
      parent.appendChild(child);
      return;
    }
    parent.appendChild(document.createTextNode(String(child)));
  }

  function el(tag, attrs) {
    var node = document.createElement(tag);
    var hasValue = false;
    var pendingValue = "";
    if (attrs && typeof attrs === "object") {
      Object.keys(attrs).forEach(function (k) {
        var v = attrs[k];
        if (v === undefined || v === null) return;
        if (k === "class" || k === "className") {
          node.className = String(v);
        } else if (k === "text") {
          node.textContent = String(v);
        } else if (k === "style") {
          if (typeof v === "string") {
            node.setAttribute("style", v);
          } else if (typeof v === "object") {
            Object.keys(v).forEach(function (sk) {
              node.style[sk] = v[sk];
            });
          }
        } else if (_BOOL_PROPS[k]) {
          node[k] = Boolean(v);
        } else if (k === "value") {
          hasValue = true;
          pendingValue = String(v);
        } else if (k.indexOf("on") === 0 && typeof v === "function") {
          node.addEventListener(k.slice(2).toLowerCase(), v);
        } else {
          node.setAttribute(k, String(v));
        }
      });
    }
    for (var i = 2; i < arguments.length; i += 1) {
      appendChildSafe(node, arguments[i]);
    }
    if (hasValue) {
      node.value = pendingValue;
    }
    return node;
  }

  function setContent(container, content) {
    if (!container) return;
    while (container.firstChild) {
      container.removeChild(container.firstChild);
    }
    appendChildSafe(container, content);
  }

  function readStorage(key, fallback) {
    try {
      var val = window.localStorage.getItem(key);
      return val == null || val === "" ? fallback : val;
    } catch (err) {
      if (window.console && typeof window.console.debug === "function") {
        window.console.debug("Failed to read localStorage key " + key + ":", err);
      }
      return fallback;
    }
  }

  function writeStorage(key, value) {
    try {
      window.localStorage.setItem(key, value);
    } catch (err) {
      if (window.console && typeof window.console.debug === "function") {
        window.console.debug("Failed to write localStorage key " + key + ":", err);
      }
    }
  }

  async function copyToClipboard(text) {
    if (!navigator.clipboard || typeof navigator.clipboard.writeText !== "function") {
      return false;
    }
    try {
      await navigator.clipboard.writeText(String(text));
      return true;
    } catch (err) {
      if (window.console && typeof window.console.warn === "function") {
        window.console.warn("Clipboard write failed:", err);
      }
      return false;
    }
  }

  function flashCard(itemId) {
    if (!itemId) return;
    state.highlightId = String(itemId);
    if (_highlightTimer !== null) {
      window.clearTimeout(_highlightTimer);
      _highlightTimer = null;
    }
    var selector = '[data-task-card="' + state.highlightId + '"], [data-bl-card="' + state.highlightId + '"]';
    var cardEl = document.querySelector(selector);
    if (cardEl) {
      cardEl.classList.remove("ngp-card-flash");
      void cardEl.offsetWidth;
      cardEl.classList.add("ngp-card-flash");
      if (cardEl.scrollIntoView) {
        try {
          cardEl.scrollIntoView({ block: "nearest", inline: "nearest", behavior: "smooth" });
        } catch (err) {
          if (window.console && typeof window.console.debug === "function") {
            window.console.debug("Smooth scrollIntoView unsupported, falling back:", err);
          }
          cardEl.scrollIntoView();
        }
      }
    }
    _highlightTimer = window.setTimeout(function () {
      state.highlightId = "";
      _highlightTimer = null;
      document.querySelectorAll(".ngp-card-flash").forEach(function (n) { n.classList.remove("ngp-card-flash"); });
    }, 1850);
  }

  function t(k, p) { return I18N ? I18N.t(k, p) : k; }
  function tEnum(prefix, raw) {
    if (raw == null || raw === "") return "—";
    var k = prefix + "." + String(raw).trim().toLowerCase();
    var translated = t(k);
    return translated === k ? String(raw) : translated;
  }
  function currentLang() { return I18N ? I18N.getLang() : "en"; }
  function esc(val) {
    return String(val == null ? "" : val)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function showToast(message, kind) {
    var stack = document.getElementById("toast-stack");
    if (!stack) return;
    var toastEl = el("div", { class: "ngp-toast" + (kind ? " ngp-toast-" + kind : ""), text: message });
    stack.appendChild(toastEl);
    window.setTimeout(function () { if (toastEl.parentNode) toastEl.parentNode.removeChild(toastEl); }, 4000);
  }

  async function apiGet(url) {
    var res = await fetch(url, { method: "GET", headers: { "X-NGP-Token": API_TOKEN }, credentials: "same-origin" });
    var data = await res.json().catch(function () { return {}; });
    if (!res.ok) {
      var err = new Error(data.message || data.error || ("HTTP " + res.status));
      err.status = res.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  async function apiPost(url, body) {
    var res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-NGP-Token": API_TOKEN },
      credentials: "same-origin",
      body: JSON.stringify(body || {})
    });
    var data = await res.json().catch(function () { return {}; });
    return { ok: res.ok, status: res.status, data: data };
  }

  function registerPlugin(name, hooks) {
    if (!name || !hooks) return;
    state.plugins[name] = hooks;
    if (state.snapshot) renderAll();
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    document.body.setAttribute("data-theme", theme);
    writeStorage("ngp_board_theme", theme);
    var sun = document.getElementById("icon-sun");
    var moon = document.getElementById("icon-moon");
    if (sun) {
      if (theme === "dark") { sun.removeAttribute("hidden"); sun.style.display = "block"; }
      else { sun.setAttribute("hidden", ""); sun.style.display = "none"; }
    }
    if (moon) {
      if (theme === "dark") { moon.setAttribute("hidden", ""); moon.style.display = "none"; }
      else { moon.removeAttribute("hidden"); moon.style.display = "block"; }
    }
  }

  function visibleColumns(caps) {
    var cols = (state.snapshot && state.snapshot.columns) || [];
    if (!caps) return cols;
    if (caps.has_discovery === false || caps.pdlc_subscope === "delivery") {
      return cols.filter(function (c) { return c.id !== "discovery"; });
    }
    if (caps.pdlc_subscope === "discovery") {
      return cols.filter(function (c) { return c.id === "discovery" || c.id === "ready" || c.id === "waiting_human"; });
    }
    return cols;
  }

  function availableTabs(caps) {
    var tabs = [
      { id: "kanban", label: t("tab.kanban") },
      { id: "epics", label: t("tab.epics") }
    ];
    if (!caps || (caps.has_discovery !== false && caps.pdlc_subscope !== "delivery")) {
      tabs.push({ id: "discovery", label: t("tab.discovery") });
    }
    if (caps && caps.has_pslc_view) tabs.push({ id: "ops", label: t("tab.ops") });
    if (caps && caps.has_events) tabs.push({ id: "events", label: t("tab.events") });
    return tabs;
  }

  function filteredTasks() {
    var tasks = (state.snapshot && state.snapshot.tasks) || [];
    var q = state.search.trim().toLowerCase();
    return tasks.filter(function (tk) {
      if (state.typeFilter === "tasks" && tk.item_type === "epic") return false;
      if (state.typeFilter === "bugs" && tk.item_type !== "bug") return false;
      if (!state.showCancelled && tk.status === "cancelled") return false;
      if (state.staleOnly && !tk.is_stale) return false;
      if (q && (tk.task_id.toLowerCase().indexOf(q) === -1 && String(tk.title || "").toLowerCase().indexOf(q) === -1)) {
        return false;
      }
      return true;
    });
  }

  function sliceDoneTasks(doneTasks) {
    if (state.doneMode === "all") return doneTasks;
    if (state.doneMode === "7d") return doneTasks.filter(function (tk) { return (tk.age_days || 0) <= 7; });
    if (state.doneMode === "30d") return doneTasks.filter(function (tk) { return (tk.age_days || 0) <= 30; });
    return doneTasks.slice(0, state.doneLimit);
  }

  function captureCardPositions() {
    var pos = {};
    document.querySelectorAll("[data-task-card]").forEach(function (node) {
      var id = node.getAttribute("data-task-card");
      if (id) pos[id] = node.getBoundingClientRect();
    });
    state.cardPositions = pos;
  }

  function playFlipAnimations() {
    var prev = state.cardPositions || {};
    document.querySelectorAll("[data-task-card]").forEach(function (node) {
      var id = node.getAttribute("data-task-card");
      var oldRect = prev[id];
      if (!oldRect) return;
      var newRect = node.getBoundingClientRect();
      var dx = oldRect.left - newRect.left;
      var dy = oldRect.top - newRect.top;
      if (Math.abs(dx) < 2 && Math.abs(dy) < 2) return;
      node.style.transition = "none";
      node.style.transform = "translate(" + dx + "px, " + dy + "px)";
      window.requestAnimationFrame(function () {
        node.style.transition = "transform 220ms cubic-bezier(0.22, 1, 0.36, 1)";
        node.style.transform = "";
      });
    });
  }

  function renderHeader() {
    var snap = state.snapshot;
    var caps = snap && snap.ui_capabilities;
    var audit = snap && snap.audit_summary;
    var pn = document.getElementById("project-name");
    if (pn) pn.textContent = caps ? caps.project_name : "—";
    var nb = document.getElementById("btn-new-text");
    if (nb) nb.textContent = t("btn.new");
    var al = document.getElementById("btn-audit-label");
    if (al) al.textContent = t("btn.audit");
    var ac = document.getElementById("audit-count");
    if (ac) {
      var cnt = audit ? Number(audit.total_flagged || 0) : 0;
      ac.textContent = String(cnt);
      ac.hidden = cnt <= 0;
    }
    var curLang = I18N ? I18N.getLang() : "en";
    document.getElementById("lang-en").className = "lang-pill" + (curLang === "en" ? " lang-pill-active" : "");
    document.getElementById("lang-ru").className = "lang-pill" + (curLang === "ru" ? " lang-pill-active" : "");
    var sseDot = document.getElementById("sse-dot");
    var sseLabel = document.getElementById("sse-label");
    var sseText = state.sseOnline ? t("sse.live") : t("sse.reconnecting");
    if (sseDot) sseDot.setAttribute("data-state", state.sseOnline ? "online" : "offline");
    if (sseLabel) sseLabel.textContent = sseText;
    var sseBadge = document.getElementById("sse-badge");
    if (sseBadge) sseBadge.setAttribute("title", sseText);

    var btnAudit = document.getElementById("btn-audit");
    if (btnAudit) btnAudit.setAttribute("aria-label", t("aria.audit"));
    var btnConfig = document.getElementById("btn-config");
    if (btnConfig) {
      btnConfig.setAttribute("aria-label", t("aria.config"));
      btnConfig.setAttribute("title", t("aria.config"));
    }
    var langSw = document.querySelector(".lang-switcher");
    if (langSw) langSw.setAttribute("aria-label", t("aria.lang"));
    var btnTheme = document.getElementById("btn-theme");
    if (btnTheme) {
      btnTheme.setAttribute("aria-label", t("aria.theme"));
      btnTheme.setAttribute("title", t("aria.theme"));
    }
    var btnNew = document.getElementById("btn-new");
    if (btnNew) btnNew.setAttribute("aria-label", t("aria.new_item"));
    var drClose = document.getElementById("drawer-close");
    if (drClose) {
      drClose.setAttribute("aria-label", t("aria.close"));
      drClose.setAttribute("title", t("aria.close"));
    }

    var tabsEl = document.getElementById("view-tabs");
    if (tabsEl) {
      tabsEl.setAttribute("aria-label", t("aria.board_views"));
      var tabs = availableTabs(caps);
      if (!tabs.some(function (x) { return x.id === state.activeTab; })) state.activeTab = tabs[0].id;
      setContent(
        tabsEl,
        tabs.map(function (tab) {
          return el("button", {
            type: "button",
            class: "header-nav-link" + (state.activeTab === tab.id ? " header-nav-link-active" : ""),
            "data-tab": tab.id,
            text: tab.label,
            onClick: function () { state.activeTab = tab.id; renderAll(); }
          });
        })
      );
    }

    document.getElementById("drop-cancel-label").textContent = t("dock.cancel");
    document.getElementById("drop-done-label").textContent = t("dock.done");
  }

  function renderBanners() {
    var box = document.getElementById("banners");
    if (!box || !state.snapshot) return;
    var caps = state.snapshot.ui_capabilities || {};
    var parts = [];
    if (state.snapshot.kill_switch) {
      parts.push(el("div", { class: "ngp-banner ngp-banner-danger" }, el("span", { text: t("state.kill_switch") })));
    }
    if (state.activeTab === "kanban" && !caps.can_dispatch_autonomous && caps.pdlc_subscope !== "discovery") {
      var key = caps.dnd_execution_policy === "require_autonomous" ? "state.autonomous_locked" : "state.pickup_banner";
      parts.push(el("div", { class: "ngp-banner ngp-banner-warning" }, el("span", { text: t(key) })));
    }
    setContent(box, parts);
  }

  function renderToolbar() {
    var tb = document.getElementById("toolbar");
    if (!tb) return;
    if (!state.snapshot || state.activeTab !== "kanban") {
      setContent(tb, null);
      return;
    }
    var caps = state.snapshot.ui_capabilities || {};
    var hasDoneCol = caps.pdlc_subscope !== "discovery";
    var doneSelect = hasDoneCol
      ? el(
          "select",
          {
            class: "ngp-select",
            id: "tb-done-mode",
            value: state.doneMode,
            onChange: function (ev) {
              state.doneMode = ev.target.value;
              state.doneLimit = 10;
              renderAll();
            }
          },
          el("option", { value: "10", selected: state.doneMode === "10", text: t("filter.done_10") }),
          el("option", { value: "7d", selected: state.doneMode === "7d", text: t("filter.done_7d") }),
          el("option", { value: "30d", selected: state.doneMode === "30d", text: t("filter.done_30d") }),
          el("option", { value: "all", selected: state.doneMode === "all", text: t("filter.done_all") })
        )
      : null;

    var searchInput = el("input", {
      class: "ngp-input ngp-toolbar-search",
      id: "tb-search",
      value: state.search,
      placeholder: t("filter.search_ph"),
      onInput: function (ev) {
        state.search = ev.target.value;
        renderBoardOnly();
      }
    });

    setContent(
      tb,
      el(
        "div",
        { class: "ngp-toolbar" },
        searchInput,
        el(
          "select",
          {
            class: "ngp-select",
            id: "tb-type",
            value: state.typeFilter,
            onChange: function (ev) { state.typeFilter = ev.target.value; renderAll(); }
          },
          el("option", { value: "tasks", selected: state.typeFilter === "tasks", text: t("filter.type_tasks") }),
          el("option", { value: "all", selected: state.typeFilter === "all", text: t("filter.type_all") }),
          el("option", { value: "bugs", selected: state.typeFilter === "bugs", text: t("filter.type_bugs") })
        ),
        el("button", {
          type: "button",
          class: "ngp-toggle-chip",
          id: "tb-stale",
          "data-active": state.staleOnly ? "true" : "false",
          text: t("filter.stale_only"),
          onClick: function () { state.staleOnly = !state.staleOnly; renderAll(); }
        }),
        el("button", {
          type: "button",
          class: "ngp-toggle-chip",
          id: "tb-cancelled",
          "data-active": state.showCancelled ? "true" : "false",
          text: t("filter.show_cancelled"),
          onClick: function () { state.showCancelled = !state.showCancelled; renderAll(); }
        }),
        doneSelect
      )
    );
  }

  function buildCardNode(task, caps) {
    var badges = [];
    if (task.item_type === "epic") badges.push(el("span", { class: "ngp-badge ngp-badge-policy", text: t("badge.epic") }));
    if (task.wave != null && task.wave !== "") badges.push(el("span", { class: "ngp-badge ngp-tabular", text: t("badge.wave", { n: task.wave }) }));
    if (task.is_stale && task.stale_reason) {
      badges.push(el("span", { class: "ngp-badge ngp-badge-warning", text: t("stale." + task.stale_reason, { n: task.age_days || 0 }) }));
    }
    if (task.unvalidated_hypothesis) badges.push(el("span", { class: "ngp-badge ngp-badge-warning", text: t("badge.hypothesis") }));
    if (task.pending_prompts > 0) {
      var pKey = task.pending_prompts === 1 ? "badge.prompt_one" : "badge.prompts";
      badges.push(el("span", { class: "ngp-badge ngp-badge-danger", text: String(task.pending_prompts) + " " + t(pKey) }));
    }
    if (caps && caps.has_orr && (task.column === "verify" || task.column === "done")) {
      badges.push(el("span", { class: "ngp-badge ngp-badge-success", text: t("badge.orr") }));
    }

    var ageCls = "ngp-age-pill" + (task.is_stale ? " ngp-age-pill-stale" : "");
    var ageNode = task.age_days != null ? el("span", { class: ageCls, text: t("badge.age", { n: task.age_days }) }) : null;
    var progressNode = null;
    if (task.children_total > 0) {
      var pct = Math.round((task.children_done / task.children_total) * 100);
      progressNode = el("div", { class: "ngp-progress" }, el("div", { class: "ngp-progress-fill", style: "width:" + pct + "%" }));
    }
    var pluginBadges = [];
    Object.keys(state.plugins).forEach(function (pname) {
      var p = state.plugins[pname];
      if (p && typeof p.renderBadge === "function") {
        var bNode = p.renderBadge(task, caps);
        if (bNode) pluginBadges.push(bNode);
      }
    });
    var cardAttrs = {
      class: "ngp-card ngp-task-card",
      draggable: "true",
      "data-task-card": task.task_id
    };
    if (task.is_stale) cardAttrs["data-stale"] = "true";
    return el(
      "article",
      cardAttrs,
      el(
        "div",
        { class: "ngp-card-header" },
        el("span", { class: "ngp-task-id", text: task.task_id }),
        el("span", { class: "ngp-row", style: "gap:6px;" }, ageNode, el("span", { class: "ngp-badge", text: tEnum("status", task.status) }))
      ),
      el("div", { class: "ngp-task-title", text: task.title }),
      el("div", { class: "ngp-card-meta" }, badges, pluginBadges),
      progressNode
    );
  }

  var _CLOSED_BL_STATUSES = { promoted: true, completed: true, archived: true, closed: true, cancelled: true, rejected: true, pruned: true };

  function getAllowedTargets(kind, fromCol) {
    var wf = (state.snapshot && state.snapshot.ui_capabilities && state.snapshot.ui_capabilities.workflow) || {};
    if (kind === "hypothesis") {
      var ht = wf.hypothesis_transitions || {};
      return Array.isArray(ht[fromCol || "discovery"]) ? ht[fromCol || "discovery"] : ["ready", "cancelled"];
    }
    var tt = wf.task_transitions || {};
    return Array.isArray(tt[fromCol]) ? tt[fromCol] : ["discovery", "ready", "in_progress", "waiting_human", "verify", "done", "cancelled"];
  }

  function formatTargetLabels(targets) {
    if (!targets || !targets.length) return "—";
    return targets.map(function (cid) { return t("col." + cid); }).join(", ");
  }

  function applyDragVisualHints(kind, fromCol, caps) {
    var allowed = getAllowedTargets(kind, fromCol);
    var canCancel = allowed.indexOf("cancelled") !== -1;
    var canDone = kind === "task" && allowed.indexOf("done") !== -1 && fromCol !== "done";
    var dock = document.getElementById("quick-drop-dock");
    var dropCancel = document.getElementById("drop-cancel");
    var dropDone = document.getElementById("drop-done");
    var cancelLbl = document.getElementById("drop-cancel-label");
    document.querySelectorAll(".ngp-lane-drop-banner, .ngp-done-split-zones").forEach(function (node) {
      if (node.parentNode) node.parentNode.removeChild(node);
    });
    document.querySelectorAll("[data-lane]").forEach(function (lane) {
      var colId = lane.getAttribute("data-lane");
      if (colId === fromCol) {
        lane.removeAttribute("data-drop-hint");
        return;
      }
      if (colId === "done") {
        var bodyEl = lane.querySelector(".ngp-lane-body");
        if (canDone && canCancel) {
          lane.setAttribute("data-drop-hint", "allowed");
          if (bodyEl) {
            var split = el("div", { class: "ngp-done-split-zones" });
            var compHint = el("div", { class: "ngp-done-complete-hint", text: t("lane.drop_to_complete") });
            var cancelZone = el("div", {
              class: "ngp-done-cancel-drop",
              id: "done-cancel-subzone",
              "data-done-cancel-zone": "true",
              text: t("dock.cancel")
            });
            cancelZone.addEventListener("dragover", function (ev) {
              ev.preventDefault();
              ev.stopPropagation();
              cancelZone.setAttribute("data-drop", "valid");
              lane.removeAttribute("data-drop");
            });
            cancelZone.addEventListener("dragleave", function () {
              cancelZone.removeAttribute("data-drop");
            });
            cancelZone.addEventListener("drop", function (ev) {
              ev.preventDefault();
              ev.stopPropagation();
              var itemId = (ev.dataTransfer && ev.dataTransfer.getData("text/plain")) || state.draggingTaskId;
              clearDragVisualHints();
              if (!itemId) return;
              attemptMoveTask(itemId, "cancelled", false);
            });
            split.appendChild(compHint);
            split.appendChild(cancelZone);
            bodyEl.insertBefore(split, bodyEl.firstChild);
          }
          return;
        }
        if (canDone) {
          lane.setAttribute("data-drop-hint", "allowed");
          return;
        }
        if (canCancel) {
          lane.setAttribute("data-drop-hint", "cancel");
          if (bodyEl) {
            var banner = el("div", {
              class: "ngp-lane-drop-banner",
              text: t(kind === "hypothesis" ? "lane.drop_to_reject_hyp" : "lane.drop_to_cancel")
            });
            bodyEl.insertBefore(banner, bodyEl.firstChild);
          }
          return;
        }
        lane.setAttribute("data-drop-hint", "blocked");
        return;
      }
      var locked = kind === "task" && colId === "in_progress" && caps && !caps.can_dispatch_autonomous && caps.dnd_execution_policy === "require_autonomous";
      var ok = !locked && allowed.indexOf(colId) !== -1;
      lane.setAttribute("data-drop-hint", ok ? "allowed" : "blocked");
    });
    if (dropCancel) dropCancel.hidden = !canCancel;
    if (dropDone) dropDone.hidden = !canDone;
    if (cancelLbl) cancelLbl.textContent = t(kind === "hypothesis" ? "dock.cancel_hyp" : "dock.cancel");
    if (dock) dock.hidden = !(canCancel || canDone);
  }

  function clearDragVisualHints() {
    state.draggingTaskId = "";
    state.draggingKind = "";
    state.draggingFromCol = "";
    var dock = document.getElementById("quick-drop-dock");
    if (dock) dock.hidden = true;
    var dropCancel = document.getElementById("drop-cancel");
    var dropDone = document.getElementById("drop-done");
    if (dropCancel) dropCancel.hidden = false;
    if (dropDone) dropDone.hidden = false;
    var cancelLbl = document.getElementById("drop-cancel-label");
    if (cancelLbl) cancelLbl.textContent = t("dock.cancel");
    document.querySelectorAll(".ngp-lane-drop-banner, .ngp-done-split-zones").forEach(function (node) {
      if (node.parentNode) node.parentNode.removeChild(node);
    });
    document.querySelectorAll("[data-lane]").forEach(function (ln) {
      ln.removeAttribute("data-drop");
      ln.removeAttribute("data-drop-hint");
    });
    document.querySelectorAll("[data-drop]").forEach(function (node) { node.removeAttribute("data-drop"); });
  }

  function activeKanbanHypotheses() {
    var raw = (state.snapshot && state.snapshot.backlog_items) || [];
    if (state.typeFilter === "bugs" || state.staleOnly) return [];
    var q = String(state.search || "").trim().toLowerCase();
    return raw.filter(function (it) {
      var st = String(it.status || "").toLowerCase();
      if (_CLOSED_BL_STATUSES[st] || it.promoted_task_id) return false;
      if (q) {
        var hay = (String(it.item_id || "") + " " + String(it.title || "") + " " + String(it.hypothesis || "") + " " + String(it.service_id || "")).toLowerCase();
        if (hay.indexOf(q) === -1) return false;
      }
      return true;
    }).sort(function (a, b) {
      return String(b.updated_at || "").localeCompare(String(a.updated_at || ""));
    });
  }

  function buildHypothesisCardNode(item) {
    var badges = [el("span", { class: "ngp-badge ngp-badge-warning", text: t("badge.bl_hypothesis") })];
    var lc = item.last_command;
    if (lc) {
      var cst = String(lc.status || "").toUpperCase();
      if (cst === "RUNNING") {
        badges.push(el("span", { class: "ngp-badge ngp-badge-policy", text: t("runner.running") }));
      } else if (cst === "PENDING" || cst === "DISPATCHED") {
        badges.push(el("span", { class: "ngp-badge ngp-badge-warning", text: t("badge.pickup_waiting") }));
      }
    }
    var ageNode = item.age_days != null ? el("span", { class: "ngp-age-pill", text: t("badge.age", { n: item.age_days }) }) : null;
    return el(
      "article",
      { class: "ngp-card ngp-task-card ngp-hyp-card", draggable: "true", "data-bl-card": item.item_id },
      el(
        "div",
        { class: "ngp-card-header" },
        el("span", { class: "ngp-task-id", text: item.item_id }),
        el("span", { class: "ngp-row", style: "gap:6px;" }, ageNode, el("span", { class: "ngp-badge", text: tEnum("status", item.status) }))
      ),
      el("div", { class: "ngp-task-title", text: item.title }),
      el("div", { class: "ngp-card-meta" }, badges)
    );
  }

  function wireCardAndLaneEvents(container, caps) {
    container.querySelectorAll("[data-bl-card]").forEach(function (card) {
      var blId = card.getAttribute("data-bl-card");
      card.addEventListener("click", function () {
        var items = (state.snapshot && state.snapshot.backlog_items) || [];
        var item = items.find(function (x) { return x.item_id === blId; });
        if (item && window.NGPBoardViews && typeof window.NGPBoardViews.openHypothesisDrawer === "function") {
          window.NGPBoardViews.openHypothesisDrawer(item);
        }
      });
      card.addEventListener("dragstart", function (ev) {
        state.draggingTaskId = blId;
        state.draggingKind = "hypothesis";
        state.draggingFromCol = "discovery";
        card.setAttribute("data-dragging", "true");
        applyDragVisualHints("hypothesis", "discovery", caps);
        if (ev.dataTransfer) { ev.dataTransfer.setData("text/plain", blId); ev.dataTransfer.effectAllowed = "move"; }
      });
      card.addEventListener("dragend", function () {
        card.removeAttribute("data-dragging");
        clearDragVisualHints();
      });
    });
    container.querySelectorAll("[data-task-card]").forEach(function (card) {
      var tid = card.getAttribute("data-task-card");
      card.addEventListener("click", function () { openDrawer(tid); });
      card.addEventListener("dragstart", function (ev) {
        var tk = ((state.snapshot && state.snapshot.tasks) || []).find(function (x) { return x.task_id === tid; });
        var fromCol = tk ? tk.column : "ready";
        state.draggingTaskId = tid;
        state.draggingKind = "task";
        state.draggingFromCol = fromCol;
        card.setAttribute("data-dragging", "true");
        applyDragVisualHints("task", fromCol, caps);
        if (ev.dataTransfer) { ev.dataTransfer.setData("text/plain", tid); ev.dataTransfer.effectAllowed = "move"; }
      });
      card.addEventListener("dragend", function () {
        card.removeAttribute("data-dragging");
        clearDragVisualHints();
      });
    });

    container.querySelectorAll("[data-lane]").forEach(function (lane) {
      var colId = lane.getAttribute("data-lane");
      lane.addEventListener("dragover", function (ev) {
        ev.preventDefault();
        var kind = state.draggingKind || "task";
        var fromCol = state.draggingFromCol || "";
        if (colId === fromCol) {
          lane.setAttribute("data-drop", "origin");
          return;
        }
        var allowed = getAllowedTargets(kind, fromCol);
        var canCancel = allowed.indexOf("cancelled") !== -1;
        var canDone = kind === "task" && allowed.indexOf("done") !== -1 && fromCol !== "done";
        var locked = kind === "task" && colId === "in_progress" && caps && !caps.can_dispatch_autonomous && caps.dnd_execution_policy === "require_autonomous";
        var valid = !locked && (allowed.indexOf(colId) !== -1 || (colId === "done" && !canDone && canCancel));
        lane.setAttribute("data-drop", valid ? "valid" : "invalid");
      });
      lane.addEventListener("dragleave", function () { lane.removeAttribute("data-drop"); });
      lane.addEventListener("drop", function (ev) {
        ev.preventDefault();
        var kind = state.draggingKind || "task";
        var fromCol = state.draggingFromCol || "";
        var itemId = (ev.dataTransfer && ev.dataTransfer.getData("text/plain")) || state.draggingTaskId;
        clearDragVisualHints();
        if (!itemId) return;
        if (colId === fromCol) return;
        var allowed = getAllowedTargets(kind, fromCol);
        var canCancel = allowed.indexOf("cancelled") !== -1;
        var canDone = kind === "task" && allowed.indexOf("done") !== -1 && fromCol !== "done";
        var locked = kind === "task" && colId === "in_progress" && caps && !caps.can_dispatch_autonomous && caps.dnd_execution_policy === "require_autonomous";
        if (locked) { showToast(t("state.autonomous_locked"), "danger"); return; }
        if (colId === "done" && !canDone && canCancel) {
          if (kind === "hypothesis") attemptMoveHypothesis(itemId, "cancelled", false);
          else attemptMoveTask(itemId, "cancelled", false);
          return;
        }
        if (allowed.indexOf(colId) === -1) {
          showToast(
            t("toast.invalid_transition", {
              from: t("col." + fromCol),
              to: t("col." + colId),
              allowed: formatTargetLabels(allowed)
            }),
            "danger"
          );
          return;
        }
        if (kind === "hypothesis") attemptMoveHypothesis(itemId, colId, false);
        else attemptMoveTask(itemId, colId, false);
      });
    });
  }

  async function attemptMoveHypothesis(itemId, toTarget, allowExperiment) {
    var res = await apiPost("/api/hypotheses/" + encodeURIComponent(itemId) + "/move", {
      to_status: toTarget,
      allow_experiment: Boolean(allowExperiment)
    });
    if (res.ok) {
      if (res.data && res.data.to_status === "rejected") {
        showToast(t("toast.hypothesis_rejected", { id: itemId }), "success");
        await refreshSnapshot();
      } else {
        var newTid = (res.data && res.data.task_id) || "";
        showToast(t("toast.hypothesis_promoted", { id: itemId, tid: newTid }), "success");
        await refreshSnapshot();
        if (newTid) flashCard(newTid);
      }
      return true;
    }
    if (res.status === 422 && res.data && res.data.error === "POL_PROD_001") {
      openPolConfirmModal(itemId, toTarget, "hypothesis");
      return false;
    }
    if (res.status === 422 && res.data && res.data.error === "INVALID_WORKFLOW_TRANSITION") {
      showToast(
        t("toast.invalid_transition", {
          from: t("col.discovery"),
          to: t("col." + toTarget),
          allowed: formatTargetLabels(res.data.allowed_targets || [])
        }),
        "danger"
      );
      return false;
    }
    showToast(t("toast.blocked", { msg: (res.data && (res.data.message || res.data.error)) || ("HTTP " + res.status) }), "danger");
    return false;
  }

  async function attemptMoveTask(taskId, colOrStatus, allowExperiment) {
    var task = ((state.snapshot && state.snapshot.tasks) || []).find(function (x) { return x.task_id === taskId; });
    if (!task) return false;
    var res = await apiPost("/api/tasks/" + encodeURIComponent(taskId) + "/move", {
      to_status: colOrStatus,
      expected_version: task.version,
      allow_experiment: Boolean(allowExperiment)
    });
    if (res.ok) {
      showToast(t("toast.moved", { id: taskId, status: tEnum("status", res.data.to_status) }), "success");
      await refreshSnapshot();
      flashCard(taskId);
      if (res.data.dispatch_mode === "pickup_only" && res.data.pickup_cli) {
        openPickupModal(res.data.pickup_cli, taskId, { cmdId: res.data.command && res.data.command.cmd_id });
      }
      return true;
    }
    if (res.status === 409) { showToast(t("toast.conflict"), "danger"); await refreshSnapshot(); return false; }
    if (res.status === 422 && res.data.error === "POL_PROD_001") { openPolConfirmModal(taskId, colOrStatus, "task"); return false; }
    if (res.status === 422 && res.data.error === "INVALID_WORKFLOW_TRANSITION") {
      showToast(
        t("toast.invalid_transition", {
          from: t("col." + (res.data.from_column || task.column)),
          to: t("col." + (res.data.to_column || colOrStatus)),
          allowed: formatTargetLabels(res.data.allowed_targets || [])
        }),
        "danger"
      );
      return false;
    }
    var blockMsg = res.data.message || res.data.error || ("HTTP " + res.status);
    if (res.data && res.data.error === "BLOCKED_DEPENDENCIES" && Array.isArray(res.data.unmet_deps) && res.data.unmet_deps.length) {
      blockMsg = t("toast.blocked_deps", { ids: res.data.unmet_deps.map(function (u) { return u.task_id; }).join(", ") });
    }
    showToast(t("toast.blocked", { msg: blockMsg }), "danger");
    return false;
  }

  function renderMobileColPills(cols, tasks, hyps) {
    var container = document.getElementById("mobile-col-pills");
    if (!container) return;
    if (state.activeTab !== "kanban") { container.hidden = true; return; }
    container.hidden = false;
    var hypCount = Array.isArray(hyps) ? hyps.length : 0;
    setContent(
      container,
      cols.map(function (col) {
        var cnt = tasks.filter(function (tk) { return tk.column === col.id; }).length + (col.id === "discovery" ? hypCount : 0);
        return el("button", {
          type: "button",
          class: "ngp-toggle-chip",
          "data-jump-col": col.id,
          text: t(col.i18n_key) + " (" + cnt + ")",
          onClick: function () {
            var target = document.querySelector('[data-lane="' + col.id + '"]');
            if (target && target.scrollIntoView) target.scrollIntoView({ behavior: "smooth", inline: "start", block: "nearest" });
          }
        });
      })
    );
  }

  function renderKanbanView(root, caps) {
    var cols = visibleColumns(caps);
    var tasks = filteredTasks();
    var hyps = (!caps || caps.has_discovery !== false) ? activeKanbanHypotheses() : [];
    renderMobileColPills(cols, tasks, hyps);
    if (!((state.snapshot.tasks || []).length) && !((state.snapshot.backlog_items || []).length)) {
      var emptyDescKey = caps && caps.has_discovery === false ? "state.empty_desc_delivery" : "state.empty_desc";
      setContent(
        root,
        el(
          "div",
          { class: "ngp-empty-state" },
          el("h3", { text: t("state.empty_title") }),
          el("p", { class: "ngp-muted", text: t(emptyDescKey) }),
          el("button", {
            type: "button",
            class: "ngp-btn ngp-btn-primary",
            id: "empty-new-btn",
            text: t("btn.new"),
            onClick: openNewItemModal
          })
        )
      );
      return;
    }

    var laneNodes = cols.map(function (col) {
      var allCol = tasks.filter(function (tk) { return tk.column === col.id; });
      var colHyps = col.id === "discovery" ? hyps : [];
      var totalCount = allCol.length + colHyps.length;
      if (col.id === "done" && state.doneCollapsed) {
        return el(
          "section",
          { class: "ngp-lane ngp-lane-collapsed", "data-lane": "done" },
          el(
            "div",
            { class: "ngp-lane-header" },
            el("span", { class: "ngp-lane-title", text: t(col.i18n_key) }),
            el("span", { class: "ngp-badge", text: String(allCol.length) })
          ),
          el("button", {
            type: "button",
            class: "ngp-btn ngp-btn-sm ngp-btn-ghost",
            id: "btn-expand-done",
            "aria-label": t("btn.expand"),
            title: t("btn.expand"),
            text: "+ " + t("btn.expand"),
            onClick: function () { state.doneCollapsed = false; renderAll(); }
          })
        );
      }
      var shown = col.id === "done" ? sliceDoneTasks(allCol) : allCol;
      var hiddenCnt = Math.max(0, allCol.length - shown.length);
      var hdrAction = col.id === "done"
        ? el("button", {
            type: "button",
            class: "ngp-btn ngp-btn-sm ngp-btn-ghost",
            id: "btn-collapse-done",
            "aria-label": t("btn.collapse_done"),
            title: t("btn.collapse_done"),
            style: "min-height:24px;min-width:24px;width:24px;padding:0;",
            text: "–",
            onClick: function () { state.doneCollapsed = true; renderAll(); }
          })
        : null;
      var hypNodes = colHyps.map(buildHypothesisCardNode);
      var taskNodes = shown.map(function (tk) { return buildCardNode(tk, caps); });
      var bodyNodes = (hypNodes.length || taskNodes.length)
        ? hypNodes.concat(taskNodes)
        : [el("div", { class: "ngp-lane-empty", text: t("lane.empty") })];
      var moreBtn = (col.id === "done" && hiddenCnt > 0)
        ? el("button", {
            type: "button",
            class: "ngp-btn ngp-btn-sm ngp-btn-ghost",
            id: "btn-done-more",
            style: "width:100%;",
            text: t("btn.show_more", { n: Math.min(20, hiddenCnt) }) + " · " + t("lane.hidden_count", { n: hiddenCnt }),
            onClick: function () { state.doneLimit += 20; renderAll(); }
          })
        : null;
      return el(
        "section",
        { class: "ngp-lane", "data-lane": col.id },
        el(
          "div",
          { class: "ngp-lane-header" },
          el(
            "span",
            { class: "ngp-lane-title" },
            t(col.i18n_key) + " ",
            el("span", { class: "ngp-muted ngp-mono", style: "font-size:11px;", text: col.phase_hint })
          ),
          el("span", { class: "ngp-lane-actions" }, el("span", { class: "ngp-badge ngp-tabular", text: String(totalCount) }), hdrAction)
        ),
        el("div", { class: "ngp-lane-body" }, bodyNodes, moreBtn)
      );
    });

    setContent(root, el("div", { class: "ngp-board-scroll" }, laneNodes));
    wireCardAndLaneEvents(root, caps);
  }

  function renderBoardOnly() {
    var root = document.getElementById("board-root");
    if (!root || !state.snapshot) return;
    captureCardPositions();
    var caps = state.snapshot.ui_capabilities || {};
    var views = window.NGPBoardViews;
    if (state.activeTab === "kanban") renderKanbanView(root, caps);
    else if (state.activeTab === "epics" && views) views.renderEpicsView(root, caps);
    else if (state.activeTab === "discovery" && views) views.renderDiscoveryView(root);
    else if (state.activeTab === "ops" && views) views.renderOpsView(root);
    else if (state.activeTab === "events" && views) views.renderEventsView(root);
    playFlipAnimations();
    if (state.highlightId) {
      var hEl = document.querySelector('[data-task-card="' + state.highlightId + '"], [data-bl-card="' + state.highlightId + '"]');
      if (hEl) hEl.classList.add("ngp-card-flash");
    }
  }

  function renderAll() {
    renderHeader();
    renderBanners();
    renderToolbar();
    var root = document.getElementById("board-root");
    if (!root) return;
    if (state.loading) {
      setContent(
        root,
        el("div", { class: "ngp-board-scroll" }, [1, 2, 3, 4].map(function () { return el("div", { class: "ngp-skeleton" }); }))
      );
      return;
    }
    if (state.error) {
      setContent(
        root,
        el(
          "div",
          { class: "ngp-empty-state" },
          el("h3", { text: t("state.error_title") }),
          el("p", { class: "ngp-muted", text: state.error }),
          el("button", {
            type: "button",
            class: "ngp-btn ngp-btn-primary",
            id: "err-retry-btn",
            text: t("btn.retry"),
            onClick: refreshSnapshot
          })
        )
      );
      return;
    }
    renderBoardOnly();
    var drBd = document.getElementById("drawer-backdrop");
    if (state.selectedTaskId && drBd && !drBd.hidden && state.snapshot && Array.isArray(state.snapshot.tasks)) {
      var openTk = state.snapshot.tasks.find(function (x) { return x.task_id === state.selectedTaskId; });
      if (openTk) {
        var stEl = document.getElementById("dr-meta-status");
        if (stEl) stEl.textContent = tEnum("status", openTk.status);
        var verEl = document.getElementById("dr-meta-ver");
        if (verEl) verEl.textContent = "v" + openTk.version;
      }
    }
  }

  function openDetailDrawer(id, title, obj, footerNodes, onBind) {
    if (window.NGPBoardViews) window.NGPBoardViews.openDetailDrawer(id, title, obj, footerNodes, onBind);
  }

  function buildDrawerTextSection(headingKey, textVal) {
    if (!textVal) return null;
    return el(
      "section",
      null,
      el("h3", { style: "margin:0 0 8px;font-size:0.85rem;", text: t(headingKey) }),
      el("div", { class: "ngp-md-preview", text: textVal })
    );
  }

  function buildKvCell(labelKey, valText, valId) {
    var valAttrs = { class: "ngp-kv-val", text: valText };
    if (valId) valAttrs.id = valId;
    return el("div", null, el("div", { class: "ngp-kv-label", text: t(labelKey) }), el("div", valAttrs));
  }

  async function openDrawer(taskId) {
    var task = ((state.snapshot && state.snapshot.tasks) || []).find(function (x) { return x.task_id === taskId; });
    if (!task) return;
    state.selectedTaskId = taskId;
    document.getElementById("drawer-id").textContent = task.task_id;
    document.getElementById("drawer-title").textContent = task.title;
    var body = document.getElementById("drawer-body");
    var evs = (state.snapshot.recent_events || []).filter(function (e) { return e.task_id === taskId; }).slice(0, 12);

    var allowedActs = getAllowedTargets("task", task.column);
    var canMarkDone = allowedActs.indexOf("done") !== -1 && task.column !== "done";
    var canArchive = task.column === "done";
    var canCancel = allowedActs.indexOf("cancelled") !== -1;

    var pluginSlot = el("div", { id: "drawer-plugin-slot" });
    var copyPromptBtn = el("button", {
      type: "button",
      class: "ngp-btn ngp-btn-sm ngp-btn-ghost",
      id: "dr-act-copy-prompt",
      text: t("btn.copy_prompt"),
      onClick: async function () {
        var prRes = await apiPost("/api/prompt-preview", { task_id: taskId, language: currentLang() });
        if (prRes.ok && prRes.data && prRes.data.prompt) {
          await copyToClipboard(prRes.data.prompt);
          copyPromptBtn.textContent = t("btn.copied");
          showToast(t("btn.copied"), "success");
        } else {
          showToast((prRes.data && prRes.data.message) || "Error", "danger");
        }
      }
    });

    var evNodes = evs.length
      ? evs.map(function (e) {
          return el(
            "div",
            { class: "ngp-event-item" },
            el("span", { text: (e.from_status ? tEnum("status", e.from_status) : "—") + " → " + tEnum("status", e.to_status) + " (" + tEnum("channel", e.actor_source) + ")" }),
            el("span", { class: "ngp-muted", text: e.created_at })
          );
        })
      : [el("div", { class: "ngp-muted", style: "font-size:0.75rem;", text: t("drawer.no_events") })];

    setContent(body, [
      el(
        "section",
        null,
        el("h3", { style: "margin:0 0 8px;font-size:0.85rem;", text: t("drawer.actions") }),
        el(
          "div",
          { class: "ngp-row", style: "gap:8px;flex-wrap:wrap;" },
          canMarkDone
            ? el("button", {
                type: "button",
                class: "ngp-btn ngp-btn-sm ngp-btn-primary",
                id: "dr-act-done",
                text: t("btn.mark_done"),
                onClick: async function () { if (await attemptMoveTask(taskId, "completed", false)) closeDrawer(); }
              })
            : null,
          copyPromptBtn,
          canArchive
            ? el("button", {
                type: "button",
                class: "ngp-btn ngp-btn-sm ngp-btn-ghost",
                id: "dr-act-archive",
                text: t("btn.archive"),
                onClick: async function () { if (await attemptMoveTask(taskId, "archived", false)) closeDrawer(); }
              })
            : null,
          canCancel
            ? el("button", {
                type: "button",
                class: "ngp-btn ngp-btn-sm ngp-btn-danger",
                id: "dr-act-cancel",
                text: t("btn.cancel_task"),
                onClick: async function () { if (await attemptMoveTask(taskId, "cancelled", false)) closeDrawer(); }
              })
            : null
        )
      ),
      buildDrawerTextSection("drawer.description", task.description),
      buildDrawerTextSection("drawer.constraints", task.constraints_text),
      buildDrawerTextSection("drawer.ac", task.acceptance_criteria),
      el(
        "section",
        null,
        el("h3", { style: "margin:0 0 8px;font-size:0.85rem;", text: t("drawer.meta") }),
        el(
          "div",
          { class: "ngp-kv-grid" },
          buildKvCell("drawer.status", tEnum("status", task.status), "dr-meta-status"),
          buildKvCell("drawer.age", t("badge.age", { n: task.age_days || 0 })),
          buildKvCell("drawer.phase", t("drawer.phase_val", { n: task.current_phase })),
          buildKvCell("drawer.track", tEnum("track", task.track)),
          buildKvCell("drawer.version", "v" + task.version, "dr-meta-ver"),
          buildKvCell("drawer.owner", task.accountable_human || "—"),
          buildKvCell("drawer.branch", task.branch_name || "—"),
          buildKvCell("drawer.deps", (task.depends_on || []).join(", ") || "—")
        )
      ),
      pluginSlot,
      el(
        "section",
        null,
        el("h3", { style: "margin:0 0 8px;font-size:0.85rem;", text: t("drawer.specs") }),
        el("div", { id: "drawer-artifact", class: "ngp-md-preview", text: task.spec_path ? t("drawer.artifact_loading") : t("drawer.no_artifacts") })
      ),
      el(
        "section",
        null,
        el("h3", { style: "margin:0 0 8px;font-size:0.85rem;", text: t("drawer.events") }),
        el("div", null, evNodes)
      )
    ]);

    Object.keys(state.plugins).forEach(function (pname) {
      var p = state.plugins[pname];
      if (p && typeof p.renderDrawerSection === "function") {
        var sec = document.createElement("section");
        pluginSlot.appendChild(sec);
        p.renderDrawerSection(sec, task, state.snapshot.ui_capabilities || {});
      }
    });
    document.getElementById("drawer-backdrop").hidden = false;

    if (task.spec_path) {
      var artEl = document.getElementById("drawer-artifact");
      try {
        var art = await apiGet("/api/artifact?path=" + encodeURIComponent(task.spec_path));
        if (artEl && state.selectedTaskId === taskId) artEl.textContent = art.content || "";
      } catch (err) {
        if (artEl && state.selectedTaskId === taskId) artEl.textContent = t("drawer.artifact_error") + " (" + err.message + ")";
      }
    }
  }

  function closeDrawer() {
    state.selectedTaskId = "";
    document.getElementById("drawer-backdrop").hidden = true;
    Object.keys(state.plugins).forEach(function (pname) {
      var p = state.plugins[pname];
      if (p && typeof p.onDrawerClose === "function") p.onDrawerClose();
    });
  }

  function showModal(content, onBind, opts) {
    var wide = false;
    var closeOnBackdrop = true;
    if (typeof opts === "boolean") {
      wide = opts;
    } else if (opts && typeof opts === "object") {
      wide = Boolean(opts.wide);
      if (opts.closeOnBackdrop === false) closeOnBackdrop = false;
    }
    state.modalCloseOnBackdrop = closeOnBackdrop;
    var backdrop = document.getElementById("modal-backdrop");
    var panel = document.getElementById("modal-panel");
    panel.className = "ngp-modal" + (wide ? " ngp-modal-wide" : "");
    setContent(panel, content);
    backdrop.hidden = false;
    if (onBind) onBind(panel, closeModal);
  }
  function closeModal() {
    state.modalCloseOnBackdrop = true;
    document.getElementById("modal-backdrop").hidden = true;
  }

  function openConfigModal() { if (window.NGPBoardModals) window.NGPBoardModals.openConfigModal(); }
  function openAuditModal() { if (window.NGPBoardModals) window.NGPBoardModals.openAuditModal(); }
  function openNewItemModal() { if (window.NGPBoardModals) window.NGPBoardModals.openNewItemModal(); }
  function openPolConfirmModal(taskId, colOrStatus, kind) { if (window.NGPBoardModals) window.NGPBoardModals.openPolConfirmModal(taskId, colOrStatus, kind); }
  function openPickupModal(pickupCli, taskId, opts) { if (window.NGPBoardModals) window.NGPBoardModals.openPickupModal(pickupCli, taskId, opts); }

  async function refreshSnapshot() {
    try {
      var snap = await apiGet("/api/snapshot");
      var firstLoad = !state.snapshot;
      state.snapshot = snap;
      state.loading = false;
      state.error = "";
      if (firstLoad && snap.ui_capabilities) {
        if (I18N) I18N.init(snap.ui_capabilities.language);
        if (snap.ui_capabilities.lifecycle_scope === "pslc") state.activeTab = "ops";
      }
      renderAll();
    } catch (err) {
      state.loading = false;
      state.error = err.message || String(err);
      renderAll();
    }
  }

  function connectSse() {
    if (!window.EventSource) return;
    var es = new EventSource("/api/events");
    es.onopen = function () { state.sseOnline = true; renderHeader(); };
    es.addEventListener("snapshot", function (ev) {
      try {
        var snap = JSON.parse(ev.data);
        var firstLoad = !state.snapshot;
        state.snapshot = snap;
        state.loading = false;
        state.error = "";
        state.sseOnline = true;
        if (firstLoad && snap.ui_capabilities) {
          if (I18N) I18N.init(snap.ui_capabilities.language);
          if (snap.ui_capabilities.lifecycle_scope === "pslc") state.activeTab = "ops";
        }
        renderAll();
        Object.keys(state.plugins).forEach(function (pname) {
          var p = state.plugins[pname];
          if (p && typeof p.onSseEvent === "function") p.onSseEvent(snap);
        });
      } catch (err) {
        if (window.console && typeof window.console.warn === "function") {
          window.console.warn("Failed to process SSE snapshot event:", err);
        }
      }
    });
    es.onerror = function () { state.sseOnline = false; renderHeader(); };
  }

  // Wire static header controls & Quick Drop Dock
  document.getElementById("logo-home").addEventListener("click", function (ev) { ev.preventDefault(); state.activeTab = "kanban"; renderAll(); });
  document.getElementById("btn-new").addEventListener("click", openNewItemModal);
  document.getElementById("btn-audit").addEventListener("click", openAuditModal);
  document.getElementById("btn-config").addEventListener("click", openConfigModal);
  document.getElementById("btn-theme").addEventListener("click", function () {
    var cur = document.documentElement.getAttribute("data-theme") || "dark";
    applyTheme(cur === "dark" ? "light" : "dark");
  });
  function switchLang(lang) {
    if (!I18N) return;
    I18N.setLang(lang);
    renderAll();
    if (state.selectedTaskId && state.snapshot && Array.isArray(state.snapshot.tasks)) {
      var openTask = state.snapshot.tasks.find(function (x) { return x.task_id === state.selectedTaskId; });
      if (openTask) openDrawer(openTask.task_id);
    }
  }
  document.getElementById("lang-en").addEventListener("click", function () { switchLang("en"); });
  document.getElementById("lang-ru").addEventListener("click", function () { switchLang("ru"); });
  document.getElementById("drawer-close").addEventListener("click", closeDrawer);
  document.getElementById("drawer-backdrop").addEventListener("click", function (ev) { if (ev.target === ev.currentTarget) closeDrawer(); });
  document.getElementById("modal-backdrop").addEventListener("click", function (ev) {
    if (ev.target === ev.currentTarget && state.modalCloseOnBackdrop !== false) closeModal();
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    var modalBd = document.getElementById("modal-backdrop");
    if (modalBd && !modalBd.hidden) { closeModal(); return; }
    var drawerBd = document.getElementById("drawer-backdrop");
    if (drawerBd && !drawerBd.hidden) closeDrawer();
  });

  document.querySelectorAll("[data-quick-drop]").forEach(function (zone) {
    zone.addEventListener("dragover", function (ev) { ev.preventDefault(); zone.setAttribute("data-drop", "valid"); });
    zone.addEventListener("dragleave", function () { zone.removeAttribute("data-drop"); });
    zone.addEventListener("drop", function (ev) {
      ev.preventDefault();
      var kind = state.draggingKind || "task";
      var fromCol = state.draggingFromCol || "";
      var tgt = zone.getAttribute("data-quick-drop");
      var itemId = (ev.dataTransfer && ev.dataTransfer.getData("text/plain")) || state.draggingTaskId;
      clearDragVisualHints();
      if (!itemId) return;
      var allowed = getAllowedTargets(kind, fromCol);
      var reqKey = tgt === "cancelled" ? "cancelled" : "done";
      if (allowed.indexOf(reqKey) === -1) return;
      if (kind === "hypothesis") attemptMoveHypothesis(itemId, tgt, false);
      else attemptMoveTask(itemId, tgt, false);
    });
  });

  window.NGPBoard = {
    registerPlugin: registerPlugin,
    getState: function () { return state; },
    apiGet: apiGet,
    apiPost: apiPost,
    t: t,
    tEnum: tEnum,
    esc: esc,
    currentLang: currentLang,
    el: el,
    setContent: setContent,
    copyToClipboard: copyToClipboard,
    openDrawer: openDrawer,
    closeDrawer: closeDrawer,
    openPickupModal: openPickupModal,
    showModal: showModal,
    closeModal: closeModal,
    attemptMoveTask: attemptMoveTask,
    attemptMoveHypothesis: attemptMoveHypothesis,
    buildCardNode: buildCardNode,
    flashCard: flashCard,
    renderAll: renderAll,
    refresh: refreshSnapshot,
    showToast: showToast
  };

  if (I18N) I18N.init("en");
  var savedTheme = readStorage("ngp_board_theme", "dark");
  applyTheme(savedTheme === "light" ? "light" : "dark");
  renderAll();
  refreshSnapshot().then(connectSse);
})();
