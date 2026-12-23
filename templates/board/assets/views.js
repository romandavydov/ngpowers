(function () {
  "use strict";

  function openDetailDrawer(id, title, obj, footerNodes, onBind) {
    var api = window.NGPBoard;
    if (!api) return;
    var el = api.el;
    var state = api.getState();
    var tEnum = api.tEnum;
    var currentLang = api.currentLang;
    state.selectedTaskId = id;
    document.getElementById("drawer-id").textContent = id;
    document.getElementById("drawer-title").textContent = title;
    var rows = Object.keys(obj || {}).map(function (k) {
      var raw = obj[k];
      var valStr;
      if (typeof raw === "boolean") valStr = currentLang() === "ru" ? (raw ? "Да" : "Нет") : (raw ? "Yes" : "No");
      else if (k === "status") {
        var stTry = tEnum("status", raw);
        valStr = stTry === String(raw) ? tEnum("ops_st", raw) : stTry;
      }
      else if (k === "quadrant") valStr = tEnum("quadrant", raw);
      else if (k === "severity" || k === "criticality") valStr = tEnum("sev", raw);
      else if (k === "lifecycle_stage") valStr = tEnum("stage", raw);
      else if (k === "orr_status") valStr = tEnum("ops_st", raw);
      else if (k === "env") valStr = tEnum("env", raw);
      else if (k === "category") valStr = tEnum("cat", raw);
      else if (k === "tier") valStr = tEnum("tier", raw);
      else if (k === "track") valStr = tEnum("track", raw);
      else if (raw === null || raw === undefined || raw === "") valStr = "—";
      else valStr = JSON.stringify(raw).replace(/^"|"$/g, "");
      return el("div", null, el("div", { class: "ngp-kv-label", text: tEnum("field", k) }), el("div", { class: "ngp-kv-val", text: valStr }));
    });
    var bodyEl = document.getElementById("drawer-body");
    api.setContent(bodyEl, [el("div", { class: "ngp-kv-grid" }, rows), footerNodes || null]);
    if (typeof onBind === "function") onBind(bodyEl);
    document.getElementById("drawer-backdrop").hidden = false;
  }

  function renderEpicsView(root, caps) {
    var api = window.NGPBoard;
    if (!api) return;
    var el = api.el;
    var state = api.getState();
    var t = api.t;
    var tEnum = api.tEnum;
    var tasks = state.snapshot.tasks || [];
    var epics = tasks.filter(function (tk) { return tk.item_type === "epic"; });

    var epicNodes = epics.length
      ? epics.map(function (ep) {
          var children = tasks.filter(function (tk) { return tk.parent_id === ep.task_id; });
          var isOpen = state.expandedEpics[ep.task_id] !== false;
          var pct = children.length ? Math.round((ep.children_done / children.length) * 100) : 0;
          return el(
            "div",
            { class: "epic-card" },
            el(
              "button",
              {
                type: "button",
                class: "epic-hdr",
                "data-epic-toggle": ep.task_id,
                onClick: function () {
                  state.expandedEpics[ep.task_id] = state.expandedEpics[ep.task_id] === false;
                  api.renderAll();
                }
              },
              el(
                "div",
                { style: "min-width:0;flex:1;" },
                el("div", { class: "ngp-task-id" }, ep.task_id + " · ", el("span", { class: "ngp-badge", text: tEnum("status", ep.status) })),
                el("div", { style: "font-weight:700;margin-top:4px;", text: ep.title }),
                el("div", { class: "ngp-progress", style: "max-width:260px;" }, el("div", { class: "ngp-progress-fill", style: "width:" + pct + "%" }))
              ),
              el("span", { class: "ngp-badge ngp-tabular", text: ep.children_done + "/" + children.length + " " + (isOpen ? "▾" : "▸") })
            ),
            isOpen
              ? el(
                  "div",
                  { class: "epic-body" },
                  el(
                    "div",
                    { class: "epic-child-grid" },
                    children.length
                      ? children.map(function (c) { return api.buildCardNode(c, caps); })
                      : el("div", { class: "ngp-muted", style: "font-size:0.75rem;padding-top:12px;", text: t("epics.no_subtasks") })
                  )
                )
              : null
          );
        })
      : [el("div", { class: "ngp-explainer", text: t("epics.empty") })];

    var standalone = tasks.filter(function (tk) { return tk.item_type !== "epic" && !tk.parent_id; });
    var activeSt = standalone.filter(function (tk) { return tk.column !== "done"; });
    var doneSt = standalone.filter(function (tk) { return tk.column === "done"; });
    var shownSt = state.showStandaloneDone ? standalone : activeSt;

    var standaloneNode = el(
      "div",
      { class: "epic-card" },
      el(
        "div",
        { class: "epic-hdr", style: "cursor:default;" },
        el("strong", { text: t("epics.standalone") }),
        el(
          "span",
          { class: "ngp-row", style: "gap:8px;" },
          el("span", { class: "ngp-badge ngp-tabular", text: t("epics.active_count", { n: activeSt.length }) }),
          el("button", {
            type: "button",
            class: "ngp-toggle-chip",
            id: "btn-st-done",
            "data-active": state.showStandaloneDone ? "true" : "false",
            text: t(state.showStandaloneDone ? "epics.hide_completed" : "epics.show_completed", { n: doneSt.length }),
            onClick: function () { state.showStandaloneDone = !state.showStandaloneDone; api.renderAll(); }
          })
        )
      ),
      el(
        "div",
        { class: "epic-body" },
        el(
          "div",
          { class: "epic-child-grid" },
          shownSt.length
            ? shownSt.slice(0, 60).map(function (c) { return api.buildCardNode(c, caps); })
            : el("div", { class: "ngp-muted", style: "font-size:0.75rem;padding-top:12px;", text: "—" })
        )
      )
    );

    api.setContent(root, epicNodes.concat([standaloneNode]));
    root.querySelectorAll("[data-task-card]").forEach(function (card) {
      card.addEventListener("click", function () { api.openDrawer(card.getAttribute("data-task-card")); });
    });
  }

  function openHypothesisDrawer(item) {
    var api = window.NGPBoard;
    if (!api || !item) return;
    var el = api.el;
    var t = api.t;
    var tEnum = api.tEnum;
    var lc = item.last_command || null;
    var lcStatus = lc ? String(lc.status || "").toUpperCase() : "";
    var lcActive = lcStatus === "PENDING" || lcStatus === "DISPATCHED" || lcStatus === "RUNNING";
    var cmdNode = (lc && lc.cmd_id)
      ? el(
          "div",
          { class: "ngp-panel", style: "padding:12px;margin-top:12px;", id: "bl-cmd-panel" },
          el(
            "div",
            { class: "ngp-row", style: "justify-content:space-between;margin-bottom:6px;gap:6px;flex-wrap:wrap;" },
            el("h4", { style: "margin:0;font-size:0.82rem;", text: t("drawer.active_cmd") }),
            el("span", { class: "ngp-badge ngp-mono", text: lc.cmd_id + " · " + tEnum("cmd_type", lc.command_type) + " · " + tEnum("cmd_st", lc.status) })
          ),
          el(
            "div",
            { class: "ngp-row", style: "gap:8px;flex-wrap:wrap;" },
            el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", id: "bl-cmd-copy-prompt", text: t("btn.copy_chat_prompt") }),
            el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "bl-cmd-copy-cli", text: t("btn.copy") }),
            lcActive ? el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-danger", id: "bl-cmd-stop", text: t("btn.dismiss_cmd") }) : null
          )
        )
      : null;

    var canApprove = item.status !== "approved" && item.status !== "promoted";
    var canPromote = item.status === "approved" && !item.promoted_task_id;
    var footerNodes = [
      cmdNode,
      el(
        "div",
        { class: "ngp-row", style: "gap:8px;margin-top:12px;flex-wrap:wrap;" },
        el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "bl-send-po", text: t("runner.send_po") }),
        el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "bl-copy-prompt", text: t("btn.copy_prompt") }),
        canApprove ? el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", id: "bl-approve-btn", text: t("runner.approve_promote") }) : null,
        canPromote ? el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", id: "bl-promote-btn", text: t("btn.promote_to_task") }) : null
      )
    ];

    async function fetchOrCompilePrompt() {
      if (lc && lc.cmd_id) {
        try {
          var logRes = await api.apiGet("/api/commands/" + encodeURIComponent(lc.cmd_id) + "/logs?offset=0");
          if (logRes && logRes.content && String(logRes.content).trim()) {
            return String(logRes.content);
          }
        } catch (err) {
          if (window.console && typeof window.console.debug === "function") {
            window.console.debug("Failed to load command logs, falling back to prompt preview:", err);
          }
        }
      }
      var prRes = await api.apiPost("/api/prompt-preview", {
        kind: "hypothesis",
        backlog_item_id: item.item_id,
        title: item.title,
        description: item.hypothesis || "",
        service_id: item.service_id || "",
        constraints_text: item.out_of_scope || "",
        acceptance_criteria: item.target_kpi || "",
        language: api.currentLang()
      });
      return (prRes.ok && prRes.data && prRes.data.prompt) ? String(prRes.data.prompt) : "";
    }

    openDetailDrawer(item.item_id, item.title, item, footerNodes, function (bodyEl) {
      var cmdCopyPrompt = bodyEl.querySelector("#bl-cmd-copy-prompt");
      if (cmdCopyPrompt) {
        cmdCopyPrompt.addEventListener("click", async function () {
          var text = await fetchOrCompilePrompt();
          if (text) {
            await api.copyToClipboard(text);
            cmdCopyPrompt.textContent = t("btn.copied");
            api.showToast(t("btn.copied"), "success");
          }
        });
      }
      var cmdCopyCli = bodyEl.querySelector("#bl-cmd-copy-cli");
      if (cmdCopyCli && lc && lc.cmd_id) {
        cmdCopyCli.addEventListener("click", async function () {
          var cli = "ngpowers board pickup " + lc.cmd_id;
          await api.copyToClipboard(cli);
          cmdCopyCli.textContent = t("btn.copied");
          api.showToast(cli, "success");
        });
      }
      var cmdStop = bodyEl.querySelector("#bl-cmd-stop");
      if (cmdStop && lc && lc.cmd_id) {
        cmdStop.addEventListener("click", async function () {
          cmdStop.disabled = true;
          var sRes = await api.apiPost("/api/commands/" + encodeURIComponent(lc.cmd_id) + "/stop", {});
          if (sRes.ok) {
            api.showToast(t("runner.stopped") + " (" + lc.cmd_id + ")", "success");
            await api.refresh();
            var freshList = (api.getState().snapshot && api.getState().snapshot.backlog_items) || [];
            var fresh = freshList.find(function (x) { return x.item_id === item.item_id; });
            if (fresh) openHypothesisDrawer(fresh);
            else api.closeDrawer();
          } else {
            cmdStop.disabled = false;
            api.showToast((sRes.data && (sRes.data.message || sRes.data.error)) || "Error", "danger");
          }
        });
      }
      var sendPoBtn = bodyEl.querySelector("#bl-send-po");
      if (sendPoBtn) {
        sendPoBtn.addEventListener("click", async function () {
          sendPoBtn.disabled = true;
          var cmdRes = await api.apiPost("/api/commands", {
            command_type: "po_refine",
            task_id: item.item_id,
            args: { note: item.hypothesis || item.title }
          });
          if (cmdRes.ok) {
            await api.refresh();
            var freshList = (api.getState().snapshot && api.getState().snapshot.backlog_items) || [];
            var fresh = freshList.find(function (x) { return x.item_id === item.item_id; });
            if (fresh) openHypothesisDrawer(fresh);
            if (cmdRes.data && cmdRes.data.pickup_cli && typeof api.openPickupModal === "function") {
              api.openPickupModal(cmdRes.data.pickup_cli, item.item_id, { cmdId: cmdRes.data.cmd_id });
            } else {
              api.showToast(t("runner.queued"), "success");
            }
          } else {
            sendPoBtn.disabled = false;
            api.showToast((cmdRes.data && (cmdRes.data.message || cmdRes.data.error)) || "Error", "danger");
          }
        });
      }
      var copyBtn = bodyEl.querySelector("#bl-copy-prompt");
      if (copyBtn) {
        copyBtn.addEventListener("click", async function () {
          var prRes = await api.apiPost("/api/prompt-preview", {
            kind: "hypothesis",
            backlog_item_id: item.item_id,
            title: item.title,
            description: item.hypothesis || "",
            service_id: item.service_id || "",
            constraints_text: item.out_of_scope || "",
            acceptance_criteria: item.target_kpi || "",
            language: api.currentLang()
          });
          if (prRes.ok && prRes.data && prRes.data.prompt) {
            await api.copyToClipboard(prRes.data.prompt);
            copyBtn.textContent = t("btn.copied");
            api.showToast(t("btn.copied"), "success");
          }
        });
      }
      var approveBtn = bodyEl.querySelector("#bl-approve-btn");
      if (approveBtn) {
        approveBtn.addEventListener("click", async function () {
          approveBtn.disabled = true;
          var res = await api.apiPost("/api/commands", { command_type: "approve_promote", task_id: item.item_id, args: { approver: "board_ui" } });
          if (res.ok) {
            api.showToast(t("toast.moved", { id: item.item_id, status: tEnum("status", "approved") }), "success");
            api.closeDrawer();
            await api.refresh();
          } else {
            approveBtn.disabled = false;
            api.showToast(t("toast.blocked", { msg: (res.data && (res.data.message || res.data.error)) || res.status }), "danger");
          }
        });
      }
      var promoteBtn = bodyEl.querySelector("#bl-promote-btn");
      if (promoteBtn) {
        promoteBtn.addEventListener("click", async function () {
          promoteBtn.disabled = true;
          var res = await api.apiPost("/api/commands", {
            command_type: "approve_promote",
            task_id: item.item_id,
            args: { approver: "board_ui", promote: true, allow_experiment: true }
          });
          if (res.ok) {
            api.showToast(t("toast.moved", { id: item.item_id, status: tEnum("status", "promoted") }), "success");
            api.closeDrawer();
            await api.refresh();
          } else {
            promoteBtn.disabled = false;
            api.showToast(t("toast.blocked", { msg: (res.data && (res.data.message || res.data.error)) || res.status }), "danger");
          }
        });
      }
    });
  }

  function renderDiscoveryView(root) {
    var api = window.NGPBoard;
    if (!api) return;
    var el = api.el;
    var state = api.getState();
    var t = api.t;
    var tEnum = api.tEnum;
    var items = state.snapshot.backlog_items || [];
    var explainer = el("div", { class: "ngp-explainer", text: t("disc.explainer") });
    if (!items.length) {
      api.setContent(root, [explainer, el("div", { class: "ngp-empty-state" }, el("p", { class: "ngp-muted", text: t("state.empty_desc") }))]);
      return;
    }
    var tableNode = el(
      "div",
      { class: "ngp-table-wrap" },
      el(
        "table",
        { class: "ngp-table" },
        el(
          "thead",
          null,
          el(
            "tr",
            null,
            el("th", { text: t("disc.col_id") }),
            el("th", { text: t("disc.col_title") }),
            el("th", { text: t("disc.col_quadrant") }),
            el("th", { text: t("disc.col_appetite") }),
            el("th", { text: t("disc.col_rice") }),
            el("th", { text: t("disc.col_wsjf") }),
            el("th", { text: t("disc.col_status") })
          )
        ),
        el(
          "tbody",
          null,
          items.map(function (it) {
            return el(
              "tr",
              {
                class: "ngp-row-click",
                "data-bl-id": it.item_id,
                onClick: function () { openHypothesisDrawer(it); }
              },
              el("td", { class: "ngp-mono", text: it.item_id }),
              el(
                "td",
                null,
                it.title,
                it.unvalidated_hypothesis ? [" ", el("span", { class: "ngp-badge ngp-badge-warning", text: t("badge.hypothesis") })] : null
              ),
              el("td", null, el("span", { class: "ngp-badge", text: tEnum("quadrant", it.quadrant) })),
              el("td", { text: it.appetite }),
              el("td", { class: "ngp-tabular", text: it.rice_score }),
              el("td", { class: "ngp-tabular", text: it.wsjf_score }),
              el("td", { text: tEnum("status", it.status) })
            );
          })
        )
      )
    );
    api.setContent(root, [explainer, tableNode]);
  }

  function renderOpsView(root) {
    var api = window.NGPBoard;
    if (!api) return;
    var el = api.el;
    var state = api.getState();
    var t = api.t;
    var tEnum = api.tEnum;
    var ps = state.snapshot.pslc_summary || {};
    var services = ps.services_list || [];
    var passports = ps.recent_passports || [];
    var incidents = ps.incidents_list || [];
    var feedback = ps.feedback_list || [];
    var subTabs = [
      { id: "services", label: t("ops.tab_services", { n: ps.services || 0 }) },
      { id: "passports", label: t("ops.tab_passports", { n: ps.change_passports || 0 }) },
      { id: "incidents", label: t("ops.tab_incidents", { n: ps.open_incidents || 0 }) },
      { id: "feedback", label: t("ops.tab_feedback", { n: ps.ops_feedback_events || 0 }) }
    ];

    var headerCols;
    var rowNodes;
    if (state.opsSubTab === "services") {
      headerCols = [t("ops.col_service"), t("ops.col_tier"), t("ops.col_owner"), t("ops.col_stage"), t("ops.col_orr")];
      rowNodes = services.length
        ? services.map(function (s) {
            return el(
              "tr",
              { class: "ngp-row-click", "data-ops-kind": "services", "data-ops-id": s.service_id, onClick: function () { openDetailDrawer(s.service_id, s.title || s.summary || s.service_id, s); } },
              el("td", { class: "ngp-mono", text: s.service_id }),
              el("td", { text: tEnum("tier", s.tier) }),
              el("td", { text: s.owner || "—" }),
              el("td", { text: tEnum("stage", s.lifecycle_stage) }),
              el("td", null, el("span", { class: "ngp-badge", text: tEnum("ops_st", s.orr_status) + " (" + s.orr_score + ")" }))
            );
          })
        : [el("tr", null, el("td", { colspan: "5", class: "ngp-muted", text: t("ops.no_services") }))];
    } else if (state.opsSubTab === "passports") {
      headerCols = [t("ops.col_passport"), t("ops.col_task"), t("ops.col_service"), t("ops.col_commit"), t("ops.col_created")];
      rowNodes = passports.length
        ? passports.map(function (p) {
            return el(
              "tr",
              { class: "ngp-row-click", "data-ops-kind": "passports", "data-ops-id": p.passport_id, onClick: function () { openDetailDrawer(p.passport_id, p.title || p.summary || p.service_id || p.passport_id, p); } },
              el("td", { class: "ngp-mono", text: p.passport_id }),
              el("td", { class: "ngp-mono", text: p.task_id }),
              el("td", { text: p.service_id }),
              el("td", { class: "ngp-mono", text: p.commit_sha || "—" }),
              el("td", { text: p.created_at })
            );
          })
        : [el("tr", null, el("td", { colspan: "5", class: "ngp-muted", text: t("ops.no_passports") }))];
    } else if (state.opsSubTab === "incidents") {
      headerCols = [t("ops.col_incident"), t("ops.col_service"), t("ops.col_severity"), t("ops.col_status"), t("ops.col_title")];
      rowNodes = incidents.length
        ? incidents.map(function (i) {
            return el(
              "tr",
              { class: "ngp-row-click", "data-ops-kind": "incidents", "data-ops-id": i.incident_id, onClick: function () { openDetailDrawer(i.incident_id, i.title || i.summary || i.service_id || i.incident_id, i); } },
              el("td", { class: "ngp-mono", text: i.incident_id }),
              el("td", { text: i.service_id }),
              el("td", { text: tEnum("sev", i.severity) }),
              el("td", { text: tEnum("ops_st", i.status) }),
              el("td", { text: i.title })
            );
          })
        : [el("tr", null, el("td", { colspan: "5", class: "ngp-muted", text: t("ops.no_incidents") }))];
    } else {
      headerCols = [t("ops.col_event"), t("ops.col_service"), t("ops.col_category"), t("ops.col_status"), t("ops.col_summary")];
      rowNodes = feedback.length
        ? feedback.map(function (f) {
            return el(
              "tr",
              { class: "ngp-row-click", "data-ops-kind": "feedback", "data-ops-id": f.event_id, onClick: function () { openDetailDrawer(f.event_id, f.title || f.summary || f.service_id || f.event_id, f); } },
              el("td", { class: "ngp-mono", text: f.event_id }),
              el("td", { text: f.service_id }),
              el("td", { text: tEnum("cat", f.category) }),
              el("td", { text: tEnum("ops_st", f.status) }),
              el("td", { text: f.summary })
            );
          })
        : [el("tr", null, el("td", { colspan: "5", class: "ngp-muted", text: t("ops.no_feedback") }))];
    }

    api.setContent(root, [
      el("div", { class: "ngp-explainer", text: t("ops.explainer") }),
      el(
        "div",
        { class: "ngp-subtabs" },
        subTabs.map(function (st) {
          return el("button", {
            type: "button",
            class: "header-nav-link" + (state.opsSubTab === st.id ? " header-nav-link-active" : ""),
            "data-ops-tab": st.id,
            text: st.label,
            onClick: function () { state.opsSubTab = st.id; api.renderAll(); }
          });
        })
      ),
      el(
        "div",
        { class: "ngp-table-wrap" },
        el(
          "table",
          { class: "ngp-table" },
          el("thead", null, el("tr", null, headerCols.map(function (lbl) { return el("th", { text: lbl }); }))),
          el("tbody", null, rowNodes)
        )
      )
    ]);
  }

  function renderEventsView(root) {
    var api = window.NGPBoard;
    if (!api) return;
    var el = api.el;
    var state = api.getState();
    var t = api.t;
    var tEnum = api.tEnum;
    var ev = state.snapshot.events_summary || { group_count: 0, pending_proposals: 0, top_groups: [] };
    var topGroups = ev.top_groups || [];
    api.setContent(root, [
      el("div", { class: "ngp-explainer", text: t("ev.explainer") }),
      el(
        "div",
        { class: "ngp-kpi-grid" },
        el("div", { class: "ngp-panel" }, el("div", { class: "ngp-kpi-value", text: String(ev.group_count) }), el("div", { class: "ngp-kpi-label", text: t("ev.groups") })),
        el("div", { class: "ngp-panel" }, el("div", { class: "ngp-kpi-value", text: String(ev.pending_proposals) }), el("div", { class: "ngp-kpi-label", text: t("ev.proposals") }))
      ),
      el(
        "div",
        { class: "ngp-table-wrap" },
        el(
          "table",
          { class: "ngp-table" },
          el(
            "thead",
            null,
            el(
              "tr",
              null,
              el("th", { text: "ID" }),
              el("th", { text: t("ops.col_service") }),
              el("th", { text: t("ops.col_severity") }),
              el("th", { text: t("ops.col_status") }),
              el("th", { text: t("ev.col_count") }),
              el("th", { text: t("ops.col_title") })
            )
          ),
          el(
            "tbody",
            null,
            topGroups.length
              ? topGroups.map(function (g) {
                  return el(
                    "tr",
                    { class: "ngp-row-click", "data-ev-id": g.group_id, onClick: function () { openDetailDrawer(g.group_id, g.title, g); } },
                    el("td", { class: "ngp-mono", text: g.group_id }),
                    el("td", { text: g.service_id }),
                    el("td", { text: tEnum("sev", g.severity) }),
                    el("td", { text: tEnum("ops_st", g.status) }),
                    el("td", { text: g.occurrence_count }),
                    el("td", { text: g.title })
                  );
                })
              : [el("tr", null, el("td", { colspan: "6", class: "ngp-muted", text: t("ev.no_groups") }))]
          )
        )
      )
    ]);
  }

  window.NGPBoardViews = {
    openDetailDrawer: openDetailDrawer,
    openHypothesisDrawer: openHypothesisDrawer,
    renderEpicsView: renderEpicsView,
    renderDiscoveryView: renderDiscoveryView,
    renderOpsView: renderOpsView,
    renderEventsView: renderEventsView
  };
})();
