/* Orchestration plugin for NGPowers Local Kanban Board (Wave 2: NGPOWERS-5) */
(function () {
  "use strict";

  var board = window.NGPBoard;
  if (!board || typeof board.registerPlugin !== "function") return;

  var activeTaskId = "";
  var activeContainer = null;
  var activeCaps = null;
  var activeCmdId = "";
  var activeCmdStatus = "";
  var logOffset = 0;
  var pollTimer = null;

  function t(k, p) { return board.t(k, p); }
  function el() { return board.el.apply(null, arguments); }
  function tEnum(prefix, raw) {
    if (board.tEnum) return board.tEnum(prefix, raw);
    return raw == null || raw === "" ? "—" : String(raw);
  }
  function formatLastCmd(lc) {
    if (!lc) return "";
    return t("runner.last_cmd") + ": " + lc.cmd_id + " · " +
      tEnum("cmd_type", lc.command_type) + " · " + tEnum("cmd_st", lc.status);
  }

  function stopPolling() {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function renderBadge(task) {
    if (!task || !task.last_command) return null;
    var st = String(task.last_command.status || "").toUpperCase();
    if (st === "RUNNING") return el("span", { class: "ngp-badge ngp-badge-policy", text: t("runner.running") });
    if (st === "PENDING" || st === "DISPATCHED") return el("span", { class: "ngp-badge ngp-badge-warning", text: t("badge.pickup_waiting") });
    return null;
  }

  async function loadLogs(cmdId, logEl, append) {
    if (!cmdId || !logEl) return;
    try {
      var off = append ? logOffset : 0;
      var res = await board.apiGet("/api/commands/" + encodeURIComponent(cmdId) + "/logs?offset=" + encodeURIComponent(off));
      var chunk = (res && res.content) || "";
      if (append && off > 0) {
        if (chunk) {
          if (logEl.textContent === t("runner.logs_empty")) logEl.textContent = chunk;
          else logEl.textContent += chunk;
        }
      } else {
        logEl.textContent = chunk ? chunk : t("runner.logs_empty");
      }
      if (res && typeof res.next_offset === "number") {
        logOffset = res.next_offset;
      }
    } catch (err) {
      if (!append) {
        logEl.textContent = t("runner.err_generic", { msg: err.message || String(err) });
      }
    }
  }

  function ensureLogPolling(cmdId, status, logEl) {
    stopPolling();
    if (!cmdId || !logEl || String(status || "").toUpperCase() !== "RUNNING") return;
    pollTimer = window.setInterval(function () {
      if (!activeTaskId || activeCmdId !== cmdId) {
        stopPolling();
        return;
      }
      loadLogs(cmdId, logEl, true);
    }, 1500);
  }

  async function dispatch(container, task, payload, statusEl, logEl) {
    if (statusEl) statusEl.textContent = t("runner.loading");
    var res = await board.apiPost("/api/commands", payload);
    if (!res.ok) {
      var errTxt = res.status === 423
        ? t("runner.err_kill_switch")
        : t("runner.err_generic", { msg: (res.data && (res.data.message || res.data.error)) || ("HTTP " + res.status) });
      if (statusEl) statusEl.textContent = errTxt;
      board.showToast(errTxt, "danger");
      return;
    }

    var data = res.data || {};
    var pickupCli = data.pickup_cli || "";
    var cmdId = data.cmd_id || "";
    var cmdStatus = (data.command && data.command.status) || (data.dispatch_mode === "pickup_only" ? "DISPATCHED" : "RUNNING");
    if (statusEl) {
      statusEl.textContent = (data.dispatch_mode === "pickup_only" ? t("runner.queued") : t("runner.running")) +
        (cmdId ? " (" + cmdId + ")" : "");
    }
    if (pickupCli && typeof board.openPickupModal === "function") {
      await board.refresh();
      board.openPickupModal(pickupCli, task.task_id, { cmdId: cmdId });
    } else {
      board.showToast((cmdId || task.task_id) + " · " + (data.driver || ""), "success");
      await board.refresh();
    }
    var stAfter = board.getState ? board.getState() : null;
    var freshAfter = stAfter && stAfter.snapshot && Array.isArray(stAfter.snapshot.tasks)
      ? stAfter.snapshot.tasks.find(function (x) { return x.task_id === task.task_id; })
      : null;
    if (freshAfter && activeTaskId === task.task_id && activeContainer === container) {
      renderDrawerSection(container, freshAfter, (stAfter.snapshot && stAfter.snapshot.ui_capabilities) || activeCaps);
    } else if (cmdId && logEl) {
      var wrap = container.querySelector("#rn-logs-wrap");
      if (wrap) wrap.hidden = false;
      await loadLogs(cmdId, logEl, false);
      ensureLogPolling(cmdId, cmdStatus, logEl);
    }
  }

  function renderDrawerSection(container, task, caps) {
    if (!container || !task) return;
    stopPolling();
    activeTaskId = task.task_id;
    activeContainer = container;
    activeCaps = caps || {};

    var driver = (caps && caps.effective_driver) || "ide_pickup";
    var inDiscovery = task.column === "discovery";
    var isEpic = task.item_type === "epic";
    var lastCmd = task.last_command;
    var cmdId = lastCmd ? String(lastCmd.cmd_id || "") : "";
    var cmdStatus = lastCmd ? String(lastCmd.status || "").toUpperCase() : "";
    var isRunning = cmdStatus === "RUNNING";
    var isQueued = cmdStatus === "PENDING" || cmdStatus === "DISPATCHED";
    activeCmdId = cmdId;
    activeCmdStatus = cmdStatus;
    logOffset = 0;

    board.setContent(
      container,
      el(
        "div",
        { class: "ngp-panel", style: "padding:12px;" },
        el(
          "div",
          { class: "ngp-row", style: "justify-content:space-between;margin-bottom:8px;" },
          el("h3", { style: "margin:0;font-size:0.85rem;", text: t("runner.title") }),
          el("span", { class: "ngp-badge ngp-mono", text: t("runner.driver_label") + ": " + driver })
        ),
        el(
          "div",
          { class: "ngp-row", style: "gap:8px;flex-wrap:wrap;margin-bottom:8px;" },
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "rn-po", text: t("runner.send_po") }),
          inDiscovery ? el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", id: "rn-promote", text: t("runner.approve_promote") }) : null,
          isEpic ? el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "rn-dag", text: t("runner.run_epic_dag") }) : null
        ),
        el(
          "div",
          { class: "ngp-row", style: "gap:6px;flex-wrap:wrap;margin-bottom:6px;" },
          el(
            "select",
            { class: "ngp-select", id: "rn-cycle-mode", value: "guided" },
            el("option", { value: "guided", selected: true, text: t("runner.mode_guided") }),
            el("option", { value: "autopilot", text: t("runner.mode_autopilot") })
          ),
          el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", id: "rn-cycle", text: t("runner.run_full_cycle") })
        ),
        el("div", { class: "ngp-muted", style: "font-size:0.72rem;margin-bottom:8px;", id: "rn-mode-note", hidden: true, text: t("runner.autopilot_note") }),
        el("div", { class: "ngp-muted", style: "font-size:0.75rem;margin-bottom:6px;", id: "rn-status", text: lastCmd ? formatLastCmd(lastCmd) : "" }),
        lastCmd
          ? el(
              "div",
              { class: "ngp-row", style: "gap:8px;flex-wrap:wrap;margin-bottom:8px;" },
              el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-primary", id: "rn-copy-prompt", text: t("btn.copy_chat_prompt") }),
              el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", id: "rn-copy", text: t("runner.copy_cmd") }),
              (isRunning || isQueued)
                ? el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-danger", id: "rn-stop", text: t(isRunning ? "runner.stop" : "btn.dismiss_cmd") })
                : null
            )
          : null,
        el(
          "div",
          { id: "rn-logs-wrap", hidden: !lastCmd },
          el("div", { class: "ngp-kv-label", style: "margin-bottom:4px;", text: t("runner.logs_title") }),
          el("pre", { class: "ngp-code", id: "rn-logs", style: "max-height:180px;overflow:auto;", text: t("runner.logs_empty") })
        )
      )
    );

    var statusEl = container.querySelector("#rn-status");
    var logEl = container.querySelector("#rn-logs");
    var modeSel = container.querySelector("#rn-cycle-mode");
    var modeNote = container.querySelector("#rn-mode-note");

    modeSel.addEventListener("change", function () {
      if (modeNote) modeNote.hidden = modeSel.value !== "autopilot";
    });
    container.querySelector("#rn-po").addEventListener("click", function () {
      dispatch(container, task, { command_type: "po_refine", task_id: task.task_id }, statusEl, logEl);
    });
    var promoteBtn = container.querySelector("#rn-promote");
    if (promoteBtn) {
      promoteBtn.addEventListener("click", function () {
        dispatch(container, task, { command_type: "approve_promote", task_id: task.task_id }, statusEl, logEl);
      });
    }
    var dagBtn = container.querySelector("#rn-dag");
    if (dagBtn) {
      dagBtn.addEventListener("click", function () {
        dispatch(container, task, { command_type: "run_epic_dag", task_id: task.task_id }, statusEl, logEl);
      });
    }
    container.querySelector("#rn-cycle").addEventListener("click", function () {
      dispatch(
        container,
        task,
        { command_type: "run_full_cycle", task_id: task.task_id, args: { mode: modeSel.value || "guided" } },
        statusEl,
        logEl
      );
    });
    var copyPromptBtn = container.querySelector("#rn-copy-prompt");
    if (copyPromptBtn && lastCmd) {
      copyPromptBtn.addEventListener("click", async function () {
        var text = "";
        try {
          var lRes = await board.apiGet("/api/commands/" + encodeURIComponent(lastCmd.cmd_id) + "/logs?offset=0");
          if (lRes && lRes.content && String(lRes.content).trim()) text = String(lRes.content);
        } catch (err) {
          if (window.console && typeof window.console.debug === "function") {
            window.console.debug("Failed to load command logs, falling back to prompt preview:", err);
          }
        }
        if (!text) {
          var prRes = await board.apiPost("/api/prompt-preview", { task_id: task.task_id, language: board.currentLang ? board.currentLang() : "en" });
          if (prRes && prRes.ok && prRes.data && prRes.data.prompt) text = String(prRes.data.prompt);
        }
        if (text) {
          await board.copyToClipboard(text);
          copyPromptBtn.textContent = t("btn.copied");
          board.showToast(t("btn.copied"), "success");
        }
      });
    }
    var copyBtn = container.querySelector("#rn-copy");
    if (copyBtn && lastCmd) {
      copyBtn.addEventListener("click", async function () {
        var cli = "ngpowers board pickup " + lastCmd.cmd_id;
        await board.copyToClipboard(cli);
        copyBtn.textContent = t("btn.copied");
        board.showToast(cli, "success");
      });
    }
    var stopBtn = container.querySelector("#rn-stop");
    if (stopBtn && lastCmd) {
      stopBtn.addEventListener("click", async function () {
        stopPolling();
        var res = await board.apiPost("/api/commands/" + encodeURIComponent(lastCmd.cmd_id) + "/stop", {});
        if (res.ok) {
          if (statusEl) statusEl.textContent = t("runner.stopped");
          board.showToast(t("runner.stopped") + " (" + lastCmd.cmd_id + ")", "success");
          await board.refresh();
          var stStop = board.getState ? board.getState() : null;
          var freshStop = stStop && stStop.snapshot && Array.isArray(stStop.snapshot.tasks)
            ? stStop.snapshot.tasks.find(function (x) { return x.task_id === task.task_id; })
            : null;
          if (freshStop && activeTaskId === task.task_id && activeContainer === container) {
            renderDrawerSection(container, freshStop, (stStop.snapshot && stStop.snapshot.ui_capabilities) || activeCaps);
          }
        } else {
          board.showToast(t("runner.err_generic", { msg: (res.data && res.data.message) || res.status }), "danger");
        }
      });
    }

    if (lastCmd && logEl) {
      loadLogs(cmdId, logEl, false);
      ensureLogPolling(cmdId, cmdStatus, logEl);
    }
  }

  function onSseEvent(snap) {
    if (!activeTaskId || !activeContainer || !snap || !Array.isArray(snap.tasks)) return;
    var tk = snap.tasks.find(function (x) { return x.task_id === activeTaskId; });
    if (!tk) return;
    var lc = tk.last_command;
    var nextId = lc ? String(lc.cmd_id || "") : "";
    var nextStatus = lc ? String(lc.status || "").toUpperCase() : "";
    if (nextId !== activeCmdId || nextStatus !== activeCmdStatus) {
      renderDrawerSection(activeContainer, tk, snap.ui_capabilities || activeCaps);
    }
  }

  function onDrawerClose() {
    stopPolling();
    activeTaskId = "";
    activeContainer = null;
    activeCaps = null;
    activeCmdId = "";
    activeCmdStatus = "";
  }

  board.registerPlugin("orchestrator", {
    renderBadge: renderBadge,
    renderDrawerSection: renderDrawerSection,
    onSseEvent: onSseEvent,
    onDrawerClose: onDrawerClose
  });
})();
