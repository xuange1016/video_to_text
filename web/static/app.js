'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon = name => `<svg class="icon" aria-hidden="true"><use href="/assets/icons.svg#${name}"></use></svg>`;
const activeStatuses = new Set(['queued','subtitle','audio','model','loading','transcribing','media','downloading','muxing','saving']);
const retryStatuses = new Set(['failed','interrupted','cancelled','save_pending']);
const stateLabels = {waiting:'待启动',queued:'等待处理',subtitle:'获取平台字幕',audio:'获取音频',model:'下载模型',loading:'加载模型',transcribing:'语音转写',media:'获取视频信息',downloading:'下载视频',muxing:'整理媒体文件',saving:'保存文件',done:'已完成',failed:'失败',interrupted:'已中断',cancelled:'已取消',save_pending:'待保存'};
const extensions = new Set('mp4 mov mkv avi flv wmv m4v webm ts mp3 m4a wav aac flac ogg opus wma'.split(' '));
const emptyDraft = () => ({text:'',files:[],items:[],checked:[],stamp:'',duplicates:0,mode:'links',model:'small',format:'both',quality:'720',downloadMode:'video',folder:'片语导出',busy:false,uploading:false,submitting:false,parseProgress:null,error:''});
let stored = {};
try { stored = JSON.parse(localStorage.getItem('pianyu-drafts-v1') || '{}'); } catch (_) { /* Private browsing can disable storage. */ }
const drafts = {transcribe:{...emptyDraft(),...stored.transcribe,busy:false,uploading:false,submitting:false,parseProgress:null,error:''},download:{...emptyDraft(),...stored.download,busy:false,uploading:false,submitting:false,parseProgress:null,error:''}};
const state = {server:null,page:'home',selection:new Set(),editor:null,detail:null,detailTab:'text',back:'history',search:'',filter:'all',polling:false,offline:false};
const controllers = {};
const parseRuns = {};
let toastTimer;

function toast(message) {
  const element = $('#toast'); element.textContent = message; element.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { element.hidden = true; }, 4200);
}
function persist() {
  try { localStorage.setItem('pianyu-drafts-v1', JSON.stringify(Object.fromEntries(Object.entries(drafts).map(([k,v])=>[k,{...v,busy:false,uploading:false,submitting:false,parseProgress:null,error:''}])))); } catch (_) { /* Work remains usable without browser storage. */ }
}
function stamp(draft) { return JSON.stringify([draft.text.trim(),draft.files.map(f=>f.id)]); }
function currentKind() { return state.page === 'download' ? 'download' : 'transcribe'; }
function duration(value) {
  if (!Number.isFinite(value)) return '时长待确认';
  const seconds = Math.max(0, Math.round(value));
  return seconds >= 3600 ? `${Math.floor(seconds/3600)}:${String(Math.floor(seconds/60)%60).padStart(2,'0')}:${String(seconds%60).padStart(2,'0')}` : `${Math.floor(seconds/60)}:${String(seconds%60).padStart(2,'0')}`;
}
function bytes(value) { return value >= 1024**2 ? `${(value/1024**2).toFixed(1)} MB` : `${Math.ceil(value/1024)} KB`; }
function date(value) { return new Date(value).toLocaleString('zh-CN',{month:'long',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false}); }
async function api(path, options={}) {
  const headers = {'X-Pianyu-Request':'1',...options.headers};
  if (options.body && !(options.body instanceof FormData)) { headers['Content-Type']='application/json'; options.body=JSON.stringify(options.body); }
  const response = await fetch(`/api${path}`, {...options,headers,credentials:'same-origin'});
  if (!response.ok) { let message='操作失败，请稍后重试。'; try { const body=await response.json(); if (typeof body.detail==='string') message=body.detail; } catch (_) { if(response.status===413) message='上传内容太大，请减少文件后重试。'; } throw new Error(message); }
  return options.blob ? response.blob() : response.json();
}
function settings() { return state.server?.settings || {model:'small',format:'both',quality:'720',folder:'片语导出',parallelism:1,reducedMotion:false}; }
function limits() { return state.server?.limits || {fileMb:100,duration:1800,batchSize:20,retentionDays:7,parallel:1}; }
function collectionLimit() { return limits().collectionSize || limits().maxJobs || 200; }
function usableMaterial(item) { return Boolean(item.token) && !item.error && item.usable !== false; }
function collectionItems(draft) { return draft.items.filter(item=>Boolean(item.collection_key)&&usableMaterial(item)); }
function collectionLabel(item) {
  if(!item.collection_key)return '';
  const index=Number(item.collection_index);
  return [item.collection_title||'合集',Number.isInteger(index)&&index>0?`第 ${index} 项`:''].filter(Boolean).join(' · ');
}
function parsingText(progress) {
  if(!progress)return '正在读取链接和合集信息…';
  const loaded=Math.max(0,Number(progress.loaded)||0),total=Number(progress.total);
  if(progress.title||loaded>0||Number.isFinite(total)&&total>0)return `正在解析合集 · 已读取 ${loaded}${Number.isFinite(total)&&total>0?' / '+total:''} 条`;
  return progress.message||'正在读取链接和合集信息…';
}
function updateParsingProgress(kind) {
  if(currentKind()!==kind||!['extract','download'].includes(state.page)||!drafts[kind].busy)return;
  const progress=drafts[kind].parseProgress, label=$('#parse-message'),caption=$('#parse-caption'),meter=$('#parse-meter');
  if(label)label.textContent=parsingText(progress);
  if(caption){caption.textContent=progress?.title||'';caption.hidden=!progress?.title;}
  if(meter){const loaded=Number(progress?.loaded),total=Number(progress?.total);if(Number.isFinite(total)&&total>0){meter.max=Math.max(total,loaded||0);meter.value=Math.max(0,loaded||0);}else{meter.max=1;meter.removeAttribute('value');}}
}
function stopParseProgress(kind,run) {
  run.active=false;clearTimeout(run.timer);run.request?.abort();
  if(parseRuns[kind]===run)delete parseRuns[kind];
}
async function pollParseProgress(kind,run) {
  if(!run.active||parseRuns[kind]!==run)return;
  const request=new AbortController();run.request=request;
  try{
    if(!document.hidden){
      const progress=await api('/resolve/progress',{signal:request.signal});
      if(run.active&&parseRuns[kind]===run&&progress.active&&progress.kind===kind){drafts[kind].parseProgress=progress;updateParsingProgress(kind);}
    }
  }catch(_){ /* A progress request must not fail or restart the actual parse. */ }
  finally{if(run.request===request)run.request=null;if(run.active&&parseRuns[kind]===run)run.timer=setTimeout(()=>pollParseProgress(kind,run),1200);}
}
const jobById = id => state.server?.jobs.find(row=>row.id===Number(id));
const fileURL = (id,name,inline=false) => `/api/jobs/${id}/files/${encodeURIComponent(name)}${inline?'?inline=true':''}`;
function optionsSelect(name, value, options, label, extra='') {
  return `<label class="field ${extra}"><span>${label}</span><select data-option="${name}" name="${name}" aria-label="${label}">${options.map(([v,l])=>`<option value="${v}" ${v===value?'selected':''}>${l}</option>`).join('')}</select></label>`;
}
const modelOptions = [['small','快速 · small'],['medium','均衡 · medium']];
const formatOptions = [['both','TXT + SRT'],['txt','TXT · 纯文稿'],['srt','SRT · 时间码']];
const downloadOptions = [['video','视频 · MP4'],['audio','音频 · MP3'],['subtitles','平台字幕 · SRT']];
const downloadFiles = {video:'视频.mp4',audio:'音频.mp3',subtitles:'字幕.srt'};
const qualityOptions = [['720','最高 720p'],['1080','最高 1080p'],['best','最佳可用画质']];
function folderField(value, extra='') { return `<label class="field ${extra}"><span>${icon('folder')}结果文件夹</span><input name="folder" data-option="folder" value="${esc(value)}" maxlength="64" placeholder="片语导出" aria-label="结果文件夹名称"></label>`; }
function privacyNote() { return `任务和文件归当前浏览器会话所有，连续 ${limits().retentionDays} 天未访问后清理。请及时下载。`; }

