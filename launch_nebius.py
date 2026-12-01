"""Launch Nebius Jobs (headless) and Devlabs (Jupyter) with the image from Dockerfile.uv.

Builds a `nebius ai job create` or `nebius ai devlab create` command from a preset.

Examples:
    uv run launch_nebius.py job --preset presets/nebius_criteo.yaml --on-demand --dry-run
    uv run launch_nebius.py job --preset presets/nebius_criteo.yaml --pricing-policy-id <id> --validate
    uv run launch_nebius.py job --preset presets/nebius_criteo.yaml --pricing-policy-id <id>
    uv run launch_nebius.py devlab --preset presets/nebius_criteo.yaml --dry-run

--dry-run only prints the command. --validate asks Nebius to check the request without
creating anything. **Without either, this creates something you pay for.** Both need a
logged-in nebius CLI, except --dry-run.

Secrets are references to SecretStash secrets (`env_secret`), never plain values.
"""

import argparse
import shlex
import subprocess
import sys

from launch import parse_env_overrides, read_preset

COMMON_DEFAULTS = {
    "name": "runpod-docker",
    "image": None,
    "platform": "gpu-h200-sxm",
    "machine": "1gpu-16vcpu-200gb",  # Nebius calls this the platform's preset
    "disk_size": "100Gi",
}
# A preset's nebius section can also have `job` and `devlab` sections, whose values
# override the common ones.
KIND_DEFAULTS = {
    "job": {
        "timeout": "1h",
        "spot": True,
        "pricing_policy_id": None,
        "follow_spot_price": False,
    },
    "devlab": {"port": 8888},
}
# these must come from SecretStash
SECRET_NAMES = {
    "AWS_SECRET_ACCESS_KEY",
    "GITHUB_SSH",
    "HF_TOKEN",
    "JUPYTER_PASSWORD",
    "NTFY_TOPIC",
    "RUNPOD_API_KEY",
    "WANDB_API_KEY",
}


def load_settings(args):
    preset = read_preset(args.preset)
    if args.preset and "nebius" not in preset:
        sys.exit(f"{args.preset} has no `nebius:` section")
    nebius = dict(preset.get("nebius") or {})
    sections = {kind: nebius.pop(kind, None) or {} for kind in KIND_DEFAULTS}

    # top-level values can be for either kind, so check them against both
    allowed = {**COMMON_DEFAULTS, **KIND_DEFAULTS["job"], **KIND_DEFAULTS["devlab"]}
    unknown = set(nebius) - set(allowed)
    for kind, section in sections.items():
        unknown |= set(section) - set(COMMON_DEFAULTS) - set(KIND_DEFAULTS[kind])
    if unknown:
        sys.exit(f"Unknown nebius settings in the preset: {', '.join(sorted(unknown))}")

    settings = {**COMMON_DEFAULTS, **KIND_DEFAULTS[args.command], **nebius, **sections[args.command]}
    for key in settings:
        value = getattr(args, key, None)
        if value is not None:
            settings[key] = value
    if args.command == "job":
        # a price option on the command line replaces the preset's
        if args.on_demand:
            settings["spot"] = False
        elif args.pricing_policy_id:
            settings.update(spot=True, follow_spot_price=False)
        elif args.follow_spot_price:
            settings.update(spot=True, pricing_policy_id=None)
    if not settings["image"]:
        sys.exit("No image given: set nebius.image in the preset or pass --image")

    env = {k: str(v) for k, v in (preset.get("env") or {}).items()}
    env.update(parse_env_overrides(args.env))
    secrets = {k: str(v) for k, v in (preset.get("env_secret") or {}).items()}
    if args.command == "devlab":
        env.pop("JOB_CMD", None)  # it would stop Jupyter from starting
    else:
        secrets.pop("JUPYTER_PASSWORD", None)  # Jobs don't start Jupyter
    secrets.update(parse_env_overrides(args.env_secret))
    # KEY= removes a preset entry
    env = {k: v for k, v in env.items() if v != ""}
    secrets = {k: v for k, v in secrets.items() if v != ""}
    check_env(env, secrets)
    return settings, env, secrets


