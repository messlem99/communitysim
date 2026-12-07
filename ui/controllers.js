import {settings, driver as advancedDriver} from "./strategies.js";

const $ = id => document.getElementById(id);
const form = () => $("controller-form");
const clone = value => structuredClone(value);

function node(tag, value = "", className = "") {
  const element = document.createElement(tag);
  element.textContent = value;
  element.className = className;
  return element;
}

function options(select, choices, value) {
  select.replaceChildren(...choices.map(([key, text]) => new Option(text, key)));
  select.value = value ?? choices[0]?.[0] ?? "";
}

function control(tag, title, value, edit) {
  const label = node("label", title);
  const input = node(tag);
  input.value = value ?? "";
  input.addEventListener("input", () => edit(input.value));
  label.append(input);
  return [label, input];
}

function button(label, event, className = "") {
  const element = node("button", label, className);
  element.type = "button";
  element.onclick = event;
  return element;
}

const groups = {
  observations: {mount: "obs-ports", add: "add-observation", label: "Telemetry"},
  actions: {mount: "action-ports", add: "add-action", label: "Commands"},
  forecasts: {mount: "forecast-ports", add: "add-forecast", label: "Forecasts"},
};
const drivers = [["schedule", "Schedule"], ["rules", "Rules"], ["graph", "Control blocks"], ["python", "Python"],
  ["mpc", "Predictive control"], ["rl", "Trained policy"], ["http", "External EMS"]];

export class Controllers {
  constructor(apply, status, reveal, benchmark) {
    this.apply = apply;
    this.status = status;
    this.reveal = reveal;
    for (const [group, info] of Object.entries(groups)) {
      $(info.add).onclick = () => this.addPort(group);
    }
    new ResizeObserver(() => this.draw()).observe($("controller-graph"));
    $("registry").onchange = () => this.select($("registry").value);
    $("activate-controller").onclick = async () => {
      const next = clone(this.config);
      next.controller = this.key ? {type: "registered", id: this.key} : {type: "schedule"};
      try { await this.apply(next, this.key ? `Activated ${this.key}.` : "Activated direct schedule.", true); }
      catch (error) { this.status(error.message, true); }
    };
    $("new-controller").onclick = () => this.create("schedule");
    $("restore-controller").onclick = () => this.select(this.key, this.fresh);
    $("delete-controller").onclick = () => this.remove().catch(error => status(error.message, true));
    $("benchmark-form").onsubmit = event => {
      event.preventDefault();
      benchmark($("compare-reference").value, $("compare-candidate").value).catch(error => status(error.message, true));
    };
    form().onsubmit = event => {
      event.preventDefault();
      this.save().catch(error => status(error.message, true));
    };
    form().elements.kind.onchange = event => {
      this.kind = event.target.value;
      this.driverSettings();
      this.graph();
    };
  }

  update(config, manifest, endpoints, images) {
    this.config = config;
    this.manifest = manifest;
    this.endpoints = endpoints;
    this.images = images;
    const library = Object.entries(config.controllers ?? {});
    const active = config.controller?.type === "registered" ? config.controller.id : "";
    const choices = [["", "Direct controller"], ...library.map(([id]) => [id, id])];
    options($("registry"), choices, active);
    options($("compare-reference"), choices, library.find(([id]) => id !== active)?.[0] ?? "");
    options($("compare-candidate"), choices, active);
    $("active-controller").textContent = active ? `Active · ${active}` : "Active · Direct controller";
    this.select(active);
  }

  create(kind) {
    this.reveal();
    this.select("", true);
    this.kind = kind;
    form().elements.kind.value = kind;
    this.driverSettings();
    this.graph();
  }

  ports(group) {
    const source = this.manifest;
    if (group === "forecasts") return Object.entries(source.forecasts ?? {});
    const access = group === "observations" ? "read" : "write";
    return Object.entries(source.ems).filter(([, item]) => item.access === access)
      .map(([key, item]) => [key, item.port]);
  }

  defaults(group) {
    return Object.fromEntries(this.ports(group).map(([name]) => [name, name]));
  }

