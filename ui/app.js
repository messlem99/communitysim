import {Advisor} from "./advisor.js";
import {Projects} from "./projects.js";
import {Inspector} from "./inspector.js";
import {Controllers} from "./controllers.js";
import {Diagram, blockStyle} from "./model.js";
import {TimeSeries} from "./timeseries.js";
import {Timeline} from "./timeline.js";

const $ = id => document.getElementById(id);
let config, catalog, manifest, result, reference, endpoints, controllerImages, editing = null, revision = 0;
let view = "model", draftPosition = null;
const blank = () => ({
  installation: {meters: {}, components: {}, expose: {}},
  experiment: {start: "2026-01-15T09:00:00Z", seconds: 900, steps: 4, inputs: {}, tests: {}},
  controller: {type: "schedule", commands: {}},
});

async function request(path, data) {
  const response = await fetch(path, data === undefined ? undefined : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(data),
  });
  const reply = await response.json();
  if (!response.ok) throw new Error(reply.error ?? "Request failed");
  return reply;
}

const jobs = new Map();
let queueTimer;

function button(label, work) {
  const item = document.createElement("button");
  item.type = "button";
  item.textContent = label;
  item.onclick = async () => {
    try { await work(item); }
    catch (error) { status(error.message, true); }
  };
  return item;
}

function renderJobs() {
  const root = $("job-list");
  root.replaceChildren();
  if (!jobs.size) {
    root.textContent = "Jobs started in this tab appear here.";
    return;
  }
  const project = projects.active?.id;
  for (const [id, info] of [...jobs].reverse()) {
    if (!$("all-history").checked && project && project !== info.project) continue;
    const row = document.createElement("div");
    row.className = "job-entry";
    const title = document.createElement("strong");
    title.textContent = info.label;
    const state = document.createElement("span");
    state.textContent = info.cancellation_requested ? "Stopping…" : info.result?.status.replaceAll("_", " ") ?? info.status;
    const progress = document.createElement("progress");
    progress.setAttribute("aria-label", `Progress for ${info.label}`);
    progress.max = info.total;
    progress.value = info.done;
    row.append(title, state, progress);
    if (info.result || info.run) row.append(button("Open results", async () =>
      report(info.result ?? await request("/api/runs/" + info.run + "/report.json"))));
    else if (!info.error && info.status !== "finalizing") {
      const cancel = button("Cancel", async () => {
        await request("/api/jobs/" + id + "/cancel", {});
        cancel.disabled = true;
      });
      cancel.disabled = Boolean(info.cancellation_requested);
      row.append(cancel);
    }
    if (info.error) row.append(document.createTextNode(info.error));
    root.append(row);
  }
}

async function simulate(config, point, label = "Simulation", batch) {
  const workspace = {label};
  if (point) Object.assign(workspace, {project: point.project, revision: point.id});
  if (batch) workspace.batch = batch;
  const {job} = await request("/api/jobs", {config, workspace});
  const info = {status: "queued", done: 0, total: config.experiment.steps, label, project: point?.project};
  jobs.set(job, info);
  if (jobs.size > 40) {
    const old = [...jobs].find(([, value]) => value.result || value.error);
    if (old) jobs.delete(old[0]);
  }
  try {
    for (;;) {
      const state = await request("/api/jobs/" + job);
      Object.assign(info, state);
      if (state.status === "error") throw new Error(state.error);
      if (state.status === "finished") {
        info.result = await request("/api/runs/" + state.run + "/report.json");
        return info.result;
      }
      if (view === "runs") renderJobs();
      await new Promise(resolve => setTimeout(resolve, 750));
    }
  } catch (error) {
    info.error = error.message;
    throw error;
  } finally {
    if (view === "runs") {
      renderJobs();
      history().catch(error => status(error.message, true));
    }
  }
}

async function refreshQueue() {
  const project = projects.active?.id, all = $("all-history").checked;
  const states = await request("/api/jobs" + (!all && project ? "?" + new URLSearchParams({project}) : ""));
  if (view !== "runs" || project !== projects.active?.id || all !== $("all-history").checked) return;
  for (const state of states) {
    const info = jobs.get(state.job);
    if (info?.result) continue;
    const metadata = {label: state.workspace.label ?? "Simulation", project: state.workspace.project};
    if (info) Object.assign(info, state, metadata);
    else jobs.set(state.job, {...state, ...metadata});
  }
  // Existing local jobs are updated by their own polling, so preserve the shared object.
  renderJobs();
}

function watchQueue() {
  clearTimeout(queueTimer);
  const poll = async () => {
    try { await refreshQueue(); }
    catch (error) { if (view === "runs") status(error.message, true); }
    if (view === "runs") queueTimer = setTimeout(poll, 1200);
  };
  poll();
}

async function archivedRuns() {
  const runs = await request("/api/history");
  optionList("archived-run", [["", "Select archived run"], ...runs.map(run => [run.run,
    run.workspace ? `${run.workspace.label ?? run.controller} · ${run.status} · ${run.interval_count} intervals` : run.run])]);
}

async function history() {
  const project = projects.active?.id;
  const all = $("all-history").checked;
  const runs = await request("/api/history" + (!all && project ? "?" + new URLSearchParams({project}) : ""));
  if (project !== projects.active?.id || all !== $("all-history").checked) return;
  const root = $("run-history");
  root.replaceChildren();
  if (!runs.length) root.textContent = "No archived runs for this selection.";
  for (const run of runs) {
    const row = document.createElement("div");
    row.className = "job-entry";
    const text = document.createElement("span");
    text.textContent = run.workspace ? [run.workspace.label ?? run.controller,
      run.status.replaceAll("_", " "), `${run.interval_count} intervals`, run.run.slice(0, 8)].join(" · ") : run.run;
    row.append(text, button("Open results", async () => report(await request("/api/runs/" + run.run + "/report.json"))));
    if (run.configuration_sha256 && run.status === "completed") {
      row.append(button("Compare with current", async () => {
        if (!result || result.status !== "completed") throw new Error("Open a completed run to compare.");
        const candidate = result;
        const baseline = await request("/api/runs/" + run.run + "/report.json");
        if (result !== candidate) return;
        reference = baseline;
        report(candidate);
        await showComparison(baseline, candidate);
      }));
    }
    root.append(row);
  }
}

function status(message, error = false) {
  $("status").textContent = message;
  $("status").classList.toggle("error", error);
  const event = document.createElement("li");
  const stamp = document.createElement("time");
  const now = new Date();
  stamp.dateTime = now.toISOString();
  stamp.textContent = now.toLocaleTimeString();
  const description = document.createElement("span");
  description.textContent = message;
  event.classList.toggle("error", error);
  event.append(stamp, description);
  const log = $("activity-log");
  log.prepend(event);
  if (log.children.length > 100) log.lastElementChild.remove();
}

