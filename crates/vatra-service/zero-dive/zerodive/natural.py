"""A natural voice: Kokoro, a small speech model, on the processor of this computer. No key, no cost, and no text leaves it.

Words become sounds with the word list that comes with the model. What is not in it, such as numbers and names, is worked out here.
"""
from __future__ import annotations

import hashlib
import os
import re
import tarfile
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .models import ROOT

RATE = 24000
BUILT_IN = "system"                      # the voice of Windows or macOS
VOICES = {"af_heart": ("Heart", "American woman"), "af_bella": ("Bella", "American woman, livelier"), "af_nicole": ("Nicole", "American woman, soft"),
          "bf_emma": ("Emma", "British woman"), "am_michael": ("Michael", "American man"), "am_fenrir": ("Fenrir", "American man, deeper"),
          "am_puck": ("Puck", "American man, livelier"), "bm_george": ("George", "British man")}
DEFAULT = "af_heart"
PLACE = {"af_bella": 2, "af_heart": 3, "af_nicole": 6, "am_fenrir": 14, "am_michael": 16, "am_puck": 18, "bf_emma": 21, "bm_george": 26}   # in voices.bin

# --- numbers and signs as words -------------------------------------------------------------
_ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
_TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split()
_ORDER = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth", "nine": "ninth", "twelve": "twelfth"}
_MONEY = {"$": ("dollar", "cent"), "\u20ac": ("euro", "cent"), "\u00a3": ("pound", "penny"), "\u20b9": ("rupee", "paisa")}
_SIGNS = {"%": " percent ", "&": " and ", "+": " plus ", "=": " equals ", "\u00d7": " times ", "\u00f7": " divided by ", "@": " at ", "\u00b0": " degrees ",
          "\u221a": " square root of ", "\u2192": ", ", "_": " ", "*": " ", "#": " number ", "\u2019": "'", "\u2018": "'", "\u2013": ", ", "\u2014": ", ", "\u2026": ".",
          "\u201c": " ", "\u201d": " ", '"': " ", "\\": " ", "|": ", ", "<": " less than ", ">": " greater than ", "~": " about ", "(": ", ", ")": ", ", "[": " ", "]": " "}


