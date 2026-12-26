"""python -m zerodive  (voice and chat window)  |  python -m zerodive "task"  |  python -m zerodive doctor  |  python -m zerodive calibrate"""
from __future__ import annotations

import argparse
import os
import statistics
import sys
import threading
import time

from . import models
from .agent import Agent
from .eyes import ACTIONABLE, Eyes
from .hands import Hands
from .overlay import Overlay
from .models import CONFIG, PROVIDERS, Model, ModelError, load_env
from .system import MAC, PC, SYSTEM, desktop


def doctor(spec: str) -> int:
    ok = True

    def line(good: bool | None, text: str) -> None:
        print(("  ok    " if good else "  note  " if good is None else "  FAIL  ") + text)

    missing = desktop.missing_permissions()
    if MAC:
        line(not missing, "allowed in System Settings" if not missing else f"not allowed yet in System Settings > Privacy & Security: {', '.join(missing)}")
        ok &= not missing
    eyes = Eyes()
    try:
        scene = eyes.scene(3)
        line(scene.readable, f"reading controls: {sum(c.role in ACTIONABLE for c in scene.controls)} usable in the window in front")
        ok &= scene.readable
        frame = eyes.screen.frame()
        line(frame.any(), f"seeing the screen: {frame.shape[1]}x{frame.shape[0]}")
        ok &= bool(frame.any())
    finally:
        eyes.close()
    games = desktop.running_games()
    line(not games, "no anti-cheat game running" if not games else f"close {', '.join(games)} before using ZeroDive")
    line(not desktop.self_elevated(), "running as a normal user")
    keys = [n for n, p in PROVIDERS.items() if p.key and CONFIG.get(p.key)]
    spare = [p.key for p in PROVIDERS.values() if p.key and os.environ.get(p.key) and not CONFIG.get(p.key)]
    if spare:
        line(None, f"{', '.join(spare)} set in {SYSTEM}, not used. To allow it, put ZERODIVE_USE_SYSTEM_KEYS=1 in .env")
    line(bool(keys) or None, "keys found for: " + ", ".join(keys) if keys else "no API key yet: copy .env.example to .env and add one")
    if keys or spec:
        try:
            model = Model(spec)
            model.warm()
            first = []
            for _ in range(3):
                reply = "".join(model.stream("Reply with exactly: ok", "ok?", max_tokens=300))
                first.append(model.timing.first)
            line(bool(reply.strip()), f"{model.provider}:{model.name} answers; first word after {statistics.median(first):.0f} ms")
            line(model.calibrated or None, "screenshot positions calibrated" if model.calibrated else "run: python -m zerodive calibrate")
        except ModelError as e:
            line(False, str(e))
            ok = False
    return 0 if ok else 1


def calibrate(spec: str) -> int:
    model = Model(spec)
    good, words = models.calibrate(model)
    print(f"{model.spec}: {words}")
    if not good:
        print("ZeroDive still works from the list of controls. Prefer another model for apps that hide their controls.")
    return 0 if good else 1


def main() -> int:
    for stream in filter(None, (sys.stdout, sys.stderr)):  # both are missing when started without a console
        stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="zerodive", description=f"Tell your {PC} what to do.")
    p.add_argument("task", nargs="*", help='what to do, or "doctor" / "calibrate"')
    p.add_argument("-m", "--model", default="", help="provider or provider:model, for example deepseek or openrouter:openai/gpt-6-luna")
    p.add_argument("--terminal", action="store_true", help="chat here instead of in the ZeroDive window")
    p.add_argument("--no-voice", action="store_true", help="window without microphone and speech")
    args = p.parse_args()
    load_env()
    task = " ".join(args.task)
    if not task and not args.terminal:
        from .app import start
        return start(args.model, not args.no_voice)
    try:
        if task == "doctor":
            return doctor(args.model)
        if task == "calibrate":
            return calibrate(args.model)
        try:
            model = Model(args.model)
        except ModelError as e:
            if args.model or not task:
                raise
            model = None  # "open notepad" works without one
            print(f"({e})")
    except ModelError as e:
        print(e)
        return 1
    if model:
        threading.Thread(target=model.warm, daemon=True).start()
    eyes, overlay = Eyes(), Overlay()
    overlay.ready()
    agent = Agent(model, eyes, Hands(), overlay=overlay)
    try:
        while True:
            job = task or input("\nWhat should I do? (empty to quit) ").strip()
            if not job:
                return 0
            print("Esc stops me.")
            o = agent.run(job)
            print(f"\n{o.status.upper()}: {o.answer}\n{o.seconds:.1f} s, {o.calls} model calls, {o.actions} actions")
            while task and agent.runner.follow_marks():
                time.sleep(0.2)
            if task:
                return 0 if o.status == "done" else 1
    except (KeyboardInterrupt, EOFError):
        return 1
    finally:
        eyes.close()
        overlay.close()


if __name__ == "__main__":
    raise SystemExit(main())
