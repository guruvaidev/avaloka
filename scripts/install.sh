#!/usr/bin/env bash
#
# Avaloka installer.
#
# Open source and commercial editions install through the SAME path. The only
# difference is one extra package:
#
#   open source   avaloka + its dependencies, from PyPI / this checkout
#   commercial    the above, plus `avaloka-commercial` from Avaloka's private
#                 index, authenticated with your licence-scoped token
#
# That is the whole delivery model, and it is deliberate: the commercial code
# is a separate distribution that the open-source install can never pull. There
# is no flag to flip and no build variant to choose. If `avaloka-commercial` is
# not installed, the commercial capabilities are not on disk.
#
# Usage:
#   ./scripts/install.sh                              # open source
#   ./scripts/install.sh --edition professional \
#       --license-key "$AVALOKA_LICENSE_KEY"          # commercial
#
#   --edition        oss | professional | enterprise   (default: oss)
#   --license-key    licence token; required for commercial editions
#   --venv PATH      virtualenv location               (default: .venv)
#   --index-url URL  private index for the commercial package
#   --no-venv        install into the active environment
#   --cpu            Linux: install the CPU-only builds, even with a GPU present
#   --gpu            Linux: install the default (CUDA) builds, even with no GPU seen
#   --check          verify an existing install and exit
#   --with-build-tools  install a Rust toolchain before installing packages.
#                       Not normally needed: see "Wheels, not builds" below.
#   --doctor         run the environment check and exit
#
# CPU or CUDA (Linux)
# -------------------
# The default PyPI wheels for Linux bundle CUDA: gigabytes of nvidia-* and
# triton wheels that a machine with no NVIDIA GPU can never use. No pip marker
# can see a GPU, so the installer looks: on Linux with no nvidia-smi and no
# /proc/driver/nvidia it installs torch and torchvision from PyTorch's CPU
# index first, and xgboost-cpu in place of xgboost (the same `import xgboost`,
# without NVIDIA's collective library). With a GPU nothing is changed. macOS
# and Windows wheels carry no CUDA. Override with
#   --cpu / --gpu             or AVALOKA_ACCELERATOR=cpu|gpu (default: auto)
#   AVALOKA_TORCH_INDEX=URL   install torch from this index (a mirror, another
#                             CUDA release). A URL ending in /cpu means --cpu,
#                             any other means --gpu, unless a flag says so.
#   AVALOKA_TORCH_INDEX=      (set but empty) use the default PyPI wheel
# To change an existing install from one to the other, delete .venv first.
#
# Wheels, not builds
# ------------------
# Dependencies install with --prefer-binary, which is the difference between a
# one-command install and a compiler error. pip otherwise picks the NEWEST
# version of a package; when that version has no wheel for your platform it
# quietly falls back to the source distribution. For `cryptography` that means
# a Rust build needing rustc >= 1.83, and a failure many pages from its cause.
# --prefer-binary picks the newest version that actually ships a wheel, so no
# toolchain is needed at all.
#
set -euo pipefail

WITH_BUILD_TOOLS=0
DOCTOR_ONLY=0
EDITION="oss"
LICENSE_KEY="${AVALOKA_LICENSE_KEY:-}"
VENV_PATH=".venv"
INDEX_URL="${AVALOKA_INDEX_URL:-https://pypi.avaloka.ai/simple}"
USE_VENV=1
CHECK_ONLY=0
MIN_PY_MINOR=11

ACCELERATOR="${AVALOKA_ACCELERATOR:-auto}"
CPU_TORCH_INDEX="https://download.pytorch.org/whl/cpu"

# "cpu" for the CPU-only builds, "gpu" for what PyPI ships by default.
accelerator() {
  case "${ACCELERATOR:-auto}" in cpu|gpu) printf '%s' "$ACCELERATOR"; return 0 ;; esac
  if [[ -n "${AVALOKA_TORCH_INDEX+set}" ]]; then
    case "${AVALOKA_TORCH_INDEX%/}" in */cpu) printf cpu ;; *) printf gpu ;; esac
    return 0
  fi
  if [[ "$(uname -s)" != "Linux" ]] || command -v nvidia-smi >/dev/null 2>&1 \
      || [[ -e /proc/driver/nvidia/version ]]; then
    printf gpu
  else
    printf cpu
  fi
}

