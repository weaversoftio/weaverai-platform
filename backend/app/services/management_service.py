import os
import re
import shutil
import tempfile
import logging
from typing import List, Dict, Optional
from pathlib import Path, PurePosixPath

import yaml

logger = logging.getLogger(__name__)
from app.services import component_service
from app.catalog_paths import get_catalog_root
from app.config import settings


COMPONENT_TYPE_DIRS = {
    # Populated at import for key listing only; paths resolved dynamically.
    "components": None,
    "component": None,
    "generic": None,
    "common-bs": None,
    "databases-catalog": None,
    "chat": None,
    "code": None,
    "ui-monitoring": None,
    "automation": None,
    "documentation": None,
    "database": None,
    "gateway": None,
}

REGISTRY_HOST = settings.weaverai_registry_host


def _validate_component_type(component_type: str) -> str:
    normalized = (component_type or "").strip().lower()
    if normalized not in COMPONENT_TYPE_DIRS:
        raise ValueError(f"Invalid component type: {component_type}. Must be one of {list(COMPONENT_TYPE_DIRS.keys())}")
    return normalized


def _resolve_catalog_roots(component_type: str) -> List[Path]:
    normalized = (component_type or "").strip().lower()
    category_dirs = component_service.get_component_category_dirs()
    if normalized == "gateway":
        return [get_catalog_root() / "gateway"]

    categories = component_service._categories_for_component_type(normalized)
    if categories:
        return [category_dirs[c] for c in categories]

    if normalized in category_dirs:
        return [category_dirs[normalized]]

    raise ValueError(f"Invalid component type: {component_type}. Must be one of {list(COMPONENT_TYPE_DIRS.keys())}")


def _resolve_component_dir(component_type: str, name: str) -> Path:
    _validate_name(name)
    if (component_type or "").strip().lower() == "gateway":
        comp_dir = get_catalog_root() / "gateway" / name
        if not comp_dir.exists():
            raise FileNotFoundError(f"Component {name} not found in {component_type}")
        return comp_dir

    resolved = component_service.resolve_component_dir(name, component_type)
    if not resolved:
        raise FileNotFoundError(f"Component {name} not found in {component_type}")
    return resolved


def _validate_name(name: str):
    if not re.match(r'^[a-zA-Z0-9_-]+$', name):
        raise ValueError(f"Invalid component name: {name}")


def _validate_filename(filename: str):
    if '..' in filename or '/' in filename or '\\' in filename:
        raise ValueError(f"Invalid filename: {filename}")


