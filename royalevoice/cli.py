"""Command line interface.

    python -m royalevoice devices
    python -m royalevoice parse "Drop Valkyrie in the middle, then Fireball the right bridge"
    python -m royalevoice listen [--device NAME|INDEX] [--backend auto|faster-whisper|vosk] [--model base.en]
    python -m royalevoice transcribe clip.wav
    python -m royalevoice bench samples/ [--model tiny.en]
    python -m royalevoice alias list | add PHRASE CARD | edit PHRASE CARD | remove PHRASE
"""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sys
import time
from pathlib import Path
from typing import Optional

from .app import build_pipeline, vosk_phrases
from .config import Settings


def _settings(args) -> Settings:
    s = Settings.load(Path(args.settings) if getattr(args, "settings", None) else None)
    if getattr(args, "backend", None):
        s.recognizer.backend = args.backend
    if getattr(args, "model", None):
        s.recognizer.whisper_model = args.model
        if s.recognizer.backend == "auto":
            s.recognizer.backend = "faster-whisper"
    if getattr(args, "vosk_model", None):
        s.recognizer.vosk_model_path = args.vosk_model
    if getattr(args, "device", None) is not None:
        s.audio.device = args.device
    if getattr(args, "hangover_ms", None):
        s.audio.vad_hangover_ms = args.hangover_ms
    if getattr(args, "word_timestamps", False):
        s.recognizer.word_timestamps = True
    return s


def _print_report(report, verbose: bool = False) -> None:
    if verbose:
        print(json.dumps(report.to_dict(), indent=2))
        return
    spec = {"commands": [vc.command.to_dict() for vc in report.executable]}
    print(json.dumps(spec, indent=2))
    for vc in report.commands:
        if not vc.executable:
            why = "; ".join(r.message for r in vc.reasons)
            print(f"  [{vc.verdict.value}] {vc.command.to_dict()} - {why}", file=sys.stderr)


def cmd_parse(args) -> int:
    pipe = build_pipeline(_settings(args))
    report = pipe.interpret(" ".join(args.text), asr_confidence=args.confidence)
    _print_report(report, args.verbose)
    return 0


def cmd_devices(args) -> int:
    from .voice.devices import MicrophoneError, list_input_devices

    try:
        devs = list_input_devices()
    except MicrophoneError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not devs:
        print("no microphones found")
    for d in devs:
        star = "*" if d.is_default else " "
        print(f"{star} [{d.index:>2}] {d.name}  ({d.hostapi}, {d.channels} ch, {int(d.default_samplerate)} Hz)")
    return 0


def _recognizer(settings: Settings, pipe, sample_audio=None):
    from .voice.recognizer import RecognizerUnavailable, create_recognizer

    try:
        rec, report = create_recognizer(
            settings.recognizer, pipe.catalog.vocabulary(), vosk_phrases(pipe), benchmark_audio=sample_audio
        )
    except RecognizerUnavailable as e:
        print(f"error: {e}", file=sys.stderr)
        return None, None
    print(f"speech recogniser: {rec.name}  {json.dumps(report.get('tried', []))}", file=sys.stderr)
    return rec, report