function show(name) {
  if (name !== "model" && view === "model") closeDraft();
  view = name;
  for (const button of document.querySelectorAll("nav button")) {
    const active = name === button.dataset.view;
    $(button.dataset.view).hidden = !active;
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  if (name === "data") dataLibrary.load().catch(error => status(error.message, true));
  if (name === "runs") {
    renderJobs();
    watchQueue();
    history().catch(error => status(error.message, true));
  }
  if (name === "results" && result && !$("report").hidden) inspector.draw();
}

function optionList(id, entries) {
  const select = $(id);
  const old = select.value;
  select.replaceChildren(...entries.map(([key, label]) => new Option(label, key)));
  if (entries.some(([key]) => key === old)) select.value = old;
}

function lines(id, entries, empty) {
  const node = $(id);
  node.replaceChildren();
  if (!entries.length) {
    const message = document.createElement("p");
    message.className = "muted";
    message.textContent = empty;
    node.append(message);
  }
  for (const [name, detail] of entries) {
    const row = document.createElement("div");
    row.className = "line";
    const label = document.createElement("strong");
    label.textContent = name;
    const value = document.createElement("span");
    value.textContent = detail;
    row.append(label, value);
    node.append(row);
  }
}

function params() {
  const kind = $("types").value;
  const subsystem = config?.installation.subsystems?.[kind.slice(1)];
  function drawsPower(definition, visited = new Set()) {
    if (!definition || visited.has(definition)) return false;
    visited.add(definition);
    return Object.values(definition.components ?? {}).some(model => model.type === "subsystem"
      ? drawsPower(config.installation.subsystems?.[model.subsystem], visited) : catalog[model.type]?.power);
  }
  const spec = kind.startsWith(":") ? {power: drawsPower(subsystem), parameters: subsystem?.parameters} : catalog[kind];
  $("points").disabled = !spec?.power;
  const fields = Object.entries(spec?.parameters ?? {});
  const prior = config?.installation.components?.[editing]?.parameters ?? {};
  $("parameters").replaceChildren(...fields.map(([name, value]) => {
    const label = document.createElement("label");
    label.textContent = name.replaceAll("_", " ");
    const input = document.createElement("input");
    input.type = "number";
    input.step = "any";
    input.name = "param:" + name;
    input.required = !(spec?.optional_parameters ?? []).includes(name);
    if ((prior[name] ?? value) != null) input.value = prior[name] ?? value;
    label.append(input);
    return label;
  }));
}

function sources() {
  const reading = $("access").value === "read";
  const telemetry = $("expose").elements.telemetry_delay;
  telemetry.disabled = !reading;
  $("expose").elements.telemetry_availability.disabled = !reading;
  if (!reading) telemetry.value = "";
  const ports = $("access").value === "read" ? manifest?.outputs : manifest?.inputs;
  const entries = Object.entries(ports ?? {}).filter(([name, port]) =>
    $("access").value === "read" || (!port.required && port.default !== null &&
      !Object.hasOwn(config.experiment.inputs ?? {}, name)));
  optionList("source", entries.map(([name, spec]) => [name, `${name} · ${spec.unit}`]));
}

const billingTotals = ["net_cost", "community_credit", "flexibility_credit", "adjusted_cost",
  "operating_cash_flow_cost", "recovery_cash_flow_cost"];

function assessmentSignals() {
  const settlement = $("assessment-bounds").elements.metric.value === "settlement";
  optionList("bounds-signal", (settlement ? billingTotals.map(name => [name, name]) :
    Object.entries(manifest?.outputs ?? {}).map(([name, port]) => [name, `${name} · ${port.unit}`])));
}

const displayRate = value => Array.isArray(value) ? value.join(", ") : value ?? "";

function tariffFields() {
  const fields = $("meter-tariff").elements;
  const tariff = config?.experiment.settlement?.tariffs?.[fields.meter.value];
  for (const key of ["import", "export"]) fields[key].value = displayRate(tariff?.[key]);
}

function readRate(value, periods, label) {
  const items = value.trim().split(",").map(key => key.trim());
  if (items.some(item => !item || !Number.isFinite(Number(item)))) {
    throw new Error(`${label}: enter a rate or a comma-separated list of rates.`);
  }
  if (items.length === 1) return Number(items[0]);
  if (items.length !== periods) throw new Error(`${label}: enter ${periods} billing rates.`);
  return items.map(Number);
}

function render() {
  const {installation, experiment, controller} = config;
  const meters = Object.entries(installation.meters ?? {});
  $("stat-equipment").textContent = Object.keys(manifest.topology.devices).length;
  $("stat-meters").textContent = meters.length;
  $("stat-intervals").textContent = experiment.steps;
  controllerPanel.update(config, manifest, endpoints, controllerImages);
  renderPalette();
  $("command").hidden = controller?.type === "registered";
  lines("meters", meters, "Add a meter to connect equipment.");
  lines("equipment", Object.entries(installation.components ?? {})
    .map(([name, model]) => [name, [model.subsystem ?? model.type, model.meter].filter(Boolean).join(" · ")]),
    "No equipment configured.");
  optionList("points", meters.map(([name]) => [name, name]));
  const models = Object.keys(catalog).map(name => [name, name]);
  for (const name of Object.keys(installation.subsystems ?? {})) {
    models.push([":" + name, name + " (subsystem)"]);
  }
  optionList("types", models);
  params();
  for (const item of $("equipment").querySelectorAll(".line")) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Edit";
    const name = item.querySelector("strong").textContent;
    button.setAttribute("aria-label", `Edit ${name}`);
    button.onclick = () => editEquipment(name);
    item.append(button);
  }
  diagram.render(installation, manifest);
  const ems = Object.entries(installation.expose ?? {});
  lines("signals", ems.map(([name, {access, source}]) => [name, `${access} · ${source}`]),
    "Expose measurements or commands for the controller.");
  optionList("writable", ems.filter(([, entry]) => entry.access === "write").map(([name]) => [name, name]));
  const inputs = Object.entries(manifest?.inputs ?? {});
  lines("requirements", inputs.map(([name, spec]) => [
    name, `${spec.unit} · ${Object.hasOwn(experiment.inputs ?? {}, name) ? "Bound" : spec.required ? "Required" : "Optional"}`,
  ]), "No scenario inputs discovered.");
  const keys = inputs.map(([name, spec]) => [name, `${name} · ${spec.unit}`]);
  optionList("inputs", keys);
  optionList("profile-inputs", keys);
  lines("bindings", Object.entries(experiment.inputs ?? {}).map(([name, value]) =>
    [name, Array.isArray(value) ? `${value.length} intervals` : JSON.stringify(value)]), "No inputs bound.");
  lines("commands", Object.entries(controller?.commands ?? {}).map(([name, value]) =>
    [name, Array.isArray(value) ? `${value.length} intervals` : JSON.stringify(value)]), "No scheduled commands.");
  sources();
  for (const key of ["start", "steps", "seconds"]) $("timing").elements[key].value = experiment[key];
  const traces = Object.entries(experiment.tests ?? {}).filter(([, test]) => test.metric === "trace");
  lines("trace-checks", traces.map(([name, test]) => [name, test.signal]), "No measured traces configured.");
  const recorded = Object.entries(manifest.outputs).map(([name, port]) => [name, `${name} · ${port.unit}`]);
  for (const [name, entry] of Object.entries(manifest.ems)) {
    if (entry.access === "read") recorded.push(["ems/" + name, `EMS ${name} · ${entry.port.unit}`]);
  }
  optionList("trace-signal", recorded);
  for (const [name, fallback] of Object.entries({controller_period: 1, warmup_steps: 0, recovery_steps: 0})) {
    $("timing").elements[name].value = experiment[name] ?? fallback;
  }
  const settlement = experiment.settlement;
  const costFields = $("settlement-settings").elements;
  costFields.interval_steps.value = settlement?.interval_steps ?? 1;
  for (const key of ["import", "export", "sharing"]) costFields[key].value = displayRate(settlement?.[key]);
  optionList("eligible-meters", meters.map(([name, owner]) => [name, `${name} · ${owner}`]));
  for (const item of $("eligible-meters").options) item.selected = (settlement?.eligible ?? []).includes(item.value);
  optionList("tariff-meter", meters.map(([name, owner]) => [name, `${name} · ${owner}`]));
  tariffFields();
  assessmentSignals();
  const bounds = Object.entries(experiment.tests ?? {}).filter(([, rule]) =>
    ["min", "max", "last", "sum", "settlement"].includes(rule.metric));
  lines("bounds-list", bounds.map(([name, rule]) => [name, `${rule.metric} · ${rule.signal}`]), "No bound assessments.");
  for (const row of $("bounds-list").querySelectorAll(".line")) {
    const name = row.querySelector("strong").textContent, rule = experiment.tests[name];
    row.append(button("Edit", () => {
      const fields = $("assessment-bounds").elements;
      fields.name.value = name;
      fields.metric.value = rule.metric;
      assessmentSignals();
      fields.signal.value = rule.signal;
      fields.min.value = rule.min ?? "";
      fields.max.value = rule.max ?? "";
      fields.name.focus();
    }));
  }
  $("rules").elements.settlement.value = JSON.stringify(experiment.settlement ?? null, null, 2);
  $("rules").elements.tests.value = JSON.stringify(experiment.tests ?? {}, null, 2);
  lines("forecast-feeds", Object.entries(installation.forecasts ?? {}).map(
    ([name, spec]) => [name, `${spec.unit} · ${spec.horizon} intervals`]), "No forecast feeds.");
  const gatewayNames = Object.keys(manifest.gateways);
  optionList("ems-gateway", gatewayNames.map(name => [name, name]));
  optionList("network-route", [
    ...gatewayNames.map(name => ["gateways/" + name, "Gateway · " + name]),
    ...Object.keys(manifest.ems).map(name => ["channels/" + name, "Channel · " + name]),
  ]);
  lines("gateway-list", Object.entries(manifest.gateways).map(([name, gate]) =>
    [name, `${gate.ordering ?? "arrival"} · command delay ${gate.delay} · expiry ${gate.expiry}`]), "");
  $("gateway").elements.availability.value = JSON.stringify(experiment.gateway ?? 1);
  const feeder = installation.feeder;
  if (feeder) {
    $("feeder-settings").elements.base_kva.value = feeder.base_kva;
    $("feeder-settings").elements.slack_pu.value = feeder.slack_pu ?? 1;
  }
  const buses = ["slack", ...Object.keys(feeder?.branches ?? {})];
  for (const id of ["parent-bus", "feeder-meter-bus", "voltage-bus"]) optionList(id, buses.map(name => [name, name]));
  optionList("feeder-meter-id", meters.map(([name]) => [name, name]));
  optionList("voltage-target", Object.entries(manifest.topology.inputs)
    .filter(([name, port]) => port.unit === "pu" && !port.deferred && !port.ems && !port.source
      && !Object.hasOwn(experiment.inputs ?? {}, name)).map(([name]) => [name, name]));
  lines("feeder-branches", Object.entries(feeder?.branches ?? {}).map(([name, b]) =>
    [name, `${b.parent} · R ${b.resistance} pu · X ${b.reactance} pu`]), "No branches configured.");
  for (const row of $("feeder-branches").querySelectorAll(".line")) {
    if (!feeder) break;
    const name = row.querySelector("strong").textContent;
    const branch = feeder.branches[name];
    const edit = button("Edit", () => {
      const fields = $("feeder-branch").elements;
      for (const [key, value] of Object.entries({bus: name, ...branch})) fields[key].value = value;
      fields.bus.focus();
    });
    row.append(edit);
  }
  optionList("package-blocks", Object.keys(installation.components ?? {}).map(name => [name, name]));
  optionList("batch-controllers", [["", "Direct controller"], ...Object.keys(config.controllers ?? {}).map(name => [name, name])]);
  dataLibrary.destinations();
  $("config").value = JSON.stringify(config, null, 2);
}

