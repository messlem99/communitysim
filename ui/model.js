const $ = id => document.getElementById(id);

const styles = {
  battery: ["Battery", "▰", "storage"],
  solar: ["Solar PV", "✳", "generation"],
  load: ["Load", "⌁", "demand"],
  charger: ["EV charger", "↯", "demand"],
  heatpump: ["Heat pump", "◈", "demand"],
  gain: ["Gain", "×", "signal"],
  delay: ["Delay", "◷", "signal"],
  meter: ["Meter", "◉", "network"],
  "feeder bus": ["Feeder bus", "∴", "network"],
};

export function blockStyle(kind) {
  const key = kind.toLowerCase();
  return Object.hasOwn(styles, key) ? styles[key] : [kind.replace(/^:/, "").replaceAll("_", " "), "◇", "signal"];
}

const GRID = 16;
const snap = value => Math.max(GRID, Math.round(value / GRID) * GRID);

function selectOptions(element, values, placeholder) {
  const prior = element.value;
  element.replaceChildren(new Option(placeholder, ""), ...values.map(value => new Option(value, value)));
  if (values.includes(prior)) element.value = prior;
}

export class Diagram {
  constructor(disconnect, edit, add, reveal) {
    this.from = $("wire-output");
    this.to = $("wire-input");
    this.board = $("board");
    this.area = $("graph-area");
    this.disconnect = disconnect;
    this.edit = edit;
    this.reveal = reveal;
    this.add = add;
    this.buttons = new Map();
    this.blocks = new Map();
    this.positions = new Map();
    this.zoom = 1;
    this.scope = "";
    $("graph-scope").onchange = () => this.openScope($("graph-scope").value);
    this.draw = this.draw.bind(this);
    $("fit-graph").onclick = () => {
      this.positions.clear();
      this.layout();
      this.fit();
      this.saveLayout();
    };
    $("canvas-minus").onclick = () => this.scale(this.zoom / 1.2);
    $("canvas-plus").onclick = () => this.scale(this.zoom * 1.2);
    $("canvas-fit").onclick = () => this.fit();
    this.from.onchange = () => this.update();
    this.to.onchange = () => this.update();
    $("clear-wire").onclick = () => {
      this.from.value = this.to.value = "";
      this.update();
    };
    this.board.addEventListener("scroll", this.draw);
    this.board.addEventListener("wheel", event => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      const bounds = this.board.getBoundingClientRect();
      this.scale(this.zoom * (event.deltaY < 0 ? 1.1 : 1 / 1.1),
        event.clientX - bounds.left, event.clientY - bounds.top);
    }, {passive: false});
    this.board.addEventListener("pointerdown", event => {
      if (event.button !== 1 && (event.button !== 0 || event.target.closest("button, .block"))) return;
      const x = event.clientX + this.board.scrollLeft;
      const y = event.clientY + this.board.scrollTop;
      this.drag(event, this.board, current => {
        this.board.scrollLeft = x - current.clientX;
        this.board.scrollTop = y - current.clientY;
      });
    });
    this.board.ondragover = event => {
      if (event.dataTransfer.types.includes("application/x-community-component")) {
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
      }
    };
    this.board.ondrop = event => {
      const kind = event.dataTransfer.getData("application/x-community-component");
      if (!kind) return;
      event.preventDefault();
      const bounds = this.board.getBoundingClientRect();
      this.add(kind, {
        x: snap((event.clientX - bounds.left + this.board.scrollLeft) / this.zoom),
        y: snap((event.clientY - bounds.top + this.board.scrollTop) / this.zoom),
      });
    };
    new ResizeObserver(() => this.resize()).observe(this.board);
  }

  drag(event, element, motion, release = () => {}) {
    element.setPointerCapture(event.pointerId);
    element.classList.add("dragging");
    element.onpointermove = motion;
    element.onlostpointercapture = () => {
      element.classList.remove("dragging");
      element.onpointermove = null;
      release();
    };
  }

  layout() {
    if (!this.manifest) return;
    const columns = new Map(), next = new Map();
    const height = block => Math.max(block.offsetHeight,
      Number.parseFloat(block.querySelector(".block-title").style.minHeight) + 32, 68);
    for (const [name, block] of this.blocks) {
      const col = name.startsWith("meter/") ? 1 : name === "grid/slack" ? 2 : name.startsWith("grid/") ? 3 : 0;
      columns.set(name, col);
      const point = this.positions.get(name);
      if (point) next.set(col, Math.max(next.get(col) ?? 48, point.y + height(block) + 32));
    }
    for (const [name, block] of this.blocks) {
      const col = columns.get(name);
      if (!this.positions.has(name)) {
        const y = snap(next.get(col) ?? 48);
        this.positions.set(name, {x: 48 + col * 216, y});
        next.set(col, y + height(block) + 32);
      }
      const {x, y} = this.positions.get(name);
      block.style.left = x + "px";
      block.style.top = y + "px";
    }
    this.resize();
  }

  openScope(scope) {
    this.saveLayout();
    this.scope = scope;
    this.render(this.installation, this.manifest);
    this.restoreLayout();
    this.layout();
    this.fit();
  }

  resize() {
    if (!this.board.clientWidth) return;
    const blocks = [...this.blocks.values()];
    this.width = Math.max(160, ...blocks.map(block => block.offsetLeft + block.offsetWidth + 48));
    this.height = Math.max(112, ...blocks.map(block => block.offsetTop + block.offsetHeight + 48));
    this.area.style.width = Math.max(this.board.clientWidth, this.width * this.zoom) + "px";
    this.area.style.height = Math.max(this.board.clientHeight, this.height * this.zoom) + "px";
    this.area.style.setProperty("--zoom", this.zoom);
    this.draw();
  }

  scale(value, x = this.board.clientWidth / 2, y = this.board.clientHeight / 2) {
    const old = this.zoom;
    this.zoom = Math.max(.25, Math.min(1.75, value));
    $("canvas-zoom").value = Math.round(this.zoom * 100) + "%";
    this.resize();
    this.board.scrollLeft = (this.board.scrollLeft + x) * this.zoom / old - x;
    this.board.scrollTop = (this.board.scrollTop + y) * this.zoom / old - y;
    this.draw();
  }

  fit() {
    if (!this.board.clientWidth) return;
    this.resize();
    this.scale(Math.min(1, this.board.clientWidth / this.width, this.board.clientHeight / this.height), 0, 0);
    this.board.scrollTo(0, 0);
  }

  layoutKey() {
    return "communitysim.layout:" + (this.projectId ?? "") + ":" + JSON.stringify([...this.blocks].map(([name, block]) =>
      [name, block.dataset.kind]).sort(([a], [b]) => a.localeCompare(b)));
  }

  snapshotLayout() {
    this.saveLayout();
    const prefix = "communitysim.layout:" + (this.projectId ?? "") + ":";
    const views = {};
    for (const key of Object.keys(localStorage)) {
      if (!key.startsWith(prefix)) continue;
      try { Object.defineProperty(views, key.slice(prefix.length), {value: JSON.parse(localStorage.getItem(key)), enumerable: true}); }
      catch { /* An unreadable layout can be replaced by automatic positioning. */ }
    }
    return {scope: this.scope, views};
  }

  applyLayout(snapshot) {
    const prefix = "communitysim.layout:" + (this.projectId ?? "") + ":";
    const valid = pairs => Array.isArray(pairs) && pairs.every(pair => Array.isArray(pair) &&
      typeof pair[0] === "string" && pair[1] &&
      [pair[1].x, pair[1].y].every(value => Number.isSafeInteger(value) && value >= GRID && value <= 1e6));
    if (valid(snapshot)) {
      this.positions = new Map(snapshot.filter(([name]) => this.blocks.has(name)));
      this.saveLayout();
      return;
    }
    if (snapshot?.views && typeof snapshot.views === "object") {
      for (const key of Object.keys(localStorage)) if (key.startsWith(prefix)) localStorage.removeItem(key);
      for (const [view, layout] of Object.entries(snapshot.views)) {
        if (view.startsWith("[") && view.length <= 1e6 && valid(layout)) {
          try { localStorage.setItem(prefix + view, JSON.stringify(layout)); }
          catch { break; }
        }
      }
      this.scope = typeof snapshot.scope === "string" ? snapshot.scope : "";
      this.positions.clear();
      this.render(this.installation, this.manifest);
    }
    this.restoreLayout();
  }

  saveLayout() {
    try {
      localStorage.setItem(this.layoutKey(), JSON.stringify([...this.positions]));
    } catch {
      // The canvas remains usable when storage is disabled or full.
    }
  }

  restoreLayout() {
    try {
      const pairs = JSON.parse(localStorage.getItem(this.layoutKey()) ?? "[]");
      this.positions = new Map(pairs.filter(([name, point]) => this.blocks.has(name) &&
        point && [point.x, point.y].every(value => Number.isSafeInteger(value) && value >= GRID && value <= 1e6)));
    } catch {
      this.positions.clear();
    }
  }

  reset() {
    this.scope = "";
    this.positions.clear();
    this.selected = null;
    this.zoom = 1;
    this.board.scrollTo(0, 0);
    $("canvas-zoom").value = "100%";
  }

  update() {
    const source = this.from.value;
    const unit = this.manifest.outputs[source]?.unit;
    selectOptions(this.to, this.targets.filter(name => !unit ||
      (this.inputs[name].unit === unit && (!/^(meter|grid|branch)\//.test(source) || this.inputs[name].deferred))),
    "Choose input");
    for (const [direction, name, element] of this.buttons.values()) {
      element.setAttribute("aria-pressed", String(name === (direction === "out" ? source : this.to.value)));
    }
  }

  render(installation, manifest) {
    this.manifest = manifest;
    this.installation = installation;
    this.inputs = manifest.topology.inputs;
    const scopes = new Set([""]);
    for (const name of Object.keys(manifest.topology.devices)) {
      const parts = name.split("/");
      for (let i = 1; i < parts.length; i++) scopes.add(parts.slice(0, i).join("/"));
    }
    if (!scopes.has(this.scope)) this.scope = "";
    const scope = $("graph-scope");
    scope.replaceChildren(...[...scopes].map(name => new Option(name || "Installation", name)));
    scope.value = this.scope;
    scope.disabled = scopes.size < 2;
    const subnet = this.scope ? this.scope + "/" : "";
    const parent = name => name.slice(0, name.lastIndexOf("."));
    const direct = name => name.startsWith(subnet) && !name.slice(subnet.length).includes("/");
    this.visiblePorts = new Map();
    const addPort = (path, direction, name, spec, label = name.split(".").at(-1)) => {
      if (!this.visiblePorts.has(path)) this.visiblePorts.set(path, {in: [], out: []});
      this.visiblePorts.get(path)[direction].push([name, spec, label]);
    };
    for (const [direction, entries] of [["in", this.inputs], ["out", manifest.outputs]]) {
      for (const [name, spec] of Object.entries(entries)) {
        const path = parent(name);
        if (direct(path) || (!this.scope && /^(meter|grid)\//.test(path))) addPort(path, direction, name, spec);
      }
      for (const [alias, name] of Object.entries(manifest.topology.aliases)) {
        if (entries[name] && direct(parent(alias))) addPort(parent(alias), direction, name, entries[name], alias.split(".").at(-1));
      }
    }
    this.targets = Object.keys(this.inputs).filter(name => {
      const port = this.inputs[name];
      return !port.source && !port.ems && !Object.hasOwn(manifest.voltage_inputs ?? {}, name);
    });
    this.buttons.clear();
    this.blocks.clear();
    selectOptions(this.from, Object.keys(manifest.outputs), "Choose output");
    const graph = $("blocks");
    graph.replaceChildren();
    for (const [name, device] of Object.entries(manifest.topology.devices)) {
      if (direct(name)) graph.append(this.block(name, device.type, device.meter ? `Meter ${device.meter}` : "Signal processing"));
    }
    for (const name of scopes) {
      if (name && name !== this.scope && direct(name)) graph.append(this.block(name, "Subsystem", "Open contents"));
    }
    if (!this.scope) {
      for (const [name, owner] of Object.entries(manifest.topology.meters)) {
        graph.append(this.block("meter/" + name, "Meter", `Owner ${owner}`));
      }
      for (const name of manifest.topology.buses) graph.append(this.block("grid/" + name, "Feeder bus", "Balanced AC"));
    }
    for (const name of this.positions.keys()) {
      if (!this.blocks.has(name)) this.positions.delete(name);
    }
    this.layout();
    this.select(this.blocks.has(this.selected) ? this.selected : null);
    $("canvas-count").textContent = this.blocks.size + (this.blocks.size === 1 ? " block" : " blocks");
    if (!graph.children.length) {
      const empty = document.createElement("p");
      empty.className = "canvas-empty";
      empty.textContent = "Choose a component from the palette to build your model.";
      graph.append(empty);
    }
    const aliases = manifest.topology.aliases;
    const editable = new Map(Object.entries(installation.signals ?? {}).map(
      ([target]) => [aliases[target] ?? target, target]
    ));
    const links = $("connections");
    links.replaceChildren();
    for (const [target, definition] of Object.entries(this.inputs)) {
      if (!definition.source) continue;
      const row = document.createElement("div");
      row.className = "line";
      const names = document.createElement("span");
      names.textContent = `${definition.source} → ${target}${definition.deferred ? " · next interval" : ""}`;
      row.append(names);
      if (editable.has(target)) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.textContent = "Disconnect";
        remove.setAttribute("aria-label", `Disconnect ${target}`);
        remove.onclick = () => this.disconnect(editable.get(target));
        row.append(remove);
      }
      links.append(row);
    }
    this.update();
    this.draw();
  }

  block(path, model, detail) {
    const block = document.createElement("div");
    block.className = "block";
    block.dataset.path = path;
    block.dataset.kind = model;
    this.blocks.set(path, block);
    const title = document.createElement("button");
    title.type = "button";
    title.className = "block-title";
    const [label, icon, tone] = blockStyle(model);
    block.dataset.tone = tone;
    const symbol = document.createElement("span");
    symbol.className = "block-icon";
    symbol.setAttribute("aria-hidden", "true");
    symbol.textContent = icon;
    const name = document.createElement("span");
    name.className = "block-name";
    name.textContent = path;
    title.append(symbol, name);
    title.title = path + " · " + detail;
    title.setAttribute("aria-label", `Inspect ${path}`);
    title.onclick = () => {
      this.select(path);
      this.reveal();
    };
    if (model === "Subsystem") title.ondblclick = () => this.openScope(path);
    else if (this.installation.components?.[path]) title.ondblclick = () => this.edit(path);
    title.onpointerdown = event => {
      if (event.button !== 0) return;
      const position = this.positions.get(path);
      const startX = event.clientX, startY = event.clientY;
      this.drag(event, title, current => {
        const dx = (current.clientX - startX) / this.zoom;
        const dy = (current.clientY - startY) / this.zoom;
        this.move(path, {x: snap(position.x + dx), y: snap(position.y + dy)});
      }, () => this.saveLayout());
    };
    title.onkeydown = event => {
      const deltas = {ArrowLeft: [-GRID, 0], ArrowRight: [GRID, 0], ArrowUp: [0, -GRID], ArrowDown: [0, GRID]};
      if (!event.altKey || !Object.hasOwn(deltas, event.key)) return;
      event.preventDefault();
      const {x, y} = this.positions.get(path);
      const [dx, dy] = deltas[event.key];
      this.move(path, {x: snap(x + dx), y: snap(y + dy)});
      this.saveLayout();
    };
    const info = document.createElement("p");
    info.textContent = label;
    const ports = document.createElement("div");
    ports.className = "ports";
    ports.setAttribute("aria-label", "Signal ports");
    for (const direction of ["in", "out"]) {
      const entries = this.visiblePorts.get(path)?.[direction] ?? [];
      const column = document.createElement("div");
      column.className = "port-column port-" + direction;
      for (const [name, spec, label] of entries) {
        const port = document.createElement("button");
        port.type = "button";
        port.title = `${label} · ${spec.unit}`;
        port.setAttribute("aria-label", `${direction === "in" ? "Input" : "Output"} ${name}`);
        port.disabled = direction === "in" && !this.targets.includes(name);
        if (direction === "out") {
          port.draggable = true;
          port.ondragstart = event => {
            this.draggedPort = name;
            event.dataTransfer.effectAllowed = "link";
            event.dataTransfer.setData("text/plain", name);
            this.from.value = name;
            this.update();
          };
          port.ondragend = () => {
            this.draggedPort = null;
            for (const [, , target] of this.buttons.values()) target.classList.remove("port-drop");
          };
        } else {
          port.ondragover = event => {
            if (!this.draggedPort || ![...this.to.options].some(option => option.value === name)) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = "link";
            port.classList.add("port-drop");
          };
          port.ondragleave = () => port.classList.remove("port-drop");
          port.ondrop = event => {
            if (!this.draggedPort || ![...this.to.options].some(option => option.value === name)) return;
            event.preventDefault();
            port.classList.remove("port-drop");
            this.to.value = name;
            this.update();
            $("wire").requestSubmit();
          };
        }
        port.onclick = () => {
          this.select(path);
          this.reveal();
          if (direction === "out") this.from.value = name;
          else if ([...this.to.options].some(option => option.value === name)) this.to.value = name;
          this.update();
        };
        column.append(port);
        this.buttons.set(direction + name, [direction, name, port]);
      }
      ports.append(column);
    }
    const count = Math.max(...[...ports.children].map(column => column.childElementCount));
    title.style.minHeight = Math.max(35, count * 15 + 11) + "px";
    block.append(title, info, ports);
    return block;
  }

  move(path, point) {
    this.positions.set(path, point);
    const block = this.blocks.get(path);
    block.style.left = point.x + "px";
    block.style.top = point.y + "px";
    this.resize();
  }

  select(path) {
    this.selected = path;
    const pane = $("block-inspector");
    const title = document.createElement("h3");
    title.textContent = path ?? "Inspect a block";
    pane.replaceChildren(title);
    for (const [name, block] of this.blocks) {
      block.classList.toggle("block-selected", name === path);
      block.querySelector(".block-title").setAttribute("aria-pressed", String(name === path));
    }
    if (!path) {
      const help = document.createElement("p");
      help.textContent = "Select a block to see its inputs, outputs, and parameters.";
      pane.append(help);
      return;
    }
    const device = this.manifest.topology.devices[path];
    if (device) {
      const metadata = document.createElement("p");
      metadata.textContent = device.meter ? `${device.type} · Meter ${device.meter}` : device.type;
      pane.append(metadata);
    }
    for (const [label, direction] of [["Inputs", "in"], ["Outputs", "out"]]) {
      const entries = this.visiblePorts.get(path)?.[direction] ?? [];
      if (!entries.length) continue;
      const heading = document.createElement("h4");
      heading.textContent = label;
      const list = document.createElement("dl");
      for (const [name, detail, alias] of entries) {
        const key = document.createElement("dt");
        key.textContent = `${alias} · ${detail.unit}`;
        const value = document.createElement("dd");
        value.textContent = detail.source ?? (detail.ems ? "EMS command" : detail.timestamp?.replace("_", " ") ?? (detail.deferred ? "Next interval" : "Scenario input"));
        list.append(key, value);
      }
      pane.append(heading, list);
    }
    if (this.blocks.get(path).dataset.kind === "Subsystem") {
      const open = document.createElement("button");
      open.type = "button";
      open.textContent = "Open subsystem";
      open.onclick = () => this.openScope(path);
      pane.append(open);
    }
    const settings = this.installation.components?.[path];
    if (settings) {
      const edit = document.createElement("button");
      edit.type = "button";
      edit.textContent = "Edit parameters";
      edit.onclick = () => this.edit(path);
      pane.append(edit);
    }
  }

  draw() {
    if (!this.inputs) return;
    const surface = $("wires");
    const bounds = this.area.getBoundingClientRect();
    const {clientWidth: width, clientHeight: height, scrollLeft: left, scrollTop: top} = this.board;
    if (!width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    surface.width = width * ratio;
    surface.height = height * ratio;
    surface.style.width = width + "px";
    surface.style.height = height + "px";
    surface.style.left = left + "px";
    surface.style.top = top + "px";
    const ctx = surface.getContext("2d");
    ctx.scale(ratio, ratio);
    const anchor = (element, side, vertical) => {
      const box = element.getBoundingClientRect();
      return [box[side] - bounds.left - left, box.top + box.height * vertical - bounds.top - top];
    };
    const wire = (source, target, color, dash) => {
      const [x1, y1] = source, [x2, y2] = target;
      const bend = Math.max(28 * this.zoom, Math.abs(x2 - x1) * .46);
      ctx.strokeStyle = color;
      ctx.setLineDash(dash);
      ctx.lineWidth = Math.max(1.4, this.zoom * 2);
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.bezierCurveTo(x1 + bend, y1, x2 - bend, y2, x2, y2);
      ctx.stroke();
    };
    const feeders = this.installation.feeder;
    const terminals = (block, side) => anchor(block.querySelector(".block-title"), side, .8);
    for (const [name, branch] of Object.entries(feeders?.branches ?? {})) {
      const from = this.blocks.get("grid/" + branch.parent), to = this.blocks.get("grid/" + name);
      if (from && to) wire(terminals(from, "right"), terminals(to, "left"), "#485d76", []);
    }
    for (const [meter, binding] of Object.entries(feeders?.meters ?? {})) {
      const from = this.blocks.get("meter/" + meter), to = this.blocks.get("grid/" + binding.bus);
      if (from && to) {
        const topCenter = block => {
          const box = block.querySelector(".block-title").getBoundingClientRect();
          return [box.left + box.width / 2 - bounds.left - left, box.top - bounds.top - top];
        };
        const [x1, y1] = topCenter(from), [x2, y2] = topCenter(to);
        const lane = Math.min(y1, y2) - 14 * this.zoom;
        ctx.strokeStyle = "#485d76";
        ctx.lineWidth = Math.max(1.4, this.zoom * 2);
        ctx.setLineDash([4, 4]);
        ctx.beginPath();
        ctx.moveTo(x1, y1);
        ctx.lineTo(x1, lane);
        ctx.lineTo(x2, lane);
        ctx.lineTo(x2, y2);
        ctx.stroke();
      }
    }
    const connected = new Set();
    for (const [name, device] of Object.entries(this.manifest.topology.devices)) {
      if (!device.meter) continue;
      const block = this.blocks.has(name) ? name : name.split("/")[0];
      const key = block + "/" + device.meter;
      if (connected.has(key)) continue;
      connected.add(key);
      const from = this.blocks.get(block);
      const to = this.blocks.get("meter/" + device.meter);
      if (from && to) {
        const terminals = (block, side) => {
          const title = block.querySelector(".block-title");
          return anchor(title, side, (title.offsetHeight - 4) / title.offsetHeight);
        };
        const endpoints = [terminals(from, "right"), terminals(to, "left")];
        wire(...endpoints, "#6a839a", [4, 4]);
        for (const [x, y] of endpoints) {
          ctx.fillStyle = "#6a839a";
          ctx.beginPath();
          ctx.arc(x, y, 3 * this.zoom, 0, 2 * Math.PI);
          ctx.fill();
        }
      }
    }
    for (const [target, port] of Object.entries(this.inputs)) {
      if (!port.source) continue;
      const from = this.buttons.get("out" + port.source)?.[2];
      const to = this.buttons.get("in" + target)?.[2];
      if (from && to) wire(anchor(from, "right", .5), anchor(to, "left", .5),
        port.deferred ? "#8f681f" : "#126f69", port.deferred ? [5, 4] : []);
    }
  }
}
