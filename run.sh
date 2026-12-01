#!/bin/bash
# Container CMD. Sets up the workspace from environment variables (normally supplied by
# launch.py from a preset). Every step is skipped when its variable is unset, so the
# image also works as a plain pod. There are two modes:
#
#   Interactive (default): starts the base image's services (Jupyter/SSH), runs the
#   setup and keeps the container running. Setup errors don't stop it.
#
#   Job (JOB_CMD is set): doesn't start the services. Stops at the first setup error,
#   otherwise runs JOB_CMD, and the container exits with its exit code. Not allowed on
#   RunPod, where a pod may restart after its command exits, which would repeat the job.
#
#   GITHUB_SSH / GITHUB_SSH_PUB  private/public deploy key for cloning private repos
#   REPOS              space-separated "git_url#branch" entries (branch optional),
#                      cloned into $CODE_DIR (skipped if the directory already exists)
#   EDITABLE_INSTALLS  space-separated directories (relative to $CODE_DIR) to `uv pip install -e`
#   PIP_PACKAGES       space-separated packages to `uv pip install`
#   HF_DATASETS        space-separated Hugging Face dataset ids, downloaded to $DATA_DIR/<name>
#   WANDB_API_KEY      if set, `wandb login`
#   EXTRA_DOWNLOADS    space-separated URLs fetched into $CODE_DIR and made executable
#   POST_SETUP_CMD     command run (via bash -c) in $CODE_DIR after everything else
#   JOB_CMD            job mode: command run (via bash -c) in $CODE_DIR after the setup
#   CODE_DIR / DATA_DIR  default /workspace/code and /workspace/data
#
# Don't use `set -x` here: it prints the values of variables, including the secrets,
# even in tests like [[ -n "$GITHUB_SSH" ]].

log() { echo "run.sh: $*"; }

if [[ -n "$JOB_CMD" && -n "$RUNPOD_POD_ID" ]]; then
    log "ERROR: JOB_CMD isn't allowed on RunPod, so it won't run. Starting in interactive mode." >&2
    unset JOB_CMD
fi

if [[ -n "$JOB_CMD" ]]; then
    set -eo pipefail
    trap 'log "ERROR: setup failed, so JOB_CMD was not run" >&2' ERR
else
    # Start base image services (Jupyter/SSH) in background
    /start.sh &

    # Wait a moment for services to start
    sleep 2
fi

CODE_DIR=${CODE_DIR:-/workspace/code}
DATA_DIR=${DATA_DIR:-/workspace/data}
mkdir -p "$CODE_DIR" "$DATA_DIR" ~/.ssh

if [[ -n "$GITHUB_SSH" ]]; then
    log "setting up the GitHub key"
    echo "$GITHUB_SSH" > ~/.ssh/github_ssh && chmod 600 ~/.ssh/github_ssh
    echo "$GITHUB_SSH_PUB" > ~/.ssh/github_ssh.pub && chmod 600 ~/.ssh/github_ssh.pub
    unset GITHUB_SSH

    eval "$(ssh-agent -s)"
    ssh-add ~/.ssh/github_ssh
    cat > ~/.ssh/config << EOC
Host github.com
    User git
    IdentityFile ~/.ssh/github_ssh
EOC
    chmod 600 ~/.ssh/config

    # Source - https://stackoverflow.com/a/47708298
    # Posted by VonC, modified by community. See post 'Timeline' for change history
    # Retrieved 2026-06-14, License - CC BY-SA 4.0
    touch ~/.ssh/known_hosts  # ssh-keygen -R fails without it
    ssh-keygen -R github.com
    curl -fsSL https://api.github.com/meta | jq -r '.ssh_keys | .[]' | sed -e 's/^/github.com /' >> ~/.ssh/known_hosts
fi

cd "$CODE_DIR" || exit 1

for entry in $REPOS; do
    url=${entry%%#*}
    branch=""
    [[ "$entry" == *#* ]] && branch=${entry#*#}
    dir=$(basename "$url" .git)
    if [[ -d "$dir" ]]; then
        log "$dir already exists, skipping clone"
    elif [[ -n "$branch" ]]; then
        git clone -b "$branch" "$url"
    else
        git clone "$url"
    fi
done

for pkg_dir in $EDITABLE_INSTALLS; do
    log "installing $pkg_dir"
    uv pip install -e "$pkg_dir"
done

if [[ -n "$PIP_PACKAGES" ]]; then
    log "installing PIP_PACKAGES"
    # shellcheck disable=SC2086
    uv pip install $PIP_PACKAGES
fi

for dataset in $HF_DATASETS; do
    log "downloading $dataset"
    hf download --repo-type dataset "$dataset" --local-dir "$DATA_DIR/${dataset##*/}"
done

if [[ -n "$WANDB_API_KEY" ]]; then
    log "logging in to W&B"
    wandb login
    # reads WANDB_API_KEY from the environment
fi

for download_url in $EXTRA_DOWNLOADS; do
    wget -N "$download_url"
    chmod +x "$(basename "$download_url")"
done

if [[ -n "$POST_SETUP_CMD" ]]; then
    log "running POST_SETUP_CMD"
    bash -c "$POST_SETUP_CMD"
fi

log "Setup finished."

if [[ -n "$JOB_CMD" ]]; then
    log "running JOB_CMD"
    # exec: the container exits with the command's exit code
    exec bash -c "$JOB_CMD"
fi

# Keep the container running with the background services
wait
