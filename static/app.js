const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (tg) {
  tg.ready();
  tg.expand();
}

const urlParams = new URLSearchParams(window.location.search);
let storedAdminId = urlParams.get("admin_id") || localStorage.getItem("beautyslot_admin_id") || "";
if (urlParams.get("admin_id")) {
  localStorage.setItem("beautyslot_admin_id", urlParams.get("admin_id"));
}

const state = {
  userId: null,
  isAdmin: false,
  profile: null,
  masters: [],
  procedures: [],
  adminData: {
    clients: [],
    masters: [],
    procedures: [],
    tickets: [],
    referrals: [],
  },
};

function getAuthHeaders() {
  const headers = { "Content-Type": "application/json" };
  if (tg && tg.initData) {
    headers["X-Telegram-Init-Data"] = tg.initData;
  }
  if (storedAdminId) {
    headers["X-Admin-Id"] = String(storedAdminId);
  }
  return headers;
}

function getTelegramUser() {
  if (tg && tg.initDataUnsafe && tg.initDataUnsafe.user) {
    return tg.initDataUnsafe.user;
  }
  return null;
}

function showAlert(elId, message, isError = false) {
  const el = document.getElementById(elId);
  if (!el) return;
  el.textContent = message;
  el.className = "alert " + (isError ? "error" : "success");
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function switchMainTab(tabName) {
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tabName);
  });
  ["booking", "support", "admin"].forEach((t) => {
    const sec = document.getElementById("tab-" + t);
    if (sec) sec.classList.toggle("hidden", t !== tabName);
  });
  if (tabName === "admin") {
    loadAdminDashboard();
  }
}

function switchAdminSubtab(subName) {
  document.querySelectorAll(".admin-subtabs button").forEach((btn) => {
    const active = btn.dataset.subtab === subName;
    btn.className = active ? "btn btn-primary btn-sm" : "btn btn-outline btn-sm";
  });
  ["clients", "procedures", "masters", "tickets"].forEach((s) => {
    const el = document.getElementById("subtab-" + s);
    if (el) el.classList.toggle("hidden", s !== subName);
  });
}

async function initApp() {
  const tgUser = getTelegramUser();
  if (tgUser) {
    state.userId = tgUser.id;
    const fullName = [tgUser.first_name, tgUser.last_name].filter(Boolean).join(" ");
    document.getElementById("clientName").value = fullName;
    document.getElementById("supName").value = fullName;
    if (tgUser.username) {
      document.getElementById("clientTg").value = "@" + tgUser.username;
      document.getElementById("supContact").value = "@" + tgUser.username;
    }
    document.getElementById("userBadge").textContent = fullName || "Пользователь Telegram";
  }

  try {
    const qs = state.userId ? `?user_id=${state.userId}` : "";
    const meRes = await fetch(`/api/me${qs}`, { headers: getAuthHeaders() });
    if (meRes.ok) {
      const me = await meRes.json();
      state.userId = me.user_id || state.userId;
      state.isAdmin = Boolean(me.is_admin);
      state.profile = me.profile;
      if (state.isAdmin) {
        document.getElementById("roleBadge").textContent = "Администратор";
      }
      if (state.profile) {
        document.getElementById("myPromoCode").textContent = state.profile.referral_code || "—";
        document.getElementById("refStatsText").textContent =
          `Приглашено: ${state.profile.referrals_count || 0} | Накопленная скидка: ${state.profile.discount_balance || 0}%`;
      } else {
        document.getElementById("myPromoCode").textContent = "Откройте через бот для получения кода";
      }
    }
  } catch (e) {
    console.error("ME fetch error", e);
  }

  try {
    const bootRes = await fetch("/api/public/bootstrap");
    if (bootRes.ok) {
      const boot = await bootRes.json();
      state.masters = boot.masters || [];
      state.procedures = boot.procedures || [];
      populatePublicMasters();
      filterPublicServices();
    }
  } catch (e) {
    console.error("Bootstrap error", e);
  }

  if (urlParams.get("tab") === "admin") {
    switchMainTab("admin");
  }
}

