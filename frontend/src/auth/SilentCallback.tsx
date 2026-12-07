import { useEffect } from 'react'
import { getUserManager } from './AuthContext'

export default function SilentCallback() {
  useEffect(() => {
    const mgr = getUserManager()
    if (mgr) mgr.signinSilentCallback().catch(console.error)
  }, [])
  return null
}
