'use strict';

function productPreview(compact=false) {
  return `<div class="product-preview ${compact?'compact-preview':''}" aria-label="片语工作台预览，使用示例素材与文稿">
    <div class="preview-top"><div class="window-dots" aria-hidden="true"><i></i><i></i><i></i></div><span>片语 / 内容工作台</span><span class="preview-caption">界面预览 · 示例内容</span></div>
    <div class="preview-body"><div class="preview-rail"><img src="/assets/pianyu.svg" width="28" height="28" alt=""><span class="preview-rail-active">${icon('wave')}<span>文案提取</span></span><span>${icon('download')}<span>视频下载</span></span><span>${icon('clock')}<span>任务队列</span></span><span>${icon('folder')}<span>任务记录</span></span><span class="preview-rail-foot">${icon('settings')}<span>设置</span></span></div>
    <div class="preview-content"><div class="preview-heading"><div><strong>把视频，变成可以用的文字。</strong><small>课程分享.mp4 <span>·</span> 本地视频</small></div><span class="preview-format">TXT + SRT</span></div>
    <div class="preview-editor"><div class="preview-media"><div class="media-poster"><span class="poster-corner">PIANYU STUDIO</span><div class="poster-wave" aria-hidden="true">${'<i></i>'.repeat(15)}</div><div class="poster-title">让每一段表达<br>都有迹可循。</div><span class="poster-caption">音视频内容整理</span></div><div class="media-caption">${icon('play')}课程分享.mp4<span>示例素材</span></div><div class="media-track"><span></span></div><div class="media-time"><span>00:12</span><span>00:48</span></div></div>
    <div class="preview-document"><div class="preview-tabs"><span class="selected">完整文稿</span><span>时间轴</span><span class="preview-copy">${icon('copy')}</span></div><div class="preview-transcript"><div class="demo-time">00:00 — 00:08</div><p>好的内容，不应该在看完之后就被遗忘。</p><div class="demo-time">00:08 — 00:24</div><p class="preview-highlight">把视频里的表达整理成文字，<br>让灵感可以查找，观点可以引用。</p><div class="demo-time">00:24 — 00:48</div><p>从一条分享链接，到一份完整文稿。<br>把时间留给更有价值的创作。</p></div><div class="preview-export"><span>${icon('check')}保留文稿与时间码</span><span class="preview-export-button">${icon('download')}导出结果</span></div></div></div>
    </div></div>
  </div>`;
}

function pageCTA(title='让下一段内容，成为你的素材。') {
  return `<section class="closing-cta"><div><h2>${title}</h2><p>当前免费开放，无需注册，打开即可使用。</p></div><a href="/workspace" class="button button-large">开始提取文案 ${icon('arrow')}</a></section>`;
}
function sourceBand(){return `<div class="source-band"><p>连接你的日常素材</p><div><span class="platform-name">抖音 <small>Douyin</small></span><span class="platform-name bilibili-name">bilibili</span><span class="platform-name">YouTube</span><span class="source-format">${icon('play')}本地视频</span><span class="source-format">${icon('wave')}音频文件</span><span class="format-labels">MP4 / MOV / MP3 / WAV</span></div></div>`;}

