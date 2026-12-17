// Beehave phase viewer. Plain JavaScript, no dependency, no network.
//
// It reads the graph document embedded in the page (the JSON that
// `beehave graph -f json` writes, version 3) and draws its phase view as a
// column of boxes, with transitions as arcs: success on the right, failure on
// the left. A guard is a list of alternatives, each a list of terms: it holds
// when every term of one alternative does.
//
// The graph can have loops, halted transitions and parallel regions:
//   - a loop is a dotted arc back, marked ↻; an action that is tried again
//     has a small arc from itself to itself;
//   - a halted transition (the action was stopped while it ran) is a thick
//     arc on the right; when several boxes are halted into the same box for
//     the same reason, they share one rail and one label;
//   - a parallel region is a dashed frame around its actions inside an open
//     phase; a region that runs several phases at once is a box of its own.
// A host page drives it through `window.beehaveViewer`:
//
//   viewer.setStatus({action: "a4", status: "running"})  // or success, failure, idle
//   viewer.setTerminal("SUCCESS")                        // or "FAILURE", null
//   viewer.reset()
//   viewer.receive('{"action":"a4","status":"running"}') // the same, as JSON lines
//
// The same JSON lines arrive through window.postMessage, for an <iframe>.
// When the page was made with an allowed origin (data-allowed-origin on the
// root element), only messages from the parent window at that origin are
// taken, and "ready" is posted to that origin only. Without one, any window
// that holds a reference to this one can send events.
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
  var END = 24; // height of the end of a region's branches
  var RAIL = 150; // from the boxes to the first rail of halted transitions

  var doc = JSON.parse(document.getElementById("beehave-graph").textContent);
  var view = doc.phase_view;
  var nodes = new Map(doc.nodes.map(function (node) { return [node.id, node]; }));
  var order = new Map(doc.nodes.map(function (node, index) { return [node.id, index]; }));
  var BRANCH_ENDS = ["branch_success", "branch_failure"];

  // What a phase visit holds, in document order: its actions, the parallel
  // regions that are inside it, and the two ends of the branches of each.
  function members(box) {
    var regions = box.regions || [];
    return doc.nodes.filter(function (node) {
      return box.actions.indexOf(node.id) >= 0 || regions.indexOf(node.id) >= 0 ||
        (BRANCH_ENDS.indexOf(node.kind) >= 0 && regions.indexOf(node.region) >= 0);
    }).map(function (node) { return node.id; });
  }

  var phaseOf = new Map();
  view.nodes.forEach(function (box) {
    if (box.kind !== "phase") return;
    box.members = members(box);
    box.members.forEach(function (id) { phaseOf.set(id, box); });
  });
  // The edges of the phase view, by the boxes they join, their outcome and their branch.
  var phaseEdges = new Map(view.edges.map(function (edge) { return [edgeKey(edge), edge]; }));

  function edgeKey(edge) {
    var branch = edge.branch === undefined ? null : edge.branch;
    return edge.from + "\n" + edge.to + "\n" + edge.outcome + "\n" + branch;
  }

  // The transitions that go round a loop: back to their own source, or back
  // to an earlier vertex from which the source is reached again. A halted
  // transition is never one: it is drawn as halted.
  var loops = (function () {
    var next = new Map();
    doc.edges.forEach(function (edge) {
      if (edge.outcome === "halted") return;
      if (!next.has(edge.from)) next.set(edge.from, []);
      next.get(edge.from).push(edge.to);
    });
    function reaches(from, to) {
      var seen = new Set([from]);
      var todo = [from];
      while (todo.length) {
        var id = todo.pop();
        if (id === to) return true;
        (next.get(id) || []).forEach(function (other) {
          if (!seen.has(other)) { seen.add(other); todo.push(other); }
        });
      }
      return false;
    }
    var found = new Set();
    doc.edges.forEach(function (edge, index) {
      if (edge.outcome === "halted" || edge.from === "start") return;
      if (edge.from === edge.to ||
          (order.get(edge.to) < order.get(edge.from) && reaches(edge.to, edge.from))) {
        found.add(index);
      }
    });
    return found;
  })();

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
    if (phase) return phaseLabel(phase);
    var node = nodes.get(id);
    // The end of a branch is named after its region: "Searching: branch succeeded".
    if (BRANCH_ENDS.indexOf(node.kind) >= 0 && nodes.has(node.region)) {
      return actionLabel(nodes.get(node.region)) + ": " + node.label;
    }
    return actionLabel(node);
  }

  // "halted" is a word of the tree; an operator reads "interrupted".
  function haltedWord() {
    return state.labels === "operator" ? "interrupted" : "halted";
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
  // like beehave.phase_view does, for the boxes that are shown now. A
  // transition inside a closed phase is not drawn; one from an action that is
  // shown back to itself is: the action is tried again.
  function mergedEdges() {
    var groups = new Map();
    doc.edges.forEach(function (edge, index) {
      var from = shownAs(edge.from);
      var to = shownAs(edge.to);
      if (from === to && (edge.from !== edge.to || from !== edge.from)) return;
      var group = {
        from: from, to: to, outcome: edge.outcome, via: [],
        branch: edge.branch === undefined ? null : edge.branch,
      };
      var key = edgeKey(group);
      if (!groups.has(key)) groups.set(key, group);
      groups.get(key).via.push(index);
    });
    var merged = Array.from(groups.values());
    merged.forEach(function (edge) {
      edge.guard = mergedGuard(edge);
      edge.taken = edge.via.some(function (index) { return state.taken.has(index); });
      edge.loop = edge.via.every(function (index) { return loops.has(index); });
    });
    // Two edges that leave one box with the same words name the action they leave from.
    merged.forEach(function (edge) {
      var twins = merged.filter(function (other) {
        return other.from === edge.from && other.outcome === edge.outcome &&
          other.branch === edge.branch && other.guard === edge.guard;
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

  function matching(from, outcome, to) {
    var found = [];
    doc.edges.forEach(function (edge, index) {
      if (edge.from === from && edge.to === to && (outcome === undefined || edge.outcome === outcome)) {
        found.push(index);
      }
    });
    return found;
  }

  // Mark the transitions a step of the run took. A step into a parallel
  // region goes through the region (the action is the start of a branch), and
  // a step out of one goes through the end of a branch; the second is marked
  // only when one transition of the region leads to the target, so that the
  // page never shows a way the run may not have taken.
  function take(from, outcome, to) {
    var direct = matching(from, outcome, to);
    var source = nodes.get(from);
    var target = nodes.get(to);
    if (!direct.length && target && target.region) {
      var entering = matching(from, outcome, target.region);
      var starts = matching(target.region, null, to);
      if (entering.length && starts.length) direct = entering.concat(starts);
    }
    if (!direct.length && source && source.region) {
      var end = source.region + "_" + outcome;
      var ending = matching(from, outcome, end);
      var leaving = matching(source.region, undefined, to);
      if (ending.length && leaving.length === 1) direct = ending.concat(leaving);
    }
    direct.forEach(function (index) { state.taken.add(index); });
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
    // An action that goes idle while it runs was halted: what starts next
    // follows its halted transition.
    if (event.status === "idle" && state.status.get(id) === "running") {
      state.last = {id: id, outcome: "halted"};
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
      return drawOnce(function () {
        return message.split("\n").filter(function (line) { return line.trim(); })
          .map(function (line) {
            try { return receive(JSON.parse(line)); } catch (error) { return false; }
          }).every(Boolean);
      });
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
    if (!node || (node.kind !== "action" && node.kind !== "parallel")) return label(id);
    var lines = [node.label + " (" + id + ")"];
    if (node.operator && node.operator.label) lines.push(node.operator.label);
    if (node.tree_node) lines.push(node.tree_node.path);
    Object.keys(node.ports).forEach(function (port) { lines.push(port + " = " + node.ports[port]); });
    node.notes.forEach(function (note) { lines.push(note); });
    return lines.join("\n");
  }

  // How many parallel regions of the same phase visit a vertex is in.
  function depth(id, box) {
    var count = 0;
    var region = nodes.get(id).region;
    while (region && box.members.indexOf(region) >= 0) {
      count += 1;
      region = nodes.get(region).region;
    }
    return count;
  }

  // The rows, top to bottom. An open phase is a frame around what it holds,
  // and a parallel region inside it is a frame around its branches.
  function layout() {
    var rows = [];
    var frames = [];
    var groups = [];
    var y = 16;
    view.nodes.forEach(function (box) {
      if (box.kind === "phase" && state.open.has(box.id)) {
        var frame = {box: box, y: y};
        var open = [];
        y += HEAD;
        box.members.forEach(function (id) {
          var node = nodes.get(id);
          var level = depth(id, box);
          var isEnd = BRANCH_ENDS.indexOf(node.kind) >= 0;
          var h = isEnd ? END : ROW;
          if (node.kind === "parallel") {
            open.push({id: id, y: y - 4, inset: INSET * (level + 1) - 6});
          }
          rows.push({
            id: id, kind: node.kind, inside: box, y: y, h: h, inset: INSET * (level + 1),
          });
          y += h + 8;
          if (node.kind === "branch_failure") {
            // The last vertex of a region: its frame closes here.
            var group = open.pop();
            if (group) {
              group.h = y - group.y - 2;
              groups.push(group);
              y += 4;
            }
          }
        });
        frame.h = y - frame.y + 2;
        frames.push(frame);
        y += 2 + GAP;
      } else {
        var height = box.kind === "phase" ? PHASE : BRANCH_ENDS.indexOf(box.kind) >= 0 ? END : ROW;
        rows.push({id: box.id, kind: box.kind, box: box, y: y, h: height, inset: 0});
        y += height + GAP;
      }
    });
    return {rows: rows, frames: frames, groups: groups, height: y};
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
    if (!row.inside && ["action", "parallel"].concat(BRANCH_ENDS).indexOf(row.kind) >= 0) {
      classes.push("unphased");
    }
    var x = left + row.inset;
    var w = BOX - 2 * row.inset;
    var group = el("g", {
      "class": classes.join(" "), "data-id": row.id, tabindex: "0", role: "button",
      "aria-label": label(row.id) + (status ? ", " + status : ""),
    });
    group.appendChild(el("title", {}, tooltip(row.id)));
    var round = ["phase", "action", "parallel"].indexOf(row.kind) >= 0 ? 5 : row.h / 2;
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
    } else if (row.kind === "parallel") {
      // A parallel region: what is below it, up to the ends of its branches, runs at once.
      group.appendChild(el("text", {"class": "name", x: x + 12, y: middle + 4.5},
        "∥ " + clip(actionLabel(nodes.get(row.id)), 30)));
    } else if (BRANCH_ENDS.indexOf(row.kind) >= 0) {
      group.appendChild(el("text", {
        "class": "name", x: x + w / 2, y: middle + 4, "text-anchor": "middle",
      }, clip(row.inside ? nodes.get(row.id).label : label(row.id), 40)));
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

  // Where an arc runs: its two ends, how far it bulges out, and where its
  // label starts (on the right) or ends (on the left).
  function arcShape(edge, from, to, left) {
    var right = edge.outcome !== "failure";
    var side = right ? 1 : -1;
    var x1 = left + (right ? BOX - from.inset : from.inset);
    var x2 = left + (right ? BOX - to.inset : to.inset);
    var y1;
    var y2;
    var bulge;
    if (from === to) {
      // The action is tried again: a small arc from the box back to itself.
      y1 = from.y + 7;
      y2 = from.y + from.h - 7;
      bulge = 30;
    } else {
      var down = to.y > from.y;
      y1 = from.y + from.h / 2 + (down ? 7 : -7);
      y2 = to.y + to.h / 2 + (down ? -7 : 7);
      bulge = Math.max(26, Math.min(110, 16 + Math.abs(y2 - y1) * 0.22));
    }
    return {
      side: side, x1: x1, x2: x2, y1: y1, y2: y2, bulge: bulge,
      labelX: (x1 + x2) / 2 + side * (0.75 * bulge + 6),
    };
  }

  // The line a label is written on: as near to `y` as it can be without
  // sharing a line with another label of its column, and without sitting on
  // a stroke that crosses the column (the stubs of a rail). It only moves down.
  function labelLine(y, column) {
    var moved = true;
    while (moved) {
      moved = false;
      column.labels.forEach(function (used) {
        if (Math.abs(used - y) < 14) { y = used + 14; moved = true; }
      });
      column.strokes.forEach(function (stroke) {
        // The text is about 10 above its baseline and 3 below; a stroke is up to 4.5 thick.
        if (stroke > y - 17 && stroke < y + 10) { y = stroke + 17; moved = true; }
      });
    }
    column.labels.push(y);
    return y;
  }

  function drawEdge(edge, from, to, left, hot, columns) {
    var arc = arcShape(edge, from, to, left);
    var side = arc.side;
    var kind = edgeKind(edge);
    var group = el("g", {
      "class": "link" + (hot ? " hot" : "") + (edge.taken ? " taken" : "") +
        (edge.loop ? " loop" : ""),
      "data-from": edge.from,
    });
    var out = Math.max(arc.x1 * side, arc.x2 * side) * side + side * arc.bulge;
    group.appendChild(el("path", {
      "class": "edge " + kind + (edge.loop ? " loop" : ""),
      d: "M" + arc.x1 + " " + arc.y1 + " C" + out + " " + arc.y1 + " " + out + " " + arc.y2 +
        " " + (arc.x2 + side * 9) + " " + arc.y2,
    }));
    group.appendChild(el("path", {
      "class": "head " + kind,
      d: "M" + arc.x2 + " " + arc.y2 + " l" + side * 10 + " -5 v10 z",
    }));
    var text = edgeText(edge);
    if (text) {
      var y = labelLine((arc.y1 + arc.y2) / 2 + 4, columns[side]);
      group.appendChild(el("text", {
        "class": "guard", x: arc.labelX, y: y, "text-anchor": side > 0 ? "start" : "end",
      }, text));
    }
    return group;
  }

  // The heights at which a rail is joined: by the box it halts into, then by
  // each box it halts. A stroke runs from the boxes to the rail at each.
  function railJoins(rail, at) {
    var to = at.get(rail.to);
    return [to.y + to.h / 2].concat(rail.edges.map(function (edge) {
      var from = at.get(edge.from);
      return from.y + from.h / 2;
    }));
  }

  // Several boxes halted into one box for one reason: a stub from each to a
  // shared rail on the right, one arrow from the rail into the target, and
  // the reason written once, to the right of every rail (`labelX`).
  function drawRail(rail, at, left, x, hot, labelX, column) {
    var to = at.get(rail.to);
    var taken = rail.edges.some(function (edge) { return edge.taken; });
    var isHot = rail.edges.some(function (edge) { return hot.has(edge.from); });
    var group = el("g", {
      "class": "link rail" + (isHot ? " hot" : "") + (taken ? " taken" : ""),
      "data-from": rail.edges.map(function (edge) { return edge.from; }).join(" "),
      "data-to": rail.to,
    });
    var yTo = to.y + to.h / 2;
    var ys = [yTo];
    rail.edges.forEach(function (edge) {
      var from = at.get(edge.from);
      var y = from.y + from.h / 2;
      ys.push(y);
      group.appendChild(el("path", {
        "class": "edge halted stub" + (edge.taken ? " taken" : ""), "data-from": edge.from,
        d: "M" + (left + BOX - from.inset) + " " + y + " H" + x,
      }));
    });
    var x2 = left + BOX - to.inset;
    group.appendChild(el("path", {
      "class": "edge halted",
      d: "M" + x + " " + Math.min.apply(null, ys) + " V" + Math.max.apply(null, ys) +
        " M" + x + " " + yTo + " H" + (x2 + 9),
    }));
    group.appendChild(el("path", {"class": "head halted", d: "M" + x2 + " " + yTo + " l10 -5 v10 z"}));
    group.appendChild(el("text", {
      "class": "guard", x: labelX, y: labelLine(yTo - 8, column), "text-anchor": "start",
    }, rail.text));
    return group;
  }

  function edgeKind(edge) {
    return edge.outcome || (edge.branch !== null && edge.branch !== undefined ? "branch" : "start");
  }

  // The words on an arc: whose outcome it is when that is not obvious, then
  // the guard. A halted arc says so (`halted because battery critical`), the
  // start of a branch names it, and a loop is marked ↻.
  function edgeText(edge) {
    var guard = edge.guard;
    if (edge.outcome === "halted") {
      guard = haltedWord() + (guard ? " because " + guard : "");
    } else if (edge.branch !== null && edge.branch !== undefined) {
      guard = "branch " + (edge.branch + 1) + (guard ? " if " + guard : "");
    }
    var text = [edge.after && "after " + edge.after, guard].filter(Boolean).join(": ");
    return edge.loop ? ("↻ " + text).trim() : text;
  }

  // One thing that can happen next, as a sentence:
  //   on success, if battery OK → Flying to the survey point
  //   on failure, while fewer than 3 attempts failed → again
  //   if halted because battery critical → Emergency landing
  //   starts branch 1 → Scanning
  function sentence(edge) {
    var isBranch = edge.branch !== null && edge.branch !== undefined;
    var item = html("li", edgeKind(edge) + (edge.loop ? " loop" : ""));
    var lead;
    var joiner = edge.loop ? ", while " : ", if ";
    if (edge.outcome === "halted") {
      lead = "if " + haltedWord();
      joiner = " because ";
    } else if (isBranch) {
      lead = "starts branch " + (edge.branch + 1);
    } else {
      lead = edge.outcome ? "on " + edge.outcome : "first";
    }
    if (edge.after) lead += " of " + edge.after;
    item.appendChild(document.createTextNode(lead));
    if (edge.guard) {
      item.appendChild(document.createTextNode(joiner));
      item.appendChild(html("span", "if", edge.guard));
    }
    item.appendChild(document.createTextNode(" → "));
    var again = edge.loop && edge.from === edge.to;
    var target = again ? "again" : (edge.loop ? "back to " : "") + label(edge.to);
    item.appendChild(html("span", "to", target));
    var phase = phaseOf.get(edge.to);
    if (phase && !again) item.appendChild(html("span", "where", " · " + phaseLabel(phase)));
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
      // A vertex of the graph is described by its own transitions, even
      // inside a closed phase; a phase by the edges that leave its box.
      var isVertex = nodes.has(id) && ["action", "parallel"].indexOf(nodes.get(id).kind) >= 0;
      var next = !isVertex ? edges.filter(function (edge) { return edge.from === id; })
        : doc.edges.map(function (edge, index) {
          return {
            from: edge.from, to: edge.to, outcome: edge.outcome, after: "",
            branch: edge.branch === undefined ? null : edge.branch, loop: loops.has(index),
            guard: formula(edge.guard), taken: state.taken.has(index),
          };
        }).filter(function (edge) { return edge.from === id; });
      var region = nodes.has(id) && nodes.get(id).kind === "parallel" ? nodes.get(id) : null;
      if (region) region.notes.forEach(function (note) { panel.appendChild(html("p", "where", note)); });
      var list = html("ul");
      next.forEach(function (edge) { list.appendChild(sentence(edge)); });
      panel.appendChild(list);
    });
  }

  // Drawing is the expensive part. A text of many events is one drawing, and
  // so is everything that arrives by postMessage before the next frame: a
  // window that floods this one cannot keep it busy drawing.
  var holding = 0; // how many callers asked to draw once, when they are done
  var pending = false; // something changed while drawing was held
  var frame = null; // the animation frame that will draw what postMessage changed

  function render() {
    if (holding) pending = true;
    else draw();
  }

  function drawOnce(change) {
    holding += 1;
    try {
      return change();
    } finally {
      holding -= 1;
      if (!holding && pending) draw();
    }
  }

  function draw() {
    pending = false;
    var svg = document.getElementById("bh-svg");
    var live = running();
    var edges = mergedEdges();
    var plan = layout();
    var at = new Map(plan.rows.map(function (row) { return [row.id, row]; }));
    var hot = new Set(live.map(shownAs));
    if (state.selected && at.has(state.selected)) hot.add(state.selected);

    // Halted transitions into one box that read the same share a rail.
    var rails = [];
    var byReason = new Map();
    edges.forEach(function (edge) {
      if (edge.outcome !== "halted" || edge.from === edge.to) return;
      var key = edge.to + "\n" + edgeText(edge);
      if (!byReason.has(key)) byReason.set(key, {to: edge.to, text: edgeText(edge), edges: []});
      byReason.get(key).edges.push(edge);
    });
    byReason.forEach(function (rail) {
      if (rail.edges.length < 2) return;
      rails.push(rail);
      rail.edges.forEach(function (edge) { edge.rail = rail; });
    });

    var widest = {"1": 0, "-1": 0};
    edges.forEach(function (edge) {
      var side = edge.outcome === "failure" ? -1 : 1;
      if (!edge.rail) widest[side] = Math.max(widest[side], edgeText(edge).length);
    });
    var left = Math.round(130 + widest[-1] * CHAR);
    var room = 130 + widest[1] * CHAR;
    // The rails stand to the right of every label of the arcs, so that no
    // label is written across one. `reach` is how far those labels go.
    var reach = 0;
    edges.forEach(function (edge) {
      var text = edge.rail || edge.outcome === "failure" ? "" : edgeText(edge);
      if (!text) return;
      var arc = arcShape(edge, at.get(edge.from), at.get(edge.to), left);
      reach = Math.max(reach, arc.labelX + text.length * CHAR - (left + BOX));
    });
    var firstRail = Math.max(RAIL, Math.ceil(reach) + 16);
    var railLabelX = left + BOX + firstRail + 18 * (rails.length - 1) + 8;
    rails.forEach(function (rail) {
      room = Math.max(room, railLabelX - left - BOX + 8 + rail.text.length * CHAR);
    });
    var width = left + BOX + Math.round(room);

    svg.textContent = "";
    svg.setAttribute("viewBox", "0 0 " + width + " " + plan.height);
    svg.setAttribute("width", width);
    svg.setAttribute("height", plan.height);
    svg.setAttribute("class", hot.size || state.taken.size ? "focused" : "");
    plan.frames.forEach(function (frame) {
      var active = frame.box.members.some(function (id) { return live.indexOf(id) >= 0; });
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
    plan.groups.forEach(function (group) {
      svg.appendChild(el("rect", {
        "class": "region", "data-region": group.id,
        x: left + group.inset, y: group.y, width: BOX - 2 * group.inset, height: group.h, rx: 6,
      }));
    });
    // One column of labels on each side of the boxes, and one to the right
    // of the rails. The stubs of the rails cross the column on the right.
    var columns = {
      "1": {labels: [], strokes: []}, "-1": {labels: [], strokes: []},
      rails: {labels: [], strokes: []},
    };
    rails.forEach(function (rail, index) {
      columns[1].strokes = columns[1].strokes.concat(railJoins(rail, at));
      svg.appendChild(drawRail(rail, at, left, left + BOX + firstRail + 18 * index, hot,
        railLabelX, columns.rails));
    });
    edges.forEach(function (edge) {
      if (edge.rail) return;
      svg.appendChild(drawEdge(edge, at.get(edge.from), at.get(edge.to), left, hot.has(edge.from),
        columns));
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
  // The origin the page was made for, or null: then any window may send events.
  var allowedOrigin = document.documentElement.getAttribute("data-allowed-origin");

  window.addEventListener("message", function (event) {
    if (allowedOrigin !== null &&
        (event.origin !== allowedOrigin || event.source !== window.parent)) {
      return;
    }
    holding += 1;
    try {
      receive(event.data);
    } finally {
      holding -= 1;
    }
    if (pending && frame === null) {
      frame = window.requestAnimationFrame(function () {
        frame = null;
        if (pending && !holding) draw();
      });
    }
  });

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
    window.parent.postMessage(
      {beehave: "ready", graph_hash: doc.graph_hash}, allowedOrigin === null ? "*" : allowedOrigin
    );
  }
})();
