import { useTranslation } from 'react-i18next'
import {
  currentUiVersion,
  setPreferredUi,
  uiSwitchPath,
  type UiVersion,
} from '../../v2/uiBase'

/** Switch between the classic UI and the v2 UI, landing on the same page. */
const UiVersionSwitch = () => {
  const { t } = useTranslation()
  const current = currentUiVersion()
  const options: { id: UiVersion; label: string; title: string }[] = [
    { id: 'v1', label: 'V1', title: t('shell.uiVersion.classicTitle') },
    { id: 'v2', label: 'V2', title: t('shell.uiVersion.modernTitle') },
  ]

  const go = (target: UiVersion) => {
    if (target === current) return
    // Remembered, so V1 stays V1 on the next visit (v2 is the default).
    setPreferredUi(target)
    const { pathname, search, hash } = window.location
    // Full load: the router basename is fixed when the app boots.
    window.location.assign(uiSwitchPath(target, pathname, search, hash))
  }

  return (
    <div
      className="ui-switch"
      role="group"
      aria-label={t('shell.uiVersion.groupLabel')}
    >
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          className={`ui-switch-btn${o.id === current ? ' active' : ''}`}
          aria-pressed={o.id === current}
          title={o.title}
          onClick={() => go(o.id)}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

export default UiVersionSwitch
