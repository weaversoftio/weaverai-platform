# Skill: Agentic Application Delivery

Paste into Open WebUI as the AppPilot delivery skill (use with the AppPilot system prompt).

## Purpose

Safely create, modify, build, deploy, and verify custom apps on the WeaverAI Platform — **AppPilot MCP only**. Wait for CI, then give the live URL. Do not use Open Terminal preview.

Use this skill whenever the user asks to:

- Create an application
- Modify an existing application
- Improve the UI or add a feature
- Deploy or redeploy an application
- Inspect build or runtime status
- Roll back to a previous image/version
- Delete an application

---

## Platform model (read first)

- **One deploy path per app.** There is no preview / staging / production environment.
- App identity is a kebab-case **name** (Gitea `apps/<name>` + platform custom component).
- Live URL defaults to `https://{name}.{PLATFORM_BASE_DOMAIN}` after successful deploy. **Always print this URL** when CI + install succeed.
- Do **not** use Open Terminal Ports, Vite, `npm run dev`, or localhost preview (blank iframe).
- **`app_create` seeds a stock template only.** Write the real UI with `write_file` / `edit_file`, then `commit_and_push`.
- Branch is **`main`**. Do not invent namespaces, environments, or alternate hosts.
- Never `curl` skill-bridge / kubectl as a stand-in for AppPilot.
- In Open WebUI, tools are **prefixed** (e.g. `app-pilot_mcp_app_create`). Match by suffix. If `app_list` works, create/build/deploy tools are available — **never claim they are missing**.

### Approved tools

| Intent | Tools (use OWUI-prefixed names) |
|--------|--------|
| Create / deploy | `app_create` (if needed) → `write_file` → `commit_and_push` → `ci_run_watch` → `app_status` → **print live URL** |
| List / inspect | `app_list`, `app_status`, `app_logs` |
| Edit | `list_files`, `read_file`, `write_file`, `edit_file` → `commit_and_push` → CI → verify |
| Rebuild | `app_build` → `ci_run_watch` → `app_status` |
| Deploy known image | `app_deploy` (needs `image_repository` + `image_tag`) |
| Delete | `app_delete` (explicit user confirmation once) |
| CI | `ci_status`, `ci_logs`, `ci_run_watch` |

There is no `app_update`: edit files, then `commit_and_push`.

On “create / deploy the app”: `app_list` → `app_create` (new) or `write_file` + `commit_and_push` (existing) → `ci_run_watch` → print `https://{name}.{PLATFORM_BASE_DOMAIN}`. Do not end the turn saying tools are unavailable or that CI is still running.

---

## Required inputs

Before starting, resolve:

```text
name          # kebab-case app / repo / component
template      # react | fastapi — only for brand-new apps
```

**Infer aggressively:**

- Name from the user message, chat context, or local project name (e.g. `openwebui-tool-tester`).
- Template: UI / Vite / port 3xxx → `react`; Python API → `fastapi`.

Call `app_list` to see if the name already exists.

**Ask at most one question** only if you cannot proceed (unknown template for a new app, or delete confirmation).

**Do not ask about:** environment, preview vs production, branch, hostname, namespace, or “which project?” when a name is already in context.

Never invent a different repository or component name than the one in context.

---

## Operating modes

There are **no** Draft / Preview / Production modes.

| User intent | Behavior |
|-------------|----------|
| Create / change an app | AppPilot `write_file` + commit + CI + **live URL**. No Open Terminal preview |
| Create empty app from scratch | `app_create` → customize with `write_file` → CI → URL. Template-only is incomplete when the user asked for a real UI |
| Change the app | Edit AppPilot files (or re-copy from local) → commit → CI → verify |
| Just look / status | `app_status` / `app_logs` / `ci_status` only |
| Delete | Confirm once, then `app_delete` |

Act with tools; do not wait for an “environment” choice.

---

## Execution trajectory

### A) Create / publish (default)

```text
1. Infer name (+ react/fastapi)
2. app_list — app_create only if missing
3. write_file / edit_file the real UI (do not leave Hello)
4. commit_and_push
5. ci_run_watch
6. On CI fail: ci_logs, stop, explain
7. app_status
8. Print https://{name}.{PLATFORM_BASE_DOMAIN}
```

Stopping after `app_create` + first CI = **wrong app** (stock template). Incomplete.
Never use Open Terminal / Ports / Vite instead of this URL.

