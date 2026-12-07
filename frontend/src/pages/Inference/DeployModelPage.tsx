import { useNavigate, useLocation } from 'react-router-dom'
import DeployModelModal from './DeployModelModal'
import '../Cluster/Page.css'
import './Inference.css'

const InferenceDeployModelPage = () => {
  const navigate = useNavigate()
  const location = useLocation()
  const prefill = (location.state as any)?.prefill

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <h1>Deploy inference model</h1>
        <p className="page-description">
          {prefill?.model_name
            ? 'Review runtime and resources, then deploy. Model path and volume are already set from your selection.'
            : 'Choose vLLM or llama.cpp, cluster or local model storage, and tune runtime flags. Prefer picking a downloaded model from the Models page for a shorter form.'}
        </p>
      </div>
      <div className="page-content components-content">
        <DeployModelModal
          embedded
          initialPrefill={prefill}
          onBack={() => navigate('/inference/models')}
          onClose={() => navigate('/inference/models')}
          onSuccess={() => navigate('/inference/models')}
        />
      </div>
    </div>
  )
}

export default InferenceDeployModelPage
