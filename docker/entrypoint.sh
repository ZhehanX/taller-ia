#!/bin/sh
# The tool runs as the unprivileged user `tool` (X40). The container starts as
# root only to give that user the data directory: a volume or a bind mount
# made by an earlier image, or by Docker itself, belongs to root. Then it
# drops to `tool` for good and runs the command (uvicorn).
set -e
if [ "$(id -u)" = "0" ]; then
  mkdir -p /srv/tool/data
  chown -R tool:tool /srv/tool/data
  exec setpriv --reuid=tool --regid=tool --init-groups "$@"
fi
exec "$@"
