const $ = id => document.getElementById(id);
const colors = ["#087759", "#264e86", "#9d4c24", "#72518d", "#8c6900", "#216b7a"];
const dashes = [[], [6, 3], [2, 3], [8, 3, 2, 3]];
const digits = new Intl.NumberFormat(undefined, {maximumSignificantDigits: 6});
const date = new Intl.DateTimeFormat("en-GB", {timeZone: "UTC", month: "short", day: "numeric",
                                              hour: "2-digit", minute: "2-digit", second: "2-digit"});

function download(name, blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export class Inspector {
  constructor(status, onCursor) {
    this.status = status;
    this.onCursor = onCursor;
    this.from = 0;
    this.to = 0;
    this.cursor = 0;
    this.selected = [];
    this.canvas = $("chart");
    this.resize = new ResizeObserver(() => this.draw());
    this.resize.observe($("plot"));
    $("trace").onchange = () => {
      const current = $("trace").value;
      if (current && !this.selected.includes(current)) {
        this.selected = [current, ...this.selected.slice(1)];
      }
      this.refresh();
    };
    $("add-trace").onclick = () => {
      const other = $("trace-choice").value;
      if (other && !this.selected.includes(other) && this.selected.length < 6) {
        this.selected.push(other);
        this.refresh();
      }
    };
    for (const id of ["plot-layout", "trace-reference", "run-overlay"]) $(id).onchange = () => this.refresh();
    $("zoom-in").onclick = () => this.zoom(.5);
    $("zoom-out").onclick = () => this.zoom(2);
    $("pan-left").onclick = () => this.pan(-.25);
    $("pan-right").onclick = () => this.pan(.25);
    $("reset-view").onclick = () => this.range(0, this.rows.length - 1);
    $("cursor-index").oninput = event => this.moveCursor(Number(event.target.value));
    for (const kind of ["png", "svg", "pdf", "csv"]) {
      $("figure-" + kind).onclick = async () => {
        try { await this.export(kind); }
        catch (error) { this.status(error.message, true); }
      };
    }
    this.canvas.addEventListener("pointerdown", event => {
      this.drag = {x: event.clientX, start: this.from, end: this.to};
      this.canvas.setPointerCapture(event.pointerId);
      this.moveCursor(this.indexAt(event));
    });
    this.canvas.addEventListener("pointermove", event => {
      if (!this.rows) return;
      if (this.drag && Math.abs(event.clientX - this.drag.x) > 4) {
        const shift = Math.round((this.drag.x - event.clientX) /
          Math.max(1, this.canvas.clientWidth - 68) * (this.drag.end - this.drag.start));
        this.range(this.drag.start + shift, this.drag.end + shift);
      } else this.moveCursor(this.indexAt(event));
    });
    this.canvas.addEventListener("pointerup", () => { this.drag = null; });
    this.canvas.addEventListener("pointercancel", () => { this.drag = null; });
    this.canvas.addEventListener("wheel", event => {
      if (!event.ctrlKey || !this.rows) return;
      event.preventDefault();
      this.zoom(event.deltaY > 0 ? 1.4 : 0.7, this.indexAt(event));
    }, {passive: false});
  }

  load(report, baseline) {
    this.report = report;
    this.rows = report.rows;
    this.baseline = baseline && baseline.run !== report.run && baseline.experiment === report.experiment &&
      baseline.rows.length === this.rows.length &&
      baseline.rows.every((row, i) => row.start === this.rows[i].start && row.end === this.rows[i].end) ? baseline : null;
    this.units = report.resolved.manifest.outputs;
    const keys = Object.keys(this.rows[0]?.signals ?? {});
    const first = keys.find(name => /^meter\/.*\.power$/.test(name)) ?? keys[0];
    this.selected = first ? [first] : [];
    for (const id of ["trace", "trace-choice"]) {
      $(id).replaceChildren(...keys.map(name => new Option(name, name)));
    }
    $("trace").value = first ?? "";
    $("run-overlay").disabled = !this.baseline;
    $("run-overlay").checked = Boolean(this.baseline);
    this.from = this.cursor = 0;
    this.to = Math.max(0, this.rows.length - 1);
    this.refresh();
  }

  series() {
    const groups = new Map();
    for (const [i, name] of this.selected.entries()) {
      const unit = this.units[name]?.unit ?? "1";
      const clock = this.units[name]?.timestamp === "interval_start" ? "start" : "end";
      const group = $("plot-layout").value === "signals" ? name : unit;
      if (!groups.has(group)) groups.set(group, {unit, lines: []});
      const assessment = Object.values(this.report.resolved.tests).find(
        test => test.metric === "trace" && test.signal === name);
      const lines = groups.get(group).lines;
      const color = colors[i];
      const values = rows => rows.map(row => row.signals[name]);
      lines.push({label: name, color, style: i % 4, values: values(this.rows), clock});
      if ($("trace-reference").checked && assessment?.expected) {
        lines.push({label: name + " · reference", color, style: 1, values: assessment.expected, clock});
      }
      if ($("run-overlay").checked && this.baseline) {
        lines.push({label: name + " · baseline", color, style: 2, values: values(this.baseline.rows), clock});
      }
    }
    return [...groups.values()];
  }

  range(start, end) {
    const width = Math.min(end - start, this.rows.length - 1);
    this.from = Math.max(0, Math.min(start, this.rows.length - 1 - width));
    this.to = this.from + width;
    this.cursor = Math.min(this.to, Math.max(this.from, this.cursor));
    this.refresh();
  }

  zoom(factor, center = this.cursor) {
    const width = Math.min(this.rows.length - 1, Math.max(1, Math.round((this.to - this.from) * factor)));
    const offset = (center - this.from) / Math.max(1, this.to - this.from);
    const start = center - Math.round(width * offset);
    this.range(start, start + width);
  }

  pan(fraction) {
    const shift = Math.sign(fraction) * Math.max(1, Math.round((this.to - this.from) * Math.abs(fraction)));
    this.range(this.from + shift, this.to + shift);
  }

  indexAt(event) {
    const box = this.canvas.getBoundingClientRect();
    const relative = (event.clientX - box.left - 52) / Math.max(1, box.width - 68);
    return Math.max(this.from, Math.min(this.to, this.from + Math.round(relative * (this.to - this.from))));
  }

  moveCursor(index) {
    if (this.cursor === index) return;
    this.cursor = index;
    this.cursorValues();
    this.draw();
  }

  cursorValues() {
    if (!this.rows?.length) return;
    $("cursor-index").min = this.from;
    $("cursor-index").max = this.to;
    $("cursor-index").value = this.cursor;
    const row = this.rows[this.cursor];
    const index = this.report.interval_indices?.[this.cursor] ??
      ((this.report.interval_count ?? this.rows.length) === this.rows.length ? this.cursor : null);
    this.onCursor?.(this.report, row, index);
    const debug = Object.entries(row.controller_debug ?? {});
    $("debug-samples").hidden = !debug.length;
    $("debug-values").textContent = debug.map(([name, value]) =>
      `${name} = ${value ?? "unavailable"}`).join("\n");
    $("cursor-time").textContent = `${row.start} to ${row.end} · gateway ${row.gateway ? "online" : "offline"}`;
    const fragment = document.createDocumentFragment();
    for (const group of this.groups) {
      for (const line of group.lines) {
        const tr = document.createElement("tr");
        const value = line.values[this.cursor];
        for (const text of [line.label, Number.isFinite(value) ? `${digits.format(value)} ${group.unit}` : "Unavailable", row[line.clock]]) {
          const td = document.createElement("td");
          td.textContent = text;
          tr.append(td);
        }
        fragment.append(tr);
      }
    }
    $("samples").replaceChildren(fragment);
  }

  refresh() {
    if (!this.rows?.length) return;
    $("selection").replaceChildren(...this.selected.map((name, i) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = name + " ×";
      button.setAttribute("aria-label", "Remove " + name);
      button.disabled = this.selected.length === 1;
      button.onclick = () => {
        this.selected.splice(i, 1);
        $("trace").value = this.selected[0];
        this.refresh();
      };
      return button;
    }));
    $("add-trace").disabled = this.selected.length >= 6;
    this.groups = this.series();
    $("plot-legend").replaceChildren(...this.groups.flatMap(group => group.lines.map(line => {
      const entry = document.createElement("li");
      const sample = document.createElement("span");
      sample.style.borderColor = line.color;
      sample.style.borderTopStyle = line.style === 0 ? "solid" : line.style === 2 ? "dotted" : "dashed";
      entry.append(sample, document.createTextNode(line.label));
      return entry;
    })));
    for (const group of this.groups) {
      let low = Infinity, high = -Infinity;
      for (const line of group.lines) {
        for (let i = this.from; i <= this.to; i++) {
          const value = line.values[i];
          if (!Number.isFinite(value)) continue;
          low = Math.min(low, value);
          high = Math.max(high, value);
        }
      }
      group.low = Number.isFinite(low) ? low : 0;
      group.high = Number.isFinite(high) ? high : 1;
    }
    this.cursorValues();
    this.draw();
  }

  draw() {
    if (!this.rows?.length || !this.canvas.clientWidth || !this.selected.length || !this.groups) return;
    const groups = this.groups;
    const canvas = this.canvas;
    const width = canvas.clientWidth, height = groups.length * 164 + 32;
    const ratio = window.devicePixelRatio || 1;
    canvas.height = height * ratio;
    canvas.width = width * ratio;
    canvas.style.height = height + "px";
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio);
    const dataWidth = width - 68;
    const range = Math.max(1, this.to - this.from);
    const x = index => 52 + dataWidth * (index - this.from) / range;
    ctx.font = "11px system-ui";
    for (const [panel, group] of groups.entries()) {
      const top = panel * 164 + 20;
      const bottom = top + 124;
      let {low, high} = group;
      if (low === high) { low -= .5; high += .5; }
      const y = value => bottom - (value - low) * 124 / (high - low);
      ctx.fillStyle = "#294e47";
      ctx.fillText(group.unit, 8, top - 7);
      ctx.setLineDash([]);
      for (let tick = 0; tick <= 4; tick++) {
        const value = high - tick * (high - low) / 4;
        const lineY = y(value);
        ctx.strokeStyle = "#d1dfd9";
        ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(52, lineY); ctx.lineTo(width - 16, lineY); ctx.stroke();
        ctx.fillText(digits.format(value), 8, lineY + 3);
      }
      ctx.fillStyle = "rgba(134, 83, 55, .13)";
      for (let i = this.from; i <= this.to; i++) {
        if (!this.rows[i].gateway) ctx.fillRect(x(i), top, Math.min(dataWidth / range, width - 16 - x(i)), 124);
      }
      for (const line of group.lines) {
        ctx.strokeStyle = line.color;
        ctx.setLineDash(dashes[line.style]);
        ctx.lineWidth = 1.5;
        let last = false;
        ctx.beginPath();
        for (let i = this.from; i <= this.to; i++) {
          const value = line.values[i];
          if (!Number.isFinite(value)) { last = false; continue; }
          if (last) ctx.lineTo(x(i), y(value)); else ctx.moveTo(x(i), y(value));
          last = true;
        }
        ctx.stroke();
        const value = line.values[this.cursor];
        if (Number.isFinite(value)) {
          ctx.fillStyle = line.color;
          ctx.beginPath(); ctx.arc(x(this.cursor), y(value), 3, 0, Math.PI * 2); ctx.fill();
        }
      }
      ctx.setLineDash([3, 4]);
      ctx.strokeStyle = "#465954";
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x(this.cursor), top); ctx.lineTo(x(this.cursor), bottom); ctx.stroke();
    }
    ctx.setLineDash([]);
    ctx.fillStyle = "#294e47";
    const count = Math.min(this.to - this.from + 1, width < 520 ? 2 : 5);
    for (let tick = 0; tick < count; tick++) {
      const index = this.from + Math.round((this.to - this.from) * tick / Math.max(1, count - 1));
      const label = date.format(new Date(this.rows[index].start));
      const left = Math.min(width - ctx.measureText(label).width - 4, Math.max(4, x(index) - ctx.measureText(label).width / 2));
      ctx.fillText(label, left, height - 19);
    }
    ctx.fillText("UTC · interval start", Math.max(4, width / 2 - 52), height - 3);
  }

  async export(kind) {
    const panels = this.series();
    const slice = values => values.slice(this.from, this.to + 1);
    const rows = slice(this.rows);
    if (kind === "csv") {
      const lines = panels.flatMap(panel => panel.lines.map(line => ({...line, unit: panel.unit})));
      const headings = ["interval_start", "interval_end", ...lines.map(line => `${line.label} [${line.unit}]`)];
      const quote = value => '"' + String(value ?? "").replaceAll('"', '""') + '"';
      const text = [headings, ...rows.map((row, i) => [row.start, row.end, ...lines.map(line => line.values[this.from + i])])]
        .map(row => row.map(quote).join(",")).join("\n");
      download("trajectories.csv", new Blob([text + "\n"], {type: "text/csv"}));
      return;
    }
    const response = await fetch("/api/figure", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({format: kind, width: $("figure-width").value,
        times: rows.map(row => row.start), outages: rows.map(row => !row.gateway),
        panels: panels.map(group => ({unit: group.unit, lines: group.lines.map(
          line => ({label: line.label, color: line.color, style: line.style, values: slice(line.values)}))}))}),
    });
    if (!response.ok) throw new Error((await response.json()).error ?? "Figure export failed");
    download("trajectories." + kind, await response.blob());
  }
}