function populatePublicMasters() {
  const sel = document.getElementById("masterSelect");
  sel.innerHTML = '<option value="">-- Выберите мастера --</option>';
  state.masters.forEach((m) => {
    const opt = document.createElement("option");
    opt.value = m.id;
    opt.textContent = `${m.name} (${m.specialty || "Мастер"})`;
    sel.appendChild(opt);
  });
  sel.onchange = () => {
    const m = state.masters.find((x) => String(x.id) === String(sel.value));
    document.getElementById("masterDetails").textContent = m
      ? `Специализация: ${m.specialty || "—"} • График: ${m.work_schedule || "—"}`
      : "";
  };
}

function filterPublicServices() {
  const query = (document.getElementById("serviceSearchInput").value || "").trim().toLowerCase();
  const list = document.getElementById("publicServiceList");
  const selectedId = document.getElementById("selectedProcedureId").value;

  const filtered = state.procedures.filter((p) => {
    if (!query) return true;
    return (
      (p.title || "").toLowerCase().includes(query) ||
      (p.category || "").toLowerCase().includes(query) ||
      (p.description || "").toLowerCase().includes(query)
    );
  });

  if (filtered.length === 0) {
    list.innerHTML = '<div style="padding: 10px; font-size: 13px; color: var(--muted);">Услуги не найдены</div>';
    return;
  }

  list.innerHTML = filtered
    .map((p) => {
      const isSel = String(p.id) === String(selectedId);
      return `
        <div class="service-item ${isSel ? "selected" : ""}" onclick="selectPublicService(${p.id})">
          <div>
            <div style="font-weight: 600; font-size: 14px;">${escapeHtml(p.title)}</div>
            <div class="service-meta">${escapeHtml(p.category)} • ${p.duration_min} мин</div>
          </div>
          <div style="font-weight: 700; color: var(--primary);">${p.price} ₽</div>
        </div>
      `;
    })
    .join("");
}

function selectPublicService(procId) {
  document.getElementById("selectedProcedureId").value = procId;
  const proc = state.procedures.find((p) => p.id === procId);
  if (proc) {
    document.getElementById("serviceSearchInput").value = proc.title;
  }
  filterPublicServices();
}

async function checkPromoCode() {
  const code = document.getElementById("promoInput").value.trim();
  const feedback = document.getElementById("promoFeedback");
  if (!code) {
    feedback.textContent = "Введите промокод для проверки.";
    return;
  }
  try {
    const res = await fetch("/api/public/promo/validate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        promo_code: code,
        telegram_id: state.userId,
        phone: document.getElementById("clientPhone").value,
      }),
    });
    const data = await res.json();
    feedback.textContent = data.message || "";
    feedback.style.color = data.valid ? "var(--primary)" : "var(--danger)";
  } catch (e) {
    feedback.textContent = "Ошибка проверки промокода.";
  }
}

async function submitBookingForm(e) {
  e.preventDefault();
  const btn = document.getElementById("bookingSubmitBtn");
  const masterVal = document.getElementById("masterSelect").value;
  const procVal = document.getElementById("selectedProcedureId").value;

  if (!masterVal) {
    showAlert("bookingAlert", "Пожалуйста, выберите мастера.", true);
    return;
  }
  if (!procVal) {
    showAlert("bookingAlert", "Пожалуйста, выберите услугу из списка.", true);
    return;
  }

  btn.disabled = true;
  btn.textContent = "Отправка...";

  const payload = {
    telegram_id: state.userId,
    full_name: document.getElementById("clientName").value.trim(),
    phone: document.getElementById("clientPhone").value.trim(),
    telegram_username: document.getElementById("clientTg").value.trim(),
    master_id: Number(masterVal),
    procedure_id: Number(procVal),
    appointment_date: document.getElementById("appDate").value,
    appointment_time: document.getElementById("appTime").value,
    promo_code_used: document.getElementById("promoInput").value.trim(),
    notes: document.getElementById("clientNotes").value.trim(),
    status: "new",
  };

  try {
    const res = await fetch("/api/public/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Ошибка отправки заявки");
    }
    showAlert("bookingAlert", data.message || "Заявка успешно отправлена!", false);
    document.getElementById("clientNotes").value = "";
  } catch (err) {
    showAlert("bookingAlert", err.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = "Отправить заявку";
  }
}

