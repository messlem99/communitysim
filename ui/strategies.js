const ARITY = {add: 2, subtract: 2, multiply: 2, min: 2, max: 2, gt: 2, ge: 2, lt: 2, le: 2,
  coalesce: 2, and: 2, or: 2, abs: 1, not: 1, select: 3, clamp: 3};
const BLOCKS = {constant: "Constant", parameter: "Parameter", forecast: "Forecast", add: "Add",
  subtract: "Subtract", multiply: "Multiply", min: "Minimum", max: "Maximum", abs: "Absolute",
  gt: "Greater than", ge: "At least", lt: "Less than", le: "At most", and: "And", or: "Or",
  not: "Not", coalesce: "Fill missing", select: "If / else", clamp: "Clamp"};

const named = keys => keys.map(name => [name, name]);
const parameters = {capacity: [10, "Capacity (kWh)"], power: [3, "Power limit (kW)"],
  horizon: [12, "Forecast intervals"], resolution: [30, "Energy subdivisions"],
  target: ["", "Terminal target (kWh)"], terminal_penalty: [1, "Terminal penalty per kWh"],
  export_price: [0, "Export price per kWh"]};

export function settings(editor, panel, {control, options, button, node}) {
  const update = () => { editor.driverSettings(); editor.graph(); };
  const names = group => editor.connections[group].map(port => port.local);
  const choice = (caption, choices, value, edit) => {
    const [label, input] = control("select", caption, value, edit);
    options(input, [["", "Select"], ...choices], value ?? "");
    return label;
  };
  const text = (tag, caption, value, edit, attributes = {}) => {
    const [label, input] = control(tag, caption, value, edit);
    Object.assign(input, attributes);
    return label;
  };
  const number = (caption, value, edit) => text("input", caption, value, edit, {type: "number", step: "any"});
  const upload = (caption, accept, receive) => {
    const label = node("label", caption);
    const input = node("input");
    input.type = "file";
    input.accept = accept;
    input.onchange = async () => {
      const file = input.files[0];
      if (!file) return;
      try { await receive(file); update(); }
      catch (error) { editor.status(error.message, true); }
    };
    label.append(input);
    return label;
  };
  const design = editor.design;
  if (editor.kind === "python") {
    const header = node("div", "", "title");
    header.append(node("h3", "Python controller"), button("Generate starter", () => {
      design.code = "def control(observation):\n"
        + (names("observations").length ? names("observations").map(name =>
          "    " + "# Read observation[" + JSON.stringify(name) + "]").join("\n") + "\n" : "")
        + "    return " + JSON.stringify(Object.fromEntries(names("actions").map(name => [name, 0])), null, 0);
      update();
    }));
    panel.append(header, text("textarea", "Controller.py", design.code, value => { design.code = value; }, {
      rows: 13, spellcheck: false, className: "python-code",
    }), upload("Import Python source", ".py,text/x-python", async file => {
      if (file.size > 64 * 1024) throw new Error("Python source exceeds 64 KiB.");
      design.code = await file.text();
    }), choice("Runtime environment", named(editor.images), design.image, value => { design.image = value; }),
    number("Step timeout (seconds)", design.timeout, value => { design.timeout = value; }),
    text("textarea", "Parameters (JSON)", design.params, value => { design.params = value; }, {rows: 4, spellcheck: false}),
    upload("Policy weights or controller artifact", "", async file => {
      if (file.size > 12 * 1024 * 1024) throw new Error("Controller artifact exceeds 12 MiB.");
      const bytes = new Uint8Array(await file.arrayBuffer());
      let raw = "";
      for (let i = 0; i < bytes.length; i += 8192) raw += String.fromCharCode(...bytes.slice(i, i + 8192));
      design.artifact = btoa(raw);
      design.artifactName = file.name;
    }));
    if (design.artifact) panel.append(node("p", design.artifactName || "Artifact attached", "muted"),
      button("Remove artifact", () => { design.artifact = ""; update(); }));
    panel.append(node("p", "Use observation for bound values, parameters for settings, forecast for issued forecasts, and artifact for the attached bytes.", "muted"));
  } else if (editor.kind === "graph") {
    const bar = node("div", "", "title");
    bar.append(node("h3", "Control blocks"), button("Add control block", () => {
      let i = design.blocks.length + 1;
      const used = new Set([...names("observations"), ...design.blocks.map(block => block.id)]);
      while (used.has("block" + i)) i += 1;
      design.blocks.push({id: "block" + i, op: "constant", value: 0, args: []});
      update();
    }));
    panel.append(bar);
    design.blocks.forEach((block, index) => {
      const card = node("div", "", "control-block");
      const heading = node("div", "", "title");
      heading.append(node("strong", block.id + " · " + BLOCKS[block.op]), button("Remove block", () => {
        design.blocks.splice(index, 1);
        update();
      }));
      card.append(heading, choice("Operation", Object.entries(BLOCKS), block.op, value => {
        block.op = value; block.args = []; update();
      }));
      const available = named([...names("observations"), ...design.blocks.slice(0, index).map(item => item.id)]);
      for (let i = 0; i < (ARITY[block.op] ?? 0); i++) {
        card.append(choice("Input " + (i + 1), available, block.args[i], value => { block.args[i] = value; editor.graph(); }));
      }
      if (block.op === "constant") card.append(number("Value", block.value, value => { block.value = Number(value); editor.graph(); }));
      if (block.op === "forecast") card.append(choice("Forecast", named(names("forecasts")), block.source, value => {
        block.source = value; editor.graph();
      }), number("Forecast offset", block.index ?? 0, value => { block.index = Number(value); }));
      if (block.op === "parameter") card.append(text("input", "Parameter name", block.source, value => { block.source = value; }));
      panel.append(card);
    });
    for (const name of names("actions")) {
      panel.append(choice("Wire " + name, named([...names("observations"), ...design.blocks.map(block => block.id)]),
        design.wires[name], value => { design.wires[name] = value; editor.graph(); }));
    }
    panel.append(text("textarea", "Block parameters (JSON)", design.params, value => { design.params = value; }, {rows: 3}));
  } else if (editor.kind === "mpc") {
    panel.append(node("h3", "Battery predictive control"));
    for (const [key, caption, group] of [["energy", "Stored energy", "observations"], ["dispatch", "Battery dispatch", "actions"],
      ["load", "Net-load forecast", "forecasts"], ["price", "Import-price forecast", "forecasts"]]) {
      panel.append(choice(caption, named(names(group)), design.mpc[key], value => { design.mpc[key] = value; }));
    }
    for (const [key, [initial, title]] of Object.entries(parameters)) {
      panel.append(number(title, design.mpc.parameters[key] ?? initial, value => { design.mpc.parameters[key] = value; }));
    }
  } else if (editor.kind === "rl") {
    panel.append(node("h3", "Trained policy"), upload("Import trained policy", ".json,application/json", async file => {
      if (file.size > 6 * 1024 * 1024) throw new Error("Policy exceeds 6 MiB.");
      design.policy = JSON.stringify(JSON.parse(await file.text()), null, 2);
    }), text("textarea", "Dense policy (JSON)", design.policy, value => { design.policy = value; }, {
      rows: 12, spellcheck: false, className: "python-code",
    }), node("p", "Declare inputs in training order, action bounds, and dense layers with weights, bias, and activation.", "muted"));
  }
}