function render() {
  state.page = pageForPath(location.pathname);
  const marketing=['home','features','workflow','help','privacy','notfound'].includes(state.page);
  document.body.classList.toggle('marketing',marketing);
  document.body.classList.toggle('console',!marketing);
  $('.header-cta').innerHTML=(marketing?'进入工作台':'添加素材')+icon('arrow');
  const activePage=state.page.startsWith('result/')?'history':state.page;
  $$('[data-nav]').forEach(a=>{const on=a.dataset.nav===activePage;a.classList.toggle('active',on);if(on)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});
  document.body.dataset.page=state.page;
  applyAppearance();
  document.body.classList.toggle('reduced-motion',settings().reducedMotion);
  if (!state.server) return;
  state.editor=null;
  document.title = state.page==='home'?pageNames.home:`${pageNames[state.page] || '任务结果'} · 片语`;
  $('meta[name="description"]').content=pageDescriptions[state.page]||'查看任务文稿、时间轴与视频，下载导出文件。';
  if(state.page==='home')renderHome();
  else if(state.page==='features')renderFeatures();
  else if(state.page==='workflow')renderWorkflow();
  else if(state.page==='help'||state.page==='privacy')renderHelp(state.page==='privacy');
  else if(state.page==='notfound')renderNotFound();
  else if (state.page==='extract'||state.page==='download') renderImporter();
  else if(state.page==='queue') renderQueue();
  else if(state.page==='history') renderHistory();
  else if(state.page==='settings') renderSettings();
  else renderResult(Number(state.page.split('/')[1]));
  updateBadge();
}
function guide(download) {
  return `<aside class="support-panel"><h3>${download?'视频下载说明':'文案提取说明'}</h3><p>${download?'选择视频、音频或平台字幕。':'解析素材后确认处理配置，提取完成即可查看和导出。'}</p><ul class="guide-list">
    <li><span class="guide-icon">${icon('link')}</span><div><strong>${download?'支持单视频与合集链接':'支持链接与本地文件'}</strong><p>${download?'支持 YouTube 单视频和 Shorts、抖音 / B 站合集与 B 站分 P。':'导入抖音、B 站单视频或合集链接，也可混合本地音视频。'}</p></div></li>
    <li><span class="guide-icon">${icon(download?'play':'wave')}</span><div><strong>${download?'按需选择视频清晰度':'字幕优先，语音补充'}</strong><p>${download?'720p、1080p 或最佳可用画质，实际以来源为准。':'优先读取可用中文字幕，无字幕时自动进行语音识别。'}</p></div></li>
    <li><span class="guide-icon">${icon('download')}</span><div><strong>${download?'结果支持下载与打包':'文稿与字幕按需导出'}</strong><p>${download?'可下载 MP4、MP3 或 SRT，失败的任务可以单独重试。':'复制完整文稿，导出 TXT、SRT 或按标题打包。'}</p></div></li>
    </ul><div class="side-rule"></div><p>单次输入最多 ${limits().batchSize} 条，合集最多展开 ${collectionLimit()} 条素材；每条最长 ${limits().duration/60} 分钟。${download?'只下载你有权保存的内容。':'首次使用模型需要等待准备。重要文稿请对照原视频校对。'}</p><a class="subtle-link" href="/history">查看之前的任务 ${icon('arrow')}</a></aside>`;
}
function renderImporter() {
  const kind=currentKind(), d=drafts[kind], download=kind==='download';
  $('#main').innerHTML=`<div class="hero"><div><h1>${download?'视频下载':'视频文案提取'}</h1><p>${download?'从公开视频链接保存 MP4、MP3 或平台字幕。':'从分享链接或本地音视频中提取完整文稿，保留时间轴，按需导出。'}</p></div><a class="hero-side" href="/history">${icon('folder')}查看我的任务记录 ${icon('arrow')}</a></div>
    <div class="workspace"><div class="workspace-main"><section class="import-box" aria-label="${download?'导入视频链接':'导入素材'}" id="drop-target">
    <div class="import-box-heading"><div><h2>${download?'添加视频链接':'添加素材'}</h2><p>${download?'支持抖音、B 站和 YouTube 公开可访问的视频':'支持单视频 / 合集链接与本地文件，每次最多输入 '+limits().batchSize+' 条'}</p></div><span class="import-batch-label">${icon('link')}批量处理</span></div><div class="source-tabs" role="tablist" aria-label="素材导入方式"><button role="tab" aria-selected="${d.mode==='links'||download}" data-action="mode" data-mode="links" class="${d.mode==='links'||download?'active':''}">${icon('link')}链接与分享文字</button>${!download?`<button role="tab" aria-selected="${d.mode==='files'}" data-action="mode" data-mode="files" class="${d.mode==='files'?'active':''}">${icon('upload')}本地文件 / 文件夹</button>`:''}</div>
    ${d.mode==='files'&&!download?`<div class="dropzone"><span>${icon('upload')}</span><p>把音视频或整个文件夹拖到这里</p><div class="button-row"><button class="button secondary compact" data-action="choose-files">${icon('file')}选择文件</button><button class="button secondary compact" data-action="choose-folder">${icon('folder')}选择文件夹</button></div><span class="small">MP4、MOV、MP3、WAV 等 · 每批共 ${limits().fileMb} MB 以内</span></div>`:
    `<div class="input-area"><div class="input-label"><label for="source-text">粘贴视频链接或平台分享文字</label><button class="text-btn" data-action="paste">${icon('copy')}粘贴</button></div><textarea id="source-text" class="link-input" aria-label="视频、合集链接或分享文字" placeholder="粘贴抖音、B 站或 YouTube 视频链接，也可粘贴整段分享文字&#10;&#10;抖音和 B 站合集可展开为单独素材。" spellcheck="false">${esc(d.text)}</textarea></div>`}
    ${d.files.length?`<div class="upload-files">${d.files.map((f,i)=>`<div class="upload-file">${icon('file')}<span title="${esc(f.name)}">${esc(f.name)}</span><small>${bytes(f.bytes)}</small><button class="text-btn" aria-label="移除 ${esc(f.name)}" data-action="remove-file" data-index="${i}">${icon('close')}</button></div>`).join('')}</div>`:''}
    ${d.uploading?'<div class="upload-progress"><progress id="upload-meter" max="100"></progress><span id="upload-message">正在上传…</span><button class="text-btn" data-action="cancel-upload">取消</button></div>':''}
    ${d.busy?`<div class="parse-progress" id="parse-progress" role="status" aria-live="polite" aria-atomic="true"><progress id="parse-meter" max="1" aria-label="素材与合集解析进度"></progress><div><strong id="parse-message">${esc(parsingText(d.parseProgress))}</strong><span id="parse-caption" class="parse-caption" ${d.parseProgress?.title?'':'hidden'}>${esc(d.parseProgress?.title||'')}</span></div></div>`:''}
    <div class="input-footer"><div class="source-tags"><span>抖音</span><span>B 站</span><span>YouTube</span>${!download?'<span>本地音视频</span>':''}</div><div class="button-row"><button class="text-btn" data-action="clear" ${d.busy||d.uploading||d.submitting?'disabled':''}>清空</button>${d.busy?'<button class="button secondary" data-action="cancel-parse">停止解析</button>':`<button class="button" id="parse-button" data-action="parse" ${(!d.text.trim()&&!d.files.length)||d.uploading||d.submitting?'disabled':''}>${icon('arrow')}${download?'解析链接':'解析素材'}</button>`}</div></div>
    <input id="files-input" class="file-input" type="file" multiple accept="${[...extensions].map(e=>'.'+e).join(',')}" aria-label="选择音视频文件"><input id="folder-input" class="file-input" type="file" webkitdirectory multiple aria-label="选择素材文件夹">
    </section><p class="import-note">${icon('clock')}<span>${d.busy?'正在读取素材信息，你可以切换页面继续查看任务。':'解析后核对并勾选素材，再选择立即开始或加入队列。'} ${download?'选择要保存的视频、音频或平台字幕。':'链接与已上传文件可以混合提交。'}</span></p>
    ${d.error?`<p class="error-inline" role="alert">${esc(d.error)}</p>`:''}<div id="materials"></div><div id="live-tasks"></div></div>${guide(download)}</div>`;
  renderMaterials();updateTaskPanels();updateParsingProgress(kind);wireDrop();
}
function renderMaterials() {
  const d=drafts[currentKind()], download=currentKind()==='download', target=$('#materials');if(!target)return;
  if(!d.items.length){target.innerHTML='';return;}
  const stale=stamp(d)!==d.stamp, valid=d.items.filter(usableMaterial), count=d.checked.filter(t=>valid.some(i=>i.token===t)).length;
  const collections=collectionItems(d), collectionCount=new Set(collections.map(i=>i.collection_key)).size, blocked=stale||d.busy||d.submitting||d.uploading;
  target.innerHTML=`<section class="material-section"><div class="section-head"><h2>确认素材<span class="count-text">${d.items.length} 条${collectionCount?' · '+collectionCount+' 个合集':''}${d.duplicates?` · 合并 ${d.duplicates} 条重复`:''}</span></h2><span class="small muted" id="selected-materials">已选 ${count} 条</span></div>
    ${stale?'<p class="notice">素材已修改，请重新解析后再提交。之前的勾选会在重新解析后更新。</p>':''}<div class="material-list ${stale?'stale':''}"><div class="material-bar"><label class="check-label"><input type="checkbox" id="select-materials" ${count&&count===valid.length?'checked':''} ${blocked||!valid.length?'disabled':''}>全选可用素材</label><span>${valid.length} 条可用</span></div>${d.items.map(i=>{
      const available=usableMaterial(i), origin=collectionLabel(i), description=i.error||i.unavailableReason||(!available?'素材暂不可用':[i.source,origin].filter(Boolean).join(' · '));
      return `<label class="material-row ${available?'':'invalid'}"><input type="checkbox" data-material="${esc(i.token)}" ${d.checked.includes(i.token)?'checked':''} ${!available||blocked?'disabled':''} aria-label="选择 ${esc(i.title)}"><div><strong title="${esc(i.title)}">${esc(i.title)}</strong><small class="material-origin" title="${esc(description)}">${esc(description)}</small></div>${available?`<span class="duration">${duration(i.duration)}</span>`:''}</label>`;
    }).join('')}</div>
    <div class="batch-options">${download?optionsSelect('downloadMode',d.downloadMode,downloadOptions,'下载内容')+(d.downloadMode==='video'?optionsSelect('quality',d.quality,qualityOptions,'视频清晰度'):''):optionsSelect('model',d.model,modelOptions,'转写模型')+optionsSelect('format',d.format,formatOptions,'导出格式')}${folderField(d.folder)}</div>
    ${collections.length?`<div class="collection-actions"><div><strong>合集批量${download?'下载':'提取'}</strong><p>按上方配置立即处理 ${collections.length} 条可用的合集素材。单条视频保留当前勾选，稍后可另行提交。</p></div><button class="button green" data-action="submit-collections" ${blocked?'disabled':''}>${icon(download?'download':'play')}${d.submitting?'正在提交…':(download?'下载合集素材':'提取合集素材')+'（'+collections.length+' 条）'}</button></div>`:''}
    <div class="batch-actions"><span class="small">${download?(d.downloadMode==='subtitles'?'有可用的平台字幕时才会生成 SRT。':'完成后可播放或下载文件。'):'优先使用平台字幕，中文字幕统一输出简体。'}</span><div class="button-row"><button class="button secondary" data-action="submit" data-start="0" ${!count||blocked?'disabled':''}>加入队列</button><button class="button green" data-action="submit" data-start="1" ${!count||blocked?'disabled':''}>${icon(download?'download':'play')}${d.submitting?'正在提交…':download?'开始下载':'开始提取'}</button></div></div></section>`;
  $('#select-materials').indeterminate=count>0&&count<valid.length;
}
function taskRow(job, selectable=false) {
  const running=activeStatuses.has(job.status), retry=retryStatuses.has(job.status);
  return `<article class="task-row" data-status="${job.status}">${selectable?`<input type="checkbox" data-job="${job.id}" aria-label="选择 ${esc(job.title)}" ${state.selection.has(job.id)?'checked':''} ${state.page==='queue'&&job.status!=='waiting'?'disabled':''}>`:`<div class="task-icon">${icon(job.kind==='download'?'play':'file')}</div>`}<div class="task-info"><button class="task-title" data-action="view" data-id="${job.id}" title="${esc(job.title)}">${esc(job.alias||job.displayTitle||job.title)}</button><div class="task-meta"><span>${esc(job.source)}</span><i class="sep"></i><span>${esc(job.kindLabel)}</span><i class="sep"></i><span>${duration(job.duration)}</span>${job.kind==='download'&&job.downloadMode==='video'?`<i class="sep"></i><span>${job.quality==='best'?'最佳画质':job.quality+'p'}</span>`:''}</div>${running?`<div class="task-progress"><progress max="1" ${job.progress!==null?`value="${job.progress}"`:''} aria-label="${esc(stateLabels[job.status])}进度"></progress><small>${job.progress!==null?Math.floor(job.progress*100)+'%':'处理中'}${job.eta!==null&&job.eta!==undefined?' · 约剩 '+duration(job.eta):''}</small></div>`:''}${job.error?`<p class="task-error">${esc(job.error)}</p>`:''}</div><span class="task-state ${job.status}">${job.stopping?'正在停止':stateLabels[job.status]||job.status}</span><div class="task-actions">${job.status==='waiting'?`<button class="text-btn" data-action="edit-one" data-id="${job.id}">修改</button><button class="text-btn" data-action="job-action" data-command="start" data-id="${job.id}">开始</button><button class="text-btn" data-action="job-action" data-command="remove" data-id="${job.id}" aria-label="移除 ${esc(job.title)}">${icon('trash')}</button>`:running?`<button class="text-btn" data-action="job-action" data-command="cancel" data-id="${job.id}" ${job.stopping?'disabled':''}>取消</button>`:`${job.hasResult?`<button class="text-btn" data-action="view" data-id="${job.id}">查看结果</button>`:''}${retry?`<button class="text-btn" data-action="job-action" data-command="retry" data-id="${job.id}">${job.status==='save_pending'?'补存结果':'重试'}</button>`:''}`}</div></article>`;
}
function updateTaskPanels() {
  const target=$('#live-tasks');if(!target)return;
  const download=state.page==='download';
  const jobs=state.server.jobs.filter(j=>download?j.kind==='download':j.kind==='transcribe').sort((a,b)=>{const rank=j=>activeStatuses.has(j.status)?0:j.status==='waiting'?1:2;return rank(a)-rank(b)||(rank(a)===2?b.id-a.id:a.id-b.id);}).slice(0,download?12:4);
  target.innerHTML=`<section class="task-section"><div class="section-head"><h2>${download?'视频下载任务':'最近的文案任务'}<span class="count-text">${jobs.length?jobs.length+' 条':''}</span></h2><a class="text-btn" href="${download?'/tasks':'/history'}">查看全部 ${icon('arrow')}</a></div>${jobs.length?`<div class="task-list">${jobs.map(j=>taskRow(j)).join('')}</div>`:`<div class="empty-state">${icon(download?'download':'file')}<strong>${download?'下载任务会出现在这里':'下一份文稿，从这里开始'}</strong><p>${download?'解析并勾选链接后，就可以开始下载。':'提交任务后，进度和结果都会为你保留。'}</p></div>`}</section>`;
}
function queueJobs() { return state.server.jobs.filter(j=>j.status==='waiting'||activeStatuses.has(j.status)); }
function selectedIds() { return [...state.selection].filter(id=>state.server.jobs.some(j=>j.id===id&&(state.page==='queue'?j.status==='waiting':true))); }
function selectionToolbar(queue) {
  const selectable=queue?queueJobs().filter(j=>j.status==='waiting'):historyJobs();
  const ids=selectedIds();
  const ready=ids.filter(id=>jobById(id)?.hasResult), retry=ids.filter(id=>retryStatuses.has(jobById(id)?.status));
  return `<div class="list-toolbar"><label class="check-label"><input type="checkbox" id="select-jobs" ${selectable.length&&selectable.every(j=>ids.includes(j.id))?'checked':''} ${!selectable.length?'disabled':''}>${ids.length?'已选 '+ids.length+' 条':queue?'选择等待任务':'选择任务'}</label><div class="selection-actions">${queue?`<button class="text-btn" data-action="edit-many" ${!ids.length?'disabled':''}>批量修改</button><button class="text-btn danger" data-action="job-action" data-command="remove" ${!ids.length?'disabled':''}>移除所选</button>`:`<button class="text-btn" data-action="retry-selected" ${!retry.length?'disabled':''}>重试所选失败项</button><button class="text-btn" data-action="export-selected" ${!ready.length?'disabled':''}>${icon('download')}下载所选结果${ready.length?' ('+ready.length+')':''}</button>`}</div></div>`;
}
function renderQueue() {
  $('#main').innerHTML=`<div class="page-head"><div><h1>任务队列</h1><p>先整理，再开跑。处理中也可以继续添加下一批素材。</p></div><div class="button-row"><button class="button secondary" data-action="job-action" data-command="cancel" ${!state.server.jobs.some(j=>activeStatuses.has(j.status))?'disabled':''}>停止当前任务</button><button class="button green" data-action="job-action" data-command="start" ${!queueJobs().some(j=>j.status==='waiting')?'disabled':''}>${icon('play')}启动全部等待任务</button></div></div><div id="queue-toolbar">${selectionToolbar(true)}</div><div id="inline-editor"></div><div id="queue-jobs"></div><p class="import-note">${icon('clock')}<span>本站同时最多处理 ${limits().parallel} 条任务，排队和任务记录在刷新后仍会保留。</span></p>`;
  renderQueueJobs();
  if(state.pendingEditor){const ids=state.pendingEditor;state.pendingEditor=null;renderEditor(ids);}
}
function renderQueueJobs() {
  const target=$('#queue-jobs');if(!target)return;
  const jobs=queueJobs();
  target.innerHTML=jobs.length?`<div class="task-list">${jobs.map(j=>taskRow(j,true)).join('')}</div>`:`<div class="empty-state">${icon('clock')}<strong>队列里暂时没有任务</strong><p>导入并确认素材后，可以立即处理，也可以先加入等待队列。</p><a class="button secondary" href="/workspace">去添加素材 ${icon('arrow')}</a></div>`;
  if($('#queue-toolbar'))$('#queue-toolbar').innerHTML=selectionToolbar(true);
  const start=$('.page-head [data-command="start"]'),stop=$('.page-head [data-command="cancel"]');
  if(start)start.disabled=!jobs.some(j=>j.status==='waiting');
  if(stop)stop.disabled=!jobs.some(j=>activeStatuses.has(j.status));
}
function historyJobs() {
  return state.server.jobs.filter(j=>(state.filter==='all'||j.kind===state.filter||j.status===state.filter)&&(!state.search||`${j.title} ${j.alias||''} ${j.source}`.toLowerCase().includes(state.search.toLowerCase())));
}
function renderHistory() {
  $('#main').innerHTML=`<div class="page-head"><div><h1>任务记录</h1><p>每一批素材都有迹可循。${privacyNote()}</p></div><a class="button secondary" href="/workspace">${icon('upload')}添加素材</a></div><div class="history-controls"><label class="search-field">${icon('search')}<input id="history-search" value="${esc(state.search)}" placeholder="搜索标题、简称或来源" aria-label="搜索任务记录"></label><select id="history-filter" aria-label="筛选任务"><option value="all">全部任务</option><option value="transcribe">文案提取</option><option value="download">视频下载</option><option value="done">已完成</option><option value="failed">失败</option><option value="save_pending">待保存</option></select></div><div id="history-toolbar">${selectionToolbar(false)}</div><div id="history-jobs"></div>`;
  $('#history-filter').value=state.filter;renderHistoryJobs();
}
function renderHistoryJobs() {
  const target=$('#history-jobs');if(!target)return;
  const jobs=historyJobs();
  const batches=state.server.batches.filter(b=>jobs.some(j=>j.batch===b.id));
  target.innerHTML=batches.length?batches.map(b=>`<section class="batch-group"><div class="batch-heading"><strong>${date(b.created)}</strong><span>${b.total} 条 · ${b.done} 条完成${b.failed?' · '+b.failed+' 条需处理':''}</span></div><div class="task-list">${jobs.filter(j=>j.batch===b.id).map(j=>taskRow(j,true)).join('')}</div></section>`).join(''):`<div class="empty-state">${icon('file')}<strong>${state.server.jobs.length?'没有匹配的任务':'还没有任务记录'}</strong><p>${state.server.jobs.length?'试试更短的关键词，或切换筛选条件。':'完成的文稿和视频，会在这里等你。'}</p></div>`;
  if($('#history-toolbar'))$('#history-toolbar').innerHTML=selectionToolbar(false);
}
function renderEditor(ids) {
  if(!ids.length)return;
  if(state.page!=='queue'){state.pendingEditor=ids;navigate('queue');return;}
  const one=ids.length===1?jobById(ids[0]):null;
  state.editor=ids;
  $('#inline-editor').innerHTML=`<form id="edit-form" class="inline-editor"><h3>${one?'修改等待任务':'批量修改 '+ids.length+' 条等待任务'}</h3><p>${one?'修改只影响这条等待任务。简称不改变导出文件名。':'留空的配置会保留原值，文案和视频任务只更新各自适用的选项。'}</p><div class="editor-fields">${one?`<label class="field alias-field"><span>任务简称</span><input name="alias" value="${esc(one.alias||'')}" maxlength="120" placeholder="使用原始标题"></label>`:''}${folderField(one?.folder||'')}${optionsSelect('model',one?.model||'',[['','保留原值'],...modelOptions],'转写模型')}${optionsSelect('format',one?.format||'',[['','保留原值'],...formatOptions],'导出格式')}${optionsSelect('quality',one?.quality||'',[['','保留原值'],...qualityOptions],'视频清晰度')}</div><div class="button-row"><button class="button green compact" type="submit">保存修改</button><button class="text-btn" type="button" data-action="close-editor">取消</button></div><p class="error-inline" id="edit-error" role="alert"></p></form>`;
  $('#edit-form input').focus();
}
function renderSettings() {
  const s=settings();
  $('#main').innerHTML=`<div class="page-head"><div><h1>设置</h1><p>按自己的习惯整理素材。修改后的默认配置用于新任务。</p></div></div><div class="settings-layout"><div><form id="settings-form"><section class="settings-section"><h2>默认处理方式</h2><p>每一批素材仍可以单独选择模型、格式和结果文件夹。</p><div class="settings-grid">${folderField(s.folder,'wide')}${optionsSelect('model',s.model,modelOptions,'默认转写模型')}${optionsSelect('format',s.format,formatOptions,'默认导出格式')}${optionsSelect('quality',s.quality,qualityOptions,'默认视频清晰度')}${optionsSelect('parallelism',String(s.parallelism),[['1','1 条'],['2','2 条'],['3','3 条']],'个人同时处理数')}</div><p class="import-note">${icon('clock')}<span>个人偏好受全站 ${limits().parallel} 条并发上限约束。small 更省资源；medium 处理通常更慢，首次还需下载约 1.5 GB 模型。</span></p><div class="switch-row"><label><input type="checkbox" name="reducedMotion" ${s.reducedMotion?'checked':''}>减少动态效果</label><button class="button green" type="submit">保存设置</button></div><p class="error-inline" id="settings-error" role="alert"></p></section></form><section class="settings-section"><h2>语音模型</h2><p>优先读取平台字幕；需要语音识别时，模型在本站运行，无需付费语音接口。</p><div id="model-area"></div></section></div><aside class="about-note"><h3>属于你的结果空间</h3><p>结果文件夹用来分组存放导出内容，不是你电脑或服务器的完整路径。完成后可以下载文件，或打包保存到电脑。</p><p class="import-note">${privacyNote()}</p><p class="import-note">请保留当前浏览器的站点数据。清除 Cookie 或更换浏览器后，无法找回原来的匿名任务空间。</p><p class="import-note">上传总大小每批 ${limits().fileMb} MB，每条素材最长 ${limits().duration/60} 分钟，每批最多 ${limits().batchSize} 条。</p><a class="subtle-link" href="https://github.com/xuange1016/video_to_text" target="_blank" rel="noopener">片语源代码 ${icon('arrow')}</a></aside></div>`;
  renderModels();
  const section=document.createElement('section');section.className='settings-section';section.innerHTML='<h2>临时空间</h2><p>先下载需要保留的结果，再清理历史记录、上传文件和导出文件。清理不会影响你电脑上的原始素材或默认设置；有运行或等待任务时不能清理。</p><button class="button secondary" data-action="clear-space">清理我的任务和文件</button>';
  $('#model-area').closest('section').after(section);
}
function renderModels() {
  const target=$('#model-area');if(!target)return;
  const m=state.server.models, download=m.smallDownload;
  target.innerHTML=`<div class="model-row"><div><h3>快速 · small <span class="badge">${m.items.small.ready?'已就绪':'约 480 MB'}</span></h3><p>适合清晰口播与批量初稿，可提前准备。</p></div>${m.items.small.ready?`<span class="muted small">${icon('check')}可以使用</span>`:download.status==='downloading'?`<button class="button secondary compact" data-action="model-cancel" ${!download.canCancel?'disabled':''}>${download.canCancel?'停止下载':'正在准备'}</button>`:'<button class="button secondary compact" data-action="model-download">下载模型</button>'}</div>${download.message?`<div class="model-status"><p>${esc(download.message)}</p>${download.status==='downloading'?`<progress max="1" ${download.progress!==null?`value="${download.progress}"`:''} aria-label="small 模型下载进度"></progress>`:''}</div>`:''}<div class="model-row"><div><h3>均衡 · medium <span class="badge">${m.items.medium.ready?'已就绪':'约 1.5 GB'}</span></h3><p>适合复杂口播，首次使用时自动下载。</p></div><span class="muted small">${m.items.medium.ready?'可以使用':'按需准备'}</span></div>`;
}
function renderDownloadResult(job, result) {
  const {id, downloadMode:mode} = job;
  const filename = downloadFiles[mode];
  const format = filename.split('.').at(-1).toUpperCase();
  const mediaUrl = fileURL(id,filename,true);
  let preview = '';
  if(mode==='video') {
    preview = `<div class="video-wrap"><video controls preload="metadata" playsinline src="${mediaUrl}" aria-label="${esc(job.title)}"></video></div><div class="video-spec"><span>${result.width} × ${result.height}</span><span>${duration(result.duration)}</span><span>${esc(result.video_codec||'')} / ${esc(result.audio_codec||'')}</span></div>`;
  } else if(mode==='audio') {
    preview = `<div class="button-row"><audio controls preload="metadata" src="${mediaUrl}" aria-label="${esc(job.title)}"></audio><span>${duration(result.duration)}</span></div>`;
  }
  return `${preview}<div class="button-row"><a class="button green" href="${fileURL(id,filename)}">${icon('download')}下载 ${format}</a><button class="button secondary" data-action="export-one" data-id="${id}">打包下载</button><span>${bytes(result.bytes||0)}</span></div>`;
}

