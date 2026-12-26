"""Starts the ZeroDive bar for Vatra.

The first line on stdin is JSON with the AI to use. The key comes this way, not in the environment, because every
program the bar opens would inherit it there. The bar closes when stdin ends, so also when Vatra itself is gone.
"""
from __future__ import annotations

import dataclasses
import json
import os
import sys
import threading

ALREADY_OPEN = 3


def main() -> int:
    given = json.loads(sys.stdin.buffer.readline())

    import vatra_fixes
    vatra_fixes.apply()
    from zerodive import app, models

    models.load_env()
    models.CONFIG.update(given["config"])
    if given.get("extra"):
        models.PROVIDERS["custom"] = dataclasses.replace(models.PROVIDERS["custom"], extra=given["extra"])

    first = app.desktop.already_open

    def already_open() -> bool:
        if first():
            os._exit(ALREADY_OPEN)
        return False

    app.desktop.already_open = already_open

    class Bar(app.App):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            threading.Thread(target=self._until_vatra_stops, daemon=True).start()
            sys.stdout.write("ready\n")
            sys.stdout.flush()

        def _until_vatra_stops(self) -> None:
            while sys.stdin.buffer.read(1024):
                pass
            self.ui.put(self.quit)

    app.App = Bar
    return app.start(given["model"])


if __name__ == "__main__":
    raise SystemExit(main())
