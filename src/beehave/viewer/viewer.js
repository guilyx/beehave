// Beehave phase viewer. Plain JavaScript, no dependency, no network.
//
// It reads the graph document embedded in the page (the JSON that
// `beehave graph -f json` writes, version 2) and draws its phase view as a
// column of boxes, with transitions as arcs: success on the right, failure on
// the left. A guard is a list of alternatives, each a list of terms: it holds
// when every term of one alternative does.
// A host page drives it through `window.beehaveViewer`:
//
//   viewer.setStatus({action: "a4", status: "running"})  // or success, failure, idle
//   viewer.setTerminal("SUCCESS")                        // or "FAILURE", null
//   viewer.reset()
//   viewer.receive('{"action":"a4","status":"running"}') // the same, as JSON lines
//
// The same JSON lines arrive through window.postMessage, for an <iframe>.
// Every string of the document is written with textContent, never as markup.
(function () {
  "use strict";

  var SVG = "http://www.w3.org/2000/svg";
  var STATUSES = ["running", "success", "failure", "idle"];
  var BOX = 300; // width of a box
  var ROW = 34; // height of an action or an end
  var PHASE = 50; // height of a closed phase
  var HEAD = 32; // height of the title of an open phase
  var GAP = 20; // between boxes
  var INSET = 14; // of an action inside an open phase
  var CHAR = 6.7; // width of a character of a guard label (11px monospace)

  var doc = JSON.parse(document.getElementById("beehave-graph").textContent);
  var view = doc.phase_view;
  var nodes = new Map(doc.nodes.map(function (node) { return [node.id, node]; }));
  var phaseOf = new Map();
  view.nodes.forEach(function (box) {
    if (box.kind === "phase") box.actions.forEach(function (id) { phaseOf.set(id, box); });
  });
  // The edges of the phase view, by the boxes they join and their outcome.
  var phaseEdges = new Map(view.edges.map(function (edge) { return [edgeKey(edge), edge]; }));

  function edgeKey(edge) {
    return edge.from + "\n" + edge.to + "\n" + edge.outcome;
  }

  var state = {
    labels: document.documentElement.getAttribute("data-labels") === "node" ? "node" : "operator",
    open: new Set(), // ids of the open phases
    status: new Map(), // action id -> running | success | failure
    terminal: null, // id of the end that was reached
    last: null, // the action that ended last: {id, outcome}
    taken: new Set(), // indexes of the transitions the run took
    selected: null, // id of the box the user clicked
    follow: true,
    stale: null, // the hash of another graph, when status was sent for it
  };

  // ------------------------------------------------------------- labels ---

  function actionLabel(node) {
    return (state.labels === "operator" && node.operator && node.operator.label) || node.label;
  }

  function phaseLabel(box) {
    return box.visits > 1 ? box.label + "#" + box.visit : box.label;
  }

  function label(id) {
    var phase = view.nodes.find(function (box) { return box.id === id && box.kind === "phase"; });
    return phase ? phaseLabel(phase) : actionLabel(nodes.get(id));
  }

  function termText(term) {
    return (state.labels === "operator" && term.operator_label) || term.text ||
      (term.holds ? term.condition : "not " + term.condition);
  }

  // A guard as a formula, like the text output writes it: `A and B`, or
  // `A or (B and not C)` for several alternatives. Terms that read the same in
  // one alternative are written once. "" is no guard.
  function formula(guard) {
    var texts = guard.map(function (alternative) {
      return Array.from(new Set(alternative.map(termText)));
    });
    if (texts.length === 1) return texts[0].join(" and ");
    return texts.map(function (terms) {
      return terms.length === 1 ? terms[0] : "(" + terms.join(" and ") + ")";
    }).join(" or ");
  }

  // The same, for a guard that is not the whole condition: `A and …`.
  function guardText(guard, exact) {
    var text = formula(guard);
    if (exact) return text;
    if (guard.length > 1) text = "(" + text + ")";
    return text ? text + " and …" : "…";
  }

  function sameTerm(a, b) {
    return a.key === b.key && a.epoch === b.epoch && a.holds === b.holds;
  }

  function sameGuard(a, b) {
    return a.length === b.length && a.every(function (alternative, i) {
      return alternative.length === b[i].length &&
        alternative.every(function (term, j) { return sameTerm(term, b[i][j]); });
    });
  }

  // What to show for transitions drawn as one arc. Between two boxes of the
  // phase view the document has the answer (beehave.phase_view). In a
  // half-open view nothing is simplified here: one guard is shown as it is,
  // equal guards once, and otherwise only the terms that every alternative of
  // every transition has, marked as not the whole condition.
  function mergedGuard(edge) {
    var known = phaseEdges.get(edgeKey(edge));
    if (known && known.transitions.length === edge.via.length) {
      return guardText(known.guard, known.exact);
    }
    var guards = edge.via.map(function (index) { return doc.edges[index].guard; });
    if (guards.every(function (guard) { return sameGuard(guard, guards[0]); })) {
      return guardText(guards[0], true);
    }
    var alternatives = [];
    guards.forEach(function (guard) {
      (guard.length ? guard : [[]]).forEach(function (alternative) {
        alternatives.push(alternative);
      });
    });
    var shared = alternatives[0].filter(function (term) {
      return alternatives.every(function (alternative) {
        return alternative.some(function (other) { return sameTerm(other, term); });
      });
    });
    return guardText(shared.length ? [shared] : [], false);
  }

  function clip(text, max) {
    return text.length > max ? text.slice(0, max - 1) + "…" : text;
  }

  // -------------------------------------------------------------- edges ---

  // The box that shows a vertex now: the action itself when its phase is open.
  function shownAs(id) {
    var phase = phaseOf.get(id);
    return phase && !state.open.has(phase.id) ? phase.id : id;
  }

  // Group the transitions that leave one box with one outcome for one box,
  // like beehave.phase_view does, for the boxes that are shown now.
  function mergedEdges() {
    var groups = new Map();
    doc.edges.forEach(function (edge, index) {
      var from = shownAs(edge.from);
      var to = shownAs(edge.to);
      if (from === to) return;
      var group = {from: from, to: to, outcome: edge.outcome, via: []};
      var key = edgeKey(group);
      if (!groups.has(key)) groups.set(key, group);
      groups.get(key).via.push(index);
    });
    var merged = Array.from(groups.values());
    merged.forEach(function (edge) {
      edge.guard = mergedGuard(edge);
      edge.taken = edge.via.some(function (index) { return state.taken.has(index); });
    });
    // Two edges that leave one box with the same words name the action they leave from.
    merged.forEach(function (edge) {
      var twins = merged.filter(function (other) {
        return other.from === edge.from && other.outcome === edge.outcome &&
          other.guard === edge.guard;
      });
      var sources = Array.from(new Set(edge.via.map(function (i) { return doc.edges[i].from; })));
      edge.after = twins.length > 1 && edge.from !== sources[0]
        ? sources.map(function (id) { return actionLabel(nodes.get(id)); }).join(" or ")
        : "";
    });
    return merged;
  }

  // ------------------------------------------------------------- status ---

  function running() {
    return Array.from(state.status).filter(function (e) { return e[1] === "running"; })
      .map(function (e) { return e[0]; });
  }

  function sameGraph(hash) {
    if (hash === undefined || hash === null) return state.stale === null;
    state.stale = hash === doc.graph_hash ? null : String(hash);
    return state.stale === null;
  }

  function take(from, outcome, to) {
    doc.edges.forEach(function (edge, index) {
      if (edge.from === from && edge.outcome === outcome && edge.to === to) state.taken.add(index);
    });
  }

  function setStatus(event) {
    var known = event && nodes.has(event.action) && nodes.get(event.action).kind === "action";
    if (!known || STATUSES.indexOf(event.status) < 0 || !sameGraph(event.graph_hash)) {
      render();
      return false;
    }
    var id = event.action;
    if (event.status === "running") {
      if (state.last) take(state.last.id, state.last.outcome, id);
      else if (!state.status.size) take("start", null, id);
      state.terminal = null;
      var phase = phaseOf.get(id);
      if (state.follow && phase) state.open = new Set([phase.id]);
    }
    if (event.status === "success" || event.status === "failure") {
      state.last = {id: id, outcome: event.status};
    }
    if (event.status === "idle") state.status.delete(id);
    else state.status.set(id, event.status);
    render();
    return true;
  }

  function setTerminal(name, hash) {
    var id = name === null || name === undefined ? null : String(name).toLowerCase();
    var known = id === null ||
      (nodes.has(id) && ["success", "failure", "skipped"].indexOf(nodes.get(id).kind) >= 0);
    if (!known || !sameGraph(hash)) {
      render();
      return false;
    }
    if (id && state.last) take(state.last.id, state.last.outcome, id);
    state.terminal = id;
    render();
    return true;
  }

  function reset() {
    state.status.clear();
    state.taken.clear();
    state.terminal = null;
    state.last = null;
    state.stale = null;
    render();
    return true;
  }

  // One event as an object, or JSON lines as text.
  function receive(message) {
    if (typeof message === "string") {
      return message.split("\n").filter(function (line) { return line.trim(); })
        .map(function (line) {
          try { return receive(JSON.parse(line)); } catch (error) { return false; }
        }).every(Boolean);
    }
    if (!message || typeof message !== "object") return false;
    if (message.reset) return reset();
    if ("terminal" in message) return setTerminal(message.terminal, message.graph_hash);
    if ("action" in message) return setStatus(message);
    if ("graph_hash" in message) {
      var same = sameGraph(message.graph_hash);
      render();
      return same;
    }
    return false;
  }

  // ------------------------------------------------------------ drawing ---

  function el(name, attrs, text) {
    var node = document.createElementNS(SVG, name);
    Object.keys(attrs || {}).forEach(function (key) { node.setAttribute(key, attrs[key]); });
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function html(name, className, text) {
    var node = document.createElement(name);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function tooltip(id) {
    var node = nodes.get(id);
    if (!node || node.kind !== "action") return label(id);
    var lines = [node.label + " (" + id + ")"];
    if (node.operator && node.operator.label) lines.push(node.operator.label);
    if (node.tree_node) lines.push(node.tree_node.path);
    Object.keys(node.ports).forEach(function (port) { lines.push(port + " = " + node.ports[port]); });
    node.notes.forEach(function (note) { lines.push(note); });
    return lines.join("\n");
  }

  // The rows, top to bottom. An open phase is a frame around its actions.
  function layout() {
    var rows = [];
    var frames = [];
    var y = 16;
    view.nodes.forEach(function (box) {
      if (box.kind === "phase" && state.open.has(box.id)) {
        var frame = {box: box, y: y};
        y += HEAD;
        box.actions.forEach(function (id) {
          rows.push({id: id, kind: "action", inside: box, y: y, h: ROW, inset: INSET});
          y += ROW + 8;
        });
        frame.h = y - frame.y + 2;
        frames.push(frame);
        y += 2 + GAP;
      } else {
        var h = box.kind === "phase" ? PHASE : ROW;
        rows.push({id: box.id, kind: box.kind, box: box, y: y, h: h, inset: 0});
        y += h + GAP;
      }
    });
    return {rows: rows, frames: frames, height: y};
  }

  function drawRow(row, left, live) {
    var status = state.status.get(row.id);
    var inside = row.kind === "phase" ? row.box.actions : [];
    var active = inside.filter(function (id) { return live.indexOf(id) >= 0; });
    var classes = ["row", row.kind];
    if (status) classes.push("is-" + status);
    if (active.length) classes.push("has-running");
    if (row.id === state.terminal) classes.push("reached");
    if (row.id === state.selected) classes.push("selected");
    if (row.kind === "action" && !row.inside) classes.push("unphased");
    var x = left + row.inset;
    var w = BOX - 2 * row.inset;
    var group = el("g", {
      "class": classes.join(" "), "data-id": row.id, tabindex: "0", role: "button",
      "aria-label": label(row.id) + (status ? ", " + status : ""),
    });
    group.appendChild(el("title", {}, tooltip(row.id)));
    var round = row.kind === "phase" || row.kind === "action" ? 5 : row.h / 2;
    if (status === "running") {
      group.appendChild(el("rect", {
        "class": "pulse", x: x - 5, y: row.y - 5, width: w + 10, height: row.h + 10, rx: round + 5,
      }));
    }
    group.appendChild(el("rect", {
      "class": "shape", x: x, y: row.y, width: w, height: row.h, rx: round,
    }));
    var middle = row.y + row.h / 2;
    if (row.kind === "phase") {
      var names = (active.length ? active : inside).map(function (id) {
        return actionLabel(nodes.get(id));
      });
      group.appendChild(el("text", {"class": "name", x: x + 12, y: row.y + 21},
        "▸ " + clip(phaseLabel(row.box), 30)));
      group.appendChild(el("text", {"class": "sub", x: x + 28, y: row.y + 39},
        clip((active.length ? "● " : "") + names.join(" · "), 46)));
    } else if (row.kind === "action") {
      group.appendChild(el("text", {"class": "name", x: x + 12, y: middle + 4.5},
        clip(actionLabel(nodes.get(row.id)), row.inside ? 32 : 36)));
    } else {
      group.appendChild(el("text", {
        "class": "name", x: x + w / 2, y: middle + 4.5, "text-anchor": "middle",
      }, nodes.get(row.id).label));
    }
    var mark = {running: "●", success: "✓", failure: "✗"}[status];
    if (mark) {
      group.appendChild(el("text", {
        "class": "mark", x: x + w - 12, y: middle + 5, "text-anchor": "end",
      }, mark));
    }
    return group;
  }

  function drawEdge(edge, from, to, left, hot, labelYs) {
    var right = edge.outcome !== "failure";
    var side = right ? 1 : -1;
    var down = to.y > from.y;
    var x1 = left + (right ? BOX - from.inset : from.inset);
    var x2 = left + (right ? BOX - to.inset : to.inset);
    var y1 = from.y + from.h / 2 + (down ? 7 : -7);
    var y2 = to.y + to.h / 2 + (down ? -7 : 7);
    var bulge = Math.max(26, Math.min(110, 16 + Math.abs(y2 - y1) * 0.22));
    var out = Math.max(x1 * side, x2 * side) * side + side * bulge;
    var kind = edge.outcome || "start";
    var group = el("g", {
      "class": "link" + (hot ? " hot" : "") + (edge.taken ? " taken" : ""),
      "data-from": edge.from,
    });
    group.appendChild(el("path", {
      "class": "edge " + kind,
      d: "M" + x1 + " " + y1 + " C" + out + " " + y1 + " " + out + " " + y2 + " " +
        (x2 + side * 9) + " " + y2,
    }));
    group.appendChild(el("path", {
      "class": "head " + kind,
      d: "M" + x2 + " " + y2 + " l" + side * 10 + " -5 v10 z",
    }));
    var text = edgeText(edge);
    if (text) {
      // Labels on one side never share a line: a later one moves down.
      var y = (y1 + y2) / 2 + 4;
      while (labelYs[side].some(function (used) { return Math.abs(used - y) < 14; })) y += 14;
      labelYs[side].push(y);
      var x = (x1 + x2) / 2 + side * (0.75 * bulge + 6);
      group.appendChild(el("text", {"class": "guard", x: x, y: y, "text-anchor": right ? "start" : "end"},
        text));
    }
    return group;
  }

  // The words on an arc: the guard, and whose outcome it is when that is not obvious.
  function edgeText(edge) {
    return [edge.after && "after " + edge.after, edge.guard].filter(Boolean).join(": ");
  }

  function sentence(edge) {
    var item = html("li", edge.outcome || "start");
    var lead = edge.outcome ? "on " + edge.outcome : "first";
    if (edge.after) lead += " of " + edge.after;
    item.appendChild(document.createTextNode(lead));
    if (edge.guard) {
      item.appendChild(document.createTextNode(", if "));
      item.appendChild(html("span", "if", edge.guard));
    }
    item.appendChild(document.createTextNode(" → "));
    item.appendChild(html("span", "to", label(edge.to)));
    var phase = phaseOf.get(edge.to);
    if (phase) item.appendChild(html("span", "where", " · " + phaseLabel(phase)));
    if (edge.taken) item.appendChild(html("span", "where", " (taken)"));
    return item;
  }

  // What is happening, and what comes next: the running actions, the end
  // that was reached, or the box the user selected.
  function drawNow(edges, live) {
    var panel = document.getElementById("bh-now");
    panel.textContent = "";
    var subjects = live.length ? live : state.selected && !state.terminal ? [state.selected] : [];
    var mode = live.length ? "running" : state.terminal ? state.terminal : "";
    panel.className = "now" + (mode ? " " + mode : "");
    if (state.terminal && !live.length) {
      panel.appendChild(html("p", "kicker", "Mission ended"));
      panel.appendChild(html("p", "what", nodes.get(state.terminal).label));
      return;
    }
    if (!subjects.length) {
      panel.appendChild(html("p", "kicker", state.status.size ? "Between actions" : "Not started"));
      panel.appendChild(html("p", "where",
        "Select a phase or an action to see what follows it."));
      return;
    }
    subjects.forEach(function (id) {
      panel.appendChild(html("p", "kicker", live.length ? "Now" : "Selected"));
      var what = html("p", "what", label(id));
      var phase = phaseOf.get(id);
      if (phase) what.appendChild(html("span", "where", " · " + phaseLabel(phase)));
      panel.appendChild(what);
      // An action is described by its own transitions, even inside a closed phase.
      var isAction = nodes.has(id) && nodes.get(id).kind === "action";
      var next = !isAction ? edges.filter(function (edge) { return edge.from === id; })
        : doc.edges.map(function (edge, index) {
          return {
            from: edge.from, to: edge.to, outcome: edge.outcome, after: "",
            guard: formula(edge.guard), taken: state.taken.has(index),
          };
        }).filter(function (edge) { return edge.from === id; });
      var list = html("ul");
      next.forEach(function (edge) { list.appendChild(sentence(edge)); });
      panel.appendChild(list);
    });
  }

  function render() {
    var svg = document.getElementById("bh-svg");
    var live = running();
    var edges = mergedEdges();
    var plan = layout();
    var at = new Map(plan.rows.map(function (row) { return [row.id, row]; }));
    var hot = new Set(live.map(shownAs));
    if (state.selected && at.has(state.selected)) hot.add(state.selected);

    var widest = {"1": 0, "-1": 0};
    edges.forEach(function (edge) {
      var side = edge.outcome === "failure" ? -1 : 1;
      widest[side] = Math.max(widest[side], edgeText(edge).length);
    });
    var left = Math.round(130 + widest[-1] * CHAR);
    var width = left + BOX + Math.round(130 + widest[1] * CHAR);

    svg.textContent = "";
    svg.setAttribute("viewBox", "0 0 " + width + " " + plan.height);
    svg.setAttribute("width", width);
    svg.setAttribute("height", plan.height);
    svg.setAttribute("class", hot.size || state.taken.size ? "focused" : "");
    plan.frames.forEach(function (frame) {
      var active = frame.box.actions.some(function (id) { return live.indexOf(id) >= 0; });
      svg.appendChild(el("rect", {
        "class": "frame" + (active ? " has-running" : ""),
        x: left, y: frame.y, width: BOX, height: frame.h, rx: 6,
      }));
      var head = el("g", {"class": "row phase open", "data-id": frame.box.id, tabindex: "0",
        role: "button", "aria-expanded": "true", "aria-label": phaseLabel(frame.box)});
      head.appendChild(el("rect", {x: left, y: frame.y, width: BOX, height: HEAD, fill: "none",
        "pointer-events": "all"}));
      head.appendChild(el("text", {"class": "name", x: left + 12, y: frame.y + 21},
        "▾ " + clip(phaseLabel(frame.box), 30)));
      svg.appendChild(head);
    });
    var labelYs = {"1": [], "-1": []};
    edges.forEach(function (edge) {
      svg.appendChild(drawEdge(edge, at.get(edge.from), at.get(edge.to), left, hot.has(edge.from),
        labelYs));
    });
    plan.rows.forEach(function (row) { svg.appendChild(drawRow(row, left, live)); });
    drawNow(edges, live);

    var stale = document.getElementById("bh-stale");
    stale.hidden = state.stale === null;
    stale.textContent = state.stale === null ? "" :
      "Status is for another version of this tree (" + clip(state.stale, 22) +
      "), so it is not shown. This page has " + clip(doc.graph_hash, 22) + ".";
    var button = document.getElementById("bh-labels");
    button.textContent = state.labels === "operator" ? "Operator labels" : "Node names";
    button.setAttribute("aria-pressed", String(state.labels === "operator"));
  }

  // ------------------------------------------------------------- wiring ---

  function activate(target) {
    var row = target.closest ? target.closest(".row") : null;
    if (!row) return;
    var id = row.getAttribute("data-id");
    var isPhase = view.nodes.some(function (box) { return box.id === id && box.kind === "phase"; });
    if (isPhase && state.open.has(id)) {
      state.open.delete(id);
      state.selected = id;
    } else if (isPhase) {
      state.open.add(id);
      state.selected = null;
    } else {
      state.selected = state.selected === id ? null : id;
    }
    render();
    var again = document.querySelector('.row[data-id="' + id.replace(/[^\w-]/g, "") + '"]');
    if (again) again.focus();
  }

  function expandAll(open) {
    state.open = new Set(open === false ? [] : view.nodes.filter(function (box) {
      return box.kind === "phase";
    }).map(function (box) { return box.id; }));
    render();
  }

  function setLabels(mode) {
    state.labels = mode === "node" ? "node" : "operator";
    render();
  }

  var svgRoot = document.getElementById("bh-svg");
  svgRoot.addEventListener("click", function (event) { activate(event.target); });
  svgRoot.addEventListener("keydown", function (event) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      activate(event.target);
    }
  });
  document.getElementById("bh-labels").addEventListener("click", function () {
    setLabels(state.labels === "operator" ? "node" : "operator");
  });
  document.getElementById("bh-expand").addEventListener("click", function () { expandAll(true); });
  document.getElementById("bh-collapse").addEventListener("click", function () { expandAll(false); });
  document.getElementById("bh-follow").addEventListener("change", function (event) {
    state.follow = event.target.checked;
  });
  window.addEventListener("message", function (event) { receive(event.data); });

  document.getElementById("bh-title").textContent = doc.tree;
  document.getElementById("bh-meta").textContent =
    doc.tree + " · " + doc.source_format + " · " + doc.graph_hash;
  var notes = doc.diagnostics.filter(function (d) { return d.severity !== "info"; });
  if (notes.length) {
    var details = document.getElementById("bh-notes");
    details.hidden = false;
    details.querySelector("summary").textContent =
      notes.length + (notes.length === 1 ? " place" : " places") +
      " where this picture is approximate";
    notes.forEach(function (d) { details.querySelector("ul").appendChild(html("li", "", d.message)); });
  }

  window.beehaveViewer = {
    version: 1,
    graphHash: doc.graph_hash,
    setStatus: setStatus,
    setTerminal: function (name) { return setTerminal(name); },
    reset: reset,
    receive: receive,
    setLabels: setLabels,
    expandAll: expandAll,
  };
  render();
  if (window.parent !== window) {
    window.parent.postMessage({beehave: "ready", graph_hash: doc.graph_hash}, "*");
  }
})();
