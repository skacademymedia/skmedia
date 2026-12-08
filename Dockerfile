# syntax=docker/dockerfile:1
FROM python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    XDG_CACHE_HOME=/tmp/.cache

RUN apt-get update \
 && apt-get install --yes --no-install-recommends \
      ffmpeg=7:5.1.9-0+deb12u1 \
      libass9=1:0.17.1-1+deb12u1 \
      fonts-noto-core=20201225-1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/a3-cce-edit-room
COPY requirements.lock ./
RUN --mount=type=secret,id=proxy_ca,target=/run/secrets/codex-proxy-ca,required=false \
    if [ -r /run/secrets/codex-proxy-ca ]; then \
      PIP_CERT=/run/secrets/codex-proxy-ca python -m pip install --no-cache-dir --require-hashes -r requirements.lock; \
    else \
      python -m pip install --no-cache-dir --require-hashes -r requirements.lock; \
    fi
COPY src/ ./src/
ENV PYTHONPATH=/opt/a3-cce-edit-room/src \
    EDIT_ROOM_BIND=0.0.0.0 \
    EDIT_ROOM_PORT=8780

RUN groupadd --system --gid 10001 editroom \
 && useradd --system --uid 10001 --gid 10001 --home-dir /var/lib/edit-room editroom \
 && install -d -o 10001 -g 10001 /var/lib/edit-room /scratch /outputs \
 && install -d -m 0700 -o 10001 -g 10001 /assets \
 && chmod -R a=rX /opt/a3-cce-edit-room/src

USER 10001:10001
EXPOSE 8780
ENTRYPOINT ["python", "-m", "a3_cce_edit_room.api"]
