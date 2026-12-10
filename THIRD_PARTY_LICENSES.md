# Third-party licences that need an explanation

Avaloka is Apache-2.0 (see `LICENSE`). It does not copy, vendor or modify the
packages below: `pip install -r requirements.txt` (or an image build) downloads
each one from PyPI or npm, and each ships its own licence text inside its wheel
or tarball. This file lists only the ones that are not plain permissive
(MIT, BSD, Apache-2.0, ISC, PSF) and says why each is acceptable. The primary
dependencies and the default model weights are in `NOTICE`.

How the entries were made: the dependency sets of every image and of
`pyproject.toml` were resolved against PyPI for Linux on x86_64 and arm64
(metadata only, nothing built or run), and the licence text of each release was
read, not only its metadata. The SPDX column comes from the text. The
requirement files are floors, not locks, so the versions are what a fresh
install resolved in December 2026; a rebuild can resolve a newer release under
the same licence. An image you build yourself is not described by this file,
only by what you install into it.

## Libraries under the LGPL

The LGPL asks that a user be able to replace the library with a modified
version. All three are ordinary pip-installed, unmodified, dynamically imported
distributions in `site-packages`: run `pip install --force-reinstall <name>==<other
version>` (or install your own build) and Avaloka uses it. None is copied into
the Avaloka source tree or compiled into an Avaloka binary.

| Package | Version | SPDX | Used in | How it is used | Ruling and reason |
|---|---|---|---|---|---|
| `psycopg` and `psycopg-binary` | 3.3.x (`psycopg[binary]>=3.1`) | LGPL-3.0-only (the binary wheel bundles libpq and OpenSSL) | API image and `requirements.txt` | The PostgreSQL driver SQLAlchemy selects for a plain `postgresql://` URL. Imported as `psycopg`; unmodified | Accepted. Dynamic use of an unmodified, user-replaceable library. Replace it by installing another `psycopg` build |
| `psycopg2-binary` | 2.9.x (`>=2.9.0`) | LGPL-3.0-or-later with an OpenSSL exception (the wheel bundles libpq and OpenSSL) | API, MCP server, MTA inference, inference-service and training images, data-transfer image, telemetry service | The PostgreSQL driver for code that imports `psycopg2`. Unmodified | Accepted for the same reason. Replace it by installing another `psycopg2` build |
| `chardet` | 4.0.x (`chardet>=3.0.2,<5`) | LGPL-2.1 | MTA inference-service image only (`app/agents/mta_v2/inference_service_image/requirements.txt`) | Character-set detection used by a dependency of that image. Unmodified | Accepted; no replacement is planned. The `<5` pin exists for that dependency. Replace it by installing another `chardet` |

## Vendored or bundled libraries under (L)GPL with an exception

| Package | Version | SPDX of the package | What it contains | Ruling and reason |
|---|---|---|---|---|
| `numpy` | 1.26.x to 2.4.x | BSD-3-Clause | Wheels bundle `libgfortran` and `libquadmath` (GPL-3.0 with the GCC runtime library exception; LGPL) | Accepted. The runtime-library exception permits linking and redistribution; the libraries are the standard Fortran runtime |
| `scipy` | 1.17.x (`scipy>=1.11.0`) | BSD-3-Clause | The same two libraries in its wheels | Accepted for the same reason |
| `setuptools` | 84.x | MIT | Vendors `autocommand` (LGPL-3.0) under `setuptools/_vendor`, as a build-time helper | Accepted. A build tool installed by pip itself; Avaloka's code does not use the vendored copy, and a user can install any other `setuptools` |
| `text-unidecode` | 1.3 | Artistic-1.0 OR GPL-2.0-or-later | Installed by `python-slugify`, which `cookiecutter` and `kaggle` need | Accepted, used under the Artistic-1.0 option (OSI-approved, not the GPL option). Unmodified |

## MPL-2.0 packages

MPL-2.0 is a file-level copyleft: it applies to changes made to the MPL-licensed
files themselves. Avaloka uses these unmodified, so using them imposes nothing
on Avaloka's own code. If you modify one of them and distribute it, the MPL asks
you to publish those modifications to that package.