def _is_binary_file(path: Path) -> bool:
    binary_extensions = {'.tgz', '.tar', '.gz', '.zip', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico'}
    if path.suffix.lower() in binary_extensions:
        return True
    try:
        with open(path, 'rb') as f:
            chunk = f.read(1024)
            if b'\x00' in chunk:
                return True
    except Exception:
        return True
    return False


def _list_component_files_recursive(comp_dir: Path) -> List[Dict]:
    """Recursively list files in a component directory (used for both the components list and the file browser, so counts stay consistent)."""
    files = []
    for f in sorted(comp_dir.rglob('*')):
        if not f.is_file():
            continue
        rel_parts = f.relative_to(comp_dir).parts
        if any(part.startswith('.') for part in rel_parts):
            continue
        rel_path = str(PurePosixPath(*rel_parts))
        files.append({
            "name": rel_path,
            "size": f.stat().st_size,
            "is_yaml": f.suffix in ('.yaml', '.yml'),
            "is_binary": _is_binary_file(f),
        })
    return files


def _resolve_component_file_path(
    component_type: str,
    name: str,
    relative_path: str,
    *,
    must_exist: bool = False,
) -> Path:
    """Resolve and validate a file path under a component directory."""
    _validate_component_type(component_type)
    _validate_name(name)
    if not relative_path or not str(relative_path).strip():
        raise ValueError("File path cannot be empty")

    normalized_path = str(relative_path).replace('\\', '/')
    if normalized_path.startswith('/'):
        raise ValueError(f"Invalid file path: {relative_path}")
    if '\x00' in normalized_path:
        raise ValueError("File path cannot contain null bytes")

    comp_dir = _resolve_component_dir(component_type, name)

    resolved_comp_dir = comp_dir.resolve()
    resolved_file_path = (comp_dir / normalized_path).resolve()
    try:
        resolved_file_path.relative_to(resolved_comp_dir)
    except ValueError as exc:
        raise ValueError(f"Invalid file path: {relative_path}") from exc

    if must_exist and not resolved_file_path.exists():
        raise FileNotFoundError(f"File {relative_path} not found in {component_type}/{name}")
    if resolved_file_path.exists() and not resolved_file_path.is_file():
        raise ValueError(f"Path is not a file: {relative_path}")

    return resolved_file_path


def list_all_components() -> List[Dict]:
    """List all components across all catalog directories with their files."""
    components = []
    for category, base_path in component_service.get_component_category_dirs().items():
        if not base_path.exists():
            continue
        for entry in sorted(base_path.iterdir()):
            if entry.is_dir() and not entry.name.startswith('.'):
                pipeline_path = entry / "pipeline.yaml"
                pipeline_info = {}
                if pipeline_path.exists():
                    try:
                        with open(pipeline_path, 'r') as f:
                            pipeline_data = yaml.safe_load(f)
                        if pipeline_data:
                            pipeline_info = {
                                "app_name": pipeline_data.get("app_name", entry.name),
                                "description": pipeline_data.get("description", ""),
                                "version": pipeline_data.get("version", ""),
                                "has_ui": pipeline_data.get("has_ui", False),
                            }
                    except Exception:
                        pass

                files = _list_component_files_recursive(entry)

                components.append({
                    "type": "component",
                    "legacy_type": "databases-catalog" if category == "database" else "common-bs",
                    "category": category,
                    "name": entry.name,
                    "app_name": pipeline_info.get("app_name", entry.name),
                    "description": pipeline_info.get("description", ""),
                    "version": pipeline_info.get("version", ""),
                    "has_ui": pipeline_info.get("has_ui", False),
                    "files": files,
                })

    gateway_dir = get_catalog_root() / "gateway"
    if gateway_dir.exists():
        for entry in sorted(gateway_dir.iterdir()):
            if not entry.is_dir() or entry.name.startswith('.'):
                continue
            pipeline_path = entry / "pipeline.yaml"
            pipeline_info = {}
            if pipeline_path.exists():
                try:
                    with open(pipeline_path, 'r') as f:
                        pipeline_data = yaml.safe_load(f)
                    if pipeline_data:
                        pipeline_info = {
                            "app_name": pipeline_data.get("app_name", entry.name),
                            "description": pipeline_data.get("description", ""),
                            "version": pipeline_data.get("version", ""),
                            "has_ui": pipeline_data.get("has_ui", False),
                        }
                except Exception:
                    pass

            files = _list_component_files_recursive(entry)

            components.append({
                "type": "component",
                "legacy_type": "gateway",
                "category": "gateway",
                "name": entry.name,
                "app_name": pipeline_info.get("app_name", entry.name),
                "description": pipeline_info.get("description", ""),
                "version": pipeline_info.get("version", ""),
                "has_ui": pipeline_info.get("has_ui", False),
                "files": files,
            })

    return components


def list_component_files(component_type: str, name: str) -> List[Dict]:
    """List all files in a component directory."""
    _validate_component_type(component_type)
    comp_dir = _resolve_component_dir(component_type, name)
    return _list_component_files_recursive(comp_dir)


def read_component_file(component_type: str, name: str, filename: str) -> str:
    """Read the content of a file in a component directory."""
    file_path = _resolve_component_file_path(component_type, name, filename, must_exist=True)
    if _is_binary_file(file_path):
        raise ValueError(f"Cannot read binary file: {filename}")
    with open(file_path, 'r') as f:
        return f.read()


def write_component_file(component_type: str, name: str, filename: str, content: str):
    """Write content to a file in a component directory."""
    file_path = _resolve_component_file_path(component_type, name, filename)
    if file_path.suffix in (".yaml", ".yml"):
        try:
            parsed = yaml.safe_load(content) if content.strip() else None
        except yaml.YAMLError as e:
            raise ValueError(f"Refusing to save {filename}: not valid YAML ({e})")
        if not parsed:
            raise ValueError(f"Refusing to save {filename}: content is empty or not valid YAML")
    # Ensure parent dirs exist for subdirectory files
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, 'w') as f:
        f.write(content)


def create_component_file(component_type: str, name: str, filename: str, content: str = ""):
    """Create a new text file in a component directory."""
    file_path = _resolve_component_file_path(component_type, name, filename)
    if file_path.exists():
        raise FileExistsError(f"File {filename} already exists in {component_type}/{name}")

    file_path.parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, 'w') as f:
        f.write(content)


def upload_component_file(component_type: str, name: str, filename: str, data: bytes):
    """Upload a file (text or binary) to a component directory."""
    file_path = _resolve_component_file_path(component_type, name, filename)
    if file_path.exists():
        raise FileExistsError(f"File {filename} already exists in {component_type}/{name}")

    file_path.parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, 'wb') as f:
        f.write(data)


