// Shared helper for the sidebar rail-collapse preference.
const SIDEBAR_RAIL_KEY = 'waip_sidebar_rail_collapsed'

export const getSidebarRailCollapsed = (): boolean => {
  try {
    return localStorage.getItem(SIDEBAR_RAIL_KEY) === '1'
  } catch {
    return false
  }
}

export const setSidebarRailCollapsed = (collapsed: boolean): void => {
  try {
    localStorage.setItem(SIDEBAR_RAIL_KEY, collapsed ? '1' : '0')
  } catch {
    /* ignore storage failures */
  }
}
