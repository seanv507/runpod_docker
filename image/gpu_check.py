"""Use torch, cupy, polars and XGBoost on the GPU in one process.

    python /app/gpu_check.py

They share CUDA libraries, so one can break another even if each works on its own.
Run this on every new kind of machine: code compiled at runtime (cupy's kernels, for
example) can fail on an older driver even when the container starts. It imports
smoke_test.py (wheel/smoke_test.py in the repo, next to this file in the image).
"""

import cupy as cp
import polars as pl
import torch

import smoke_test


def check_torch():
    x = torch.randn(256, 256, device="cuda")
    torch.linalg.solve(x @ x.T + torch.eye(256, device="cuda"), x)
    conv = torch.nn.Conv2d(3, 8, 3).cuda()  # uses cuDNN
    conv(torch.randn(2, 3, 32, 32, device="cuda")).sum().backward()
    print(f"torch {torch.__version__} on {torch.cuda.get_device_name()}")


def check_cupy():
    # an elementwise kernel (compiled at runtime) and cuBLAS
    x = cp.arange(10_000, dtype=cp.float32).reshape(100, 100)
    assert float(cp.sum(cp.sin(x) ** 2 + cp.cos(x) ** 2)) > 9_999
    cp.linalg.norm(x @ x.T)
    print(f"cupy {cp.__version__}")


def check_polars():
    # raise_on_fail: otherwise polars silently uses the CPU
    lf = pl.LazyFrame({"k": ["a", "b", "a", None], "v": [1, 2, 3, 4]})
    out = (
        lf.group_by("k")
        .agg(pl.col("v").sum())
        .join(lf.select("k").unique(), on="k")
        .sort("k")
        .collect(engine=pl.GPUEngine(raise_on_fail=True))
    )
    assert out.rows() == [("a", 4), ("b", 2)], out
    print(f"polars {pl.__version__}")


def loaded_cuda_libraries():
    """Paths of the loaded CUDA libraries, to spot copies from outside the venv."""
    names = ("libcu", "libnv", "libnccl")
    with open("/proc/self/maps") as f:
        paths = {line.split()[-1] for line in f if "/" in line}
    return sorted(p for p in paths if p.rsplit("/", 1)[-1].startswith(names))


def main():
    check_torch()
    check_cupy()
    check_polars()
    smoke_test.check_build(None)
    smoke_test.check_training("cuda")
    check_torch()  # still works after the others have loaded
    print("\nLoaded CUDA libraries:", *loaded_cuda_libraries(), sep="\n  ")
    print("OK")


if __name__ == "__main__":
    main()
