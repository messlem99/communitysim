const $ = id => document.getElementById(id);
const DB = "communitysim-workspace";

function database() {
  return new Promise((resolve, reject) => {
    const opening = indexedDB.open(DB, 2);
    opening.onupgradeneeded = event => {
      if (event.oldVersion === 0) opening.result.createObjectStore("projects", {keyPath: "id"});
      const revisions = opening.result.createObjectStore("revisions", {keyPath: "id"});
      revisions.createIndex("project", "project");
      const profiles = opening.result.createObjectStore("profiles", {keyPath: "id"});
      profiles.createIndex("project", "project");
    };
    opening.onsuccess = () => resolve(opening.result);
    opening.onerror = () => reject(opening.error);
  });
}

export class Projects {
  constructor(open, create, currentConfig, onActivation, notify, layout, validate, download) {
    this.open = open;
    this.create = create;
    this.currentConfig = currentConfig;
    this.onActivation = onActivation;
    this.notify = notify;
    this.layout = layout;
    this.dialog = $("projects-dialog");
    this.form = $("project-form");
    this.db = database();
    $("projects").onclick = () => this.perform(async () => {
      await this.refresh();
      if (!this.dialog.open) this.dialog.showModal();
    });
    this.form.elements.project.onchange = () => this.selection();
    this.form.onsubmit = event => {
      event.preventDefault();
      const operation = event.submitter?.value ?? "open";
      this.perform(() => this.manage(operation));
    };
    $("revision-form").onsubmit = event => {
      event.preventDefault();
      const operation = event.submitter?.value;
      this.perform(async () => {
        if (!this.active) throw new Error("Open a saved project first.");
        if (operation === "save") {
          const label = $("revision-label").value.trim();
          if (!label) throw new Error("Enter a revision name.");
          await this.checkpoint(this.currentConfig(), label);
          $("revision-label").value = "";
          await this.refreshRevisions();
          this.notify("Revision saved.");
        } else {
          const point = await this.access("get", $("project-revisions").value, "revisions");
          if (!point || point.project !== this.active.id) throw new Error("Revision is unavailable.");
          await validate(point.config);
          await this.checkpoint(this.currentConfig(), "Before restoring " + point.label);
          const current = await this.save(point.config);
          await this.open({...current, layout: point.layout}, "Revision restored as working copy.");
          this.dialog.close();
        }
      });
    };
    $("backup-project").onclick = () => this.perform(async () => {
      const current = this.active;
      if (!current) throw new Error("Open a saved project first.");
      const config = this.currentConfig(), layout = this.layout();
      const [revisions, profiles] = await Promise.all([
        this.projectEntries("revisions", current.id), this.projectEntries("profiles", current.id),
      ]);
      download("project.package.json", {format: "communitysim-project-1", name: current.name, config, layout,
        revisions: revisions.map(({label, config, layout, created}) => ({label, config, layout, created})),
        profiles: profiles.map(({name, parsed}) => ({name, parsed}))});
      this.notify("Project package exported.");
    });
    $("restore-project-package").onchange = event => {
      const file = event.target.files[0];
      event.target.value = "";
      if (!file) return;
      this.perform(async () => {
        if (file.size > 64_000_000) throw new Error("Project packages must be under 64 MB.");
        const pack = JSON.parse(await file.text());
        if (pack.format !== "communitysim-project-1" || typeof pack.name !== "string" ||
            !pack.name.trim() || pack.name.length > 96 || !Array.isArray(pack.revisions) || !Array.isArray(pack.profiles) ||
            pack.revisions.length > 1024 || pack.profiles.length > 256) {
          throw new Error("Choose a workspace project package.");
        }
        await validate(pack.config);
        for (const point of pack.revisions) {
          if (typeof point.label !== "string" || !point.label || point.label.length > 96 ||
              !Number.isFinite(point.created) || Math.abs(point.created) > 8.64e15 ||
              !point.config?.installation || !point.config?.experiment) throw new Error("Invalid saved revision.");
        }
        for (const item of pack.profiles) {
          const {header, rows} = item.parsed ?? {};
          if (typeof item.name !== "string" || !Array.isArray(header) || !Array.isArray(rows) || !header.length ||
              !rows.length || header.some(name => typeof name !== "string" || !name) || new Set(header).size !== header.length ||
              rows.some(row => !Array.isArray(row) || row.length !== header.length || row.some(cell => typeof cell !== "string"))) {
            throw new Error("Invalid dataset inside project package.");
          }
        }
        const project = await this.add(pack.config, pack.name, {revisions: pack.revisions, profiles: pack.profiles});
        await this.open({...project, layout: pack.layout}, "Project package imported.");
        this.dialog.close();
      });
    };
    $("project-delete-confirm").onclick = () => this.perform(() => this.remove());
    $("project-delete-cancel").onclick = () => { $("project-delete").hidden = true; };
  }

