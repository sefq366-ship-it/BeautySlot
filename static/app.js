const tg=window.Telegram?.WebApp;tg?.ready();tg?.expand();
const initData=tg?.initData||'';
const $=id=>document.getElementById(id);
let me=null,clients=[],services=[],materials=[],appointments=[],tariffs={};

async function api(path,opts={}){
  const res=await fetch(path,{...opts,headers:{'Content-Type':'application/json','X-Telegram-Init-Data':initData,...(opts.headers||{})}});
  let data={};
  try{data=await res.json()}catch{}
  if(!res.ok)throw new Error(data.detail||`Ошибка ${res.status}`);
  return data
}
function notice(text){$('notice').textContent=text;$('notice').classList.remove('hidden');setTimeout(()=>$('notice').classList.add('hidden'),4500)}
function esc(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function statusRu(s){return ({booked:'Запланирована',cancelled:'Отменена',done:'Выполнена'}[s]||s||'—')}

function switchTab(tabId){
  document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('selected', t.dataset.tab===tabId));
  document.querySelectorAll('.tab-panel').forEach(p=>p.classList.toggle('active', p.id===tabId));
}
document.querySelectorAll('.tab').forEach(t=>t.addEventListener('click',()=>{
  switchTab(t.dataset.tab);
  if(t.dataset.tab==='tab-clients') loadClients();
  if(t.dataset.tab==='tab-services') loadServices();
}));

function nav(page){
  document.querySelectorAll('.page').forEach(x=>x.classList.toggle('active',x.id===page));
  document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('selected',x.dataset.page===page));
  if(page==='clients-services'){loadClients();loadServices()}
  if(page==='appointments')loadAppointments();
  if(page==='materials')loadMaterials();
  if(page==='beta')initBeta();
  if(page==='account'){loadMasterProfile();loadMe()}
  if(page==='referral')loadReferral();
  if(page==='prices')loadPrices();
  if(page==='backup')loadBackup();
  if(page==='admin')loadAdminRoot();
}
document.querySelectorAll('[data-page]').forEach(b=>b.addEventListener('click',()=>nav(b.dataset.page)));

document.querySelectorAll('.acc-head').forEach(h=>h.addEventListener('click',()=>{
  const body=document.getElementById(h.dataset.acc);
  if(!body)return;
  const isHidden=body.classList.contains('hidden');
  document.querySelectorAll('.acc-body').forEach(b=>b.classList.add('hidden'));
  document.querySelectorAll('.acc-head').forEach(x=>x.classList.remove('open'));
  if(isHidden){body.classList.remove('hidden');h.classList.add('open')}
}));

async function loadMe(){
  me=await api('/api/me');
  $('profile').textContent=(me.name||'B').trim().slice(0,1).toUpperCase();
  $('statClients').textContent=me.clients;
  $('statToday').textContent=me.today_appointments;
  $('statServices').textContent=me.services;
  $('accountInfo').innerHTML=`
    <b>${esc(me.name||'Мастер')}</b>
    <p>ID в BeautySlot: <b>#${me.id}</b></p>
    <p>Telegram ID: <code>${me.telegram_id||'—'}</code></p>
    <p>Подписка до: ${esc(me.subscription_until||'не активна')}</p>
    <p>Клиентов: ${me.clients} · Услуг: ${me.services}</p>
  `;
  document.querySelectorAll('.admin-only').forEach(el=>el.classList.toggle('hidden',!me.is_admin));
  const a=await api('/api/analytics');
  $('analytics').innerHTML=`Записи: <b>${a.appointments}</b><br>Клиенты: <b>${a.clients}</b><br>Активные услуги: <b>${a.active_services}</b><br>Оценочная сумма по записям: <b>${Number(a.estimated_revenue).toLocaleString('ru-RU')} ₽</b><br><small>${esc(a.note)}</small>`;
}

