# runpod_docker

Docker image and launchers for RunPod pods and Nebius Jobs and Devlabs. Extracted from the FCN repo (`~/projects/FCN`), which no longer contains any Docker files. See README.md for user-facing docs.

## How the pieces fit
- `Dockerfile.uv`: extends `runpod/base:2.1.1-cuda1320-ubuntu2404` (CUDA 13.2, no torch). Installs `image/uv.lock` into a Python 3.14 venv at `/opt/.venvs/ML` (on PATH), runs CPU checks and sets `CMD` to `/app/run.sh`. Easy to break:
  - `UV_PROJECT_ENVIRONMENT` is set only for the image's `uv sync`. Otherwise `uv sync` in a cloned repo would change the image's venv.
  - `LD_LIBRARY_PATH` leaves out the base image's `/usr/local/cuda/lib64`, so its older CUDA libraries don't load before the ones uv installed.
  - Python and the venv are under `/opt`, because a volume mounted at `/workspace` hides what's there.
- `image/`: the uv project for the image's packages. The root `pyproject.toml` is only for the launcher. Its RAPIDS settings are copied from `~/projects/criteo_boost/pyproject.toml`, and its lockfile started as a copy of criteo_boost's, so keep both in step. It includes `pytest` because FuxiCTR needs it at runtime, so installing FuxiCTR in editable mode doesn't change any locked packages. It includes `pip` because otherwise `pip install` would use the base image's Python 3.12.
- `image/gpu_check.py`: uses torch, cupy, polars (`raise_on_fail=True`) and XGBoost on the GPU in one process, then prints the loaded CUDA libraries. Polars' in-memory engine (set up like criteo_boost's `gpu_engine()`) must work. The default streaming engine, used by plain `engine="gpu"`, must too, except that RapidsMPF's `No GPUs found on current NUMA node` error is only a warning. That happened on a RunPod host with two NUMA nodes and the GPU on node 1. The cause isn't confirmed: RapidsMPF may be built without NUMA support, so it always uses node 0. Use `executor="in-memory"` on those hosts. Copied to `/app` with `smoke_test.py`, which it imports.
- `run.sh`: runs at container start. It starts the base image's `/start.sh` (Jupyter/SSH) in the background, then does workspace setup in `/workspace/code` and `/workspace/data`, all driven by env vars. Each step is skipped when its variable is unset. Variables: `GITHUB_SSH`/`GITHUB_SSH_PUB`, `REPOS` (`url#branch`; `#` because branches may contain `/`), `EDITABLE_INSTALLS`, `PIP_PACKAGES`, `HF_DATASETS`, `WANDB_API_KEY`, `EXTRA_DOWNLOADS`, `POST_SETUP_CMD`, `JOB_CMD`, `CODE_DIR`/`DATA_DIR`. Clones are skipped when the folder exists, so restarts on a persistent volume are safe. With `JOB_CMD` set (job mode), it doesn't run `/start.sh`, stops at the first setup error and `exec`s the command, so the container returns its exit code. It refuses `JOB_CMD` when `RUNPOD_POD_ID` is set. **Never use `set -x` in it:** tracing prints secrets, even in tests like `[[ -n "$GITHUB_SSH" ]]`. Images up to 0.1.1 do this.
- `presets/*.yaml`: a `pod:` section holds the defaults for `launch.py` flags, and an `env:` section holds the pod env vars for `run.sh`. Secrets are always RunPod secret refs (`{{ RUNPOD_SECRET_<name> }}`), never plaintext. `fcn.yaml` is the FCN/FuxiCTR Criteo setup. `criteo.yaml` and `criteo_cpu.yaml` run criteo_boost. Keep `allowed_cuda_versions` (an exact list) in step with the base image's CUDA version in `Dockerfile.uv`.
- `launch.py`: uses the RunPod Python SDK (`runpod`). Subcommands are `create`, `list`, `list-gpus`, `stop` and `terminate`. CLI flags override the preset, and `--env KEY=VALUE` adds or overrides an env var (`KEY=` removes it). Needs `RUNPOD_API_KEY`, except for `--dry-run`. `instance_id` makes a CPU pod and can't be combined with a GPU. For CPU pods, the SDK doesn't send a volume size and always sets the `runpod-ubuntu` template. It also doesn't escape env values, so a `"`, a backslash or a newline in one can break the request.
- `launch_nebius.py`: builds a `nebius ai job|devlab create` command as an argument list (never a shell string) and runs it. It uses `read_preset` and `parse_env_overrides` from `launch.py`. `presets/nebius_*.yaml` have `nebius:` (with optional `job:` and `devlab:` overrides), `env:` and `env_secret:` sections. Keep these rules:
  - `--dry-run` only prints the command. `--validate` uses the CLI's own `--dry-run`, which also checks that secrets exist. Without either, it creates something billable.
  - Jobs always have a timeout, never restart and need `JOB_CMD`. Without it, `run.sh` would keep running until the timeout.
  - Spot Jobs need either a pricing policy or `--follow-spot-price`, which has no price limit.
  - Secrets are only SecretStash references. The key inside each secret must match the variable name. `SECRET_NAMES` is a fixed list, so add new secret variables to it.
  - Devlabs need `JUPYTER_PASSWORD`, never get `JOB_CMD`, and don't use a public IP or SSH (Nebius SSH goes to the VM, not the container).
  - It runs `/app/run.sh` explicitly, because the docs don't say if the image's own command is kept.
