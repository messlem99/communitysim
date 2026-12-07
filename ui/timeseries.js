const $ = id => document.getElementById(id);

function table(text) {
  const rows = [];
  let row = [], value = "", state = "start";
  const finish = () => { row.push(value); value = ""; state = "start"; };
  for (let i = 0; i < text.length; i++) {
    const char = text[i];
    if (state === "quoted") {
      if (char === '"' && text[i + 1] === '"') { value += '"'; i++; }
      else if (char === '"') state = "closed";
      else value += char;
    } else if (char === "," || char === "\n" || char === "\r") {
      finish();
      if (char !== ",") {
        if (char === "\r" && text[i + 1] === "\n") i++;
        if (row.some(Boolean)) rows.push(row);
        row = [];
      }
    } else if (char === '"' && state === "start") state = "quoted";
    else {
      if (char === '"' || state === "closed") throw new Error("Invalid quoting in CSV.");
      value += char;
      state = "plain";
    }
  }
  if (state === "quoted") throw new Error("The CSV ends inside a quoted field.");
  if (row.length || value || state === "closed") { finish(); rows.push(row); }
  const header = (rows.shift() ?? []).map(name => name.trim());
  if (!header.length || !rows.length || header.some(name => !name) || new Set(header).size !== header.length) {
    throw new Error("The CSV needs distinct column names and at least one data row.");
  }
  const invalid = rows.findIndex(row => row.length !== header.length);
  if (invalid >= 0) throw new Error(`CSV data row ${invalid + 1} has the wrong number of columns.`);
  return {header, rows};
}

function stamp(value, offset, row) {
  const match = /^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d(?::\d\d(?:\.\d{1,3})?)?)(Z|[+-]\d\d:\d\d)?$/i.exec(value.trim());
  if (!match) throw new Error(`CSV data row ${row} needs an ISO timestamp.`);
  const [, day, time, zone] = match;
  const [hours, minutes, seconds = 0] = time.split(":").map(Number);
  const local = Date.parse(day + "T" + time + "Z");
  const parsed = Date.parse(day + "T" + time + (zone || offset));
  if (!(zone || offset) || hours > 23 || minutes > 59 || seconds >= 60 || !Number.isFinite(local) ||
      new Date(local).toISOString().slice(0, 10) !== day || !Number.isFinite(parsed)) {
    throw new Error(`Invalid calendar time or missing UTC offset on CSV data row ${row}.`);
  }
  return parsed;
}

function numeric(value, factor, row, bias = 0) {
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(value.trim()) ||
      !Number.isFinite(Number(value) * factor + bias)) throw new Error(`Invalid number on CSV data row ${row}.`);
  return Number(value) * factor + bias;
}

export function aligned(table, options, experiment) {
  const time = table.header.indexOf(options.time), value = table.header.indexOf(options.value);
  if (time < 0 || value < 0 || time === value) throw new Error("Choose separate time and value columns.");
  const pairs = table.rows.map((row, i) => [
    stamp(row[time], options.offset, i + 1), numeric(row[value], options.factor, i + 1, options.bias),
  ]).sort(([a], [b]) => a - b);
  for (let i = 1; i < pairs.length; i++) {
    if (pairs[i][0] === pairs[i - 1][0]) throw new Error("A timestamp appears more than once.");
  }
  let cursor = 0, filled = 0;
  const start = Date.parse(experiment.start);
  if (!Number.isFinite(start)) throw new Error("Set a valid simulation start first.");
  const values = Array.from({length: experiment.steps}, (_, i) => {
    const time = start + i * 1000 * experiment.seconds;
    while (cursor + 1 < pairs.length && pairs[cursor + 1][0] <= time) cursor++;
    const [leftTime, leftValue] = pairs[cursor];
    if (time === leftTime) return leftValue;
    const right = pairs[cursor + 1];
    if (time > leftTime && right && options.gaps !== "error") {
      filled++;
      return options.gaps === "hold" ? leftValue : leftValue + (right[1] - leftValue) * (time - leftTime) / (right[0] - leftTime);
    }
    throw new Error(`No source value at ${new Date(time).toISOString()}.`);
  });
  return {values, filled};
}

function forecasts(table, options) {
  const [issued, target, value] = [options.issued, options.target, options.value].map(name => table.header.indexOf(name));
  if (Math.min(issued, target, value) < 0 || new Set([issued, target, value]).size !== 3) {
    throw new Error("Choose separate issue, target, and value columns.");
  }
  const pairs = new Set();
  return table.rows.map((row, i) => {
    const issue = stamp(row[issued], options.offset, i + 1), time = stamp(row[target], options.offset, i + 1);
    const key = `${issue}:${time}`;
    if (issue > time || pairs.has(key)) throw new Error(`Invalid or duplicated forecast on CSV data row ${i + 1}.`);
    pairs.add(key);
    return {issued: new Date(issue).toISOString(), target: new Date(time).toISOString(),
      value: numeric(row[value], options.factor, i + 1, options.bias)};
  }).sort((a, b) => a.issued.localeCompare(b.issued) || a.target.localeCompare(b.target));
}