  direct() {
    const driver = this.config.controller?.type === "registered" ? {type: "schedule", commands: {}} :
      this.config.controller ?? {type: "schedule"};
    return {driver, observations: this.defaults("observations"), actions: this.defaults("actions"),
      forecasts: this.defaults("forecasts")};
  }

  select(key, fresh = false) {
    this.key = key;
    this.fresh = fresh;
    const entry = clone(fresh ? {driver: {type: "schedule"}, observations: {}, actions: {}, forecasts: {}} :
      this.config.controllers?.[key] ?? this.direct());
    this.connections = Object.fromEntries(Object.keys(groups).map(group =>
      [group, Object.entries(entry[group] ?? {}).map(([local, signal]) => ({local, signal}))]));
    this.kind = entry.driver.type ?? "schedule";
    if (!drivers.some(([id]) => id === this.kind)) this.kind = "custom";
    this.driver = entry.driver;
    this.preprocessing = entry.preprocess ?? {};
    this.design = {
      params: JSON.stringify(this.driver.parameters ?? {}, null, 2),
      blocks: (this.driver.blocks ?? []).map(block => ({args: [], ...block})), wires: this.kind === "graph" ? this.driver.outputs ?? {} : {},
      code: this.driver.code ?? "def control(observation):\n    return {}\n",
      image: this.driver.image ?? this.images[0], artifact: this.driver.artifact ?? "",
      timeout: this.kind === "python" ? this.driver.timeout ?? 3 : 3,
      mpc: this.kind === "mpc" ? this.driver : {parameters: {}},
      policy: this.kind === "rl" ? JSON.stringify(Object.fromEntries(Object.entries(this.driver)
        .filter(([name]) => !["type", "version"].includes(name))), null, 2) :
        JSON.stringify({inputs: [], outputs: {}, layers: []}, null, 2),
    };
    this.commands = Object.fromEntries(Object.entries(this.driver.commands ?? {}).map(([key, value]) =>
      [key, JSON.stringify(value)]));
    this.rules = (this.driver.type === "rules" ? this.driver.rules ?? [] : []).map(rule => ({
      conditions: rule.conditions ?? [{input: rule.input, operator: rule.operator, threshold: rule.threshold}],
      match: rule.match ?? "all",
      commands: Object.entries(rule.commands).map(([output, value]) => ({output, value})),
    }));
    this.ruleFallback = this.driver.fallback ?? {};
    this.ruleAge = this.driver.max_age ?? "";
    this.url = this.driver.url ?? this.endpoints[0] ?? "";
    this.timeout = this.driver.timeout ?? 3;
    this.protocol = this.driver.protocol ?? "1";
    this.transport = this.driver.transport ?? "gateway";
    this.transportGateway = this.driver.transport_gateway ?? "default";
    this.auth = this.driver.auth_env ?? "";
    $("registry").value = key;
    $("activate-controller").disabled = fresh ||
      (this.config.controller?.type === "registered" ? this.config.controller.id : "") === key;
    form().elements.name.value = key || (fresh ? "" : "controller");
    form().elements.name.readOnly = Boolean(key);
    options(form().elements.kind, this.kind === "custom" ? [...drivers, ["custom", this.driver.type]] : drivers, this.kind);
    form().elements.version.value = this.driver.version ?? "1.0";
    $("delete-controller").hidden = !key;
    for (const group of Object.keys(groups)) this.renderPorts(group);
    this.driverSettings();
    this.graph();
    if (fresh) form().elements.name.focus();
  }

  addPort(group) {
    const open = this.ports(group).find(([name]) => !this.connections[group].some(port => port.signal === name));
    if (!open) return;
    this.connections[group].push({local: open[0], signal: open[0]});
    this.renderPorts(group);
    this.driverSettings();
    this.graph();
    $(groups[group].mount).lastElementChild?.querySelector("input")?.focus();
  }

