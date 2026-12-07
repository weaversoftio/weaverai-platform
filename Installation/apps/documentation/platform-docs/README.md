# Platform Docs

A static documentation site for the WeaverAI Platform itself — built from this repo's `docs/` tree (plus a handful of linked component READMEs/pipelines), rendered with [MkDocs](https://www.mkdocs.org/) + the Material theme, served by nginx.

This makes the repository documentation under `docs/` browsable through the running platform (searchable, cross-linked, rendered), not just readable as raw markdown in the git repo.

## What's in the image

`Dockerfile` stages an explicit allow-list of repo files (not the whole repo) into a `site-src/` tree that mirrors their real repo-relative paths, so the relative links already written throughout `docs/**/*.md` resolve correctly in the built site. `mkdocs.yml` defines the site nav and theme. See the Dockerfile's header comment for the exact build command and the reasoning behind the curated file list.

## Rebuilding after docs change

Rebuild and republish the image when `docs/` changes:

```bash
# from the repo root
docker build -f Installation/apps/documentation/platform-docs/Dockerfile \
  -t weaverai-registry.local/weaverai/platform-docs:0.1.3 .
docker push weaverai-registry.local/weaverai/platform-docs:0.1.3
```

If you add a new top-level doc file, also add it to `mkdocs.yml`'s `nav:` and, if it links to files outside `docs/`, add a matching `COPY` line to the `Dockerfile`.

Bump `version`/`appVersion` in `chart/Chart.yaml` (re-package to `platform-docs-<version>.tgz`) and `image.tag` in `values.yaml` / `pipeline.yaml` when publishing a new build, so installs pick up the new image instead of relying on `imagePullPolicy: IfNotPresent` against a mutable tag.

## Install vars

See `pipeline.yaml` — `NAMESPACE` (default `platform`), `RELEASE_NAME` (default `platform-docs`), `HTTPROUTE_HOSTNAME` (default `docs.example.com`).