async function submitSupportForm(e) {
  e.preventDefault();
  const payload = {
    telegram_id: state.userId,
    sender_name: document.getElementById("supName").value.trim(),
    contact: document.getElementById("supContact").value.trim(),
    message: document.getElementById("supMessage").value.trim(),
  };

  try {
    const res = await fetch("/api/public/support", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.detail || "Ошибка отправки обращения");
    }
    showAlert("supportAlert", data.message || "Обращение отправлено!", false);
    document.getElementById("supMessage").value = "";
  } catch (err) {
    showAlert("supportAlert", err.message, true);
  }
}

function applyManualAdminId() {
  const val = document.getElementById("manualAdminIdInput").value.trim();
  if (!val) return;
  storedAdminId = val;
  localStorage.setItem("beautyslot_admin_id", val);
  loadAdminDashboard();
}

async function loadAdminDashboard() {
  try {
    const res = await fetch("/api/admin/dashboard", { headers: getAuthHeaders() });
    if (res.status === 403) {
      document.getElementById("adminAccessDenied").classList.remove("hidden");
      document.getElementById("adminWorkspace").classList.add("hidden");
      return;
    }
    if (!res.ok) {
      throw new Error("Ошибка загрузки админ-панели");
    }

    const data = await res.json();
    state.adminData = data;
    state.masters = data.masters || [];
    state.procedures = data.procedures || [];

    document.getElementById("adminAccessDenied").classList.add("hidden");
    document.getElementById("adminWorkspace").classList.remove("hidden");

    document.getElementById("cntClients").textContent = (data.clients || []).length;
    document.getElementById("cntProcedures").textContent = (data.procedures || []).length;
    document.getElementById("cntMasters").textContent = (data.masters || []).length;
    document.getElementById("cntTickets").textContent = (data.tickets || []).length;

    renderAdminClients();
    renderAdminProcedures();
    renderAdminMasters();
    renderAdminTickets();
  } catch (err) {
    showAlert("adminAuthAlert", err.message, true);
  }
}

function renderAdminClients() {
  const q = (document.getElementById("adminClientSearch").value || "").trim().toLowerCase();
  const container = document.getElementById("adminClientsList");
  const list = (state.adminData.clients || []).filter((c) => {
    if (!q) return true;
    return (
      (c.full_name || "").toLowerCase().includes(q) ||
      (c.phone || "").toLowerCase().includes(q) ||
      (c.master_name || "").toLowerCase().includes(q) ||
      (c.procedure_title || "").toLowerCase().includes(q)
    );
  });

  if (!list.length) {
    container.innerHTML = '<div class="card"><p style="font-size:13px;color:var(--muted);">Клиенты не найдены.</p></div>';
    return;
  }

  container.innerHTML = list
    .map((c) => {
      const links = c.messenger_links || {};
      return `
        <div class="entity-card">
          <div class="entity-header">
            <div>
              <div class="entity-title">${escapeHtml(c.full_name)}</div>
              <div class="service-meta">Телефон: <strong>${escapeHtml(c.phone)}</strong> ${c.telegram_username ? "(@"+escapeHtml(c.telegram_username)+")" : ""}</div>
            </div>
            <span class="badge">${escapeHtml(c.status || "new")}</span>
          </div>
          <div style="font-size: 13px; margin-top: 4px;">
            <div>Мастер: <strong>${escapeHtml(c.master_name || "Не назначен")}</strong></div>
            <div>Услуга: <strong>${escapeHtml(c.procedure_title || "Не выбрана")}</strong> ${c.procedure_price ? `(${c.procedure_price} ₽)` : ""}</div>
            <div>Дата/время: ${escapeHtml(c.appointment_date || "—")} ${escapeHtml(c.appointment_time || "")}</div>
            ${c.promo_code_used ? `<div>Промокод: <strong>${escapeHtml(c.promo_code_used)}</strong> (скидка ${c.discount_percent || 0}%)</div>` : ""}
            ${c.notes ? `<div class="service-meta">Комментарий: ${escapeHtml(c.notes)}</div>` : ""}
          </div>

          <div class="messenger-bar">
            ${links.max ? `<a class="msg-link msg-max" href="${links.max}" target="_blank">Написать в Max</a>` : ""}
            ${links.telegram ? `<a class="msg-link msg-tg" href="${links.telegram}" target="_blank">Telegram</a>` : ""}
            ${links.whatsapp ? `<a class="msg-link msg-wa" href="${links.whatsapp}" target="_blank">WhatsApp</a>` : ""}
            ${links.sms ? `<a class="msg-link msg-sms" href="${links.sms}">SMS</a>` : ""}
          </div>

          <div class="actions-bar">
            <button class="btn btn-outline btn-sm" onclick="openClientModal(${c.id})">Редактировать</button>
            <button class="btn btn-danger btn-sm" onclick="deleteClient(${c.id})">Удалить</button>
          </div>
        </div>
      `;
    })
    .join("");
}

