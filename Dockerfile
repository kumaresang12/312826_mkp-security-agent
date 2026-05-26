# -----------------------------
# OpenGrep download stage
# -----------------------------
FROM python:3.11-slim-bookworm AS opengrep-builder

ARG OPENGREP_VERSION=v1.14.0

RUN set -eux; \
    apt-get update; \
    apt-get upgrade -y; \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        curl; \
    curl -fsSL https://raw.githubusercontent.com/opengrep/opengrep/main/install.sh \
        | bash -s -- -v "${OPENGREP_VERSION}"; \
    cp /root/.opengrep/cli/latest/opengrep /usr/local/bin/opengrep; \
    chmod +x /usr/local/bin/opengrep; \
    rm -rf /root/.opengrep /var/lib/apt/lists/*

# -----------------------------
# Runtime image
# -----------------------------
FROM python:3.11-slim-bookworm

# -----------------------------
# Environment hardening
# -----------------------------
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH="/usr/local/bin:${PATH}"

# -----------------------------
# System security updates
# -----------------------------
RUN set -eux; \
    apt-get update; \
    apt-get upgrade -y; \
    apt-get install -y --no-install-recommends \
        ca-certificates; \
    apt-get install -y --only-upgrade \
        libc6 \
        libc-bin \
        libgnutls30 \
        libcap2 \
        curl \
        libcurl4 \
        openssl \
        libssl3 \
        libssl-dev || true; \
    apt-get autoremove -y; \
    apt-get clean; \
    rm -rf /var/lib/apt/lists/*

# -----------------------------
# Install OpenGrep binary only
# -----------------------------
COPY --from=opengrep-builder /usr/local/bin/opengrep /usr/local/bin/opengrep

# -----------------------------
# Create non-root user
# -----------------------------
RUN addgroup --system app && adduser --system --ingroup app app

WORKDIR /app

# -----------------------------
# Install Python dependencies
# -----------------------------
COPY requirements.txt .

RUN set -eux; \
    pip install --upgrade pip setuptools wheel; \
    pip install -r requirements.txt; \
    python -m pip install "jaraco.context>=6.1.0"

# -----------------------------
# Copy application code
# -----------------------------
COPY server.py .
COPY rules rules
COPY app app
COPY auth auth

RUN chown -R app:app /app

USER app

EXPOSE 8000

CMD ["python", "server.py"]
