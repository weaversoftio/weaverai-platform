import { useState, useEffect } from 'react'
import { getGatewayInfo } from '../../services/api'
import InfoTooltip from '@/components/Tooltip/InfoTooltip'
import { HELP_GATEWAY_HOSTNAME_PATTERN } from '@/content/helpText'
import './InfrastructureConfig.css'

interface InfrastructureConfigValues {
  domain_suffix: string
  metallb_ip_range: string
  gateway_lb_ip: string
  metallb_interface: string
  gateway_hostname: string
}

interface InfrastructureConfigProps {
  onConfigChange?: (config: InfrastructureConfigValues) => void
  initialValues?: Partial<InfrastructureConfigValues>
  selectedComponents?: string[]
}

function InfrastructureConfig({
  onConfigChange,
  initialValues = {},
  selectedComponents = [],
}: InfrastructureConfigProps) {
  const [config, setConfig] = useState<InfrastructureConfigValues>({
    domain_suffix: initialValues.domain_suffix || 'example.com',
    metallb_ip_range: initialValues.metallb_ip_range || '192.0.2.20-192.0.2.25',
    gateway_lb_ip: initialValues.gateway_lb_ip || '192.0.2.20',
    metallb_interface: initialValues.metallb_interface || 'eth0',
    gateway_hostname: initialValues.gateway_hostname || '*.example.com',
  })
  const [gatewayInfo, setGatewayInfo] = useState<any>(null)
  const [, setLoadingGateway] = useState(false)

  // Update config when initialValues change
  useEffect(() => {
    if (initialValues && Object.keys(initialValues).length > 0) {
      setConfig((prevConfig) => ({
        ...prevConfig,
        ...initialValues,
      }))
    }
  }, [initialValues])

  // Fetch Gateway info if Gateway is not selected (might be already installed)
  useEffect(() => {
    const needsGatewayConfig = selectedComponents.includes('Gateway-Fabric')
    if (!needsGatewayConfig) {
      // Gateway not selected, check if it's already installed
      setLoadingGateway(true)
      getGatewayInfo()
        .then((info) => {
          setGatewayInfo(info)
          if (info.installed && info.hostname_pattern) {
            // Extract domain from hostname pattern (e.g., "*.example.com" -> "example.com")
            let domain = info.hostname_pattern
            if (domain.startsWith('*.')) {
              domain = domain.substring(2)
            }
            // Update domain_suffix if not already set
            if (!initialValues.domain_suffix) {
              setConfig((prevConfig) => {
                const newConfig = { ...prevConfig, domain_suffix: domain }
                if (onConfigChange) {
                  onConfigChange(newConfig)
                }
                return newConfig
              })
            }
          }
        })
        .catch((err) => {
          console.error('Failed to fetch Gateway info:', err)
        })
        .finally(() => {
          setLoadingGateway(false)
        })
    } else {
      // Gateway is selected, clear gateway info
      setGatewayInfo(null)
    }
  }, [selectedComponents, initialValues.domain_suffix, onConfigChange])

  const handleChange = (
    key: keyof InfrastructureConfigValues,
    value: string,
  ) => {
    const newConfig = { ...config, [key]: value }
    setConfig(newConfig)

    // Auto-update gateway hostname if domain_suffix changes
    if (key === 'domain_suffix') {
      newConfig.gateway_hostname = `*.${value}`
    }

    // Notify parent of changes
    if (onConfigChange) {
      onConfigChange(newConfig)
    }
  }

  // Determine which components need configuration
  const needsGatewayConfig = selectedComponents.includes('Gateway-Fabric')
  const needsMetalLBConfig = selectedComponents.includes('MetalLB')

  return (
    <div className="infrastructure-config">
      <div className="config-header">
        <h3>Infrastructure Configuration</h3>
        <p className="config-description">
          Configure environment-specific values for the selected infrastructure
          components. These values will be used during installation.
        </p>
        {gatewayInfo?.installed && gatewayInfo?.hostname_pattern && (
          <div className="gateway-info-banner">
            <strong>✓ Found Gateway!</strong> Using hostname pattern:{' '}
            <code>{gatewayInfo.hostname_pattern}</code>
          </div>
        )}
        {(needsGatewayConfig || needsMetalLBConfig) && (
          <div className="config-components-info">
            <p>Configuration needed for:</p>
            <ul>
              {needsGatewayConfig && <li>Gateway-Fabric</li>}
              {needsMetalLBConfig && <li>MetalLB</li>}
            </ul>
          </div>
        )}
      </div>

      <div className="config-form">
        {/* Show Gateway config first if Gateway is selected */}
        {needsGatewayConfig && (
          <>
            {(needsGatewayConfig || needsMetalLBConfig) && (
              <div className="form-group">
                <label>
                  Domain Suffix
                  <span className="form-hint">(e.g., example.com)</span>
                </label>
                <input
                  type="text"
                  value={config.domain_suffix}
                  onChange={(e) =>
                    handleChange('domain_suffix', e.target.value)
                  }
                  placeholder="example.com"
                />
                <small className="form-description">
                  Domain suffix used for hostname generation (e.g.,{' '}
                  {config.domain_suffix})
                </small>
              </div>
            )}

            <div className="form-group">
              <label>
                Gateway Hostname Pattern
                <span className="form-hint">(e.g., *.example.com)</span>
                <InfoTooltip text={HELP_GATEWAY_HOSTNAME_PATTERN} />
              </label>
              <input
                type="text"
                value={config.gateway_hostname}
                onChange={(e) =>
                  handleChange('gateway_hostname', e.target.value)
                }
                placeholder="*.example.com"
              />
              <small className="form-description">
                Hostname pattern for the Gateway (wildcard format, e.g.,
                *.domain.com)
              </small>
            </div>

            {needsMetalLBConfig && (
              <div className="form-group">
                <label>
                  MetalLB IP Address Range
                  <span className="form-hint">
                    (e.g., 192.0.2.20-192.0.2.25)
                  </span>
                </label>
                <input
                  type="text"
                  value={config.metallb_ip_range}
                  onChange={(e) =>
                    handleChange('metallb_ip_range', e.target.value)
                  }
                  placeholder="192.0.2.20-192.0.2.25"
                />
                <small className="form-description">
                  IP address range for MetalLB LoadBalancer pool (format:
                  X.X.X.X-X.X.X.X)
                </small>
              </div>
            )}

            <div className="form-group">
              <label>
                Gateway LoadBalancer IP
                <span className="form-hint">
                  (must be within MetalLB range)
                </span>
              </label>
              <input
                type="text"
                value={config.gateway_lb_ip}
                onChange={(e) => handleChange('gateway_lb_ip', e.target.value)}
                placeholder="192.0.2.20"
              />
              <small className="form-description">
                Static IP address for the Gateway LoadBalancer service (must be
                within the MetalLB IP range)
              </small>
            </div>
          </>
        )}

        {/* Show MetalLB config if selected but Gateway not selected */}
        {needsMetalLBConfig && !needsGatewayConfig && (
          <>
            <div className="form-group">
              <label>
                Domain Suffix
                <span className="form-hint">(e.g., example.com)</span>
              </label>
              <input
                type="text"
                value={config.domain_suffix}
                onChange={(e) => handleChange('domain_suffix', e.target.value)}
                placeholder="example.com"
              />
              <small className="form-description">
                Domain suffix used for hostname generation (e.g.,{' '}
                {config.domain_suffix})
              </small>
            </div>

            <div className="form-group">
              <label>
                MetalLB IP Address Range
                <span className="form-hint">(e.g., 192.0.2.20-192.0.2.25)</span>
              </label>
              <input
                type="text"
                value={config.metallb_ip_range}
                onChange={(e) =>
                  handleChange('metallb_ip_range', e.target.value)
                }
                placeholder="192.0.2.20-192.0.2.25"
              />
              <small className="form-description">
                IP address range for MetalLB LoadBalancer pool (format:
                X.X.X.X-X.X.X.X)
              </small>
            </div>
          </>
        )}

        {needsMetalLBConfig && (
          <div className="form-group">
            <label>
              MetalLB Interface
              <span className="form-hint">(e.g., eth0)</span>
            </label>
            <input
              type="text"
              value={config.metallb_interface}
              onChange={(e) =>
                handleChange('metallb_interface', e.target.value)
              }
              placeholder="eth0"
            />
            <small className="form-description">
              Network interface name for MetalLB L2Advertisement
            </small>
          </div>
        )}
      </div>
    </div>
  )
}

export default InfrastructureConfig
