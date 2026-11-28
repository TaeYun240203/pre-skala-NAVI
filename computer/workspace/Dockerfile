FROM debian:trixie-slim AS workspace-base

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        xvfb xauth openbox x11vnc xdotool xclip scrot x11-utils fonts-noto-cjk \
        chromium git curl ca-certificates procps \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.12.5 /uv /bin/uv

RUN useradd --uid 1000 --create-home --home-dir /home/skala --shell /bin/bash skala \
    && useradd --uid 1001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin xdisplay \
    && install -d -o xdisplay -g xdisplay -m 0700 /var/cache/xdisplay

FROM workspace-base

COPY executor/ /opt/skala/executor/
RUN chmod +x /opt/skala/executor/executor.py \
    && { status=0; env -u SERVER_URL -u ACCESS_TOKEN /opt/skala/executor/executor.py || status=$?; test "$status" -eq 2; }

COPY --chmod=0755 workspace/supervisor.py /opt/skala/supervisor.py
RUN { status=0; env -u SERVER_URL /opt/skala/supervisor.py || status=$?; test "$status" -eq 2; }

COPY --chmod=0755 workspace/start.sh /opt/skala/start.sh
COPY --chmod=0755 workspace/browser /usr/local/bin/browser
COPY workspace/menu.xml /etc/xdg/openbox/menu.xml

ENV LANG=C.UTF-8
EXPOSE 8100
CMD ["/opt/skala/start.sh"]

RUN UV_PYTHON_INSTALL_DIR=/opt/skala/python uv venv --python 3.12 /opt/skala/browse-venv \
    && VIRTUAL_ENV=/opt/skala/browse-venv uv pip install --no-cache browser-use==1.0.8 \
    && printf '#!/bin/sh\nexec /usr/bin/chromium --no-sandbox "$@"\n' > /opt/skala/browse-venv/bin/chromium-no-sandbox \
    && chmod 0755 /opt/skala/browse-venv/bin/chromium-no-sandbox \
    && chmod -R a+rX /opt/skala/python /opt/skala/browse-venv
