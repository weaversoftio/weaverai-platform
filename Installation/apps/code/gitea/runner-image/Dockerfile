# The Gitea Actions runner label "kaniko" (see ../act-runner.yaml) needs a
# single image that can run both actions/checkout@v4 (a Node-based action)
# and the kaniko executor (for the actual image build step). No upstream
# image ships both, so this combines them.
FROM node:20-bookworm-slim
COPY --from=gcr.io/kaniko-project/executor:debug /kaniko /kaniko
ENV PATH="/kaniko:$PATH"

# gitea act_runner's docker executor builds its own exec env for JS actions
# (e.g. actions/checkout@v4) rather than fully inheriting the container's
# config -- its fallback PATH doesn't include /usr/local/bin, where Debian
# node images install the node binary, so checkout fails with
# `exec: "node": executable file not found in $PATH`. Symlinking into
# /usr/bin (present in any minimal PATH) sidesteps that regardless of what
# act_runner's exec env actually contains.
RUN ln -s /usr/local/bin/node /usr/bin/node \
 && ln -s /usr/local/bin/npm /usr/bin/npm \
 && ln -s /usr/local/bin/npx /usr/bin/npx