# The index torch should come from, or nothing for PyPI's default wheel.
torch_index_url() {
  if [[ -n "${AVALOKA_TORCH_INDEX:-}" ]]; then printf '%s' "$AVALOKA_TORCH_INDEX"; return 0; fi
  [[ "$(uname -s)" == "Linux" && "$(accelerator)" == "cpu" ]] || return 0
  printf '%s' "$CPU_TORCH_INDEX"
}

RED=$'\033[31m'; GREEN=$'\033[32m'; YELLOW=$'\033[33m'; BOLD=$'\033[1m'; OFF=$'\033[0m'
say()  { printf '%s\n' "$*"; }
ok()   { printf '%s✓%s %s\n' "$GREEN" "$OFF" "$*"; }
warn() { printf '%s!%s %s\n' "$YELLOW" "$OFF" "$*"; }
die()  { printf '%s✗%s %s\n' "$RED" "$OFF" "$*" >&2; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --edition)     EDITION="${2:?--edition needs a value}"; shift 2 ;;
    --license-key) LICENSE_KEY="${2:?--license-key needs a value}"; shift 2 ;;
    --venv)        VENV_PATH="${2:?--venv needs a path}"; shift 2 ;;
    --index-url)   INDEX_URL="${2:?--index-url needs a URL}"; shift 2 ;;
    --no-venv)     USE_VENV=0; shift ;;
    --cpu)         ACCELERATOR=cpu; shift ;;
    --gpu)         ACCELERATOR=gpu; shift ;;
    --check)       CHECK_ONLY=1; shift ;;
    --doctor)      DOCTOR_ONLY=1; shift ;;
    --with-build-tools) WITH_BUILD_TOOLS=1; shift ;;
    # The whole header, up to the first line that is not a comment.
    -h|--help)     awk 'NR>1 && !/^#/{exit} NR>1' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)             die "unknown option: $1 (try --help)" ;;
  esac
done

case "$EDITION" in
  oss|professional|enterprise) ;;
  *) die "unknown edition: $EDITION (expected oss, professional, or enterprise)" ;;
esac
case "$ACCELERATOR" in
  auto|cpu|gpu) ;;
  *) die "unknown AVALOKA_ACCELERATOR: $ACCELERATOR (expected auto, cpu, or gpu)" ;;
esac

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# --------------------------------------------------------------------------- #
# Preflight
# --------------------------------------------------------------------------- #
say "${BOLD}Avaloka installer${OFF} — edition: ${BOLD}${EDITION}${OFF}"

PYTHON="${PYTHON:-}"
if [[ -z "$PYTHON" && -n "${CONDA_PREFIX:-}" && -x "${CONDA_PREFIX}/bin/python" ]] \
    && [[ "$(uname -s)-$(uname -m)" == "Darwin-x86_64" ]]; then
  PYTHON="${CONDA_PREFIX}/bin/python"
fi
if [[ -z "$PYTHON" ]]; then
  for candidate in python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then PYTHON="$candidate"; break; fi
  done
fi
[[ -n "$PYTHON" ]] || die "no python3 found on PATH; install Python 3.${MIN_PY_MINOR}+ first"

PY_MAJOR=$("$PYTHON" -c 'import sys; print(sys.version_info[0])')
PY_MINOR=$("$PYTHON" -c 'import sys; print(sys.version_info[1])')
if [[ "$PY_MAJOR" -ne 3 || "$PY_MINOR" -lt "$MIN_PY_MINOR" ]]; then
  # Caught here on purpose: `python` still resolves to 2.7 on many macOS setups,
  # and the failure that produces further downstream is deeply unhelpful.
  die "Python 3.${MIN_PY_MINOR}+ required, found $("$PYTHON" -V 2>&1). Set PYTHON=/path/to/python3"
fi
ok "using $("$PYTHON" -V 2>&1) at $(command -v "$PYTHON")"