function renderHome() {
  $('#main').innerHTML=`<section class="landing-hero"><div class="hero-copy"><h1>视频里的好内容，<br><strong>现在，用文字留住。</strong></h1><p class="hero-description">从一条视频链接，到一份可用的文稿。<br>提取文字、保留时间轴，让内容整理成为顺手的事。</p><div class="hero-actions"><a href="/workspace" class="button button-large">免费开始提取 ${icon('arrow')}</a><a href="/features" class="hero-secondary">了解产品能力 ${icon('arrow')}</a></div><div class="hero-assurances"><span>${icon('check')}无需安装</span><span>${icon('check')}支持批量处理</span><span>${icon('check')}TXT / SRT 导出</span></div></div>${productPreview()}</section>${sourceBand()}
    <section class="home-paths"><div><h2>不止提取。<br>是你的内容工作流。</h2><p>从整理素材到导出交付，<br>每一步都在同一个工作空间。</p></div><div class="home-path-list"><a href="/features"><span class="path-number">01</span><div><h3>让分散的素材，有序成文。</h3><p>批量导入、文稿与字幕、独立视频下载。</p></div>${icon('arrow')}</a><a href="/workflow"><span class="path-number">02</span><div><h3>清晰的四步，走完一次整理。</h3><p>添加素材、确认任务、处理、导出。</p></div>${icon('arrow')}</a><a href="/help"><span class="path-number">03</span><div><h3>第一次用？从这里开始。</h3><p>支持范围、操作说明与常见问题。</p></div>${icon('arrow')}</a></div></section>${pageCTA()}`;
}

function renderFeatures() {
  $('#main').innerHTML=`<div class="document-heading feature-heading"><h1>视频内容整理，<br><strong>有一套顺手的工具。</strong></h1><p>不论是一条口播，还是一批课程。<br>把导入、处理、阅读和导出，放进同一个工作流。</p><a href="/workspace" class="button">体验文案提取 ${icon('arrow')}</a></div>
  <section class="feature-story"><div class="story-copy"><span class="story-number">01 / IMPORT</span><h2>链接、文件、文件夹。<br>素材一起进来。</h2><p>粘贴抖音、B 站或 YouTube 链接或整段分享文字，也可以上传本地音视频和文件夹。解析后核对来源，勾选需要处理的素材。</p><a href="/workspace" class="feature-link">添加第一批素材 ${icon('arrow')}</a></div><div class="import-demo"><div class="demo-input">${icon('link')}粘贴视频链接或分享文字<span>↵</span></div><div class="demo-file">${icon('play')}<span><strong>产品分享.mp4</strong><small>本地视频 · 示例素材</small></span>${icon('check')}</div><div class="demo-file">${icon('wave')}<span><strong>访谈录音.m4a</strong><small>本地音频 · 示例素材</small></span>${icon('check')}</div><div class="demo-file">${icon('folder')}<span><strong>课程素材 /</strong><small>支持选择整个文件夹</small></span>${icon('check')}</div><p>支持的导入形式示意</p></div></section>
  <section class="feature-story text-story"><div class="story-copy"><span class="story-number">02 / TRANSCRIPT</span><h2>读完整文稿。<br>也看清每个时间点。</h2><p>优先读取可用中文字幕；没有合适字幕时，使用语音模型转写为简体中文。文稿与时间轴各有视图，TXT 与 SRT 按需导出。</p><a href="/workflow" class="feature-link">了解完整处理流程 ${icon('arrow')}</a></div><div class="timeline-demo"><div class="demo-document-head">${icon('file')}时间轴预览<span>示例文稿</span></div><div><time>00:00 → 00:08</time><p>好的内容，不应该在看完之后就被遗忘。</p></div><div class="selected"><time>00:08 → 00:24</time><p>把视频里的表达整理成文字，让灵感可以查找，观点可以引用。</p></div><div><time>00:24 → 00:48</time><p>从一条分享链接，到一份完整文稿。</p></div></div></section>
  <section class="feature-story"><div class="story-copy"><span class="story-number">03 / WORKSPACE</span><h2>每一个任务，<br>都有自己的位置。</h2><p>立即处理或先放入等待队列，按任务修改设置、取消和重试。完成的文稿、字幕和视频集中保存在记录中，支持单独下载与批量打包。</p><a href="/tasks" class="feature-link">打开任务队列 ${icon('arrow')}</a></div><div class="queue-demo"><div class="demo-document-head">${icon('clock')}任务队列<span>状态示意</span></div><div><span class="demo-status complete"></span><span><strong>产品分享.mp4</strong><small>TXT + SRT · small</small></span><em>已完成</em></div><div><span class="demo-status working"></span><span><strong>访谈录音.m4a</strong><small>语音转写</small></span><em>处理中</em></div><div><span class="demo-status waiting"></span><span><strong>课程片段.mp4</strong><small>等待手动启动</small></span><em>待启动</em></div></div></section>
  <section class="download-feature"><div class="download-glyph">${icon('download')}</div><div><h2>需要原视频？也能一起保存。</h2><p>可保存 MP4 视频、MP3 音频或 SRT 平台字幕。<br>视频可选择最高 720p、最高 1080p 或最佳可用画质。</p></div><a href="/downloads" class="button secondary">打开视频下载 ${icon('arrow')}</a></section>${pageCTA()}`;
}

