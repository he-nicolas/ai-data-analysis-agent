# ADR 0002: Container images built from uv.lock, multi-stage, non-root

- Status: accepted
- Date: 2026-12-14

## Context

The original images installed dependencies with `pip install -e .`, ignoring `uv.lock`, so
two builds of the same commit could contain different package versions. The backend image
also carried the Streamlit frontend, test and notebook tooling, and a C compiler
(`build-essential`), and both images ran as root. The backend image was 1.65 GB unpacked.

The target runtime (Azure Container Apps, consumption plan, scale to zero) runs `linux/amd64`
and pulls the image on every cold start, so image size directly affects first-request latency.

## Decision

- **Dependency groups** in `pyproject.toml`: the project dependencies are exactly the backend
  runtime; `frontend` (Streamlit) and `dev` (pytest, ruff, notebook kernel) are separate groups.
  Local `uv sync` installs all of them via `tool.uv.default-groups`.
- **Install from the lockfile** with `uv sync --frozen` in a build stage; each image selects
  only its group (`--no-default-groups` for the backend, `--only-group frontend` for the frontend).
  CI uses the same lockfile.
- **Multi-stage build**: the runtime stage copies only the virtualenv, with no uv, no compiler
  and no build cache.
- **Non-root user** (`app`, UID 10001). Example data stays root-owned (opened read-only); only
  `data/uploaded_files` and `logs` are writable.
- **Explicit `linux/amd64` builds** (`docker buildx build --platform linux/amd64`), since
  development happens on Apple silicon (arm64).
- File paths get in-code defaults, so containers do not depend on a `.env` file.

## Consequences

- Backend image: 1.65 GB → 565 MB unpacked (358 MB → 124 MB compressed). The frontend shrinks
  only slightly (834 MB → 757 MB); Streamlit and its dependencies make up most of it.
- Builds are reproducible: changing a dependency requires updating `uv.lock` (`uv lock`), and
  `--frozen` fails the build if the two are out of sync.
- Dependencies that were previously only present transitively (pandas and python-multipart via
  Streamlit) are now declared explicitly.
