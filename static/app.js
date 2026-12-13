const tg = window.Telegram?.WebApp;
tg?.ready();
tg?.expand();

const initData = tg?.initData || '';
const $ = (id) => document.getElementById(id);

let me = null;
let clients = [];
let services = [];
let editingClientId = null;
let editingServiceId = null;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    ...opts,
    headers: {
      'Content-Type': 'application/json',
      'X-Telegram-Init-Data': initData,
      ...(opts.headers || {}),
    },
  });
  let data = {};
  try {
    data = await res.json();
  } catch {}
  if (!res.ok) {
    throw new Error(data.detail || `Ошибка ${res.status}`);
  }
  return data;
}

function notice(text) {
  $('notice').textContent = text;
  $('notice').classList.remove('hidden');
  clearTimeout(notice._timer);
  notice._timer = setTimeout(() => $('notice').classList.add('hidden'), 4500);
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[c]));
}

function renderMessengerButtons(links) {
  if (!links || !links.phone_e164) return '';
  const btns = [];
  if (links.max) btns.push(`<a href="${esc(links.max)}" target="_blank" rel="noopener">Max</a>`);
  if (links.telegram) btns.push(`<a href="${esc(links.telegram)}" target="_blank" rel="noopener">Telegram</a>`);
  if (links.whatsapp) btns.push(`<a href="${esc(links.whatsapp)}" target="_blank" rel="noopener">WhatsApp</a>`);
  if (links.sms) btns.push(`<a href="${esc(links.sms)}">SMS</a>`);
  if (!btns.length) return '';
  return `<div class="links" style="display:flex;gap:8px;flex-wrap:wrap;margin-top:6px;">${btns.join('')}</div>`;
}

function nav(page) {
  document.querySelectorAll('.page').forEach((x) => x.classList.toggle('active', x.id === page));
  document.querySelectorAll('nav button').forEach((x) => x.classList.toggle('selected', x.dataset.page === page));
  if (page === 'clients') loadClients();
  if (page === 'services') loadServices();
  if (page === 'appointments') loadAppointments();
  if (page === 'account') loadAccountExtras();
  if (page === 'beta') initBeta();
}

document.querySelectorAll('[data-page]').forEach((b) => {
  b.addEventListener('click', () => nav(b.dataset.page));
});

async function loadMe() {
  me = await api('/api/me');
  const displayName = me.name || 'Мастер';
  $('profile').textContent = displayName.trim().slice(0, 1).toUpperCase();
  $('statClients').textContent = me.clients;
  $('statToday').textContent = me.today_appointments;
  $('statServices').textContent = me.services;

  if (me.specialty || me.work_schedule) {
    $('headerMasterSub').textContent = [me.specialty, me.work_schedule].filter(Boolean).join(' · ');
    $('masterSummaryLine').textContent = `${displayName} · ${[me.specialty, me.work_schedule].filter(Boolean).join(' · ')}`;
  }

  $('masterNameInput').value = me.name || '';
  $('masterSpecialtyInput').value = me.specialty || '';
  $('masterScheduleInput').value = me.work_schedule || '';
  $('masterPhoneInput').value = me.phone || '';

  $('accountInfo').innerHTML =
    `<b>${esc(displayName)}</b>` +
    (me.specialty ? `<p>Специализация: ${esc(me.specialty)}</p>` : '') +
    (me.work_schedule ? `<p>График: ${esc(me.work_schedule)}</p>` : '') +
    `<p>Подписка до: ${esc(me.subscription_until || 'не активна')}</p>` +
    `<p>Клиентов: ${me.clients} · Услуг: ${me.services}</p>`;

  const a = await api('/api/analytics');
  $('analytics').innerHTML =
    `Записи: <b>${a.appointments}</b><br>` +
    `Клиенты: <b>${a.clients}</b><br>` +
    `Активные услуги: <b>${a.active_services}</b><br>` +
    `Оценочная сумма по записям: <b>${Number(a.estimated_revenue).toLocaleString('ru-RU')} ₽</b><br>` +
    `<small>${esc(a.note)}</small>`;

  if (me.is_admin) {
    $('adminSection').classList.remove('hidden');
  } else {
    $('adminSection').classList.add('hidden');
  }
}

async function loadAccountExtras() {
  if (me?.is_admin) {
    await loadAdminOverview();
  }
}

