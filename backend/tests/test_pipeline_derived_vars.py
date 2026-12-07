"""Tests for pipeline derived_vars, OIDC install convention, and variable enrichment."""

from app.services.pipeline_execution_service import (
    _apply_derived_variables,
    _apply_persistence_upgrade_hints,
    _enrich_optional_cluster_variables,
    _finalize_optional_oidc_env,
    _oidc_inputs_ready,
    _oidc_inputs_state,
    _pipeline_declares_oidc,
    _prune_empty_extra_env_vars,
    _prune_empty_host_aliases,
)

OPENWEBUI_PIPELINE = {
    "vars": {
        "OAUTH_CLIENT_SECRET": {"default": ""},
        "KEYCLOAK_AUTH_HOSTNAME": {"default": ""},
        "KEYCLOAK_REALM": {"default": "weaverai"},
        "OAUTH_CLIENT_ID": {"default": "open-webui"},
    }
}


def test_apply_persistence_first_install_uses_cluster_default():
    values = {
        "persistence": {
            "enabled": True,
            "size": "2Gi",
            "existingClaim": "",
            "storageClass": "",
        }
    }
    _apply_persistence_upgrade_hints(
        values,
        {"RELEASE_NAME": "open-webui", "NAMESPACE": "platform"},
        cluster_api_url=None,
        cluster_token=None,
    )
    pers = values["persistence"]
    assert "existingClaim" not in pers
    assert "storageClass" not in pers


def test_apply_persistence_upgrade_reuses_bound_pvc(monkeypatch):
    values = {"persistence": {"enabled": True, "size": "2Gi"}}

    def fake_get_pvc(namespace, pvc_name, cluster_api_url, cluster_token):
        assert namespace == "platform"
        assert pvc_name == "open-webui"
        return {"phase": "Bound", "storage_class_name": "mayastor-1rep-wait"}

    monkeypatch.setattr(
        "app.services.pipeline_execution_service._kubectl_get_pvc",
        fake_get_pvc,
    )
    _apply_persistence_upgrade_hints(
        values,
        {"RELEASE_NAME": "open-webui", "NAMESPACE": "platform"},
        cluster_api_url="https://cluster",
        cluster_token="token",
    )
    pers = values["persistence"]
    assert pers["existingClaim"] == "open-webui"
    assert "storageClass" not in pers


def test_apply_persistence_strips_unresolved_placeholders():
    values = {
        "persistence": {
            "enabled": True,
            "existingClaim": "$PERSISTENCE_EXISTING_CLAIM",
            "storageClass": "$STORAGE_CLASS",
        }
    }
    _apply_persistence_upgrade_hints(
        values,
        {"RELEASE_NAME": "open-webui", "NAMESPACE": "platform"},
        cluster_api_url=None,
        cluster_token=None,
    )
    pers = values["persistence"]
    assert "existingClaim" not in pers
    assert "storageClass" not in pers


def test_apply_derived_variables_composes_openid_url():
    pipeline_data = {
        "derived_vars": {
            "OPENID_PROVIDER_URL": {
                "when_empty": True,
                "template": (
                    "$GATEWAY_SCHEME://$KEYCLOAK_AUTH_HOSTNAME/realms/"
                    "$KEYCLOAK_REALM/.well-known/openid-configuration"
                ),
                "requires": ["KEYCLOAK_AUTH_HOSTNAME", "KEYCLOAK_REALM"],
            }
        }
    }
    all_vars = {
        "GATEWAY_SCHEME": "https",
        "KEYCLOAK_AUTH_HOSTNAME": "auth.example.com",
        "KEYCLOAK_REALM": "myrealm",
        "OPENID_PROVIDER_URL": "",
    }
    _apply_derived_variables(all_vars, pipeline_data)
    assert all_vars["OPENID_PROVIDER_URL"] == (
        "https://auth.example.com/realms/myrealm/.well-known/openid-configuration"
    )


