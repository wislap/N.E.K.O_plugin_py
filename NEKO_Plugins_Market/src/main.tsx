import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import { normalizeInitialHashRoute } from '@/lib/initial-route'
import { initializeI18n } from '@/i18n'

if (!normalizeInitialHashRoute(window.location)) {
  void initializeI18n().then(() => import('./App.tsx')).then(({ default: App }) => {
    createRoot(document.getElementById('root')!).render(
      <StrictMode>
        <App />
      </StrictMode>,
    )
  })
}