function clearResult() {
  result = null;
  $("empty").hidden = false;
  $("empty").textContent = "Run a simulation to view its results.";
  $("comparison").replaceChildren();
  $("report").hidden = true;
  $("archive-downloads").hidden = true;
  $("export").disabled = $("reference").disabled = $("compare").disabled = true;
}

let saving = false;
async function apply(next, message = "Configuration updated.", checkController = false, changeProject) {
  if (saving) throw new Error("Wait for the current configuration change to finish.");
  saving = true;
  try {
    const token = ++revision;
    const compiled = await request(checkController ? "/api/controller" : "/api/inspect", next);
    if (token !== revision) return;
    if (changeProject) {
      const project = changeProject.id ? changeProject : await projects.add(next, changeProject.name);
      if (token !== revision) return;
      projects.activate(project);
      reference = null;
      advisor.reset();
    } else {
      await projects.save(next);
      if (token !== revision) return;
    }
    config = next;
    closeDraft();
    manifest = compiled;
    render();
    clearResult();
    status(message);
  } finally {
    saving = false;
  }
}

function action(id, handler, event = "click") {
  $(id).addEventListener(event, async e => {
    e.preventDefault();
    try { await handler(e); }
    catch (error) { status(error.message, true); }
  });
}

function form(id, edit, after) {
  action(id, async e => {
    const token = revision;
    const next = structuredClone(config);
    const fields = new FormData(e.currentTarget);
    const position = draftPosition;
    const name = fields.get("name");
    await edit(next, fields);
    if (token !== revision) return;
    await apply(next);
    if (config === next) after?.(name, position);
  }, "submit");
}