export function driver(kind, design, version, actions) {
  const parameters = () => JSON.parse(design.params || "{}");
  if (kind === "python") {
    const config = {type: kind, version, code: design.code, image: design.image,
      timeout: Number(design.timeout), parameters: parameters()};
    if (design.artifact) config.artifact = design.artifact;
    return config;
  }
  if (kind === "graph") return {type: kind, version,
    blocks: design.blocks.map(block => {
      if (block.op === "constant") return {id: block.id, op: block.op, value: block.value ?? 0};
      if (block.op === "forecast") return {id: block.id, op: block.op, source: block.source, index: block.index ?? 0};
      if (block.op === "parameter") return {id: block.id, op: block.op, source: block.source};
      return {id: block.id, op: block.op, args: block.args};
    }),
    outputs: Object.fromEntries(actions.map(name => [name, design.wires[name] ?? ""])),
    parameters: parameters(),
  };
  if (kind === "mpc") {
    const {energy, dispatch, load, price} = design.mpc;
    const values = Object.entries(design.mpc.parameters)
      .filter(([, value]) => value !== "").map(([key, value]) => [key, Number(value)]);
    return {type: kind, version, energy, dispatch, load, price,
      parameters: {capacity: 10, power: 3, ...Object.fromEntries(values)}};
  }
  if (kind === "rl") {
    const policy = JSON.parse(design.policy);
    return {...policy, type: kind, version};
  }
  return null;
}