async function renderResult(id, quiet=false) {
  if(!quiet)$('#main').innerHTML='<div class="boot"><span class="spinner"></span>正在打开任务结果…</div>';
  try {
    const job=await api(`/jobs/${id}`);if(state.page!==`result/${id}`)return;
    const signature=JSON.stringify([job.status,job.result,job.error]);
    if(quiet&&state.detail?.signature===signature)return;
    state.detail={...job,signature};
    const result=job.result, mediaDownload=job.kind==='download', has=!!result;
    $('#main').innerHTML=`<button class="text-btn result-back" data-action="back">${icon('back')}返回${state.back==='queue'?'任务队列':state.back==='download'?'视频下载':'任务记录'}</button><div class="result-heading"><div><h1>${esc(job.title)}</h1><p>${esc(job.source)} · ${duration(job.duration||result?.duration)} · ${has?esc(result.source||job.kindLabel):stateLabels[job.status]}${job.parent_job?' · 语音重转版本':''}</p></div><span class="badge">${stateLabels[job.status]}</span></div>
    ${has&&!mediaDownload?`<div class="result-toolbar"><div class="result-tabs" role="tablist" aria-label="结果显示方式"><button role="tab" aria-selected="${state.detailTab==='text'}" class="${state.detailTab==='text'?'active':''}" data-action="result-tab" data-tab="text">纯文稿</button><button role="tab" aria-selected="${state.detailTab==='timeline'}" class="${state.detailTab==='timeline'?'active':''}" data-action="result-tab" data-tab="timeline">时间轴</button></div><div class="button-row"><button class="button secondary compact" data-action="copy-result">${icon('copy')}复制文稿</button><a class="button secondary compact" href="${fileURL(id,'文案.txt')}">TXT</a><a class="button secondary compact" href="${fileURL(id,'字幕.srt')}">SRT</a><button class="button green compact" data-action="export-one" data-id="${id}">${icon('download')}打包下载</button></div></div><div id="result-text"></div>`:
    has&&mediaDownload?renderDownloadResult(job,result):`<div class="result-error"><h3>${activeStatuses.has(job.status)?'任务还在处理中':job.status==='waiting'?'任务已在等待队列':'这次任务还没有生成结果'}</h3><p>${esc(job.error||'可以返回任务列表查看进度，刷新不会丢失已提交任务。')}</p>${retryStatuses.has(job.status)?`<div class="button-row"><button class="button green" data-action="job-action" data-command="retry" data-id="${id}">重试这条任务</button></div>`:''}</div>`}
    ${has?`<div class="result-foot"><p>${job.status==='save_pending'?esc(job.error):mediaDownload?'':'姓名、数字和专业词可能识别有误，使用前请对照原视频校对。'}</p><div class="button-row">${!mediaDownload&&job.status==='done'?`<button class="text-btn" data-action="job-action" data-command="force_audio" data-id="${id}">${icon('refresh')}用语音重转</button>`:''}${window.showDirectoryPicker?`<button class="text-btn" data-action="save-local" data-id="${id}">${icon('folder')}保存到本地文件夹</button>`:''}</div></div>`:''}
    ${job.status==='save_pending'?`<form id="recover-form" class="inline-editor"><h3>更换文件夹后补存</h3><div class="batch-options">${folderField(job.folder)}</div><button class="button green compact" type="submit">补存已有结果</button></form>`:''}<details class="source-detail"><summary>查看来源与保存信息</summary><p>原始标题：${esc(job.title)}<br>结果文件夹：${esc(job.folder)}<br>来源：${esc(job.locator)}</p></details>`;
    if(has&&!mediaDownload)renderResultText();
  }catch(error){if(!quiet)$('#main').innerHTML=`<div class="empty-state">${icon('file')}<strong>暂时无法打开结果</strong><p>${esc(error.message)}</p><a class="button secondary" href="/history">返回任务记录</a></div>`;}
}
function renderResultText() {
  const target=$('#result-text'),job=state.detail;if(!target||!job?.result)return;
  target.innerHTML=state.detailTab==='text'?`<div class="transcript">${esc(job.text)}</div>`:`<div class="timeline">${job.result.segments.map(s=>`<div class="timeline-row"><time>${duration(s.start)} — ${duration(s.end)}</time><p>${esc(s.text)}</p></div>`).join('')}</div>`;
  $$('.result-tabs button').forEach(b=>{b.classList.toggle('active',b.dataset.tab===state.detailTab);b.setAttribute('aria-selected',b.dataset.tab===state.detailTab);});
}
function updateBadge() {
  if(!state.server)return;
  const count=queueJobs().length,element=$('#queue-count');element.textContent=count;element.hidden=!count;
  $('#privacy-note').textContent=privacyNote();
  if(state.server.site.icp){$('#icp-link').textContent=state.server.site.icp;$('#icp-link').hidden=false;}
}
async function refresh(initial=false) {
  if(state.polling)return;state.polling=true;
  try{
    state.server=await api('/state');state.offline=false;
    if(initial){for(const kind of ['transcribe','download'])if(!stored[kind])Object.assign(drafts[kind],settings());render();}
    else{updateBadge();updateTaskPanels();if(state.page==='queue')renderQueueJobs();if(state.page==='history')renderHistoryJobs();if(state.page==='settings')renderModels();if(state.page.startsWith('result/'))await renderResult(Number(state.page.split('/')[1]),true);}
  }catch(error){if(initial)$('#main').innerHTML=`<div class="empty-state">${icon('refresh')}<strong>暂时连接不上片语</strong><p>${esc(error.message)}</p><button class="button secondary" data-action="reload">重新连接</button></div>`;else if(!state.offline){toast('连接暂时中断，已提交的任务会继续处理。');state.offline=true;}}
  finally{state.polling=false;}
}
async function parse() {
  const kind=currentKind(),d=drafts[kind];if(d.busy||d.uploading||d.submitting)return;
  d.busy=true;d.error='';d.parseProgress=null;controllers[kind]=new AbortController();
  const original=stamp(d),run={active:true,timer:null,request:null};parseRuns[kind]=run;renderImporter();
  run.timer=setTimeout(()=>pollParseProgress(kind,run),1200);
  try{const result=await api('/resolve',{method:'POST',body:{text:d.text,uploads:d.files.map(f=>f.id),kind},signal:controllers[kind].signal});d.items=result.items;d.duplicates=result.duplicates;d.checked=[];d.stamp=original;const collections=collectionItems(d);toast(collections.length?`已展开 ${collections.length} 条合集素材，可直接处理合集或手动勾选。`:`${kind==='download'?'视频链接':'素材'}解析完成，请勾选要处理的项目。`);}
  catch(error){if(error.name!=='AbortError')d.error=error.message;else toast('解析已停止，输入内容已保留。');}
  finally{stopParseProgress(kind,run);d.busy=false;d.parseProgress=null;delete controllers[kind];persist();if(currentKind()===kind&&(state.page==='extract'||state.page==='download'))renderImporter();}
}
async function submitMaterials(kind,collectionsOnly,start) {
  const d=drafts[kind];if(d.submitting||d.busy||d.uploading)return;
  if(stamp(d)!==d.stamp)throw new Error('素材已修改，请先重新解析。');
  const selected=collectionsOnly?collectionItems(d):d.items.filter(i=>usableMaterial(i)&&d.checked.includes(i.token));
  if(!selected.length)throw new Error(collectionsOnly?'没有可处理的合集素材。':'请先勾选可用素材。');
  const tokens=selected.map(i=>i.token),previousChecked=d.checked.slice(),submitted=new Set(tokens);
  if(collectionsOnly)d.checked=[...new Set([...d.checked,...tokens])];
  d.submitting=true;d.error='';if(currentKind()===kind&&['extract','download'].includes(state.page))renderImporter();
  let accepted=false;
  try{
    const result=await api('/jobs',{method:'POST',body:{tokens,kind,model:d.model,format:d.format,quality:d.quality,download_mode:d.downloadMode,folder:d.folder,start}});
    accepted=true;d.checked=d.checked.filter(token=>!submitted.has(token));persist();await refresh();
    toast(`已${start?'开始处理':'加入队列'} ${result.count} 条${collectionsOnly?'合集':''}任务。`);
    if(kind==='transcribe'&&state.page==='extract')navigate('queue');
  }catch(error){if(collectionsOnly&&!accepted)d.checked=previousChecked;throw error;}
  finally{d.submitting=false;persist();if(currentKind()===kind&&['extract','download'].includes(state.page))renderImporter();}
}
async function uploadFiles(files) {
  const d=drafts.transcribe;if(d.uploading||d.submitting)return;
  const usable=files.filter(f=>extensions.has(f.name.split('.').pop().toLowerCase()));
  if(!usable.length){toast('没有找到支持的音视频文件。');return;}
  if(usable.length+d.files.length>limits().batchSize){toast(`每批最多 ${limits().batchSize} 个文件，请减少选择。`);return;}
  if(usable.reduce((n,f)=>n+f.size,0)>limits().fileMb*1024**2){toast(`本次上传总大小不能超过 ${limits().fileMb} MB。`);return;}
  d.uploading=true;d.error='';renderImporter();
  try{
    const form=new FormData();for(const file of usable)form.append('files',file,file.name);
    const result=await new Promise((resolve,reject)=>{const xhr=new XMLHttpRequest();d.uploadAbort=()=>xhr.abort();xhr.open('POST','/api/uploads');xhr.setRequestHeader('X-Pianyu-Request','1');xhr.responseType='json';xhr.upload.onprogress=e=>{if(e.lengthComputable&&$('#upload-meter')){$('#upload-meter').value=e.loaded/e.total*100;$('#upload-message').textContent=e.loaded===e.total?'正在检查音视频…':`上传中 ${Math.round(e.loaded/e.total*100)}%`;}};xhr.onload=()=>xhr.status>=200&&xhr.status<300?resolve(xhr.response):reject(new Error(xhr.response?.detail||'上传失败，请检查文件后重试。'));xhr.onerror=()=>reject(new Error('网络连接中断，请重新上传。'));xhr.onabort=()=>reject(new Error('上传已取消，之前的素材已保留。'));xhr.send(form);});
    const seen=new Set(d.files.map(f=>f.id));d.files.push(...result.files.filter(f=>!seen.has(f.id)&&seen.add(f.id)));toast(`已添加 ${result.files.length} 个文件${usable.length<files.length?'，已跳过非音视频文件':''}。请解析素材。`);
  }catch(error){d.error=error.message;}
  finally{d.uploading=false;delete d.uploadAbort;persist();if(state.page==='extract')renderImporter();}
}
function wireDrop() {
  const target=$('#drop-target');if(!target)return;
  let depth=0;
  target.addEventListener('dragover',e=>{e.preventDefault();});target.addEventListener('dragenter',e=>{e.preventDefault();depth++;target.classList.add('dragging');});target.addEventListener('dragleave',()=>{if(--depth<=0){depth=0;target.classList.remove('dragging');}});
  target.addEventListener('drop',async e=>{e.preventDefault();depth=0;target.classList.remove('dragging');try{if(e.dataTransfer.files.length){if(state.page==='download'){toast('视频下载页接收分享链接，本地文件请到文案提取页导入。');return;}const files=[];async function scan(entry){if(files.length>limits().batchSize)throw new Error(`文件夹中的音视频超过 ${limits().batchSize} 个，请分批选择。`);if(entry.isFile){const file=await new Promise((r,j)=>entry.file(r,j));if(extensions.has(file.name.split('.').pop().toLowerCase()))files.push(file);}else if(entry.isDirectory){const reader=entry.createReader();let chunk;while((chunk=await new Promise((r,j)=>reader.readEntries(r,j))).length)for(const item of chunk)await scan(item);}}const entries=[...e.dataTransfer.items].map(i=>i.webkitGetAsEntry?.()).filter(Boolean);if(entries.length)for(const entry of entries)await scan(entry);else files.push(...e.dataTransfer.files);await uploadFiles(files);}else{const text=e.dataTransfer.getData('text/plain')||e.dataTransfer.getData('text/uri-list');if(text){const d=drafts[currentKind()];d.text=(d.text.trim()?d.text.trim()+'\n':'')+text;d.mode='links';persist();renderImporter();}}}catch(error){toast(error.message);}});
}
async function copyText(text) {
  try{await navigator.clipboard.writeText(text);}catch(_){const input=document.createElement('textarea');input.className='clipboard-helper';input.value=text;document.body.append(input);input.select();const ok=document.execCommand('copy');input.remove();if(!ok)throw new Error('浏览器没有允许复制，请选择文稿文字后手动复制。');}
  toast('文稿已复制。');
}
function saveBlob(blob,name) {const link=document.createElement('a');const url=URL.createObjectURL(blob);link.href=url;link.download=name;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);}
async function exportJobs(ids,button) {if(!ids.length)return;button.disabled=true;try{const blob=await api('/exports',{method:'POST',body:{ids},blob:true});saveBlob(blob,'片语导出.zip');toast('已开始下载，文件按原始标题分组。');}finally{button.disabled=false;}}
async function saveToFolder(id) {const directory=await window.showDirectoryPicker();const job=state.detail;const names=job.kind==='download'?[downloadFiles[job.downloadMode]]:job.format==='both'?['文案.txt','字幕.srt']:job.format==='txt'?['文案.txt']:['字幕.srt'];for(const name of names){const response=await fetch(fileURL(id,name));if(!response.ok)throw new Error('文件读取失败，请重试。');const handle=await directory.getFileHandle(`${job.title.replace(/[<>:"/\\|?*]/g,'_').slice(0,65)}${name.slice(name.lastIndexOf('.'))}`,{create:true});const writer=await handle.createWritable();try{await writer.write(await response.blob());await writer.close();}catch(error){await writer.abort();throw error;}}toast('文件已保存到你选择的文件夹。');}

