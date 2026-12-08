import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles/globals.css';
import './styles/scrollbar.css';
import { installShowcaseWriteGuard } from './lib/showcase-write-guard';

installShowcaseWriteGuard();

// 首幀渲染後透過同源腳本啟用非阻塞字體（0 阻塞首屏 FCP 且 100% 符合嚴格 CSP script-src 'self'）
const fontLink = document.getElementById('catos-google-fonts') as HTMLLinkElement | null;
if (fontLink && fontLink.media === 'print') {
  requestAnimationFrame(() => {
    fontLink.media = 'all';
  });
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