  renderPorts(group) {
    const {mount, add, label} = groups[group];
    const ports = this.ports(group);
    $(add).disabled = this.connections[group].length >= ports.length;
    $("forecast-bindings").hidden = !this.ports("forecasts").length;
    $(mount).replaceChildren(...this.connections[group].map((port, index) => {
      const row = node("div", "", "binding-row");
      const [alias, input] = control("input", "Port name", port.local, value => {
        if (group === "actions") {
          for (const map of [this.commands, this.ruleFallback]) {
            if (Object.hasOwn(map, port.local) && !Object.hasOwn(map, value)) {
              Object.defineProperty(map, value, {value: map[port.local], enumerable: true, configurable: true, writable: true});
              delete map[port.local];
            }
          }
        }
        for (const rule of this.rules) {
          if (group === "observations") for (const condition of rule.conditions) {
            if (condition.input === port.local) condition.input = value;
          }
          if (group === "actions") for (const command of rule.commands) {
            if (command.output === port.local) command.output = value;
          }
        }
        if (group === "observations" && Object.hasOwn(this.preprocessing, port.local)) {
          Object.defineProperty(this.preprocessing, value, {value: this.preprocessing[port.local], enumerable: true, configurable: true, writable: true});
          if (value !== port.local) delete this.preprocessing[port.local];
        }
        port.local = value;
        this.graph();
      });
      input.required = true;
      input.pattern = "[A-Za-z][A-Za-z0-9_\\-]*";
      input.addEventListener("change", () => this.driverSettings());
      const [target, select] = control("select", label, port.signal, value => {
        port.signal = value;
        this.graph();
      });
      options(select, ports.map(([key, data]) => [key, `${key} · ${data.unit}`]), port.signal);
      select.required = true;
      const remove = button("×", () => {
        if (group === "observations") delete this.preprocessing[port.local];
        this.connections[group].splice(index, 1);
        this.renderPorts(group);
        this.driverSettings();
        this.graph();
      }, "remove-port");
      remove.setAttribute("aria-label", `Remove ${port.local}`);
      row.append(alias, target, remove);
      return row;
    }));
  }

