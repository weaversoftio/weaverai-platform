"""
title: WeaverAI Skills
author: WeaverAI Platform
author_url: https://github.com/weaversoftio
version: 0.1.0
required_open_webui_version: 0.5.0
license: Apache-2.0
description: Progressive-disclosure access to Agent Skills published in the WeaverAI Platform catalog.
"""

# Managed by the WeaverAI Platform. Edits made here are overwritten on the next sync.
#
# Progressive disclosure (Anthropic Agent Skills):
#   1. list_skills()               -> names + one-line descriptions only (cheap, always safe)
#   2. load_skill(name)            -> the full SKILL.md for ONE skill
#   3. read_skill_file(name, path) -> one bundled resource (script / reference / asset)
#
# Which skills are visible is decided by the platform, from the service token in
# the valves below: each Open WebUI instance sees only the skills attached to it.

from typing import Optional

import requests
from pydantic import BaseModel, Field


class Tools:
    class Valves(BaseModel):
        platform_url: str = Field(
            default="http://platform-backend.platform.svc:9000",
            description="Base URL of the WeaverAI Platform backend.",
        )
        api_token: str = Field(
            default="",
            description="WeaverAI service token (wpat_...) bound to this Open WebUI instance.",
        )
        request_timeout: int = Field(
            default=20,
            description="HTTP timeout in seconds for calls to the platform.",
        )
        max_chars: int = Field(
            default=60000,
            description="Maximum characters returned to the model from a single call.",
        )
        verify_tls: bool = Field(
            default=True,
            description="Verify TLS certificates when platform_url is https.",
        )

    def __init__(self):
        self.valves = self.Valves()
        self.citation = False

    # ---- internals (leading underscore => not exposed to the model) --------

    def _request(self, path: str, params: Optional[dict] = None):
        """GET the platform. Returns (ok, payload_or_message) — never raises."""
        if not self.valves.api_token:
            return False, (
                "WeaverAI Skills is not configured: no API token. "
                "Ask a platform administrator to re-sync this tool."
            )
        url = self.valves.platform_url.rstrip("/") + path
        try:
            resp = requests.get(
                url,
                params=params or {},
                headers={
                    "Authorization": "Bearer " + self.valves.api_token,
                    "Accept": "application/json",
                },
                timeout=self.valves.request_timeout,
                verify=self.valves.verify_tls,
            )
        except requests.exceptions.Timeout:
            return False, "The WeaverAI Platform did not respond in time. Try again shortly."
        except requests.exceptions.RequestException as exc:
            return False, "Could not reach the WeaverAI Platform: {}".format(exc)

        if resp.status_code in (401, 403):
            return False, (
                "The WeaverAI Platform rejected this instance's credentials. "
                "Ask an administrator to re-sync the Skills tool."
            )
        if resp.status_code == 404:
            return False, "Not found. It may not exist, or may not be available to this workspace."
        if resp.status_code >= 400:
            return False, "WeaverAI Platform error {}.".format(resp.status_code)

        try:
            return True, resp.json()
        except ValueError:
            return True, resp.text

    def _clip(self, text: str) -> str:
        limit = max(1000, int(self.valves.max_chars))
        if len(text) <= limit:
            return text
        return text[:limit] + (
            "\n\n[truncated at {} characters — use read_skill_file to fetch specific "
            "resources instead]".format(limit)
        )

    # ---- model-facing tools ------------------------------------------------

    def list_skills(self) -> str:
        """
        List the Agent Skills available to this workspace, with a one-line description each.

        Call this first, before answering a request that might benefit from a specialised
        procedure. It returns only names and descriptions, never full instructions.
        If a listed skill matches the task, call load_skill with its name to read it.

        :return: A markdown list of "name — description" entries, or a message if none exist.
        """
        ok, payload = self._request("/api/skills/agent/list")
        if not ok:
            return str(payload)

        skills = payload.get("skills", []) if isinstance(payload, dict) else []
        if not skills:
            return "No Agent Skills are attached to this workspace."

        lines = ["Available Agent Skills (call load_skill(name) to read one in full):", ""]
        for item in skills:
            name = item.get("name", "?")
            desc = (item.get("description") or "").strip().replace("\n", " ")
            version = item.get("version")
            suffix = " (v{})".format(version) if version else ""
            lines.append("- **{}**{} — {}".format(name, suffix, desc))
        return self._clip("\n".join(lines))

    def load_skill(self, name: str, version: Optional[str] = None) -> str:
        """
        Load the full instructions (SKILL.md) for one Agent Skill, and list its bundled files.

        Use this only after list_skills has shown that the skill is relevant. Follow the
        returned instructions for the rest of the task. If the instructions reference a
        bundled file, fetch it with read_skill_file.

        :param name: Exact skill name as returned by list_skills.
        :param version: Optional specific version. Omit to use the version this workspace uses.
        :return: The skill's SKILL.md contents followed by its file listing.
        """
        clean = (name or "").strip()
        if not clean:
            return "A skill name is required. Call list_skills to see the available names."

        params = {"version": version} if version else None
        ok, payload = self._request("/api/skills/agent/" + clean, params)
        if not ok:
            return str(payload)
        if not isinstance(payload, dict):
            return "Unexpected response from the WeaverAI Platform."

        body = payload.get("skill_md") or ""
        files = [f for f in payload.get("files", []) if not f.get("is_dir")]
        out = [
            "# Skill: {} (v{})".format(payload.get("name", clean), payload.get("version", "?")),
            "",
            body,
        ]
        if files:
            out += ["", "## Bundled files (fetch with read_skill_file)", ""]
            out += ["- {} ({} bytes)".format(f.get("path"), f.get("size", 0)) for f in files]
        return self._clip("\n".join(out))

    def read_skill_file(self, name: str, path: str, version: Optional[str] = None) -> str:
        """
        Read one file bundled with an Agent Skill, such as a script, reference, or asset.

        Only call this for paths that load_skill listed for that skill. Paths are relative
        to the skill's own directory, for example "scripts/analyse.py" or "references/api.md".

        :param name: Exact skill name as returned by list_skills.
        :param path: Path of the bundled file, relative to the skill directory.
        :param version: Optional specific version. Omit to use the version this workspace uses.
        :return: The file's text contents, or an explanatory message if it cannot be read.
        """
        clean_name = (name or "").strip()
        clean_path = (path or "").strip().lstrip("/")
        if not clean_name or not clean_path:
            return "Both a skill name and a file path are required."
        if ".." in clean_path.split("/"):
            return "Invalid path: parent-directory references are not allowed."

        params = {"path": clean_path}
        if version:
            params["version"] = version
        ok, payload = self._request("/api/skills/agent/" + clean_name + "/file", params)
        if not ok:
            return str(payload)

        if isinstance(payload, dict):
            if payload.get("binary"):
                return "'{}' is a binary file ({} bytes) and cannot be shown as text.".format(
                    clean_path, payload.get("size", 0)
                )
            content = payload.get("content", "")
            header = "# {} :: {}".format(clean_name, clean_path)
            if payload.get("truncated"):
                header += "  (truncated)"
            return self._clip(header + "\n\n" + content)
        return self._clip(str(payload))
