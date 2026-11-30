# Builds a portable CUDA 13.2 wheel of the XGBoost fork. The wheel also runs on machines
# without a GPU (device="cpu"). No GPU is needed for the build.
#
#   docker build -f wheel/Dockerfile --build-arg XGBOOST_REF=<full commit SHA> \
#       --output type=local,dest=dist wheel
#
# Follows upstream's CI: the Rocky Linux 8 build image (dmlc/xgboost-devops,
# Dockerfile.gpu_build_rockylinux8) and ops/pipeline/{build-cuda-impl,audit-cuda-wheel}.sh.
# Rocky 8 has glibc 2.28, so the wheel installs on any newer x86_64 Linux.

FROM ghcr.io/astral-sh/uv:0.12.2@sha256:069a51314a7bb6031777a9273205fe1b0b19e914ef418207d1338b268df641dd AS uv

# The full -devel image is too big for a GitHub runner, so start from -base
FROM nvidia/cuda:13.2.1-base-rockylinux8@sha256:03d126cd86321703f08045ca48d97934086df35d791a3c12917419158f767ae7 AS build
SHELL ["/bin/bash", "-euxo", "pipefail", "-c"]

# NVIDIA's minimal build packages leave out the large math libraries and profilers
RUN dnf install -y \
        cuda-minimal-build-13-2-13.2.1 \
        cuda-nvml-devel-13-2 \
        cuda-nvtx-13-2 \
        gcc-toolset-14-binutils \
        gcc-toolset-14-gcc \
        gcc-toolset-14-gcc-c++ \
        git && \
    dnf clean all && \
    rm -rf /var/cache/dnf

ENV TOOLSET=/opt/rh/gcc-toolset-14/root/usr/bin
ENV CC=${TOOLSET}/gcc CXX=${TOOLSET}/g++ CUDAHOSTCXX=${TOOLSET}/g++
ENV VIRTUAL_ENV=/opt/build-tools
ENV PATH=${VIRTUAL_ENV}/bin:${TOOLSET}:${PATH}

COPY --from=uv /uv /usr/local/bin/uv
RUN uv venv --no-cache --python 3.12 "${VIRTUAL_ENV}" && \
    uv pip install --no-cache \
        auditwheel==6.8.2 \
        cmake==4.1.0 \
        ninja==1.13.2 \
        patchelf==0.17.2.4 \
        scikit-build-core==1.1.2 \
        wheel==0.48.0 && \
    nvcc --version && "${CXX}" --version

# A commit rather than a branch, so a wheel can be traced to its source and Docker
# can't reuse a cached build of an older commit
ARG XGBOOST_REPO=seanv507/xgboost
ARG XGBOOST_REF
RUN [[ "${XGBOOST_REF:-}" =~ ^[0-9a-f]{40}$ ]] || \
        { echo "XGBOOST_REF must be a full commit SHA" >&2; exit 1; }; \
    git init -q /src && cd /src && \
    git remote add origin "https://github.com/${XGBOOST_REPO}.git" && \
    git fetch -q --depth 1 origin "${XGBOOST_REF}" && \
    git checkout -q FETCH_HEAD && \
    git submodule update --init --recursive --depth 1

# The default architectures cover every current GPU: sm_75, 80, 90, 100 and 120, plus
# PTX for newer ones. NCCL (multi-GPU) is off.
ARG BUILD_JOBS=4
WORKDIR /src
RUN cmake -B build -S . -GNinja \
        -DCMAKE_BUILD_TYPE=Release \
        -DUSE_CUDA=ON \
        -DUSE_OPENMP=ON \
        -DHIDE_CXX_SYMBOLS=ON && \
    ninja -C build -j "${BUILD_JOBS}"

# Add the commit to the version (3.5.0-dev -> 3.5.0-dev+g<sha>, normalised to
# 3.5.0.dev0+g<sha> in the wheel's metadata), so no two commits share a version. Keep
# the "-dev": the version parser in xgboost/_c_api.py needs it. The wheel bundles the
# libxgboost.so built above; nothing is recompiled here.
RUN version=$(<python-package/xgboost/VERSION) && \
    [[ "${version}" == *-dev ]] && \
    stamped="${version}+g${XGBOOST_REF:0:9}" && \
    printf '%s\n' "${stamped}" > python-package/xgboost/VERSION && \
    sed -i "s/^version = \"${version}\"\$/version = \"${stamped}\"/" python-package/pyproject.toml && \
    grep -Fx "version = \"${stamped}\"" python-package/pyproject.toml && \
    test -f lib/libxgboost.so && \
    uv build --no-cache --wheel --no-build-isolation \
        --python "${VIRTUAL_ENV}/bin/python" --out-dir /tmp/raw python-package

# Bundle libgomp and tag the wheel as manylinux_2_28. auditwheel fails if the wheel
# needs anything newer than glibc 2.28. "py3-none" because the library doesn't use the
# Python C API, so one wheel works for every Python version.
RUN auditwheel repair --only-plat --plat manylinux_2_28_x86_64 \
        --wheel-dir /wheelhouse /tmp/raw/*.whl && \
    python -m wheel tags --python-tag py3 --abi-tag none \
        --platform-tag manylinux_2_28_x86_64 --remove /wheelhouse/*.whl && \
    wheels=(/wheelhouse/*.whl) && \
    [[ ${#wheels[@]} -eq 1 && "${wheels[0]}" == *+g${XGBOOST_REF:0:9}-py3-none-manylinux_2_28_x86_64.whl ]] && \
    python -m zipfile -l "${wheels[0]}" | grep libgomp && \
    ls -l /wheelhouse

FROM scratch
COPY --from=build /wheelhouse/ /
