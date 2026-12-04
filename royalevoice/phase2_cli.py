"""Phase 2 command-line entry points (registered into royalevoice.cli).

    python -m royalevoice simulator [--width W --height H]
    python -m royalevoice vision debug [--images DIR] [--snapshot out.png]
    python -m royalevoice vision templates --from-renderer | --from-screenshot PNG --slot N --card NAME
    python -m royalevoice vision calibrate [--frames 10]
    python -m royalevoice vision bench [--seconds 20] [--images DIR] [--output perf.json]
    python -m royalevoice assist [--voice] [--once "hog left bridge"]
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path


def _source(args):
    from .vision.geometry import Rect
    from .vision.screen_capture import ImageFolderSource, MSSSource

    if getattr(args, "images", None):
        return ImageFolderSource(args.images, loop=getattr(args, "loop", False))
    region = Rect(*[int(v) for v in args.region.split(",")]) if getattr(args, "region", None) else None
    return MSSSource(title=args.title, region=region, monitor=args.monitor)


def cmd_simulator(args) -> int:
    from .simulator.main import main as sim_main

    return sim_main(args.sim_args)


def cmd_vision(args) -> int:
    if args.vision_cmd == "debug":
        from .vision.debug_view import run_debug

        return run_debug(_source(args), args.snapshot, args.frames, args.fps, args.dump_json)
    if args.vision_cmd == "templates":
        return _templates(args)
    if args.vision_cmd == "calibrate":
        return _calibrate(args)
    if args.vision_cmd == "bench":
        from .vision.performance import run_performance

        out = run_performance(_source(args), seconds=args.seconds, fps=args.fps)
        print(json.dumps(out, indent=2))
        if args.output:
            Path(args.output).write_text(json.dumps(out, indent=2))
        return 0
    return 2


def _templates(args) -> int:
    import cv2

    from .vision.card_templates import TemplateLibrary, generate_from_renderer
    from .vision.elixir_detector import generate_digit_templates
    from .vision.screen_detector import ScreenDetector

    if args.from_renderer:
        n = generate_from_renderer()
        generate_digit_templates()
        print(f"wrote {n} card templates and 11 digit templates")
        return 0
    if not (args.from_screenshot and args.card and args.slot is not None):
        print("error: use --from-renderer, or --from-screenshot PNG --slot N|next --card NAME", file=sys.stderr)
        return 2
    from .config import load_catalog

    if args.card not in load_catalog().cards:
        print(f"error: unknown card {args.card!r} (use the exact name from config/cards.json)", file=sys.stderr)
        return 2
    img = cv2.imread(args.from_screenshot)
    layout = ScreenDetector().detect(img)
    rect = layout.next_slot if args.slot == "next" else (layout.card_slots[int(args.slot)] if len(layout.card_slots) == 4 else None)
    if rect is None:
        print(f"error: card slot not found in screenshot ({layout.issues})", file=sys.stderr)
        return 2
    path = TemplateLibrary().add(args.card, rect.crop(img))
    print(f"saved template {path}")
    return 0


def _calibrate(args) -> int:
    from .vision.calibration import calibrate
    from .vision.screen_detector import ScreenDetector

    src = _source(args)
    det = ScreenDetector()
    layouts = []
    for _ in range(args.frames):
        try:
            layouts.append(det.detect(src.grab().image))
        except StopIteration:
            break
        time.sleep(0.1)
    try:
        cal = calibrate(layouts)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    path = cal.save(Path(args.output) if args.output else None)
    print(f"calibrated from {cal.frames_used} frames -> {path}")
    print(json.dumps({"frame_size": cal.frame_size, "landmarks": cal.landmarks.__dict__}, indent=2))
    return 0


def cmd_assist(args) -> int:
    from .app import build_pipeline
    from .config import Settings
    from .game.game_state import GameStateStore
    from .integration.runner import AssistSession, format_recommendations
    from .vision.calibration import Calibration
    from .vision.pipeline import VisionPipeline, VisionService
    from .vision.screen_capture import ScreenCapture

    settings = Settings.load()
    pipe = build_pipeline(settings)
    store = GameStateStore()
    service = VisionService(ScreenCapture(_source(args), fps=args.fps), VisionPipeline(Calibration.load()), store)
    session = AssistSession(pipe, store, log_path=Path(args.log) if args.log else None)
    service.start()
    print("RECOMMENDATION MODE: nothing is clicked or deployed.", file=sys.stderr)
    try:
        deadline = time.time() + 5
        while store.updates == 0 and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.3)  # let the card tracker confirm the hand
        if args.once:
            out = session.handle_text(args.once)
            print(json.dumps(out, indent=2) if args.json else format_recommendations(out))
            return 0
        if args.voice:
            return _assist_voice(args, settings, pipe, session)
        print("type a command (empty line or Ctrl+C to quit):", file=sys.stderr)
        for line in sys.stdin:
            if not line.strip():
                break
            out = session.handle_text(line.strip())
            print(json.dumps(out, indent=2) if args.json else format_recommendations(out))
    except KeyboardInterrupt:
        pass
    finally:
        service.stop()
    return 0


def _assist_voice(args, settings, pipe, session) -> int:
    from .cli import _recognizer
    from .integration.runner import format_recommendations
    from .voice.engine import VoiceEngine
    from .voice.sources import MicrophoneSource

    rec, _ = _recognizer(settings, pipe)
    if rec is None:
        return 2
    mic = MicrophoneSource(settings.audio.device, settings.audio.sample_rate, settings.audio.frame_ms)
    engine = VoiceEngine(mic, rec, pipe.parser, pipe.validator, settings,
                         on_result=lambda r: print(format_recommendations(session.handle_voice(r)), flush=True))
    engine.start()
    print(f"listening on {mic.device.name} (Ctrl+C to stop)", file=sys.stderr)
    try:
        while True:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
    return 0


def add_phase2_commands(sub) -> None:
    import argparse

    def src_opts(p):
        p.add_argument("--images", help="replay screenshots from this folder/file instead of the screen")
        p.add_argument("--loop", action="store_true")
        p.add_argument("--title", default="RoyaleVoice Training Simulator", help="window title to capture")
        p.add_argument("--region", help="capture a fixed region x,y,w,h instead of the window")
        p.add_argument("--monitor", type=int, default=1)
        p.add_argument("--fps", type=float, default=10.0)

    sp = sub.add_parser("simulator", help="run the training simulator (not Clash Royale)")
    sp.add_argument("sim_args", nargs=argparse.REMAINDER, help="options for the simulator, see --help")
    sp.set_defaults(func=cmd_simulator)

    sp = sub.add_parser("vision", help="computer vision tools (debug, templates, calibrate, bench)")
    vs = sp.add_subparsers(dest="vision_cmd", required=True)
    d = vs.add_parser("debug", help="development-only vision debugger")
    src_opts(d)
    d.add_argument("--snapshot", help="write one annotated image and exit (no window)")
    d.add_argument("--frames", type=int, default=0, help="process this many frames first")
    d.add_argument("--dump-json", help="write the latest GameState JSON here")
    t = vs.add_parser("templates", help="create card/digit reference images")
    t.add_argument("--from-renderer", action="store_true")
    t.add_argument("--from-screenshot")
    t.add_argument("--slot", help="0-3 or 'next'")
    t.add_argument("--card")
    c = vs.add_parser("calibrate", help="measure arena landmarks and save calibration.json")
    src_opts(c)
    c.add_argument("--frames", type=int, default=10)
    c.add_argument("--output")
    b = vs.add_parser("bench", help="measure vision latency, FPS, CPU and memory")
    src_opts(b)
    b.add_argument("--seconds", type=float, default=20)
    b.add_argument("--output")
    sp.set_defaults(func=cmd_vision)

    sp = sub.add_parser("assist", help="voice/typed commands checked against the live GameState (recommendations only)")
    src_opts(sp)
    sp.add_argument("--voice", action="store_true", help="use the microphone (Phase 1 voice engine)")
    sp.add_argument("--once", help="evaluate one typed command and exit")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--log", default="logs/recommendations.jsonl")
    sp.set_defaults(func=cmd_assist)