function put(target, name, value) {
  if (Object.hasOwn(target, name)) throw new Error(`${name} already exists`);
  Object.defineProperty(target, name, {value, enumerable: true, configurable: true, writable: true});
}

function download(name, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function csvRows(text) {
  const rows = [];
  let row = [], field = "", quoted = false;
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (char === '"') {
      if (quoted && text[i + 1] === '"') { field += '"'; i++; }
      else quoted = !quoted;
    } else if (!quoted && (char === "," || char === "\n" || char === "\r")) {
      row.push(field);
      field = "";
      if (char !== ",") {
        if (char === "\r" && text[i + 1] === "\n") i++;
        if (row.some(Boolean)) rows.push(row);
        row = [];
      }
    } else field += char;
  }
  if (quoted) throw new Error("Unclosed profile field");
  if (field || row.length) rows.push([...row, field]);
  return rows;
}

function readProfile(text, column, experiment) {
  const rows = csvRows(text.replace(/^\uFEFF/, ""));
  const header = rows.shift() ?? [];
  const time = header.indexOf("time"), value = header.indexOf(column);
  if (time < 0 || value < 0 || new Set(header).size !== header.length) {
    throw new Error("Expected distinct time and value columns");
  }
  const stamps = new Map();
  for (const row of rows) {
    const stamp = row[time]?.trim() ?? "";
    const number = row[value]?.trim() ?? "";
    const epoch = Date.parse(stamp);
    if (!/(Z|[+-]\d{2}:\d{2})$/i.test(stamp) || !Number.isFinite(epoch) ||
        !number || !Number.isFinite(Number(number)) || stamps.has(epoch)) {
      throw new Error("Invalid or repeated timestamp or value in the profile");
    }
    stamps.set(epoch, Number(number));
  }
  return Array.from({length: experiment.steps}, (_, index) => {
    const epoch = Date.parse(experiment.start) + 1000 * experiment.seconds * index;
    if (!stamps.has(epoch)) throw new Error(`Missing profile value at ${new Date(epoch).toISOString()}`);
    return stamps.get(epoch);
  });
}

function report(run) {
  result = run;
  const count = run.interval_count ?? run.rows.length;
  const entries = [["Intervals", count], ["Run status", run.status.replaceAll("_", " ")]];
  if (run.workspace?.label) entries.push(["Run", run.workspace.label]);
  if (run.workspace?.revision) entries.push(["Revision", run.workspace.revision.slice(0, 8)]);
  if (run.configuration_sha256) entries.push(["Configuration", run.configuration_sha256.slice(0, 12)]);
  if (run.interval_range) entries.push(["Trajectory window", `Intervals ${run.interval_range[0]}–${run.interval_range[1] - 1}`]);
  else if (count > run.rows.length) entries.push(["Trajectory preview", `${run.rows.length} sampled intervals`]);
  const range = $("archive-window").elements;
  range.start.max = Math.max(0, count - 1);
  range.count.max = Math.max(1, Math.min(900, count));
  if (Number(range.start.value) >= count) range.start.value = 0;
  if (Number(range.count.value) > Number(range.count.max)) range.count.value = range.count.max;
  const archived = /^[a-f0-9-]{36}$/.test(run.archive ?? "");
  $("archive-downloads").hidden = !archived;
  for (const [id, file] of [["archive-trace", "intervals.jsonl"], ["archive-settlement", "settlement.jsonl"],
                           ["archive-experiment", "experiment.json"]]) {
    if (archived) $(id).href = `/api/runs/${run.archive}/${file}`;
    else $(id).removeAttribute("href");
  }
  $("archive-settlement").hidden = !run.settlement;
  $("archive-configuration").hidden = !archived || !run.configuration_sha256;
  if (archived) $("archive-configuration").href = `/api/runs/${run.archive}/configuration.json`;
  $("archive-window").hidden = count === 0;
  lines("run-errors", (run.errors ?? []).map(error => [`${error.stage} · interval ${error.interval}`, error.error]), "");
  $("run-errors").hidden = !(run.errors?.length);
  if (run.settlement) {
    const number = new Intl.NumberFormat(undefined, {maximumFractionDigits: 4});
    entries.push(["Net cost", number.format(run.settlement.net_cost)],
                 ["Sharing credit", number.format(run.settlement.community_credit)]);
    if (run.resolved.recovery) entries.push(["Recovery cost", number.format(run.settlement.recovery_cash_flow_cost)]);
    if (Object.keys(run.settlement.terminal).length || Object.keys(run.settlement.wear_cost).length) {
      entries.push(["Adjusted cost", number.format(run.settlement.adjusted_cost)]);
    }
    if (run.settlement.flexibility_count ?? run.settlement.flexibility.length) {
      entries.push(["Flexibility credit", number.format(run.settlement.flexibility_credit)]);
    }
  }
  for (const [name, test] of Object.entries(run.tests)) {
    const rule = run.resolved.tests[name];
    const status = test.status.replaceAll("_", " ");
    const value = typeof test.value === "number" ?
      new Intl.NumberFormat(undefined, {maximumSignificantDigits: 5}).format(test.value) : null;
    entries.push([name, rule.metric === "trace" && value !== null ?
      `${status} · error ${value} · limit ${rule.max}` : status]);
  }
  lines("summary", entries, "");
  lines("terminal", Object.entries(run.terminal_state ?? {}).map(
    ([name, value]) => [`Terminal ${name}`, `${value.toFixed(4)} ${run.resolved.manifest.outputs[name]?.unit ?? ""}`]), "");
  $("export").disabled = $("reference").disabled = false;
  $("compare").disabled = !reference || run.status !== "completed";
  $("reference").disabled = run.status !== "completed";
  $("comparison").replaceChildren();
  $("empty").hidden = true;
  $("report").hidden = false;
  $("plots").hidden = !Object.keys(run.rows[0]?.signals ?? {}).length;
  if ($("plots").hidden) { $("empty").hidden = false; $("empty").textContent = "The run recorded no signals."; }
  show("results");
  inspector.load(run, reference);
}

async function execute(kind) {
  const token = revision;
  const current = config;
  $("run").disabled = $("validate").disabled = true;
  status(kind === "run" ? "Running simulation…" : "Validating experiment…");
  try {
    const reply = kind === "run"
      ? await simulate(current, await projects.checkpoint(current, "Run · " + (current.controller?.id ?? "Direct")),
        current.controller?.id ?? "Direct controller")
      : await request("/api/validate", current);
    if (token !== revision) return;
    if (kind === "run") {
      report(reply);
      await archivedRuns();
    }
    if (kind === "validate") status("Experiment is valid.");
    else if (reply.status === "completed") status("Simulation complete.");
    else if (reply.status === "cancelled") status("Simulation stopped. Recorded intervals are available.");
    else status(reply.errors?.[0]?.error ?? "Simulation failed.", true);
  } finally { $("run").disabled = $("validate").disabled = false; }
}

