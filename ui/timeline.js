const $ = id => document.getElementById(id);
const number = new Intl.NumberFormat(undefined, {maximumSignificantDigits: 6});
const value = (item, unit = "") => typeof item === "number" ? `${number.format(item)} ${unit}`.trim() :
  item == null ? "Unavailable" : String(item);

export class Timeline {
  constructor(request, status) {
    this.request = request;
    this.status = status;
    $("timeline-channel").onchange = () => this.render();
    $("timeline-exact").onclick = async () => {
      const current = this.current;
      if (!current?.report.archive || !Number.isInteger(current.index)) return;
      $("timeline-exact").disabled = true;
      try {
        const response = await request(`/api/runs/${current.report.archive}/timeline?index=${current.index}`);
        if (this.current !== current) return;
        this.extra = response;
        this.render();
      } catch (error) {
        if (this.current === current) status(error.message, true);
      } finally {
        if (this.current === current) $("timeline-exact").disabled = false;
      }
    };
  }

  update(report, row, index) {
    this.current = {report, row, index};
    this.extra = null;
    const select = $("timeline-channel"), prior = select.value;
    const channels = Object.entries(report.resolved.manifest.ems ?? {}).filter(([, channel]) => channel.access === "write");
    select.replaceChildren(new Option("All channels", ""), ...channels.map(([name]) => new Option(name, name)));
    if (channels.some(([name]) => name === prior)) select.value = prior;
    $("timeline-exact").disabled = !report.archive || !Number.isInteger(index);
    this.render();
  }

  render() {
    if (!this.current) return;
    const {report, row: preview} = this.current;
    const row = this.extra?.row ?? preview;
    const model = report.resolved.manifest;
    const topology = model.topology ?? {};
    const channel = $("timeline-channel").value;
    const stage = (title, items) => {
      const section = document.createElement("section");
      section.className = "timeline-stage";
      const heading = document.createElement("h3");
      heading.textContent = title;
      const list = document.createElement("dl");
      for (const [label, text] of items) {
        const name = document.createElement("dt"), detail = document.createElement("dd");
        name.textContent = label;
        detail.textContent = text;
        list.append(name, detail);
      }
      section.append(heading, list);
      return section;
    };
    const observed = Object.entries(row.observation?.measurements ?? {}).map(([name, entry]) => {
      const unit = model.ems?.[name]?.port?.unit;
      return [name, [value(entry.value, unit), entry.quality, entry.time].filter(Boolean).join(" · ")];
    });
    const selections = Object.entries(model.ems ?? {}).filter(([name, port]) =>
      port.access === "write" && (channel ? channel === name : (
        Object.hasOwn(row.requests ?? {}, name) || Object.hasOwn(row.active ?? {}, port.source) ||
        (row.command_events ?? []).some(event => event.channel === name))));
    const commands = [], physical = [], metered = [];
    const meters = new Set();
    for (const [name, port] of selections) {
      const unit = port.port?.unit, source = port.source, device = source.slice(0, source.lastIndexOf("."));
      const events = (row.command_events ?? []).filter(event => event.channel === name);
      if (Object.hasOwn(row.requests ?? {}, name)) commands.push([`${name} requested`, value(row.requests[name], unit)]);
      for (const entry of events) commands.push([name, `${entry.status.replaceAll("_", " ")} · issued at interval ${entry.issued}`]);
      if (Object.hasOwn(row.delivered ?? {}, source)) commands.push([`${source} delivered`, value(row.delivered[source], unit)]);
      if (Object.hasOwn(row.active ?? {}, source)) commands.push([`${source} active`, value(row.active[source], unit)]);
      else commands.push([`${source} fixed fallback`, value(port.fallback, unit)]);
      const meter = topology.devices?.[device]?.meter;
      if (meter) meters.add(meter);
      for (const [input, reading] of Object.entries(row.equipment_inputs?.[device] ?? {})) {
        const key = `${device}.${input}`;
        if (key !== source && !physical.some(([label]) => label === key)) {
          physical.push([key, value(reading, topology.inputs?.[key]?.unit)]);
        }
      }
      for (const suffix of ["target", "power", "reactive", "energy", "tripped", "thermal_factor"]) {
        const key = `${device}.${suffix}`;
        if (Object.hasOwn(row.signals, key) && !physical.some(([label]) => label === key)) {
          physical.push([key, value(row.signals[key], model.outputs[key]?.unit)]);
        }
      }
    }
    for (const meter of (meters.size ? meters : Object.keys(topology.meters ?? {}))) {
      for (const type of ["power", "import", "export"]) {
        const key = `meter/${meter}.${type}`;
        if (Object.hasOwn(row.signals, key)) metered.push([key, value(row.signals[key], model.outputs[key]?.unit)]);
      }
    }
    const settlement = [];
    const period = this.extra?.period ?? report.settlement?.intervals?.find(item =>
      Date.parse(item.start) <= Date.parse(row.start) && Date.parse(item.end) > Date.parse(row.start));
    if (period) {
      settlement.push(["Billing period", `${period.start} to ${period.end}`], ["Shared energy", value(period.shared, "kWh")],
        ["Community credit", value(period.community_credit)], ["Net cost", value(period.net_cost)]);
      for (const [name, account] of Object.entries(period.meters)) {
        if (!meters.size || meters.has(name)) settlement.push([`${name} energy cost`, value(account.energy_cost)]);
      }
    }
    const flexibility = this.extra?.flexibility ?? report.settlement?.flexibility?.find(item => item.start === row.start);
    if (flexibility) settlement.push(["Flexibility delivered", value(flexibility.delivered_energy, "kWh")],
      ["Flexibility shortfall", value(flexibility.shortfall, "kWh")], ["Flexibility credit", value(flexibility.credit)]);
    const cap = rows => rows.length <= 60 ? rows : [...rows.slice(0, 60), ["More results", `${rows.length - 60} entries in the full interval trace`]];
    $("timeline-stages").replaceChildren(
      stage("Observations", cap(observed.length ? observed : [["Measurements", "No observations recorded."]])),
      stage("Controller and delivery", cap(commands.length ? commands : [["Controller", row.controller_due ? "No commands issued or held." : "Controller did not run."]])),
      stage("Equipment and meters", cap([...physical, ...metered])),
      stage("Settlement", cap(settlement.length ? settlement : [["Billing period",
        report.settlement && !this.extra ? "Load exact interval and settlement." : "No billing record for this interval."]])),
    );
  }
}
