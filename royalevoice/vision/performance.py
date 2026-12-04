"""Measures the vision pipeline: per-stage latency, FPS, CPU and memory."""

from __future__ import annotations

import os
import platform
import time

import numpy as np


def _stats(v) -> dict:
    a = np.asarray(v, dtype=float)
    if a.size == 0:
        return {}
    return {"mean": round(float(a.mean()), 2), "p50": round(float(np.percentile(a, 50)), 2),
            "p95": round(float(np.percentile(a, 95)), 2), "max": round(float(a.max()), 2)}


def run_performance(source, seconds: float = 20.0, fps: float = 0.0) -> dict:
    """Grab + process frames for ``seconds``. fps=0 means as fast as possible
    (shows the pipeline's maximum rate); otherwise paced like the live service."""
    import psutil

    from .pipeline import VisionPipeline

    proc = psutil.Process(os.getpid())
    pipe = VisionPipeline()
    stages: dict[str, list[float]] = {}
    proc.cpu_percent(None)
    rss0 = proc.memory_info().rss
    t_start = time.perf_counter()
    n = 0
    statuses: dict[str, int] = {}
    sizes = set()
    while time.perf_counter() - t_start < seconds:
        t0 = time.perf_counter()
        try:
            frame = source.grab()
        except StopIteration:
            break
        frame.grab_ms = (time.perf_counter() - t0) * 1000 if not frame.grab_ms else frame.grab_ms
        st = pipe.process(frame)
        n += 1
        sizes.add(tuple(frame.size))
        statuses[st.screen_status] = statuses.get(st.screen_status, 0) + 1
        for k, v in st.latency_ms.items():
            stages.setdefault(k, []).append(v)
        if fps:
            left = (t0 + 1.0 / fps) - time.perf_counter()
            if left > 0:
                time.sleep(left)
    elapsed = time.perf_counter() - t_start
    cpu = proc.cpu_percent(None)
    return {
        "machine": f"{platform.system()} {platform.machine()}, {psutil.cpu_count()} logical CPUs, Python {platform.python_version()}",
        "frames": n,
        "seconds": round(elapsed, 2),
        "frames_per_second": round(n / elapsed, 2) if elapsed else 0,
        "target_fps": fps or "unpaced",
        "frame_sizes": sorted(sizes),
        "screen_status_counts": statuses,
        "latency_ms": {k: _stats(v) for k, v in stages.items()},
        "cpu_percent_of_one_core": round(cpu, 1),
        "memory_rss_mb": round(proc.memory_info().rss / 2**20, 1),
        "memory_growth_mb": round((proc.memory_info().rss - rss0) / 2**20, 1),
    }
