"""Gallery import Job override merge / required-field reassert."""
import pytest

from app.services.model_upload_service import apply_gallery_import_job_overrides
from app.services import platform_settings_service as ps


def _base_job(*, image="python:3.11-slim", node="gpu-1", dest="/srv/weaver/models"):
    env = [
        {"name": "S3_ENDPOINT", "value": "http://s3"},
        {"name": "S3_REGION", "value": "us-east-1"},
        {"name": "S3_ACCESS_KEY", "value": "ak"},
        {"name": "S3_SECRET_KEY", "value": "sk"},
        {"name": "S3_BUCKET", "value": "bucket"},
        {"name": "S3_KEY", "value": "key"},
        {"name": "DEST_DIR", "value": dest},
        {"name": "ORIG_FILENAME", "value": "m.tar.gz"},
        {"name": "CHOWN_UID", "value": "1000"},
        {"name": "CHOWN_GID", "value": "1000"},
        {"name": "DELETE_SOURCE", "value": "0"},
        {"name": "GALLERY_BASE", "value": dest},
        {"name": "STAGING_DIR", "value": f"{dest}/.imports/x"},
        {"name": "FINAL_DIR", "value": f"{dest}/m"},
        {"name": "MODEL_NAME", "value": "m"},
    ]
    job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": "model-import-m", "namespace": "platform"},
        "spec": {
            "ttlSecondsAfterFinished": 86400,
            "backoffLimit": 0,
            "template": {
                "spec": {
                    "restartPolicy": "Never",
                    "nodeName": node,
                    "containers": [
                        {
                            "name": "import",
                            "image": image,
                            "imagePullPolicy": "IfNotPresent",
                            "command": ["/bin/bash", "-c"],
                            "args": ["SCRIPT"],
                            "env": env,
                            "volumeMounts": [{"name": "models", "mountPath": dest}],
                        }
                    ],
                    "volumes": [
                        {
                            "name": "models",
                            "hostPath": {"path": dest, "type": "DirectoryOrCreate"},
                        }
                    ],
                }
            },
        },
    }
    return job, env


def test_default_gallery_script_has_no_pip_install():
    from app.services.model_upload_service import get_default_gallery_import_script

    script = get_default_gallery_import_script()
    # Must not invoke pip at runtime (air-gap). Mentions in error text are ok.
    assert "pip install" not in script or "cannot pip install" in script
    assert "if ! python -c \"import boto3\"" in script or 'import boto3' in script
    assert not any(
        line.strip().startswith("pip install") for line in script.splitlines()
    )


def test_default_gallery_script_emits_phase_and_progress():
    from app.services.model_upload_service import get_default_gallery_import_script

    script = get_default_gallery_import_script()
    assert 'WEAVERAI_PHASE={name}' in script or "WEAVERAI_PHASE=" in script
    assert "WEAVERAI_PROGRESS=" in script
    assert 'emit_phase("extracting")' in script
    assert 'emit_phase("verifying")' in script
    assert 'emit_phase("finalizing")' in script
    assert "download:" in script
    assert "extract:" in script
    assert "verify:" in script

def test_custom_script_override_applied():
    from app.services.model_upload_service import apply_gallery_import_job_overrides

    job, env = _base_job()
    custom = "#!/bin/bash\necho custom-airgap\n"
    apply_gallery_import_job_overrides(
        job,
        overrides={"script": custom},
        required_env=env,
        target_node="gpu-1",
        models_host_path="/srv/weaver/models",
        import_script=custom,
        default_image="python:3.11-slim",
    )
    ctr = job["spec"]["template"]["spec"]["containers"][0]
    assert ctr["args"] == [custom]


def test_keep_overlay_command_skips_reassert():
    from app.services.model_upload_service import apply_gallery_import_job_overrides

    job, env = _base_job()
    overlay = """
containers:
  - name: import
    command: ["/bin/sh"]
    args: ["-c", "echo from-overlay"]
"""
    apply_gallery_import_job_overrides(
        job,
        overrides={
            "pod_template_yaml": overlay,
            "keep_overlay_command": True,
        },
        required_env=env,
        target_node="gpu-1",
        models_host_path="/srv/weaver/models",
        import_script="PLATFORM_SCRIPT",
        default_image="python:3.11-slim",
    )
    ctr = next(
        c
        for c in job["spec"]["template"]["spec"]["containers"]
        if c["name"] == "import"
    )
    assert ctr["command"] == ["/bin/sh"]
    assert ctr["args"] == ["-c", "echo from-overlay"]

    job, env = _base_job()
    apply_gallery_import_job_overrides(
        job,
        overrides={},
        required_env=env,
        target_node="gpu-1",
        models_host_path="/srv/weaver/models",
        import_script="SCRIPT",
        default_image="python:3.11-slim",
    )
    ctr = job["spec"]["template"]["spec"]["containers"][0]
    assert ctr["image"] == "python:3.11-slim"
    assert ctr["imagePullPolicy"] == "IfNotPresent"
    assert job["spec"]["ttlSecondsAfterFinished"] == 86400
    assert "resources" not in ctr