  driverSettings() {
    const panel = $("driver-settings");
    panel.replaceChildren();
    if (this.kind === "schedule") {
      panel.append(node("h3", "Command schedule"));
      if (!this.connections.actions.length) panel.append(node("p", "Add an output to set its schedule.", "muted"));
      for (const item of this.connections.actions) {
        const [label, field] = control("input", item.local, this.commands[item.local] ?? "", value => {
          this.commands[item.local] = value;
          this.graph();
        });
        field.placeholder = "Constant or interval array";
        panel.append(label);
      }
    } else if (this.kind === "rules") {
      const heading = node("div", "", "title");
      heading.append(node("h3", "Priority rules"), button("Add rule", () => {
        this.rules.push({conditions: [{input: this.connections.observations[0]?.local, operator: "gt", threshold: 0}],
          match: "all", commands: [{output: this.connections.actions[0]?.local, value: 0}]});
        this.driverSettings();
        this.graph();
      }));
      heading.lastChild.disabled = !this.connections.observations.length || !this.connections.actions.length;
      panel.append(heading);
      if (!this.rules.length) panel.append(node("p", "Add a rule to match telemetry and issue a command.", "muted"));
      this.rules.forEach((rule, index) => {
        const ruleGroup = node("div", "", "control-block");
        const toolbar = node("div", "", "title");
        const [mode, selector] = control("select", "Match", rule.match, value => { rule.match = value; });
        options(selector, [["all", "All conditions"], ["any", "Any condition"]], rule.match);
        const discard = button("Remove rule", () => { this.rules.splice(index, 1); this.driverSettings(); this.graph(); });
        toolbar.append(mode, discard);
        ruleGroup.append(toolbar);
        rule.conditions.forEach((condition, position) => {
          const row = node("div", "", "rule-row");
          for (const [key, caption, items] of [
            ["input", "Observation", this.connections.observations.map(port => [port.local, port.local])],
            ["operator", "Condition", [["gt", "Greater than"], ["ge", "At least"], ["lt", "Less than"], ["le", "At most"]]],
            ["threshold", "Threshold"],
          ]) {
            const [label, field] = control(items ? "select" : "input", caption, condition[key], value => { condition[key] = value; });
            field.required = true;
            if (items) options(field, items, condition[key]);
            else { field.type = "number"; field.step = "any"; }
            row.append(label);
          }
          if (rule.conditions.length > 1) {
            const remove = button("×", () => { rule.conditions.splice(position, 1); this.driverSettings(); }, "remove-port");
            remove.setAttribute("aria-label", `Remove condition ${position + 1}`);
            row.append(remove);
          }
          ruleGroup.append(row);
        });
        ruleGroup.append(button("Add condition", () => {
          rule.conditions.push({input: this.connections.observations[0]?.local, operator: "gt", threshold: 0});
          this.driverSettings();
        }));
        const commands = node("div", "", "rule-commands");
        rule.commands.forEach((command, at) => {
          const line = node("div", "", "binding-row");
          const [route, destination] = control("select", "Action", command.output, value => { command.output = value; });
          options(destination, this.connections.actions.map(port => [port.local, port.local]), command.output);
          destination.required = true;
          const [value, number] = control("input", "Setpoint", command.value, value => { command.value = value; });
          number.type = "number";
          number.step = "any";
          number.required = true;
          const deleteCommand = button("×", () => { rule.commands.splice(at, 1); this.driverSettings(); }, "remove-port");
          deleteCommand.setAttribute("aria-label", `Remove command ${at + 1} from rule ${index + 1}`);
          line.append(route, value, deleteCommand);
          commands.append(line);
        });
        const add = button("Add command", () => {
          const available = this.connections.actions.find(port => !rule.commands.some(command => command.output === port.local));
          if (available) rule.commands.push({output: available.local, value: 0});
          this.driverSettings();
          this.graph();
        });
        add.disabled = rule.commands.length >= this.connections.actions.length;
        commands.append(add);
        ruleGroup.append(commands);
        panel.append(ruleGroup);
      });
      const [age, value] = control("input", "Maximum sample age (s)", this.ruleAge, age => { this.ruleAge = age; });
      value.type = "number";
      value.min = "0";
      value.step = "any";
      panel.append(age);
      for (const item of this.connections.actions) {
        const [label, field] = control("input", `Fallback · ${item.local}`, this.ruleFallback[item.local], value => {
          if (value === "") delete this.ruleFallback[item.local];
          else this.ruleFallback[item.local] = Number(value);
        });
        field.type = "number";
        field.step = "any";
        panel.append(label);
      }
    } else if (this.kind === "http") {
      panel.append(node("h3", "Connection"));
      const [label, field] = control("select", "Approved endpoint", this.url, value => { this.url = value; this.graph(); });
      options(field, [["", "Select an endpoint"], ...this.endpoints.map(url => [url, url])], this.url);
      field.required = true;
      panel.append(label);
      if (!this.endpoints.length) panel.append(node("p", "Start the workspace with an allowed controller endpoint.", "muted"));
      const [timeout, limit] = control("input", "Timeout (s)", this.timeout, value => { this.timeout = value; });
      limit.type = "number";
      limit.min = ".01";
      limit.max = "300";
      limit.step = "any";
      limit.required = true;
      panel.append(timeout);
      const [protocol, protocolField] = control("select", "Protocol", this.protocol, value => { this.protocol = value; });
      options(protocolField, [["1", "Version 1"], ["legacy", "Legacy"]], this.protocol);
      const [transport, transportField] = control("select", "Outage transport", this.transport, value => {
        this.transport = value;
        this.driverSettings();
      });
      const [gateway, gatewayField] = control("select", "Transport gateway", this.transportGateway, value => {
        this.transportGateway = value;
      });
      const gateways = ["default", ...Object.keys(this.config.installation.gateways ?? {})];
      options(gatewayField, gateways.map(name => [name, name]), this.transportGateway);
      gatewayField.disabled = this.transport !== "gateway";
      options(transportField, [["gateway", "Suspend calls"], ["always", "Continue calls"]], this.transport);
      const [auth] = control("input", "Bearer credential variable", this.auth, value => { this.auth = value; });
      panel.append(protocol, transport, gateway, auth);
    } else if (this.kind === "custom") {
      panel.append(node("p", "This driver is supplied by the Python runner.", "muted"));
    } else {
      settings(this, panel, {control, options, button, node});
    }
    if (this.connections.observations.length && this.kind !== "mpc") {
      const preprocessing = node("details", "", "control-preprocessing");
      preprocessing.append(node("summary", "Observation preprocessing"));
      for (const {local} of this.connections.observations) {
        const group = node("fieldset");
        group.append(node("legend", local));
        const values = this.preprocessing[local] ?? {};
        for (const [name, title] of [["offset", "Offset"], ["scale", "Scale"], ["minimum", "Minimum"],
          ["maximum", "Maximum"], ["missing", "Missing-value replacement"]]) {
          const [label, input] = control("input", title, values[name] ?? "", value => {
            if (value === "") delete values[name];
            else values[name] = Number(value);
            Object.defineProperty(this.preprocessing, local, {value: values, enumerable: true, configurable: true, writable: true});
          });
          input.type = "number"; input.step = "any";
          group.append(label);
        }
        preprocessing.append(group);
      }
      panel.append(preprocessing);
    }
  }

