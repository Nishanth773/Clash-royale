"""Loads vision_config.json."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

CONFIG_PATH = Path(__file__).resolve().parent / "vision_config.json"


@lru_cache(maxsize=4)
def load_vision_config(path: str = str(CONFIG_PATH)) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["_hsv_np"] = {k: (np.array(v[0], np.uint8), np.array(v[1], np.uint8)) for k, v in cfg["hsv"].items()}
    return cfg


def hsv_mask(hsv, name: str, cfg: dict):
    import cv2

    lo, hi = cfg["_hsv_np"][name]
    return cv2.inRange(hsv, lo, hi)