export class TimeSeries {
  constructor(projects, snapshot, apply, status) {
    this.projects = projects;
    this.snapshot = snapshot;
    this.status = status;
    const tasks = {
      "data-import": async event => {
        const file = event.target.files[0];
        event.target.value = "";
        if (!file) return;
        const project = this.projects.active?.id;
        if (!project) throw new Error("Save a project before importing data.");
        if (file.size > 24_000_000) throw new Error("CSV files in this workspace must be under 24 MB.");
        const parsed = table((await file.text()).replace(/^\uFEFF/, ""));
        if (this.projects.active?.id !== project) return;
        const item = {id: crypto.randomUUID(), project, name: file.name, parsed};
        await this.projects.access("put", item, "profiles");
        await this.load(item.id);
        status("Dataset saved.");
      },
      "data-source": () => this.preview(),
      "data-remove": async () => {
        const entry = this.entries?.find(item => item.id === $("data-source").value);
        if (!entry || entry.project !== this.projects.active?.id) return;
        await this.projects.access("delete", entry.id, "profiles");
        await this.load();
        status("Dataset removed from library.");
      },
      "data-binding": async event => {
        const entry = this.entries?.find(item => item.id === $("data-source").value);
        if (!entry || entry.project !== this.projects.active?.id) throw new Error("Select a dataset first.");
        const options = Object.fromEntries(new FormData(event.currentTarget));
        options.factor = Number(options.factor);
        options.bias = Number(options.bias);
        if (!Number.isFinite(options.factor) || options.factor === 0 || !Number.isFinite(options.bias)) {
          throw new Error("Enter a nonzero multiplier and a finite offset.");
        }
        const {config, manifest} = this.snapshot();
        if (!options.destination) throw new Error("Select a compatible signal or forecast feed.");
        const next = structuredClone(config);
        if (options.mode === "forecast") {
          const values = forecasts(entry.parsed, options);
          if (!values.some(row => Date.parse(row.target) >= Date.parse(next.experiment.start) &&
              Date.parse(row.target) < Date.parse(next.experiment.start) + next.experiment.steps * next.experiment.seconds * 1000)) {
            throw new Error("The forecast contains no targets in this experiment.");
          }
          (next.experiment.forecasts ??= {})[options.destination] = values;
          await apply(next, `Imported ${values.length} forecast vintages.`);
        } else {
          const {values, filled} = aligned(entry.parsed, options, next.experiment);
          const port = manifest.inputs[options.destination];
          const bad = values.findIndex(value => !Number.isFinite(value) ||
            (port.minimum !== null && value < port.minimum) || (port.maximum !== null && value > port.maximum) ||
            (port.choices && !port.choices.includes(value)));
          if (bad >= 0) throw new Error(`Value at interval ${bad} is outside the signal's allowed range.`);
          (next.experiment.inputs ??= {})[options.destination] = values;
          await apply(next, `Bound ${values.length} intervals (${filled} filled).`);
        }
      },
    };
    for (const [id, task] of Object.entries(tasks)) $(id).addEventListener(
      id === "data-binding" ? "submit" : id === "data-remove" ? "click" : "change", async event => {
        event.preventDefault();
        try { await task(event); }
        catch (error) { status(error.message, true); }
      });
    $("data-binding").elements.mode.onchange = () => this.destinations();
  }

  async load(selected) {
    const project = this.projects.active?.id;
    const entries = await this.projects.projectEntries("profiles", project);
    if (project !== this.projects.active?.id) return;
    this.entries = entries;
    const choice = selected ?? $("data-source").value;
    $("data-source").replaceChildren(...entries.map(item => new Option(item.name, item.id)));
    if (entries.some(item => item.id === choice)) $("data-source").value = choice;
    this.preview();
    this.destinations();
  }

  destinations() {
    const {manifest} = this.snapshot();
    if (!manifest) return;
    const mode = $("data-binding").elements.mode.value === "forecast";
    for (const key of ["time", "gaps", "issued", "target"]) {
      const field = $("data-" + key + "-label");
      field.hidden = mode === (key === "time" || key === "gaps");
      field.querySelector("select").disabled = field.hidden;
    }
    const select = $("data-destination"), prior = select.value;
    select.replaceChildren(...Object.entries(mode ? manifest.forecasts : manifest.inputs)
      .map(([name, port]) => new Option(`${name} · ${port.unit}`, name)));
    if ([...select.options].some(option => option.value === prior)) select.value = prior;
  }

  preview() {
    const entry = this.entries?.find(item => item.id === $("data-source").value);
    const plot = $("data-preview");
    plot.replaceChildren();
    $("data-remove").disabled = !entry;
    $("data-binding").querySelector("button").disabled = !entry;
    for (const [id, defaults] of Object.entries({time: ["time", "timestamp"], value: ["value"],
      issued: ["issued", "issue_time"], target: ["target", "target_time"]})) {
      const headers = entry?.parsed.header ?? [];
      $("data-" + id).replaceChildren(...headers.map(name => new Option(name, name)));
      const preferred = defaults.find(name => headers.includes(name));
      if (preferred) $("data-" + id).value = preferred;
      else if (id === "value" && headers.length > 1) $("data-value").selectedIndex = 1;
    }
    if (!entry) {
      $("data-summary").textContent = "Import a CSV to inspect its columns and samples.";
      return;
    }
    const {header, rows} = entry.parsed;
    $("data-summary").textContent = `${rows.length.toLocaleString()} samples · ${header.length} columns · first 12 rows`;
    const cells = (row, values, tag) => values.forEach(value => {
      const cell = document.createElement(tag);
      cell.textContent = value;
      row.append(cell);
    });
    cells(plot.createTHead().insertRow(), header, "th");
    const body = plot.createTBody();
    for (const row of rows.slice(0, 12)) cells(body.insertRow(), row, "td");
  }
}