  graph() {
    const graph = $("controller-graph");
    const count = this.connections.observations.length + this.connections.forecasts.length;
    const actions = this.connections.actions.length;
    const kind = drivers.find(([id]) => id === this.kind)?.[1] ?? this.driver.type;
    const blocks = this.kind === "graph" ? this.design.blocks : [];
    const sockets = [
      {title: "Inputs", icon: "→", tone: "demand", ports: [
        ...this.connections.observations, ...this.connections.forecasts], target: "add-observation"},
      {title: "Driver", icon: "ƒ", tone: "generation",
        ports: blocks.length ? blocks.map(block => ({local: block.id, signal: block.op})) : [{local: kind}],
        target: "controller-editor"},
      {title: "Outputs", icon: "←", tone: "storage", ports: this.connections.actions, target: "add-action"},
    ];
    this.surface = node("canvas", "", "flow-connector");
    this.surface.setAttribute("aria-hidden", "true");
    this.sockets = sockets.map(({title, icon, tone, ports, target}, index) => {
      const column = node("div", "", "flow-node" + (index === 1 ? " flow-core" : ""));
      column.append(node("h3", title));
      for (const {local, signal} of ports) {
        const connector = button("", () => {
          this.reveal();
          const field = $(target);
          const pane = field.closest(".controller-side");
          const offset = field.getBoundingClientRect().top - pane.getBoundingClientRect().top;
          pane.scrollTop += offset - 54;
          if (!field.disabled) field.focus({preventScroll: true});
        }, "palette-item");
        connector.dataset.tone = tone;
        connector.dataset.port = local;
        const symbol = node("span", icon, "block-icon");
        symbol.setAttribute("aria-hidden", "true");
        connector.append(symbol, node("span", local, "block-name"));
        connector.title = signal ? local + " · " + signal : local;
        column.append(connector);
      }
      if (!ports.length) column.append(node("p", index === 0 ? "No inputs bound" : "No outputs bound", "flow-note"));
      if (index === 1 && this.kind === "http" && this.url) column.append(node("p", this.url, "flow-note"));
      return column;
    });
    graph.replaceChildren(this.surface, ...this.sockets);
    $("flow-note").textContent = `${count} bound input${count === 1 ? "" : "s"} · ${actions} writable action${actions === 1 ? "" : "s"}`;
    this.draw();
  }