function togglePanel(button, target, visible) {
  $(button).setAttribute("aria-expanded", String(visible));
  $(target).classList.toggle("collapsed", !visible);
}

function closeDraft() {
  for (const id of ["component", "meter"]) $(id + "-home").append($(id));
  $("node-draft").hidden = true;
  $("block-inspector").hidden = false;
  draftPosition = null;
  if (config) editEquipment(null);
}

function openDraft(kind, position, path = null) {
  show("model");
  if (diagram.scope) { diagram.openScope(""); position = undefined; }
  togglePanel("toggle-inspector", "model-sidebar", true);
  closeDraft();
  const id = kind === "Meter" ? "meter" : "component";
  editEquipment(path);
  if (!path && id === "component") {
    $("types").value = kind;
    params();
  }
  draftPosition = position;
  $("draft-title").textContent = path ? "Edit " + path : "Add " + blockStyle(kind)[0];
  $("node-draft").append($(id));
  $("node-draft").hidden = false;
  $("block-inspector").hidden = true;
  (path ? $("parameters").querySelector("input") ?? $("equipment-save") : $(id).elements.name).focus();
}

function renderPalette() {
  const groups = new Map([
    ["Equipment", []], ["Metering", [["Meter", ...blockStyle("Meter")]]],
    ["Signal processing", []], ["Controllers", [
      ["schedule", "Schedule", "▤", "signal"], ["rules", "Rule-based", "⇄", "signal"],
      ["graph", "Control blocks", "◇", "signal"], ["python", "Python", "ƒ", "signal"],
      ["mpc", "Predictive control", "→", "signal"], ["rl", "Trained policy", "◈", "signal"],
      ["http", "External EMS", "↔", "network"],
    ]],
  ]);
  for (const [kind, model] of Object.entries(catalog)) {
    groups.get(model.power ? "Equipment" : "Signal processing").push([kind, ...blockStyle(kind)]);
  }
  for (const name of Object.keys(config.installation.subsystems ?? {})) {
    if (!groups.has("Subsystems")) groups.set("Subsystems", []);
    groups.get("Subsystems").push([":" + name, ...blockStyle(":" + name)]);
  }
  const query = $("palette-search").value.trim().toLowerCase();
  const root = $("palette-items");
  const states = new Map([...root.querySelectorAll("details")].map(group => [group.dataset.group, group.open]));
  root.replaceChildren();
  for (const [group, items] of groups) {
    const matches = items.filter(([kind, label]) => (kind + " " + label).toLowerCase().includes(query));
    if (!matches.length) continue;
    const section = document.createElement("details");
    section.dataset.group = group;
    section.open = Boolean(query) || (states.get(group) ?? true);
    const heading = document.createElement("summary");
    heading.textContent = group;
    section.append(heading);
    for (const [kind, label, icon, tone] of matches) {
      const item = document.createElement("button");
      item.type = "button";
      item.className = "palette-item";
      item.dataset.tone = tone;
      const symbol = document.createElement("span");
      symbol.className = "block-icon";
      symbol.textContent = icon;
      symbol.setAttribute("aria-hidden", "true");
      item.append(symbol, label);
      item.onclick = () => {
        if (group === "Controllers") {
          show("controllers");
          controllerPanel.create(kind);
        } else openDraft(kind);
      };
      if (group !== "Controllers") {
        item.draggable = true;
        item.ondragstart = event => {
          event.dataTransfer.effectAllowed = "copy";
          event.dataTransfer.setData("application/x-community-component", kind);
        };
      }
      section.append(item);
    }
    root.append(section);
  }
  if (!root.children.length) {
    const message = document.createElement("p");
    message.className = "palette-empty";
    message.textContent = "No matching components.";
    root.append(message);
  }
}

function editEquipment(name) {
  editing = name;
  const entry = name !== null ? config.installation.components[name] : null;
  const field = $("component").elements.name;
  field.readOnly = Boolean(entry);
  $("equipment-save").textContent = entry ? "Save equipment" : "Add equipment";
  $("equipment-cancel").hidden = !entry;
  if (entry) {
    field.value = name;
    $("types").value = entry.subsystem ? ":" + entry.subsystem : entry.type;
    $("points").value = entry.meter ?? "";
  } else field.value = "";
  params();
}

async function showComparison(baseline, candidate) {
  const brief = run => Object.fromEntries(["run", "experiment", "status", "settlement", "terminal_state", "tests"]
    .filter(key => Object.hasOwn(run, key)).map(key => [key, run[key]]));
  const comparison = await request("/api/compare", {reference: brief(baseline), candidate: brief(candidate)});
  if (result !== candidate) return;
  const items = Object.entries(comparison.tests).map(([name, outcomes]) =>
    [name, `${outcomes.reference} → ${outcomes.candidate}`]);
  if (comparison.net_cost_change !== null) {
    items.unshift(["Net cost change", new Intl.NumberFormat(undefined, {
      maximumFractionDigits: 4, signDisplay: "exceptZero",
    }).format(comparison.net_cost_change)]);
  }
  lines("comparison", items, "No shared assessments or settlement.");
  status("Compared with the reference run.");
}

const controllerPanel = new Controllers(apply, status, () =>
  togglePanel("toggle-controller-inspector", "controller-sidebar", true), async (first, second) => {
  if (first === second) throw new Error("Choose two distinct controllers.");
  const direct = config.controller?.type === "registered" ? {type: "schedule"} : config.controller ?? {};
  const candidateConfig = id => ({...config, controller: id ? {type: "registered", id} : direct});
  const token = revision;
  const button = $("benchmark-form").querySelector("button");
  button.disabled = true;
  status("Running controller comparison…");
  try {
    const left = candidateConfig(first), right = candidateConfig(second);
    const point = await projects.checkpoint(config, "Controller comparison");
    const batch = crypto.randomUUID();
    const [baseline, candidate] = await Promise.all([simulate(left, point, first || "Direct controller", batch),
      simulate(right, point, second || "Direct controller", batch)]);
    if ([baseline, candidate].some(run => run.status !== "completed")) {
      throw new Error("Both simulations must complete before they can be compared.");
    }
    if (revision !== token) return;
    reference = baseline;
    report(candidate);
    await showComparison(baseline, candidate);
  } finally { button.disabled = false; }
});

const timeline = new Timeline(request, status);
const inspector = new Inspector(status, (...args) => timeline.update(...args));

const diagram = new Diagram(async target => {
  const next = structuredClone(config);
  delete next.installation.signals[target];
  try { await apply(next, "Connection removed."); }
  catch (error) { status(error.message, true); }
}, path => {
  const entry = config.installation.components[path];
  openDraft(entry.subsystem ? ":" + entry.subsystem : entry.type, undefined, path);
}, openDraft, () => togglePanel("toggle-inspector", "model-sidebar", true));

