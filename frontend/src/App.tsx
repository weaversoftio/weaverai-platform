import { useState, useEffect, lazy, Suspense } from 'react'
import {
  BrowserRouter as Router,
  Routes,
  Route,
  Navigate,
} from 'react-router-dom'
import { AuthProvider } from './auth/AuthContext'
import AuthCallback from './auth/AuthCallback'
import SilentCallback from './auth/SilentCallback'
import ProtectedRoute from './auth/ProtectedRoute'
import LoginRoute from './auth/LoginRoute'
import { ConfirmProvider } from './components/ConfirmDialog/ConfirmDialog'
import { FeaturesProvider } from './contexts/FeaturesContext'
import { ThemeProvider } from './contexts/ThemeContext'
import Layout from './components/Layout/Layout'
import ClusterOverview from './pages/Cluster/Overview'
import ClusterManagement from './pages/Cluster/Management'
import ServicesOverview from './pages/Services/Overview'
import ComponentUI from './pages/Services/ComponentUI'
import ServiceAppPage from './pages/Services/ServiceAppPage'
import DatabasesOverview from './pages/Databases/Overview'
import DatabaseUI from './pages/Databases/DatabaseUI'
import DatabaseAppPage from './pages/Databases/DatabaseAppPage'
import CategoryOverview from './pages/Categories/CategoryOverview'
import CategoryUI from './pages/Categories/CategoryUI'
import CategoryAppPage from './pages/Categories/CategoryAppPage'
import InferenceOverview from './pages/Inference/Overview'
import InferenceGpuOperator from './pages/Inference/GpuOperator'
import GatewayUI from './pages/Inference/GatewayUI'
import InferenceModels from './pages/Inference/Models'
import InferenceDeploymentLogs from './pages/Inference/DeploymentLogs'
import InferenceEditDeploymentPage from './pages/Inference/EditDeploymentPage'
import InferenceMonitoring from './pages/Inference/Monitoring'
import InferenceDeployModelPage from './pages/Inference/DeployModelPage'
import InferenceModelGalleryPage from './pages/Inference/ModelGallery'
import InferenceGalleryDeployPage from './pages/Inference/GalleryDeployPage'
import InferenceGalleryUploadPage from './pages/Inference/GalleryUploadPage'
import InferenceHuggingFacePage from './pages/Inference/HuggingFace'
import InferenceUploadModelPage from './pages/Inference/UploadModel'
import AppsOverview from './pages/Apps/Overview'
import SkillsPage from './pages/Skills/SkillsPage'
import SkillDetail from './pages/Skills/SkillDetail'
import ManagementPage from './pages/Management/ManagementPage'
import AssistantSettingsPage from './pages/AssistantSettings/AssistantSettingsPage'
import ReleaseNotesPage from './pages/ReleaseNotes/ReleaseNotesPage'
import type { AppKind } from './v2/pages/AppInfoPage'
import { getUiBase, rememberUiBase, V2_BASE } from './v2/uiBase'
import type { AuthConfig, AppConfig } from './types/domain'