async function loadClients(){
  clients=await api('/api/clients');
  $('clientsList').innerHTML=clients.length?clients.map(c=>`<div class="item"><b>${esc(c.name)}</b><small>ID клиента: <b>#${c.id}</b></small><small>Telegram ID: <code>${c.telegram_id||'—'}</code></small><small>${esc(c.phone||'Телефон не указан')}</small>${c.notes?`<small>${esc(c.notes)}</small>`:''}<button data-edit-client="${c.id}">Редактировать</button><button data-del-client="${c.id}">Удалить</button></div>`).join(''):'<div class="item">Пока нет клиентов.</div>';
  document.querySelectorAll('[data-edit-client]').forEach(b=>b.onclick=()=>{
    const c=clients.find(x=>String(x.id)===b.dataset.editClient);if(!c)return;
    $('clientId').value=c.id;$('clientName').value=c.name||'';$('clientPhone').value=c.phone||'';$('clientNotes').value=c.notes||'';
    $('clientForm').classList.remove('hidden');
  });
  document.querySelectorAll('[data-del-client]').forEach(b=>b.onclick=async()=>{
    if(confirm('Удалить клиента?')){try{await api('/api/clients/'+b.dataset.delClient,{method:'DELETE'});loadClients();loadMe()}catch(e){notice(e.message)}}
  });
}
$('addClient').onclick=()=>{$('clientId').value='';['clientName','clientPhone','clientNotes','clientTelegram','clientMax','clientWhatsapp','clientSms'].forEach(id=>$(id).value='');$('clientForm').classList.remove('hidden')};
$('cancelClient').onclick=()=>$('clientForm').classList.add('hidden');
$('saveClient').onclick=async()=>{
  try{
    const id=$('clientId').value;
    const body={name:$('clientName').value,phone:$('clientPhone').value,notes:$('clientNotes').value};
    let created;
    if(id){await api('/api/clients/'+id,{method:'PUT',body:JSON.stringify(body)});created={id}}
    else{created=await api('/api/clients',{method:'POST',body:JSON.stringify(body)})}
    await api(`/api/clients/${created.id}/contacts`,{method:'PUT',body:JSON.stringify({contacts:{telegram:$('clientTelegram').value,max:$('clientMax').value,whatsapp:$('clientWhatsapp').value,sms:$('clientSms').value}})});
    $('clientForm').classList.add('hidden');
    await loadClients();await loadMe();notice(id?'Клиент обновлён':'Клиент добавлен');
  }catch(e){notice(e.message)}
};

async function loadServices(){
  services=await api('/api/services');
  $('servicesList').innerHTML=services.length?services.map(s=>`<div class="item"><b>${esc(s.title)}</b><small>${esc(s.category)} · ${s.price} ₽ · ${s.duration} мин.</small><button data-edit-service="${s.id}">Редактировать</button><button data-del-service="${s.id}">Удалить</button></div>`).join(''):'<div class="item">Услуг пока нет.</div>';
  const cats=await api('/api/categories');
  $('serviceCategory').innerHTML=cats.map(c=>`<option>${esc(c)}</option>`).join('');
  document.querySelectorAll('[data-edit-service]').forEach(b=>b.onclick=()=>{
    const s=services.find(x=>String(x.id)===b.dataset.editService);if(!s)return;
    $('serviceId').value=s.id;$('serviceName').value=s.title||'';$('serviceCategory').value=s.category||'';$('servicePrice').value=s.price||0;
    $('serviceDuration').value=[15,30,45,60,90,120,180,240].includes(s.duration)?s.duration:60;
    $('serviceForm').classList.remove('hidden');
  });
  document.querySelectorAll('[data-del-service]').forEach(b=>b.onclick=async()=>{
    if(confirm('Удалить услугу?')){try{await api('/api/services/'+b.dataset.delService,{method:'DELETE'});loadServices();loadMe()}catch(e){notice(e.message)}}
  });
}
$('addService').onclick=()=>{$('serviceId').value='';$('serviceName').value='';$('serviceForm').classList.remove('hidden')};
$('cancelService').onclick=()=>$('serviceForm').classList.add('hidden');
$('saveService').onclick=async()=>{
  try{
    const id=$('serviceId').value;
    const body={title:$('serviceName').value,category:$('serviceCategory').value,price:Number($('servicePrice').value||0),duration:Number($('serviceDuration').value||60)};
    if(id)await api('/api/services/'+id,{method:'PUT',body:JSON.stringify(body)});
    else await api('/api/services',{method:'POST',body:JSON.stringify(body)});
    $('serviceForm').classList.add('hidden');$('serviceName').value='';
    await loadServices();await loadMe();notice(id?'Услуга обновлена':'Услуга добавлена');
  }catch(e){notice(e.message)}
};