async function loadAdminOverview() {
  if (!me?.is_admin) return;
  try {
    const ov = await api('/api/admin/overview');
    $('adminStatsBox').innerHTML =
      `Пользователей: <b>${ov.users}</b> · Клиентов: <b>${ov.clients}</b> · Услуг: <b>${ov.services}</b><br>` +
      `Записей: <b>${ov.appointments}</b> · Тикетов: <b>${ov.tickets}</b> · Бета-отчётов: <b>${ov.beta_feedback}</b>`;
  } catch (e) {
    $('adminStatsBox').textContent = e.message;
  }
}

$('saveMasterProfile').onclick = async () => {
  try {
    await api('/api/me/profile', {
      method: 'PUT',
      body: JSON.stringify({
        full_name: $('masterNameInput').value.trim(),
        specialty: $('masterSpecialtyInput').value.trim(),
        work_schedule: $('masterScheduleInput').value.trim(),
        phone: $('masterPhoneInput').value.trim(),
      }),
    });
    await loadMe();
    notice('Профиль мастера сохранён');
  } catch (e) {
    notice(e.message);
  }
};

$('refreshAdminBtn')?.addEventListener('click', loadAdminOverview);
$('triggerBackupBtn')?.addEventListener('click', async () => {
  try {
    const r = await api('/api/admin/backup', { method: 'POST' });
    notice(r.message || 'Бэкап отправлен');
  } catch (e) {
    notice(e.message);
  }
});

function renderClientsList() {
  const q = ($('clientSearch')?.value || '').trim().toLowerCase();
  const filtered = clients.filter((c) => {
    if (!q) return true;
    return (c.name || '').toLowerCase().includes(q) || (c.phone || '').toLowerCase().includes(q);
  });

  if (!filtered.length) {
    $('clientsList').innerHTML = '<div class="item">Клиентов не найдено.</div>';
    return;
  }

  $('clientsList').innerHTML = filtered
    .map(
      (c) => `
      <div class="item">
        <b>${esc(c.name)}</b>
        <small>${esc(c.phone || 'Телефон не указан')}</small>
        ${c.notes ? `<small>${esc(c.notes)}</small>` : ''}
        ${renderMessengerButtons(c.links)}
        <div style="display:flex;gap:8px;margin-top:8px;">
          <button data-edit-client="${c.id}">Редактировать</button>
          <button data-del-client="${c.id}">Удалить</button>
        </div>
      </div>`
    )
    .join('');

  document.querySelectorAll('[data-edit-client]').forEach((b) => {
    b.onclick = () => {
      const target = clients.find((x) => String(x.id) === String(b.dataset.editClient));
      if (!target) return;
      editingClientId = target.id;
      $('clientName').value = target.name || '';
      $('clientPhone').value = target.phone || '';
      $('clientNotes').value = target.notes || '';
      $('saveClient').textContent = 'Сохранить изменения';
      $('cancelClientEdit').classList.remove('hidden');
      $('clientForm').classList.remove('hidden');
    };
  });

  document.querySelectorAll('[data-del-client]').forEach((b) => {
    b.onclick = async () => {
      if (confirm('Удалить клиента?')) {
        try {
          await api('/api/clients/' + b.dataset.delClient, { method: 'DELETE' });
          await loadClients();
          await loadMe();
          notice('Клиент удалён');
        } catch (e) {
          notice(e.message);
        }
      }
    };
  });
}

function resetClientForm() {
  editingClientId = null;
  $('clientName').value = '';
  $('clientPhone').value = '';
  $('clientNotes').value = '';
  $('saveClient').textContent = 'Сохранить клиента';
  $('cancelClientEdit').classList.add('hidden');
}

async function loadClients() {
  clients = await api('/api/clients');
  renderClientsList();
}

$('clientSearch')?.addEventListener('input', renderClientsList);
$('cancelClientEdit')?.addEventListener('click', () => {
  resetClientForm();
  $('clientForm').classList.add('hidden');
});

$('addClient').onclick = () => {
  if (!$('clientForm').classList.contains('hidden')) {
    resetClientForm();
    $('clientForm').classList.add('hidden');
  } else {
    resetClientForm();
    $('clientForm').classList.remove('hidden');
  }
};

