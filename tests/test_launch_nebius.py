"""Tests for launch_nebius.py. They only print commands, so they need no login and cost
nothing. Run from the repo root: .venv/bin/python tests/test_launch_nebius.py
"""

import shlex
import subprocess
import sys
import tempfile

PRESET = "presets/nebius_criteo.yaml"
IMAGE = "docker.io/seanv507/fcn_runpod:0.2.0"
results = []


def run(*args):
    return subprocess.run(
        [sys.executable, "launch_nebius.py", *args], capture_output=True, text=True
    )


def command(*args):
    """The nebius command as an argument list."""
    r = run(*args, "--dry-run")
    assert r.returncode == 0, r.stderr[-300:]
    return shlex.split(r.stdout)


def values(cmd, flag):
    return [cmd[i + 1] for i, arg in enumerate(cmd) if arg == flag]


def refused(expected, *args):
    r = run(*args, "--dry-run")
    assert r.returncode != 0, r.stdout
    assert expected in r.stderr and "Traceback" not in r.stderr, r.stderr[-300:]
    assert "nebius ai" not in r.stdout, r.stdout


def preset_file(text):
    f = tempfile.NamedTemporaryFile("w", suffix=".yaml")
    f.write(text)
    f.flush()
    return f


def job():
    cmd = command("job", "--preset", PRESET, "--pricing-policy-id", "policy-1")
    assert cmd[:4] == ["nebius", "ai", "job", "create"], cmd
    assert values(cmd, "--image") == [IMAGE], cmd
    assert values(cmd, "--container-command") == ["/app/run.sh"], cmd
    assert values(cmd, "--restart-policy") == ["never"], cmd
    assert len(values(cmd, "--timeout")) == 1, cmd
    assert "--preemptible" in cmd and "--on-demand" not in cmd, cmd
    assert values(cmd, "--spot-pricing-policy-id") == ["policy-1"], cmd
    assert "--follows-spot-price" not in cmd and "--ssh-key" not in cmd, cmd


def job_cmd_is_one_argument():
    cmd = command("job", "--preset", PRESET, "--on-demand")
    job_cmds = [v for v in values(cmd, "--env") if v.startswith("JOB_CMD=")]
    assert len(job_cmds) == 1, cmd
    assert '"$(cat sweep_counts.yaml)"' in job_cmds[0], job_cmds
    assert "python criteo_functions.py" in job_cmds[0], job_cmds
    tricky = "JOB_CMD=echo \"a, b\" 'c' | cat; pwd"
    cmd = command("job", "--preset", PRESET, "--on-demand", "--env", tricky)
    assert tricky in values(cmd, "--env"), cmd


def spot_needs_a_price_choice():
    refused("price", "job", "--preset", PRESET)
    cmd = command("job", "--preset", PRESET, "--follow-spot-price")
    assert "--preemptible" in cmd and "--follows-spot-price" in cmd, cmd
    assert "--spot-pricing-policy-id" not in cmd, cmd


def price_option_replaces_the_presets():
    with preset_file(
        f"nebius: {{image: {IMAGE}, job: {{pricing_policy_id: policy-1}}}}\n"
        'env: {JOB_CMD: "true"}\n'
    ) as f:
        cmd = command("job", "--preset", f.name)
        assert values(cmd, "--spot-pricing-policy-id") == ["policy-1"], cmd
        cmd = command("job", "--preset", f.name, "--follow-spot-price")
        assert "--follows-spot-price" in cmd and "policy-1" not in cmd, cmd
        cmd = command("job", "--preset", f.name, "--on-demand")
        assert "--on-demand" in cmd and "policy-1" not in cmd, cmd


def on_demand():
    cmd = command("job", "--preset", PRESET, "--on-demand")
    assert "--on-demand" in cmd and "--preemptible" not in cmd, cmd
    assert "--follows-spot-price" not in cmd, cmd


def secrets_are_references():
    cmd = command("job", "--preset", PRESET, "--on-demand")
    secrets = [v.partition("=")[0] for v in values(cmd, "--env-secret")]
    assert secrets == ["WANDB_API_KEY"], cmd
    assert not any("WANDB_API_KEY" in v for v in values(cmd, "--env")), cmd