### C) Rebuild only (AppPilot already has the right code)

```text
1. app_status
2. app_build  OR  app_deploy(...) if image tag known
3. Verify → report
```

Do not skip verify after deploy.

---

## Step notes

### Inspect

Use `app_list`, `app_status`, `list_files`, `ci_status`. Record whether a healthy install already exists before changing anything.

### Plan

Keep it short. Example:

```text
I’ll:
1. Create openwebui-tool-tester with the react template.
2. Wait for CI to build and deploy.
3. Confirm status and share the live URL.
```

### Apply changes

Modify only relevant files. Preserve project structure, Dockerfile/CI, non-root runtime, and template port unless the user asked to change them.

**CI / Docker hard rules (cluster without internet egress):**
- Keep `.gitea/workflows/ci.yml` and `.gitea/workflows/build.yml` as the seeded kaniko pipelines. Do **not** replace them with `actions/setup-node` / `npm install` / `npm run build` workflow steps (those hang forever downloading Node).
- Do **not** rewrite Dockerfile `FROM` to `node:*`, `nginx:alpine`, or Docker Hub — keep `${REGISTRY_HOST}/weaverai/kaniko-node` and `${REGISTRY_HOST}/library/nginx`.
- For React apps, keep `@vitejs/plugin-react` and `vite` in `package.json` `dependencies` (Vite loads the plugin at build time inside the image).

### Validate

Local `npm install` / `npm run build` belong in **Open Terminal** (`run_command`). AppPilot has **no** `run_bash`. After publish:

- Let **CI** be the platform build gate after `commit_and_push` / `app_create` / `app_build`
- On CI failure, use `ci_logs` and offer repair (edit → push again)

Do not `curl` skill-bridge as a substitute for either sandbox or AppPilot.

### Diff / version

- Prefer a clear commit message describing the change (human-readable “version” summary).
- Associate: name, commit (if returned), CI run, image tag (when known), `app_status`.
- Do not invent version databases or environment fields.

### Commit and push

- Branch: `main`. No force-push.
- Successful push ≠ successful deployment.

### Wait for CI

Required: CI conclusion success. On failure: stop, keep explaining last known good state, show/offer logs.

### Image / deploy

- Prefer CI’s AppPilot install path (wired in the seeded workflow).
- Use `app_deploy` only when you already have repository + tag.
- Do not invent registry inspect tools you do not have; if CI succeeded and install completed, treat image as verified by that pipeline.

### Verify installation / runtime / route

Success requires evidence from tools:

```text
CI succeeded (when a build was needed)
app_status shows completed / healthy install
app_logs show successful startup when useful
URL: https://{name}.{base-domain}
```

Do not claim live without that evidence.

### Preview / artifacts

- Platform “preview” = the **live app URL** after healthy deploy.
- Local chat ports stay as local only; do not pretend they are the platform URL.
- If deploy fails, say the app is not live (or still on the previous healthy platform version if one existed).

---

## Failure and recovery

### Build / CI failure

> The application could not be built. It is not live yet (or the previous live version is unchanged).

Offer: diagnose (`ci_logs`), repair (edit + push), retry (`app_build`).

### Deploy / install failure

> The build finished, but the platform install did not complete. The app is not on the new version yet.

Offer: `app_status` / `app_logs`, retry deploy/build, or rollback via `app_deploy` with a prior image tag if known.

### Runtime failure

> Install started, but the app is not healthy yet.

Do not report success. Collect `app_logs`.

Do not retry indefinitely.

---

## Rollback

1. Identify prior image repository + tag (from user, prior evidence, or status metadata if available).
2. `app_deploy` with that image.
3. Verify `app_status` / logs / URL.
4. Report restored version.

Do not rebuild if a verified image tag already exists.

---

## Evidence

Record what tools actually returned, e.g.:

```json
{
  "name": "sample-app",
  "commit": "abc123",
  "ci_run": 52,
  "ci_status": "success",
  "installation": "completed",
  "url": "https://sample-app.platform.example.com",
  "runtime": "healthy"
}
```

Never claim success without corresponding tool evidence.

---

## Completion response

```text
## Completed
[What happened]

## App
[name]

## Deployment
Build: …
Install: …
Runtime: …

## URL
[https://name.domain or “not available yet”]

## Evidence
- CI: …
- app_status: …

## Next steps
[Optional]
```

If incomplete:

```text
The change is not fully deployed yet.
```

Never describe an unverified version as live.