$('saveClient').onclick = async () => {
  try {
    const payload = {
      name: $('clientName').value.trim(),
      phone: $('clientPhone').value.trim(),
      notes: $('clientNotes').value.trim(),
    };
    if (editingClientId) {
      await api('/api/clients/' + editingClientId, { method: 'PUT', body: JSON.stringify(payload) });
      notice('Данные клиента обновлены');
    } else {
      await api('/api/clients', { method: 'POST', body: JSON.stringify(payload) });
      notice('Клиент добавлен');
    }
    resetClientForm();
    $('clientForm').classList.add('hidden');
    await loadClients();
    await loadMe();
  } catch (e) {
    notice(e.message);
  }
};

function renderServicesList() {
  const q = ($('serviceSearch')?.value || '').trim().toLowerCase();
  const filtered = services.filter((s) => {
    if (!q) return true;
    return (s.title || '').toLowerCase().includes(q) || (s.category || '').toLowerCase().includes(q);
  });

  if (!filtered.length) {
    $('servicesList').innerHTML = '<div class="item">Услуг не найдено.</div>';
    return;
  }

  $('servicesList').innerHTML = filtered
    .map(
      (s) => `
      <div class="item">
        <b>${esc(s.title)}</b>
        <small>${esc(s.category)} · ${s.price} ₽ · ${s.duration} мин.</small>
        <div style="display:flex;gap:8px;margin-top:8px;">
          <button data-edit-service="${s.id}">Редактировать</button>
          <button data-del-service="${s.id}">Удалить</button>
        </div>
      </div>`
    )
    .join('');

  document.querySelectorAll('[data-edit-service]').forEach((b) => {
    b.onclick = async () => {
      const target = services.find((x) => String(x.id) === String(b.dataset.editService));
      if (!target) return;
      const cats = await api('/api/categories');
      $('serviceCategory').innerHTML = cats.map((c) => `<option>${esc(c)}</option>`).join('');
      editingServiceId = target.id;
      $('serviceName').value = target.title || '';
      $('serviceCategory').value = target.category || 'Другое';
      $('servicePrice').value = target.price ?? 0;
      $('serviceDuration').value = target.duration ?? 60;
      $('saveService').textContent = 'Сохранить изменения';
      $('cancelServiceEdit').classList.remove('hidden');
      $('serviceForm').classList.remove('hidden');
    };
  });

  document.querySelectorAll('[data-del-service]').forEach((b) => {
    b.onclick = async () => {
      if (confirm('Удалить услугу?')) {
        try {
          await api('/api/services/' + b.dataset.delService, { method: 'DELETE' });
          await loadServices();
          await loadMe();
          notice('Услуга удалена');
        } catch (e) {
          notice(e.message);
        }
      }
    };
  });
}

function resetServiceForm() {
  editingServiceId = null;
  $('serviceName').value = '';
  $('servicePrice').value = '';
  $('serviceDuration').value = '60';
  $('saveService').textContent = 'Сохранить услугу';
  $('cancelServiceEdit').classList.add('hidden');
}

async function loadServices() {
  services = await api('/api/services');
  renderServicesList();
  const cats = await api('/api/categories');
  $('serviceCategory').innerHTML = cats.map((c) => `<option>${esc(c)}</option>`).join('');
}

$('serviceSearch')?.addEventListener('input', renderServicesList);
$('cancelServiceEdit')?.addEventListener('click', () => {
  resetServiceForm();
  $('serviceForm').classList.add('hidden');
});

$('addService').onclick = () => {
  if (!$('serviceForm').classList.contains('hidden')) {
    resetServiceForm();
    $('serviceForm').classList.add('hidden');
  } else {
    resetServiceForm();
    $('serviceForm').classList.remove('hidden');
  }
};

$('saveService').onclick = async () => {
  try {
    const payload = {
      title: $('serviceName').value.trim(),
      category: $('serviceCategory').value,
      price: Number($('servicePrice').value || 0),
      duration: Number($('serviceDuration').value || 60),
    };
    if (editingServiceId) {
      await api('/api/services/' + editingServiceId, { method: 'PUT', body: JSON.stringify(payload) });
      notice('Услуга обновлена');
    } else {
      await api('/api/services', { method: 'POST', body: JSON.stringify(payload) });
      notice('Услуга добавлена');
    }
    resetServiceForm();
    $('serviceForm').classList.add('hidden');
    await loadServices();
    await loadMe();
  } catch (e) {
    notice(e.message);
  }
};

