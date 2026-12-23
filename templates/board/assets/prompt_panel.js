/* HITL Prompts plugin for NGPowers Local Kanban Board (Wave 2: NGPOWERS-4) */
(function () {
  "use strict";

  var board = window.NGPBoard;
  if (!board || typeof board.registerPlugin !== "function") return;

  var activeDrawerTaskId = "";
  var activeContainer = null;

  function t(k, p) { return board.t(k, p); }
  function el() { return board.el.apply(null, arguments); }

  function renderBadge() {
    /* Primary pending_prompts badge is already rendered by board.js to avoid duplicate badges. */
    return null;
  }

  async function loadAndRenderPrompts(container, task) {
    if (!container || !task) return;
    activeDrawerTaskId = task.task_id;
    activeContainer = container;

    if (!task.pending_prompts && task.status !== "waiting_human") {
      board.setContent(container, null);
      return;
    }

    board.setContent(
      container,
      el(
        "div",
        { class: "ngp-panel", style: "padding:12px;" },
        el("h3", { style: "margin:0 0 8px;font-size:0.85rem;", text: t("prompt.title") }),
        el("p", { class: "ngp-muted", style: "margin:0;font-size:0.8rem;", text: t("prompt.loading") })
      )
    );

    try {
      var data = await board.apiGet("/api/prompts?task_id=" + encodeURIComponent(task.task_id) + "&status=PENDING");
      if (activeDrawerTaskId !== task.task_id) return;
      var prompts = (data && data.prompts) || [];
      if (!prompts.length) {
        board.setContent(
          container,
          el(
            "div",
            { class: "ngp-panel", style: "padding:12px;" },
            el("h3", { style: "margin:0 0 6px;font-size:0.85rem;", text: t("prompt.title") }),
            el("p", { class: "ngp-muted", style: "margin:0;font-size:0.8rem;", text: t("prompt.empty") })
          )
        );
        return;
      }

      var cardNodes = prompts.map(function (prm) {
        var payload = prm.payload || {};
        var title = payload.title || prm.prompt_id;
        var ctxFiles = Array.isArray(payload.context_files) ? payload.context_files : [];
        var questions = Array.isArray(payload.questions) ? payload.questions : [];
        var actions = Array.isArray(payload.actions) && payload.actions.length
          ? payload.actions
          : ["approve", "rework", "cancel"];

        var filesNode = ctxFiles.length
          ? el(
              "div",
              { style: "margin:8px 0;" },
              el("div", { class: "ngp-kv-label", text: t("prompt.context_files") }),
              el(
                "div",
                { class: "ngp-row", style: "flex-wrap:wrap;gap:6px;margin-top:4px;" },
                ctxFiles.map(function (fp) {
                  return el("button", { type: "button", class: "ngp-btn ngp-btn-sm ngp-btn-ghost", "data-prm-file": fp, text: fp });
                })
              )
            )
          : null;

        var qsNodes = questions.map(function (q, idx) {
          var qid = q.id || ("q" + idx);
          var inputType = q.multi ? "checkbox" : "radio";
          var opts = Array.isArray(q.options) ? q.options : [];
          return el(
            "div",
            { style: "margin:10px 0;" },
            el("div", { style: "font-weight:600;font-size:0.82rem;margin-bottom:4px;", text: q.question || qid }),
            opts.map(function (opt) {
              var oid = opt.id || opt.label || "";
              return el(
                "label",
                { style: "display:flex;gap:8px;align-items:flex-start;margin:4px 0;font-size:0.8rem;cursor:pointer;" },
                el("input", { type: inputType, name: "prm_" + prm.prompt_id + "_" + qid, "data-prm-q": qid, value: oid }),
                el(
                  "span",
                  null,
                  el("strong", { text: opt.label || oid }),
                  opt.description ? [el("br"), el("span", { class: "ngp-muted", text: opt.description })] : null
                )
              );
            })
          );
        });

        var btnNodes = actions.map(function (act) {
          var cls = act === "approve" ? "ngp-btn-primary" : (act === "cancel" ? "ngp-btn-danger" : "ngp-btn-ghost");
          var labelKey = act === "approve" ? "prompt.approve" : (act === "rework" ? "prompt.rework" : "prompt.cancel");
          return el("button", {
            type: "button",
            class: "ngp-btn ngp-btn-sm " + cls,
            "data-prm-id": prm.prompt_id,
            "data-prm-act": act,
            text: t(labelKey)
          });
        });

        return el(
          "div",
          { class: "ngp-panel", style: "padding:12px;margin-bottom:10px;", "data-prm-card": prm.prompt_id },
          el(
            "div",
            { class: "ngp-row", style: "justify-content:space-between;margin-bottom:6px;" },
            el("strong", { style: "font-size:0.85rem;", text: title }),
            el("span", { class: "ngp-badge ngp-mono", text: prm.prompt_id })
          ),
          filesNode,
          qsNodes,
          el("textarea", {
            class: "ngp-input",
            rows: "2",
            style: "width:100%;margin:8px 0;",
            "data-prm-comment": prm.prompt_id,
            placeholder: t("prompt.comment_ph")
          }),
          el("div", { class: "ngp-muted", style: "font-size:0.75rem;margin-bottom:6px;", "data-prm-status": prm.prompt_id }),
          el("div", { class: "ngp-row", style: "gap:8px;flex-wrap:wrap;" }, btnNodes)
        );
      });

      board.setContent(container, cardNodes);

      container.querySelectorAll("[data-prm-file]").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          var fp = btn.getAttribute("data-prm-file");
          var artEl = document.getElementById("drawer-artifact");
          if (!artEl) return;
          artEl.textContent = t("drawer.artifact_loading");
          try {
            var art = await board.apiGet("/api/artifact?path=" + encodeURIComponent(fp));
            artEl.textContent = art.content || "";
          } catch (err) {
            artEl.textContent = t("drawer.artifact_error") + " (" + err.message + ")";
          }
        });
      });

      container.querySelectorAll("[data-prm-act]").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          var pid = btn.getAttribute("data-prm-id");
          var act = btn.getAttribute("data-prm-act");
          var card = container.querySelector('[data-prm-card="' + pid + '"]');
          var statusEl = container.querySelector('[data-prm-status="' + pid + '"]');
          var commentEl = container.querySelector('[data-prm-comment="' + pid + '"]');
          var answers = {};
          if (card) {
            card.querySelectorAll("[data-prm-q]").forEach(function (inp) {
              if (!inp.checked) return;
              var qid = inp.getAttribute("data-prm-q");
              if (inp.type === "checkbox") {
                if (!Array.isArray(answers[qid])) answers[qid] = [];
                answers[qid].push(inp.value);
              } else {
                answers[qid] = inp.value;
              }
            });
            card.querySelectorAll("[data-prm-act]").forEach(function (b) { b.disabled = true; });
          }
          if (statusEl) statusEl.textContent = t("prompt.submitting");

          var res = await board.apiPost("/api/prompts/" + encodeURIComponent(pid) + "/answer", {
            decision: act,
            answers: answers,
            comment: commentEl ? commentEl.value.trim() : ""
          });

          if (res.ok) {
            board.showToast(t("prompt.submitted", { via: board.tEnum ? board.tEnum("channel", "board_ui") : "board_ui" }), "success");
            await board.refresh();
            var st = board.getState ? board.getState() : null;
            var freshTask = st && st.snapshot && Array.isArray(st.snapshot.tasks)
              ? st.snapshot.tasks.find(function (x) { return x.task_id === task.task_id; })
              : null;
            if (!freshTask || !freshTask.pending_prompts) {
              board.setContent(container, null);
            } else {
              await loadAndRenderPrompts(container, freshTask);
            }
            return;
          }

          if (res.status === 409) {
            var via = (res.data && res.data.answered_via) || "cli";
            var msg409 = t("prompt.err_already_answered", { via: board.tEnum ? board.tEnum("channel", via) : via });
            if (statusEl) statusEl.textContent = msg409;
            board.showToast(msg409, "danger");
            await board.refresh();
            return;
          }

          var errMsg = (res.data && (res.data.message || res.data.error)) || ("HTTP " + res.status);
          if (statusEl) statusEl.textContent = t("prompt.err_generic", { msg: errMsg });
          board.showToast(t("prompt.err_generic", { msg: errMsg }), "danger");
          if (card) {
            card.querySelectorAll("[data-prm-act]").forEach(function (b) { b.disabled = false; });
          }
        });
      });
    } catch (err) {
      if (activeDrawerTaskId !== task.task_id) return;
      board.setContent(
        container,
        el(
          "div",
          { class: "ngp-banner ngp-banner-danger" },
          el("span", { text: t("prompt.err_generic", { msg: err.message || String(err) }) })
        )
      );
    }
  }

  function renderDrawerSection(container, task) {
    loadAndRenderPrompts(container, task);
  }

  function onSseEvent(snap) {
    if (!activeDrawerTaskId || !activeContainer || !snap || !Array.isArray(snap.tasks)) return;
    var tk = snap.tasks.find(function (x) { return x.task_id === activeDrawerTaskId; });
    if (!tk) return;
    var hasCards = Boolean(activeContainer.querySelector("[data-prm-card]"));
    if (!tk.pending_prompts && hasCards) {
      board.setContent(activeContainer, null);
    } else if (tk.pending_prompts > 0 && !hasCards) {
      loadAndRenderPrompts(activeContainer, tk);
    }
  }

  function onDrawerClose() {
    activeDrawerTaskId = "";
    activeContainer = null;
  }

  board.registerPlugin("hitl_prompts", {
    renderBadge: renderBadge,
    renderDrawerSection: renderDrawerSection,
    onSseEvent: onSseEvent,
    onDrawerClose: onDrawerClose
  });
})();