def test_apply_derived_variables_skips_when_target_set():
    pipeline_data = {
        "derived_vars": {
            "OPENID_PROVIDER_URL": {
                "when_empty": True,
                "template": "$GATEWAY_SCHEME://$KEYCLOAK_AUTH_HOSTNAME/realms/$KEYCLOAK_REALM/.well-known/openid-configuration",
                "requires": ["KEYCLOAK_AUTH_HOSTNAME"],
            }
        }
    }
    all_vars = {
        "GATEWAY_SCHEME": "https",
        "KEYCLOAK_AUTH_HOSTNAME": "auth.example.com",
        "KEYCLOAK_REALM": "myrealm",
        "OPENID_PROVIDER_URL": "https://custom.example.com/realms/x/.well-known/openid-configuration",
    }
    _apply_derived_variables(all_vars, pipeline_data)
    assert "custom.example.com" in all_vars["OPENID_PROVIDER_URL"]


def test_apply_derived_variables_skips_when_requires_missing():
    pipeline_data = {
        "derived_vars": {
            "OPENID_PROVIDER_URL": {
                "when_empty": True,
                "template": "$GATEWAY_SCHEME://$KEYCLOAK_AUTH_HOSTNAME/realms/$KEYCLOAK_REALM/.well-known/openid-configuration",
                "requires": ["KEYCLOAK_AUTH_HOSTNAME", "KEYCLOAK_REALM"],
            }
        }
    }
    all_vars = {
        "GATEWAY_SCHEME": "https",
        "KEYCLOAK_AUTH_HOSTNAME": "auth.example.com",
        "KEYCLOAK_REALM": "",
        "OPENID_PROVIDER_URL": "",
    }
    _apply_derived_variables(all_vars, pipeline_data)
    assert all_vars["OPENID_PROVIDER_URL"] == ""


def test_enrich_gateway_lb_ip_only_when_declared():
    pipeline_data = {"vars": {"NAMESPACE": {"default": "platform"}}}
    all_vars = {"NAMESPACE": "platform"}
    _enrich_optional_cluster_variables(all_vars, pipeline_data, None, None)
    assert "GATEWAY_LB_IP" not in all_vars


def test_enrich_registry_node_ip_only_when_declared():
    pipeline_data = {"vars": {"NAMESPACE": {"default": "mcps"}}}
    all_vars = {"NAMESPACE": "mcps"}
    _enrich_optional_cluster_variables(all_vars, pipeline_data, None, None)
    assert "REGISTRY_NODE_IP" not in all_vars


def test_enrich_registry_node_ip_fills_from_cluster(monkeypatch):
    from app.services import pipeline_execution_service

    monkeypatch.setattr(
        pipeline_execution_service, "_fetch_registry_node_ip",
        lambda cluster_api_url, cluster_token: "10.0.0.9",
    )
    pipeline_data = {"vars": {"NAMESPACE": {"default": "mcps"}, "REGISTRY_NODE_IP": {"default": ""}}}
    all_vars = {"NAMESPACE": "mcps", "REGISTRY_NODE_IP": ""}
    _enrich_optional_cluster_variables(all_vars, pipeline_data, "https://cluster", "token")
    assert all_vars["REGISTRY_NODE_IP"] == "10.0.0.9"


def test_prune_empty_host_aliases():
    values = {"hostAliases": [{"ip": "", "hostnames": ["a.example.com"]}]}
    _prune_empty_host_aliases(values, {"GATEWAY_LB_IP": ""})
    assert "hostAliases" not in values


def test_prune_empty_host_aliases_keeps_resolved_entries():
    values = {"hostAliases": [{"ip": "10.0.0.9", "hostnames": ["weaverai-registry.local"]}]}
    _prune_empty_host_aliases(values, {"REGISTRY_NODE_IP": "10.0.0.9"})
    assert values["hostAliases"] == [{"ip": "10.0.0.9", "hostnames": ["weaverai-registry.local"]}]


def test_pipeline_declares_oidc():
    assert _pipeline_declares_oidc(OPENWEBUI_PIPELINE) is True
    assert _pipeline_declares_oidc({"vars": {"RELEASE_NAME": {"default": "x"}}}) is False


def test_oidc_inputs_state():
    assert _oidc_inputs_state({}) == "empty"
    assert _oidc_inputs_state({"OAUTH_CLIENT_SECRET": "s"}) == "partial"
    ready_vars = {
        "OAUTH_CLIENT_SECRET": "secret",
        "KEYCLOAK_AUTH_HOSTNAME": "auth.example.com",
        "KEYCLOAK_REALM": "weaverai",
    }
    assert _oidc_inputs_state(ready_vars) == "ready"
    assert _oidc_inputs_ready(ready_vars) is True


