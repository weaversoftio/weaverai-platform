import { api } from './client'

export type SeriesPoint = [number, number]

export interface PodSeries {
  pod: string
  /** CPU in cores. */
  cpu: SeriesPoint[]
  /** Memory in bytes. */
  mem: SeriesPoint[]
  cpu_request: number | null
  cpu_limit: number | null
  mem_request: number | null
  mem_limit: number | null
}

export interface PodSeriesResponse {
  available: boolean
  pods: PodSeries[]
}

/** CPU/memory history per pod (from the cluster monitoring stack). */
export const getPodSeries = async (
  namespace: string,
  pods: string[],
  minutes = 30,
): Promise<PodSeriesResponse> => {
  const { data } = await api.get(
    `/api/cluster-monitoring/pods/${encodeURIComponent(namespace)}/series`,
    { params: { pods: pods.join(','), minutes } },
  )
  return data
}
