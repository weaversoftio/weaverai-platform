# Security Policy

## Reporting a vulnerability

**Please do not report security vulnerabilities through public GitHub issues, discussions or pull requests.**

Report them privately through GitHub's
[private vulnerability reporting](https://github.com/weaversoftio/weaverai-platform/security/advisories/new)
(**Security → Report a vulnerability** on the repository page).

Please include:

- the affected component (backend, frontend, MCP server, installer, a catalog app) and version or commit;
- a description of the issue and its impact;
- steps to reproduce or a proof of concept;
- any suggested fix or mitigation.

## What to expect

- We acknowledge new reports within **3 business days**.
- We send an initial assessment within **10 business days**.
- We work on a fix and coordinate disclosure with you. We are happy to credit reporters in the release notes
  unless you prefer to stay anonymous.

## Supported versions

Security fixes go into the latest released version on `main`. Older releases are not patched unless
stated otherwise.

## Scope

In scope: code in this repository (backend, frontend, `mcp/`, installer scripts, and the catalog pipeline
definitions and values).

Out of scope: vulnerabilities in third-party applications and container images installed from the catalog.
Please report those to the upstream project. That said, tell us if our default configuration of a third-party app
is insecure.

## Hardening reminders for operators

- Change every `CHANGE_ME_…` default (pipeline variables marked `sensitive`) before installing an app.
- Put the platform behind TLS and enable Keycloak SSO for multi-user installs.
- Keep the platform and catalog apps up to date.