function renderAdminProcedures() {
  const q = (document.getElementById("adminProcSearch").value || "").trim().toLowerCase();
  const container = document.getElementById("adminProceduresList");
  const list = (state.adminData.procedures || []).filter((p) => {
    if (!q) return true;
    return (p.title || "").toLowerCase().includes(q) || (p.category || "").toLowerCase().includes(q);
  });

  if (!list.length) {
    container.innerHTML = '<div class="card"><p style="font-size:13px;color:var(--muted);">Процедуры не найдены.</p></div>';
    return;
  }

  container.innerHTML = list
    .map(
      (p) => `
      <div class="entity-card">
        <div class="entity-header">
          <div>
            <div class="entity-title">${escapeHtml(p.title)}</div>
            <div class="service-meta">${escapeHtml(p.category)} • ${p.duration_min} мин</div>
          </div>
          <span class="badge">${p.price} ₽</span>
        </div>
        ${p.description ? `<div style="font-size:13px;color:var(--muted);">${escapeHtml(p.description)}</div>` : ""}
        <div class="actions-bar">
          <button class="btn btn-outline btn-sm" onclick="openProcedureModal(${p.id})">Редактировать</button>
          <button class="btn btn-danger btn-sm" onclick="deleteProcedure(${p.id})">Удалить</button>
        </div>
      </div>
    `
    )
    .join("");
}

function renderAdminMasters() {
  const container = document.getElementById("adminMastersList");
  const list = state.adminData.masters || [];
  if (!list.length) {
    container.innerHTML = '<div class="card"><p style="font-size:13px;color:var(--muted);">Список мастеров пуст.</p></div>';
    return;
  }

  container.innerHTML = list
    .map(
      (m) => `
      <div class="entity-card">
        <div class="entity-header">
          <div>
            <div class="entity-title">${escapeHtml(m.name)}</div>
            <div class="service-meta">${escapeHtml(m.specialty || "Мастер")}</div>
          </div>
          <span class="badge">${m.is_active ? "Активен" : "Скрыт"}</span>
        </div>
        <div style="font-size:13px;">График: ${escapeHtml(m.work_schedule || "—")} • Тел: ${escapeHtml(m.phone || "—")}</div>
        <div class="actions-bar">
          <button class="btn btn-outline btn-sm" onclick="openMasterModal(${m.id})">Редактировать</button>
          <button class="btn btn-danger btn-sm" onclick="deleteMaster(${m.id})">Удалить</button>
        </div>
      </div>
    `
    )
    .join("");
}

function renderAdminTickets() {
  const container = document.getElementById("adminTicketsList");
  const list = state.adminData.tickets || [];
  if (!list.length) {
    container.innerHTML = '<div class="card"><p style="font-size:13px;color:var(--muted);">Обращений в поддержку пока нет.</p></div>';
    return;
  }
  container.innerHTML = list
    .map(
      (t) => `
      <div class="entity-card">
        <div class="entity-header">
          <div class="entity-title">#${t.id} — ${escapeHtml(t.sender_name)}</div>
          <span class="badge">${escapeHtml(t.created_at || "")}</span>
        </div>
        <div class="service-meta">Контакт: ${escapeHtml(t.contact || t.telegram_id || "—")}</div>
        <div style="font-size:13px; margin-top:6px;">${escapeHtml(t.message)}</div>
      </div>
    `
    )
    .join("");
}

