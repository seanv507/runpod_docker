# runpod_docker

A Docker image and launchers for RunPod pods and Nebius Jobs and Devlabs. The image extends RunPod's base image, so Jupyter, SSH and CUDA setup work as usual. It adds a Python 3.14 environment with torch, polars 2, RAPIDS and the XGBoost fork, installed from a uv lockfile. When the container starts, `run.sh` sets up the workspace: it clones repos, installs packages and downloads datasets, all driven by pod environment variables. Presets in `presets/` describe each project's setup, and `launch.py` creates pods with the RunPod Python SDK.

## Files

- `Dockerfile.uv`: the image. Base `runpod/base:2.1.1-cuda1320-ubuntu2404` (CUDA 13.2), with uv and a Python 3.14 venv at `/opt/.venvs/ML` on `PATH`.
- `image/pyproject.toml`, `image/uv.lock`: Python packages baked into the image (see below).
- `image/gpu_check.py`: tests torch, cupy, polars and XGBoost together on the GPU.
- `wheel/`, `.github/workflows/xgboost-wheel.yml`: build and test a CUDA wheel of the XGBoost fork (see below).
- `run.sh`: the container `CMD`. It starts `/start.sh` (Jupyter/SSH) in the background, then runs the env-driven setup.
- `launch.py`: creates, lists, stops and terminates RunPod pods.
- `launch_nebius.py`: creates Nebius Jobs and Devlabs (see below).
- `presets/*.yaml`: per-project pod settings and env vars. `fcn.yaml` is the FCN/FuxiCTR Criteo setup. `criteo.yaml` and `criteo_cpu.yaml` run criteo_boost on a GPU pod and a CPU pod. `nebius_criteo.yaml` runs it on Nebius.
- `reference/start.sh`: a copy of the base image's `/start.sh`, for reference.

## Build and push

```bash
docker build --platform linux/amd64 -f Dockerfile.uv -t fcn_runpod:0.2.0 .
docker tag fcn_runpod:0.2.0 seanv507/fcn_runpod:0.2.0
docker login
docker push seanv507/fcn_runpod:0.2.0
```

After pushing a new tag, update `pod.image` in the preset, or pass `--image`. Keep the old tags: RAPIDS nightlies can disappear from their index, and then an old image can't be rebuilt.

Test locally. With no env vars set, every setup step is skipped:
```bash
docker run --rm -it --platform linux/amd64 fcn_runpod:0.2.0
docker run --rm -it --platform linux/amd64 fcn_runpod:0.2.0 /bin/bash
docker run --rm --gpus all fcn_runpod:0.2.0 python /app/gpu_check.py
```

Run `python /app/gpu_check.py` on each new kind of GPU machine too. It prints the CUDA libraries it loaded. Apart from the NVIDIA driver's, they should all be under `/opt/.venvs/ML`.

## Python packages

`image/` is a uv project, separate from the launcher's in the repo root. Its RAPIDS settings and package versions match [criteo_boost](https://github.com/seanv507/criteo_boost). To change packages, edit `image/pyproject.toml`, then:
```bash
cd image
uv lock
uv sync --frozen --no-install-project --no-build   # optional: image/.venv, 7.8 GB
PYTHONPATH=../wheel .venv/bin/python gpu_check.py  # test it without building the image
```

To take criteo_boost's versions, copy its `uv.lock` over `image/uv.lock` before `uv lock`. uv keeps the versions in an existing lockfile where it can.

In a container, run `python`, not `uv run`. In a cloned project, `uv run` would create a second environment and download everything again.

## XGBoost wheel

