FROM python:3.12-slim

# The commit is passed in at build time. Reading it only from the runtime
# environment left /api/health reporting a build from twenty minutes earlier
# while a newer one was serving, and tonight that cost a measurement: two answers
# ninety seconds apart reported two different shas.
ARG RENDER_GIT_COMMIT=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PERSISTENCE_PATH=/app/data/analyzer_cache.sqlite3

WORKDIR /app

COPY requirements.txt ./requirements.txt
# The build id is written into the image after the user exists, so the file can be
# owned by it. A first attempt wrote it before useradd and the build failed in
# twelve seconds; a comment inside this RUN chain would have been arguments, not a
# comment.
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && groupadd --system analyzer \
    && useradd --system --gid analyzer --home-dir /app analyzer \
    && mkdir -p /app/data \
    && chown analyzer:analyzer /app/data \
    && printf '%s' "${RENDER_GIT_COMMIT}" > /app/BUILD_ID \
    && chown analyzer:analyzer /app/BUILD_ID

# The ranking model is a private package (Itzdroo/skelf-ml), pinned to a commit.
# The token arrives as a build secret, not a build argument, so it is never part
# of the image's environment or history; Render mounts secret files as BuildKit
# secrets and fails the build when the secret is missing (required=true).
# Without the secret the build stops here rather than shipping a service that
# cannot rank a case.
ARG SKELF_ML_COMMIT="6e302d129ed9af8516c3c088d54882d604c4a1d0"
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN --mount=type=secret,id=skelf_ml_token,required=true \
    python -m pip install --no-cache-dir \
        "skelf-ml @ git+https://x-access-token:$(cat /run/secrets/skelf_ml_token)@github.com/Itzdroo/skelf-ml.git@${SKELF_ML_COMMIT}"

COPY --chown=analyzer:analyzer app ./app
COPY --chown=analyzer:analyzer scripts ./scripts

USER analyzer
EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