def number(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return _ONES[n // 100] + " hundred" + (" " + number(n % 100) if n % 100 else "")
    for size, name in ((10 ** 12, "trillion"), (10 ** 9, "billion"), (10 ** 6, "million"), (1000, "thousand")):
        if n >= size:
            return number(n // size) + " " + name + (" " + number(n % size) if n % size else "")
    return ""


def _digits(text: str) -> str:
    return " ".join(_ONES[int(x)] for x in text)


def _amount(text: str) -> str:
    """'1,234.50' in words. Long numbers and those that begin with 0, such as phone numbers, digit by digit."""
    whole, _, part = text.replace(",", "").partition(".")
    said = _digits(whole) if len(whole) > 9 and "," not in text or len(whole) > 1 and whole[0] == "0" or len(whole) > 15 else number(int(whole or 0))
    return said + (" point " + _digits(part) if part else "")


def _money(m: re.Match) -> str:
    big, small = _MONEY[m[1]]
    whole, _, part = m[2].replace(",", "").partition(".")
    if len(part) not in (0, 2) or m[3]:
        return f" {_amount(m[2])} {m[3] or ''} {big}s "
    said = f"{number(int(whole))} {big}{'' if int(whole) == 1 else 's'}" if int(whole) or not int(part or 0) else ""
    if int(part or 0):
        cents = small if int(part) == 1 else {"penny": "pence", "paisa": "paise"}.get(small, small + "s")
        said += (" and " if said else "") + f"{number(int(part))} {cents}"
    return f" {said} "


def _clock(m: re.Match) -> str:
    hour, minute = int(m[1]), int(m[2])
    return f" {number(hour)} " + ("o'clock " if not minute and not m[3] else "" if not minute else ("oh " if minute < 10 else "") + number(minute) + " ")


def _ordinal(m: re.Match) -> str:
    first, _, last = number(int(m[1])).rpartition(" ")
    last = _ORDER.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return f" {first} {last} "


def _year(m: re.Match) -> str:
    n = int(m[0])
    if 2000 <= n < 2010:
        return number(n)
    return f"{number(n // 100)} " + ("hundred" if n % 100 == 0 else ("oh " if n % 100 < 10 else "") + number(n % 100))


def in_words(text: str) -> str:
    """The text with every number and sign written the way it is spoken."""
    amount = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
    text = re.sub(r"https?://(?:www\.)?|(?<=\w)/(?=\s|$)", "", text)
    text = re.sub(rf"([$\u20ac\u00a3\u20b9])\s?({amount})(?:\s(million|billion|trillion|thousand))?", _money, text)
    text = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b(?!:)(\s?[ap]\.?m\b)?", lambda m: _clock(m) + (m[3] or ""), text, flags=re.I)
    text = re.sub(r"\b(\d{1,9})(?:st|nd|rd|th)\b", _ordinal, text)
    text = re.sub(r"(?<=\d)\s?[x*]\s?(?=\d)", " times ", text)
    text = re.sub(r"(?<=\d)\s?/\s?(?=\d)", " over ", text)
    text = re.sub(r"(?<=\d)\s?[-\u2013]\s?(?=\d)", lambda m: " minus " if " " in m[0] else " to ", text)
    text = re.sub(r"(?<![\w)])[-\u2212](?=\d)|\s\u2212\s", " minus ", text)
    text = re.sub(r"(?<![\d.,$])(?:19\d\d|20\d\d)(?![\d%]|[.,]\d)", _year, text)
    text = re.sub(amount, lambda m: f" {_amount(m[0])} ", text)
    text = re.sub(r"(?<=\w)\.(?=\w)", " dot ", re.sub(r"\b([a-z])\.([a-z])\.", r"\1\2", text, flags=re.I))      # github.com, but a.m. and e.g.
    text = "".join(_SIGNS.get(x, x) for x in text).replace("/", " slash ")
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"\s+([,.!?;:])", r"\1", re.sub(r"([,;:])(?:\s*[,;:])+", r"\1", text)).strip(" ,;:")


# --- words as sounds ------------------------------------------------------------------------
_LETTERS = [(re.compile(spelling), sound) for spelling, sound in (
    ("tion", "\u0283\u0259n"), ("sch", "sk"), ("tch", "\u02a7"), ("igh", "I"), ("ch", "\u02a7"), ("sh", "\u0283"), ("th", "\u03b8"), ("ph", "f"), ("ck", "k"), ("qu", "kw"),
    ("wh", "w"), ("gh", "\u0261"), ("ng$", "\u014b"), ("^kn", "n"), ("^wr", "\u0279"), ("e[ea]", "i"), ("oo", "u"), ("ou", "W"), ("o[wa]", "O"), ("a[iy]", "A"), ("o[iy]", "Y"),
    ("a[uw]", "\u0254"), ("e[iy]", "A"), ("ie", "i"), ("aa", "\u0251"), ("ar(?![aeiouyr])", "\u0251\u0279"), ("or", "\u0254\u0279"), ("(?:er|ir|ur)$", "\u0259\u0279"), ("(?:er|ir|ur)(?![aeiou])", "\u025c\u0279"),
    ("c(?=[eiy])", "s"), ("^y|y(?=[aeou])", "j"), ("^x", "z"), (r"([bcdfgklmnpqrstvz])(?=\1)", ""),
    ("a(?=[^aeiouwxy]e$)", "A"), ("i(?=[^aeiouwxy]e$)", "I"), ("o(?=[^aeiouwxy]e$)", "O"), ("u(?=[^aeiouwxy]e$)", "u"), ("(?<=..)e$", ""),
    ("a$", "\u0259"), ("i$", "i"), ("o$", "O"), ("u$", "u"), ("y", "i"), ("a", "\u00e6"), ("e", "\u025b"), ("i", "\u026a"), ("o", "\u0251"), ("u", "\u028c"),
    ("j", "\u02a4"), ("g", "\u0261"), ("r", "\u0279"), ("x", "ks"), ("[cq]", "k"), ("[bdfhklmnpstvwz]", ""))]
_VOWELS = "AIOWYaeiou\u0251\u0250\u0252\u00e6\u0254\u0259\u025a\u025b\u025c\u026a\u028a\u028c\u1d7b\u1d4a"


def guess(word: str) -> str:
    """The sounds of a word nobody listed, letter by letter: "venkatesh"."""
    at, sounds = 0, ""
    while at < len(word):
        for spelling, sound in _LETTERS:
            m = spelling.match(word, at)
            if m:
                sounds += sound or (word[at] if spelling.pattern.startswith("[bd") else "")
                at = m.end()
                break
        else:
            at += 1
    first = re.search(f"[{_VOWELS}]", sounds)
    return sounds[:first.start()] + "\u02c8" + sounds[first.start():] if first else sounds


class Words:
    """What each word sounds like."""

    def __init__(self, listed: dict[str, str]):
        self.listed = listed

    def one(self, word: str) -> str:
        low = word.lower()
        if len(word) > 1 and low in ("us", "it") and word.isupper():
            return self.spelled(low)
        if low in self.listed:
            return self.listed[low]
        if low.endswith("'s") or low.endswith("s'"):
            base = self.one(word[:-2])
            return base + ("\u1d7bz" if base[-1:] in "sz\u0283\u0292\u02a7\u02a4" else "s" if base[-1:] in "ptkf\u03b8" else "z")
        if "'" in low:
            return self.one(word.replace("'", ""))
        parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", word)
        if len(parts) > 1:               # ZeroDive, DeepSeek, PowerPoint
            return " ".join(self.one(x) for x in parts)
        if word.isupper() and len(word) <= 5 or not re.search("[aeiouy]", low):
            return self.spelled(low)     # VLC
        for cut in sorted(range(3, len(low) - 2), key=lambda n: abs(n - len(low) / 2)):       # screenreader
            if low[:cut] in self.listed and low[cut:] in self.listed:
                return self.listed[low[:cut]] + self.listed[low[cut:]].replace("\u02c8", "\u02cc")
        return guess(low)

    def spelled(self, letters: str) -> str:
        return " ".join(self.listed.get(x, guess(x)) for x in letters)

    def sounds(self, text: str) -> str:
        plain = "".join(x for x in unicodedata.normalize("NFKD", in_words(text)) if not unicodedata.combining(x))
        said = []
        for word, sign in re.findall(r"([A-Za-z]+(?:'[A-Za-z]+)*'?)|([.,!?;:])", plain):
            if sign:
                if said:
                    said[-1] += sign
            else:
                small = word.lower() if word != "A" or not said or said[-1][-1:] in ".!?" else ""       # "A file", not "grade A"
                said.append({"a": "\u0250", "the": "\u00f0\u0259", "to": "t\u0259"}.get(small) or self.one(word))
        for n, now in enumerate(said[:-1]):          # the apple, to open
            if now in ("\u00f0\u0259", "t\u0259") and said[n + 1].lstrip("\u02c8\u02cc")[:1] in tuple(_VOWELS):
                said[n] = "\u00f0i" if now[0] == "\u00f0" else "tu"
        return " ".join(x for x in said if x)


def readable(text: str) -> bool:
    """Only Latin letters: the voices speak English."""
    return not any(x.isalpha() and not unicodedata.name(x, "LATIN").startswith(("LATIN", "FEMININE", "MASCULINE", "MICRO")) for x in text)


def sentences(text: str) -> list[str]:
    """Pieces that are spoken one after another, so that the first is ready soon."""
    found: list[str] = []
    for piece in re.split(r"(?<=[.!?\u2026])\s+", text.strip()):
        while len(piece) > 220:
            cut = max(piece.rfind(", ", 60, 220) + 1, 0) or max(piece.rfind(" ", 60, 220), 0) or 220
            found.append(piece[:cut].strip())
            piece = piece[cut:].strip()
        if found and len(found[-1]) < 12:            # "Done." alone sounds clipped
            found[-1] += " " + piece
        elif piece:
            found.append(piece)
    return found


class Kokoro:
    """Its files (155 MB, a download of 132 MB) are fetched once, when it is first needed."""

    URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-int8-multi-lang-v1_0.tar.bz2"
    DIGEST = "72c347230107ef8a31098ec4d468a605244beef5f1ed00db97efa13518800653"
    FILES = ("model.int8.onnx", "voices.bin", "tokens.txt", "lexicon-us-en.txt", "lexicon-gb-en.txt")
    FOLDER = ROOT / "voice_model"
    TOO_SLOW = "this computer is too slow for it"

    def __init__(self):
        self.ready, self.problem, self.speed = False, "", 1.1
        self._one = threading.Lock()
        self._net = None
        self._words: dict[str, Words] = {}
        self._made: dict[tuple, np.ndarray] = {}     # the last sentences, such as "Allow it?"
        self._maker = ThreadPoolExecutor(1, "voice")

    def here(self) -> bool:
        return all((self.FOLDER / name).exists() for name in self.FILES)

    def _download(self, progress) -> None:
        import httpx
        self.FOLDER.mkdir(exist_ok=True)
        packed, seen, got, told = self.FOLDER / "download.part", hashlib.sha256(), 0, -1
        try:
            with httpx.stream("GET", self.URL, follow_redirects=True, timeout=30) as r, packed.open("wb") as f:
                r.raise_for_status()
                size = int(r.headers.get("content-length") or 0)
                for piece in r.iter_bytes():
                    seen.update(piece)
                    f.write(piece)
                    got += len(piece)
                    if size and got * 20 // size != told:
                        told = got * 20 // size
                        progress(f"Getting the voice, only once: {told * 5}% of {size // 1000000} MB")
            if seen.hexdigest() != self.DIGEST:
                raise ValueError("the downloaded voice is damaged")
            progress("Unpacking the voice\u2026")
            self._unpack(packed)
        finally:
            packed.unlink(missing_ok=True)

    def _unpack(self, packed: Path) -> None:
        with tarfile.open(packed, "r|bz2") as tar:       # only these files, wherever the archive says they belong
            for item in tar:
                name = Path(item.name).name
                if name in self.FILES and item.isfile():
                    part = self.FOLDER / (name + ".part")
                    with part.open("wb") as f:
                        source = tar.extractfile(item)
                        while piece := source.read(1 << 20):
                            f.write(piece)
                    part.replace(self.FOLDER / name)     # only a complete file gets its real name
        if not self.here():
            raise ValueError("the downloaded voice is not complete")

    def _load(self) -> None:
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads, options.log_severity_level = max(1, min(4, (os.cpu_count() or 2) // 2)), 4
        net = ort.InferenceSession(str(self.FOLDER / "model.int8.onnx"), sess_options=options, providers=["CPUExecutionProvider"])
        self._tokens = {}
        for line in (self.FOLDER / "tokens.txt").read_text("utf-8").splitlines():
            sign, _, n = line.rpartition(" ")
            self._tokens[sign or " "] = int(n)
        self._styles = np.fromfile(self.FOLDER / "voices.bin", "float32").reshape(-1, 510, 1, 256)
        self._net = net

    def prepare(self, progress=lambda words: None) -> str:
        """What is wrong with it, or nothing. Fetches, loads and tries it."""
        with self._one:
            if self.ready:
                return ""
            try:
                if not self.here():
                    self._download(progress)
                if not self._net:
                    self._load()
                for _ in range(2):               # the first time is slower
                    began = time.perf_counter()
                    sound = self._make("It is the button at the top of the window.", DEFAULT)
                    took = time.perf_counter() - began
                self.ready = took < len(sound) / RATE
                self.problem = "" if self.ready else self.TOO_SLOW
            except Exception as e:  # noqa: BLE001 - no internet for the download, a full disk, or a broken file
                self.problem = f"{type(e).__name__}: {str(e)[:160]}"
            return self.problem

    def _make(self, text: str, voice: str) -> np.ndarray:
        words = self._words.get(voice[0])
        if not words:
            listed: dict[str, str] = {}
            for line in (self.FOLDER / f"lexicon-{'gb' if voice[0] == 'b' else 'us'}-en.txt").read_text("utf-8").splitlines():
                word, _, sounds = line.partition(" ")
                listed.setdefault(word, sounds.replace(" ", ""))
            words = self._words[voice[0]] = Words(listed)
        signs = [self._tokens[x] for x in words.sounds(text) if x in self._tokens]
        made = []
        for at in range(0, len(signs), 480):         # it takes at most 510 at once
            part = signs[at:at + 480]
            made.append(self._net.run(None, {"tokens": np.array([[0, *part, 0]], "int64"), "style": self._styles[PLACE[voice], len(part)],
                                             "speed": np.array([self.speed], "float32")})[0].reshape(-1))
        if not made:
            return np.zeros(0, "float32")
        sound = np.concatenate(made)
        return sound * min(1.8, 0.9 / max(float(np.abs(sound).max(initial=0)), 0.01))      # the voices are quiet by themselves

    def _sound(self, text: str, voice: str, stopped) -> np.ndarray:
        if stopped():
            return np.zeros(0, "float32")
        if (text, voice) not in self._made:
            while len(self._made) >= 24:
                self._made.pop(next(iter(self._made)))
            self._made[text, voice] = self._make(text, voice)
        return self._made[text, voice]

    def speak(self, text: str, voice: str, stopped, started, play) -> str:
        """Say it, making the next sentence while one is heard. Returns what it could not say."""
        parts = sentences(text)
        coming = self._maker.submit(self._sound, parts[0], voice, stopped) if parts else None
        for n in range(len(parts)):
            try:
                sound = coming.result()
                coming = self._maker.submit(self._sound, parts[n + 1], voice, stopped) if n + 1 < len(parts) else None
                if stopped():
                    return ""
                if not n:
                    started()
                if len(sound):
                    play(sound, stopped)
            except Exception as e:  # noqa: BLE001 - the built-in voice says the rest
                self.problem = f"{type(e).__name__}: {str(e)[:160]}"
                print("the natural voice failed:", self.problem)
                return " ".join(parts[n:])
        return ""