# Intel Macs take Ray, cryptography and PyTorch from conda-forge: PyPI no longer
# publishes current releases of them for macOS x86_64. Inside that environment,
# install into it (a virtualenv would not see those packages).
PLATFORM_TAG=$("$PYTHON" -c 'import platform; print(platform.system() + "-" + platform.machine())')
if [[ "$PLATFORM_TAG" == "Darwin-x86_64" && "$DOCTOR_ONLY" -eq 0 && "$CHECK_ONLY" -eq 0 ]]; then
  if "$PYTHON" -c 'import ray, torch, cryptography, sys; sys.exit(0 if ray.__version__ == "2.57.0" else 1)' >/dev/null 2>&1; then
    USE_VENV=0
    ok "Intel Mac: using the conda environment's Ray, PyTorch and cryptography"
  else
    die "Intel Mac: create the conda environment first, then run this again.
    Install Miniforge (https://github.com/conda-forge/miniforge), then:
      conda env create -f scripts/environment-intel-mac.yml
      conda activate avaloka
      ./scripts/install.sh"
  fi
fi

if [[ "$EDITION" != "oss" && -z "$LICENSE_KEY" && "$CHECK_ONLY" -eq 0 ]]; then
  die "edition '$EDITION' needs --license-key (or AVALOKA_LICENSE_KEY). Contact the Avaloka team to obtain one."
fi

# --------------------------------------------------------------------------- #
# Environment
# --------------------------------------------------------------------------- #
if [[ "$USE_VENV" -eq 1 ]]; then
  if [[ ! -d "$VENV_PATH" ]]; then
    "$PYTHON" -m venv "$VENV_PATH" || die "could not create a virtualenv at $VENV_PATH"
    ok "created virtualenv at $VENV_PATH"
  else
    ok "reusing virtualenv at $VENV_PATH"
  fi
  VENV_PY="$VENV_PATH/bin/python"
  [[ -x "$VENV_PY" ]] || VENV_PY="$VENV_PATH/Scripts/python.exe"   # Windows
  [[ -x "$VENV_PY" ]] || die "virtualenv at $VENV_PATH looks broken"
else
  VENV_PY="$PYTHON"
  warn "installing into the active environment (--no-venv)"
fi

if [[ "$DOCTOR_ONLY" -eq 1 ]]; then
  exec "$VENV_PY" "$REPO_ROOT/scripts/doctor.py"
fi

if [[ "$CHECK_ONLY" -eq 1 ]]; then
  exec "$VENV_PY" "$REPO_ROOT/scripts/check_edition.py"
fi

# --------------------------------------------------------------------------- #
# Build tools — opt in, and almost never needed
# --------------------------------------------------------------------------- #
if [[ "$WITH_BUILD_TOOLS" -eq 1 ]]; then
  say ""
  say "${BOLD}Installing build tools${OFF}"
  if command -v rustc >/dev/null 2>&1; then
    ok "rust already present ($(rustc --version))"
  elif command -v rustup >/dev/null 2>&1; then
    rustup toolchain install stable >/dev/null 2>&1 && ok "installed the stable rust toolchain via rustup" \
      || warn "rustup could not install a toolchain; continuing without one"
  else
    say "  fetching rustup from https://sh.rustup.rs"
    if curl -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path >/dev/null 2>&1; then
      export PATH="$HOME/.cargo/bin:$PATH"
      ok "installed rust ($(rustc --version 2>/dev/null || echo 'restart your shell to use it'))"
    else
      warn "could not install rust automatically" \
        "Install it yourself from https://rustup.rs, then re-run. Note that the
    install below does not need it -- --prefer-binary avoids source builds."
    fi
  fi
fi

# --------------------------------------------------------------------------- #
# Open-source dependencies
# --------------------------------------------------------------------------- #
say ""
say "${BOLD}Installing open-source dependencies${OFF}"
"$VENV_PY" -m pip install --quiet --upgrade pip setuptools wheel \
  || die "could not upgrade pip"
TORCH_INDEX="$(torch_index_url)"
CPU_ONLY=0
if [[ "$(uname -s)" == "Linux" && "$(accelerator)" == "cpu" ]]; then CPU_ONLY=1; fi
REQUIREMENTS="requirements.txt"
if [[ -n "$TORCH_INDEX" && -f requirements.txt ]] && grep -qE '^torch([<>=!~ ]|$)' requirements.txt; then
  # Installed first, so the requirements below find torch already satisfied
  # and do not pull the CUDA build. Same floors as requirements.txt.
  TORCH_SPECS=$(grep -E '^(torch|torchvision)([<>=!~ ]|$)' requirements.txt | sed 's/[[:space:]]*#.*//')
  if [[ "$CPU_ONLY" -eq 1 ]]; then
    # --no-deps: only torch and torchvision come from that index. Their
    # dependencies resolve from PyPI with everything else, below.
    # shellcheck disable=SC2086
    "$VENV_PY" -m pip install --quiet --prefer-binary --no-deps --index-url "$TORCH_INDEX" $TORCH_SPECS \
      || die "could not install CPU-only torch from $TORCH_INDEX.
    Check that this machine can reach it, or point AVALOKA_TORCH_INDEX at a
    mirror and pass --cpu. To take the default PyPI wheels instead, which
    download several GB of CUDA libraries, pass --gpu."
    ok "installed CPU-only torch from $TORCH_INDEX (--gpu overrides)"
  else
    # shellcheck disable=SC2086
    if "$VENV_PY" -m pip install --quiet --prefer-binary --index-url "$TORCH_INDEX" $TORCH_SPECS; then
      ok "installed torch from $TORCH_INDEX"
    else
      warn "could not install torch from $TORCH_INDEX; falling back to the default PyPI wheel"
    fi
  fi
fi
if [[ "$CPU_ONLY" -eq 1 && -f requirements.txt ]]; then
  case "$(uname -m)" in
    x86_64|aarch64|arm64)
      # PyPI's Linux xgboost depends on NVIDIA's collective library.
      # xgboost-cpu is the same project and `import xgboost` without it.
      REQUIREMENTS="$(mktemp)"
      sed -E 's/^xgboost([<>=!~ ;#]|$)/xgboost-cpu\1/' requirements.txt > "$REQUIREMENTS"
      # The two distributions own the same files: never leave both behind.
      if "$VENV_PY" -m pip show --quiet xgboost >/dev/null 2>&1; then
        "$VENV_PY" -m pip uninstall --quiet --yes xgboost xgboost-cpu >/dev/null 2>&1 \
          || die "could not remove the installed xgboost; delete $VENV_PATH and run this again"
      fi
      ;;
  esac