def plain_secrets_are_refused():
    r = run("job", "--preset", PRESET, "--on-demand", "--env", "HF_TOKEN=FAKE_value", "--dry-run")
    assert r.returncode != 0 and "env_secret" in r.stderr, r.stderr[-300:]
    assert "FAKE_value" not in r.stdout + r.stderr, "the secret was printed"
    with preset_file(
        f"nebius: {{image: {IMAGE}, spot: false}}\n"
        'env: {JOB_CMD: "true", OTHER: "{{ RUNPOD_SECRET_X }}"}\n'
    ) as f:
        refused("RUNPOD_SECRET", "job", "--preset", f.name)


def secret_references_can_be_overridden():
    cmd = command("job", "--preset", PRESET, "--on-demand", "--env-secret", "WANDB_API_KEY=other",
                  "--env-secret", "HF_TOKEN=hf")
    assert values(cmd, "--env-secret") == ["WANDB_API_KEY=other", "HF_TOKEN=hf"], cmd


def job_needs_job_cmd():
    refused("JOB_CMD", "job", "--preset", PRESET, "--on-demand", "--env", "JOB_CMD=")


def timeout_cannot_be_removed():
    with preset_file(
        f"nebius: {{image: {IMAGE}, spot: false, job: {{timeout: null}}}}\n"
        'env: {JOB_CMD: "true"}\n'
    ) as f:
        refused("timeout", "job", "--preset", f.name)


def devlab():
    cmd = command("devlab", "--preset", PRESET)
    assert cmd[:4] == ["nebius", "ai", "devlab", "create"], cmd
    assert values(cmd, "--primary-route-port") == ["8888"], cmd
    assert values(cmd, "--container-command") == ["/app/run.sh"], cmd
    assert any(v.startswith("JUPYTER_PASSWORD=") for v in values(cmd, "--env-secret")), cmd
    assert not any(v.startswith("JOB_CMD=") for v in values(cmd, "--env")), cmd
    # these options only exist for Jobs, and --public would add a public IP
    for flag in ("--timeout", "--restart-policy", "--preemptible", "--on-demand",
                 "--follows-spot-price", "--spot-pricing-policy-id", "--public"):
        assert flag not in cmd, (flag, cmd)


def devlab_needs_a_password():
    refused("JUPYTER_PASSWORD", "devlab", "--preset", PRESET, "--env-secret", "JUPYTER_PASSWORD=")


def overrides():
    cmd = command("job", "--preset", PRESET, "--on-demand", "--platform", "gpu-h100-sxm",
                  "--timeout", "30m", "--name", "x", "--env", "WANDB_AGENT_RUNS=1")
    assert values(cmd, "--platform") == ["gpu-h100-sxm"], cmd
    assert values(cmd, "--timeout") == ["30m"] and values(cmd, "--name") == ["x"], cmd
    assert "WANDB_AGENT_RUNS=1" in values(cmd, "--env"), cmd


def unknown_settings_are_refused():
    with preset_file(
        f"nebius: {{image: {IMAGE}, spot: false, tiemout: 5m}}\n"
        'env: {JOB_CMD: "true"}\n'
    ) as f:
        refused("tiemout", "job", "--preset", f.name)


def runpod_presets_are_refused():
    refused("no `nebius:` section", "job", "--preset", "presets/criteo.yaml")


for test in (
    job,
    job_cmd_is_one_argument,
    spot_needs_a_price_choice,
    price_option_replaces_the_presets,
    on_demand,
    secrets_are_references,
    plain_secrets_are_refused,
    secret_references_can_be_overridden,
    job_needs_job_cmd,
    timeout_cannot_be_removed,
    devlab,
    devlab_needs_a_password,
    overrides,
    unknown_settings_are_refused,
    runpod_presets_are_refused,
):
    try:
        test()
        results.append(True)
        print("PASS ", test.__name__)
    except Exception as e:
        results.append(False)
        print("FAIL ", test.__name__, "-", type(e).__name__, str(e)[:250])
print(sum(results), "of", len(results), "passed")
sys.exit(not all(results))
