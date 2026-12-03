'use strict';
try {
  const mode=localStorage.getItem('pianyu-appearance');
  const marketing=['/','/features','/workflow','/help','/privacy'].includes(location.pathname.replace(/\/$/,'')||'/');
  document.documentElement.dataset.theme=mode==='dark'||((!mode||mode==='auto')&&marketing)?'dark':'light';
} catch (_) { /* The application applies its default after loading. */ }
