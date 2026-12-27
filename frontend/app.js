const TOKEN_KEY = "jarvis_jwt_token";

function getToken() {
  return sessionStorage.getItem(TOKEN_KEY) || localStorage.getItem(TOKEN_KEY) || "";
}

function setAuthUI(authenticated) {
  const banner = document.getElementById("auth-banner");
  const connectBtn = document.getElementById("connect-btn");
  const disconnectBtn = document.getElementById("disconnect-btn");
  const tokenInput = document.getElementById("api-token");

  if (authenticated) {
    banner.classList.add("hidden");
    connectBtn.classList.add("hidden");
    tokenInput.classList.add("hidden");
    disconnectBtn.classList.remove("hidden");
  } else {
    banner.classList.remove("hidden");
    connectBtn.classList.remove("hidden");
    tokenInput.classList.remove("hidden");
    disconnectBtn.classList.add("hidden");
  }
}

async function saveToken() {
  const input = document.getElementById("api-token");
  const rawToken = input.value.trim();
  if (!rawToken) {
    showToast("Please enter your JARVIS_API_TOKEN from .env");
    input.focus();
    return;
  }

  try {
    const res = await fetch("/api/auth/token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_token: rawToken }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: "Authentication failed" }));
      throw new Error(err.detail || "Invalid API token");
    }
    const data = await res.json();
    sessionStorage.setItem(TOKEN_KEY, data.access_token);
    input.value = "";
    setAuthUI(true);
    showToast("Authenticated! Dashboard connected.");
    refreshAll();
  } catch (e) {
    setAuthUI(false);
    showToast(e.message);
  }
}

function logout() {
  sessionStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(TOKEN_KEY);
  setAuthUI(false);
  showToast("Disconnected.");
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 3200);
}

async function api(path, options = {}) {
  const token = getToken();
  if (!token) {
    setAuthUI(false);
    throw new Error("Please connect with your JARVIS_API_TOKEN first.");
  }

  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {}),
    Authorization: `Bearer ${token}`,
  };

  const res = await fetch(path, { ...options, headers });
  if (res.status === 401) {
    sessionStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(TOKEN_KEY);
    setAuthUI(false);
    throw new Error("Session expired or invalid token. Please reconnect.");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || "API request failed");
  }
  if (res.status === 204) return null;
  return res.json();
}

function switchTab(name, btn) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
  btn.classList.add("active");
  document.getElementById(`tab-${name}`).classList.add("active");
}

function fillNL(text) {
  document.getElementById("nl-input").value = text;
}