document.addEventListener('click',async event=>{
  if(event.target.closest('.skip-link')){event.preventDefault();$('#main').focus();return;}
  const button=event.target.closest('[data-action]');if(!button||button.disabled)return;
  const action=button.dataset.action,kind=currentKind(),d=drafts[kind];
  try{
    if(action==='theme')toggleAppearance();
    else if(action==='mode'){d.mode=button.dataset.mode;persist();renderImporter();}
    else if(action==='paste'){try{const text=await navigator.clipboard.readText();if(text){d.text=(d.text.trim()?d.text.trim()+'\n':'')+text;persist();renderImporter();}}catch(_){toast('浏览器未允许读取剪贴板，请在输入框中手动粘贴。');$('#source-text')?.focus();}}
    else if(action==='clear'){d.text='';d.files=[];d.items=[];d.checked=[];d.error='';d.stamp='';persist();renderImporter();}
    else if(action==='choose-files')$('#files-input').click();
    else if(action==='choose-folder')$('#folder-input').click();
    else if(action==='remove-file'){d.files.splice(Number(button.dataset.index),1);persist();renderImporter();}
    else if(action==='parse')await parse();
    else if(action==='cancel-parse')controllers[currentKind()]?.abort();
    else if(action==='cancel-upload')drafts.transcribe.uploadAbort?.();
    else if(action==='submit')await submitMaterials(kind,false,button.dataset.start==='1');
    else if(action==='submit-collections')await submitMaterials(kind,true,true);
    else if(action==='job-action'){const command=button.dataset.command;const ids=button.dataset.id?[Number(button.dataset.id)]:command==='remove'?selectedIds():[];button.disabled=true;const result=await api('/jobs/action',{method:'POST',body:{action:command,ids}});state.selection.clear();await refresh();if(command==='force_audio'){toast('已创建新的语音转写版本，原结果仍然保留。');navigate('queue');}else{toast({start:'已启动等待任务。',cancel:'正在停止，已有结果会保留。',retry:'已重新安排任务。',remove:'已移除等待任务。'}[command]);if(state.page==='queue')renderQueue();}}
    else if(action==='edit-one')renderEditor([Number(button.dataset.id)]);
    else if(action==='edit-many')renderEditor(selectedIds());
    else if(action==='close-editor'){$('#inline-editor').innerHTML='';state.editor=null;}
    else if(action==='view'){state.back=['queue','download','history'].includes(state.page)?state.page:'history';state.detailTab='text';navigate(`result/${button.dataset.id}`);}
    else if(action==='back')navigate(state.back);
    else if(action==='result-tab'){state.detailTab=button.dataset.tab;renderResultText();}
    else if(action==='copy-result')await copyText(state.detail.text);
    else if(action==='export-one')await exportJobs([Number(button.dataset.id)],button);
    else if(action==='export-selected')await exportJobs(selectedIds().filter(id=>jobById(id)?.hasResult),button);
    else if(action==='retry-selected'){await api('/jobs/action',{method:'POST',body:{action:'retry',ids:selectedIds().filter(id=>retryStatuses.has(jobById(id)?.status))}});state.selection.clear();await refresh();toast('已重新安排所选失败任务。');}
    else if(action==='save-local')await saveToFolder(Number(button.dataset.id));
    else if(action==='model-download'||action==='model-cancel'){button.disabled=true;await api(`/models/small/${action==='model-download'?'download':'cancel'}`,{method:'POST'});await refresh();}
    else if(action==='clear-space'){if(!window.confirm('这会删除当前浏览器空间内的全部任务记录、上传文件和导出结果，无法撤销。请先下载需要保留的内容。确定清理吗？'))return;await api('/space/cleanup',{method:'POST'});for(const key of Object.keys(drafts)){const text=drafts[key].text;drafts[key]={...emptyDraft(),...settings(),text};}persist();state.selection.clear();await refresh();renderSettings();toast('任务和临时文件已清理，默认设置和链接草稿已保留。');}
    else if(action==='reload')await refresh(true);
  }catch(error){if(error.name!=='AbortError'){toast(error.message);if(action==='submit'||action==='submit-collections'){d.error=error.message;if(currentKind()===kind&&['extract','download'].includes(state.page))renderImporter();}}}finally{if(button.isConnected)button.disabled=false;}
});
document.addEventListener('input',event=>{
  const element=event.target;
  if(element.id==='source-text'){const d=drafts[currentKind()];d.text=element.value;persist();const button=$('#parse-button');if(button)button.disabled=!d.text.trim()&&!d.files.length;renderMaterials();}
  if(element.id==='history-search'){state.search=element.value;renderHistoryJobs();}
  if(element.dataset.option&&['extract','download'].includes(state.page)){drafts[currentKind()][element.dataset.option]=element.value;persist();}
});
document.addEventListener('change',async event=>{
  const element=event.target,d=drafts[currentKind()];
  if(element.id==='files-input'||element.id==='folder-input')await uploadFiles([...element.files]);
  else if(element.dataset.material){const token=element.dataset.material;d.checked=element.checked?[...new Set([...d.checked,token])]:d.checked.filter(t=>t!==token);persist();renderMaterials();}
  else if(element.id==='select-materials'){d.checked=element.checked?d.items.filter(usableMaterial).map(i=>i.token):[];persist();renderMaterials();}
  else if(element.dataset.job){const id=Number(element.dataset.job);if(element.checked)state.selection.add(id);else state.selection.delete(id);if(state.page==='queue')$('#queue-toolbar').innerHTML=selectionToolbar(true);else $('#history-toolbar').innerHTML=selectionToolbar(false);}
  else if(element.id==='select-jobs'){const rows=state.page==='queue'?queueJobs().filter(j=>j.status==='waiting'):historyJobs();rows.forEach(j=>element.checked?state.selection.add(j.id):state.selection.delete(j.id));if(state.page==='queue')renderQueueJobs();else renderHistoryJobs();}
  else if(element.dataset.option==='downloadMode'&&state.page==='download'){d.downloadMode=element.value;persist();renderMaterials();$('[name=downloadMode]')?.focus();}
  else if(element.id==='history-filter'){state.filter=element.value;renderHistoryJobs();}
});
document.addEventListener('submit',async event=>{
  event.preventDefault();const form=event.target;const data=Object.fromEntries(new FormData(form));
  try{
    if(form.id==='settings-form'){data.parallelism=Number(data.parallelism);data.reducedMotion=form.elements.reducedMotion.checked;await api('/settings',{method:'PUT',body:data});await refresh();for(const draft of Object.values(drafts))if(!draft.text&&!draft.files.length&&!draft.items.length)Object.assign(draft,data);persist();document.body.classList.toggle('reduced-motion',data.reducedMotion);toast('默认设置已保存，新任务会使用这份配置。');}
    else if(form.id==='edit-form'){const result=await api('/jobs',{method:'PATCH',body:{ids:state.editor,...data}});$('#inline-editor').innerHTML='';state.editor=null;state.selection.clear();await refresh();toast(`已修改 ${result.count} 条等待任务。`);}
    else if(form.id==='recover-form'){await api('/jobs/action',{method:'POST',body:{action:'retry',ids:[state.detail.id],folder:data.folder}});await refresh();toast('已安排补存，已有处理结果会继续使用。');}
  }catch(error){const target=form.querySelector('.error-inline');if(target)target.textContent=error.message;else toast(error.message);}
});
document.addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key==='Enter'&&event.target.id==='source-text'){event.preventDefault();parse();}const tab=event.target.closest('.source-tabs [role="tab"]');if(tab&&['ArrowLeft','ArrowRight','Home','End'].includes(event.key)){event.preventDefault();const tabs=$$('.source-tabs [role="tab"]');const index=event.key==='Home'?0:event.key==='End'?tabs.length-1:(tabs.indexOf(tab)+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;tabs[index].click();$('.source-tabs [data-mode="'+tabs[index].dataset.mode+'"]').focus();}});
document.addEventListener('click',routeClick);
window.addEventListener('popstate',event=>{if(event.state?.back)state.back=event.state.back;state.selection.clear();render();window.scrollTo({top:0,behavior:'instant'});});
window.addEventListener('hashchange',()=>{migrateLegacyRoute();render();});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh();});
migrateLegacyRoute();
refresh(true);
setInterval(()=>{if(!document.hidden)refresh();},2500);
