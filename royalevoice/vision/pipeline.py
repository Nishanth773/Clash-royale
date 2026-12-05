"""Vision pipeline: frame -> layout -> cards -> elixir -> positions -> GameState.

``VisionPipeline.process`` is synchronous and measured stage by stage.
``VisionService`` runs it on a background thread against a ScreenCapture,
always on the newest frame (old frames are skipped, never queued up).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

from ..game.game_state import CardSlotState, GameState, GameStateStore
from ..game.simulator_connection import ConnectionPolicy, connection_status
from .calibration import Calibration
from .card_detector import CardRecognizer
from .card_tracker import CardTracker
from .coordinate_mapper import CoordinateMapper
from .elixir_detector import ElixirDetector
from .screen_capture import Frame, ScreenCapture
from .screen_detector import ScreenDetector, ScreenStatus

log = logging.getLogger(__name__)


class VisionPipeline:
    def __init__(self, calibration: Optional[Calibration] = None, confirm_frames: int = 2,
                 policy: Optional[ConnectionPolicy] = None) -> None:
        self.detector = ScreenDetector()
        self.cards = CardRecognizer()
        self.elixir = ElixirDetector()
        self.tracker = CardTracker(confirm_frames=confirm_frames)
        self.mapper = CoordinateMapper(calibration)
        self.policy = policy or ConnectionPolicy()
        self.last_layout = None
        self.last_hand = None
        self.last_elixir = None
        self.last_mapping = None

    def process(self, frame: Frame, capture_errors_in_row: int = 0) -> GameState:
        t0 = time.perf_counter()
        img = frame.image
        try:
            layout = self.detector.detect(img)
        except Exception as e:  # one unreadable frame must never stop the app
            log.warning("screen detection failed: %s", e)
            st = GameState(capture_source=frame.source, screen_resolution=frame.size,
                           capture_origin=frame.origin, screen_status="no_game", frame_index=frame.index,
                           frame_timestamp=frame.timestamp, issues=[f"screen could not be read ({e.__class__.__name__})"])
            st.connection = connection_status(frame.source, st.screen_status, capture_errors_in_row,
                                              frame.timestamp, self.policy)
            st.updated_at = time.time()
            return st
        t1 = time.perf_counter()
        st = GameState(capture_source=frame.source, screen_resolution=frame.size, capture_origin=frame.origin,
                       screen_status=layout.status.value, screen_confidence=layout.confidence,
                       frame_index=frame.index, frame_timestamp=frame.timestamp, issues=list(layout.issues))
        hand = None
        if len(layout.card_slots) == 4:
            hand = self.cards.recognize_hand(img, layout.card_slots, layout.next_slot)
            self.tracker.update(hand, frame.timestamp)
        t2 = time.perf_counter()
        el = self.elixir.detect(img, layout.elixir_bar, layout.elixir_number) if layout.hand_region else None
        t3 = time.perf_counter()
        mapping = self.mapper.map(layout, frame.origin)
        t4 = time.perf_counter()

        if hand is not None:
            # raw per-frame recognition for the slot, plus the tracker's confirmed card
            st.hand = []
            for i, m in enumerate(hand.slots):
                tr = self.tracker.slots[i]
                card = m.card if m.card is not None and m.card == tr.card else (tr.card if m.card is None else m.card)
                st.hand.append(CardSlotState(i, m.card, m.confidence, m.dimmed, m.rect.to_dict() if m.rect else None,
                                             [[c, round(s, 3)] for c, s in m.candidates]))
                if m.card is None:
                    st.issues.append(f"slot {i}: card not recognised (best {m.candidates[0][0]} {m.score:.2f})")
            if hand.next_card is not None:
                n = hand.next_card
                st.next_card = CardSlotState(-1, n.card, n.confidence, n.dimmed, n.rect.to_dict() if n.rect else None)
            st.hand_confidence = min(s.confidence for s in st.hand)
            st.rotation = self.tracker.rotation().to_dict()
        if el is not None:
            st.elixir, st.elixir_confidence = el.value, el.confidence
            st.elixir_whole = el.digit_value if el.agree else (int(el.value) if el.value is not None else None)
            st.elixir_detail = el.to_dict()
            st.issues += el.issues
        a = layout.arena
        st.arena = mapping.arena.to_dict() if mapping.arena else None
        st.river = a.river.to_dict() if a.river else None
        st.bridges = [b.to_dict() for b in a.bridges]
        st.towers = {k: v.to_dict() for k, v in a.towers.items()}
        st.positions = {k: p.to_dict() for k, p in mapping.positions.items()}
        st.position_source = mapping.source
        st.mapping_confidence = mapping.confidence
        st.connection = connection_status(frame.source, st.screen_status, capture_errors_in_row,
                                          frame.timestamp, self.policy)
        st.latency_ms = {
            "capture": frame.grab_ms,
            "arena_detect": a.detect_ms,
            "screen_detect": (t1 - t0) * 1000 - a.detect_ms,
            "cards": (t2 - t1) * 1000,
            "elixir": (t3 - t2) * 1000,
            "mapping": (t4 - t3) * 1000,
            "vision_total": (t4 - t0) * 1000,
        }
        st.updated_at = time.time()
        st.latency_ms["frame_to_state"] = (st.updated_at - frame.timestamp) * 1000
        self.last_layout, self.last_hand, self.last_elixir, self.last_mapping = layout, hand, el, mapping
        return st


class VisionService:
    """Background thread: newest captured frame -> pipeline -> GameStateStore."""

    def __init__(self, capture: ScreenCapture, pipeline: VisionPipeline, store: GameStateStore) -> None:
        self.capture = capture
        self.pipeline = pipeline
        self.store = store
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.processed = 0
        self.skipped = 0
        self.errors = 0
        self._last_errors = 0

    def start(self) -> None:
        self.capture.start()
        self._thread = threading.Thread(target=self._loop, name="rv-vision", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self.capture.stop()

    def _loop(self) -> None:
        last = 0
        errors_seen = 0
        while not self._stop.is_set():
            frame = self.capture.wait_for_frame(last, timeout=0.5)
            if frame is None:
                if self.capture.finished:
                    return
                st = self.store.snapshot()
                if st.frame_timestamp and time.time() - st.frame_timestamp > self.pipeline.policy.stale_after_s:
                    self.store.mark("stale" if self.capture.errors == errors_seen else "disconnected",
                                    self.capture.last_error)
                continue
            if frame.index > last + 1 and last:
                self.skipped += frame.index - last - 1
            last = frame.index
            in_row = self.capture.errors - errors_seen
            errors_seen = self.capture.errors
            try:
                self.store.update(self.pipeline.process(frame, in_row))
                self.processed += 1
            except Exception as e:  # keep running; report
                self.errors += 1
                log.exception("vision pipeline error: %s", e)
