import subprocess
import os
import sys
from pathlib import Path
from typing import Dict, Tuple, Optional
import json


def execute_pipeline(
    component_name: str,
    pipeline_type: str,  # 'install' or 'uninstall'
    cluster_api_url: str,
    cluster_token: str,
    component_version: Optional[str] = None,
    chart_path: Optional[str] = None,
    namespace: str = "default",
    values: Optional[dict] = None
) -> Tuple[bool, str]:
    """
    Execute a component pipeline script (install.py or uninstall.py).
    
    Args:
        component_name: Name of the component
        pipeline_type: 'install' or 'uninstall'
        cluster_api_url: Kubernetes API URL
        cluster_token: Authentication token
        component_version: Version of the component
        chart_path: Path to the Helm chart file
        namespace: Kubernetes namespace
        values: Helm values override dict
    
    Returns:
        Tuple[bool, str]: (success, logs/output)
    """
    # Get the component directory
    base_path = Path(__file__).parent.parent
    component_dir = base_path / "components" / component_name
    
    if not component_dir.exists():
        return False, f"Component directory not found: {component_dir}"
    
    # Determine pipeline script path
    pipeline_script = component_dir / f"{pipeline_type}.py"
    
    if not pipeline_script.exists():
        return False, f"Pipeline script not found: {pipeline_script}"
    
    # Prepare environment variables for the pipeline script
    env = os.environ.copy()
    env["CLUSTER_API_URL"] = cluster_api_url
    env["CLUSTER_TOKEN"] = cluster_token
    env["COMPONENT_NAME"] = component_name
    env["NAMESPACE"] = namespace
    
    if component_version:
        env["COMPONENT_VERSION"] = component_version
    
    if chart_path:
        env["CHART_PATH"] = str(chart_path)
    
    if values:
        env["HELM_VALUES"] = json.dumps(values)
    
    # Execute the pipeline script
    try:
        result = subprocess.run(
            [sys.executable, str(pipeline_script)],
            cwd=str(component_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=600  # 10 minute timeout
        )
        
        output = result.stdout + result.stderr
        
        if result.returncode == 0:
            return True, output
        else:
            return False, output
            
    except subprocess.TimeoutExpired:
        return False, "Pipeline execution timed out after 10 minutes"
    except Exception as e:
        return False, f"Error executing pipeline: {str(e)}"

