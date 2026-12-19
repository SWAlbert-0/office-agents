FROM ghcr.io/openclaw/openclaw:2026.12.14@sha256:65fa6a27c80047b3b6ed8b478cc5a90c6cee9d6cd39e692e4529ec7e82f22277
WORKDIR /home/node
ENV OFFICE_CLI=/app/openclaw.mjs
COPY --chown=node:node scripts/p0.mjs scripts/ollama.mjs ./scripts/
COPY --chown=node:node plugins/office-metrics ./plugins/office-metrics
USER node
ENTRYPOINT ["node", "scripts/p0.mjs"]
