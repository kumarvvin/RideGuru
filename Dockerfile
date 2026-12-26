# syntax=docker/dockerfile:1
# SPDX-License-Identifier: AGPL-3.0-only
FROM node:24.12.0-bookworm-slim AS web-build
WORKDIR /build/mobile
ENV CI=1 EXPO_NO_TELEMETRY=1
COPY mobile/package.json mobile/package-lock.json ./
RUN npm ci --legacy-peer-deps --no-audit --no-fund
COPY mobile/ ./
RUN npm run export:web

FROM python:3.12.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=8080
WORKDIR /app
RUN groupadd --gid 10001 rideguru && useradd --uid 10001 --gid 10001 --no-create-home rideguru \
    && install -d -o 10001 -g 10001 -m 0700 /data
# The protected PostgreSQL + Redis profile (#253) needs its database, cache and map-reader packages.
COPY --chown=0:0 requirements-protected-runtime.txt ./
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements-protected-runtime.txt
COPY --chown=0:0 backend/ backend/
COPY --chown=0:0 scripts/houston_map_package.py scripts/
COPY --chown=0:0 web/ web/
COPY --chown=0:0 staging.py LICENSE ./
COPY --from=web-build --chown=0:0 /build/mobile/dist/ mobile/dist/
USER 10001:10001
EXPOSE 8080
CMD ["python", "staging.py"]
