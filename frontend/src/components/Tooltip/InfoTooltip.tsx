import { useEffect, useId, useState } from 'react'
import { useFeatures } from '@/contexts/FeaturesContext'
import './InfoTooltip.css'

interface InfoTooltipProps {
  text: string
  ariaLabel?: string
  /** Render even when contextual_help_flag is off (monitoring metrics). */
  always?: boolean
}

/** Contextual help icon. Renders nothing when contextual_help_flag is off unless `always`. */
const InfoTooltip = ({ text, ariaLabel, always }: InfoTooltipProps) => {
  const { contextualHelpEnabled } = useFeatures()
  const [visible, setVisible] = useState(false)
  const panelId = useId()

  useEffect(() => {
    if (!visible) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setVisible(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [visible])

  if (!always && !contextualHelpEnabled) return null

  return (
    <span className="info-tooltip">
      <button
        type="button"
        className="info-tooltip-trigger"
        aria-describedby={panelId}
        aria-label={ariaLabel || 'More information'}
        onMouseEnter={() => setVisible(true)}
        onMouseLeave={() => setVisible(false)}
        onFocus={() => setVisible(true)}
        onBlur={() => setVisible(false)}
      >
        i
      </button>
      {visible && (
        <span role="tooltip" id={panelId} className="info-tooltip-panel">
          {text}
        </span>
      )}
    </span>
  )
}

export default InfoTooltip
