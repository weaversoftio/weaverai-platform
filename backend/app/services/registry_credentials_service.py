"""
Store registry auth definitions and sync dockerconfigjson secrets + default SA imagePullSecrets.
"""
from __future__ import annotations

import base64
import json
import logging
import os
from typing import Any, Dict, List, Optional

from cryptography.fernet import Fernet, InvalidToken
from kubernetes import client
from kubernetes.client.rest import ApiException
from sqlalchemy.orm import Session

from app import models

logger = logging.getLogger(__name__)

SECRET_NAME_PREFIX = "weaverai-registry"


def _fernet() -> Optional[Fernet]:
    key = os.getenv("REGISTRY_CREDENTIALS_FERNET_KEY", "").strip()
    if not key:
        return None
    try:
        return Fernet(key.encode("utf-8"))
    except Exception:
        logger.error("Invalid REGISTRY_CREDENTIALS_FERNET_KEY")
        return None


def encrypt_secret(plain: str) -> str:
    f = _fernet()
    if not f:
        raise ValueError(
            "REGISTRY_CREDENTIALS_FERNET_KEY is not set; cannot store registry passwords in the database."
        )
    return f.encrypt(plain.encode("utf-8")).decode("utf-8")


def decrypt_secret(token: str) -> str:
    f = _fernet()
    if not f:
        raise ValueError("REGISTRY_CREDENTIALS_FERNET_KEY is not set")
    try:
        return f.decrypt(token.encode("utf-8")).decode("utf-8")
    except InvalidToken as e:
        raise ValueError("Failed to decrypt stored credential") from e


def build_dockerconfigjson(registry_host: str, username: str, password: str) -> str:
    host = registry_host.strip()
    auth = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    cfg = {"auths": {host: {"username": username, "password": password, "auth": auth}}}
    return json.dumps(cfg)


def _k8s_clients(api_url: str, token: str):
    configuration = client.Configuration()
    configuration.host = api_url.rstrip("/")
    configuration.api_key_prefix["authorization"] = "Bearer"
    configuration.api_key["authorization"] = token
    configuration.verify_ssl = False
    api_client = client.ApiClient(configuration)
    return client.CoreV1Api(api_client)


def sync_credential_to_namespaces(
    api_url: str,
    token: str,
    registry_host: str,
    docker_config_json: str,
    secret_basename: str,
    namespaces: List[str],
) -> Dict[str, Any]:
    """
    Create/update Secret kubernetes.io/dockerconfigjson and merge imagePullSecrets on default SA.
    """
    v1 = _k8s_clients(api_url, token)
    secret_name = f"{SECRET_NAME_PREFIX}-{secret_basename}"[:253].strip("-")
    results = []

    for ns in namespaces:
        ns = ns.strip()
        if not ns:
            continue
        try:
            v1.read_namespace(ns)
        except ApiException as e:
            if e.status == 404:
                results.append({"namespace": ns, "success": False, "error": "namespace not found"})
                continue
            results.append({"namespace": ns, "success": False, "error": str(e)})
            continue

        secret_body = client.V1Secret(
            metadata=client.V1ObjectMeta(name=secret_name, labels={"app.kubernetes.io/managed-by": "weaverai"}),
            type="kubernetes.io/dockerconfigjson",
            string_data={".dockerconfigjson": docker_config_json},
        )

        try:
            try:
                v1.delete_namespaced_secret(secret_name, ns)
            except ApiException as de:
                if de.status != 404:
                    raise
            v1.create_namespaced_secret(ns, secret_body)
        except ApiException as e:
            results.append({"namespace": ns, "success": False, "error": str(e)})
            continue

        try:
            sa = v1.read_namespaced_service_account("default", ns)
            refs = list(sa.image_pull_secrets or [])
            names = {r.name for r in refs if r.name}
            if secret_name not in names:
                refs.append(client.V1LocalObjectReference(name=secret_name))
            sa.image_pull_secrets = refs
            v1.replace_namespaced_service_account("default", ns, sa)
        except ApiException as e:
            results.append(
                {
                    "namespace": ns,
                    "success": False,
                    "error": f"secret ok but SA patch failed: {e}",
                }
            )
            continue

        results.append({"namespace": ns, "success": True, "secret": secret_name})

    return {"secret_name": secret_name, "results": results}


def list_credentials(db: Session) -> List[models.RegistryCredential]:
    return db.query(models.RegistryCredential).order_by(models.RegistryCredential.id).all()


def create_credential(
    db: Session,
    *,
    name: str,
    registry_host: str,
    username: str,
    password: str,
    tls_verify: bool = True,
) -> models.RegistryCredential:
    enc = encrypt_secret(password)
    row = models.RegistryCredential(
        name=name.strip(),
        registry_host=registry_host.strip(),
        username=username.strip(),
        password_encrypted=enc,
        tls_verify=tls_verify,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def delete_credential(db: Session, cred_id: int) -> bool:
    row = db.query(models.RegistryCredential).filter(models.RegistryCredential.id == cred_id).first()
    if not row:
        return False
    db.delete(row)
    db.commit()
    return True


def sync_stored_credential(
    db: Session,
    cred_id: int,
    api_url: str,
    token: str,
    namespaces: List[str],
) -> Dict[str, Any]:
    row = db.query(models.RegistryCredential).filter(models.RegistryCredential.id == cred_id).first()
    if not row:
        raise ValueError("Credential not found")
    password = decrypt_secret(row.password_encrypted)
    docker_json = build_dockerconfigjson(row.registry_host, row.username, password)
    basename = row.name.lower().replace(" ", "-")
    basename = "".join(c for c in basename if c.isalnum() or c == "-") or str(row.id)
    return sync_credential_to_namespaces(
        api_url,
        token,
        row.registry_host,
        docker_json,
        basename,
        namespaces,
    )
