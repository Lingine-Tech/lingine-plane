# Use the reviewed, application-matched AIO as BASE for rollback, or the
# already rebuilt candidate AIO for forward deployment. No registry defaults.
ARG BASE
FROM ${BASE}
COPY --chmod=0755 deployments/aio/community/start.sh /app/start.sh
COPY deployments/vultr/handoff/supervisor.conf /etc/supervisor/conf.d/supervisor.conf
COPY apps/api/plane/db/models/__init__.py apps/api/plane/db/models/development.py /app/backend/plane/db/models/
COPY apps/api/plane/db/migrations/0131_development.py /app/backend/plane/db/migrations/
COPY apps/api/migrations_lockfile.txt /app/backend/
CMD ["/app/start.sh"]
