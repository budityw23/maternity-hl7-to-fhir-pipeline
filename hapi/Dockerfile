FROM hapiproject/hapi:v7.0.3

COPY application.yaml /app/config/application.yaml
COPY HealthCheck.java /app/HealthCheck.java
# HAPI runs as a non-root user. An empty volume takes this folder's owner.
COPY --chown=65532:65532 data /data/hapi
