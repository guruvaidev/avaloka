FROM rayproject/ray:2.56.0-py311-cpu
# Third-party usage beacons off by default (app/core/thirdparty_optout.py says
# what each switch silences). Override with `-e` or the pod spec to opt back in.
ENV DO_NOT_TRACK=true \
    SCARF_NO_ANALYTICS=true \
    ORT_DISABLE_TELEMETRY=1 \
    ANONYMIZED_TELEMETRY=False \
    MLFLOW_DISABLE_TELEMETRY=true \
    HF_HUB_DISABLE_TELEMETRY=1 \
    DVC_NO_ANALYTICS=1 \
    RAY_USAGE_STATS_ENABLED=0 \
    RAY_USAGE_STATS_REPORT_URL=http://127.0.0.1:9/ \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    LANGGRAPH_CLI_NO_ANALYTICS=1 \
    LANGGRAPH_NO_VERSION_CHECK=true

ENV PYTHONUNBUFFERED=1
ENV RAY_BACKEND_LOG_LEVEL=error
ENV RAY_DISABLE_IMPORT_WARNING=1

WORKDIR /app

# ---- System deps ----
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc \
        libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# ---- Python deps ----
COPY requirements.txt .
# cpu (default) or gpu: docs/deployment.md, "CPU and GPU images".
ARG ACCELERATOR=cpu
LABEL ai.avaloka.accelerator="${ACCELERATOR}"
RUN case "$ACCELERATOR" in cpu|gpu) ;; \
      *) echo "ACCELERATOR must be cpu or gpu, not '$ACCELERATOR'" >&2; exit 1 ;; esac
# CPU torch first, so the requirements find it satisfied and PyPI's CUDA wheel
# is never resolved. The Ray base image carries cupy-cuda12x even in its CPU
# variant; the cpu build removes it.
RUN if [ "$ACCELERATOR" = cpu ]; then \
        pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch>=2.1.0"; \
    fi \
    && pip install --no-cache-dir -r requirements.txt \
    && if [ "$ACCELERATOR" = cpu ]; then pip uninstall --yes cupy-cuda12x; fi \
    && if [ "$ACCELERATOR" = cpu ]; then \
        found="$(pip list --format=freeze | grep -iE '^(nvidia-|cuda-|cupy|triton==)' || true)" \
        && { [ -z "$found" ] || { echo "CPU image, but GPU packages are installed: $found" >&2; exit 1; }; }; \
    fi

# ---- App code ----
COPY . /app

WORKDIR /app
ENV PYTHONPATH="/app:${PYTHONPATH}"
ENV LD_LIBRARY_PATH=/home/ray/anaconda3/lib:${LD_LIBRARY_PATH}