const advisor = new Advisor(request, () => {
  if (!config || !manifest) return {};
  const exp = config.experiment;
  const branch = manifest.topology;
  return {
    component_count: Object.keys(branch.devices).length,
    meter_count: Object.keys(branch.meters).length,
    equipment_types: [...new Set(Object.values(branch.devices).map(device => device.type))],
    controller: config.controller?.type ?? "schedule",
    intervals: exp.steps, interval_seconds: exp.seconds,
    required_unbound_inputs: Object.entries(manifest.inputs)
      .filter(([name, port]) => port.required && !Object.hasOwn(exp.inputs ?? {}, name))
      .slice(0, 40).map(([name, spec]) => ({name, unit: spec.unit})),
    ems_ports: Object.entries(manifest.ems).slice(0, 40).map(([name, port]) => ({name, ...port})),
    outcomes: result ? {
      assessments: Object.fromEntries(Object.entries(result.tests).slice(0, 24)
        .map(([name, output]) => [name, {verdict: output.status, value: output.value}])),
      costs: result.settlement ? {net_cost: result.settlement.net_cost, adjusted_cost: result.settlement.adjusted_cost} : null,
    } : null,
  };
});

const projects = new Projects((entry, message) => openProject(entry.config, message, entry),
  () => openProject(blank(), "New experiment.", {name: "New project"}), () => config,
  id => { diagram.projectId = id; }, status, () => diagram.snapshotLayout(),
  candidate => request("/api/inspect", candidate), download);
const dataLibrary = new TimeSeries(projects, () => ({config, manifest}), apply, status);

async function openProject(next, message, entry) {
  await apply(next, message, false, entry);
  if (config !== next) return;
  diagram.reset();
  diagram.render(config.installation, manifest);
  diagram.applyLayout(entry?.layout);
  diagram.layout();
  diagram.select(null);
  show("model");
  diagram.fit();
}