def delete_component_file(component_type: str, name: str, filename: str):
    """Delete a file from a component directory."""
    file_path = _resolve_component_file_path(component_type, name, filename)
    if not file_path.exists():
        raise FileNotFoundError(f"File {filename} not found in {component_type}/{name}")

    os.remove(file_path)


def create_component(component_type: str, name: str) -> Dict:
    """Create a new component directory with a skeleton pipeline.yaml."""
    normalized = _validate_component_type(component_type)
    _validate_name(name)
    roots = _resolve_catalog_roots(normalized)
    if len(roots) != 1:
        raise ValueError(
            f"Component creation requires a concrete category. Use one of: {list(component_service.get_component_category_dirs().keys())}"
        )
    base_path = roots[0]

    comp_dir = base_path / name
    if comp_dir.exists():
        raise FileExistsError(f"Component {name} already exists in {component_type}")

    comp_dir.mkdir(parents=True)
    # Create skeleton pipeline.yaml
    skeleton = {
        "description": f"{name} component",
        "app_name": name,
        "version": "0.1.0",
        "has_ui": False,
        "vars": {
            "RELEASE_NAME": {
                "description": f"Helm release name for {name}",
                "default": name,
                "required": True,
            },
            "NAMESPACE": {
                "description": f"Kubernetes namespace where {name} will be installed",
                "default": "platform",
                "required": True,
            },
        },
        "install": [],
        "uninstall": [],
    }
    with open(comp_dir / "pipeline.yaml", 'w') as f:
        yaml.dump(skeleton, f, default_flow_style=False, sort_keys=False)

    return {"name": name, "type": component_type, "created": True}


def delete_component(component_type: str, name: str):
    """Delete an entire component directory."""
    _validate_component_type(component_type)
    comp_dir = _resolve_component_dir(component_type, name)
    if not comp_dir.exists():
        raise FileNotFoundError(f"Component {name} not found in {component_type}")

    shutil.rmtree(comp_dir)


def _find_image_blocks(data, path="", results=None):
    """Recursively find image blocks (repository + tag) in a YAML structure."""
    if results is None:
        results = []

    if isinstance(data, dict):
        # Check if this dict has the image pattern
        if "repository" in data and "tag" in data:
            results.append({
                "yaml_path": path,
                "repository": str(data["repository"]),
                "tag": str(data["tag"]),
                "pullPolicy": data.get("pullPolicy", ""),
            })
        # Check for nested 'image' keys
        for key, value in data.items():
            new_path = f"{path}.{key}" if path else key
            if key == "image" and isinstance(value, dict):
                _find_image_blocks(value, new_path, results)
            elif isinstance(value, dict):
                _find_image_blocks(value, new_path, results)
            elif isinstance(value, list):
                for i, item in enumerate(value):
                    _find_image_blocks(item, f"{new_path}[{i}]", results)

    return results


def _looks_like_helm_template(yaml_file: Path) -> bool:
    """Return True for Helm template files that are not plain YAML."""
    parts = yaml_file.parts
    if "templates" in parts:
        return True
    return False


def scan_component_images(component_type: str, name: str) -> List[Dict]:
    """Scan all YAML files in a component for image references."""
    _validate_component_type(component_type)
    comp_dir = _resolve_component_dir(component_type, name)

    all_images = []

    # Scan all YAML files recursively
    for yaml_file in sorted(comp_dir.rglob("*.yaml")) + sorted(comp_dir.rglob("*.yml")):
        if yaml_file.name.startswith('.'):
            continue
        # Skip Helm template manifests. They intentionally contain Go template syntax
        # and cannot be parsed with yaml.safe_load_all.
        if _looks_like_helm_template(yaml_file):
            continue
        try:
            with open(yaml_file, 'r') as f:
                docs = list(yaml.safe_load_all(f))

            rel_path = str(yaml_file.relative_to(comp_dir))
            for data in docs:
                if not data or not isinstance(data, dict):
                    continue
                images = _find_image_blocks(data)
                for img in images:
                    img["file"] = rel_path
                    all_images.append(img)
        except Exception as e:
            logger.warning(f"Failed to parse {yaml_file}: {e}")

    return all_images


async def push_image_to_registry(
    tar_path: str,
    repository: str,
    tag: str,
) -> Dict:
    """Push a docker image tar to the registry via skopeo (TLS verify off for Zot-style)."""
    from app.services.registry_push import push_docker_archive_to_single_ref

    dest_ref = f"{REGISTRY_HOST}/{repository}:{tag}"
    logger.info("Pushing image to %s", dest_ref)
    return await push_docker_archive_to_single_ref(
        tar_path,
        dest_ref,
        dest_tls_verify=False,
    )