function renderWorkflow() {
  const steps=[
    ['添加素材','把想整理的内容，交给片语。','粘贴公开可访问的视频链接，或上传本地音视频；文件夹中的素材也可以一次添加。','支持抖音、B 站和 YouTube 公开链接；支持常用音视频格式。','/workspace','开始添加素材','link'],
    ['确认任务','先看清，再开始。','点击解析素材，核对标题与来源，再勾选需要处理的条目。选择语音模型、导出格式和结果文件夹。','修改素材后请重新解析。你可以立即处理，也可以先加入等待队列。','/tasks','查看任务队列','check'],
    ['查看结果','从进度，到一份完整文稿。','任务在服务端执行，可在队列查看状态。完成后打开结果，阅读全文、查看时间轴；视频下载任务可直接播放。','姓名、数字与专业术语，建议对照原素材校对。','/history','打开任务记录','file'],
    ['导出使用','把内容带回你的工作流。','复制完整文稿，下载 TXT 与 SRT，或将多项结果按标题打包。需要视频时，在视频下载页面单独添加任务。',`连续 ${limits().retentionDays} 天未访问后清理空间，请及时下载需要保留的结果。`,'/downloads','了解视频下载','download']
  ];
  $('#main').innerHTML=`<div class="document-heading workflow-heading"><h1>从一段视频，<br><strong>到下一次创作。</strong></h1><p>四个步骤，完成一次音视频内容整理。<br>每一步有明确操作，每一份结果有处可查。</p></div><div class="workflow-layout"><aside class="workflow-overview"><h2>你的整理路线</h2><ol>${steps.map((s,i)=>`<li><span>0${i+1}</span>${s[0]}</li>`).join('')}</ol><p>无需注册，也无需安装。<br>建议先用一段清晰口播体验。</p><a href="/workspace" class="button">进入工作台 ${icon('arrow')}</a></aside><ol class="workflow-detail">${steps.map((s,i)=>`<li><div class="workflow-step-icon">${icon(s[6])}</div><div><span class="story-number">0${i+1} / ${s[0]}</span><h2>${s[1]}</h2><p>${s[2]}</p><div class="workflow-tip">${icon('info')}<span>${s[3]}</span></div><a href="${s[4]}" class="feature-link">${s[5]} ${icon('arrow')}</a></div></li>`).join('')}</ol></div>${pageCTA('准备好了，就从一段视频开始。')}`;
}

