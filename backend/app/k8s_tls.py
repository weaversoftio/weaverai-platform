"""Central TLS-verification setting for all Kubernetes API client configs.

Historically every client set ``verify_ssl = False`` (insecure) to tolerate
self-signed cluster API endpoints. That sent cluster-admin bearer tokens over an
unverified channel. This flag lets operators turn verification on without code
changes; it defaults to ``False`` to preserve existing self-signed installs.

Set the ``K8S_VERIFY_SSL`` env var to ``true``/``1``/``yes`` to enable verification.
"""
import os

K8S_VERIFY_SSL = os.getenv("K8S_VERIFY_SSL", "false").strip().lower() in ("1", "true", "yes")
