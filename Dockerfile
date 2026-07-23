# -----------------------------
# Base image
# -----------------------------
FROM python:3.12-slim

# -----------------------------
# Environment hardening
# -----------------------------
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH="/usr/local/bin:${PATH}"

# -----------------------------
# System dependencies + security updates
# -----------------------------
RUN apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends \
        curl \
        ca-certificates \
        git && \
    apt-get install -y --only-upgrade openssl libssl3 libssl-dev || true && \
    rm -rf /var/lib/apt/lists/*

# -----------------------------
# Install OpenGrep (pinned, stable)
# -----------------------------
ARG OPENGREP_VERSION=v1.14.0

RUN curl -fsSL https://raw.githubusercontent.com/opengrep/opengrep/main/install.sh \
    | bash -s -- -v ${OPENGREP_VERSION} && \
    cp /root/.opengrep/cli/latest/opengrep /usr/local/bin/opengrep && \
    chmod +x /usr/local/bin/opengrep && \
    rm -rf /root/.opengrep

# -----------------------------
# Create non-root user
# -----------------------------
RUN addgroup --system app && adduser --system --ingroup app app

WORKDIR /app

# -----------------------------
# Install Python dependencies
# -----------------------------
COPY requirements.txt .
RUN pip install --upgrade pip && \
    pip install -r requirements.txt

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