def check_env(env, secrets):
    # don't print the values: they may be secrets
    plain = sorted(SECRET_NAMES & set(env))
    if plain:
        sys.exit(f"{', '.join(plain)} must be in env_secret (a SecretStash secret), not env")
    runpod = sorted(k for k, v in {**env, **secrets}.items() if "RUNPOD_SECRET" in v)
    if runpod:
        sys.exit(f"RUNPOD_SECRET references don't work on Nebius: {', '.join(runpod)}")
    both = sorted(set(env) & set(secrets))
    if both:
        sys.exit(f"Set in both env and env_secret: {', '.join(both)}")


def price_options(settings):
    """Options for the machine's price. Spot needs an explicit choice, see below."""
    if not settings["spot"]:
        return ["--on-demand"]
    policy, follow = settings["pricing_policy_id"], settings["follow_spot_price"]
    if bool(policy) == bool(follow):
        sys.exit(
            "Choose one price option for a spot Job: --pricing-policy-id (stops the Job "
            "if the price goes above your limit), --follow-spot-price (NO price limit: "
            "it can go above the on-demand price), or use --on-demand"
        )
    if policy:
        return ["--preemptible", "--spot-pricing-policy-id", policy]
    return ["--preemptible", "--follows-spot-price"]


def build_command(args):
    settings, env, secrets = load_settings(args)
    command = ["nebius", "ai", args.command, "create", "--async"]
    for key, flag in (
        ("name", "--name"),
        ("image", "--image"),
        ("platform", "--platform"),
        ("machine", "--preset"),
        ("disk_size", "--disk-size"),
    ):
        command += [flag, str(settings[key])]
    # run it explicitly: the docs don't say if the image's own command is kept
    command += ["--container-command", "/app/run.sh"]

    if args.command == "job":
        if "JOB_CMD" not in env:
            sys.exit("A Job needs JOB_CMD in env. Without it, run.sh runs until the timeout.")
        if not settings["timeout"]:
            sys.exit("A Job needs a timeout")
        command += ["--timeout", str(settings["timeout"]), "--restart-policy", "never"]
        command += price_options(settings)
    else:
        if "JUPYTER_PASSWORD" not in secrets:
            sys.exit("A Devlab needs JUPYTER_PASSWORD in env_secret: its URL may be public")
        command += ["--primary-route-port", str(settings["port"])]

    for key, value in env.items():
        command += ["--env", f"{key}={value}"]
    for key, value in secrets.items():
        command += ["--env-secret", f"{key}={value}"]
    return command


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    job = sub.add_parser("job", help="run JOB_CMD, then release the machine")
    devlab = sub.add_parser("devlab", help="start Jupyter. Billed until you stop it, and its disk until you delete it")

    for p in (job, devlab):
        p.add_argument("--preset", help="YAML preset with `nebius`, `env` and `env_secret` sections")
        p.add_argument("--name")
        p.add_argument("--image", help="docker image, e.g. docker.io/seanv507/fcn_runpod:0.2.0")
        p.add_argument("--platform", help="e.g. gpu-h200-sxm")
        p.add_argument("--machine", help="the platform's preset, e.g. 1gpu-16vcpu-200gb")
        p.add_argument("--disk-size", dest="disk_size", help="e.g. 100Gi")
        p.add_argument("--env", action="append", default=[], metavar="KEY=VALUE",
                       help="override/add an env var (repeatable); KEY= removes it")
        p.add_argument("--env-secret", dest="env_secret", action="append", default=[], metavar="KEY=SECRET",
                       help="override/add an env var from a SecretStash secret (repeatable); KEY= removes it")
        mode = p.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true", help="only print the command")
        mode.add_argument("--validate", action="store_true", help="check the request with Nebius, without creating anything")

    job.add_argument("--timeout", help="5m to 168h")
    price = job.add_mutually_exclusive_group()
    price.add_argument("--on-demand", action="store_true", help="don't use a spot machine")
    price.add_argument("--pricing-policy-id", dest="pricing_policy_id", help="use a spot machine, with this policy's price limit")
    price.add_argument("--follow-spot-price", dest="follow_spot_price", action="store_true", default=None,
                       help="use a spot machine, with NO price limit")
    devlab.add_argument("--port", type=int, help="Jupyter's port")

    args = parser.parse_args()
    command = build_command(args)
    if args.dry_run:
        print(shlex.join(command))
        return
    if args.validate:
        command.append("--dry-run")
    sys.exit(subprocess.run(command).returncode)


if __name__ == "__main__":
    main()