function formatIST(iso) {
  if (!iso) return "No due time";
  try {
    const normalized = /[Zz]|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`;
    return new Date(normalized).toLocaleString("en-IN", { timeZone: "Asia/Kolkata" }) + " IST";
  } catch {
    return iso;
  }
}

async function loadStatus() {
  try {
    const s = await api("/api/status");
    document.getElementById("health-dot").classList.add("ok");
    document.getElementById("stat-llm").textContent = `${s.llm_model} (${s.llm_configured ? "Live" : "Fallback"})`;
    document.getElementById("stat-telephony").textContent = `${s.telephony_provider.toUpperCase()} (${s.agentring_ready ? "Ready" : "Setup Needed"})`;
    document.getElementById("stat-voice").textContent = `${s.stt.provider} / ${s.tts.provider}`;
    document.getElementById("stat-consent").textContent = s.call_consent_enabled ? "Enabled" : "Disabled";
    document.getElementById("stat-tasks").textContent = s.counts.pending_tasks;
  } catch {
    document.getElementById("health-dot").classList.remove("ok");
  }
}

async function loadTasks() {
  try {
    const tasks = await api("/api/tasks");
    const container = document.getElementById("tasks-list");
    const select = document.getElementById("sim-task-id");
    select.innerHTML = '<option value="">No active task</option>';

    if (!tasks.length) {
      container.innerHTML = '<p class="muted">No tasks yet. Add one in Tamil, English, or Tanglish above.</p>';
      return;
    }

    container.innerHTML = tasks.map((t) => {
      const rem = t.reminders && t.reminders[0];
      const remBtn = rem && rem.status === "scheduled"
        ? `<button class="btn btn-secondary btn-sm" onclick="triggerCall(${rem.id})">Call Now</button>`
        : "";
      if (t.status !== "completed" && t.status !== "cancelled") {
        select.innerHTML += `<option value="${t.id}">${t.title}</option>`;
      }
      return `
        <div class="item">
          <div>
            <strong>${escapeHtml(t.title)}</strong>
            <span class="badge">${t.status}</span>
            <span class="badge">${t.language}</span>
            <div class="item-meta">Due: ${formatIST(t.due_at)} ${rem ? `• Reminder #${rem.id} (${rem.status})` : ""}</div>
          </div>
          <div class="item-actions">
            ${remBtn}
            <button class="btn btn-secondary btn-sm" onclick="postponeTask(${t.id}, 30)">+30m</button>
            <button class="btn btn-success btn-sm" onclick="completeTask(${t.id})">Complete</button>
            <button class="btn btn-danger btn-sm" onclick="deleteTask(${t.id})">Delete</button>
          </div>
        </div>
      `;
    }).join("");
  } catch (e) {
    showToast(e.message);
  }
}

async function createNLTask() {
  const input = document.getElementById("nl-input");
  const dateInput = document.getElementById("nl-date");
  const timeInput = document.getElementById("nl-time");
  const text = input.value.trim();
  if (!text) return;
  const dueDate = dateInput && dateInput.value ? dateInput.value.trim() : null;
  const dueTime = timeInput && timeInput.value ? timeInput.value.trim() : null;
  try {
    const res = await api("/api/tasks/nl", {
      method: "POST",
      body: JSON.stringify({ text, due_date: dueDate, due_time: dueTime }),
    });
    input.value = "";
    if (dateInput) dateInput.value = "";
    if (timeInput) timeInput.value = "";
    showToast(res.requires_confirmation ? "Task created + Confirmation requested!" : "Task scheduled!");
    refreshAll();
  } catch (e) {
    showToast(e.message);
  }
}

async function postponeTask(id, minutes) {
  await api(`/api/tasks/${id}/postpone`, { method: "POST", body: JSON.stringify({ minutes }) });
  showToast(`Postponed by ${minutes} min`);
  refreshAll();
}

async function completeTask(id) {
  await api(`/api/tasks/${id}/complete`, { method: "POST" });
  showToast("Task completed");
  refreshAll();
}

async function deleteTask(id) {
  await api(`/api/tasks/${id}`, { method: "DELETE" });
  showToast("Task deleted");
  refreshAll();
}

async function runTestCall() {
  const box = document.getElementById("test-call-result");
  box.classList.remove("hidden");
  box.innerHTML = `<span class="muted">Running AgentRing readiness checks and initiating test call...</span>`;
  try {
    const res = await api("/api/calls/test", { method: "POST" });
    if (res.success) {
      box.innerHTML = `<strong>Call Initiated via AgentRing</strong> (exit ${res.exit_code})<br/><span class="muted">${escapeHtml(res.stdout || "Ringing paired Android phone...")}</span>`;
      showToast("AgentRing test call initiated!");
    } else {
      box.innerHTML = `<strong style="color:#fca5a5;">Test Call Failed (${escapeHtml(res.status)})</strong><br/><span class="muted">${escapeHtml(res.error || "Unknown error")}</span>`;
      showToast(res.error || `Call ${res.status}`);
    }
    loadCalls();
  } catch (e) {
    box.innerHTML = `<strong style="color:#fca5a5;">Test Call Error</strong><br/><span class="muted">${escapeHtml(e.message)}</span>`;
    showToast(e.message);
  }
}

async function triggerCall(reminderId) {
  try {
    const res = await api(`/api/calls/trigger/${reminderId}`, { method: "POST" });
    showToast(res.error || res.reason || `Call result: ${res.status}`);
    refreshAll();
  } catch (e) {
    showToast(e.message);
  }
}

async function simulateTurn() {
  const utterance = document.getElementById("sim-utterance").value.trim();
  const taskIdVal = document.getElementById("sim-task-id").value;
  if (!utterance) return;
  try {
    const res = await api("/api/calls/simulate-turn", {
      method: "POST",
      body: JSON.stringify({ utterance, task_id: taskIdVal ? Number(taskIdVal) : null }),
    });
    const box = document.getElementById("sim-output");
    box.classList.remove("hidden");
    box.innerHTML = `
      <strong>JARVIS (${res.language}):</strong> ${escapeHtml(res.reply_text)}<br/>
      <span class="muted">Intent: ${res.intent} • Action: ${res.action_taken || "none"}</span>
    `;
    refreshAll();
  } catch (e) {
    showToast(e.message);
  }
}

async function loadCalls() {
  try {
    const calls = await api("/api/calls");
    const container = document.getElementById("calls-list");
    if (!calls.length) {
      container.innerHTML = '<p class="muted">No call logs yet.</p>';
      return;
    }
    container.innerHTML = calls.map((c) => `
      <div class="item">
        <div>
          <strong>${c.provider.toUpperCase()} → ${escapeHtml(c.to_number)}</strong>
          <span class="badge">${c.status}</span>
          <div class="item-meta">${formatIST(c.created_at)} • ${c.duration_seconds}s • ${c.language_used}</div>
          ${c.transcript_summary ? `<div class="item-meta">${escapeHtml(c.transcript_summary)}</div>` : ""}
          ${c.error_message ? `<div class="item-meta" style="color:#fca5a5;">${escapeHtml(c.error_message)}</div>` : ""}
        </div>
      </div>
    `).join("");
  } catch (e) {
    showToast(e.message);
  }
}

async function loadConfirmations() {
  try {
    const items = await api("/api/confirmations");
    const container = document.getElementById("confirmations-list");
    if (!items.length) {
      container.innerHTML = '<p class="muted">No pending or past confirmation requests.</p>';
      return;
    }
    container.innerHTML = items.map((c) => `
      <div class="item">
        <div>
          <strong>${escapeHtml(c.title)}</strong>
          <span class="badge">${c.action_type}</span>
          <span class="badge">${c.status}</span>
          <div class="item-meta">Via: ${c.requested_via} • ${formatIST(c.created_at)}</div>
          ${c.execution_result ? `<div class="item-meta">${escapeHtml(c.execution_result)}</div>` : ""}
        </div>
        ${c.status === "pending" ? `
          <div class="item-actions">
            <button class="btn btn-success btn-sm" onclick="approveConf(${c.id})">Approve</button>
            <button class="btn btn-danger btn-sm" onclick="rejectConf(${c.id})">Reject</button>
          </div>
        ` : ""}
      </div>
    `).join("");
  } catch (e) {
    showToast(e.message);
  }
}

async function approveConf(id) {
  await api(`/api/confirmations/${id}/approve`, { method: "POST" });
  showToast("Confirmation approved & executed");
  refreshAll();
}

async function rejectConf(id) {
  await api(`/api/confirmations/${id}/reject`, { method: "POST" });
  showToast("Confirmation rejected");
  refreshAll();
}

async function loadSettings() {
  try {
    const s = await api("/api/settings");
    document.getElementById("set-name").value = s.user_name;
    document.getElementById("set-phone").value = s.phone_number;
    document.getElementById("set-lang").value = s.preferred_language;
    document.getElementById("set-tz").value = s.timezone;
    document.getElementById("set-qstart").value = s.quiet_hours_start;
    document.getElementById("set-qend").value = s.quiet_hours_end;
    document.getElementById("set-maxcalls").value = s.max_calls_per_day;
    document.getElementById("set-interval").value = s.min_call_interval_minutes;
    document.getElementById("set-stt").value = s.stt_provider;
    document.getElementById("set-tts").value = s.tts_provider;
    document.getElementById("set-consent").checked = s.call_consent_enabled;
    document.getElementById("set-quiet").checked = s.quiet_hours_enabled;
    document.getElementById("set-cal").checked = s.calendar_enabled;
    document.getElementById("set-email").checked = s.email_enabled;
  } catch {}
}

async function saveSettings(e) {
  e.preventDefault();
  const payload = {
    user_name: document.getElementById("set-name").value,
    phone_number: document.getElementById("set-phone").value,
    preferred_language: document.getElementById("set-lang").value,
    timezone: document.getElementById("set-tz").value,
    quiet_hours_start: document.getElementById("set-qstart").value,
    quiet_hours_end: document.getElementById("set-qend").value,
    max_calls_per_day: Number(document.getElementById("set-maxcalls").value),
    min_call_interval_minutes: Number(document.getElementById("set-interval").value),
    stt_provider: document.getElementById("set-stt").value,
    tts_provider: document.getElementById("set-tts").value,
    call_consent_enabled: document.getElementById("set-consent").checked,
    quiet_hours_enabled: document.getElementById("set-quiet").checked,
    calendar_enabled: document.getElementById("set-cal").checked,
    email_enabled: document.getElementById("set-email").checked,
  };
  await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
  showToast("Settings saved");
  refreshAll();
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function refreshAll() {
  loadStatus();
  loadTasks();
  loadCalls();
  loadConfirmations();
  loadSettings();
}

window.addEventListener("DOMContentLoaded", () => {
  const hasToken = Boolean(getToken());
  setAuthUI(hasToken);
  if (hasToken) {
    refreshAll();
  }
  setInterval(() => {
    if (getToken()) {
      loadStatus();
      loadTasks();
      loadCalls();
      loadConfirmations();
    }
  }, 5000);
});
