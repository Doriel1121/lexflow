import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.tsx'
import './lib/i18n'
import './lib/fonts'
import './index.css'
import { installGlobalErrorHandlers } from './lib/monitoring'
import { captureSsoMfaChallenge } from './lib/ssoCallback'

installGlobalErrorHandlers()
// Before anything renders: move a one-time SSO mfa_token out of the URL.
captureSsoMfaChallenge()

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
)
