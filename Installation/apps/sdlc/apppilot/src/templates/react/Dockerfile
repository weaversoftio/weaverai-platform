# Pull bases from the in-cluster Zot registry. Docker Hub anonymous pulls
# fail on clusters without internet egress (UNAUTHORIZED for library/node and friends).
# weaverai/kaniko-node is node:20 + kaniko, already mirrored; library/nginx
# is the official nginx alpine image, also mirrored.
#
# DO NOT rewrite these FROM lines to node:*-alpine / nginx:alpine / docker.io —
# CI (kaniko) will hang or fail pulling. npm build runs HERE inside the image,
# not as a Gitea Actions setup-node step.
#
# Platform scaffolds set runAsNonRoot=true, so the final image MUST NOT run
# as UID 0. Configure stock nginx like nginx-unprivileged: listen on 8080,
# drop the master `user` directive, and run as the nginx user (UID 101).
ARG REGISTRY_HOST=weaverai-registry.local
FROM ${REGISTRY_HOST}/weaverai/kaniko-node:0.1.0 AS build
WORKDIR /app
COPY package.json .
RUN npm install
COPY . .
RUN npm run build

FROM ${REGISTRY_HOST}/library/nginx:1.25-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
RUN sed -i '/^user /d' /etc/nginx/nginx.conf \
 && sed -i 's|pid\s\+/var/run/nginx.pid;|pid /tmp/nginx.pid;|' /etc/nginx/nginx.conf \
 && sed -i 's|/var/run/nginx.pid|/tmp/nginx.pid|' /etc/nginx/nginx.conf \
 && mkdir -p /var/cache/nginx /var/log/nginx /tmp \
 && chown -R 101:101 /usr/share/nginx/html /var/cache/nginx /var/log/nginx /etc/nginx /tmp
# Numeric UID required: kubelet rejects named users when runAsNonRoot=true
# ("image has non-numeric user (nginx), cannot verify user is non-root").
USER 101:101
EXPOSE 8080