function autoEndFromStart(){
  const svcId=$('appointmentService').value;
  const startVal=$('appointmentStart').value;
  if(!startVal)return;
  const svc=services.find(s=>String(s.id)===svcId);
  if(!svc)return;
  const start=new Date(startVal);
  const end=new Date(start.getTime()+svc.duration*60000);
  $('appointmentEnd').value=new Date(end-end.getTimezoneOffset()*60000).toISOString().slice(0,16);
}
$('appointmentService').addEventListener('change',autoEndFromStart);
$('appointmentStart').addEventListener('change',autoEndFromStart);

async function loadAppointments(){
  clients=await api('/api/clients');services=await api('/api/services');
  $('appointmentClient').innerHTML=clients.map(c=>`<option value="${c.id}">${esc(c.name)}</option>`).join('');
  $('appointmentService').innerHTML='<option value="">Без услуги</option>'+services.map(s=>`<option value="${s.id}">${esc(s.title)}</option>`).join('');
  appointments=await api('/api/appointments');
  $('appointmentsList').innerHTML=appointments.length?appointments.map(a=>{
    const canEdit=a.status==='booked';
    return `<div class="item"><b>${esc(a.client_name)}</b><small>${esc(a.service_title||'Услуга не выбрана')} · ${new Date(a.starts_at).toLocaleString('ru-RU')} — ${new Date(a.ends_at).toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'})}</small><small>Статус: ${esc(statusRu(a.status))}</small>${a.notes?`<small>Заметка: ${esc(a.notes)}</small>`:''}<button data-details="${a.id}">Детали</button>${canEdit?`<button data-edit-appointment="${a.id}">Редактировать</button><button data-cancel="${a.id}">Отменить</button>`:''}</div>`
  }).join(''):'<div class="item">Записей пока нет.</div>';
  document.querySelectorAll('[data-details]').forEach(b=>b.onclick=()=>{
    const a=appointments.find(x=>String(x.id)===b.dataset.details);if(a)alert(`Клиент: ${a.client_name}\nУслуга: ${a.service_title||'—'}\nНачало: ${new Date(a.starts_at).toLocaleString('ru-RU')}\nОкончание: ${new Date(a.ends_at).toLocaleString('ru-RU')}\nСтатус: ${statusRu(a.status)}\nЗаметки: ${a.notes||'—'}`)
  });
  document.querySelectorAll('[data-edit-appointment]').forEach(b=>b.onclick=()=>{
    const a=appointments.find(x=>String(x.id)===b.dataset.editAppointment);if(!a)return;
    $('appointmentId').value=a.id;$('appointmentClient').value=a.client_id;$('appointmentService').value=a.service_id||'';
    const st=new Date(a.starts_at), en=new Date(a.ends_at);
    $('appointmentStart').value=new Date(st-st.getTimezoneOffset()*60000).toISOString().slice(0,16);
    $('appointmentEnd').value=new Date(en-en.getTimezoneOffset()*60000).toISOString().slice(0,16);
    $('appointmentNotes').value=a.notes||'';$('appointmentForm').classList.remove('hidden');
  });
  document.querySelectorAll('[data-cancel]').forEach(b=>b.onclick=async()=>{
    try{await api(`/api/appointments/${b.dataset.cancel}/cancel`,{method:'PATCH'});loadAppointments();notice('Запись отменена')}catch(e){notice(e.message)}
  });
}
$('addAppointment').onclick=()=>{
  $('appointmentId').value='';$('appointmentForm').classList.toggle('hidden');
  const d=new Date(Date.now()+3600000);d.setMinutes(0,0,0);
  $('appointmentStart').value=new Date(d-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
  autoEndFromStart();
};
$('cancelAppointment').onclick=()=>$('appointmentForm').classList.add('hidden');
$('saveAppointment').onclick=async()=>{
  try{
    const id=$('appointmentId').value;
    const body={client_id:Number($('appointmentClient').value),service_id:$('appointmentService').value?Number($('appointmentService').value):null,starts_at:new Date($('appointmentStart').value).toISOString(),ends_at:new Date($('appointmentEnd').value).toISOString(),notes:$('appointmentNotes').value,reminder:{enabled:$('reminderEnabled').checked,minutes_before:Number($('reminderMinutes').value),channel:$('reminderChannel').value}};
    if(id)await api('/api/appointments/'+id,{method:'PUT',body:JSON.stringify(body)});
    else await api('/api/appointments',{method:'POST',body:JSON.stringify(body)});
    $('appointmentForm').classList.add('hidden');await loadAppointments();await loadMe();notice(id?'Запись обновлена':'Запись создана');
  }catch(e){notice(e.message)}
};

async function loadMaterials(){
  materials=await api('/api/materials');
  $('materialsList').innerHTML=materials.length?materials.map(m=>`<div class="item"><b>${esc(m.name)}</b><small>${esc(m.unit)} · остаток ${m.quantity} · ${m.price_per_unit} ₽/ед.</small><button data-edit-material="${m.id}">Редактировать</button><button data-del-material="${m.id}">Удалить</button></div>`).join(''):'<div class="item">Расходников нет.</div>';
  document.querySelectorAll('[data-edit-material]').forEach(b=>b.onclick=()=>{
    const m=materials.find(x=>String(x.id)===b.dataset.editMaterial);if(!m)return;
    $('materialId').value=m.id;$('materialName').value=m.name||'';$('materialUnit').value=m.unit||'';$('materialQty').value=m.quantity||0;$('materialPrice').value=m.price_per_unit||0;
    $('materialForm').classList.remove('hidden');
  });
  document.querySelectorAll('[data-del-material]').forEach(b=>b.onclick=async()=>{
    if(confirm('Удалить расходник?')){try{await api('/api/materials/'+b.dataset.delMaterial,{method:'DELETE'});loadMaterials()}catch(e){notice(e.message)}}
  });
}
$('addMaterial').onclick=()=>{$('materialId').value='';$('materialForm').classList.remove('hidden')};
$('cancelMaterial').onclick=()=>$('materialForm').classList.add('hidden');
$('saveMaterial').onclick=async()=>{
  try{
    const id=$('materialId').value;
    const body={name:$('materialName').value,unit:$('materialUnit').value,quantity:Number($('materialQty').value||0),price_per_unit:Number($('materialPrice').value||0)};
    if(id)await api('/api/materials/'+id,{method:'PUT',body:JSON.stringify(body)});
    else await api('/api/materials',{method:'POST',body:JSON.stringify(body)});
    $('materialForm').classList.add('hidden');await loadMaterials();notice(id?'Расходник обновлён':'Расходник добавлен');
  }catch(e){notice(e.message)}
};

const betaGroups=[['Регистрация и вход',['Запуск бота и команда /start','Открытие Mini App через Telegram','Регистрация нового пользователя','Повторный вход в существующий аккаунт','Вход с другого устройства']],['Профиль мастера',['Изменение имени и фотографии','Добавление контактных данных','Настройка рабочего графика','Сохранение изменений профиля']],['Категории и услуги',['Просмотр готовых категорий','Добавление собственной категории','Редактирование категории','Добавление услуги','Изменение цены и длительности услуги','Удаление услуги']],['Клиенты',['Добавление клиента','Редактирование карточки клиента','Поиск клиента','Просмотр истории посещений','Удаление клиента']],['Записи и календарь',['Создание записи','Перенос записи','Отмена записи','Проверка пересечения записей','Отображение календаря','Отображение свободного времени']],['Подписки и оплата',['Отображение пробного периода','Отображение тарифов','Покупка подписки через Stars','Обработка успешной оплаты','Обработка отменённой оплаты','Продление и окончание подписки']],['Уведомления и дополнительные функции',['Уведомления о записях','Работа промокодов','Реферальная ссылка и начисление бонуса','Подарочная подписка','Обращение в поддержку']],['ИИ и аналитика',['Открытие аналитики','Отображение статистики','Анализ выручки и загрузки','Анализ популярных услуг','Корректность рекомендаций ИИ']],['Безопасность и стабильность',['Нет доступа к чужим клиентам и записям','Сохранность данных после перезапуска','Работа на iPhone','Работа на Android','Работа через браузер','Отсутствие критических ошибок']]];
let betaInitialized=false;
function updateBetaProgress(){
  const all=betaGroups.flatMap(g=>g[1]);
  const vals=all.map((_,i)=>document.querySelector(`[data-beta-status="${i}"]`)?.value||'Не проверял');
  const done=vals.filter(v=>v!=='Не проверял').length;
  const errors=vals.filter(v=>v==='Не работает').length;
  $('betaProgressText').textContent=`${done} из ${all.length} проверено`;
  $('betaProgressErrors').textContent=`Ошибок: ${errors}`;
  $('betaProgressBar').style.width=`${done/all.length*100}%`;
}
function initBeta(){
  if(betaInitialized)return;betaInitialized=true;
  if(me)$('betaTester').value=me.username?`@${me.username}`:(me.name||'');
  let i=0;
  $('betaChecklist').innerHTML=betaGroups.map(([group,items])=>`<div class="beta-group"><h3>${esc(group)}</h3>${items.map(item=>{const n=i++;return `<div class="beta-item"><b>${esc(item)}</b><select data-beta-status="${n}"><option>Не проверял</option><option>Работает</option><option>Не работает</option></select><textarea data-beta-note="${n}" maxlength="1000" placeholder="Комментарий (необязательно)"></textarea></div>`}).join('')}</div>`).join('');
  document.querySelectorAll('[data-beta-status]').forEach(x=>x.addEventListener('change',updateBetaProgress));
  updateBetaProgress();
}
$('sendBeta').onclick=async()=>{
  const tester=$('betaTester').value.trim();
  if(!tester){notice('Укажите имя или Telegram username');return}
  const results={},notes={};
  document.querySelectorAll('[data-beta-status]').forEach(x=>{
    const n=x.dataset.betaStatus;const key=betaGroups.flatMap(g=>g[1])[Number(n)];
    results[key]=x.value;notes[key]=document.querySelector(`[data-beta-note="${n}"]`)?.value||'';
  });
  const btn=$('sendBeta');btn.disabled=true;
  try{
    await api('/api/beta-feedback',{method:'POST',body:JSON.stringify({payload:{tester,results,notes,comments:$('betaComment').value,ideas:$('betaIdeas').value,submitted_from:'miniapp'}})});
    notice('Спасибо! Результаты отправлены');$('betaComment').value='';$('betaIdeas').value='';
    document.querySelectorAll('[data-beta-note]').forEach(x=>x.value='');
  }catch(e){notice(e.message)}finally{btn.disabled=false}
};

$('sendTicket').onclick=async()=>{
  try{await api('/api/tickets',{method:'POST',body:JSON.stringify({message:$('ticketMessage').value})});$('ticketMessage').value='';notice('Обращение отправлено');$('loadMyTickets').click()}catch(e){notice(e.message)}
};
$('loadMyTickets').onclick=async()=>{
  try{
    const rows=await api('/api/tickets');
    $('myTickets').innerHTML=rows.length?rows.map(r=>`<div class="item"><b>Обращение #${r.id}</b><small>${esc(r.created_at)} · ${esc(r.status)}</small><p>${esc(r.message)}</p>${r.reply?`<div class="item" style="background:#f7f2ef"><b>Ответ поддержки</b><small>${esc(r.replied_at||'')}</small><p>${esc(r.reply)}</p></div>`:'<small>Ответа пока нет</small>'}</div>`).join(''):'Обращений нет';
  }catch(e){notice(e.message)}
};

$('redeemPromo').onclick=async()=>{
  try{
    const r=await api('/api/redeem',{method:'POST',body:JSON.stringify({code:$('promoInput').value})});
    $('promoInput').value='';$('promoResult').textContent=r.message||'Промокод активирован';notice(r.message||'Промокод активирован');loadMe();
  }catch(e){notice(e.message)}
};

async function loadMasterProfile(){
  try{
    const p=await api('/api/profile');
    const map={masterName:'display_name',masterStudio:'studio_name',masterSpecialization:'specialization',masterCity:'city',masterPhone:'phone',masterPhoto:'photo_url',masterDescription:'description',masterAddress:'address'};
    for(const [id,key] of Object.entries(map))$(id).value=p[key]||'';
    for(const [id,key] of Object.entries({channelTelegram:'telegram',channelMax:'max',channelWhatsapp:'whatsapp',channelSms:'sms'}))$(id).checked=!!p.channels?.[key];
  }catch(e){notice(e.message)}
}
$('saveMasterProfile').onclick=async()=>{
  try{
    await api('/api/profile',{method:'PUT',body:JSON.stringify({display_name:$('masterName').value,studio_name:$('masterStudio').value,specialization:$('masterSpecialization').value,city:$('masterCity').value,phone:$('masterPhone').value,address:$('masterAddress').value,photo_url:$('masterPhoto').value,description:$('masterDescription').value,channels:{telegram:$('channelTelegram').checked,max:$('channelMax').checked,whatsapp:$('channelWhatsapp').checked,sms:$('channelSms').checked}})});
    notice('Анкета мастера сохранена');
  }catch(e){notice(e.message)}
};

async function loadReferral(){
  try{
    const r=await api('/api/referral');
    $('referralInfo').innerHTML=`<b>Ваша ссылка:</b><br><code style="word-break:break-all">${esc(r.referral_link)}</code><br><small>Бонус: +${r.bonus_days} дн. за приглашённого</small><br><button class="primary" id="copyRefBtn" style="margin-top:10px">Скопировать ссылку</button>`;
    const btn=$('copyRefBtn');
    if(btn)btn.onclick=async()=>{
      try{await navigator.clipboard.writeText(r.referral_link);notice('Ссылка скопирована')}
      catch(e){notice('Не удалось скопировать')}
    };
  }catch(e){notice(e.message)}
}

async function loadPrices(){
  try{
    const r=await api('/api/prices');
    tariffs=r.prices||{};
    const entries=Object.entries(tariffs).sort((a,b)=>Number(a[0])-Number(b[0]));
    if(!entries.length){$('pricesInfo').innerHTML='Тарифы временно недоступны.';return}
    $('pricesInfo').innerHTML=entries.map(([m,v])=>`<button class="tile" data-buy="${m}" style="width:100%;margin-bottom:8px"><span>${m} мес.</span><span>${v} ⭐</span></button>`).join('')+`<small>Нажмите на тариф — бот пришлёт счёт на оплату.</small>`;
    document.querySelectorAll('[data-buy]').forEach(b=>b.onclick=async()=>{
      const months=b.dataset.buy;
      const link=`https://t.me/${r.bot_username}?start=buy_${months}`;
      try{window.Telegram.WebApp.openTelegramLink(link)}catch(e){window.open(link,'_blank')}
    });
  }catch(e){$('pricesInfo').textContent='Тарифы доступны через бота (/plans).'}
}

async function loadBackup(){
  try{
    const r=await api('/api/admin/backups');
    $('backupInfo').innerHTML=r.files.length?r.files.map(f=>`<div class="item"><b>${esc(f)}</b></div>`).join(''):'Резервных копий пока нет.';
  }catch(e){$('backupInfo').textContent='Резервные копии создаются автоматически каждые 6 часов.'}
}
async function loadAdminRoot(){loadAdminOverview?.();}

$('loadAdminFeedback').onclick=async()=>{try{const rows=await api('/api/admin/beta-feedback');$('adminFeedback').innerHTML=rows.map(r=>`<div class="item"><b>${esc(r.full_name||r.username||r.telegram_id)}</b><small>${esc(r.created_at)}</small><pre>${esc(JSON.stringify(r.payload,null,2))}</pre></div>`).join('')||'Пока нет отзывов'}catch(e){notice(e.message)}};
$('loadAdminTickets').onclick=async()=>{try{const rows=await api('/api/admin/tickets');$('adminTickets').innerHTML=rows.length?rows.map(r=>`<details class="item"><summary><b>#${r.id} · ${esc(r.full_name||r.username||r.telegram_id)}</b> <small>${esc(r.status)} · ${esc(r.created_at)}</small></summary><p>${esc(r.message)}</p><textarea id="ticketReply${r.id}" placeholder="Ответ"></textarea><button data-ticket-reply="${r.id}">Отправить ответ</button><button data-ticket-del="${r.id}">Удалить</button></details>`).join(''):'Обращений нет';document.querySelectorAll('[data-ticket-reply]').forEach(b=>b.onclick=async()=>{try{await api(`/api/admin/tickets/${b.dataset.ticketReply}/reply`,{method:'POST',body:JSON.stringify({message:$(`ticketReply${b.dataset.ticketReply}`).value})});notice('Ответ отправлен');b.disabled=true}catch(e){notice(e.message)}});document.querySelectorAll('[data-ticket-del]').forEach(b=>b.onclick=async()=>{if(!confirm('Удалить обращение?'))return;try{await api(`/api/admin/tickets/${b.dataset.ticketDel}`,{method:'DELETE'});$('loadAdminTickets').click()}catch(e){notice(e.message)}})}catch(e){notice(e.message)}};
$('loadAdminOverview').onclick=async()=>{try{const x=await api('/api/admin/overview');$('adminOverview').textContent=Object.entries(x).map(([k,v])=>`${k}: ${v}`).join(' · ')}catch(e){notice(e.message)}};
$('loadAdminUsers').onclick=async()=>{try{const rows=await api('/api/admin/users');$('adminUsers').innerHTML=rows.map(u=>`<details class="item"><summary><b>#${u.id} · ${esc(u.full_name||u.username||u.telegram_id)}</b> <small>${esc(u.subscription_until||'нет подписки')}</small></summary><small>Telegram ID: <code>${u.telegram_id}</code></small><div class="two"><input id="giftDays${u.id}" type="number" min=1 value=7><button data-gift="${u.id}">Подарить дни</button></div><button data-clear-sub="${u.id}" style="margin-top:6px">Удалить подписку</button></details>`).join('')}catch(e){notice(e.message)}};
document.addEventListener('click',async ev=>{
  const g=ev.target.closest('[data-gift]');
  if(g){try{const id=g.dataset.gift;await api(`/api/admin/users/${id}/gift`,{method:'POST',body:JSON.stringify({days:Number($(`giftDays${id}`).value)})});notice('Подписка продлена')}catch(e){notice(e.message)}}
  const c=ev.target.closest('[data-clear-sub]');
  if(c){if(!confirm('Удалить подписку у пользователя?'))return;try{await api(`/api/admin/users/${c.dataset.clearSub}/subscription`,{method:'DELETE'});notice('Подписка удалена');$('loadAdminUsers').click()}catch(e){notice(e.message)}}
});

$('loadAdminPrices').onclick=async()=>{try{const p=await api('/api/admin/prices');$('adminPrices').innerHTML=Object.entries(p).sort((a,b)=>Number(a[0])-Number(b[0])).map(([m,v])=>`<div class="two"><label>${m} мес.<input data-price-month="${m}" type="number" value="${v}"></label></div>`).join('')}catch(e){notice(e.message)}};
$('addAdminPrice').onclick=()=>{
  const m=$('newPriceMonths').value, a=$('newPriceAmount').value;
  if(!m||!a){notice('Укажите месяцы и цену');return}
  const box=document.createElement('div');
  box.className='two';
  box.innerHTML=`<label>${m} мес.<input data-price-month="${m}" type="number" value="${a}"></label>`;
  $('adminPrices').appendChild(box);
  $('newPriceMonths').value='';$('newPriceAmount').value='';
};
$('saveAdminPrices').onclick=async()=>{try{const prices={};document.querySelectorAll('[data-price-month]').forEach(i=>prices[i.dataset.priceMonth]=Number(i.value));await api('/api/admin/prices',{method:'PUT',body:JSON.stringify(prices)});notice('Тарифы сохранены')}catch(e){notice(e.message)}};

$('loadAdminPromos').onclick=async()=>{try{const rows=await api('/api/admin/promocodes');$('adminPromos').innerHTML=rows.length?rows.map(p=>`<div class="item"><b>${esc(p.code)}</b><small>+${p.months} мес. / +${p.bonus_days} дн. · ${p.uses}/${p.max_uses} · ${p.active?'активен':'выключен'}</small><button data-promo-del="${p.id}">Удалить</button></div>`).join(''):'Промокодов нет';document.querySelectorAll('[data-promo-del]').forEach(b=>b.onclick=async()=>{if(!confirm('Удалить промокод?'))return;try{await api('/api/admin/promocodes/'+b.dataset.promoDel,{method:'DELETE'});$('loadAdminPromos').click()}catch(e){notice(e.message)}})}catch(e){notice(e.message)}};
$('createPromo').onclick=async()=>{try{await api('/api/admin/promocodes',{method:'POST',body:JSON.stringify({code:$('promoCode').value,months:Number($('promoMonths').value||0),bonus_days:Number($('promoDays').value||0),max_uses:Number($('promoMaxUses').value||1)})});notice('Промокод создан');$('promoCode').value=''}catch(e){notice(e.message)}};

(async()=>{
  if(!initData){notice('Откройте приложение через кнопку «✨ Открыть BeautySlot» в боте');$('accountInfo').textContent='Авторизация доступна через Telegram Mini App.';return}
  try{
    await loadMe();
    nav('home');
  }catch(e){
    notice(e.message);
  }
})();