| Package | Version | SPDX | Used in | Ruling and reason |
|---|---|---|---|---|
| `certifi` | 2026.x | MPL-2.0 | Every Python image | Accepted. Unmodified CA bundle |
| `orjson` | 3.13.x | MPL-2.0 AND (Apache-2.0 OR MIT) | API, MCP server, inference-service images | Accepted. Unmodified |
| `pathspec` | 1.1.x | MPL-2.0 | API, MCP server, inference-service images | Accepted. Unmodified |
| `tqdm` | 4.67.x to 4.70.x | MPL-2.0 AND MIT | API, data-transfer, MCP server and inference-service images | Accepted. Unmodified |
| `fqdn` | 1.6.x | MPL-2.0 | MCP server image (via `jsonschema`) | Accepted. Unmodified |
| `lightningcss` (and its platform binaries) | 1.33.x | MPL-2.0 | UI build only (`ui/package-lock.json`) | Accepted. A build tool; nothing from it is in the served page |

## Packages that need an attribution or notice

| Package | Version | SPDX | Used in | Obligation and how it is met |
|---|---|---|---|---|
| `requests` | 2.34.x | Apache-2.0 | Every Python image | Ships a `NOTICE` file in its wheel. Apache-2.0 section 4(d): keep it with any redistribution of the package. It is installed from PyPI, so the wheel's own `NOTICE` and `LICENSE` travel with it; an image or archive that copies `site-packages` keeps them |
| `boto3`, `botocore` | 1.41 to 1.44 | Apache-2.0 | API, training, inference-service images | Each wheel ships a `NOTICE`; same handling as `requests` |
| `ray` | 2.56.0 | Apache-2.0 | API, training and inference images | The released wheel carries a stub licence file; the upstream project is Apache-2.0 and ships a `NOTICE`. Same handling |
| `pyarrow` | 23.x to 26.x | Apache-2.0 | API, data-transfer and MCP images | Ships a `NOTICE` that lists bundled third-party components. Same handling |
| `caniuse-lite` | 1.0.30001827 | CC-BY-4.0 | UI build only | Attribution to the Browserslist / caniuse data authors is required if the data itself is redistributed. It is data read by the UI build |

## Excluded: not accepted

| Package | SPDX | Why it is not accepted |
|---|---|---|
| `langgraph-api` and `langgraph-runtime-inmem` (resolved through `langgraph-cli[inmem]`, the LangGraph server dependency) | Elastic-2.0 | Source-available, not OSI open source. Elastic-2.0 forbids providing the software to third parties as a hosted or managed service and forbids circumventing licence-key functionality. **They are still installed in this release**: a fresh install, and the images built from the requirements, resolve them. Avaloka uses them only as the thread registry behind the chart's LangGraph pod; it does not modify them and does not redistribute them beyond installing them from PyPI. A replacement is planned for a later release. Read the Elastic-2.0 text before you deploy or redistribute an image that contains them; we have not tested Avaloka with them removed |
| `nvidia-*`, `cuda-toolkit`, `triton` (installed by the default PyPI `torch` wheel on Linux) | NVIDIA proprietary licence (`triton` is MIT) | Redistributable binaries but not open source, and the NVIDIA terms restrict some fields of use. They are not accepted as a default. Default installs are CPU-only: every Dockerfile installs CPU `torch` first from `https://download.pytorch.org/whl/cpu` (and `xgboost-cpu`, because PyPI's Linux `xgboost` also depends on `nvidia-nccl-cu12`) and fails the build if any `nvidia-*`, `cuda-*` or `triton` package appears, and `scripts/install.sh` does the same on a Linux machine with no GPU. GPU builds are optional (`--build-arg ACCELERATOR=gpu`, `scripts/install.sh --gpu`); the NVIDIA wheels they pull in are under NVIDIA's proprietary licence, which then applies to that build. A plain `pip install -r requirements.txt` on Linux, without the installer, still resolves them (multi-gigabyte): install `torch` and `torchvision` from the CPU index first, as docs/INSTALL.md, "Linux without a GPU", shows |
