import { useCallback, useRef } from 'react'
import {
  getClusters,
  getCatalogCategories,
  getComponentsWithUI,
  getDatabasesWithUI,
  getInstalledCommonBsComponents,
  getInstalledGatewayComponents,
  getInferenceDeployments,
  listSkills,
} from '@/services/api'
import { getComponentCategory } from '@/constants/componentCategories'
import { useFeatures } from '@/contexts/FeaturesContext'

export interface SearchItem {
  id: string
  type: string
  label: string
  sublabel?: string
  path: string
  keywords: string
}

const TTL_MS = 60_000

let cache: { items: SearchItem[]; fetchedAt: number } | null = null

// Every list here is already a plain GET the app fetches elsewhere (mostly by
// Sidebar); this deliberately re-fetches on first search-open rather than
// sharing Sidebar's state, to keep this feature isolated from that file.
async function buildIndex(includeSkills: boolean): Promise<SearchItem[]> {
  const safe = async <T,>(fn: () => Promise<T>, fallback: T): Promise<T> => {
    try {
      return await fn()
    } catch {
      return fallback
    }
  }

  const [
    clusters,
    categories,
    components,
    databases,
    services,
    gateways,
    deployments,
    skills,
  ] = await Promise.all([
    safe(() => getClusters(), []),
    safe(() => getCatalogCategories(), []),
    safe(() => getComponentsWithUI(), []),
    safe(() => getDatabasesWithUI(), []),
    safe(() => getInstalledCommonBsComponents(), []),
    safe(() => getInstalledGatewayComponents(), []),
    safe(() => getInferenceDeployments(), []),
    includeSkills ? safe(() => listSkills(), []) : Promise.resolve([]),
  ])

  const items: SearchItem[] = []

  items.push({
    id: 'inference-monitoring',
    type: 'Serving',
    label: 'Monitoring',
    path: '/inference/monitoring',
    keywords: 'monitoring metrics throughput tps health serving inference vllm',
  })

  clusters.forEach((cluster) =>
    items.push({
      id: `cluster-${cluster.id}`,
      type: 'Cluster',
      label: cluster.name,
      path: '/cluster/overview',
      keywords: cluster.name,
    }),
  )

  categories.forEach((category: { key: string; title: string }) =>
    items.push({
      id: `category-${category.key}`,
      type: 'Category',
      label: category.title,
      path: `/categories/${category.key}/overview`,
      keywords: `${category.title} ${category.key}`,
    }),
  )

  components.forEach((component) => {
    const category = getComponentCategory(component)
    if (!category) return
    const label = component.app_name || component.name
    items.push({
      id: `component-${category}-${component.name}`,
      type: 'Component',
      label,
      sublabel: category,
      path: `/categories/${category}/${component.name.toLowerCase()}`,
      keywords: `${label} ${component.name} ${category}`,
    })
  })

  databases.forEach((db) => {
    const label = db.app_name || db.name
    items.push({
      id: `database-${db.name}`,
      type: 'Database',
      label,
      path: `/databases/${db.name.toLowerCase()}`,
      keywords: `${label} ${db.name} database`,
    })
  })

  services.forEach((service) => {
    const label = service.app_name || service.name
    items.push({
      id: `service-${service.name}`,
      type: 'Service',
      label,
      path: `/services/${service.name.toLowerCase()}`,
      keywords: `${label} ${service.name} service`,
    })
  })

  gateways.forEach((gateway) => {
    const label = gateway.app_name || gateway.name
    items.push({
      id: `gateway-${gateway.name}`,
      type: 'Serving',
      label,
      path: `/inference/${gateway.name.toLowerCase()}`,
      keywords: `${label} ${gateway.name} gateway serving`,
    })
  })

  items.push({
    id: 'inference-model-gallery',
    type: 'Serving',
    label: 'Model Gallery',
    path: '/inference/model-gallery',
    keywords: 'model gallery staged weights srv weaver models upload deploy',
  })
  items.push({
    id: 'inference-models',
    type: 'Serving',
    label: 'Models',
    path: '/inference/models',
    keywords: 'models deployments serving imports operations cancel retry gallery activity',
  })

  deployments.forEach((deployment) =>
    items.push({
      id: `inference-${deployment.name}`,
      type: 'Model deployment',
      label: deployment.name,
      sublabel: deployment.model_name,
      path: '/inference/models',
      keywords: `${deployment.name} ${deployment.model_name} model deployment`,
    }),
  )

  skills.forEach((skill) =>
    items.push({
      id: `skill-${skill.name}`,
      type: 'Skill',
      label: skill.display_name || skill.name,
      path: `/skills/installed/${skill.name}`,
      keywords: `${skill.name} ${skill.display_name || ''} skill`,
    }),
  )

  return items
}

export function useGlobalSearchIndex() {
  const { skillsEnabled } = useFeatures()
  const inFlight = useRef<Promise<SearchItem[]> | null>(null)

  const getIndex = useCallback(async (): Promise<SearchItem[]> => {
    if (cache && Date.now() - cache.fetchedAt < TTL_MS) {
      return cache.items
    }
    if (inFlight.current) return inFlight.current

    inFlight.current = buildIndex(skillsEnabled)
      .then((items) => {
        cache = { items, fetchedAt: Date.now() }
        return items
      })
      .finally(() => {
        inFlight.current = null
      })
    return inFlight.current
  }, [skillsEnabled])

  return { getIndex }
}
