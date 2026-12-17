const $ = s => document.querySelector(s);
const shapes = {
 board:'M3 4h18v16H3zM9 4v16M15 4v16',
 pulse:'M2 12h5l3-8 4 16 3-8h5',
 plus:'M5 12h14M12 5v14',close:'M6 6l12 12M6 18L18 6',
 down:'M6 9l6 6 6-6',search:'M16 16l5 5M10 3a7 7 0 1 0 .01 14A7 7 0 0 0 10 3',
 folder:'M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2ZM3 10h18',
 bot:'M4 6h16v14H4zM12 2v4M9 12v2M15 12v2M1 11v4M23 11v4',
 flash:'M14 2L4 14h7l-1 8 10-13h-7z',
 pro:'M12 2l9 10-9 10-9-10zM7 12l5-5 5 5-5 5z',
 queued:'M12 3a9 9 0 1 1-.01 18A9 9 0 0 1 12 3M8 12h8',
 running:'M12 3a9 9 0 1 1-9 9M4 8l1-1m3-3 1-.5M12 8v4l3 2',
 review:'M2 12Q12-3 22 12 12 27 2 12zM12 9a3 3 0 1 0 .01 6A3 3 0 0 0 12 9',
 done:'M12 3a9 9 0 1 1-.01 18A9 9 0 0 1 12 3M8 12l3 3 5-6',
 edit:'M4 16L16 4l4 4L8 20l-5 1zM13 7l4 4',
 copy:'M8 8h12v13H8zM15 5V3H3v13h2'
};
const icon = key => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${shapes[key]}"/></svg>`;
document.querySelectorAll('[data-icon]').forEach(n=>n.insertAdjacentHTML('afterbegin',icon(n.dataset.icon)));
const esc = v => String(v).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const nameOf = t => t.model==='pro'?'DeepSeek V4 Pro':t.model==='flash'?'DeepSeek Flash':t.model;
const agent = t => `<span class="agent"><span class="avatar ${t.model==="pro"?"pro":""}">${icon(["flash","pro"].includes(t.model)?t.model:"bot")}</span>${esc(nameOf(t))}</span>`;
const code = id => 'OC-'+String(id).padStart(3,'0');
const stamp = ms => new Date(ms).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'});
const lanes = {queued:'Queued', running:'In progress', review:'Review', done:'Done'};
const empty = {queued:'No tasks queued',running:'No active runs',review:'Nothing waiting for review',done:'No completed tasks'};
const detail=$('#detail'), compose=$('#compose'), form=$('#create');
let tasks=[], historyLog=[], view='board', selected=null, last='', timer, busy=false;
function duration(ms){
 const s=Math.max(0,Math.floor(ms/1000));
 return s<60?s+'s':s<3600?Math.floor(s/60)+'m '+s%60+'s':Math.floor(s/3600)+'h '+Math.floor(s/60)%60+'m';
}
function tag(t){
 if(t.error) return '<span class="tag fail">Run failed</span>';
 if(t.source) return '<span class="tag">OpenCode</span>';
 if(t.state==='running') return '<span class="tag running">Running</span>';
 return `<span class="tag">${icon(t.edit?'edit':'review')}${t.edit?'Edit':'Read only'}</span>`;
}
function card(t){
 const elapsed=t.state==='running'?`<span data-since="${t.started}"></span>`:t.finished&&t.state!=='queued'?duration(t.finished-t.started):'Waiting';
 return `<button class="card" data-id="${t.id}"><span class="line"><span class="code">${code(t.id)}</span>${tag(t)}</span>
 <h3 dir="auto">${esc(t.title)}</h3><span class="project">${icon('folder')}${esc(t.project)}</span>
 <span class="card-foot">${agent(t)}<span class="elapsed">${elapsed}</span></span></button>`;
}
function clocks(){document.querySelectorAll('[data-since]').forEach(n=>n.textContent=duration(Date.now()-Number(n.dataset.since)))}
function render(){
 const query=$('#query').value.trim().toLowerCase(), project=$('#project').value, model=$('#agent').value;
 const filtered=tasks.filter(t=>(!project||t.project===project)&&(!model||t.model===model)&&
 [code(t.id),t.title,t.project,nameOf(t),t.notes].join(' ').toLowerCase().includes(query));
 $('#reset').hidden=!(query||project||model);
 const count=filtered.length,n=filtered.filter(t=>t.state==='running').length;
 $('#stats').textContent=`${count} task${count===1?'':'s'} · ${n} running · ${filtered.filter(t=>t.state==='review').length} to review`;
 $('#page').textContent=view==='board'?'Task board':'Activity';
 for(const tab of ['board','activity']) $('#'+tab).classList.toggle('active',view===tab);
 $('#columns').hidden=view!=='board'; $('#feed').hidden=view!=='activity';
 if(view==='board'){
  $('#columns').innerHTML=Object.entries(lanes).map(([key,label])=>{
   const list=filtered.filter(t=>t.state===key);
   const button=key==='queued'?`<button data-new aria-label="Queue a task">${icon('plus')}</button>`:'';
   return `<section class="lane ${key}"><div class="lane-title">${icon(key)}${label}<span class="count">${list.length}</span>${button}</div>
    ${list.map(card).join('')||`<div class="empty">${icon(key)}${empty[key]}${key==='queued'?'<button data-new>+ Add task</button>':''}</div>`}</section>`;
  }).join('');
  clocks();
 }else{
  const map=new Map(filtered.map(t=>[t.id,t]));
  $('#feed').innerHTML=historyLog.filter(h=>map.has(h.task)).map(h=>`<button class="row" data-id="${h.task}">
  <span class="code">${code(h.task)}</span><div>${esc(map.get(h.task).title)}<small>${esc(h.message)}</small></div><time>${stamp(h.stamp)}</time></button>`).join('')||'<div class="empty">No activity to show</div>';
 }
}
function openCard(id){
 const t=tasks.find(t=>t.id===id);
 if(!t){detail.close();return}
 selected=id;
 if(location.hash!=='#'+code(id))window.history.replaceState(null,'','#'+code(id));
 const move=(state,label,style='secondary')=>`<button data-move="${state}" class="${style}">${label}</button>`;
 let actions='';
 if(t.state==='queued') actions=move('archived','Archive')+'<button id="copy" class="primary">'+icon('copy')+'Copy Codex prompt</button>';
 if(t.state==='review') actions=(t.source?'':move('queued','Requeue'))+(t.error&&!t.source?'':move('done','Mark done','primary'));
 if(t.state==='done') actions=move('review','Reopen');
 detail.innerHTML=`<div class="line"><span class="code">${code(t.id)} · ${lanes[t.state]}</span><button class="close" aria-label="Close">${icon('close')}</button></div>
 <h2 dir="auto">${esc(t.title)}</h2><span class="project">${icon('folder')}${esc(t.project)}</span>
 <div class="line">${agent(t)}${tag(t)}</div>
 ${t.notes?`<p dir="auto">${esc(t.notes)}</p>`:''}
 ${t.state==='queued'?'<p class="hint">Paste the prompt in Codex in the correct workspace to start this task. It will use your DeepSeek account.</p>':''}
 ${t.error?`<p class="hint">${esc(t.error)}</p>`:''}
 <h3>Task history</h3>${historyLog.filter(h=>h.task===id).map(h=>`<div class="event">${esc(h.message)}<small>${stamp(h.stamp)}</small></div>`).join('')}
 <div class="actions">${actions}</div>`;
 if(!detail.open)detail.showModal();
 const button=$('#copy');
 if(button)button.onclick=async()=>{
  const prompt=`$opencode run queued task ${code(t.id)} with ${t.model} in the current workspace. Confirm the workspace matches the card. ${t.edit?'Allow edits within the task scope.':'Read only.'} Verify the result and update the board.`;
  try{await navigator.clipboard.writeText(prompt);button.textContent='Copied'}catch{window.prompt('Copy this prompt',prompt)}
 };
}
function notify(text){
 const toast=$('#toast');toast.hidden=false;toast.textContent=text;
 clearTimeout(timer);timer=setTimeout(()=>toast.hidden=true,3500);
}
async function refresh(){
 const response=await fetch('/api/board');
 if(!response.ok)throw Error('Could not load board');
 const raw=await response.text();
 if(raw!==last){
  const data=JSON.parse(raw);last=raw;tasks=data.tasks;historyLog=data.history;
  const extraModels=[...new Set(tasks.map(t=>t.model))].filter(m=>!['flash','pro'].includes(m));
  const models=$('#agent'), prev=models.value;
  while(models.options.length>3)models.remove(3);
  for(const m of extraModels)models.add(new Option(m,m));
  if([...models.options].some(o=>o.value===prev))models.value=prev;
  const projects=[...new Set(tasks.map(t=>t.project))].sort();
  const select=$('#project'), current=select.value;
  $('#projects').innerHTML=projects.map(p=>`<option value="${esc(p)}"></option>`).join('');
  select.replaceChildren(new Option('All projects',''),...projects.map(p=>new Option(p,p)));
  if(projects.includes(current))select.value=current;
  render();
  if(detail.open)openCard(selected);
  else if(location.hash.match(/^#OC-[0-9]+$/))openCard(Number(location.hash.slice(4)));
 }
 $('#live').textContent='Live';$('#live').classList.remove('off');
}
async function poll(){
 try{if(!busy)await refresh()}catch{$('#live').textContent='Offline';$('#live').classList.add('off')}
 setTimeout(poll,1600);
}
async function post(path,data,modal){
 if(busy)return;
 busy=true;
 try{
  const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const result=await r.json();
  if(!r.ok)throw Error(result.error||'Request failed');
  if(modal===detail)window.history.replaceState(null,'','/');
  modal.close();
  if(path==='tasks'){form.reset();view='board';reset()}
  await refresh();notify(code(result.id)+(path==='tasks'?' added to queue':' updated'));
 }catch(e){window.alert(e.message)}finally{busy=false}
}
function reset(){for(const id of ['#query','#project','#agent'])$(id).value='';render()}
form.onsubmit=e=>{
 e.preventDefault();
 const {title,project,notes,model,access}=Object.fromEntries(new FormData(form));
 post('tasks',{title,project,notes,model,edit:access==='edit'},compose);
};
document.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.matches('.close')) b.closest('dialog').close();
 if(b.matches('#add,[data-new]')){
  form.elements.project.value=$('#project').value||form.elements.project.value;
  if(['flash','pro'].includes($('#agent').value))form.elements.model.value=$('#agent').value;
  compose.showModal();
 }
 if(b.dataset.id)openCard(Number(b.dataset.id));
 if(b.dataset.move)post('move',{id:selected,state:b.dataset.move},detail);
 if(b.matches('nav button')){view=b.id;render()}
});
for(const id of ['#query','#project','#agent'])$(id).oninput=render;
$('#reset').onclick=reset;
document.addEventListener('keydown',e=>{
 if(e.key==='/'&&!detail.open&&!compose.open&&document.activeElement!==$('#query')){e.preventDefault();$('#query').focus()}
});
detail.onclose=()=>{if(!detail.open)window.history.replaceState(null,'','/')};
window.onhashchange=()=>{
 if(location.hash.match(/^#OC-[0-9]+$/))openCard(Number(location.hash.slice(4)));
 else detail.close();
};
setInterval(clocks,1000);poll();