- `cuda-compat-13-2` (from the base image): keep it. It lets the CUDA 13.2 image run on Nebius Jobs, which have driver 580. It's loaded although it isn't in `LD_LIBRARY_PATH`; NVIDIA says its Container Toolkit does this. NVIDIA only lists data center GPUs, some RTX cards and Jetson, not GeForce, so keep the RunPod presets on 13.2 hosts.
- `wheel/Dockerfile`: builds a manylinux_2_28 CUDA 13.2 wheel of the XGBoost fork on Rocky 8, following upstream's CI. It takes a full commit SHA (`XGBOOST_REF`) and adds it to the version (`3.5.0-dev+g<sha9>`). Keep the `-dev`: XGBoost's own version parser needs it. `image/pyproject.toml` and criteo_boost's `pyproject.toml` use the same released wheel URL, so update them together.
- `wheel/smoke_test.py`: fails on a non-CUDA build, the wrong commit, any XGBoost warning (including unused fork parameters) or training on the wrong device. XGBoost only warns when it falls back to the CPU, so a successful fit doesn't prove the GPU was used.
- `.github/workflows/xgboost-wheel.yml`: manual workflow that builds, tests on CPU and publishes a GitHub Release. It's in this repo so the fork has no packaging changes and upstream's workflows aren't triggered. It refuses to replace an existing release, because lockfiles store the wheel's hash.
- `reference/start.sh`: a copy of the base image's `/start.sh`, for reference only. Don't edit it.

## Commands
```bash
uv sync                                                        # launcher deps (runpod, pyyaml)
uv run launch.py create --preset presets/fcn.yaml --dry-run    # safe: prints request only
bash -n run.sh                                                 # syntax check
uv run python tests/test_launch.py                             # launcher tests (dry runs, no API calls)
uv run python tests/test_launch_nebius.py                      # Nebius launcher tests (dry runs, no login needed)
docker run --rm --gpus all -v "$PWD/image/gpu_check.py:/app/gpu_check.py:ro" -v "$PWD/tests:/tests:ro" fcn_runpod:<tag> python /tests/test_gpu_check.py
bash tests/test_run_sh.sh fcn_runpod:<tag>                     # container tests; add "$PWD/run.sh" to test it without rebuilding
(cd image && uv lock)                                          # after editing image/pyproject.toml
docker build --check -f Dockerfile.uv .                        # lint only, no build
docker build --platform linux/amd64 -f Dockerfile.uv -t fcn_runpod:<tag> .
docker tag fcn_runpod:<tag> seanv507/fcn_runpod:<tag> && docker push seanv507/fcn_runpod:<tag>
```

## Conventions / cautions
- Creating a pod (`launch.py create` without `--dry-run`) costs money. So does creating a Nebius Job or Devlab (`launch_nebius.py` without `--dry-run` or `--validate`). Ask before running them, and before `docker push`.
- Running the wheel workflow publishes a release if its tests pass. Ask first.
- Docker builds are slow because the base image is large. Ask before building.
- After pushing a new image tag, update `pod.image` in the presets.
- `.dockerignore` excludes everything except the files `Dockerfile.uv` copies. Whitelist any new file the Dockerfile `COPY`s.
- Never delete a pushed image tag: RAPIDS nightlies can disappear, and then the image can't be rebuilt.
- Keep project-specific setup in presets, not in `run.sh`. If a new setup step is needed, add it to `run.sh` as a generic env-var-gated step.

## Status (2026-12-01)
`seanv507/fcn_runpod:0.2.0` (32.9 GB) is built and passes its checks on the laptop (RTX 2050, driver 595): the CPU smoke test, `gpu_check.py`, Jupyter and its kernel, and FuxiCTR's editable install and CSV demo. It's on Docker Hub and all presets use it. On 2026-12-01 it was tested on RunPod with the settings from `criteo.yaml` (RTX 4090, driver 595, CUDA 13.2) and `criteo_cpu.yaml` (`cpu3g`, 8 vCPUs). Setup, Jupyter, the W&B login, criteo_boost's tests and a small `cat_order="tree"` fit on real data worked on both. The only failure was polars' streaming engine on the GPU pod (see `gpu_check.py` above). The pods were created with RunPod's MCP tools, so `launch.py`'s real create requests, `fcn.yaml` and SSH are untested. 0.2.0 has the old `gpu_check.py`, which stops at that error. The new one will be in the next image. `tests/` also passes: job mode, setup errors, no secrets in the log, and the launcher's requests. On Nebius (eu-north1, driver 580), spot H200 Jobs passed `gpu_check.py` (with the new version added to 0.2.0) and a run through `run.sh` and `JOB_CMD`: criteo_boost's tests and the small fit, with the same log loss as on the laptop and RunPod. Those Jobs were created with the `nebius` CLI directly. `launch_nebius.py`'s Job commands pass `--validate` without secrets. Real launches with it, SecretStash secrets, pricing policies, Devlabs and full sweeps are untested. FuxiCTR needs `preprocess_polars` at `3da8d41` or later to read CSV files with polars 2.

The repo is on GitHub at `seanv507/runpod_docker` (remote `origin`). Older images are kept on Docker Hub, but don't launch them with secrets, because `run.sh` prints some of them in the container log (see above). 0.1.1 has the CUDA XGBoost build from the fork, and its venv can see the base image's torch. 0.1.0 has the same XGBoost build, but `import torch` fails in its venv and it is about 4 GB bigger (leftover uv cache). 0.0.9 has the PyPI xgboost, and 0.0.8 and earlier have the old FCN-specific `run.sh`. The presets use the RunPod secret `WANDB_API_KEY`. `fcn.yaml` also uses `GITHUB_SSH`, `GITHUB_SSH_PUB` and `HF_TOKEN`.