  async access(method, value, store = "projects") {
    const db = await this.db;
    return new Promise((resolve, reject) => {
      const mode = ["put", "delete"].includes(method) ? "readwrite" : "readonly";
      const txn = db.transaction(store, mode);
      const operation = txn.objectStore(store)[method](value);
      txn.oncomplete = () => resolve(operation.result);
      txn.onabort = () => reject(txn.error ?? new Error("Project storage transaction stopped."));
    });
  }

  async perform(work) {
    if (this.busy) return;
    this.busy = true;
    const elements = [...this.dialog.querySelectorAll("button, select, input")];
    const states = elements.map(element => element.disabled);
    elements.forEach(element => { element.disabled = true; });
    try {
      $("project-message").textContent = "";
      await work();
    } catch (error) {
      this.notify(error.message, true);
      $("project-message").textContent = error.message;
    } finally {
      elements.forEach((element, index) => { element.disabled = states[index]; });
      this.buttons();
      $("revision-restore").disabled = !$("project-revisions").value;
      this.busy = false;
    }
  }

  async refresh() {
    this.entries = (await this.access("getAll")).sort((a, b) => b.updated - a.updated);
    const select = this.form.elements.project;
    const chosen = select.value || this.active?.id;
    select.replaceChildren(...this.entries.map(entry =>
      new Option(entry.name + (entry.id === this.active?.id ? " · current" : ""), entry.id)));
    if (this.entries.some(entry => entry.id === chosen)) select.value = chosen;
    this.selection();
    await this.refreshRevisions();
  }

  async projectEntries(store, project = this.active?.id) {
    if (!project) return [];
    const db = await this.db;
    return new Promise((resolve, reject) => {
      const txn = db.transaction(store, "readonly");
      const query = txn.objectStore(store).index("project").getAll(project);
      txn.oncomplete = () => resolve(query.result);
      txn.onabort = () => reject(txn.error ?? new Error("Project records are unavailable."));
    });
  }

  async refreshRevisions() {
    const revisions = await this.projectEntries("revisions");
    const list = $("project-revisions");
    const previous = list.value;
    list.replaceChildren(...revisions.sort((a, b) => b.created - a.created)
      .map(entry => new Option(entry.label + " · " + new Date(entry.created).toLocaleString(), entry.id)));
    list.value = revisions.some(point => point.id === previous) ? previous : revisions[0]?.id ?? "";
    $("revision-restore").disabled = !list.value;
    $("revision-form").hidden = !this.active;
    $("revision-project").textContent = this.active?.name ?? "";
  }

  async checkpoint(config, label) {
    if (!this.active) return null;
    const project = this.active.id;
    const point = {id: crypto.randomUUID(), project, label: label.slice(0, 96), config,
      layout: this.layout(), created: Date.now()};
    const db = await this.db;
    return new Promise((resolve, reject) => {
      const txn = db.transaction(["projects", "revisions"], "readwrite");
      const lookup = txn.objectStore("projects").get(project);
      lookup.onsuccess = () => {
        if (lookup.result) txn.objectStore("revisions").add(point);
        else txn.abort();
      };
      txn.oncomplete = () => resolve(point);
      txn.onabort = () => reject(txn.error ?? new Error("Project is unavailable."));
    });
  }

  selection() {
    this.selected = this.entries?.find(entry => entry.id === this.form.elements.project.value);
    this.form.elements.name.value = this.selected?.name ?? "";
    $("project-delete").hidden = true;
    this.buttons();
  }

  buttons() {
    for (const id of ["project-open", "project-rename", "project-copy", "project-remove"]) {
      $(id).disabled = !this.selected;
    }
  }

