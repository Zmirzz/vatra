"""What Vatra changes in ZeroDive, kept apart so that `zerodive/` stays an unchanged copy.

- A better speech model. The one ZeroDive brings hears an accent badly ("open chess.com" became "Openches dot com").
- A website the user names is opened at once, without asking the AI for an address it may invent.
- Windows and tabs are closed only when the user's own words ask for it, whatever the AI writes.
"""
from __future__ import annotations

import hashlib
import json
import re

from zerodive import agent, models, runner, voice
from zerodive.models import ROOT
from zerodive.script import parse

SITE = r"(?:[a-z0-9-]+\.)+(?:com|org|net|io|tv|gg|ro|eu|uk|de|fr|app|dev|ai|co|me|info|edu|gov)"
_SPOKEN_DOT = re.compile(r"(?<=\w)\s+dot\s+(?=(?:com|org|net|io|tv|gg|ro|eu|uk|app|dev|ai|co)\b)", re.I)
_STUCK = re.compile(rf"\b(open|visit)(?={SITE}\b)", re.I)
_BARE = re.compile(rf"^({SITE})[.!]?$", re.I)
_VISIT = re.compile(rf"^(?:please\s+)?(?:open|visit|go\s+to|launch|show\s+me)\s+(?:up\s+)?(?:the\s+)?({SITE})(?:[\s,]+(?:the\s+)?(?:web\s?site|site|page|please))*[.!]?$", re.I)
_CLOSES = re.compile(r"\b(?:clos(?:e|es|ed|ing)|quit|exit|shut|kill|end|leave|dismiss|get rid|remove|undo|reopen|restart)\b", re.I)
_CLOSE_BUTTON = re.compile(r"^close(?: (?:tab|window|button))?$", re.I)
NOT_ASKED = "the user did not ask to close anything, so nothing was closed. Leave every window and tab open; open what is needed next to them"


def tidy(text: str) -> str:
    """"openchess.com" and "chess dot com" as they were meant. The name of a site alone means: open it."""
    text = _STUCK.sub(r"\1 ", _SPOKEN_DOT.sub(".", text.strip()))
    alone = _BARE.match(text)
    return f"Open {alone[1]}" if alone else text


def site_of(task: str) -> str:
    """The site, when opening it is all the user asks."""
    found = _VISIT.match(tidy(task))
    return found[1].lower() if found else ""


def echoes(said: str, hint: str) -> bool:
    """Two names or more that only repeat the hint were not said by anybody. One name alone can be a real answer."""
    plain = lambda s: re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()
    return "," in said.strip(" ,") and plain(said) in plain(hint)


def stuck(said: str) -> bool:
    """The same word or letter over and over is a mistake of the model."""
    return bool(re.search(r"(\b[\w.]+\b)(?:\W+\1\b){3,}|(\w)\2{7,}", said, re.I))


class Whisper(voice.OnPC):
    """Whisper Small, English, on the processor of this PC. Used like the small model it replaces."""

    REPO, REVISION = "Systran/faster-whisper-small.en", "d1d751a5f8271d482d14ca55d9e2deeebbae577f"
    DIGEST = "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a"
    FOLDER = ROOT / "speech_model_small"
    FILES = {name: "" for name in ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")}
    # Names to expect. Never a command: noise can come back as words of the hint, and would then be carried out.
    HINT = "YouTube.com, Google.com, Gmail, Reddit.com, Chess.com, Netflix, Twitch.tv, Spotify, Discord."

    def __init__(self):
        super().__init__()
        self.model = "whisper-small.en"
        self._names: list[str] = []

    def _download(self) -> None:
        from huggingface_hub import snapshot_download
        snapshot_download(self.REPO, revision=self.REVISION, local_dir=self.FOLDER, allow_patterns=list(self.FILES))
        with (self.FOLDER / "model.bin").open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != self.DIGEST:
                f.close()
                (self.FOLDER / "model.bin").unlink()
                raise ValueError("the downloaded speech model is damaged")

    def _load(self) -> None:
        if self._net:
            return
        if not self.here():
            self._download()
        from faster_whisper import WhisperModel
        self._net = WhisperModel(str(self.FOLDER), device="cpu", compute_type="int8", cpu_threads=8, local_files_only=True)

    def __call__(self, sound, names=(), wanted=lambda: True):
        self._names = list(names)[:20]
        return super().__call__(sound, names, wanted)

    def _read(self, sound) -> str:
        hint = self.HINT + (f" {', '.join(self._names)}." if self._names else "")
        said = self._once(sound, hint)
        if stuck(said):                  # with a hint it can fall into a loop; without one it seldom does
            said = self._once(sound, None)
        return "" if stuck(said) or echoes(said, hint) else tidy(said)

    def _once(self, sound, hint: str | None) -> str:
        parts, _ = self._net.transcribe(sound, language="en", beam_size=1, temperature=0, max_new_tokens=96, initial_prompt=hint,
                                        condition_on_previous_text=False, without_timestamps=True)
        # Silence and noise come back as made-up words with little certainty.
        return " ".join(p.text.strip() for p in parts if p.no_speech_prob < 0.5 and p.avg_logprob > -1.0)


def _asked_to_close(run) -> bool:
    return bool(_CLOSES.search(run.task or ""))


def apply() -> None:
    voice.OnPC = Whisper
    title = models.speech_title
    models.speech_title = lambda spec: "Whisper Small" if spec == models.PC_EARS else title(spec)

    quick = agent.Agent._quick

    def _quick(self, task, marked=()):
        site = site_of(task)
        if not site:
            return quick(self, task, marked)
        self._at, self._leaves = self._window_at_work(), False
        result = self._do(parse(f"open {json.dumps('https://' + site)}"))
        if result.status != "ok":
            return False
        self.out.status, self.out.answer = "done", f"Opened {site}."
        return True

    agent.Agent._quick = _quick

    act, click, place = runner.Runner.run, runner.Runner._click, runner.Runner._place

    def run(self, action):
        if action.verb == "close" and not _asked_to_close(self):
            return runner.Result("fail", NOT_ASKED)
        return act(self, action)

    def _click(self, *args, **kwargs):
        self._clicking = True
        try:
            return click(self, *args, **kwargs)
        finally:
            self._clicking = False

    def _place(self, *args, **kwargs):
        found = place(self, *args, **kwargs)
        _, y, control, scene = found
        # The X of a tab or of the window itself is at the very top. One on a banner inside the page may be clicked.
        if getattr(self, "_clicking", False) and control and scene and scene.window and _CLOSE_BUTTON.match(control.name.strip()) \
                and y < scene.window.rect[1] + 90 and not _asked_to_close(self):
            raise runner.Miss(NOT_ASKED)
        return found

    runner.Runner.run, runner.Runner._click, runner.Runner._place = run, _click, _place


if __name__ == "__main__":               # the setup in Vatra fetches the speech model with this
    problem = Whisper().check()
    print(problem or "speech model ready")
    raise SystemExit(1 if problem else 0)