function populateAppointmentServiceSelect() {
  const q = ($('appointmentServiceSearch')?.value || '').trim().toLowerCase();
  const filtered = services.filter((s) => {
    if (!q) return true;
    return (s.title || '').toLowerCase().includes(q) || (s.category || '').toLowerCase().includes(q);
  });
  $('appointmentService').innerHTML =
    '<option value="">Без услуги</option>' +
    filtered.map((s) => `<option value="${s.id}">${esc(s.title)} (${s.price} ₽ · ${s.duration} мин)</option>`).join('');
}

$('appointmentServiceSearch')?.addEventListener('input', populateAppointmentServiceSelect);

async function loadAppointments() {
  clients = await api('/api/clients');
  services = await api('/api/services');
  $('appointmentClient').innerHTML = clients.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join('');
  populateAppointmentServiceSelect();

  const rows = await api('/api/appointments');
  $('appointmentsList').innerHTML = rows.length
    ? rows
        .map(
          (a) => `
          <div class="item">
            <b>${esc(a.client_name)}</b>
            <small>${esc(a.service_title || 'Услуга не выбрана')} · ${new Date(a.starts_at).toLocaleString('ru-RU')} — ${new Date(a.ends_at).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}</small>
            <small>Статус: ${esc(a.status)}</small>
            ${renderMessengerButtons(a.links)}
            ${a.status === 'booked' ? `<button data-cancel="${a.id}" style="margin-top:6px;">Отменить запись</button>` : ''}
          </div>`
        )
        .join('')
    : '<div class="item">Записей пока нет.</div>';

  document.querySelectorAll('[data-cancel]').forEach((b) => {
    b.onclick = async () => {
      try {
        await api(`/api/appointments/${b.dataset.cancel}/cancel`, { method: 'PATCH' });
        await loadAppointments();
        await loadMe();
        notice('Запись отменена');
      } catch (e) {
        notice(e.message);
      }
    };
  });
}

