import { Navigate, useParams } from 'react-router-dom'
import { isDatabaseCategory } from '../../constants/componentCategories'

const CategoryAppPage = () => {
  const { category, componentName } = useParams()
  if (!componentName) {
    return <Navigate to="/cluster/overview" replace />
  }

  if (isDatabaseCategory(category ?? null)) {
    return <Navigate to={`/databases/${componentName}/app`} replace />
  }

  return <Navigate to={`/services/${componentName}/app`} replace />
}

export default CategoryAppPage
