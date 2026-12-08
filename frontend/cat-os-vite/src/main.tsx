import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import './styles/globals.css';
import './styles/scrollbar.css';
import { installShowcaseWriteGuard } from './lib/showcase-write-guard';

installShowcaseWriteGuard();

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