function bind() {
  for (const button of document.querySelectorAll("nav button")) button.onclick = () => show(button.dataset.view);
  $("palette-search").oninput = renderPalette;
  const activity = $("activity");
  function toggleActivity(open) {
    activity.hidden = !open;
    $("toggle-activity").setAttribute("aria-expanded", String(open));
  }
  $("toggle-activity").onclick = () => toggleActivity(activity.hidden);
  $("close-activity").onclick = () => {
    toggleActivity(false);
    $("toggle-activity").focus();
  };
  $("clear-activity").onclick = () => $("activity-log").replaceChildren();
  $("close-draft").onclick = closeDraft;
  for (const [button, target] of [
    ["toggle-palette", "palette-content"],
    ["toggle-inspector", "model-sidebar"],
    ["toggle-controller-inspector", "controller-sidebar"],
  ]) {
    $(button).onclick = () => {
      const expanded = $(button).getAttribute("aria-expanded") === "true";
      togglePanel(button, target, !expanded);
      if (button === "toggle-palette") {
        $(button).textContent = expanded ? "›" : "‹";
        $(button).setAttribute("aria-label", expanded ? "Show palette" : "Hide palette");
      }
    };
  }
  for (const [close, button, target] of [
    ["close-model-inspector", "toggle-inspector", "model-sidebar"],
    ["close-controller-inspector", "toggle-controller-inspector", "controller-sidebar"],
  ]) {
    $(close).onclick = () => {
      togglePanel(button, target, false);
      $(button).focus();
    };
    if (matchMedia("(max-width: 930px)").matches) togglePanel(button, target, false);
  }
  action("new", () => projects.create());
  action("demo", async event => {
    const chosen = event.currentTarget.value;
    event.currentTarget.value = "";
    if (!chosen) return;
    if (chosen === "lab") {
      await openProject(await request("/api/controller-lab"), "Controller lab loaded.", {name: "Controller lab"});
    } else if (chosen === "reference") {
      await openProject(await request("/api/reference"), "Two-site community loaded.", {name: "Two-site community"});
    } else if (chosen === "eigg") {
      await openProject(await request("/api/field/eigg"), "Isle of Eigg study loaded.", {name: "Isle of Eigg"});
    } else if (chosen === "leaf") {
      await openProject(await request("/api/field/leaf"), "Nissan Leaf pulse study loaded.", {name: "Nissan Leaf pulse study"});
    } else await openProject(await request("/api/demo"), "Example loaded.", {name: "Synthetic installation"});
  }, "change");
  action("save", () => download("experiment.json", config));
  action("export", () => download("run.json", result));
  action("reference", () => {
    reference = result;
    $("compare").disabled = false;
    status("Current run saved as the reference.");
  });
  action("compare", () => showComparison(reference, result));
  action("open", async e => {
    const file = e.target.files[0];
    e.target.value = "";
    if (file) await openProject(JSON.parse(await file.text()), "Experiment opened.",
      {name: file.name.replace(/\.json$/i, "").slice(0, 96) || "Imported experiment"});
  }, "change");
  action("apply", () => apply(JSON.parse($("config").value)));
  action("validate", () => execute("validate"));
  action("run", () => execute("run"));
  $("types").onchange = params;
  $("equipment-cancel").onclick = closeDraft;
  $("access").onchange = sources;
  $("archived-run").onfocus = () => archivedRuns().catch(error => status(error.message, true));
  action("archived-run", async event => {
    const id = event.currentTarget.value;
    if (!id) return;
    const saved = await request("/api/runs/" + id + "/report.json");
    report(saved);
    if (saved.status === "completed") status("Archived run opened.");
    else if (saved.status === "cancelled") status("Stopped run opened.");
    else status(saved.errors?.[0]?.error ?? "The archived run did not complete.", true);
  }, "change");
  action("archive-window", async event => {
    const data = new FormData(event.currentTarget);
    const id = result?.archive;
    if (!/^[a-f0-9-]{36}$/.test(id ?? "")) return;
    const current = result;
    const window = await request(`/api/runs/${id}/window?${new URLSearchParams(data)}`);
    if (current !== result) return;
    if (reference?.archive && reference.experiment === window.experiment && reference.run !== window.run) {
      const match = await request(`/api/runs/${reference.archive}/window?${new URLSearchParams(data)}`);
      if (current !== result) return;
      reference = match;
    }
    report(window);
    status("Exact intervals loaded.");
  }, "submit");
  action("open-run", async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    const loaded = JSON.parse(await file.text());
    if (!Array.isArray(loaded.rows) || !loaded.resolved?.manifest?.outputs || !loaded.tests) {
      throw new Error("Select a saved run report with recorded signals.");
    }
    report({...loaded, archive: undefined});
    status("Run report opened.");
  }, "change");
  function locate(path, position) {
    if (!diagram.blocks.has(path)) return;
    if (position) diagram.move(path, position);
    diagram.select(path);
    diagram.saveLayout();
  }
  action("refresh-history", async () => { await history(); await refreshQueue(); });
  action("all-history", async () => { await history(); await refreshQueue(); }, "change");
  action("run-batch", async event => {
    const ids = new FormData(event.currentTarget).getAll("controllers");
    if (!ids.length || ids.length > 8) throw new Error("Select between one and eight controllers.");
    const current = config;
    const btn = event.submitter;
    btn.disabled = true;
    try {
      const point = await projects.checkpoint(current, "Controller batch");
      const batch = crypto.randomUUID();
      status(`Queued ${ids.length} controller runs.`);
      const outcomes = await Promise.allSettled(ids.map(id => simulate({...current, controller: id
        ? {type: "registered", id} : current.controller?.type === "registered" ? {type: "schedule"} : current.controller},
        point, id || "Direct controller", batch)));
      const completed = outcomes.filter(item => item.status === "fulfilled" && item.value.status === "completed").length;
      status(`${completed} of ${ids.length} controller runs completed.`, completed !== ids.length);
    } finally { btn.disabled = false; }
  }, "submit");
  form("meter", (next, fields) => {
    const name = fields.get("name");
    put(next.installation.meters ??= {}, name, fields.get("owner"));
    if (next.installation.feeder) next.installation.feeder.meters[name] = {bus: "slack"};
  },
    (name, position) => locate("meter/" + name, position));
  form("component", (next, fields) => {
    const parameters = Object.fromEntries([...fields].filter(([key, value]) => key.startsWith("param:") && value !== "")
      .map(([key, value]) => [key.slice(6), Number(value)]));
    const kind = fields.get("type");
    const subsystem = kind.startsWith(":");
    const entry = subsystem ? {type: "subsystem", subsystem: kind.slice(1), parameters} :
      {type: kind, parameters};
    if (fields.has("meter")) entry.meter = fields.get("meter");
    if (editing !== null) next.installation.components[editing] = entry;
    else put(next.installation.components ??= {}, fields.get("name"), entry);
  }, locate);
  form("wire", (next, fields) => {
    const input = fields.get("input");
    const output = fields.get("output");
    if (Object.hasOwn(next.experiment.inputs ?? {}, input)) {
      throw new Error("Remove the scenario binding before wiring this input.");
    }
    put(next.installation.signals ??= {}, input, output);
  });
  form("expose", (next, fields) => {
    const entry = {access: fields.get("access"), source: fields.get("source")};
    const gateway = fields.get("gateway");
    if (gateway !== "default") entry.gateway = gateway;
    const delay = fields.get("telemetry_delay");
    if (delay != null && delay !== "") entry.telemetry_delay = Number(delay);
    if (fields.get("telemetry_availability") === "acquisition_and_delivery") {
      entry.telemetry_availability = "acquisition_and_delivery";
    }
    put(next.installation.expose ??= {}, fields.get("name"), entry);
  });
  action("import-subsystem", async event => {
    const file = event.target.files[0];
    event.target.value = "";
    if (!file) return;
    const token = revision;
    const bundle = JSON.parse(await file.text());
    if (bundle.format !== 1 || typeof bundle.name !== "string" || !Object.hasOwn(bundle.subsystems ?? {}, bundle.name)) {
      throw new Error("Choose a subsystem package exported by the workspace.");
    }
    await request("/api/subsystem", bundle);
    if (token !== revision) return;
    const next = structuredClone(config);
    const library = next.installation.subsystems ??= {};
    for (const [name, definition] of Object.entries(bundle.subsystems)) {
      if (Object.hasOwn(library, name)) {
        if (JSON.stringify(library[name]) !== JSON.stringify(definition)) throw new Error(`The library already contains a different definition for ${name}.`);
      } else put(library, name, definition);
    }
    await apply(next, `Imported subsystem ${bundle.name}.`);
  }, "change");
  action("export-subsystem", async event => {
    const data = new FormData(event.currentTarget);
    const name = data.get("name");
    const selected = new Set(data.getAll("blocks"));
    const installation = config.installation;
    if (Object.hasOwn(installation.subsystems ?? {}, name)) throw new Error("Choose a new subsystem ID.");
    const definitions = {};
    function add(kind) {
      if (Object.hasOwn(definitions, kind)) return;
      const model = installation.subsystems[kind];
      put(definitions, kind, model);
      for (const part of Object.values(model.components)) if (part.type === "subsystem") add(part.subsystem);
    }
    const components = Object.fromEntries([...selected].map(key => {
      const {meter, ...part} = installation.components[key];
      if (part.type === "subsystem") add(part.subsystem);
      return [key, part];
    }));
    const inside = path => selected.has(path.split(/[/.]/, 1)[0]);
    const links = Object.entries(installation.signals ?? {}).filter(([target, source]) => inside(target) && inside(source));
    const ports = {};
    const endpoints = new Set([
      ...Object.keys(manifest.topology.inputs), ...Object.keys(manifest.outputs), ...Object.keys(manifest.topology.aliases),
    ].filter(path => inside(path) && !path.includes("/")));
    const wired = new Set(links.map(([target]) => target));
    for (const path of endpoints) {
      if (wired.has(path)) continue;
      const stem = path.replace(".", "_");
      let alias = stem;
      for (let suffix = 2; Object.hasOwn(ports, alias); suffix++) alias = stem + "_" + suffix;
      put(ports, alias, path);
    }
    put(definitions, name, {version: data.get("version").trim(), components, ports, signals: Object.fromEntries(links)});
    const bundle = {format: 1, name, subsystems: definitions};
    await request("/api/subsystem", bundle);
    download(name + ".subsystem.json", bundle);
    status(`Exported subsystem ${name}.`);
  }, "submit");
  form("feeder-settings", (next, fields) => {
    const feeder = next.installation.feeder ??= {branches: {},
      meters: Object.fromEntries(Object.keys(next.installation.meters ?? {}).map(name => [name, {bus: "slack"}]))};
    feeder.base_kva = Number(fields.get("base_kva"));
    feeder.slack_pu = Number(fields.get("slack_pu"));
  });
  form("feeder-branch", (next, fields) => {
    const feeder = next.installation.feeder;
    if (!feeder) throw new Error("Save feeder settings first.");
    Object.defineProperty(feeder.branches, fields.get("bus"), {value: {
      parent: fields.get("parent"), resistance: Number(fields.get("resistance")), reactance: Number(fields.get("reactance")),
    }, enumerable: true, writable: true, configurable: true});
  });
  form("feeder-meter", (next, fields) => {
    const feeder = next.installation.feeder;
    if (!feeder) throw new Error("Save feeder settings first.");
    feeder.meters[fields.get("meter")] = {bus: fields.get("bus"), reactive_ratio: Number(fields.get("reactive_ratio"))};
  });
  form("voltage-link", (next, fields) => {
    if (!next.installation.feeder) throw new Error("Save feeder settings first.");
    (next.installation.voltage_inputs ??= {})[fields.get("input")] = fields.get("bus");
  });
  form("gateway-settings", (next, fields) => {
    const name = fields.get("name");
    const gate = {ordering: fields.get("ordering"), delay: Number(fields.get("delay")),
      telemetry_delay: Number(fields.get("telemetry_delay")), expiry: Number(fields.get("expiry"))};
    if (name === "default") next.installation.gateway = gate;
    else Object.defineProperty(next.installation.gateways ??= {}, name, {
      value: gate, enumerable: true, writable: true, configurable: true,
    });
  });
  form("timing", (next, fields) => Object.assign(next.experiment, {
    start: fields.get("start"), seconds: Number(fields.get("seconds")), steps: Number(fields.get("steps")),
    controller_period: Number(fields.get("controller_period")),
    warmup_steps: Number(fields.get("warmup_steps")), recovery_steps: Number(fields.get("recovery_steps")),
  }));
  form("binding", (next, fields) => Object.defineProperty(next.experiment.inputs ??= {}, fields.get("name"), {
    value: JSON.parse(fields.get("value")), enumerable: true, writable: true, configurable: true,
  }));
  form("profile", async (next, fields) => Object.defineProperty(next.experiment.inputs ??= {}, fields.get("name"), {
    value: readProfile(await fields.get("file").text(), fields.get("column"), next.experiment),
    enumerable: true, writable: true, configurable: true,
  }));
  form("forecast-feed", (next, fields) => {
    const name = fields.get("name");
    const experiment = next.experiment;
    const value = JSON.parse(fields.get("values"));
    const values = Array.isArray(value) ? value : Array(experiment.steps).fill(value);
    if (values.length !== experiment.steps || !values.every(Number.isFinite)) {
      throw new Error("Provide one finite forecast value for each interval or a constant.");
    }
    const start = Date.parse(experiment.start);
    const issued = new Date(start).toISOString();
    put(next.installation.forecasts ??= {}, name, {unit: fields.get("unit"), horizon: Number(fields.get("horizon"))});
    put(experiment.forecasts ??= {}, name, values.map((value, i) => ({
      issued, target: new Date(start + experiment.seconds * 1000 * i).toISOString(), value,
    })));
  });
  form("gateway", (next, fields) => {
    next.experiment.gateway = JSON.parse(fields.get("availability"));
  });
  form("link-availability", (next, fields) => {
    const [group, name] = fields.get("route").split("/");
    const spec = {online: JSON.parse(fields.get("online"))};
    if (fields.get("command_delay")) spec.command_delay = JSON.parse(fields.get("command_delay"));
    Object.defineProperty(next.experiment[group] ??= {}, name, {
      value: spec, enumerable: true, writable: true, configurable: true,
    });
  });
  form("command", (next, fields) => {
    next.controller ??= {type: "schedule", commands: {}};
    Object.defineProperty(next.controller.commands ??= {}, fields.get("name"), {
      value: JSON.parse(fields.get("value")), enumerable: true, writable: true, configurable: true,
    });
  });
  form("trace-check", async (next, fields) => {
    const expected = readProfile(await fields.get("file").text(), fields.get("column"), next.experiment);
    put(next.experiment.tests ??= {}, fields.get("name"), {
      metric: "trace", signal: fields.get("signal"), statistic: fields.get("statistic"),
      max: Number(fields.get("max")), expected,
    });
  });
  $("tariff-meter").onchange = tariffFields;
  $("assessment-bounds").elements.metric.onchange = assessmentSignals;
  form("settlement-settings", (next, fields) => {
    const ex = next.experiment;
    const span = Number(fields.get("interval_steps"));
    if ([ex.steps, ex.warmup_steps ?? 0, ex.recovery_steps ?? 0].some(size => size % span)) {
      throw new Error("Run phases must contain whole billing periods.");
    }
    const rules = {...ex.settlement, interval_steps: span, eligible: fields.getAll("eligible")};
    for (const key of ["import", "export", "sharing"]) {
      const entered = fields.get(key).trim();
      if (entered) rules[key] = readRate(entered, ex.steps / span, key);
      else if (!ex.settlement) rules[key] = 0;
      else delete rules[key];
    }
    ex.settlement = rules;
  });
  form("meter-tariff", (next, fields) => {
    const ex = next.experiment;
    if (!ex.settlement) throw new Error("Save settlement settings first.");
    const tariff = {};
    for (const key of ["import", "export"]) {
      const entered = fields.get(key).trim();
      if (entered) tariff[key] = readRate(entered, ex.steps / ex.settlement.interval_steps, key);
    }
    const entries = ex.settlement.tariffs ??= {};
    if (Object.keys(tariff).length) Object.defineProperty(entries, fields.get("meter"), {
      value: tariff, enumerable: true, writable: true, configurable: true,
    });
    else delete entries[fields.get("meter")];
  });
  form("assessment-bounds", (next, fields) => {
    const name = fields.get("name");
    const tests = next.experiment.tests ??= {};
    const previous = Object.hasOwn(tests, name) ? tests[name] : null;
    if (previous && !["min", "max", "last", "sum", "settlement"].includes(previous.metric)) {
      throw new Error("This ID belongs to an assessment with a different calculation.");
    }
    const metric = fields.get("metric");
    if (metric === "settlement" && !next.experiment.settlement) throw new Error("Save settlement settings first.");
    const test = {metric, signal: fields.get("signal")};
    for (const key of ["min", "max"]) if (fields.get(key) !== "") test[key] = Number(fields.get(key));
    if (test.min === undefined && test.max === undefined) throw new Error("Enter at least one bound.");
    if (test.min > test.max) throw new Error("The upper bound must be at least the lower bound.");
    if (previous?.metric === metric) {
      for (const key of ["window", "trigger", "tolerance", "required"]) if (Object.hasOwn(previous, key)) test[key] = previous[key];
    }
    Object.defineProperty(tests, name, {value: test, enumerable: true, writable: true, configurable: true});
  });
  form("rules", (next, fields) => Object.assign(next.experiment, {
    settlement: JSON.parse(fields.get("settlement")), tests: JSON.parse(fields.get("tests")),
  }));
}

try {
  [catalog, endpoints, controllerImages] = await Promise.all([
    request("/api/catalog"), request("/api/controller-endpoints"), request("/api/controller-images"),
  ]);
  bind();
  const saved = await projects.restore();
  if (saved) await projects.open(saved, "Project restored.");
  else await openProject(await request("/api/demo"), "Example loaded.", {name: "Synthetic installation"});
} catch (error) {
  status(error.message, true);
}
