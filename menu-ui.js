// The menu page also provides the meal schedule for staff and managers.
menus = async function(c) {
  const canManage = ['admin', 'manager', 'staff'].includes(me.role);
  const [upcoming, history] = await Promise.all([
    api('/menus'), canManage ? api('/managed-menus') : Promise.resolve([])
  ]);
  const today = localISODate();
  const previousDates = [...new Set(history.filter(m => !m.archived && m.date < today).map(m => m.date))];
  const current = history.filter(m => m.date >= today);
  c.innerHTML = `<div class="welcome"><div><h2>Meal menus</h2><p>View published meals and booking availability.</p></div></div>
    <div class="panel"><div class="panel-head"><div><h3>Published meals</h3><p>Today and upcoming dates</p></div></div>
    ${upcoming.length ? mealCards(upcoming) : '<div class="empty">No current meals are published yet.</div>'}</div>
    ${canManage ? `<div class="panel"><h3>Publish a meal</h3><p class="muted">Add a meal for students to view and reserve.</p>
      <form id="scheduleForm"><div class="form-row"><div class="field"><label>Date<input name="date" type="date" min="${today}" value="${today}" required></label></div>
      <div class="field"><label>Meal<select name="meal">${['Breakfast','Lunch','Snacks','Dinner'].map(x=>`<option>${x}</option>`).join('')}</select></label></div></div>
      <div class="field"><label>Menu items<input name="items" maxlength="1000" placeholder="Dal, rice, roti, vegetables" required></label></div>
      <div class="form-row"><div class="field"><label>Capacity<input name="capacity" type="number" min="1" max="10000" value="180" required></label></div>
      <div class="field"><label>Booking deadline<input name="deadline" type="datetime-local" value="${today}T23:59" required></label></div></div>
      <button class="primary">Publish meal</button> <button type="button" class="text-btn hidden" id="cancelMenuEdit">Cancel edit</button></form></div>
      <div class="panel"><h3>Reuse a previous menu</h3><p class="muted">Copy meals from a past date to a new date. Existing meals on that date are kept.</p>
      ${previousDates.length ? `<form id="copyMenuForm"><div class="form-row"><div class="field"><label>Previous date<select name="source">${previousDates.map(d=>`<option value="${d}">${dateNice(d)} (${d})</option>`).join('')}</select></label></div>
      <div class="field"><label>Destination date<input name="date" type="date" min="${today}" value="${today}" required></label></div></div><button class="primary">Copy meals</button></form>` : '<p>No previous menus are available to copy.</p>'}</div>
      <div class="panel"><h3>Manage scheduled meals</h3><p class="muted">Edit or remove meals from the published schedule. Meals with active bookings must be cancelled before removal.</p>
      ${current.map(m=>`<div class="notice"><b>${dateNice(m.date)} · ${esc(m.meal)}</b> <span class="tag">${m.archived?'Removed':'Published'}</span>
      <p>${esc(m.items)} · ${m.booked} booked</p>${m.archived ? `<button class="text-btn" data-menu-action="restore" data-id="${m.id}">Restore</button>` :
      `<button class="text-btn" data-menu-action="edit" data-id="${m.id}">Edit</button> <button class="text-btn" data-menu-action="remove" data-id="${m.id}">Remove</button>`}</div>`).join('') || '<div class="empty">No scheduled meals.</div>'}</div>` : ''}`;
  if (!canManage) return;
  const form = $('#scheduleForm');
  let editing = null;
  const submit = form.querySelector('button.primary');
  const cancel = $('#cancelMenuEdit');
  cancel.onclick = () => { editing=null; form.reset(); submit.textContent='Publish meal'; cancel.classList.add('hidden'); };
  form.elements.date.onchange = () => {
    if (!editing) {
      const d=new Date(form.elements.date.value+'T00:00:00');
      d.setDate(d.getDate()-1); d.setHours(20,0,0,0);
      const now=new Date();
      form.elements.deadline.value=d>now ? `${localISODate(d)}T20:00` : `${form.elements.date.value}T23:59`;
    }
  };
  form.onsubmit = async e => {
    e.preventDefault();
    try { const data=Object.fromEntries(new FormData(form));
      await api('/managed-menus'+(editing?'/'+editing:''),data,editing?'PUT':'POST');
      toast(editing?'Meal updated':'Meal published'); render();
    } catch(x) { toast(x.message); }
  };
  const copy=$('#copyMenuForm');
  if(copy) copy.onsubmit=async e=>{
    e.preventDefault();
    try {let result=await api('/managed-menus/copy',Object.fromEntries(new FormData(copy)));
      toast(result.count ? `${result.count} meals copied` : 'Meals already exist on that date'); render();
    } catch(x) {toast(x.message)}
  };
  c.querySelectorAll('[data-menu-action]').forEach(b=>b.onclick=async()=>{
    const id=Number(b.dataset.id), action=b.dataset.menuAction, m=history.find(x=>x.id===id);
    if(action==='edit') {
      editing=id;
      for(const key of ['date','meal','items','capacity']) form.elements[key].value=m[key];
      const d=new Date(m.deadline);
      form.elements.deadline.value=`${localISODate(d)}T${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`;
      submit.textContent='Save changes'; cancel.classList.remove('hidden'); form.scrollIntoView({behavior:'smooth'}); return;
    }
    if(action==='remove' && !await dialogConfirm('Remove this meal from the published schedule?')) return;
    try {await api('/managed-menus/'+id,{archived:action==='remove'},'PUT');
      toast(action==='remove'?'Meal removed':'Meal restored'); render();
    } catch(x) {toast(x.message)}
  });
};