function closeModal() {
  document.getElementById("editModal").classList.add("hidden");
}

function closeModalOnBackdrop(e) {
  if (e.target.id === "editModal") closeModal();
}

function openClientModal(clientId = null) {
  const c = clientId ? state.adminData.clients.find((x) => x.id === clientId) : null;
  const masterOpts = ['<option value="">-- Не выбран --</option>']
    .concat(
      (state.adminData.masters || []).map(
        (m) => `<option value="${m.id}" ${c && c.master_id === m.id ? "selected" : ""}>${escapeHtml(m.name)}</option>`
      )
    )
    .join("");

  const procOpts = ['<option value="">-- Не выбрана --</option>']
    .concat(
      (state.adminData.procedures || []).map(
        (p) =>
          `<option value="${p.id}" ${c && c.procedure_id === p.id ? "selected" : ""}>${escapeHtml(p.title)} (${p.price} ₽)</option>`
      )
    )
    .join("");

  document.getElementById("modalContent").innerHTML = `
    <h2 style="margin-bottom:12px;">${c ? "Редактировать клиента" : "Новый клиент"}</h2>
    <form onsubmit="saveClientModal(event, ${c ? c.id : "null"})">
      <div class="form-group">
        <label>ФИО клиента *</label>
        <input type="text" id="mClientName" required value="${c ? escapeHtml(c.full_name) : ""}" />
      </div>
      <div class="row-2">
        <div class="form-group">
          <label>Телефон *</label>
          <input type="tel" id="mClientPhone" required value="${c ? escapeHtml(c.phone) : ""}" />
        </div>
        <div class="form-group">
          <label>Telegram @username</label>
          <input type="text" id="mClientTg" value="${c ? escapeHtml(c.telegram_username) : ""}" />
        </div>
      </div>
      <div class="row-2">
        <div class="form-group">
          <label>Мастер</label>
          <select id="mClientMaster">${masterOpts}</select>
        </div>
        <div class="form-group">
          <label>Статус</label>
          <select id="mClientStatus">
            <option value="new" ${c && c.status === "new" ? "selected" : ""}>Новая заявка</option>
            <option value="confirmed" ${c && c.status === "confirmed" ? "selected" : ""}>Подтверждена</option>
            <option value="completed" ${c && c.status === "completed" ? "selected" : ""}>Выполнена</option>
            <option value="cancelled" ${c && c.status === "cancelled" ? "selected" : ""}>Отменена</option>
          </select>
        </div>
      </div>
      <div class="form-group">
        <label>Поиск и выбор процедуры</label>
        <input type="text" id="mProcFilter" placeholder="Фильтр услуг..." oninput="filterModalProcedures()" style="margin-bottom:6px;" />
        <select id="mClientProc">${procOpts}</select>
      </div>
      <div class="row-2">
        <div class="form-group">
          <label>Дата</label>
          <input type="date" id="mClientDate" value="${c ? escapeHtml(c.appointment_date) : ""}" />
        </div>
        <div class="form-group">
          <label>Время</label>
          <input type="time" id="mClientTime" value="${c ? escapeHtml(c.appointment_time) : ""}" />
        </div>
      </div>
      <div class="row-2">
        <div class="form-group">
          <label>Промокод</label>
          <input type="text" id="mClientPromo" value="${c ? escapeHtml(c.promo_code_used) : ""}" />
        </div>
        <div class="form-group">
          <label>Скидка (%)</label>
          <input type="number" id="mClientDiscount" value="${c ? c.discount_percent || 0 : 0}" />
        </div>
      </div>
      <div class="form-group">
        <label>Заметки</label>
        <textarea id="mClientNotes" rows="2">${c ? escapeHtml(c.notes) : ""}</textarea>
      </div>
      <div style="display:flex; gap:8px;">
        <button type="submit" class="btn btn-primary">Сохранить</button>
        <button type="button" class="btn btn-outline" onclick="closeModal()">Отмена</button>
      </div>
    </form>
  `;
  document.getElementById("editModal").classList.remove("hidden");
}

