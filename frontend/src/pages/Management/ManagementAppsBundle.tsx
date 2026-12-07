import AppsBundleForm from '../../components/AppsBundleForm/AppsBundleForm'

const ManagementAppsBundle = () => {
  return (
    <div className="mgmt-section mgmt-section--card">
      <div className="mgmt-section-headline">
        <h3>Apps bundle catalog sync</h3>
        <p>
          Preview and apply release bundles to registries and catalog files.
        </p>
      </div>
      <AppsBundleForm />
    </div>
  )
}

export default ManagementAppsBundle
