import Layout from '../components/Layout/Layout'
import './v2.css'

// v2 shell. Starts as the v1 layout inside a scoped root so v2.css can restyle
// it without touching v1; copy shell pieces (Sidebar, TopBar, ...) here as they
// diverge. AppInfoPage (not an iframe) needs fullscreen disabled so detail
// cards are not clipped.
export default function V2Layout() {
  return (
    <div data-ui="v2" style={{ display: 'contents' }}>
      <Layout disableFullscreen loadingSkeletons />
    </div>
  )
}
