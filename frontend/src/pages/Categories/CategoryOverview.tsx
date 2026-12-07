import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { getCatalogCategories, getComponents } from '../../services/api'
import { getComponentCategory } from '../../constants/componentCategories'
import McpCatalogList from './Mcp/McpCatalogList'
import type { CatalogComponent } from '@/types/domain'
import { appDescription, appDisplayName } from '@/utils/appDisplayName'
import '../Cluster/Page.css'
import '../Services/Services.css'

interface CatalogSection {
  key: string
  title: string
  description?: string | null
  [key: string]: unknown
}

const CategoryOverview = () => {
  const navigate = useNavigate()
  const { category } = useParams()

  const [components, setComponents] = useState<CatalogComponent[]>([])
  const [loading, setLoading] = useState(true)
  const [categoriesLoaded, setCategoriesLoaded] = useState(false)
  const [catalogSections, setCatalogSections] = useState<CatalogSection[]>([])
  const [error, setError] = useState<string | null>(null)

  const section = useMemo(
    () => catalogSections.find((item) => item.key === category),
    [catalogSections, category],
  )

  useEffect(() => {
    let cancelled = false
    const loadCategories = async () => {
      try {
        const data = await getCatalogCategories()
        if (!cancelled) {
          setCatalogSections(data || [])
        }
      } catch (err) {
        console.error('Failed to load catalog categories:', err)
        if (!cancelled) {
          setCatalogSections([])
        }
      } finally {
        if (!cancelled) {
          setCategoriesLoaded(true)
        }
      }
    }
    loadCategories()
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    const loadComponents = async () => {
      if (!category || !categoriesLoaded || !section) {
        if (categoriesLoaded && category && !section) {
          setLoading(false)
        }
        return
      }
      try {
        setLoading(true)
        setError(null)
        const data = await getComponents()
        const filtered = (data || []).filter(
          (item: CatalogComponent) => getComponentCategory(item) === category,
        )
        setComponents(filtered)
      } catch (err) {
        setError(
          (err as any)?.response?.data?.detail || 'Failed to load components',
        )
      } finally {
        setLoading(false)
      }
    }

    loadComponents()
  }, [category, section, categoriesLoaded])

  if (category === 'mcp') return <McpCatalogList />

  if (!categoriesLoaded) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>Category Overview</h1>
        </div>
        <div className="page-content">
          <div>Loading...</div>
        </div>
      </div>
    )
  }

  if (!section) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="error-message">Unknown category.</div>
      </div>
    )
  }

  if (loading) {
    return (
      <div className="page-container overview-with-spacing">
        <div className="page-header">
          <h1>{section.title} Overview</h1>
        </div>
        <div className="page-content">
          <div>Loading components...</div>
        </div>
      </div>
    )
  }

  return (
    <div className="page-container overview-with-spacing">
      <div className="page-header">
        <div className="page-header-title-row">
          <h1>{section.title} Overview</h1>
        </div>
        <p className="page-description">
          {section.description || 'Manage components for this category.'}
        </p>
      </div>

      <div className="page-content components-content">
        {error && <div className="error-message">{error}</div>}

        {components.length === 0 ? (
          <div className="empty-state">
            <p>No components found.</p>
          </div>
        ) : (
          <div className="overview-nav-grid">
            {components.map((component) => (
              <button
                key={component.name}
                type="button"
                className="overview-nav-card"
                onClick={() =>
                  navigate(
                    `/categories/${section.key}/${component.name.toLowerCase()}/app`,
                  )
                }
              >
                <h3>{appDisplayName(component.name, component.app_name)}</h3>
                <p>
                  {appDescription(component.description) ||
                    'No description available.'}
                </p>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}

export default CategoryOverview