function faqMarkup(full=false) {
  const questions=[
    ['目前需要付费或注册吗？','当前免费开放，无需注册。直接进入工作台即可导入素材和创建任务。你的任务通过当前浏览器的独立会话保存。'],
    ['可以处理哪些视频和音频？',`支持抖音、B 站和 YouTube 公开可访问视频链接，以及 MP4、MOV、MP3、WAV 等本地音视频。每批最多 ${limits().batchSize} 条，每条最长 ${limits().duration/60} 分钟；每批上传文件总大小不超过 ${limits().fileMb} MB。`],
    ['提取的是视频里的讲话，还是标题和简介？','提取视频中的讲话内容。系统优先读取可用中文字幕，没有合适字幕时使用语音模型转写，结果统一转换为简体中文。'],
    ['任务开始后，可以关闭页面吗？','已提交的任务在服务端继续处理。使用同一浏览器重新打开网站，可以在任务队列和记录中查看；不要清除本站 Cookie。尚未上传完成的文件需要保持页面打开。'],
    ['为什么有些链接无法解析或提取？','私密、已删除、需要登录、会员或受地区与平台访问限制的视频可能无法获取。可以重试，或上传你有权处理的本地文件。重要姓名、数字和专业词请在导出后校对。'],
    ['文件和结果会保留多久？',`连续 ${limits().retentionDays} 天未访问后，系统会清理该浏览器空间内的任务与文件。请及时下载结果；也可以在设置中主动清理自己的空间。`]
  ];
  return questions.slice(0,full?6:4).map(([question,answer])=>`<details class="faq-item"><summary>${question}<span aria-hidden="true">+</span></summary><p>${answer}</p></details>`).join('');
}
function renderHelp(privacy=false) {
  if(privacy){
    $('#main').innerHTML=`<div class="document-heading"><h1>你的内容，<br><strong>你来掌握。</strong></h1><p>了解片语如何保存、隔离和清理你的数据。</p></div><article class="policy-content"><h2>你的工作空间</h2><p>片语当前使用匿名浏览器会话。通过 HttpOnly Cookie 识别你的工作空间，不要求注册账号。其他访客不能通过自己的会话查看你的任务或文件。</p><h2>会保存哪些内容</h2><p>为完成处理，本站会保存上传的音视频、你提交的视频来源、处理设置、任务记录、生成文稿与下载视频。链接获取会连接对应平台，语音识别使用本站运行的模型。</p><h2>保留与删除</h2><p>连续 ${limits().retentionDays} 天未访问后，系统会清理该浏览器空间的任务与文件。请及时下载需要保留的结果。你可以在工作台的设置页主动清理自己的任务和临时文件；运行、等待、上传或下载中的操作需要先结束。</p><h2>浏览器数据</h2><p>输入草稿保存在浏览器本地。清除本站 Cookie、使用无痕窗口或更换浏览器后，将无法访问原来的匿名工作空间。请妥善保留已下载的结果。</p><h2>内容使用</h2><p>请仅提交你有权处理的素材。语音识别可能出现错误，姓名、数字、专业词与重要表述应由你对照原素材核对。</p><a href="/settings" class="button secondary">管理我的数据 ${icon('arrow')}</a></article>`;
    return;
  }
  $('#main').innerHTML=`<div class="document-heading"><h1>开始使用，<br><strong>其实很简单。</strong></h1><p>你可能想了解的问题，我们整理在这里。</p></div><div class="help-layout"><aside class="help-start"><h2>第一次使用片语？</h2><p>建议先添加一段清晰口播，体验文稿与字幕的完整处理流程。</p><a href="/workflow" class="button secondary">查看使用流程 ${icon('arrow')}</a><div class="help-support"><h3>还有其他问题？</h3><p>通过项目反馈页描述问题与操作步骤，请避免提交私人文件与敏感信息。</p><a class="feature-link" href="https://github.com/xuange1016/video_to_text/issues" target="_blank" rel="noopener">提交问题反馈 ${icon('arrow')}</a><a class="feature-link" href="/privacy">了解隐私与数据 ${icon('arrow')}</a></div></aside><div class="help-questions">${faqMarkup(true)}<div class="help-note"><h3>导出格式如何选择？</h3><p>TXT 适合阅读、复制和继续整理；SRT 带有时间码，可用于字幕工作流。选择 TXT + SRT 可以同时保留两种格式。下载页可保存 MP4、MP3 或平台 SRT，支持单独下载或批量打包。</p></div></div></div>${pageCTA()}`;
}
function renderNotFound(){ $('#main').innerHTML=`<section class="not-found"><span>404</span><h1>这个页面，没有找到。</h1><p>地址可能有误，或页面已经移走。</p><div class="button-row"><a href="/" class="button">返回首页 ${icon('arrow')}</a><a href="/workspace" class="button secondary">进入工作台</a></div></section>`; }