The **XGBoost wheel** workflow builds [seanv507/xgboost](https://github.com/seanv507/xgboost) with CUDA 13.2. It tests the wheel on the CPU, then publishes it as a GitHub Release in this repo. The same wheel runs on GPU and CPU (`device="cuda"` or `"cpu"`) on x86_64 Linux with glibc 2.28 or newer. `image/pyproject.toml` installs it from the release URL.

1. Push the fork commit.
2. On GitHub, go to Actions → XGBoost wheel → Run workflow, and enter a branch or full commit SHA. **If the tests pass, this publishes a release.**
3. GitHub's free runners have no GPU, so test the release on a GPU machine before using it. Use the URL from the run summary:
   ```bash
   uv run --no-project --isolated --python 3.14 --with "xgboost @ <wheel URL>" \
       wheel/smoke_test.py --device cuda --commit <full commit SHA>
   ```
4. Put the new URL in `image/pyproject.toml` and in [criteo_boost](https://github.com/seanv507/criteo_boost)'s `pyproject.toml`. Run `uv lock` in both projects, compare the two lockfiles and test criteo_boost.
5. Build and test a new image tag.

The version includes the commit, for example `3.5.0.dev0+gff12aef2f`. Never replace a released wheel: lockfiles store its hash. To change the build without changing the fork, push a new fork commit (an empty one works).

To build locally instead, lower `BUILD_JOBS` if you run out of memory:
```bash
docker build -f wheel/Dockerfile --build-arg XGBOOST_REF=<full commit SHA> \
    --build-arg BUILD_JOBS=2 --output type=local,dest=dist wheel
```

## run.sh environment variables

Each step runs only when its variable is set. Lists are space-separated.

| Variable | Effect |
|---|---|
| `GITHUB_SSH`, `GITHUB_SSH_PUB` | SSH key for cloning private GitHub repos (added to ssh-agent and `~/.ssh/config`) |
| `REPOS` | `git_url#branch` entries (the branch is optional), cloned into `$CODE_DIR`; a repo whose directory already exists is skipped |
| `EDITABLE_INSTALLS` | directories in `$CODE_DIR`, each installed with `uv pip install -e` |
| `PIP_PACKAGES` | packages to `uv pip install` |
| `HF_DATASETS` | Hugging Face dataset ids, each downloaded to `$DATA_DIR/<name>` |
| `WANDB_API_KEY` | `wandb login` |
| `EXTRA_DOWNLOADS` | URLs fetched into `$CODE_DIR` with `wget` and made executable |
| `POST_SETUP_CMD` | a command run with `bash -c` in `$CODE_DIR` at the end of the setup |
| `JOB_CMD` | turns on job mode (see below) |
| `CODE_DIR`, `DATA_DIR` | defaults are `/workspace/code` and `/workspace/data` |

### Job mode

By default, `run.sh` starts Jupyter and SSH, and keeps the container running. A failed setup step doesn't stop it.

With `JOB_CMD` set, it doesn't start Jupyter or SSH. It stops at the first setup error, or runs `JOB_CMD` with `bash -c` in `$CODE_DIR`. The container then exits with the command's exit code:
```bash
docker run --rm -e REPOS=https://github.com/seanv507/criteo_boost.git \
    -e JOB_CMD='cd criteo_boost && python -m pytest -q' fcn_runpod:0.2.0
```

`JOB_CMD` doesn't run on RunPod. A pod may restart after its command exits, which would repeat the job, so `run.sh` prints an error and starts in interactive mode instead.

## Launching pods

```bash
uv sync
export RUNPOD_API_KEY=...

uv run launch.py create --preset presets/fcn.yaml --dry-run   # print the request only
uv run launch.py create --preset presets/fcn.yaml
uv run launch.py create --preset presets/fcn.yaml --gpu "NVIDIA A40" --env HF_DATASETS=   # override GPU, skip the dataset download
uv run launch.py create --preset presets/criteo_cpu.yaml      # CPU pod
uv run launch.py list-gpus
uv run launch.py list
uv run launch.py stop <pod_id>
uv run launch.py terminate <pod_id>
```

Keep `allowed_cuda_versions` in step with the CUDA version of the base image in `Dockerfile.uv`. It's an exact list, not a minimum.

Setting `instance_id` (or `--instance-id`) makes a CPU pod, so it can't be combined with a GPU. CPU pods have no pod volume. Without a network volume, **everything, including `/workspace`, is wiped when the pod stops**. To train on one, also set `device: {value: cpu}` and `polars_engine: {value: cpu}` in the sweep config.

Command-line flags override the preset's `pod` section. `--env KEY=VALUE` adds or overrides an env var, and `--env KEY=` removes it.

### Secrets

Presets refer to secrets as RunPod secrets, for example `GITHUB_SSH: "{{ RUNPOD_SECRET_GITHUB_SSH }}"`, so the values never leave RunPod. Create these secrets in the RunPod console (Settings → Secrets) before you launch:

- `GITHUB_SSH`, `GITHUB_SSH_PUB` (only `fcn.yaml`): a GitHub deploy key, or a personal SSH key with access to the repos
- `WANDB_API_KEY`: a Weights & Biases API key
- `HF_TOKEN` (only `fcn.yaml`): a Hugging Face token

Use the exact names, including upper case.

## Nebius

`launch_nebius.py` builds a command for the [`nebius` CLI](https://docs.nebius.com/cli/install). Log in first with `nebius profile create`.

```bash
P=presets/nebius_criteo.yaml
uv run launch_nebius.py job --preset $P --on-demand --dry-run                # only print the command
uv run launch_nebius.py job --preset $P --pricing-policy-id <id> --validate  # check it with Nebius, create nothing
uv run launch_nebius.py job --preset $P --pricing-policy-id <id>             # BILLABLE: spot, with a price limit
uv run launch_nebius.py devlab --preset $P                                   # BILLABLE: Jupyter (not tested yet)

nebius ai job list
nebius ai job logs <job_id> --follow
nebius ai job cancel <job_id>
nebius ai devlab list
nebius ai devlab stop <devlab_id>     # its full disk is still billed
nebius ai devlab delete <devlab_id>   # ends all charges and deletes its files
```

| | Job | Devlab |
|---|---|---|
| Use | headless sweeps: runs `JOB_CMD`, then exits | Jupyter; ignores `JOB_CMD` |
| Stopping | when `JOB_CMD` ends or at the timeout, which is always set. The machine and disk are then released | **stop or delete it yourself** |
| Files | lost when the Job ends, so save results to W&B | `/workspace` is kept when it's stopped |
| Machine | spot or on demand | on demand only |

**Spot prices** can change every 15 minutes and go above the on-demand price. Each spot Job needs one of these options, set in the preset or on the command line:
- `--pricing-policy-id`: follows the spot price up to your limit. Above it, Nebius stops the Job. To create a policy, see [Nebius's docs](https://docs.nebius.com/signup-billing/manage-pricing-policy.md).
- `--follow-spot-price`: has **no price limit**.

`--on-demand` doesn't use spot. Check current prices with `nebius billing v1alpha1 spot-price list --all`. GPUs missing from that list, such as the L40S, have their price in Nebius's pricing docs.

**Nebius can stop a spot Job at any time.** It then goes to `ERROR` and isn't restarted. `train()` doesn't save checkpoints, so the current run's progress is lost. A Job can also succeed even if a sweep run fails, so check the runs in W&B. Don't use `stop_self()` on Nebius: it only works on RunPod.

**Secrets** are [SecretStash](https://docs.nebius.com/mysterybox/secrets/create.md) secrets, listed in `env_secret` as `VARIABLE: secret-name`. Create them in the console (Cryptography → SecretStash), in the same project. The documented CLI command puts the value in your shell history. **The key inside the secret must match the variable name.** For `nebius_criteo.yaml`, create:
- `wandb-api-key`, with the key `WANDB_API_KEY`
- `jupyter-password`, with the key `JUPYTER_PASSWORD` (only for Devlabs)

The launcher refuses common secret variables, such as `WANDB_API_KEY` and `HF_TOKEN`, in `env`. This is a fixed list (`SECRET_NAMES`), so it can't catch every secret.

**Drivers:** Nebius Jobs had driver 580 (CUDA 13.0) on 2026-12-01, but this CUDA 13.2 image still works on the H200. It includes `cuda-compat`, NVIDIA's newer driver libraries for [forward compatibility](https://docs.nvidia.com/deploy/cuda-compatibility/forward-compatibility.html). NVIDIA lists this for data center GPUs, some RTX cards and Jetson, but not GeForce. Run `gpu_check.py` on each new kind of machine. The image download took 4 to 7 minutes, so combine short runs into one Job.

## Adding a project

Copy `presets/fcn.yaml`, then change `pod.image` and the `env` entries. If the project needs extra system or Python packages baked into the image, add them to `Dockerfile.uv` or `image/pyproject.toml` (then run `uv lock`) and build a new tag.