$('addAppointment').onclick = () => {
  $('appointmentForm').classList.toggle('hidden');
  const d = new Date(Date.now() + 3600000);
  d.setMinutes(0, 0, 0);
  $('appointmentStart').value = new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const end = new Date(d.getTime() + 3600000);
  $('appointmentEnd').value = new Date(end - end.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
};

$('saveAppointment').onclick = async () => {
  try {
    await api('/api/appointments', {
      method: 'POST',
      body: JSON.stringify({
        client_id: Number($('appointmentClient').value),
        service_id: $('appointmentService').value ? Number($('appointmentService').value) : null,
        starts_at: new Date($('appointmentStart').value).toISOString(),
        ends_at: new Date($('appointmentEnd').value).toISOString(),
        notes: $('appointmentNotes').value,
      }),
    });
    $('appointmentForm').classList.add('hidden');
    $('appointmentNotes').value = '';
    await loadAppointments();
    await loadMe();
    notice('Запись создана');
  } catch (e) {
    notice(e.message);
  }
};

const betaGroups = [
  ['Регистрация и вход', ['Запуск бота и команда /start', 'Открытие Mini App через Telegram', 'Регистрация нового пользователя', 'Повторный вход в существующий аккаунт', 'Вход с другого устройства']],
  ['Профиль мастера', ['Изменение имени и фотографии', 'Добавление контактных данных', 'Настройка рабочего графика', 'Сохранение изменений профиля']],
  ['Категории и услуги', ['Просмотр готовых категорий', 'Добавление собственной категории', 'Редактирование категории', 'Добавление услуги', 'Изменение цены и длительности услуги', 'Удаление услуги']],
  ['Клиенты', ['Добавление клиента', 'Редактирование карточки клиента', 'Поиск клиента', 'Просмотр истории посещений', 'Удаление клиента']],
  ['Записи и календарь', ['Создание записи', 'Перенос записи', 'Отмена записи', 'Проверка пересечения записей', 'Отображение календаря', 'Отображение свободного времени']],
  ['Подписки и оплата', ['Отображение пробного периода', 'Отображение тарифов', 'Покупка подписки через Stars', 'Обработка успешной оплаты', 'Обработка отменённой оплаты', 'Продление и окончание подписки']],
  ['Уведомления и дополнительные функции', ['Уведомления о записях', 'Работа промокодов', 'Реферальная ссылка и начисление бонуса', 'Подарочная подписка', 'Обращение в поддержку']],
  ['ИИ и аналитика', ['Открытие аналитики', 'Отображение статистики', 'Анализ выручки и загрузки', 'Анализ популярных услуг', 'Корректность рекомендаций ИИ']],
  ['Безопасность и стабильность', ['Нет доступа к чужим клиентам и записям', 'Сохранность данных после перезапуска', 'Работа на iPhone', 'Работа на Android', 'Работа через браузер', 'Отсутствие критических ошибок']],
];

let betaInitialized = false;

function updateBetaProgress() {
  const all = betaGroups.flatMap((g) => g[1]);
  const vals = all.map((_, i) => document.querySelector(`[data-beta-status="${i}"]`)?.value || 'Не проверял');
  const done = vals.filter((v) => v !== 'Не проверял').length;
  const errors = vals.filter((v) => v === 'Не работает').length;
  $('betaProgressText').textContent = `${done} из ${all.length} проверено`;
  $('betaProgressErrors').textContent = `Ошибок: ${errors}`;
  $('betaProgressBar').style.width = `${all.length ? (done / all.length) * 100 : 0}%`;
}

function initBeta() {
  if (betaInitialized) return;
  betaInitialized = true;
  if (me) $('betaTester').value = me.username ? `@${me.username}` : (me.name || '');
  let i = 0;
  $('betaChecklist').innerHTML = betaGroups
    .map(
      ([group, items]) => `
      <div class="beta-group">
        <h3>${esc(group)}</h3>
        ${items
          .map((item) => {
            const n = i++;
            return `
              <div class="beta-item">
                <b>${esc(item)}</b>
                <select data-beta-status="${n}">
                  <option>Не проверял</option>
                  <option>Работает</option>
                  <option>Не работает</option>
                </select>
                <textarea data-beta-note="${n}" maxlength="1000" placeholder="Комментарий или описание ошибки (необязательно)"></textarea>
              </div>`;
          })
          .join('')}
      </div>`
    )
    .join('');

  document.querySelectorAll('[data-beta-status]').forEach((x) => x.addEventListener('change', updateBetaProgress));
  updateBetaProgress();
}

$('sendBeta').onclick = async () => {
  const tester = $('betaTester').value.trim();
  if (!tester) {
    notice('Укажите имя или Telegram username');
    return;
  }
  const allItems = betaGroups.flatMap((g) => g[1]);
  const results = {};
  const notes = {};
  document.querySelectorAll('[data-beta-status]').forEach((x) => {
    const idx = Number(x.dataset.betaStatus);
    results[allItems[idx]] = x.value;
    notes[allItems[idx]] = document.querySelector(`[data-beta-note="${idx}"]`)?.value || '';
  });
  const btn = $('sendBeta');
  btn.disabled = true;
  try {
    await api('/api/beta-feedback', {
      method: 'POST',
      body: JSON.stringify({
        payload: {
          tester,
          results,
          notes,
          comments: $('betaComment').value,
          ideas: $('betaIdeas').value,
          submitted_from: 'miniapp',
        },
      }),
    });
    notice('Спасибо! Результаты бета-теста отправлены');
    $('betaComment').value = '';
    $('betaIdeas').value = '';
    document.querySelectorAll('[data-beta-note]').forEach((x) => (x.value = ''));
  } catch (e) {
    notice(e.message);
  } finally {
    btn.disabled = false;
  }
};

$('sendTicket').onclick = async () => {
  try {
    await api('/api/tickets', {
      method: 'POST',
      body: JSON.stringify({ message: $('ticketMessage').value }),
    });
    $('ticketMessage').value = '';
    notice('Обращение отправлено');
  } catch (e) {
    notice(e.message);
  }
};

(async () => {
  if (!initData) {
    notice('Откройте приложение через Telegram-бота, чтобы войти.');
    $('accountInfo').textContent = 'Авторизация доступна через Telegram Mini App.';
    return;
  }
  try {
    await loadMe();
  } catch (e) {
    notice(e.message);
  }
})();