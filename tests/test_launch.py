import json, subprocess, sys
from runpod.api.mutations.pods import generate_pod_deployment_mutation as mutation
results = []
def run(*a):
    return subprocess.run([sys.executable, "launch.py", "create", "--dry-run", *a], capture_output=True, text=True)
def check(name, fn):
    try: fn(); results.append(True); print("PASS ", name)
    except Exception as e: results.append(False); print("FAIL ", name, "-", type(e).__name__, str(e)[:150])
def req(*a):
    r = run(*a); assert r.returncode == 0, r.stderr[-150:]; return json.loads(r.stdout)
IMG = "seanv507/fcn_runpod:0.2.0"
def gpu(preset):
    r = req("--preset", preset)
    assert r["image_name"] == IMG and r["allowed_cuda_versions"] == ["13.2"] and r["gpu_type_id"] and r["cloud_type"] == "SECURE", r
    assert r.get("instance_id") is None and "PIP_PACKAGES" not in r["env"], r
    m = mutation(**{k: v for k, v in r.items()}); assert "podFindAndDeployOnDemand" in m and 'allowedCudaVersions: ["13.2"]' in m
def cpu():
    r = req("--preset", "presets/criteo_cpu.yaml")
    assert r["instance_id"] == "cpu3g-8-32" and r["gpu_type_id"] is None and r["allowed_cuda_versions"] is None and r["image_name"] == IMG and r["volume_in_gb"] == 0, r
    m = mutation(**r); assert "deployCpuPod" in m and 'instanceId: "cpu3g-8-32"' in m and "gpu" not in m.lower().replace("gpu_", "").split("env:")[0], m
def https():
    for p in ("criteo", "criteo_cpu"):
        e = req("--preset", f"presets/{p}.yaml")["env"]
        assert e["REPOS"].startswith("https://") and "GITHUB_SSH" not in e and e["WANDB_API_KEY"].startswith("{{ RUNPOD_SECRET_"), e
def both(*a):
    r = run(*a); assert r.returncode != 0 and "instance" in r.stderr and "Traceback" not in r.stderr, r.stderr[-150:]
def flag():
    r = req("--image", IMG, "--instance-id", "cpu3c-4-8"); assert r["instance_id"] == "cpu3c-4-8" and r["gpu_type_id"] is None
check("fcn.yaml", lambda: gpu("presets/fcn.yaml"))
check("criteo.yaml", lambda: gpu("presets/criteo.yaml"))
check("criteo_cpu.yaml makes a CPU pod request", cpu)
check("criteo presets clone over HTTPS, secrets are references", https)
check("--instance-id without a preset", flag)
check("--gpu with a CPU preset is refused", lambda: both("--preset", "presets/criteo_cpu.yaml", "--gpu", "NVIDIA A40"))
check("--instance-id with a GPU preset is refused", lambda: both("--preset", "presets/fcn.yaml", "--instance-id", "cpu3c-4-8"))
print(sum(results), "of", len(results), "passed")