def preview_image_update(
    component_type: str,
    name: str,
    file: str,
    yaml_path: str,
    old_tag: str,
    new_tag: str,
) -> Dict:
    """Generate a preview diff of the tag change in a YAML file."""
    _validate_component_type(component_type)
    comp_dir = _resolve_component_dir(component_type, name)
    file_path = comp_dir / file
    if not file_path.exists():
        raise FileNotFoundError(f"File {file} not found")

    with open(file_path, 'r') as f:
        original_content = f.read()

    # Find and replace the specific tag occurrence
    # We use a targeted regex that looks for the tag line near the repository context
    new_content = _replace_tag_in_yaml(original_content, yaml_path, old_tag, new_tag)

    if new_content == original_content:
        return {
            "changed": False,
            "message": f"Tag {old_tag} not found at path {yaml_path}",
        }

    # Generate a simple diff
    old_lines = original_content.splitlines()
    new_lines = new_content.splitlines()
    diff_lines = []
    for i, (old_line, new_line) in enumerate(zip(old_lines, new_lines)):
        if old_line != new_line:
            diff_lines.append({
                "line": i + 1,
                "old": old_line,
                "new": new_line,
            })

    return {
        "changed": True,
        "file": file,
        "yaml_path": yaml_path,
        "old_tag": old_tag,
        "new_tag": new_tag,
        "diff": diff_lines,
        "new_content": new_content,
    }


def apply_image_update(
    component_type: str,
    name: str,
    file: str,
    yaml_path: str,
    old_tag: str,
    new_tag: str,
) -> Dict:
    """Apply a tag change to a YAML file."""
    _validate_component_type(component_type)
    comp_dir = _resolve_component_dir(component_type, name)
    file_path = comp_dir / file
    if not file_path.exists():
        raise FileNotFoundError(f"File {file} not found")

    with open(file_path, 'r') as f:
        original_content = f.read()

    new_content = _replace_tag_in_yaml(original_content, yaml_path, old_tag, new_tag)

    if new_content == original_content:
        return {
            "success": False,
            "message": f"Tag {old_tag} not found at path {yaml_path}",
        }

    with open(file_path, 'w') as f:
        f.write(new_content)

    return {
        "success": True,
        "file": file,
        "old_tag": old_tag,
        "new_tag": new_tag,
        "message": f"Updated tag from {old_tag} to {new_tag} in {file}",
    }


def _replace_tag_in_yaml(content: str, yaml_path: str, old_tag: str, new_tag: str) -> str:
    """Replace a specific tag value in YAML content while preserving formatting.

    Uses the yaml_path to build context-aware regex that targets the correct
    image block, avoiding false positives when the same tag appears multiple times.
    """
    lines = content.splitlines(True)

    # Extract the parent key from the yaml_path to build context
    # e.g., "clickhouse.zookeeper.image" -> look for "image:" block
    # under the right indentation context
    path_parts = [p for p in yaml_path.replace(']', '').split('.') if p and '[' not in p]

    # Strategy: find lines matching "tag: <old_tag>" and verify
    # they're under the correct YAML path context
    tag_pattern = re.compile(r'^(\s*)tag:\s*["\']?' + re.escape(str(old_tag)) + r'["\']?\s*$')

    for i, line in enumerate(lines):
        m = tag_pattern.match(line)
        if not m:
            continue

        tag_indent = len(m.group(1))

        # Verify this tag line is under the correct path context
        if _verify_yaml_context(lines, i, tag_indent, path_parts):
            # Replace the tag value, preserving quotes and formatting
            lines[i] = re.sub(
                r'(tag:\s*)["\']?' + re.escape(str(old_tag)) + r'["\']?',
                r'\g<1>' + str(new_tag),
                lines[i],
            )
            break

    return ''.join(lines)


def _verify_yaml_context(lines: list, tag_line_idx: int, tag_indent: int, path_parts: list) -> bool:
    """Verify that a tag line at the given index is under the expected YAML path."""
    if not path_parts:
        return True

    # Walk backwards from the tag line to verify context
    expected_parts = list(path_parts)

    # The tag should be inside an "image:" block (or directly if path ends with image)
    # Walk up the indent levels
    current_indent = tag_indent
    for i in range(tag_line_idx - 1, -1, -1):
        line = lines[i]
        stripped = line.lstrip()
        if not stripped or stripped.startswith('#'):
            continue

        line_indent = len(line) - len(stripped)
        if line_indent < current_indent:
            # This is a parent key
            key = stripped.split(':')[0].strip().rstrip(':')
            if expected_parts and key == expected_parts[-1]:
                expected_parts.pop()
                if not expected_parts:
                    return True
            current_indent = line_indent

    # If we consumed all expected parts, it's a match
    return len(expected_parts) == 0