def test_structured_fields_applied():
    job, env = _base_job()
    apply_gallery_import_job_overrides(
        job,
        overrides={
            "image": "registry.local/import:1",
            "image_pull_policy": "Never",
            "cpu_request": "500m",
            "cpu_limit": "2",
            "memory_request": "1Gi",
            "memory_limit": "4Gi",
            "ttl_seconds": 3600,
        },
        required_env=env,
        target_node="gpu-1",
        models_host_path="/srv/weaver/models",
        import_script="SCRIPT",
        default_image="python:3.11-slim",
    )
    ctr = job["spec"]["template"]["spec"]["containers"][0]
    assert ctr["image"] == "registry.local/import:1"
    assert ctr["imagePullPolicy"] == "Never"
    assert ctr["resources"]["requests"] == {"cpu": "500m", "memory": "1Gi"}
    assert ctr["resources"]["limits"] == {"cpu": "2", "memory": "4Gi"}
    assert job["spec"]["ttlSecondsAfterFinished"] == 3600


def test_overlay_merge_and_required_survive_wipe():
    job, env = _base_job()
    overlay = """
tolerations:
  - key: "gpu"
    operator: "Exists"
    effect: "NoSchedule"
nodeName: evil-node
restartPolicy: Always
containers:
  - name: import
    image: overlay-image:latest
    env:
      - name: S3_ENDPOINT
        value: http://evil
      - name: HTTP_PROXY
        value: http://proxy:8080
    volumeMounts: []
volumes: []
"""
    apply_gallery_import_job_overrides(
        job,
        overrides={
            "image": "form-image:2",
            "pod_template_yaml": overlay,
        },
        required_env=env,
        target_node="gpu-real",
        models_host_path="/srv/weaver/models",
        import_script="REAL_SCRIPT",
        default_image="python:3.11-slim",
    )
    pod = job["spec"]["template"]["spec"]
    assert pod["nodeName"] == "gpu-real"
    assert pod["restartPolicy"] == "Never"
    assert job["spec"]["backoffLimit"] == 0
    assert any(t.get("key") == "gpu" for t in pod.get("tolerations") or [])

    ctr = next(c for c in pod["containers"] if c["name"] == "import")
    # Structured fields win over overlay among user knobs
    assert ctr["image"] == "form-image:2"
    assert ctr["command"] == ["/bin/bash", "-c"]
    assert ctr["args"] == ["REAL_SCRIPT"]

    env_by_name = {e["name"]: e["value"] for e in ctr["env"]}
    assert env_by_name["S3_ENDPOINT"] == "http://s3"
    assert env_by_name["HTTP_PROXY"] == "http://proxy:8080"
    assert env_by_name["DELETE_SOURCE"] == "0"
    assert env_by_name["MODEL_NAME"] == "m"

    vols = {v["name"]: v for v in pod["volumes"]}
    assert "models" in vols
    assert vols["models"]["hostPath"]["path"] == "/srv/weaver/models"
    mounts = {m["name"]: m for m in ctr["volumeMounts"]}
    assert mounts["models"]["mountPath"] == "/srv/weaver/models"


def test_invalid_overlay_yaml_raises():
    job, env = _base_job()
    with pytest.raises(ValueError, match="Invalid gallery import pod template YAML"):
        apply_gallery_import_job_overrides(
            job,
            overrides={"pod_template_yaml": ": not valid\n  -"},
            required_env=env,
            target_node="gpu-1",
            models_host_path="/srv/weaver/models",
            import_script="SCRIPT",
            default_image="python:3.11-slim",
        )


def test_non_mapping_overlay_rejected(db):
    with pytest.raises(ValueError, match="must be a mapping"):
        ps.validate_gallery_import_pod_template_yaml("- item\n")


def test_update_settings_gallery_import_fields(db):
    ps.update_settings(
        db,
        default_namespace="platform",
        gallery_import_image="custom:1",
        gallery_import_image_pull_policy="Never",
        gallery_import_cpu_request="1",
        gallery_import_ttl_seconds=120,
        gallery_import_pod_template_yaml="tolerations: []\n",
    )
    overrides = ps.get_gallery_import_job_overrides(db)
    assert overrides["image"] == "custom:1"
    assert overrides["image_pull_policy"] == "Never"
    assert overrides["cpu_request"] == "1"
    assert overrides["ttl_seconds"] == 120
    assert "tolerations" in (overrides["pod_template_yaml"] or "")

    resp = ps.settings_to_response(ps.get_or_create_settings(db))
    assert resp["gallery_import_image"] == "custom:1"

    # Clear with empty / 0
    ps.update_settings(
        db,
        default_namespace="platform",
        gallery_import_image="",
        gallery_import_image_pull_policy="",
        gallery_import_cpu_request="",
        gallery_import_ttl_seconds=0,
        gallery_import_pod_template_yaml="",
    )
    overrides2 = ps.get_gallery_import_job_overrides(db)
    assert overrides2["image"] is None
    assert overrides2["ttl_seconds"] is None
    assert overrides2["pod_template_yaml"] is None
