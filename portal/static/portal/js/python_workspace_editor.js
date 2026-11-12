const editorCards = Array.from(document.querySelectorAll("[data-python-editor]"));
const editorInstances = new Map();
const pendingSaves = new Map();
const inFlightSaves = new Map();
const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";

function setStatus(card, text, state = "idle") {
  const node = card.querySelector("[data-editor-save-state]");
  if (node) {
    node.textContent = text;
    node.dataset.state = state;
  }
  const global = document.getElementById("pw-global-save-state");
  if (global) {
    global.textContent = text;
    global.dataset.state = state;
  }
}

async function savePayload(card) {
  const source = card.querySelector("[data-code-input]");
  if (!source || card.dataset.dirty !== "true") return true;

  // Serialize writes for each question so an older request cannot finish last
  // and overwrite newer source code.
  const inFlight = inFlightSaves.get(card);
  if (inFlight) {
    let previousSucceeded = false;
    try { previousSucceeded = await inFlight; } catch (_error) { return false; }
    if (!previousSucceeded) return false;
    if (card.dataset.dirty === "true") return savePayload(card);
    return true;
  }

  const filename = card.querySelector("[data-uploaded-filename]")?.value || "";
  const versionAtSend = card.dataset.changeVersion || "0";
  const body = new URLSearchParams();
  body.set("source_code", source.value);
  body.set("uploaded_filename", filename);
  setStatus(card, "Saving…", "saving");

  const operation = (async () => {
    const response = await fetch(card.dataset.saveUrl, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        "X-CSRFToken": csrfToken,
        "X-Requested-With": "XMLHttpRequest"
      },
      body
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.saved) {
      throw new Error(data.error || `Save failed (${response.status})`);
    }
    return true;
  })();
  inFlightSaves.set(card, operation);

  let succeeded = false;
  try {
    succeeded = await operation;
    if ((card.dataset.changeVersion || "0") === versionAtSend) {
      card.dataset.dirty = "false";
      setStatus(card, `Saved at ${new Date().toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"})}`, "saved");
    } else {
      // The user continued typing during this save. Immediately persist the
      // newer content after the current request completes.
      card.dataset.dirty = "true";
    }
  } catch (error) {
    setStatus(card, "Not saved — check connection", "error");
    console.warn("Python answer autosave failed:", error);
    return false;
  } finally {
    if (inFlightSaves.get(card) === operation) inFlightSaves.delete(card);
  }

  if (succeeded && card.dataset.dirty === "true") return savePayload(card);
  return succeeded;
}

function scheduleSave(card) {
  const source = card.querySelector("[data-code-input]");
  if (!source) return;
  card.dataset.dirty = "true";
  card.dataset.changeVersion = String((Number(card.dataset.changeVersion) || 0) + 1);
  setStatus(card, "Saving…", "saving");
  const existing = pendingSaves.get(card);
  if (existing) window.clearTimeout(existing);
  pendingSaves.set(card, window.setTimeout(() => {
    pendingSaves.delete(card);
    savePayload(card);
  }, 850));
}

async function saveNow(card) {
  const timer = pendingSaves.get(card);
  if (timer) {
    window.clearTimeout(timer);
    pendingSaves.delete(card);
  }
  if (card.dataset.dirty !== "true") {
    const active = inFlightSaves.get(card);
    if (!active) return true;
    try { return await active; } catch (_error) { return false; }
  }
  return savePayload(card);
}

function initializeQuestionNavigation() {
  const panels = Array.from(document.querySelectorAll("[data-question-panel]"));
  const buttons = Array.from(document.querySelectorAll("[data-question-target]"));
  if (!panels.length || !buttons.length) return;
  let currentIndex = 0;
  function show(index) {
    currentIndex = Math.max(0, Math.min(index, panels.length - 1));
    panels.forEach((panel, i) => {
      panel.classList.toggle("is-hidden", i !== currentIndex);
      panel.setAttribute("aria-hidden", i === currentIndex ? "false" : "true");
    });
    buttons.forEach((button, i) => {
      button.classList.toggle("is-active", i === currentIndex);
      button.setAttribute("aria-current", i === currentIndex ? "step" : "false");
    });
    const currentPanel = panels[currentIndex];
    const card = currentPanel?.querySelector("[data-python-editor]");
    const instance = card ? editorInstances.get(card) : null;
    if (instance) requestAnimationFrame(() => instance.requestMeasure());
  }
  buttons.forEach((button, index) => button.addEventListener("click", () => show(index)));
  panels.forEach((panel, index) => {
    panel.querySelector("[data-question-prev]")?.addEventListener("click", () => show(index - 1));
    panel.querySelector("[data-question-next]")?.addEventListener("click", () => show(index + 1));
  });
  show(0);
}

function initializeFullscreen() {
  document.querySelectorAll("[data-fullscreen]").forEach(button => {
    button.addEventListener("click", () => {
      const card = button.closest("[data-python-editor]");
      if (!card) return;
      const entering = !card.classList.contains("is-fullscreen");
      document.querySelectorAll("[data-python-editor].is-fullscreen").forEach(item => item.classList.remove("is-fullscreen"));
      card.classList.toggle("is-fullscreen", entering);
      document.body.classList.toggle("pw-fullscreen-open", entering);
      button.setAttribute("aria-pressed", entering ? "true" : "false");
      const instance = editorInstances.get(card);
      if (instance) requestAnimationFrame(() => instance.requestMeasure());
    });
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      const card = document.querySelector("[data-python-editor].is-fullscreen");
      if (card) {
        card.classList.remove("is-fullscreen");
        document.body.classList.remove("pw-fullscreen-open");
        const instance = editorInstances.get(card);
        if (instance) requestAnimationFrame(() => instance.requestMeasure());
      }
    }
  });
}

