"""Test how gpu_check.py handles errors from polars' default (streaming) GPU engine.

Needs a GPU. From the repo root, test the local gpu_check.py without rebuilding the image:

    docker run --rm --gpus all -v "$PWD/image/gpu_check.py:/app/gpu_check.py:ro" \
        -v "$PWD/tests:/tests:ro" fcn_runpod:<tag> python /tests/test_gpu_check.py
"""

import contextlib
import io
import sys
from unittest import mock

sys.path.insert(0, "/app")

import gpu_check  # noqa: E402
from cudf_polars.engine.default_singleton_engine import (  # noqa: E402
    DefaultSingletonEngine,
)

# the error on a RunPod host with two NUMA nodes and the GPU on node 1
NUMA_ERROR = (
    "RapidsMPF fatal error at: /__w/rapidsmpf/rapidsmpf/cpp/src/system_info.cpp:131: "
    "No GPUs found on current NUMA node 0"
)


def run_main(error=None):
    """Run gpu_check.main(), with the streaming engine raising `error` if given."""
    patch = contextlib.nullcontext()
    if error:
        patch = mock.patch.object(
            DefaultSingletonEngine, "get_or_create", side_effect=error
        )
    out = io.StringIO()
    raised = None
    with patch, contextlib.redirect_stdout(out):
        try:
            gpu_check.main()
        except Exception as e:
            raised = e
    return out.getvalue(), raised


def numa_error_is_a_warning():
    out, raised = run_main(RuntimeError(NUMA_ERROR))
    assert raised is None, repr(raised)[:200]
    assert "WARNING" in out and "NUMA" in out, out
    assert "(in-memory)" in out and "trained on cuda" in out, out
    assert out.rstrip().endswith("OK"), out


def other_errors_still_fail():
    out, raised = run_main(RuntimeError("some other failure"))
    assert raised is not None and "some other failure" in str(raised), repr(raised)
    assert "WARNING" not in out, out


def no_warning_when_streaming_works():
    out, raised = run_main()
    assert raised is None, repr(raised)[:200]
    assert "WARNING" not in out and "(streaming)" in out, out
    assert out.rstrip().endswith("OK"), out


failed = 0
# the last test starts the real engine, so it must come after the simulated errors
for test in (
    numa_error_is_a_warning,
    other_errors_still_fail,
    no_warning_when_streaming_works,
):
    try:
        test()
        print("PASS ", test.__name__)
    except Exception as e:
        failed += 1
        print("FAIL ", test.__name__, "-", type(e).__name__, str(e)[:300])
print(f"{failed} failed")
sys.exit(failed > 0)
