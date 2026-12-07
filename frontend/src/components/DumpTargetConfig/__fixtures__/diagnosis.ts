import type {
  DumpConfigDiagnosis,
  DumpConfigField,
  DumpConfigOverrideResponse,
} from '@/types/domain'

const f = (
  value: string | null,
  source: DumpConfigField['source'] = 'driver-default',
  extra: Partial<DumpConfigField> = {},
): DumpConfigField => ({ value, source, ...extra })

const BASE: DumpConfigDiagnosis = {
  db_name: 'open-webui',
  method: 'db',
  verdict: 'resolved',
  message: null,
  cluster_connected: true,
  probed: true,
  probe_error: null,
  probed_at: '2026-08-12T14:02:11Z',
  engine: 'sqlite',
  engine_source: 'default-sqlite',
  ext: 'sqlite.gz',
  installed: true,
  restart_after_restore: true,
  release_name: f('open-webui'),
  namespace: f('platform', 'component-row'),
  label_selector: f('app.kubernetes.io/instance=open-webui'),
  container: f(null, 'driver-default'),
  workload_selector: 'app.kubernetes.io/instance=open-webui',
  sqlite_db_path: f('/app/backend/data/webui.db'),
  postgres: null,
  pod: 'open-webui-6d9f7c4b8-x2kql',
  pod_namespace: 'platform',
  match_count: 1,
  matched_pods: [
    {
      name: 'open-webui-6d9f7c4b8-x2kql',
      phase: 'Running',
      containers: ['open-webui'],
      node: 'weaverai-n1',
      ready: true,
    },
  ],
  credentials: {
    secret_name: null,
    secret_found: false,
    keys_resolved: [],
    keys_missing: [],
    from_app_env: false,
    password_present: false,
    error: null,
  },
  near_miss: null,
  dump_command: 'sh -c "gzip -c \'/app/backend/data/webui.db\'"',
  restore_command: 'sh -c "gunzip -c > \'/app/backend/data/webui.db\'"',
  secrets_redacted: true,
  has_override: false,
  override: null,
  overridden_fields: [],
  warnings: [],
  errors: [],
}

const clone = (d: DumpConfigDiagnosis): DumpConfigDiagnosis =>
  JSON.parse(JSON.stringify(d)) as DumpConfigDiagnosis

/** The calm case: everything resolves, nothing is overridden. */
export const healthySqlite = (
  over: Partial<DumpConfigDiagnosis> = {},
): DumpConfigDiagnosis => ({ ...clone(BASE), ...over })

const NO_POD_OVERRIDE: DumpConfigOverrideResponse = {
  id: 7,
  db_name: 'open-webui',
  method: 'db',
  release_name: 'open-webui',
  namespace: null,
  label_selector: null,
  container: null,
  engine: null,
  sqlite_db_path: null,
  pg_host: null,
  pg_port: null,
  pg_dbname: null,
  pg_user: null,
  pg_password_set: false,
  secret_name: null,
  secret_keys: {},
  notes: null,
  updated_by: 'admin',
  created_at: '2026-08-12T13:00:00Z',
  updated_at: '2026-08-12T13:00:00Z',
}

/** The bug in the report: the selector matches nothing in the namespace. */
export const noPodOpenWebui = (
  over: Partial<DumpConfigDiagnosis> = {},
): DumpConfigDiagnosis => ({
  ...clone(BASE),
  verdict: 'no_pod',
  message:
    "No pod found for 'open-webui' in platform.\n" +
    'Resolved release "open-webui" (source: override), selector ' +
    '"app.kubernetes.io/instance=open-webui", namespace "platform". ' +
    'An override exists for this target. Helm releases present here: ' +
    'open-webui-app (3 pods), openwebui (1 pod). Fix with PUT ' +
    '/api/database-dumps/config/open-webui?method=db',
  release_name: f('open-webui', 'override', {
    default_value: 'open-webui',
    detail: 'Overridden here',
  }),
  container: f(null, 'driver-default'),
  pod: null,
  pod_namespace: null,
  match_count: 0,
  matched_pods: [],
  near_miss: {
    helm_releases: [
      { name: 'openwebui', pod_count: 1 },
      { name: 'open-webui-app', pod_count: 3 },
    ],
    instance_labels: [
      { name: 'open-webui-app', pod_count: 3 },
      { name: 'qdrant', pod_count: 1 },
      { name: 'redis', pod_count: 1 },
      { name: 'gitea', pod_count: 2 },
    ],
    pod_count_in_namespace: 11,
  },
  dump_command: null,
  restore_command: null,
  has_override: true,
  override: { ...NO_POD_OVERRIDE },
  overridden_fields: ['release_name'],
  ...over,
})

/** No cluster connection: the static half only, and nothing to blame. */
export const noCluster = (
  over: Partial<DumpConfigDiagnosis> = {},
): DumpConfigDiagnosis => ({
  ...clone(BASE),
  verdict: 'no_cluster',
  message: 'No cluster is connected, so the dump target could not be probed.',
  cluster_connected: false,
  probed: false,
  probe_error: 'No cluster connection configured',
  probed_at: null,
  pod: null,
  pod_namespace: null,
  match_count: 0,
  matched_pods: [],
  credentials: null,
  near_miss: null,
  dump_command: null,
  restore_command: null,
  ...over,
})

/** A postgres target, resolved, with real credentials to reveal. */
export const postgresResolved = (
  over: Partial<DumpConfigDiagnosis> = {},
): DumpConfigDiagnosis => ({
  ...clone(BASE),
  db_name: 'percona-postgres',
  engine: 'postgres',
  engine_source: 'driver-default',
  ext: 'sql.gz',
  release_name: f('my-db', 'install-variables', {
    detail: 'install variable RELEASE_NAME',
  }),
  label_selector: f('app.kubernetes.io/instance=my-db'),
  container: f('database', 'live-probe'),
  sqlite_db_path: null,
  postgres: {
    host: f('my-db-pg-primary'),
    port: f('5432'),
    dbname: f('postgres'),
    user: f('postgres'),
  },
  pod: 'my-db-pg-primary-0',
  matched_pods: [
    {
      name: 'my-db-pg-primary-0',
      phase: 'Running',
      containers: ['database'],
      node: 'weaverai-n1',
      ready: true,
    },
  ],
  credentials: {
    secret_name: 'my-db-pguser-postgres',
    secret_found: true,
    keys_resolved: ['user', 'password'],
    keys_missing: [],
    from_app_env: false,
    password_present: true,
    error: null,
  },
  dump_command: 'sh -c "PGPASSWORD=\'***\' pg_dump -h my-db-pg-primary ..."',
  restore_command: 'sh -c "PGPASSWORD=\'***\' psql -h my-db-pg-primary ..."',
  ...over,
})

/** No dump driver at all. */
export const notDumpable = (
  over: Partial<DumpConfigDiagnosis> = {},
): DumpConfigDiagnosis => ({
  ...clone(BASE),
  db_name: 'grafana',
  verdict: 'not_dumpable',
  message: 'grafana has no dump driver.',
  installed: false,
  probed: false,
  probed_at: null,
  engine: 'unknown',
  engine_source: 'driver-default',
  sqlite_db_path: null,
  postgres: null,
  pod: null,
  match_count: 0,
  matched_pods: [],
  credentials: null,
  dump_command: null,
  restore_command: null,
  ...over,
})
