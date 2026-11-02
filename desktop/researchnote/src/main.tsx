import React from 'react';
import { createRoot } from 'react-dom/client';
import AppErrorBoundary from './components/AppErrorBoundary';
import ResearchWorkbenchApp from './app-v2/ResearchWorkbenchApp';
import './workbench/fonts.css';
import './styles.css';

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <AppErrorBoundary>
      <ResearchWorkbenchApp />
    </AppErrorBoundary>
  </React.StrictMode>
);