const pageRoutes = (isV2: boolean) => (
  <>
    <Route index element={<Navigate to="/cluster/overview" replace />} />
    <Route
      path="cluster/overview"
      element={
        isV2 ? (
          <Suspense fallback={null}>
            <V2Overview />
          </Suspense>
        ) : (
          <ClusterOverview />
        )
      }
    />
    <Route path="cluster/management" element={<ClusterManagement />} />
    <Route path="services/overview" element={<ServicesOverview />} />
    <Route
      path="services/:componentName"
      element={isV2 ? v2Info('services') : <ComponentUI />}
    />
    <Route path="services/:componentName/app" element={<ServiceAppPage />} />
    <Route path="databases/overview" element={<DatabasesOverview />} />
    <Route
      path="databases/:componentName"
      element={isV2 ? v2Info('databases') : <DatabaseUI />}
    />
    <Route path="databases/:componentName/app" element={<DatabaseAppPage />} />
    <Route
      path="categories/:category/overview"
      element={
        isV2 ? (
          <Suspense fallback={null}>
            <V2CategoryOverview />
          </Suspense>
        ) : (
          <CategoryOverview />
        )
      }
    />
    <Route
      path="categories/:category/:componentName"
      element={isV2 ? v2Info('categories') : <CategoryUI />}
    />
    <Route
      path="categories/:category/:componentName/app"
      element={<CategoryAppPage />}
    />
    <Route path="inference/overview" element={<InferenceOverview />} />
    <Route path="inference/models" element={<InferenceModels />} />
    <Route
      path="inference/models/:name/logs"
      element={<InferenceDeploymentLogs />}
    />
    <Route
      path="inference/models/:name/edit"
      element={<InferenceEditDeploymentPage />}
    />
    <Route
      path="inference/activity"
      element={<Navigate to="/inference/models" replace />}
    />
    <Route
      path="inference/model-gallery"
      element={<InferenceModelGalleryPage />}
    />
    <Route
      path="inference/model-gallery/upload"
      element={<InferenceGalleryUploadPage />}
    />
    <Route
      path="inference/model-gallery/deploy"
      element={<InferenceGalleryDeployPage />}
    />
    <Route
      path="inference/models/deploy"
      element={<InferenceDeployModelPage />}
    />
    <Route
      path="inference/huggingface"
      element={<InferenceHuggingFacePage />}
    />
    {/* Legacy PVC/hostPath upload (S3 pipeline); not in sidebar — use Model Gallery instead. */}
    <Route
      path="inference/upload-model"
      element={<InferenceUploadModelPage />}
    />
    <Route path="inference/gpu-operator" element={<InferenceGpuOperator />} />
    <Route path="inference/monitoring" element={<InferenceMonitoring />} />
    <Route
      path="inference/:componentName"
      element={isV2 ? v2Info('gateway') : <GatewayUI />}
    />
    <Route path="apps/overview" element={<AppsOverview />} />
    <Route
      path="apps/manage"
      element={<Navigate to="/apps/overview" replace />}
    />
    {/* Top-level, not under /categories — Layout.tsx turns
            certain two-segment /categories paths into a fullscreen
            iframe shell, which would eat the detail page. */}
    <Route
      path="skills"
      element={<Navigate to="/skills/installed" replace />}
    />
    <Route path="skills/installed/:skillName" element={<SkillDetail />} />
    <Route path="skills/:tab" element={<SkillsPage />} />
    <Route path="backups/*" element={<Navigate to="/management" replace />} />
    <Route path="management" element={<ManagementPage />} />
    <Route path="assistant/settings" element={<AssistantSettingsPage />} />
    <Route path="release-notes" element={<ReleaseNotesPage />} />
  </>
)

function AppContent() {
  // The platform auto-connects the cluster it runs in (backend
  // auto_register_cluster on startup), so there is no manual add-cluster flow.
  // Just gate on auth: ProtectedRoute shows the spinner while auth loads and
  // drives the Keycloak login redirect when there's no user.
  return (
    <ProtectedRoute>
      <Layout />
    </ProtectedRoute>
  )
}

// v2 UI: same pages, different shell/styles. Mounted under the /v2 router
// basename so existing absolute links (/cluster/overview) resolve to /v2/...
const V2Layout = lazy(() => import('./v2/V2Layout'))

const AppInfoPage = lazy(() => import('./v2/pages/AppInfoPage'))
const V2Overview = lazy(() => import('./v2/pages/OverviewPage'))
const V2CategoryOverview = lazy(() => import('./v2/pages/CategoryOverviewPage'))
const v2Info = (kind: AppKind) => (
  <Suspense fallback={null}>
    <AppInfoPage kind={kind} />
  </Suspense>
)

function V2AppContent() {
  return (
    <ProtectedRoute>
      <Suspense fallback={null}>
        <V2Layout />
      </Suspense>
    </ProtectedRoute>
  )
}

function App() {
  const uiBase = getUiBase()
  rememberUiBase()
  const isV2 = uiBase === V2_BASE
  const [authConfig, setAuthConfig] = useState<AuthConfig | null>(null)
  const [featuresConfig, setFeaturesConfig] = useState<AppConfig | null>(null)

  useEffect(() => {
    fetch('/api/auth/config')
      .then((r) => r.json())
      .then(setAuthConfig)
      .catch(() => setAuthConfig({ auth_enabled: false }))
    fetch('/api/config')
      .then((r) => r.json())
      .then((cfg: AppConfig) => setFeaturesConfig(cfg))
      .catch(() => setFeaturesConfig({ backup_enabled: false }))
  }, [])

  if (authConfig === null || featuresConfig === null) {
    return (
      <div
        style={{
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          height: '100vh',
        }}
      >
        <div>Loading...</div>
      </div>
    )
  }

  return (
    <ThemeProvider>
      <AuthProvider authConfig={authConfig}>
        <FeaturesProvider config={featuresConfig}>
          <ConfirmProvider>
            <Router basename={uiBase || undefined}>
              <Routes>
                <Route path="/auth/callback" element={<AuthCallback />} />
                <Route
                  path="/auth/silent-callback"
                  element={<SilentCallback />}
                />
                <Route path="/login" element={<LoginRoute />} />
                <Route
                  path="/"
                  element={isV2 ? <V2AppContent /> : <AppContent />}
                >
                  {pageRoutes(isV2)}
                </Route>
              </Routes>
            </Router>
          </ConfirmProvider>
        </FeaturesProvider>
      </AuthProvider>
    </ThemeProvider>
  )
}

export default App
