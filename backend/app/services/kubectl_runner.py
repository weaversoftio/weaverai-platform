"""Shared kubectl execution (avoids circular imports between inference and huggingface services)."""
import os
import subprocess
import tempfile
from typing import Optional, Tuple


def _create_kubeconfig(cluster_api_url: str, cluster_token: str) -> str:
    """Create a temporary kubeconfig file and return its path."""
    kubeconfig_content = f"""apiVersion: v1
kind: Config
clusters:
- cluster:
    server: {cluster_api_url}
    insecure-skip-tls-verify: true
  name: weaverai-cluster
contexts:
- context:
    cluster: weaverai-cluster
    user: weaverai-user
  name: weaverai-context
current-context: weaverai-context
users:
- name: weaverai-user
  user:
    token: {cluster_token}
"""
    fd, kubeconfig_path = tempfile.mkstemp(suffix=".yaml", prefix="kubeconfig-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(kubeconfig_content)
    except Exception:
        os.close(fd)
        raise
    return kubeconfig_path


def run_kubectl(
    cmd: list,
    cluster_api_url: str,
    cluster_token: str,
    stdin_data: Optional[str] = None,
    timeout: int = 300,
) -> Tuple[bool, str]:
    """Run a kubectl command with cluster credentials."""
    kubeconfig_path = _create_kubeconfig(cluster_api_url, cluster_token)
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig_path

    try:
        full_cmd = ["kubectl"] + cmd
        result = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            input=stdin_data,
        )
        success = result.returncode == 0
        output = result.stdout + result.stderr
        return success, output
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except Exception as e:
        return False, str(e)
    finally:
        try:
            if os.path.exists(kubeconfig_path):
                os.unlink(kubeconfig_path)
        except Exception:
            pass


def run_kubectl_cp(
    local_path: str,
    remote_path: str,
    cluster_api_url: str,
    cluster_token: str,
    timeout: int = 600,
) -> Tuple[bool, str]:
    """Copy a local file into a pod (remote_path: namespace/pod:path)."""
    return run_kubectl(
        ["cp", local_path, remote_path],
        cluster_api_url,
        cluster_token,
        timeout=timeout,
    )


def stream_file_to_pod(
    local_path: str,
    namespace: str,
    pod_name: str,
    remote_path: str,
    cluster_api_url: str,
    cluster_token: str,
    timeout: int = 600,
) -> Tuple[bool, str]:
    """Stream a local file into a pod via kubectl exec (reliable on Windows)."""
    if not remote_path.startswith("/") or ";" in remote_path or "`" in remote_path:
        return False, "invalid remote path"
    kubeconfig_path = _create_kubeconfig(cluster_api_url, cluster_token)
    env = os.environ.copy()
    env["KUBECONFIG"] = kubeconfig_path
    try:
        with open(local_path, "rb") as src:
            result = subprocess.run(
                [
                    "kubectl",
                    "exec",
                    "-i",
                    "-n",
                    namespace,
                    pod_name,
                    "--",
                    "sh",
                    "-c",
                    f"cat > '{remote_path}'",
                ],
                stdin=src,
                capture_output=True,
                env=env,
                timeout=timeout,
            )
        output = (result.stdout or b"").decode("utf-8", errors="replace")
        output += (result.stderr or b"").decode("utf-8", errors="replace")
        return result.returncode == 0, output.strip() or "failed to stream file to pod"
    except subprocess.TimeoutExpired:
        return False, "Command timed out"
    except OSError as exc:
        return False, str(exc)
    finally:
        try:
            if os.path.exists(kubeconfig_path):
                os.unlink(kubeconfig_path)
        except Exception:
            pass
