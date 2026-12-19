(() => {
  const { invoke } = window.__TAURI__.core;
  const { listen } = window.__TAURI__.event;

  const recordBtn = document.getElementById("recordBtn");
  const recordLabel = document.getElementById("recordLabel");
  const cancelBtn = document.getElementById("cancelBtn");
  const settingsBtn = document.getElementById("settingsBtn");
  const copyBtn = document.getElementById("copyBtn");
  const dismissBtn = document.getElementById("dismissBtn");
  const transcriptText = document.getElementById("transcriptText");
  const statusText = document.getElementById("statusText");
  const timerEl = document.getElementById("timer");
  const bars = Array.from(document.querySelectorAll("#meter span"));

  let latestText = "";

  function formatTime(secs) {
    const m = Math.floor(secs / 60).toString().padStart(2, "0");
    const s = Math.floor(secs % 60).toString().padStart(2, "0");
    return `${m}:${s}`;
  }

  function updateBars(rms) {
    const weights = [0.55, 0.85, 1.0, 0.8, 0.5];
    bars.forEach((bar, idx) => {
      const h = Math.min(18, Math.max(4, Math.round(4 + rms * 46 * weights[idx])));
      bar.style.height = `${h}px`;
    });
  }

  function render(payload) {
    const state = payload.state || "idle";
    document.body.dataset.state = state;
    latestText = payload.text || payload.last_text || "";

    if (state === "recording" || state === "connecting") {
      recordLabel.textContent = "Stop";
    } else if (state === "finalizing") {
      recordLabel.textContent = "Wait";
    } else {
      recordLabel.textContent = "Record";
    }

    timerEl.textContent = formatTime(payload.elapsed_s || 0);
    updateBars(state === "recording" ? payload.rms || 0 : 0);

    const preview = payload.text || payload.message || "";
    transcriptText.textContent = preview || (state === "recording" ? "Speak now..." : "");
    statusText.textContent = payload.message || (state === "recording" ? "Listening" : "");
    copyBtn.style.display = latestText ? "inline-flex" : "none";
  }

  recordBtn.addEventListener("click", () => {
    invoke("toggle_recording").catch((err) => {
      render({ state: "error", message: String(err), text: latestText });
    });
  });

  cancelBtn.addEventListener("click", () => {
    invoke("cancel_recording").catch(() => {});
  });

  settingsBtn.addEventListener("click", () => {
    invoke("open_settings").catch(() => {});
  });

  copyBtn.addEventListener("click", () => {
    if (!latestText) return;
    invoke("copy_text", { text: latestText })
      .then(() => {
        copyBtn.textContent = "Copied";
        setTimeout(() => {
          copyBtn.textContent = "Copy";
        }, 1200);
      })
      .catch(() => {});
  });

  dismissBtn.addEventListener("click", () => {
    invoke("dismiss_pill").catch(() => {});
  });

  listen("aurakey://state", (event) => {
    render(event.payload);
  });
})();
