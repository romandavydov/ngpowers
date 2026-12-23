/* Modals module for NGPowers Local Kanban Board (extracted from board.js) */
(function () {
  "use strict";

  function B() { return window.NGPBoard || {}; }
  function t(k, p) { return B().t ? B().t(k, p) : k; }
  function el() { return B().el.apply(null, arguments); }

  function openConfigModal() {
    var board = B();
    var state = board.getState();
    var ov = (state.snapshot && state.snapshot.config_overview) || {};
    var pr = ov.profile || {};
    var bd = ov.board || {};
    var gv = ov.governance || {};
    var wt = ov.worktrees || {};
    var tel = ov.telemetry || {};
    function row(label, val, hintKey) {
      return el(
        "div",
        { class: "config-row" },
        el("span", { class: "ngp-mono", text: label }),
        el("span", { class: "ngp-badge", text: val == null ? "" : String(val) }),
        hintKey ? el("span", { class: "config-hint", text: t(hintKey) }) : null
      );
    }
    board.showModal(
      [
        el(
          "div",
          { class: "ngp-row", style: "justify-content:space-between;" },
          el("h3", { style: "margin:0;", text: t("cfg.title") }),
          el("button", { type: "button", class: "header-icon-btn", id: "m-close", "aria-label": t("aria.close"), title: t("aria.close"), text: "×" })
        ),
        el("p", { class: "ngp-muted", style: "margin:0;font-size:0.8rem;", text: t("cfg.desc") }),
        el(
          "div",
          { class: "config-group" },
          el("h4", { text: t("cfg.grp_profile") }),
          row("lifecycle_scope", pr.lifecycle_scope, "cfg.hint.lifecycle_scope"),
          row("pdlc_subscope", pr.pdlc_subscope, "cfg.hint.pdlc_subscope"),
          row("pdlc_depth", pr.pdlc_depth, "cfg.hint.pdlc_depth"),
          row("org_mode", pr.org_mode, "cfg.hint.org_mode"),
          row("pslc_autonomy", pr.pslc_autonomy, "cfg.hint.pslc_autonomy"),
          row("mcp_mode", pr.mcp_mode, "cfg.hint.mcp_mode"),
          row("include_admin_skills", String(Boolean(pr.include_admin_skills)), "cfg.hint.include_admin_skills"),
          row("addons", (pr.addons || []).join(", ") || "none", "cfg.hint.addons"),
          row("stacks", (pr.stacks || []).join(", ") || "none", ""),
          row("ides", (pr.ides || []).join(", ") || "none", "")
        ),
        el(
          "div",
          { class: "config-group" },
          el("h4", { text: t("cfg.grp_board") }),
          row("port", (bd.host || "127.0.0.1") + ":" + (bd.port || 27420), ""),
          row("launch_mode", bd.launch_mode, ""),
          row("execution_driver", bd.execution_driver, ""),
          row("dnd_execution_policy", bd.dnd_execution_policy, "cfg.hint.dnd_policy"),
          row("mcp_app", String(Boolean(bd.mcp_app)), "cfg.hint.mcp_app")
        ),
        el(
          "div",
          { class: "config-group" },
          el("h4", { text: t("cfg.grp_gates") }),
          row("worktrees.mandatory", String(Boolean(wt.mandatory)), "cfg.hint.worktrees"),
          row("telemetry.mandatory", String(Boolean(tel.mandatory)), "cfg.hint.telemetry"),
          row("governance.fail_mode", gv.fail_mode || "closed", "")
        )
      ],
      function (panel, close) { panel.querySelector("#m-close").addEventListener("click", close); },
      true
    );
  }

  function openAuditModal() {
    var board = B();
    var state = board.getState();
    var audit = (state.snapshot && state.snapshot.audit_summary) || { total_flagged: 0, items: [] };
    var items = audit.items || [];
    var groups = ["unarchived_verify", "stale_in_progress", "stale_waiting", "stale_ready", "empty_title"];
    var contentNodes = !items.length
      ? [el("div", { class: "ngp-explainer", text: t("audit.empty") })]
      : groups.map(function (gk) {
          var list = items.filter(function (x) { return x.stale_reason === gk; });
          if (!list.length) return null;
          return el(
            "div",
            { class: "audit-group" },
            el(
              "div",
              { class: "ngp-row", style: "justify-content:space-between;margin-bottom:6px;" },
              el("strong", { text: t("stale." + gk, { n: list[0].age_days || 0 }) + " (" + list.length + ")" }),
              el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", "data-sel-grp": gk, text: t("btn.select_all") })
            ),
            list.map(function (it) {
              var statusLabel = board.tEnum ? board.tEnum("status", it.status) : it.status;
              return el(
                "label",
                { class: "audit-item" },
                el("input", { type: "checkbox", "data-audit-cb": it.task_id, "data-audit-grp": gk }),
                el(
                  "span",
                  null,
                  el("strong", { class: "ngp-mono", text: it.task_id }),
                  " · " + statusLabel + " · " + t("badge.age", { n: it.age_days || 0 }),
                  el("br"),
                  el("span", { class: "ngp-muted", text: it.title })
                )
              );
            })
          );
        });

    var footerNode = items.length
      ? el(
          "div",
          { class: "ngp-row", style: "justify-content:space-between;" },
          el("span", { class: "ngp-muted", id: "audit-sel-cnt", style: "font-size:0.75rem;", text: t("audit.selected", { n: 0 }) }),
          el(
            "div",
            { class: "ngp-row", style: "gap:8px;" },
            el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", "data-bulk": "planned", text: t("btn.to_ready") }),
            el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-danger", "data-bulk": "cancelled", text: t("btn.cancel_task") }),
            el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", "data-bulk": "completed", text: t("btn.mark_done") })
          )
        )
      : null;

    board.showModal(
      [
        el(
          "div",
          { class: "ngp-row", style: "justify-content:space-between;" },
          el("h3", { style: "margin:0;", text: t("audit.title") }),
          el("button", { type: "button", class: "header-icon-btn", id: "m-close", "aria-label": t("aria.close"), title: t("aria.close"), text: "×" })
        ),
        el("p", { class: "ngp-muted", style: "margin:0;font-size:0.8rem;", text: t("audit.desc") }),
        contentNodes,
        footerNode
      ],
      function (panel, close) {
        panel.querySelector("#m-close").addEventListener("click", close);
        function updateSel() {
          var n = panel.querySelectorAll("[data-audit-cb]:checked").length;
          var cntEl = panel.querySelector("#audit-sel-cnt");
          if (cntEl) cntEl.textContent = t("audit.selected", { n: n });
        }
        panel.querySelectorAll("[data-audit-cb]").forEach(function (cb) { cb.addEventListener("change", updateSel); });
        panel.querySelectorAll("[data-sel-grp]").forEach(function (btn) {
          btn.addEventListener("click", function () {
            var grp = btn.getAttribute("data-sel-grp");
            var cbs = panel.querySelectorAll('[data-audit-grp="' + grp + '"]');
            var allChecked = Array.prototype.every.call(cbs, function (c) { return c.checked; });
            cbs.forEach(function (c) { c.checked = !allChecked; });
            updateSel();
          });
        });
        panel.querySelectorAll("[data-bulk]").forEach(function (btn) {
          btn.addEventListener("click", async function () {
            var ids = Array.prototype.map.call(panel.querySelectorAll("[data-audit-cb]:checked"), function (c) { return c.getAttribute("data-audit-cb"); });
            if (!ids.length) return;
            var toStatus = btn.getAttribute("data-bulk");
            var res = await board.apiPost("/api/tasks/bulk-transition", { task_ids: ids, to_status: toStatus });
            if (res.ok) {
              board.showToast(t("toast.bulk_done", { n: (res.data.updated || []).length, status: board.tEnum ? board.tEnum("status", toStatus) : toStatus }), "success");
              close();
              await board.refresh();
            } else {
              board.showToast((res.data && res.data.message) || "Error", "danger");
            }
          });
        });
      },
      true
    );
  }

  function openNewItemModal() {
    var board = B();
    var state = board.getState();
    var caps = (state.snapshot && state.snapshot.ui_capabilities) || {};
    var hasDiscovery = caps.has_discovery !== false;
    var roles = Array.isArray(caps.available_roles) ? caps.available_roles : [];
    var services = Array.isArray(caps.available_services) ? caps.available_services : [];
    var lang = board.currentLang();
    var selectedKind = "task";
    var lastCompiledPrompt = "";
    var previewTimer = null;
    var previewSeq = 0;

    var roleOptions = [el("option", { value: "auto", selected: true, text: t("modal.role_auto") })].concat(
      roles.map(function (r) {
        var lbl = lang === "ru" ? (r.label_ru || r.label_en || r.id) : (r.label_en || r.label_ru || r.id);
        return el("option", { value: r.id, text: lbl });
      })
    );

    var svcDatalist = services.length
      ? el("datalist", { id: "ngp-services-list" }, services.map(function (s) { return el("option", { value: s }); }))
      : null;

    var modeToggleNode = hasDiscovery
      ? el(
          "div",
          { class: "ngp-seg-group", role: "group" },
          el("button", { type: "button", class: "ngp-seg-btn", "data-new-mode": "task", "aria-pressed": "true", text: t("modal.mode_request") }),
          el("button", { type: "button", class: "ngp-seg-btn", "data-new-mode": "hypothesis", "aria-pressed": "false", text: t("modal.mode_hypothesis") })
        )
      : null;

    board.showModal(
      [
        el("h3", { style: "margin:0;", text: t("modal.new_title") }),
        modeToggleNode,
        el("label", { class: "ngp-field" }, t("modal.title"), el("input", { class: "ngp-input", id: "new-title", placeholder: t("modal.title_opt_ph") })),
        el("label", { class: "ngp-field" }, t("modal.desc"), el("textarea", { class: "ngp-input ngp-textarea", id: "new-desc", rows: "4", placeholder: t(hasDiscovery ? "modal.desc_ph" : "modal.desc_ph_delivery") })),
        el(
          "details",
          { class: "ngp-details", id: "new-context-details" },
          el("summary", { text: t("modal.context_toggle") }),
          el(
            "div",
            { class: "ngp-details-body" },
            el(
              "div",
              { class: "ngp-kv-grid" },
              el("label", { class: "ngp-field" }, t("modal.role"), el("select", { class: "ngp-select", id: "new-role", value: "auto" }, roleOptions)),
              el("label", { class: "ngp-field" }, t("modal.service_opt"), el("input", { class: "ngp-input", id: "new-service", list: "ngp-services-list", placeholder: "orders-api" }), svcDatalist)
            ),
            el("label", { class: "ngp-field" }, t("modal.constraints"), el("textarea", { class: "ngp-input ngp-textarea", id: "new-constraints", rows: "2", placeholder: t("modal.constraints_ph") })),
            el("label", { class: "ngp-field" }, t("modal.ac"), el("textarea", { class: "ngp-input ngp-textarea", id: "new-ac", rows: "2", placeholder: t("modal.ac_ph") }))
          )
        ),
        el(
          "details",
          { class: "ngp-details", id: "new-preview-details" },
          el("summary", { text: t("modal.prompt_preview") }),
          el(
            "div",
            { class: "ngp-details-body" },
            el("div", { class: "ngp-readiness-row", id: "new-readiness" }),
            el("pre", { class: "ngp-code", id: "new-prompt-preview", style: "overflow:auto;" }),
            el(
              "div",
              { class: "ngp-row", style: "justify-content:flex-end;" },
              el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "m-copy-prompt", text: t("btn.copy_prompt") })
            )
          )
        ),
        el(
          "div",
          { class: "ngp-row ngp-modal-footer", style: "justify-content:flex-end;flex-wrap:wrap;gap:8px;" },
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "m-cancel", text: t("btn.cancel") }),
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "m-submit", text: t("btn.create") }),
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", id: "m-submit-send", text: t("btn.create_and_send") })
        )
      ],
      function (panel, close) {
        function clearTimer() {
          if (previewTimer) {
            window.clearTimeout(previewTimer);
            previewTimer = null;
          }
        }
        function safeClose() {
          clearTimer();
          close();
        }
        function gatherPayload() {
          return {
            kind: selectedKind,
            title: panel.querySelector("#new-title").value.trim(),
            description: panel.querySelector("#new-desc").value.trim(),
            role: panel.querySelector("#new-role").value,
            service_id: panel.querySelector("#new-service").value.trim(),
            constraints_text: panel.querySelector("#new-constraints").value.trim(),
            acceptance_criteria: panel.querySelector("#new-ac").value.trim(),
            language: board.currentLang()
          };
        }

        async function refreshPreview() {
          var bd = document.getElementById("modal-backdrop");
          if (!bd || bd.hidden) {
            clearTimer();
            return;
          }
          var mySeq = ++previewSeq;
          var pvEl = panel.querySelector("#new-prompt-preview");
          var rdEl = panel.querySelector("#new-readiness");
          var res = await board.apiPost("/api/prompt-preview", gatherPayload());
          if (mySeq !== previewSeq || !res.ok || !res.data) return;
          lastCompiledPrompt = res.data.prompt || "";
          if (pvEl) pvEl.textContent = lastCompiledPrompt;
          var rd = res.data.readiness || {};
          if (rdEl) {
            var chips = [
              { ok: !!rd.has_description, label: t("modal.ready_desc") },
              { ok: !!rd.has_role_or_skill, label: t("modal.ready_role") },
              { ok: !!rd.has_scope, label: t("modal.ready_scope") },
              { ok: !!rd.has_constraints_or_ac, label: t("modal.ready_bounds") }
            ];
            board.setContent(
              rdEl,
              chips.map(function (c) {
                return el("span", { class: "ngp-readiness-chip" + (c.ok ? " is-ok" : ""), text: (c.ok ? "✓ " : "○ ") + c.label });
              })
            );
          }
        }

        function schedulePreview() {
          clearTimer();
          previewTimer = window.setTimeout(refreshPreview, 220);
        }

        panel.querySelectorAll("[data-new-mode]").forEach(function (btn) {
          btn.addEventListener("click", function () {
            selectedKind = btn.getAttribute("data-new-mode") || "task";
            panel.querySelectorAll("[data-new-mode]").forEach(function (b) {
              b.setAttribute("aria-pressed", b === btn ? "true" : "false");
            });
            schedulePreview();
          });
        });

        ["#new-title", "#new-desc", "#new-role", "#new-service", "#new-constraints", "#new-ac"].forEach(function (sel) {
          var fieldEl = panel.querySelector(sel);
          if (!fieldEl) return;
          fieldEl.addEventListener("input", schedulePreview);
          fieldEl.addEventListener("change", schedulePreview);
          fieldEl.addEventListener("blur", function () {
            clearTimer();
            refreshPreview();
          });
        });

        var pvDetails = panel.querySelector("#new-preview-details");
        if (pvDetails) {
          pvDetails.addEventListener("toggle", function () {
            if (pvDetails.open) refreshPreview();
          });
        }

        panel.querySelector("#m-copy-prompt").addEventListener("click", async function () {
          if (previewTimer || !lastCompiledPrompt) {
            clearTimer();
            await refreshPreview();
          }
          if (lastCompiledPrompt) {
            await board.copyToClipboard(lastCompiledPrompt);
          }
          panel.querySelector("#m-copy-prompt").textContent = t("btn.copied");
          board.showToast(t("btn.copied"), "success");
        });

        async function submitCreate(sendToAgent) {
          var payload = gatherPayload();
          if (!payload.title && !payload.description) {
            panel.querySelector("#new-desc").focus();
            return;
          }
          var submitBtn = panel.querySelector(sendToAgent ? "#m-submit-send" : "#m-submit");
          if (submitBtn) submitBtn.disabled = true;
          var res = await board.apiPost("/api/items", payload);
          if (!res.ok) {
            if (submitBtn) submitBtn.disabled = false;
            board.showToast((res.data && res.data.message) || "Error", "danger");
            return;
          }
          var created = (res.data && res.data.item) || {};
          var createdId = created.task_id || created.item_id || "";
          safeClose();
          board.showToast(t("toast.created") + (createdId ? " (" + createdId + ")" : ""), "success");
          if (sendToAgent && createdId) {
            var cmdRes = await board.apiPost("/api/commands", {
              command_type: "po_refine",
              task_id: createdId,
              args: { note: payload.description || payload.title }
            });
            await board.refresh();
            if (typeof board.flashCard === "function") board.flashCard(createdId);
            if (cmdRes.ok && cmdRes.data && cmdRes.data.pickup_cli) {
              openPickupModal(cmdRes.data.pickup_cli, createdId, { cmdId: cmdRes.data.cmd_id, prompt: lastCompiledPrompt });
            } else if (!cmdRes.ok) {
              board.showToast((cmdRes.data && cmdRes.data.message) || "Dispatch failed", "danger");
            }
            return;
          }
          await board.refresh();
          if (createdId && typeof board.flashCard === "function") board.flashCard(createdId);
        }

        panel.querySelector("#m-cancel").addEventListener("click", safeClose);
        panel.querySelector("#m-submit").addEventListener("click", function () { submitCreate(false); });
        panel.querySelector("#m-submit-send").addEventListener("click", function () { submitCreate(true); });
      },
      true
    );
  }

  function openPolConfirmModal(taskId, colOrStatus, kind) {
    var board = B();
    board.showModal(
      [
        el("h3", { style: "margin:0;", text: t("modal.pol_title") }),
        el("p", { class: "ngp-muted", style: "margin:0;font-size:0.875rem;", text: t("modal.pol_desc") }),
        el(
          "div",
          { class: "ngp-row", style: "justify-content:flex-end;" },
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "m-cancel", text: t("btn.cancel") }),
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", id: "m-confirm", text: t("btn.confirm_exp") })
        )
      ],
      function (panel, close) {
        panel.querySelector("#m-cancel").addEventListener("click", close);
        panel.querySelector("#m-confirm").addEventListener("click", function () {
          close();
          if (kind === "hypothesis" && typeof board.attemptMoveHypothesis === "function") {
            board.attemptMoveHypothesis(taskId, colOrStatus, true);
          } else {
            board.attemptMoveTask(taskId, colOrStatus, true);
          }
        });
      }
    );
  }

  function openPickupModal(pickupCli, taskId, opts) {
    var board = B();
    var options = (opts && typeof opts === "object") ? opts : {};
    var cmdId = options.cmdId || "";
    var fallbackPrompt = options.prompt || "";
    board.showModal(
      [
        el("h3", { style: "margin:0;", text: t("modal.pickup_title") }),
        el("p", { class: "ngp-muted", style: "margin:0;font-size:0.875rem;", text: t("modal.pickup_desc") }),
        el("pre", { class: "ngp-code", text: pickupCli }),
        el("p", { class: "ngp-muted", style: "margin:0;font-size:0.78rem;", text: t("modal.pickup_hint") }),
        el(
          "div",
          { class: "ngp-row", style: "justify-content:flex-end;flex-wrap:wrap;gap:8px;" },
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "m-close", text: t("btn.close") }),
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "m-copy", text: t("btn.copy") }),
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", id: "m-copy-prompt", text: t("btn.copy_chat_prompt") })
        )
      ],
      function (panel, close) {
        panel.querySelector("#m-close").addEventListener("click", close);
        panel.querySelector("#m-copy").addEventListener("click", async function () {
          await board.copyToClipboard(pickupCli);
          panel.querySelector("#m-copy").textContent = t("btn.copied");
          board.showToast(t("btn.copied") + (taskId ? " (" + taskId + ")" : ""), "success");
        });
        panel.querySelector("#m-copy-prompt").addEventListener("click", async function () {
          var btn = panel.querySelector("#m-copy-prompt");
          var text = "";
          if (cmdId) {
            try {
              var lRes = await board.apiGet("/api/commands/" + encodeURIComponent(cmdId) + "/logs?offset=0");
              if (lRes && lRes.content && String(lRes.content).trim()) text = String(lRes.content);
            } catch (err) {
              if (window.console && typeof window.console.debug === "function") {
                window.console.debug("Failed to load command logs, falling back to prompt preview:", err);
              }
            }
          }
          if (!text && fallbackPrompt) text = fallbackPrompt;
          if (!text && taskId) {
            var isBl = String(taskId).indexOf("BL-") === 0;
            var prRes = await board.apiPost("/api/prompt-preview", isBl ? { backlog_item_id: taskId, kind: "hypothesis", language: board.currentLang() } : { task_id: taskId, language: board.currentLang() });
            if (prRes && prRes.ok && prRes.data && prRes.data.prompt) text = String(prRes.data.prompt);
          }
          if (text) {
            await board.copyToClipboard(text);
            btn.textContent = t("btn.copied");
            board.showToast(t("btn.copied") + (taskId ? " (" + taskId + ")" : ""), "success");
          }
        });
      },
      { closeOnBackdrop: false }
    );
  }

  window.NGPBoardModals = {
    openConfigModal: openConfigModal,
    openAuditModal: openAuditModal,
    openNewItemModal: openNewItemModal,
    openPolConfirmModal: openPolConfirmModal,
    openPickupModal: openPickupModal
  };
})();
