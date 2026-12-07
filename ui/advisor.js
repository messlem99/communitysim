const $ = id => document.getElementById(id);
const SETTINGS = "communitysim.assistant";
const prompts = {
  checks: "What should I check before trusting this experiment?",
  outcome: "Summarize the latest run. Explain any failed or inconclusive assessments.",
  compare: "How should I design a fair controller comparison for this setup?",
};

export class Advisor {
  constructor(request, context) {
    this.request = request;
    this.context = context;
    this.history = [];
    this.dialog = $("assistant-dialog");
    this.form = $("assistant-settings");
    this.chat = $("assistant-chat");
    $("assistant-open").onclick = async () => {
      this.dialog.showModal();
      try { await this.load(); } catch (error) { this.status(error.message, true); }
    };
    this.form.elements.provider.onchange = () => {
      this.form.elements.model.value = this.providers[this.form.elements.provider.value].model;
      this.form.elements.key.value = "";
      this.selection();
      this.persist();
    };
    this.form.elements.model.onchange = () => this.persist();
    this.form.onsubmit = event => {
      event.preventDefault();
      this.send(true);
    };
    this.chat.onsubmit = event => {
      event.preventDefault();
      this.send(false);
    };
    $("assistant-clear").onclick = () => this.reset();
    for (const [id, text] of Object.entries(prompts)) {
      $("assistant-" + id).onclick = () => {
        this.chat.elements.message.value = text;
        this.chat.elements.message.focus();
      };
    }
  }

  async load() {
    if (this.providers) return;
    this.providers = await this.request("/api/assistant/providers");
    const {provider, model} = JSON.parse(localStorage.getItem(SETTINGS) ?? "{}");
    const select = this.form.elements.provider;
    select.replaceChildren(...Object.entries(this.providers).map(([id, item]) => new Option(item.label, id)));
    select.value = Object.hasOwn(this.providers, provider) ? provider : "nvidia";
    this.form.elements.model.value = provider === select.value && model ? model : this.providers[select.value].model;
    this.selection();
  }

  selection() {
    const local = this.form.elements.provider.value === "local";
    this.form.elements.model.readOnly = local;
    this.form.elements.key.required = !local;
    this.form.elements.key.closest("label").hidden = local;
  }

  reset() {
    this.revision = (this.revision ?? 0) + 1;
    this.history = [];
    this.chat.elements.message.value = "";
    $("assistant-transcript").replaceChildren();
    this.status("");
  }

  persist() {
    const {provider, model} = this.form.elements;
    localStorage.setItem(SETTINGS, JSON.stringify({provider: provider.value, model: model.value}));
    this.status("");
  }

  status(text, error = false) {
    $("assistant-status").textContent = text;
    $("assistant-status").classList.toggle("error", error);
  }

  transcript() {
    const log = $("assistant-transcript");
    log.replaceChildren(...this.history.map(({role, content}) => {
      const row = document.createElement("article");
      row.className = "chat-message " + role;
      const label = document.createElement("strong");
      label.textContent = role === "user" ? "You" : "Assistant";
      const paragraph = document.createElement("p");
      paragraph.textContent = content;
      row.append(label, paragraph);
      return row;
    }));
    log.scrollTop = log.scrollHeight;
  }

  async send(test) {
    if (this.busy || !this.form.reportValidity()) return;
    const message = this.chat.elements.message.value.trim();
    if (!test && !message) return;
    const {provider, model, key} = this.form.elements;
    if (!test && key.value && message.includes(key.value)) {
      this.status("Keep the API key in Settings and remove it from the message.", true);
      return;
    }
    const previous = this.history;
    const messages = [...previous, {role: "user", content: message}].slice(-15);
    const revision = this.revision;
    this.busy = true;
    const controls = [provider, model, key, $("assistant-test"), $("assistant-send")];
    controls.forEach(control => { control.disabled = true; });
    this.status(test ? "Testing connection…" : "Waiting for a response…");
    if (!test) {
      this.history = messages;
      this.transcript();
    }
    try {
      const result = await this.request("/api/assistant/" + (test ? "test" : "chat"), {
        provider: provider.value, model: model.value, key: key.value.trim(),
        ...(test ? {} : {messages, context: $("assistant-context").checked ? this.context() : {}}),
      });
      if (revision !== this.revision) return;
      if (test) {
        this.status(`Connected to ${result.provider} · ${result.model}`);
      } else {
        this.history.push({role: "assistant", content: result.message});
        this.chat.reset();
        this.transcript();
        this.status("");
      }
    } catch (error) {
      if (revision !== this.revision) return;
      this.history = previous;
      this.transcript();
      this.status(error.message, true);
    } finally {
      this.busy = false;
      controls.forEach(control => { control.disabled = false; });
    }
  }
}