function initializeFileUploads() {
  document.querySelectorAll("[data-python-file]").forEach(input => {
    input.addEventListener("change", async () => {
      const file = input.files?.[0];
      const card = input.closest("[data-python-editor]");
      if (!file || !card) return;
      if (!file.name.toLowerCase().endsWith(".py")) {
        alert("Please select a Python .py file.");
        input.value = "";
        return;
      }
      if (file.size > 150 * 1024) {
        alert("The .py file must be 150 KB or smaller.");
        input.value = "";
        return;
      }
      try {
        const code = await file.text();
        const instance = editorInstances.get(card);
        const textarea = card.querySelector("[data-code-input]");
        if (instance) {
          instance.dispatch({changes: {from: 0, to: instance.state.doc.length, insert: code}});
        } else if (textarea) {
          textarea.value = code;
          textarea.dispatchEvent(new Event("input", {bubbles: true}));
        }
        const filenameField = card.querySelector("[data-uploaded-filename]");
        if (filenameField) filenameField.value = file.name;
        const label = card.querySelector("[data-file-name]");
        if (label) label.textContent = file.name;
        scheduleSave(card);
      } catch (error) {
        alert("The selected Python file could not be read.");
      }
    });
  });
}

function initializePlainTextFallback() {
  editorCards.forEach(card => {
    const textarea = card.querySelector("[data-code-input]");
    if (!textarea) return;
    textarea.addEventListener("input", () => scheduleSave(card));
  });
}

async function initializeCodeMirror() {
  try {
    const [{EditorView, basicSetup}, {python}, {oneDark}] = await Promise.all([
      import("https://esm.sh/codemirror@6.0.2"),
      import("https://esm.sh/@codemirror/lang-python@6.2.1"),
      import("https://esm.sh/@codemirror/theme-one-dark@6.1.2")
    ]);

    for (const card of editorCards) {
      const mount = card.querySelector("[data-editor-mount]");
      const textarea = card.querySelector("[data-code-input]");
      if (!mount || !textarea) continue;
      const readOnly = card.dataset.readonly === "true";
      const updateListener = EditorView.updateListener.of(update => {
        if (!update.docChanged) return;
        textarea.value = update.state.doc.toString();
        if (!readOnly) scheduleSave(card);
      });
      const extensions = [
        basicSetup,
        python(),
        oneDark,
        EditorView.lineWrapping,
        updateListener,
        EditorView.theme({
          "&": {minHeight: "300px", fontSize: "14px"},
          ".cm-scroller": {fontFamily: "'Cascadia Code', 'Fira Code', Consolas, monospace", lineHeight: "1.65"},
          ".cm-gutters": {backgroundColor: "#20232b", borderRight: "1px solid #3a3f4b", color: "#7f899b"},
          ".cm-activeLineGutter": {backgroundColor: "#303541"},
          ".cm-activeLine": {backgroundColor: "#ffffff08"},
          ".cm-cursor": {borderLeftColor: "#c5b8ff"}
        })
      ];
      if (readOnly) extensions.push(EditorView.editable.of(false), EditorView.contentAttributes.of({"aria-readonly": "true"}));
      const editor = new EditorView({
        doc: textarea.value || "",
        extensions,
        parent: mount
      });
      editorInstances.set(card, editor);
      mount.hidden = false;
      textarea.classList.add("pw-editor-fallback-hidden");
      setStatus(card, readOnly ? "Submitted source code" : "Draft ready", readOnly ? "saved" : "idle");
    }
  } catch (error) {
    console.warn("CodeMirror could not be loaded; keeping the plain-text editor available.", error);
    editorCards.forEach(card => setStatus(card, "Basic editor active — syntax colours unavailable", "warning"));
  }
}

function initializeSubmitFlow() {
  const form = document.getElementById("pw-student-submission-form");
  if (!form) return;
  let submitting = false;
  form.addEventListener("submit", async event => {
    if (submitting) return;
    event.preventDefault();
    const button = document.getElementById("pw-submit-assignment");
    const confirmed = window.confirm("Submit all your Python answers now? Your current version will be preserved in submission history.");
    if (!confirmed) return;
    submitting = true;
    if (button) {
      button.disabled = true;
      button.textContent = "Saving and submitting…";
    }
    const results = await Promise.all(editorCards.map(saveNow));
    if (results.some(result => result === false)) {
      // The final POST carries all code in hidden textarea fields as a second save path.
      setStatus(form, "Submitting the code included in this form…", "warning");
    }
    form.submit();
  });
  document.getElementById("pw-save-all-drafts")?.addEventListener("click", async () => {
    const button = document.getElementById("pw-save-all-drafts");
    if (button) button.disabled = true;
    const results = await Promise.all(editorCards.map(saveNow));
    if (button) {
      button.disabled = false;
      button.textContent = results.every(Boolean) ? "All drafts saved" : "Try saving again";
    }
  });
}

initializePlainTextFallback();
initializeQuestionNavigation();
initializeFullscreen();
initializeFileUploads();
initializeSubmitFlow();
initializeCodeMirror();

window.addEventListener("online", () => {
  editorCards.forEach(card => {
    if (card.dataset.dirty === "true") saveNow(card);
  });
});
window.setInterval(() => {
  editorCards.forEach(card => {
    if (card.dataset.dirty === "true") saveNow(card);
  });
}, 20000);
