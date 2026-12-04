"""Reference images for card recognition.

Templates live in royalevoice/assets/cards/templates/ with an index.json
mapping file -> card name. Two ways to add or refresh them:

1. From the simulator's own card art (all 47 catalogue cards):
       python -m royalevoice vision templates --from-renderer
2. From a real screenshot, e.g. after restyling a card:
       python -m royalevoice vision templates --from-screenshot shot.png --slot 2 --card "Hog Rider"
   (slot 0-3 = hand left to right, "next" = the next-card preview)

Recognition only ever compares screenshot pixels with these images.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

ASSET_DIR = Path(__file__).resolve().parents[1] / "assets" / "cards" / "templates"
TEMPLATE_SIZE = (84, 108)  # w, h


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


class TemplateLibrary:
    def __init__(self, folder: Path = ASSET_DIR) -> None:
        self.folder = Path(folder)
        self.images: dict[str, np.ndarray] = {}  # card name -> BGR template
        index = self.folder / "index.json"
        if not index.exists():
            return
        for file, card in json.loads(index.read_text())["templates"].items():
            img = cv2.imread(str(self.folder / file), cv2.IMREAD_COLOR)
            if img is not None:
                self.images[card] = img

    def __len__(self) -> int:
        return len(self.images)

    def add(self, card: str, image_bgr: np.ndarray, save: bool = True) -> Path:
        self.images[card] = cv2.resize(image_bgr, TEMPLATE_SIZE, interpolation=cv2.INTER_AREA)
        path = self.folder / f"{slug(card)}.png"
        if save:
            self.folder.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(path), self.images[card])
            self._write_index()
        return path

    def _write_index(self) -> None:
        data = {"note": "card name per template file; see card_templates.py to add more",
                "templates": {f"{slug(c)}.png": c for c in sorted(self.images)}}
        (self.folder / "index.json").write_text(json.dumps(data, indent=2))


def generate_from_renderer(folder: Path = ASSET_DIR, cards: Optional[list[str]] = None) -> int:
    """Render every catalogue card with the simulator's ORIGINAL placeholder art."""
    import os

    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame

    from ..config import load_catalog
    from ..simulator.cards import CardSpec, draw_card_face

    pygame.font.init()
    cat = load_catalog()
    lib = TemplateLibrary(folder)
    names = cards or list(cat.cards)
    for n in names:
        info = cat.cards[n]
        surf = draw_card_face(CardSpec(n, info.elixir, info.kind), TEMPLATE_SIZE[0] * 2, TEMPLATE_SIZE[1] * 2)
        rgb = np.transpose(pygame.surfarray.array3d(surf), (1, 0, 2))
        lib.add(n, cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), save=False)
    folder.mkdir(parents=True, exist_ok=True)
    for c, img in lib.images.items():
        cv2.imwrite(str(folder / f"{slug(c)}.png"), img)
    lib._write_index()
    return len(names)