function filterModalProcedures() {
  const q = (document.getElementById("mProcFilter").value || "").toLowerCase();
  const sel = document.getElementById("mClientProc");
  const curVal = sel.value;
  const filtered = (state.adminData.procedures || []).filter(
    (p) => !q || (p.title || "").toLowerCase().includes(q) || (p.category || "").toLowerCase().includes(q)
  );
  sel.innerHTML = ['<option value="">-- Не выбрана --</option>']
    .concat(
      filtered.map(
        (p) => `<option value="${p.id}" ${String(p.id) === String(curVal) ? "selected" : ""}>${escapeHtml(p.title)} (${p.price} ₽)</option>`
      )
    )
    .join("");
}

async function saveClientModal(e, clientId) {
  e.preventDefault();
  const payload = {
    full_name: document.getElementById("mClientName").value.trim(),
    phone: document.getElementById("mClientPhone").value.trim(),
    telegram_username: document.getElementById("mClientTg").value.trim(),
    master_id: document.getElementById("mClientMaster").value ? Number(document.getElementById("mClientMaster").value) : null,
    procedure_id: document.getElementById("mClientProc").value ? Number(document.getElementById("mClientProc").value) : null,
    appointment_date: document.getElementById("mClientDate").value,
    appointment_time: document.getElementById("mClientTime").value,
    promo_code_used: document.getElementById("mClientPromo").value.trim(),
    discount_percent: Number(document.getElementById("mClientDiscount").value || 0),
    notes: document.getElementById("mClientNotes").value.trim(),
    status: document.getElementById("mClientStatus").value,
  };

  const url = clientId ? `/api/admin/clients/${clientId}` : "/api/admin/clients";
  const method = clientId ? "PUT" : "POST";
  const res = await fetch(url, {
    method,
    headers: getAuthHeaders(),
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    closeModal();
    showAlert("adminGlobalAlert", "Данные клиента сохранены.", false);
    loadAdminDashboard();
  }
}

async function deleteClient(clientId) {
  if (!confirm("Удалить карточку клиента?")) return;
  const res = await fetch(`/api/admin/clients/${clientId}`, {
    method: "DELETE",
    headers: getAuthHeaders(),
  });
  if (res.ok) {
    showAlert("adminGlobalAlert", "Клиент удалён.", false);
    loadAdminDashboard();
  }
}

function openProcedureModal(procId = null) {
  const p = procId ? state.adminData.procedures.find((x) => x.id === procId) : null;
  document.getElementById("modalContent").innerHTML = `
    <h2 style="margin-bottom:12px;">${p ? "Редактировать процедуру" : "Новая процедура"}</h2>
    <form onsubmit="saveProcedureModal(event, ${p ? p.id : "null"})">
      <div class="form-group">
        <label>Название услуги *</label>
        <input type="text" id="mProcTitle" required value="${p ? escapeHtml(p.title) : ""}" />
      </div>
      <div class="form-group">
        <label>Категория</label>
        <input type="text" id="mProcCat" value="${p ? escapeHtml(p.category) : "Основные услуги"}" />
      </div>
      <div class="row-2">
        <div class="form-group">
          <label>Цена (₽)</label>
          <input type="number" step="0.01" id="mProcPrice" value="${p ? p.price : 0}" />
        </div>
        <div class="form-group">
          <label>Длительность (мин)</label>
          <input type="number" id="mProcDur" value="${p ? p.duration_min : 60}" />
        </div>
      </div>
      <div class="form-group">
        <label>Описание</label>
        <textarea id="mProcDesc" rows="2">${p ? escapeHtml(p.description) : ""}</textarea>
      </div>
      <div style="display:flex; gap:8px;">
        <button type="submit" class="btn btn-primary">Сохранить</button>
        <button type="button" class="btn btn-outline" onclick="closeModal()">Отмена</button>
      </div>
    </form>
  `;
  document.getElementById("editModal").classList.remove("hidden");
}

async function saveProcedureModal(e, procId) {
  e.preventDefault();
  const payload = {
    title: document.getElementById("mProcTitle").value.trim(),
    category: document.getElementById("mProcCat").value.trim(),
    price: Number(document.getElementById("mProcPrice").value || 0),
    duration_min: Number(document.getElementById("mProcDur").value || 60),
    description: document.getElementById("mProcDesc").value.trim(),
    is_active: 1,
  };
  const url = procId ? `/api/admin/procedures/${procId}` : "/api/admin/procedures";
  const method = procId ? "PUT" : "POST";
  const res = await fetch(url, {
    method,
    headers: getAuthHeaders(),
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    closeModal();
    showAlert("adminGlobalAlert", "Процедура сохранена.", false);
    loadAdminDashboard();
  }
}

async function deleteProcedure(procId) {
  if (!confirm("Удалить процедуру?")) return;
  const res = await fetch(`/api/admin/procedures/${procId}`, {
    method: "DELETE",
    headers: getAuthHeaders(),
  });
  if (res.ok) {
    showAlert("adminGlobalAlert", "Процедура удалена.", false);
    loadAdminDashboard();
  }
}

function openMasterModal(masterId = null) {
  const m = masterId ? state.adminData.masters.find((x) => x.id === masterId) : null;
  document.getElementById("modalContent").innerHTML = `
    <h2 style="margin-bottom:12px;">${m ? "Редактировать мастера" : "Новый мастер"}</h2>
    <form onsubmit="saveMasterModal(event, ${m ? m.id : "null"})">
      <div class="form-group">
        <label>Имя мастера *</label>
        <input type="text" id="mMasterName" required value="${m ? escapeHtml(m.name) : ""}" />
      </div>
      <div class="form-group">
        <label>Специализация</label>
        <input type="text" id="mMasterSpec" value="${m ? escapeHtml(m.specialty) : ""}" />
      </div>
      <div class="row-2">
        <div class="form-group">
          <label>Телефон</label>
          <input type="tel" id="mMasterPhone" value="${m ? escapeHtml(m.phone) : ""}" />
        </div>
        <div class="form-group">
          <label>График работы</label>
          <input type="text" id="mMasterSched" value="${m ? escapeHtml(m.work_schedule) : "Пн-Сб 10:00–20:00"}" />
        </div>
      </div>
      <div style="display:flex; gap:8px;">
        <button type="submit" class="btn btn-primary">Сохранить</button>
        <button type="button" class="btn btn-outline" onclick="closeModal()">Отмена</button>
      </div>
    </form>
  `;
  document.getElementById("editModal").classList.remove("hidden");
}

async function saveMasterModal(e, masterId) {
  e.preventDefault();
  const payload = {
    name: document.getElementById("mMasterName").value.trim(),
    specialty: document.getElementById("mMasterSpec").value.trim(),
    phone: document.getElementById("mMasterPhone").value.trim(),
    work_schedule: document.getElementById("mMasterSched").value.trim(),
    is_active: 1,
  };
  const url = masterId ? `/api/admin/masters/${masterId}` : "/api/admin/masters";
  const method = masterId ? "PUT" : "POST";
  const res = await fetch(url, {
    method,
    headers: getAuthHeaders(),
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    closeModal();
    showAlert("adminGlobalAlert", "Данные мастера сохранены.", false);
    loadAdminDashboard();
  }
}

async function deleteMaster(masterId) {
  if (!confirm("Удалить мастера?")) return;
  const res = await fetch(`/api/admin/masters/${masterId}`, {
    method: "DELETE",
    headers: getAuthHeaders(),
  });
  if (res.ok) {
    showAlert("adminGlobalAlert", "Мастер удалён.", false);
    loadAdminDashboard();
  }
}

async function triggerManualBackup() {
  try {
    const res = await fetch("/api/admin/backup", {
      method: "POST",
      headers: getAuthHeaders(),
    });
    const data = await res.json();
    if (res.ok) {
      showAlert("adminGlobalAlert", data.message || "Бэкап отправлен в бот главному админу.", false);
    } else {
      showAlert("adminGlobalAlert", data.detail || "Ошибка создания бэкапа.", true);
    }
  } catch (e) {
    showAlert("adminGlobalAlert", "Ошибка сети при создании бэкапа.", true);
  }
}

document.addEventListener("DOMContentLoaded", initApp);
