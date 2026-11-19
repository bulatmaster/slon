/* Agent projects UI for tmuxy. Program output is always rendered as text. */
(() => {
  "use strict";
  const originalFetch = window.fetch.bind(window);
  let connection = 0;
  window.fetch = (input, init) => {
    if (
      String(input?.url || input).includes("/commands") &&
      (init?.headers || input?.headers)
    ) {
      const h = new Headers(init?.headers || input.headers);
      connection = Number(h.get("X-Connection-Id")) || connection;
    }
    return originalFetch(input, init);
  };
  const xhrHeader = XMLHttpRequest.prototype.setRequestHeader;
  XMLHttpRequest.prototype.setRequestHeader = function (k, v) {
    if (k.toLowerCase() === "x-connection-id")
      connection = Number(v) || connection;
    return xhrHeader.call(this, k, v);
  };
  const session =
    new URL(location.href).searchParams.get("session") || "projects";
  let data = { windows: [], aux: [], collapsed: [] },
    sidebar,
    menu,
    dialog,
    hidden = false,
    drag = null,
    lastRender = "",
    lastShown = "",
    lastSize = "",
    busy = false,
    selected = "",
    recent = JSON.parse(localStorage.getItem("agent-recent") || "[]"),
    last = JSON.parse(localStorage.getItem("agent-last") || "{}"),
    preview = null;
  const quote = (s) => "'" + String(s).replaceAll("'", "'\\''") + "'";
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };
  const report = (e) => {
    console.error(e);
    let t = document.getElementById("agent-error");
    if (!t) {
      t = el("div", "agent-error");
      t.id = "agent-error";
      document.body.append(t);
    }
    t.textContent = e.message || String(e);
    setTimeout(() => t.remove(), 6000);
  };
  async function command(command) {
    const r = await originalFetch(
      "/commands?session=" + encodeURIComponent(session),
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Connection-Id": String(connection),
        },
        body: JSON.stringify({ cmd: "run_tmux_command", args: { command } }),
      },
    );
    const j = await r.json();
    if (j.error) throw Error(j.error);
    return j.result;
  }
  async function action(kind, extra) {
    const r = await originalFetch("/agent/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind, ...extra }),
    });
    const j = await r.json();
    if (j.error) throw Error(j.error);
    await refresh();
  }
  function groups() {
    return [...new Set(data.windows.map((w) => w.group))];
  }
  function active() {
    return (
      data.windows.find((w) => w.id === selected) ||
      data.windows.find((w) => w.active) ||
      data.windows[0]
    );
  }
  function parent(g) {
    const p = data.windows.find((w) => w.group === g)?.path;
    if (!p) return "";
    return (
      groups()
        .filter((n) => n !== g)
        .map((n) => [n, data.windows.find((w) => w.group === n)?.path])
        .filter(([, s]) => s && p.startsWith(s + "/"))
        .sort((a, b) => b[1].length - a[1].length)[0]?.[0] || ""
    );
  }
  function depth(g) {
    let d = 0;
    for (let p = parent(g); p; p = parent(p)) d++;
    return d;
  }
  function isCollapsed(g) {
    return data.collapsed.includes(g.replaceAll(" ", "_"));
  }
  async function choose(w, peek = false) {
    if (!w) return;
    selected = w.id;
    await command(
      "select-window -t " + quote(w.id) + " ; select-pane -t " + quote(w.pane),
    );
    if (!peek) {
      await command(
        "run-shell -b " +
          quote(
            '/home/bulat/Projects/_environment/agent-terminal/ack-notification.py \"#{session_id}\" ' +
              w.id,
          ),
      );
      last[w.group] = w.id;
      recent = [w.id, ...recent.filter((x) => x !== w.id)];
      localStorage.setItem("agent-recent", JSON.stringify(recent));
      localStorage.setItem("agent-last", JSON.stringify(last));
      if (isCollapsed(w.group))
        await action("collapse", { target: w.group, value: false });
    }
    render();
  }
  function currentGroup(g) {
    return (
      data.windows.find((w) => w.id === last[g]) ||
      data.windows.find((w) => w.group === g)
    );
  }
  function cycle(group, delta) {
    const w = active();
    const list = group
      ? groups()
      : data.windows.filter((w) => !isCollapsed(w.group));
    const at = group
      ? list.indexOf(w?.group)
      : list.findIndex((t) => t.id === w?.id);
    let next = list[(at + delta + list.length) % list.length];
    return choose(group ? currentGroup(next) : next);
  }
  function closeMenu() {
    menu?.remove();
    menu = null;
  }
  function modal(title) {
    closeDialog();
    dialog = el("div", "agent-modal");
    const box = el("div", "agent-box");
    box.append(el("h3", "", title));
    dialog.append(box);
    document.body.append(dialog);
    dialog.addEventListener("mousedown", (e) => {
      if (e.target === dialog) cancelDialog();
    });
    return box;
  }
  function closeDialog() {
    dialog?.remove();
    dialog = null;
  }
  async function cancelDialog() {
    if (preview) {
      const w = data.windows.find((w) => w.id === preview.original);
      preview = null;
      await command("set-option -t " + quote(session) + " -u @agent_preview");
      await choose(w, true);
    }
    closeDialog();
  }
  async function picker() {
    const w = active();
    await command("set-option -t " + quote(session) + " @agent_preview 1");
    const box = modal("Перейти к вкладке");
    preview = { original: w?.id, index: 0, rows: [] };
    const input = el("input", "agent-search");
    input.placeholder = "Название вкладки или проекта…";
    const list = el("div", "agent-results");
    box.append(input, list);
    const draw = () => {
      const terms = input.value
        .toLocaleLowerCase()
        .split(/\s+/)
        .filter(Boolean);
      preview.rows = [...data.windows]
        .sort((a, b) => {
          const ai = recent.indexOf(a.id),
            bi = recent.indexOf(b.id);
          return (ai < 0 ? 999 : ai) - (bi < 0 ? 999 : bi);
        })
        .filter((w) =>
          terms.every((t) =>
            (w.title + " " + w.group).toLocaleLowerCase().includes(t),
          ),
        );
      preview.index = Math.min(
        preview.index,
        Math.max(preview.rows.length - 1, 0),
      );
      list.replaceChildren();
      preview.rows.forEach((w, i) => {
        const row = el(
          "button",
          "agent-result" + (i === preview.index ? " chosen" : ""),
          w.title,
        );
        row.append(el("small", "", w.group));
        row.onclick = () => commit(w);
        list.append(row);
      });
    };
    const commit = async (w) => {
      preview = null;
      await command("set-option -t " + quote(session) + " -u @agent_preview");
      closeDialog();
      await choose(w);
    };
    input.oninput = () => {
      preview.index = 0;
      draw();
    };
    input.onkeydown = (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        preview.index =
          (preview.index +
            (e.key === "ArrowDown" ? 1 : -1) +
            preview.rows.length) %
          preview.rows.length;
        draw();
        choose(preview.rows[preview.index], true).catch(report);
        list.querySelector(".chosen")?.scrollIntoView({ block: "nearest" });
      }
      if (e.key === "Enter") {
        e.preventDefault();
        commit(preview.rows[preview.index]).catch(report);
      }
    };
    draw();
    input.focus();
  }
  async function paste() {
    const w = active();
    if (!w) return;
    const text = (await navigator.clipboard.readText())
      .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]/g, "")
      .replace(/\r\n/g, "\n");
    if (!text) return;
    const buffer = "agent-gui-" + Date.now();
    const bytes = new TextEncoder().encode(text);
    for (let i = 0; i < bytes.length; i += 500) {
      const encoded =
        '"' +
        Array.from(
          bytes.slice(i, i + 500),
          (b) => "\\" + b.toString(8).padStart(3, "0"),
        ).join("") +
        '"';
      await command(
        "set-buffer " + (i ? "-a " : "") + "-b " + buffer + " " + encoded,
      );
    }
    await command("paste-buffer -p -d -b " + buffer + " -t " + quote(w.pane));
  }
  function confirmClose() {
    const w = active();
    if (!w) return;
    const box = modal("Закрыть вкладку?");
    box.append(el("p", "", w.title));
    const yes = el("button", "", "Закрыть (Y)"),
      no = el("button", "", "Отмена");
    yes.onclick = () => {
      closeDialog();
      command("kill-window -t " + quote(w.id)).catch(report);
    };
    no.onclick = closeDialog;
    box.append(yes, no);
    box.onkeydown = (e) => {
      if (e.code === "KeyY") yes.click();
    };
    yes.focus();
  }
  function rename() {
    const w = active();
    if (!w) return;
    const box = modal("Название вкладки");
    const input = el("input");
    input.value = w.title;
    box.append(input);
    input.onkeydown = (e) => {
      if (e.key === "Enter") {
        command(
          "rename-window -t " +
            quote(w.id) +
            " " +
            quote(input.value) +
            " ; set-option -w -t " +
            quote(w.id) +
            " @tabby_name_locked 1",
        ).catch(report);
        closeDialog();
      }
    };
    input.focus();
    input.select();
  }
  async function create() {
    const w = active();
    await command(
      "new-window -a -t " +
        quote(w?.id || session) +
        " -c " +
        quote(w?.cwd || "/home/bulat"),
    );
    await refresh();
  }
  function toggleSidebar() {
    hidden = !hidden;
    document.body.classList.toggle("agent-sidebar-hidden", hidden);
    sidebar.hidden = hidden;
    window.dispatchEvent(new Event("resize"));
  }
  function reorder(source, target, group) {
    if (source === target) return;
    if (
      group
        ? parent(source) !== parent(target)
        : data.windows.find((w) => w.id === source)?.group !==
          data.windows.find((w) => w.id === target)?.group
    ) {
      report(Error("Перемещение разрешено только внутри родительской группы"));
      return;
    }
    action("reorder", { target: source, other: target, group }).catch(report);
  }
  function shift(target, group, delta) {
    const peers = group
      ? groups().filter((g) => parent(g) === parent(target))
      : data.windows
          .filter(
            (w) => w.group === data.windows.find((w) => w.id === target)?.group,
          )
          .map((w) => w.id);
    const i = peers.indexOf(target),
      to = peers[i + delta];
    if (to) reorder(target, to, group);
  }
  function context(event, target, group) {
    event.preventDefault();
    event.stopPropagation();
    closeMenu();
    const w = data.windows.find((w) => w.id === target),
      title = group ? target : w?.title;
    menu = el("div", "agent-menu");
    menu.append(el("strong", "", title));
    const items = group ? data.windows.filter((w) => w.group === target) : [w];
    const asleep = items.every((w) => w.sleeping);
    for (const [label, fn] of [
      [
        asleep ? "Вернуть в память" : "Выгрузить из памяти",
        () => action(asleep ? "wake" : "sleep", { target, group }),
      ],
      ["↑", () => shift(target, group, -1)],
      ["↓", () => shift(target, group, 1)],
    ]) {
      const b = el("button", "", label);
      b.onclick = () => {
        closeMenu();
        Promise.resolve(fn()).catch(report);
      };
      menu.append(b);
    }
    document.body.append(menu);
    menu.style.left =
      Math.max(4, Math.min(event.clientX, innerWidth - menu.offsetWidth - 8)) +
      "px";
    menu.style.top =
      Math.max(
        4,
        Math.min(event.clientY, innerHeight - menu.offsetHeight - 8),
      ) + "px";
  }
  function draggable(row, id, group) {
    row.draggable = true;
    row.ondragstart = (e) => {
      drag = { id, group };
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", id);
    };
    row.ondragover = (e) => {
      if (drag?.group === group) e.preventDefault();
    };
    row.ondrop = (e) => {
      e.preventDefault();
      if (drag?.group === group) reorder(drag.id, id, group);
      drag = null;
    };
    row.ondragend = () => (drag = null);
  }
  function render() {
    if (!sidebar || drag) return;
    const a = active();
    const signature = JSON.stringify([data, selected]);
    if (signature === lastRender) return;
    lastRender = signature;
    const scroll = sidebar.scrollTop;
    sidebar.replaceChildren();
    groups().forEach((g, i) => {
      const head = el(
        "div",
        "agent-group" + (a?.group === g ? " current" : ""),
      );
      head.style.paddingLeft = 8 + depth(g) * 18 + "px";
      const collapse = el(
        "button",
        "agent-collapse",
        isCollapsed(g) ? "▸" : "▾",
      );
      collapse.title = "Свернуть / развернуть";
      collapse.onclick = (e) => {
        e.stopPropagation();
        action("collapse", { target: g, value: !isCollapsed(g) }).catch(report);
      };
      head.append(
        collapse,
        el("span", "agent-group-number", "〔" + (i + 1) + "〕"),
        el("b", "", g),
      );
      head.onclick = () => choose(currentGroup(g)).catch(report);
      head.oncontextmenu = (e) => context(e, g, true);
      draggable(head, g, true);
      sidebar.append(head);
      if (!isCollapsed(g))
        data.windows
          .filter((w) => w.group === g)
          .forEach((w, n) => {
            const row = el(
              "div",
              "agent-tab" +
                (a?.id === w.id ? " current" : "") +
                (w.sleeping ? " asleep" : ""),
            );
            row.style.paddingLeft = 20 + depth(g) * 18 + "px";
            if (a?.group === g)
              row.append(el("span", "agent-tab-number", String(n + 1)));
            if (w.attention) row.append(el("span", "agent-bell", "🔔"));
            if (w.sleeping) row.append(el("span", "", "⏸"));
            row.append(el("span", "agent-title", w.title));
            row.title = w.title;
            row.onclick = () => choose(w).catch(report);
            row.oncontextmenu = (e) => context(e, w.id, false);
            draggable(row, w.id, false);
            sidebar.append(row);
          });
    });
    sidebar.scrollTop = scroll;
    if (a?.id !== lastShown) {
      sidebar
        .querySelector(".agent-tab.current")
        ?.scrollIntoView({ block: "nearest" });
      lastShown = a?.id;
    }
    if (a) {
      document.title = a.title;
      document.body.classList.toggle("agent-sleeping", a.sleeping);
    }
    decorate();
  }
  function fit() {
    const a = active();
    if (!a || !connection) return;
    const width = document.getElementById("root")?.clientWidth || innerWidth;
    const aux = data.auxWindows?.[a.id];
    const cols = Math.max(30, Math.floor((width - 24) / 10)) + (aux ? 39 : 0),
      rows = Math.max(10, Math.floor((innerHeight - 6) / 24));
    const sig = [a.id, cols, rows, aux].join(":");
    if (sig === lastSize) return;
    lastSize = sig;
    originalFetch("/commands?session=" + encodeURIComponent(session), {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Connection-Id": String(connection),
      },
      body: JSON.stringify({ cmd: "set_client_size", args: { cols, rows } }),
    })
      .then(() =>
        aux ? command("resize-pane -t " + quote(aux) + " -x 38") : null,
      )
      .catch((e) => {
        lastSize = "";
        report(e);
      });
  }
  function decorate() {
    const aux = new Set(data.aux);
    document
      .querySelectorAll(".pane-layout-item[data-pane-id]")
      .forEach((n) => {
        n.classList.toggle("agent-aux", aux.has(n.dataset.paneId));
      });
    const a = active();
    if (a) {
      const p = document.querySelector(
        '.pane-layout-item[data-pane-id="' + a.pane + '"]',
      );
      if (p) {
        const left = Math.max(0, parseFloat(p.style.left) || 0);
        document.documentElement.style.setProperty(
          "--agent-terminal-offset",
          left + "px",
        );
      }
    }
  }
  async function refresh() {
    if (busy) return;
    busy = true;
    try {
      const r = await originalFetch("/agent/state");
      const next = await r.json();
      if (next.error) throw Error(next.error);
      const was = data.windows.find((w) => w.active)?.id;
      data = next;
      if (!preview) {
        for (const [g, id] of Object.entries(next.last || {}))
          if (id) last[g] = id;
        if (next.recent?.length) recent = next.recent;
      }
      const now = data.windows.find((w) => w.active)?.id;
      if (now !== was || !data.windows.some((w) => w.id === selected)) {
        selected = now;
        if (!preview && now) {
          const w = active();
          last[w.group] = now;
          recent = [now, ...recent.filter((x) => x !== now)];
        }
      }
      render();
      fit();
    } catch (e) {
      console.debug("agent metadata:", e);
    } finally {
      busy = false;
    }
  }
  window.addEventListener(
    "keydown",
    (e) => {
      let fn = null;
      const c = e.code;
      if (c === "Escape") {
        if (menu) {
          fn = closeMenu;
        } else if (dialog) {
          fn = cancelDialog;
        } else if (innerWidth < 850 && !hidden) fn = toggleSidebar;
      }
      if (e.ctrlKey && c === "Tab")
        fn = () => cycle(e.altKey, e.shiftKey ? -1 : 1);
      else if (e.ctrlKey && e.shiftKey) {
        if (c === "KeyB") fn = toggleSidebar;
        if (c === "KeyP") fn = picker;
        if (c === "KeyT") fn = create;
        if (c === "KeyW") fn = confirmClose;
        if (c === "KeyC")
          fn = () =>
            navigator.clipboard.writeText(getSelection()?.toString() || "");
        if (c === "KeyV") fn = paste;
      } else if (e.altKey && /^Digit[0-9]$/.test(c)) {
        const i = (Number(c.slice(-1)) || 10) - 1;
        fn = () =>
          choose(
            e.ctrlKey
              ? currentGroup(groups()[i])
              : data.windows.filter((w) => w.group === active()?.group)[i],
          );
      } else if (c === "F2") fn = rename;
      else if (c === "F11" || (e.metaKey && c === "KeyF"))
        fn = () =>
          document.fullscreenElement
            ? document.exitFullscreen()
            : document.documentElement.requestFullscreen();
      if (fn) {
        e.preventDefault();
        e.stopImmediatePropagation();
        Promise.resolve(fn()).catch(report);
      }
    },
    true,
  );
  window.addEventListener("resize", () => {
    setTimeout(fit, 100);
  });
  window.addEventListener("pagehide", () => {
    if (preview)
      originalFetch("/commands?session=" + encodeURIComponent(session), {
        method: "POST",
        keepalive: true,
        headers: {
          "Content-Type": "application/json",
          "X-Connection-Id": String(connection),
        },
        body: JSON.stringify({
          cmd: "run_tmux_command",
          args: {
            command: "set-option -t " + quote(session) + " -u @agent_preview",
          },
        }),
      }).catch(() => {});
  });
  window.addEventListener(
    "mousedown",
    (e) => {
      if (menu && !menu.contains(e.target)) closeMenu();
    },
    true,
  );
  window.addEventListener(
    "contextmenu",
    (event) => {
      if (!event.target.closest(".agent-sidebar, .agent-menu")) {
        event.preventDefault();
        event.stopImmediatePropagation();
      }
    },
    true,
  );
  document.addEventListener("DOMContentLoaded", () => {
    document.body.classList.add("agent-ui");
    sidebar = el("aside", "agent-sidebar");
    document.body.append(sidebar);
    new MutationObserver(decorate).observe(document.getElementById("root"), {
      childList: true,
      subtree: true,
    });
    refresh();
    setInterval(refresh, 1000);
  });
})();