def _sample_extra_env():
    return {
        "extraEnvVars": [
            {"name": "ENABLE_OAUTH_SIGNUP", "value": "false"},
            {"name": "OAUTH_CLIENT_ID", "value": "open-webui"},
            {"name": "OAUTH_CLIENT_SECRET", "value": "secret"},
            {"name": "OPENID_PROVIDER_URL", "value": "https://auth.example.com/realms/weaverai/.well-known/openid-configuration"},
            {"name": "OPENID_REDIRECT_URI", "value": "https://chat.example.com/oauth/oidc/callback"},
            {"name": "OAUTH_PROVIDER_NAME", "value": "Keycloak"},
        ]
    }


def test_finalize_optional_oidc_env_keeps_sso_when_configured():
    values = _sample_extra_env()
    variables = {
        "OAUTH_CLIENT_SECRET": "secret",
        "KEYCLOAK_AUTH_HOSTNAME": "auth.example.com",
        "KEYCLOAK_REALM": "weaverai",
    }
    _finalize_optional_oidc_env(values, variables, OPENWEBUI_PIPELINE)
    names = {e["name"] for e in values["extraEnvVars"]}
    assert "OAUTH_CLIENT_SECRET" in names
    oauth_signup = next(e for e in values["extraEnvVars"] if e["name"] == "ENABLE_OAUTH_SIGNUP")
    assert oauth_signup["value"] == "true"


def test_finalize_optional_oidc_env_strips_when_not_configured():
    values = _sample_extra_env()
    _finalize_optional_oidc_env(values, {}, OPENWEBUI_PIPELINE)
    names = {e["name"] for e in values["extraEnvVars"]}
    assert "OAUTH_CLIENT_SECRET" not in names
    assert "OPENID_PROVIDER_URL" not in names
    oauth_signup = next(e for e in values["extraEnvVars"] if e["name"] == "ENABLE_OAUTH_SIGNUP")
    assert oauth_signup["value"] == "false"


def test_prune_empty_extra_env_vars_drops_blank_and_placeholders():
    values = {
        "extraEnvVars": [
            {"name": "WEBUI_URL", "value": "https://chat.example.com"},
            {"name": "WEBUI_SECRET_KEY", "value": ""},
            {"name": "OAUTH_CLIENT_SECRET", "value": "$OAUTH_CLIENT_SECRET"},
            {"name": "COMMENT_STYLE", "value": "# $OAUTH_CLIENT_ID"},
        ]
    }
    _prune_empty_extra_env_vars(values)
    names = {e["name"] for e in values["extraEnvVars"]}
    assert names == {"WEBUI_URL"}


def test_prune_empty_extra_env_vars_handles_valuefrom_secretkeyref():
    values = {
        "extraEnvVars": [
            {
                "name": "DATABASE_URL",
                "valueFrom": {"secretKeyRef": {"name": "pg-secret", "key": "uri"}},
            },
            {
                "name": "UNRESOLVED_SECRET",
                "valueFrom": {"secretKeyRef": {"name": "$DATABASE_URL_SECRET_NAME", "key": "uri"}},
            },
            {
                "name": "EMPTY_SECRET_NAME",
                "valueFrom": {"secretKeyRef": {"name": "", "key": "uri"}},
            },
            {"name": "NO_SECRETKEYREF", "valueFrom": {}},
        ]
    }
    _prune_empty_extra_env_vars(values)
    names = {e["name"] for e in values["extraEnvVars"]}
    assert names == {"DATABASE_URL"}


def test_finalize_optional_oidc_env_strips_when_secret_missing():
    values = _sample_extra_env()
    variables = {
        "OAUTH_CLIENT_SECRET": "",
        "KEYCLOAK_AUTH_HOSTNAME": "auth.example.com",
        "KEYCLOAK_REALM": "weaverai",
    }
    _finalize_optional_oidc_env(values, variables, OPENWEBUI_PIPELINE)
    names = {e["name"] for e in values["extraEnvVars"]}
    assert "OAUTH_CLIENT_SECRET" not in names


def test_finalize_optional_oidc_env_skips_without_oidc_var_in_pipeline():
    values = _sample_extra_env()
    _finalize_optional_oidc_env(values, {}, {"vars": {"RELEASE_NAME": {"default": "x"}}})
    names = {e["name"] for e in values["extraEnvVars"]}
    assert "OAUTH_CLIENT_SECRET" in names