fi
if [[ -f requirements.txt ]]; then
  # --prefer-binary is load-bearing. See "Wheels, not builds" at the top.
  if "$VENV_PY" -m pip install --quiet --prefer-binary -r "$REQUIREMENTS"; then
    ok "installed from requirements.txt (wheels preferred)"
  else
    warn "the quiet install failed; retrying so you can see why"
    PIP_LOG="$(mktemp)"
    "$VENV_PY" -m pip install --prefer-binary -r "$REQUIREMENTS" 2>&1 | tee "$PIP_LOG"
    if [[ "${PIPESTATUS[0]}" -ne 0 ]]; then
      say ""
      if grep -qiE "rustc|cargo|maturin" "$PIP_LOG"; then
        die "a package fell back to building from source because no wheel matched
    your platform, and the build needs a Rust toolchain. Two ways out, in order
    of preference:

      1. Use a Python version with wider wheel coverage -- 3.11 is what CI and
         the shipped image use:   PYTHON=python3.11 ./scripts/install.sh
      2. Install a toolchain and let it compile:
                                  ./scripts/install.sh --with-build-tools"
      elif grep -qiE "No matching distribution|Could not find a version" "$PIP_LOG"; then
        die "a pinned dependency has no release for this platform or Python version.
    The line above beginning 'ERROR: Could not find a version' names it, and
    the 'from versions:' list shows what does exist here.

    Most often this is a Python version with thin wheel coverage. Try:
      PYTHON=python3.11 ./scripts/install.sh

    If a pin in requirements.txt is genuinely unsatisfiable on your platform,
    that is a bug in Avaloka -- please open an issue quoting that ERROR line."
      else
        die "dependency install failed. The pip output above says why.
    Run ./scripts/doctor.py once resolved to confirm the result."
      fi
    fi
    rm -f "$PIP_LOG"
  fi