  async manage(operation) {
    const name = this.form.elements.name.value.trim();
    const entry = this.selected;
    if (operation === "save") {
      const current = this.currentConfig();
      if (!current) throw new Error("Open an experiment first.");
      const project = await this.add(current, name || "Saved experiment");
      await this.open(project, "Project saved.");
      this.dialog.close();
    } else if (operation === "remove") {
      $("project-delete-target").textContent = entry.name;
      $("project-delete").hidden = false;
      $("project-delete-cancel").focus();
    } else if (operation === "open") {
      await this.open(entry, "Project opened.");
      this.dialog.close();
    } else if (operation === "rename") {
      if (!name) throw new Error("Enter a project name.");
      if (this.entries.some(other => other.id !== entry.id && other.name.toLowerCase() === name.toLowerCase())) {
        throw new Error("A project already uses this name.");
      }
      const renamed = await this.update(entry.id, {name});
      if (!renamed) throw new Error("This project was deleted in another tab.");
      if (this.active?.id === entry.id) this.activate(renamed);
      await this.refresh();
      this.notify("Project renamed.");
    } else if (operation === "copy") {
      const copy = await this.add(entry.config, entry.name + " copy");
      await this.open(copy, "Project duplicated.");
      this.dialog.close();
    } else {
      await this.create();
      this.dialog.close();
    }
  }

  async remove() {
    const entry = this.selected;
    const db = await this.db;
    await new Promise((resolve, reject) => {
      const txn = db.transaction(["projects", "revisions", "profiles"], "readwrite");
      txn.objectStore("projects").delete(entry.id);
      for (const name of ["revisions", "profiles"]) {
        const store = txn.objectStore(name);
        const keys = store.index("project").getAllKeys(entry.id);
        keys.onsuccess = () => keys.result.forEach(key => store.delete(key));
      }
      txn.oncomplete = resolve;
      txn.onabort = () => reject(txn.error ?? new Error("Project deletion stopped."));
    });
    const layoutPrefix = "communitysim.layout:" + entry.id + ":";
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith(layoutPrefix)) localStorage.removeItem(key);
    }
    // Keep an open experiment available for export after removing its saved copy.
    if (entry.id === this.active?.id) this.activate(null);
    await this.refresh();
    this.notify("Project deleted.");
  }

  async add(config, name, {revisions = [], profiles = []} = {}) {
    const db = await this.db;
    return new Promise((resolve, reject) => {
      const txn = db.transaction(["projects", "revisions", "profiles"], "readwrite");
      const store = txn.objectStore("projects");
      const reading = store.getAll();
      let entry;
      reading.onsuccess = () => {
        const taken = new Set(reading.result.map(item => item.name.toLowerCase()));
        let unique = name;
        for (let suffix = 2; taken.has(unique.toLowerCase()); suffix++) {
          const ending = " " + suffix;
          unique = name.slice(0, 96 - ending.length) + ending;
        }
        entry = {id: crypto.randomUUID(), name: unique, config, generation: 0, updated: Date.now()};
        store.add(entry);
        for (const [type, items] of Object.entries({revisions, profiles})) {
          for (const item of items) txn.objectStore(type).add({...item, id: crypto.randomUUID(), project: entry.id});
        }
      };
      txn.oncomplete = () => resolve(entry);
      txn.onabort = () => reject(txn.error ?? new Error("Project could not be saved."));
    });
  }

  activate(project) {
    this.active = project;
    if (project) localStorage.setItem(DB, project.id);
    else localStorage.removeItem(DB);
    $("project-name").textContent = project?.name ?? "Unsaved experiment";
    this.onActivation(project?.id);
  }

  async restore() {
    const id = localStorage.getItem(DB);
    return id ? this.access("get", id) : null;
  }

  async update(id, changes) {
    const db = await this.db;
    return new Promise((resolve, reject) => {
      const txn = db.transaction("projects", "readwrite");
      const store = txn.objectStore("projects");
      const reading = store.get(id);
      let updated;
      reading.onsuccess = () => {
        if (!reading.result) return;
        const current = reading.result;
        if ("config" in changes && (current.generation ?? 0) !== (this.active?.generation ?? 0)) {
          txn.abort();
          return;
        }
        updated = {...current, ...changes, updated: Date.now()};
        if ("config" in changes) updated.generation = (current.generation ?? 0) + 1;
        store.put(updated);
      };
      txn.oncomplete = () => resolve(updated);
      txn.onabort = () => reject(txn.error ?? new Error("Project changed in another tab. Reopen it before editing."));
    });
  }

  async save(config) {
    const id = this.active?.id;
    if (!id) return;
    const updated = await this.update(id, {config});
    if (this.active?.id === id) this.activate(updated ?? null);
    return updated;
  }
}
