"""Phase 3 command-line entry points (registered into royalevoice.cli).

    python -m royalevoice run                      # Mode A: recommendations only (typed commands)
    python -m royalevoice run --voice              # Mode A with the microphone
    python -m royalevoice run --execute --voice    # Mode B: play cards in the TRAINING SIMULATOR
    python -m royalevoice run --execute --once "Fireball left bridge"
    python -m royalevoice window-check             # find the simulator window; sends no input
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path


def _echo(rec: dict) -> None:
    ev = rec.get("event")
    if ev == "action":
        conf = f", {rec.get('confirmation')}" if rec.get("confirmation") else ""
        why = f" ({rec.get('failure_reason')})" if rec.get("failure_reason") else ""
        print(f"[{rec['action_id']}] {rec.get('card')} -> {rec.get('position')}: {rec.get('result')}{conf}{why}", flush=True)
    elif ev in ("rejected", "skipped"):
        reasons = "; ".join(rec.get("reasons") or []) or rec.get("failure_reason")
        print(f"[{ev}] {rec.get('card')} -> {rec.get('position')}: {reasons}", flush=True)
    elif ev == "control":
        print(f"[control] {rec.get('control')} {rec.get('scope') or ''} discarded={rec.get('discarded', [])}", flush=True)
    elif ev in ("voice_failure", "config_warning", "error"):
        print(f"[{ev}] {rec.get('failure_reason') or rec.get('message')}", flush=True)


def cmd_window_check(args) -> int:
    from .execution.simulator_adapter import SimulatorAdapter
    from .execution.windows import InputUnavailable, default_backend

    try:
        backend = default_backend()
    except InputUnavailable as e:
        print(json.dumps({"ok": False, "code": "no_input_backend", "message": str(e)}))
        return 2
    out = SimulatorAdapter(backend).check()
    print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


def cmd_run(args) -> int:
    from .app import build_pipeline
    from .config import Settings
    from .execution.config import ExecutionConfig
    from .execution.runtime import Runtime
    from .game.game_state import GameStateStore
    from .phase2_cli import _source
    from .vision.calibration import Calibration
    from .vision.pipeline import VisionPipeline, VisionService
    from .vision.screen_capture import ScreenCapture

    settings = Settings.load()
    cfg = ExecutionConfig.load(Path(args.exec_config) if args.exec_config else None)
    if args.execute:
        cfg.enabled = True
    if cfg.enabled and args.images:
        print("--images replays saved screenshots; it can't be used with execution", file=sys.stderr)
        return 2
    if args.log:
        cfg.log_path = args.log
    pipe = build_pipeline(settings)
    store = GameStateStore()
    service = VisionService(ScreenCapture(_source(args), fps=args.fps), VisionPipeline(Calibration.load()), store)
    try:
        rt = Runtime(pipe, store, service, cfg, echo=_echo)
    except Exception as e:  # e.g. no input backend on this OS
        print(f"cannot start execution mode: {e}", file=sys.stderr)
        return 2
    if rt.mode == "execute":
        print("EXECUTION MODE: validated commands are played in the RoyaleVoice Training Simulator only. "
              "Say or type 'stop' to halt.", file=sys.stderr)
    else:
        print("RECOMMENDATION MODE: nothing is clicked. Add --execute to play cards in the simulator.", file=sys.stderr)
    if not rt.start():
        print("no frames from the screen capture yet; is the simulator open?", file=sys.stderr)
    time.sleep(0.3)  # let the card tracker confirm the hand
    try:
        if args.once:
            out = rt.handle_text(args.once)
            if rt.mode == "recommend" and out:
                from .integration.runner import format_recommendations
                print(format_recommendations(out))
            rt.wait_idle(args.wait)
            return 0
        if args.voice:
            return _run_voice(rt, settings, pipe)
        print("type a command (empty line or Ctrl+C to quit):", file=sys.stderr)
        for line in sys.stdin:
            if not line.strip():
                break
            out = rt.handle_text(line.strip())
            if rt.mode == "recommend" and out:
                from .integration.runner import format_recommendations
                print(format_recommendations(out))
    except KeyboardInterrupt:
        if rt.executor:
            rt.executor.stop("keyboard interrupt")
    finally:
        rt.stop()
    return 0


def _run_voice(rt, settings, pipe) -> int:
    from .cli import _recognizer
    from .voice.engine import VoiceEngine
    from .voice.sources import MicrophoneSource

    rec, _ = _recognizer(settings, pipe)
    if rec is None:
        return 2
    mic = MicrophoneSource(settings.audio.device, settings.audio.sample_rate, settings.audio.frame_ms)
    engine = VoiceEngine(mic, rec, pipe.parser, pipe.validator, settings)
    rt.attach_voice(engine)
    engine.start()
    print(f"listening on {mic.device.name}. Typed commands work too; Ctrl+C quits.", file=sys.stderr)
    import threading

    def typed():
        for line in sys.stdin:
            if line.strip():
                rt.handle_text(line.strip())

    threading.Thread(target=typed, daemon=True).start()
    while True:
        time.sleep(0.2)


def add_capture_options(p) -> None:  # same options as Phase 2's vision commands
    p.add_argument("--images", help="Mode A only: replay screenshots instead of the screen")
    p.add_argument("--loop", action="store_true")
    p.add_argument("--title", default="RoyaleVoice Training Simulator", help="window title to capture")
    p.add_argument("--region", help="capture a fixed region x,y,w,h instead of the window")
    p.add_argument("--monitor", type=int, default=1)
    p.add_argument("--fps", type=float, default=10.0)


def add_phase3_commands(sub) -> None:
    sp = sub.add_parser("run", help="live loop: voice/typed commands -> GameState -> recommend, or with "
                                    "--execute play them in the training simulator")
    add_capture_options(sp)
    sp.add_argument("--execute", action="store_true",
                    help="Mode B: play validated cards in the RoyaleVoice Training Simulator (off by default)")
    sp.add_argument("--voice", action="store_true", help="use the microphone (Phase 1 voice engine)")
    sp.add_argument("--once", help="handle one typed command, wait for it to finish, exit")
    sp.add_argument("--wait", type=float, default=10.0, help="with --once: seconds to wait for execution")
    sp.add_argument("--exec-config", help="execution.json to use (default: the settings folder)")
    sp.add_argument("--log", help="execution log, JSONL (default logs/execution.jsonl)")
    sp.set_defaults(func=cmd_run)
    sp = sub.add_parser("window-check", help="find the simulator window for execution; sends no input")
    sp.set_defaults(func=cmd_window_check)