fi
if [[ -f pyproject.toml || -f setup.py ]]; then
  "$VENV_PY" -m pip install --quiet -e . || die "editable install failed"
  ok "installed avaloka (editable)"
fi
if [[ "$REQUIREMENTS" != "requirements.txt" ]]; then rm -f "$REQUIREMENTS"; fi
if [[ "$CPU_ONLY" -eq 1 ]]; then
  CUDA_LEFT=$("$VENV_PY" -m pip list --format=freeze 2>/dev/null | grep -iE '^(nvidia-|cuda-|triton==)' | cut -d= -f1 | tr '\n' ' ' || true)
  if [[ -n "$CUDA_LEFT" ]]; then
    warn "CPU install, but these CUDA packages are present: $CUDA_LEFT
    An earlier install may have left them. Delete $VENV_PATH and run this again."
  else
    ok "no CUDA or NVIDIA packages installed (CPU install)"
  fi
fi

# --------------------------------------------------------------------------- #
# Commercial package — the only difference between editions
# --------------------------------------------------------------------------- #
if [[ "$EDITION" != "oss" ]]; then
  say ""
  say "${BOLD}Installing commercial package${OFF} (${EDITION})"
  # The token authenticates to the private index AND scopes what it may pull.
  # Passed via env so it never lands in shell history or the process list.
  if AVALOKA_LICENSE_KEY="$LICENSE_KEY" "$VENV_PY" -m pip install --quiet \
        --index-url "https://__token__:${LICENSE_KEY}@${INDEX_URL#https://}" \
        "avaloka-commercial"; then
    ok "installed avaloka-commercial from the private index"
  else
    die "could not install avaloka-commercial. Check the licence key and that
    your network can reach ${INDEX_URL}. The open-source install above is
    complete and usable; re-run with --edition ${EDITION} once resolved."
  fi

  LICENSE_FILE="${AVALOKA_HOME:-$HOME/.avaloka}/license"
  mkdir -p "$(dirname "$LICENSE_FILE")"
  umask 077
  printf '%s\n' "$LICENSE_KEY" > "$LICENSE_FILE"
  chmod 600 "$LICENSE_FILE"
  ok "licence stored at $LICENSE_FILE (mode 600)"
fi

# --------------------------------------------------------------------------- #
# Generated secrets (DB_ENCRYPTION_KEY, MCP_SERVICE_TOKEN, AVALOKA_PII_KEY)
# --------------------------------------------------------------------------- #
# Generated when unset, empty or a published value, and saved to .env (mode
# 600) so every service and every later start uses the same ones. Values are
# never printed. See docs/INSTALL.md, Configuration. (scripts/quickstart.sh
# does the same for .env.quickstart.)
if [[ "$CHECK_ONLY" -eq 0 ]]; then
  say ""
  ( cd "$REPO_ROOT" && "$VENV_PY" -m app.core.provisioning --env-file "${AVALOKA_ENV_FILE:-$REPO_ROOT/.env}" ) \
    || die "could not generate the secrets into ${AVALOKA_ENV_FILE:-$REPO_ROOT/.env}"
fi

# --------------------------------------------------------------------------- #
# Verify
# --------------------------------------------------------------------------- #
say ""
"$VENV_PY" "$REPO_ROOT/scripts/check_edition.py" || die "post-install check failed"

# The edition report says what you are licensed for. The doctor says whether
# the environment will actually run -- a broken numpy/torch pairing passes the
# first and fails the second, which is why both run.
say ""
if ! "$VENV_PY" "$REPO_ROOT/scripts/doctor.py"; then
  die "the environment check found problems. Each is listed above with a fix.
    Re-run it any time with:  ./scripts/install.sh --doctor"
fi

say ""
ok "${BOLD}Install complete.${OFF}"
if [[ "$USE_VENV" -eq 1 ]]; then
  say "  Activate with:  source $VENV_PATH/bin/activate"
fi
if [[ "$EDITION" == "oss" ]]; then
  say "  Self-hosted open source: bring your own Ray cluster, cloud credentials"
  say "  and LLM keys. You run it, you pay for it, you carry the risk."
  say "  Docs: docs/INSTALL.md · Editions: docs/EDITIONS.md"
fi
