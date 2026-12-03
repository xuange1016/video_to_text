'use strict';

const pagePaths = Object.freeze({home:'/',features:'/features',workflow:'/workflow',help:'/help',privacy:'/privacy',extract:'/workspace',download:'/downloads',queue:'/tasks',history:'/history',settings:'/settings'});
const pageNames = Object.freeze({home:'片语 Pianyu · 视频内容工作台',features:'产品能力',workflow:'使用流程',help:'使用帮助',privacy:'隐私与数据',extract:'文案提取',download:'视频下载',queue:'任务队列',history:'任务记录',settings:'设置',notfound:'页面不存在'});
const pageDescriptions=Object.freeze({home:'从视频链接和本地音视频提取文稿、保留时间轴，导出文字、字幕与视频。',features:'了解片语的文案提取、批量队列、字幕导出与视频下载能力。',workflow:'从导入、确认、处理到导出，了解片语完整的音视频内容整理流程。',help:'片语的素材支持范围、操作说明、任务恢复与常见问题。',privacy:'了解片语如何保存、隔离和清理你的任务与文件。',extract:'批量导入视频链接、本地音视频与文件夹，提取简体文稿和时间轴字幕。',download:'选择清晰度，批量保存抖音与 B站公开可访问视频。',queue:'管理等待与运行任务，修改配置、取消、启动或重试。',history:'查看历史任务，打开文稿、时间轴与视频结果，下载导出文件。',settings:'设置默认模型、格式、处理偏好，管理模型与个人临时空间。',notfound:'当前页面不存在，可以返回片语首页或工作台。'});

function pathForPage(page) {
  if(/^result\/\d+$/.test(page))return '/results/'+page.split('/')[1];
  return pagePaths[page] || '/';
}
function pageForPath(pathname) {
  const path=pathname.replace(/\/$/,'')||'/';
  if(/^\/results\/[1-9]\d*$/.test(path))return 'result/'+path.split('/')[2];
  return Object.keys(pagePaths).find(key=>pagePaths[key]===path)||'notfound';
}
function migrateLegacyRoute() {
  const old=location.hash.slice(1);
  if(old in pagePaths||/^result\/[1-9]\d*$/.test(old)){
    history.replaceState({},'',pathForPage(old));
  }
}
function navigate(page, replace=false) {
  const path=pathForPage(page);
  const entry={page,back:state.back};
  if(replace)history.replaceState(entry,'',path);
  else if(location.pathname!==path||location.search)history.pushState(entry,'',path);
  state.selection.clear();
  render();
  window.scrollTo({top:0,behavior:'instant'});
  $('#main').focus({preventScroll:true});
}
function routeClick(event) {
  if(event.defaultPrevented||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;
  const link=event.target.closest('a[href]');
  if(!link||link.target||link.hasAttribute('download')||link.classList.contains('skip-link'))return;
  const url=new URL(link.href,location.href);
  if(url.origin!==location.origin||url.hash)return;
  const page=pageForPath(url.pathname);
  if(page==='notfound')return;
  event.preventDefault();
  navigate(page);
}
function appearance() {
  try{return localStorage.getItem('pianyu-appearance')||'auto';}catch(_){return 'auto';}
}
function applyAppearance() {
  const selected=appearance();
  const marketing=['home','features','workflow','help','privacy','notfound'].includes(state.page);
  const dark=selected==='dark'||(selected==='auto'&&marketing);
  document.documentElement.dataset.theme=dark?'dark':'light';
  const button=document.querySelector('[data-action="theme"]');
  if(button){button.setAttribute('aria-label',dark?'切换到浅色模式':'切换到深色模式');button.setAttribute('title',dark?'切换到浅色模式':'切换到深色模式');button.innerHTML=icon(dark?'sun':'moon');}
}
function toggleAppearance() {
  const next=document.documentElement.dataset.theme==='dark'?'light':'dark';
  try{localStorage.setItem('pianyu-appearance',next);}catch(_){}
  applyAppearance();
}