def cmd_listen(args) -> int:
    from .voice.devices import MicrophoneError
    from .voice.engine import VoiceEngine
    from .voice.sources import FileSource, MicrophoneSource

    settings = _settings(args)
    pipe = build_pipeline(settings)
    rec, _ = _recognizer(settings, pipe)
    if rec is None:
        return 2
    try:
        if args.file:
            source = FileSource(args.file, settings.audio.sample_rate, settings.audio.frame_ms, realtime=True)
        else:
            source = MicrophoneSource(settings.audio.device, settings.audio.sample_rate, settings.audio.frame_ms)
            print(f"microphone: [{source.device.index}] {source.device.name}", file=sys.stderr)
    except MicrophoneError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    def on_result(r) -> None:
        lat = r.latency
        state = "PAUSED" if r.paused else "live"
        print(f"\n[{r.utterance.start_time:7.2f}s-{r.utterance.end_time:6.2f}s] \"{r.transcript.text}\" "
              f"(conf {r.transcript.confidence:.2f}, asr {lat.asr_ms:.0f} ms, speech-end->command "
              f"{lat.speech_end_to_command_ms:.0f} ms) [{state}]")
        for vc in r.dispatch:
            tag = "OK " if vc.executable else vc.verdict.value.upper()
            why = "" if vc.executable else " - " + "; ".join(x.message for x in vc.reasons)
            print(f"   {tag} {json.dumps(vc.command.to_dict())}{why}")
        sys.stdout.flush()

    engine = VoiceEngine(source, rec, pipe.parser, pipe.validator, settings, on_result=on_result,
                         on_error=lambda e: print(f"error: {e}", file=sys.stderr))
    stop = {"flag": False}
    signal.signal(signal.SIGINT, lambda *_: stop.update(flag=True))
    engine.start()
    print("listening... (Ctrl+C to stop)", file=sys.stderr)
    try:
        while not stop["flag"]:
            if args.file and engine.wait_until_idle(timeout=0.2):
                break
            time.sleep(0.05)
    finally:
        engine.stop()
    summary = engine.latency.summary()
    print("\nlatency summary:", json.dumps(summary, indent=2), file=sys.stderr)
    if args.latency_log:
        engine.latency.export(args.latency_log)
    return 0


def cmd_transcribe(args) -> int:
    from .voice.audio import read_wav, resample
    from .voice.preprocess import prepare_utterance

    settings = _settings(args)
    pipe = build_pipeline(settings)
    rec, _ = _recognizer(settings, pipe)
    if rec is None:
        return 2
    for f in args.files:
        data, sr = read_wav(f)
        audio = prepare_utterance(resample(data, sr, 16000), 16000, target_rms=settings.audio.target_rms, denoise=False)
        tr = rec.transcribe(audio)
        report = pipe.interpret(tr.text, tr.confidence)
        print(f"{f}: \"{tr.text}\" conf={tr.confidence:.2f} asr={tr.latency_ms:.0f}ms audio={tr.audio_duration_s:.2f}s")
        _print_report(report, args.verbose)
    return 0


def cmd_bench(args) -> int:
    from .bench import run_benchmark
    from .voice.recognizer import RecognizerUnavailable

    settings = _settings(args)
    if not (Path(args.folder) / "manifest.json").exists():
        print(f"error: {args.folder} has no manifest.json (see scripts/make_tts_samples.py)", file=sys.stderr)
        return 2
    try:
        out = run_benchmark(Path(args.folder), settings, runs=args.runs, realtime=args.realtime)
    except RecognizerUnavailable as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(out["summary"], indent=2))
    if args.output:
        Path(args.output).write_text(json.dumps(out, indent=2))
        print(f"wrote {args.output}", file=sys.stderr)
    return 0 if out["summary"].get("files", 0) else 1


