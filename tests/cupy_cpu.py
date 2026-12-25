"""A stand-in for the parts of cupy the GPU routers use, so their real code runs on a machine without a GPU.

Arrays are numpy arrays; the CUDA kernels are compiled as C++ with g++ and run one thread after the other. Only for tests.
usage: python cupy_cpu.py router_script.py [script arguments]"""
import ctypes
import re
import runpy
import subprocess
import sys
import tempfile
import types
from pathlib import Path

import numpy as np
from scipy import ndimage

HEAD = """#include <cmath>
#define __global__
#define __device__
#define __forceinline__ inline
struct Dim { int x; };
static Dim blockIdx, blockDim, threadIdx;
"""


class Array(np.ndarray):
    def get(self):
        return np.array(self)


def wrap(r):
    if isinstance(r, tuple):
        return tuple(wrap(x) for x in r)
    return r.view(Array) if isinstance(r, np.ndarray) else r


def on_numpy(f):
    return lambda *a, **k: wrap(f(*a, **k))


class RawModule:
    def __init__(self, code, options=()):
        runs = ""
        for name, params in re.findall(r"__global__ void (\w+)\((.*?)\)\s*\{", code, re.S):
            names = ", ".join(re.search(r"(\w+)\s*$", p).group(1) for p in params.split(","))
            runs += (f'extern "C" void run_{name}(int nblocks, int nthreads, {params}) {{ blockDim.x = nthreads;\n'
                     f"  for (int i = 0; i < nblocks; i++) for (int j = 0; j < nthreads; j++) {{ blockIdx.x = i; threadIdx.x = j; {name}({names}); }} }}\n")
        self.dir = tempfile.TemporaryDirectory()
        src, lib = Path(self.dir.name) / "k.cpp", Path(self.dir.name) / "k.so"
        src.write_text(HEAD + code + runs, encoding="utf-8")
        subprocess.run(["g++", "-O2", "-ffp-contract=off", "-shared", "-fPIC", *options, "-o", str(lib), str(src)], check=True)
        self.lib = ctypes.CDLL(str(lib))

    def get_function(self, name):
        f = getattr(self.lib, "run_" + name)
        f.restype = None

        def arg(a):
            return ctypes.c_void_p(a.ctypes.data) if isinstance(a, np.ndarray) else np.ctypeslib.as_ctypes_type(a.dtype)(a.item())
        return lambda grid, block, args: f(ctypes.c_int(grid[0]), ctypes.c_int(block[0]), *map(arg, args))


class Cupy(types.ModuleType):
    RawModule = RawModule

    def __getattr__(self, name):
        x = getattr(np, name)
        return x if isinstance(x, type) or not callable(x) else on_numpy(x)

    @staticmethod
    def asarray(a, dtype=None):
        return np.array(a, dtype=dtype).view(Array)          # always a copy, as from host to GPU


def install() -> None:
    cp, cx, sp, nd = Cupy("cupy"), types.ModuleType("cupyx"), types.ModuleType("cupyx.scipy"), types.ModuleType("cupyx.scipy.ndimage")
    nd.label, nd.distance_transform_edt = on_numpy(ndimage.label), on_numpy(ndimage.distance_transform_edt)
    cx.scipy, sp.ndimage = sp, nd
    sys.modules.update({"cupy": cp, "cupyx": cx, "cupyx.scipy": sp, "cupyx.scipy.ndimage": nd})


if __name__ == "__main__":
    install()
    sys.argv = sys.argv[1:]
    sys.path.insert(0, str(Path(sys.argv[0]).resolve().parent))
    runpy.run_path(sys.argv[0], run_name="__main__")
