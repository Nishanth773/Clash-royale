"""RoyaleVoice TRAINING SIMULATOR.

An original, Clash Royale-inspired practice arena written for this project.
It is NOT Clash Royale, contains no Supercell code or assets, and exists so
the vision pipeline has a screen it is allowed to look at. All art is drawn
procedurally at runtime with Pygame primitives and Pygame's bundled font.
"""

from .config import SimulatorConfig
from .game import SimulatorGame

__all__ = ["SimulatorConfig", "SimulatorGame"]