  draw() {
    if (!this.surface) return;
    const graph = $("controller-graph");
    const {clientWidth: width, clientHeight: height} = graph;
    if (!width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    this.surface.width = width * ratio;
    this.surface.height = height * ratio;
    this.surface.style.width = width + "px";
    this.surface.style.height = height + "px";
    const ctx = this.surface.getContext("2d");
    ctx.scale(ratio, ratio);
    const origin = graph.getBoundingClientRect();
    const [inputs, core, outputs] = this.sockets.map(column => [...column.querySelectorAll("button")]
      .map(socket => socket.getBoundingClientRect()));
    const wire = (source, target) => {
      const x1 = source.right - origin.left, y1 = source.top + source.height / 2 - origin.top;
      const x2 = target.left - origin.left, y2 = target.top + target.height / 2 - origin.top;
      const bend = (x2 - x1) / 2;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.bezierCurveTo(x1 + bend, y1, x2 - bend, y2, x2, y2);
      ctx.stroke();
    };
    ctx.strokeStyle = "#557e92";
    ctx.lineWidth = 2;
    if (this.kind === "graph" && this.design.blocks.length) {
      const maps = this.sockets.map(column => new Map([...column.querySelectorAll("button[data-port]")]
        .map(button => [button.dataset.port, button.getBoundingClientRect()])));
      for (const block of this.design.blocks) {
        for (const input of [...block.args, ...(block.op === "forecast" && block.source ? [block.source] : [])]) {
          const from = maps[0].get(input) ?? maps[1].get(input);
          if (from && maps[1].has(block.id)) wire(from, maps[1].get(block.id));
        }
      }
      for (const [name, output] of maps[2]) {
        const source = this.design.wires[name];
        const from = maps[0].get(source) ?? maps[1].get(source);
        if (from) wire(from, output);
      }
    } else {
      for (const input of inputs) wire(input, core[0]);
      for (const output of outputs) wire(core[0], output);
    }
  }

  async save() {
    const name = form().elements.name.value.trim();
    const version = form().elements.version.value.trim();
    if (!version) throw new Error("Specify a controller version.");
    const next = clone(this.config);
    next.controllers ??= {};
    if (this.key !== name && Object.hasOwn(next.controllers, name)) throw new Error(`${name} already exists.`);
    const mappings = Object.fromEntries(Object.entries(this.connections).map(([group, ports]) => {
      const result = Object.fromEntries(ports.map(port => [port.local, port.signal]));
      if (Object.keys(result).length !== ports.length) throw new Error("Port names must be distinct.");
      return [group, result];
    }));
    let driver;
    if (this.kind === "schedule") {
      const commands = Object.fromEntries(Object.keys(mappings.actions).filter(name => this.commands[name]?.trim())
        .map(name => [name, JSON.parse(this.commands[name])]));
      driver = {type: "schedule", commands, version};
    } else if (this.kind === "rules") {
      const rules = this.rules.map((rule, index) => {
        const commands = Object.fromEntries(rule.commands.map(command => [command.output, Number(command.value)]));
        if (Object.keys(commands).length !== rule.commands.length) {
          throw new Error(`Rule ${index + 1} assigns the same action more than once.`);
        }
        return {conditions: rule.conditions.map(condition => ({
          ...condition, threshold: Number(condition.threshold),
        })), match: rule.match, commands};
      });
      driver = {type: "rules", version, rules, fallback: Object.fromEntries(Object.entries(this.ruleFallback)
        .filter(([name]) => Object.hasOwn(mappings.actions, name)))};
      if (this.ruleAge !== "") driver.max_age = Number(this.ruleAge);
    } else if (this.kind === "http") {
      driver = {type: "http", version, url: this.url, protocol: this.protocol,
        transport: this.transport, timeout: Number(this.timeout)};
      if (this.transport === "gateway" && this.transportGateway !== "default") driver.transport_gateway = this.transportGateway;
      if (this.auth.trim()) driver.auth_env = this.auth.trim();
    } else {
      driver = advancedDriver(this.kind, this.design, version, Object.keys(mappings.actions)) ??
        {...this.driver, version};
    }
    const preprocess = Object.fromEntries(Object.entries(this.preprocessing)
      .filter(([name, value]) => Object.hasOwn(mappings.observations, name) && Object.keys(value).length));
    Object.defineProperty(next.controllers, name, {value: {driver, ...mappings, preprocess}, enumerable: true, configurable: true, writable: true});
    next.controller = {type: "registered", id: name};
    await this.apply(next, `Activated ${name}.`, true);
  }

  async remove() {
    if (!this.key) return;
    const next = clone(this.config);
    delete next.controllers[this.key];
    if (next.controller?.id === this.key) next.controller = {type: "schedule"};
    await this.apply(next, "Controller removed.");
  }
}