def cmd_alias(args) -> int:
    from .intelligence.aliases import AliasError

    pipe = build_pipeline(_settings(args))
    store = pipe.aliases
    try:
        if args.alias_cmd == "list":
            user = store.user_aliases()
            print(f"your aliases ({store.user_path}):")
            for k, v in user.items():
                print(f"  {k} = {v}")
            if args.all:
                print("built-in:")
                for e in sorted(store.entries(), key=lambda e: (e.card, e.phrase)):
                    if e.source != "user":
                        print(f"  {e.phrase} = {e.card}  ({e.source})")
        elif args.alias_cmd == "add":
            e = store.add(args.phrase, args.card, overwrite=args.force)
            print(f"added: {e.phrase} = {e.card}")
        elif args.alias_cmd == "edit":
            e = store.edit(args.phrase, args.card)
            print(f"updated: {e.phrase} = {e.card}")
        elif args.alias_cmd == "remove":
            store.remove(args.phrase)
            print(f"removed: {args.phrase}")
    except AliasError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="royalevoice", description="RoyaleVoice AI - offline voice command engine (Phase 1)")
    p.add_argument("--settings", help="path to settings.json")
    p.add_argument("-v", "--log-level", default="WARNING")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("parse", help="parse a typed command (no audio)")
    sp.add_argument("text", nargs="+")
    sp.add_argument("--confidence", type=float, default=1.0, help="simulated speech confidence")
    sp.add_argument("--verbose", action="store_true")
    sp.set_defaults(func=cmd_parse)

    sp = sub.add_parser("devices", help="list microphones")
    sp.set_defaults(func=cmd_devices)

    def asr_opts(sp):
        sp.add_argument("--backend", choices=["auto", "faster-whisper", "vosk"])
        sp.add_argument("--model", help="whisper model: tiny.en, base.en, small.en or a local folder")
        sp.add_argument("--vosk-model", help="path to an unpacked Vosk model folder")
        sp.add_argument("--word-timestamps", action="store_true")

    sp = sub.add_parser("listen", help="live voice commands from the microphone")
    asr_opts(sp)
    sp.add_argument("--device", help="microphone name substring or index")
    sp.add_argument("--file", help="replay a WAV file instead of the microphone")
    sp.add_argument("--hangover-ms", type=int, help="silence that ends a phrase (default 350)")
    sp.add_argument("--latency-log", help="write per-utterance latency to .json or .csv")
    sp.set_defaults(func=cmd_listen)

    sp = sub.add_parser("transcribe", help="transcribe + parse WAV files")
    asr_opts(sp)
    sp.add_argument("files", nargs="+")
    sp.add_argument("--verbose", action="store_true")
    sp.set_defaults(func=cmd_transcribe)

    sp = sub.add_parser("bench", help="measure recognition accuracy and latency on a folder of WAVs")
    asr_opts(sp)
    sp.add_argument("folder")
    sp.add_argument("--runs", type=int, default=3)
    sp.add_argument("--realtime", action="store_true", help="also run the full engine in real time")
    sp.add_argument("--output", help="write full results JSON here")
    sp.set_defaults(func=cmd_bench)

    sp = sub.add_parser("alias", help="manage card aliases")
    asub = sp.add_subparsers(dest="alias_cmd", required=True)
    a = asub.add_parser("list")
    a.add_argument("--all", action="store_true", help="also show built-in aliases")
    a = asub.add_parser("add")
    a.add_argument("phrase")
    a.add_argument("card")
    a.add_argument("--force", action="store_true", help="remap a phrase that already means another card")
    a = asub.add_parser("edit")
    a.add_argument("phrase")
    a.add_argument("card")
    a = asub.add_parser("remove")
    a.add_argument("phrase")
    sp.set_defaults(func=cmd_alias)

    from .phase2_cli import add_phase2_commands  # Phase 2: simulator, vision, assist

    add_phase2_commands(sub)
    from .phase3_cli import add_phase3_commands  # Phase 3: run (recommend / --execute), window-check

    add_phase3_commands(sub)
    hp = sub.add_parser("hud", help="Phase 4 desktop app (PySide6)", add_help=False)
    hp.add_argument("hud_args", nargs=argparse.REMAINDER)
    hp.set_defaults(func=lambda a: __import__("royalevoice.hud.app", fromlist=["main"]).main(a.hud_args))
    return p


def main(argv: Optional[list[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["hud"]:  # the desktop app has its own option parser
        from .hud.app import main as hud_main

        return hud_main(argv[1:])
    if argv[:1] == ["simulator"]:  # the simulator has its own option parser
        from .simulator.main import main as simulator_main

        return simulator_main(argv[1:])
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(level=getattr(logging, str(args.log_level).upper(), logging.WARNING))
    return args.func(args)
