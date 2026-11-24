# The workshop wizard (frontend/, SvelteKit + adapter-static) is built in its
# own stage and served by FastAPI under /workshop (WORKSHOP_SPA_DIR).
FROM node:24-slim AS spa

WORKDIR /spa

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

WORKDIR /srv/tool

COPY requirements.txt constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt

# tiktoken downloads its o200k_base file on first use. Bake it into the image
# so token estimates do not depend on network access at runtime (without it
# the tool falls back to a cruder estimate, see app/workshop/tokens.py).
ENV TIKTOKEN_CACHE_DIR=/srv/tool/.tiktoken
RUN python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"

COPY app ./app
COPY --from=spa /spa/build ./frontend/build

# Not root (X40): the tool runs as `tool`. The entrypoint starts as root only
# to hand it the data directory, then drops to it (docker/entrypoint.sh). The
# sed is a guard for a Windows checkout that turned the script's line endings
# into CRLF (.gitattributes asks for LF).
RUN useradd --system --uid 10001 --home-dir /srv/tool --shell /usr/sbin/nologin tool \
    && mkdir -p /srv/tool/data && chown tool:tool /srv/tool/data
COPY docker/entrypoint.sh /usr/local/bin/tool-entrypoint
RUN sed -i 's/\r$//' /usr/local/bin/tool-entrypoint && chmod 755 /usr/local/bin/tool-entrypoint

EXPOSE 8080
# /healthz answers once the database does (X40); ?deep=1 also asks LAMB and
# the kb-server, for whoever runs the tool, not for restarts.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4).status == 200 else 1)"
ENTRYPOINT ["tool-entrypoint"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
