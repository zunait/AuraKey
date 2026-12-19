(() => {
  const { invoke } = window.__TAURI__.core;
  const { listen } = window.__TAURI__.event;

  const form = document.getElementById("settingsForm");
  const apiKeyInput = document.getElementById("apiKey");
  const keyBadge = document.getElementById("keyBadge");
  const modeInput = document.getElementById("mode");
  const pasteInput = document.getElementById("pasteShortcut");
  const hotkeyInput = document.getElementById("hotkey");
  const langInput = document.getElementById("languages");
  const vocabInput = document.getElementById("vocab");
  const autoPasteInput = document.getElementById("autoPaste");
  const saveMsg = document.getElementById("saveMsg");
  const historyList = document.getElementById("historyList");

  function renderView(view) {
    const cfg = view.config;
    modeInput.value = cfg.mode || "SMART";
    pasteInput.value = cfg.paste_shortcut || "ctrl+v";
    hotkeyInput.value = cfg.hotkey || "Ctrl+Shift+Space";
    langInput.value = (cfg.language_codes || []).join(", ");
    vocabInput.value = (cfg.custom_vocabulary || []).join("\n");
    autoPasteInput.checked = Boolean(cfg.auto_paste);

    keyBadge.textContent = view.has_api_key ? "Saved" : "Not set";
    keyBadge.classList.toggle("ok", Boolean(view.has_api_key));

    renderHistory(view.history || []);
  }

  function renderHistory(items) {
    historyList.replaceChildren();
    if (!items.length) {
      const p = document.createElement("p");
      p.className = "empty";
      p.textContent = "No dictations yet. Click Record on the floating pill to start.";
      historyList.appendChild(p);
      return;
    }

    items.forEach((entry) => {
      const row = document.createElement("div");
      row.className = "history-item";

      const meta = document.createElement("div");
      meta.className = "history-meta";
      const info = document.createElement("span");
      info.textContent = `${entry.timestamp} · ${entry.mode} · ${entry.pasted ? "Pasted" : "Saved"}`;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "copy-mini";
      btn.textContent = "Copy";
      btn.addEventListener("click", () => {
        invoke("copy_text", { text: entry.text }).then(() => {
          btn.textContent = "Copied";
          setTimeout(() => {
            btn.textContent = "Copy";
          }, 1200);
        });
      });
      meta.append(info, btn);

      const text = document.createElement("p");
      text.className = "history-text";
      text.textContent = entry.text;

      row.append(meta, text);
      historyList.appendChild(row);
    });
  }

  function load() {
    invoke("get_settings").then(renderView).catch(() => {});
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    saveMsg.textContent = "";
    saveMsg.classList.remove("err");

    const newConfig = {
      model: "gemini-transcribe-live-1",
      mode: modeInput.value,
      paste_shortcut: pasteInput.value,
      hotkey: hotkeyInput.value.trim() || "Ctrl+Shift+Space",
      language_codes: langInput.value
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
      custom_vocabulary: vocabInput.value
        .split(/[\n,]/)
        .map((s) => s.trim())
        .filter(Boolean),
      auto_paste: autoPasteInput.checked,
      finalize_timeout_ms: 6000,
      paste_restore_delay_ms: 180,
    };

    const apiKey = apiKeyInput.value.trim() || null;
    invoke("save_settings", { newConfig, apiKey })
      .then((view) => {
        apiKeyInput.value = "";
        renderView(view);
        saveMsg.textContent = "Saved";
        setTimeout(() => {
          saveMsg.textContent = "";
        }, 2000);
      })
      .catch((err) => {
        saveMsg.textContent = String(err);
        saveMsg.classList.add("err");
      });
  });

  listen("aurakey://state", (event) => {
    const st = event.payload?.state;
    if (st === "done" || st === "error") {
      load();
    }
  });

  load();
})();
