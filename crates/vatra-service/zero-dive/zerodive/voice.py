"""Hearing and speaking.

Whether somebody speaks is decided on this PC. The sound of what was said (never the silence in between) goes to the
service chosen in the window, and to no other. When none was chosen there, .env decides: ZERODIVE_STT, a live service or one that gets
finished sentences; ZERODIVE_STT_BACKUP for sentences that a live one did not answer; ZERODIVE_STT_FINAL to write
down every finished sentence once more.
Without a key for any of them, a small model writes it down on this PC, and no sound leaves it. When nobody answers,
the user is told. ZeroDive stores no sound.
"""
from __future__ import annotations

import base64
import difflib
import hashlib
import io
import json
import queue
import re
import sys
import threading
import time
import wave
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .allow import grants
from . import natural
from .models import CONFIG, EARS, PC_EARS, ROOT, _reason, address, can_hear, listens_live

RATE, BLOCK = 16000, 512         # 32 ms per block
PHANTOMS = {"thank you", "thanks", "thanks for watching", "thank you for watching", "you", "bye", "bye bye"}
UNFINISHED = re.compile(r"(?:\b(?:uh+|um+|and|or|but|the|a|an|to|my|your|of|with|for|can you|could you|i want|i want you|show me|where is)"
                        r"|^(?:open|click|type|search|find|press|select|minimize|mark))$")
STOP_WORDS = {"stop", "stop it", "stop that", "cancel", "cancel that", "wait stop", "stop stop", "stop now", "abort",
              "never mind", "nevermind", "zerodive stop", "zero dive stop", "stop zero dive", "please stop", "okay stop", "ok stop", "no stop"}
YES = {"yes", "yes please", "yeah", "yep", "allow", "allow it", "yes allow it", "yes allow", "go ahead", "yes go ahead",
       "do it", "yes do it", "confirm", "sure", "okay", "ok"}
NO = {"no", "nope", "no thanks", "don't", "do not", "deny", "no don't", "don't do it", "don't allow it", "no don't do it"} | STOP_WORDS


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w' ]+", " ", text.replace("\u2019", "'"))).strip().lower()


_STOP = re.compile(r"(?:(?:(?:ok|okay|no|hey|wait|so|please|just|now|zero ?dive|i said|you can|you should|can you|could you) )*"
                   r"(?:stop|cancel|abort|never ?mind)"
                   r"(?: (?:it|that|this|everything|(?:playing|doing)(?: (?:it|that|this))?|(?:(?:playing|doing) )?(?:the|this|that) (?:test|game|task)))?"
                   r"(?: (?:now|right now|please|already|zero ?dive))*(?: |$))+")


def means_stop(text: str) -> bool:
    """"Okay, stop it. You can stop." is a stop too, but "stop the music" and "don't stop" are not."""
    words = plain(text)
    return words in STOP_WORDS or bool(_STOP.fullmatch(words))


_FILL = set("please uh um well just now it that this thanks thank you so oh the a zerodive".split())
_SURE = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "allow", "confirm"}
_AGAINST = {"no", "nope", "nah", "don't", "dont", "not", "never", "stop", "cancel", "without", "instead", "but", "wait", "skip", "leave", "rather"}
_GO_ON = {"continue", "keep", "carry", "skip", "next"}


def permission(text: str, question: str, over: bool = False) -> bool | str | None:
    """What the user means when ZeroDive asked "may I?": True, False, their words when they want something else, or None for a stray word.
    Only a clear yes is a yes. `over`: heard while ZeroDive was talking, so it may be ZeroDive's own voice."""
    words = plain(text)
    if words in NO:
        return False
    if not over and grants(text):
        return text.strip()              # "yes, and don't ask again": the runner works out what that allows
    core = [x for x in words.split() if x not in _FILL]
    firm = not over or words.split()[:1] in (["yes"], ["yeah"], ["yep"])
    if words in YES:
        return True if firm else None
    if core and set(core) <= {"no", "nope", "nah", "don't", "dont", "not", "do"} and set(core) != {"do"}:
        return False
    against = any(x in _AGAINST for x in core)
    first = question.strip().split("\n")[0]
    label = set(plain(" ".join(re.findall(r'"(.*)"', first))).split())
    known = label | {"do", "go", "ahead", "press", "click"}
    if core and not against and firm:
        if core[0] in _SURE and set(core[1:]) <= known | _SURE:
            return True                  # "yes, reset it"
        if not over and set(core) <= known and set(core) & label:
            return True                  # "click reset"
    if len(words.split()) < 2 and words not in _GO_ON:
        return None
    if over and not against and core[:1] and core[0] not in _GO_ON:
        return None
    return text.strip() if core else None


def unfinished(text: str) -> bool:
    return bool(UNFINISHED.search(plain(text))) or text.endswith(("...", "\u2026", ",", "-"))


class SpeechGate:
    """Is somebody speaking? Silero's small detector, fed one block at a time."""

    def __init__(self):
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.inter_op_num_threads = options.intra_op_num_threads = 1
        options.log_severity_level = 4
        self.net = ort.InferenceSession(str(Path(__file__).with_name("silero_vad_v6.onnx")), sess_options=options, providers=["CPUExecutionProvider"])
        self.reset()

    def reset(self) -> None:
        self.h = self.c = np.zeros((1, 1, 128), "float32")
        self.tail = np.zeros(64, "float32")

    def __call__(self, block: np.ndarray) -> float:
        out, self.h, self.c = self.net.run(None, {"input": np.concatenate([self.tail, block])[None], "h": self.h, "c": self.c})
        self.tail = block[-64:]
        return float(out.reshape(-1)[0])


def joined(parts: list[str]) -> str:
    """One sentence that was spoken with a pause in it."""
    parts = [p.strip() for p in parts if p.strip()]
    return " ".join([p.rstrip(".?!\u2026, ") if unfinished(p) else p for p in parts[:-1]] + parts[-1:])


def without_echo(heard: str, saying: str) -> str:
    """What the user said while ZeroDive was talking: ZeroDive's own words, picked up by the microphone, are taken out."""
    if not saying:
        return heard
    words, own = [plain(x) for x in heard.split()], plain(saying).split()
    known = [False] * len(words)
    for a, _, size in difflib.SequenceMatcher(None, words, own, autojunk=False).get_matching_blocks():
        known[a:a + size] = [True] * size
    if not words or not any(known):
        return heard
    if not known[0] and sum(known) / len(words) < 0.75:
        return heard                     # starts with other words, and is mostly other words
    end = max((i + 1 for i in range(len(words)) if sum(known[:i + 1]) >= 0.7 * (i + 1)), default=0)
    while end < len(words) and known[end]:
        end += 1
    while end and (not known[end - 1] or end > 1 and not known[end - 2]):
        end -= 1                         # a lone match such as "the" belongs to what the user said
    rest = " ".join(heard.split()[end:])
    return rest if len(words) - end >= 2 or plain(rest) in STOP_WORDS | NO else ""


class Line:
    """One sentence on its way through the live service, on a connection of its own."""

    def __init__(self):
        self.ws = None
        self.waiting: list = []          # sound recorded before a connection was free
        self.parts: list[str] = []
        self.tail = ""
        self.ended = self.done = False
        self.claimed = False             # a connection is on its way to it
        self.owed = 0                    # turn ends that the service has not answered yet
        self.speech = False              # the service heard speech that it has not written down yet
        self.paused_at = 0.0
        self.lock = threading.Lock()     # keeps the sound in order

    @property
    def text(self) -> str:
        return joined(self.parts + [self.tail])


class Live:
    """A live transcription service (Inworld, through OpenRouter). Words arrive while they are spoken.

    Two connections stay open while the microphone is on: opening one can take seconds, and with two the next
    sentence can already be spoken while the last one is still being finished.
    """

    URL = "wss://openrouter.ai/api/alpha/realtime?model="
    AGE = 25 * 60                # the service ends a connection after 30 minutes
    LINES = 2

    def __init__(self, model: str, key: str):
        self.model, self._key = model, key
        self.names = lambda: []          # words to expect, given when the connection opens
        self.changed = lambda line, text, final: None
        self.problem = ""
        self._free: list = []            # (connection, when it was opened)
        self._born: dict = {}            # every open connection
        self._lines: list[Line] = []     # sentences in progress, oldest first
        self._wanted = self._retired = False
        self._lock = threading.Condition()
        threading.Thread(target=self._keep, daemon=True).start()

    # --- connections ----------------------------------------------------------------------
    def want(self, on: bool) -> None:
        with self._lock:
            self._wanted = on
            free = list(self._free)
            self._lock.notify_all()
        if not on:
            for ws in free:
                self._drop(ws)

    def retire(self) -> None:
        """Another service takes over."""
        self._retired = True
        self.want(False)

    def check(self) -> str:
        """What is wrong with it, or nothing."""
        self.want(True)
        good = self.ready(8)
        self.want(False)
        return "" if good else self.problem or "it did not answer"

    def ready(self, seconds: float = 0) -> bool:
        with self._lock:
            return self._lock.wait_for(lambda: bool(self._born), seconds)

    def _drop(self, ws) -> None:
        with self._lock:
            self._born.pop(ws, None)
            if ws in self._free:
                self._free.remove(ws)
            for line in self._lines:
                if line.ws is ws:
                    line.owed, line.done = -1, True    # it will never be answered
            self._lock.notify_all()
        threading.Thread(target=ws.close, daemon=True).start()

    def _connect(self):
        from websockets.sync.client import connect
        ws = connect(self.URL + self.model, additional_headers={"Authorization": "Bearer " + self._key},
                     open_timeout=15, close_timeout=1, legacy=True)
        names, size = [], 0
        for n in self.names()[:30]:      # a long list is ignored; a few names work
            n = re.sub(r"[^\w .,'():!?;-]|_", " ", n).strip()       # any other character, and the whole request is refused
            if not n:
                continue
            size += len(n)
            if size > 1900:
                break
            names.append(n)
        ws.send(json.dumps({"audioProtocol": "BINARY", "transcribeConfig": {
            "audioEncoding": "LINEAR16", "sampleRateHertz": RATE, "numberOfChannels": 1, "language": "en", "prompts": names,
            # ZeroDive decides when a sentence ends. If the service does too, it ends one at a short pause, and the rest gets lost.
            "inworldSttV1Config": {"vadThreshold": 0}}}))
        return ws

    def _keep(self) -> None:
        wait = 1.0
        while not self._retired:
            with self._lock:
                self._lock.wait_for(lambda: self._wanted and len(self._born) < self.LINES, 5)
                old = [ws for ws in self._free if time.time() - self._born[ws] > self.AGE][:1]
                short = self._wanted and len(self._born) < self.LINES
            for ws in old:
                self._drop(ws)
            if not short:
                continue
            try:
                ws = self._connect()
                self.problem, wait = "", 1.0
            except Exception as e:  # noqa: BLE001 - offline, refused, or the free offer has ended
                status = getattr(getattr(e, "response", None), "status_code", 0)
                self.problem = f"{type(e).__name__} {status or ''}".strip()
                if status in (402, 403, 404) and self.model.endswith(":free"):
                    self.model = self.model.removesuffix(":free")   # the free offer ends on 31 December 2026
                    continue
                time.sleep(wait)
                wait = min(wait * 2, 30)
                continue
            with self._lock:
                self._born[ws] = time.time()
            threading.Thread(target=self._read, args=(ws,), daemon=True).start()
            self._release(ws)

    def _release(self, ws) -> None:
        """A connection is free: give it to the oldest sentence that waits for one."""
        with self._lock:
            if ws not in self._born:
                return
            line = next((x for x in self._lines if x.ws is None and not x.claimed), None)
            if line:
                line.claimed = True
            else:
                if self._wanted:
                    self._free.append(ws)
                    self._lock.notify_all()
                    return
        if not line:
            return self._drop(ws)
        with line.lock:
            line.ws = ws
            waiting, line.waiting = line.waiting, []
            for data in waiting:
                self._put(ws, data)
            line.paused_at = time.perf_counter() + 1.5    # it hears everything only now, so its silence means nothing yet
        with self._lock:
            gone = line not in self._lines
        if gone:                         # given up in the meantime
            self._drop(ws)

    def _read(self, ws) -> None:
        try:
            for message in ws:
                result = json.loads(message)
                if "result" not in result:
                    self.problem = str(result)[:200]
                    continue
                said = result["result"].get("transcription")
                if "speechStarted" in result["result"]:
                    with self._lock:
                        for line in self._lines:
                            line.speech |= line.ws is ws
                if not said:
                    continue
                final = bool(said.get("isFinal"))
                with self._lock:
                    line = next((x for x in self._lines if x.ws is ws), None)
                    if not line:
                        continue
                    if final:
                        line.parts.append(said.get("transcript", ""))
                        line.tail, line.owed, line.speech = "", max(0, line.owed - 1), False
                        line.done = line.ended and not line.owed
                    else:
                        line.tail, line.speech = said.get("transcript", ""), True
                    text = line.text
                    self._lock.notify_all()
                self.changed(line, text, final)
        except Exception as e:  # noqa: BLE001
            self.problem = type(e).__name__
        self._drop(ws)

    def _put(self, ws, data) -> None:
        try:
            ws.send(data)
        except Exception:  # noqa: BLE001
            self._drop(ws)

    def _send(self, line: Line, data) -> None:
        with line.lock:
            if line.ws is None:
                line.waiting.append(data)
            else:
                self._put(line.ws, data)

    # --- one sentence ---------------------------------------------------------------------
    def begin(self) -> Line:
        line = Line()
        with self._lock:
            line.ws = self._free.pop(0) if self._free else None
            self._lines.append(line)
        return line

    def feed(self, line: Line, blocks: list) -> None:
        with self._lock:
            line.ended = line.done = False
        for block in blocks:
            self._send(line, (np.clip(block, -1, 1) * 32767).astype("<i2").tobytes())

    def pause(self, line: Line) -> None:
        """The speaker is silent: ask for the final words now instead of letting the service wait."""
        with self._lock:
            line.ended, line.done, line.paused_at = True, line.owed < 0, time.perf_counter()
            if line.owed >= 0:
                line.owed += 1
        self._send(line, '{"endTurn": {}}')

    def result(self, line: Line, seconds: float = 2.5) -> str | None:
        """The sentence, or None when the service did not answer in time."""
        # It does not answer when it heard nothing new since its last answer, so that silence is an answer too.
        nothing_new = lambda: line.ws and not line.speech and time.perf_counter() - line.paused_at > 1.5
        end = time.perf_counter() + seconds
        with self._lock:
            while not line.done and not nothing_new() and time.perf_counter() < end:
                self._lock.wait(0.05)
            good = line.owed >= 0 and bool(line.done or nothing_new())
            text = line.text
        self.forget(line, clean=good)
        return text if good else None

    def forget(self, line: Line, clean: bool = False) -> None:
        with self._lock:
            if line in self._lines:
                self._lines.remove(line)
            ws = line.ws
        if ws and clean:
            self._release(ws)
        elif ws:
            self._drop(ws)               # a late answer must not end up in another sentence


class Careful:
    """A transcription model that gets the finished sentence in one piece, so no words show while they are spoken.

    It is paid by the second of speech, so silence costs nothing.
    """

    def __init__(self, model: str, provider: str = "openrouter"):
        import httpx
        self.model, self.provider, self.problem = model, provider, ""
        self.url, headers = address(provider)
        # Not HTTP/2: there, two threads on one connection disturb each other on Windows, and one of the requests is lost.
        self.http = httpx.Client(headers=headers, timeout=httpx.Timeout(8, connect=5), limits=httpx.Limits(keepalive_expiry=300))
        self._used = 0.0
        self._one = threading.Lock()     # with little credit left, OpenRouter refuses a second request beside the first

    def warm(self) -> None:
        """Somebody starts to speak: have the connection open by the time they finish."""
        if time.perf_counter() - self._used > 60:
            self._used = time.perf_counter()
            try:
                self.http.head(self.url + "/models")
            except Exception:  # noqa: BLE001
                pass

    def check(self) -> str:
        """What is wrong with it, or nothing. It gets one second of faint noise."""
        return "" if self(np.random.default_rng(1).normal(0, 0.002, RATE).astype("float32")) is not None else self.problem or "it did not answer"

    def __call__(self, sound: np.ndarray, names: list[str] = (), wanted=lambda: True) -> str | None:
        """The words, "" when there are none, or None when it did not answer. Skipped when it is no longer wanted by its turn."""
        with self._one:
            return self._ask(sound, names) if wanted() else None

    def _ask(self, sound: np.ndarray, names: list[str]) -> str | None:
        self._used = time.perf_counter()
        body = io.BytesIO()
        with wave.open(body, "wb") as w:
            w.setparams((1, 2, RATE, 0, "NONE", ""))
            w.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
        ask = {"model": self.model, "language": "en"}
        router = self.provider == "openrouter"       # it wants JSON, the others a form with a file
        if router:
            ask["input_audio"] = {"data": base64.b64encode(body.getvalue()).decode(), "format": "wav"}
            if names:
                ask["keyterms"] = list(names)
        import httpx
        for attempt in range(6):
            try:
                r = self.http.post(self.url + "/audio/transcriptions",
                                   **({"json": ask} if router else {"data": ask, "files": {"file": ("speech.wav", body.getvalue(), "audio/wav")}}))
            except (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError) as e:      # an old connection that was closed meanwhile
                self.problem = type(e).__name__
                continue
            except Exception as e:  # noqa: BLE001 - offline, or too slow
                self.problem = type(e).__name__
                return None
            if r.status_code == 200:
                self.problem = ""
                return re.sub(r"\s+", " ", re.sub(r"[\[(][^\])]*[\])]", " ", r.json().get("text") or "")).strip()   # without "[laughs]"
            self.problem = f"{r.status_code} {_reason(r.text)[:200]}"
            if r.status_code in (402, 429) and "in-flight" in r.text:
                time.sleep(0.4 + 0.3 * attempt)      # little credit is left and the model's request is still running
            elif r.status_code in (400, 422) and "keyterms" in ask:
                del ask["keyterms"]
            elif r.status_code in (400, 422) and "language" in ask:
                del ask["language"]
            else:
                return None
        return None


class OnPC:
    """Moonshine Tiny, a small English speech model, on the processor of this PC: no key, no cost, and no sound leaves the PC.

    It is used like `Careful`. Its files (32 MB) are downloaded once, when it is first needed.
    """

    URL = "https://huggingface.co/onnx-community/moonshine-tiny-ONNX/resolve/a6da1241cd305dcd64eab1edbd615f2bb9aabb95/"
    FILES = {"onnx/encoder_model_quantized.onnx": "c6fc4b7bc5af75c0591fd157a1f3829b533d18e9769a888fd95a62e470dd4f4a",
             "onnx/decoder_model_merged_quantized.onnx": "eed87831c3a6103534aae7d47a5d485025c659a1323901513961c39fe8a1a367",
             "tokenizer.json": "7b913404bdd039af4756783218af4440bc07fb7d6d8258d677e34f95b3ec416f"}
    FOLDER = ROOT / "speech_model"
    START, END = 1, 2                    # the tokens around a sentence

    def __init__(self):
        self.model, self.provider, self.problem = PC_EARS.partition(":")[2], "pc", ""
        self._net = None
        self._one = threading.Lock()

    def here(self) -> bool:
        return all((self.FOLDER / Path(name).name).exists() for name in self.FILES)

    def _download(self) -> None:
        import httpx
        self.FOLDER.mkdir(exist_ok=True)
        for name, digest in self.FILES.items():
            path = self.FOLDER / Path(name).name
            if path.exists():
                continue
            part, seen = path.with_suffix(".part"), hashlib.sha256()
            with httpx.stream("GET", self.URL + name, follow_redirects=True, timeout=30) as r, part.open("wb") as f:
                r.raise_for_status()
                for piece in r.iter_bytes():
                    seen.update(piece)
                    f.write(piece)
            if seen.hexdigest() != digest:
                part.unlink()
                raise ValueError("the downloaded speech model is damaged")
            part.replace(path)           # only a complete file gets its real name

    def _load(self) -> None:
        if self._net:
            return
        if not self.here():
            self._download()
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads, options.log_severity_level = 2, 4
        encoder, decoder = (ort.InferenceSession(str(self.FOLDER / Path(name).name), sess_options=options, providers=["CPUExecutionProvider"])
                            for name in list(self.FILES)[:2])
        known = json.loads((self.FOLDER / "tokenizer.json").read_text("utf-8"))
        special = {x["id"] for x in known["added_tokens"]}
        letters = {}
        for piece, n in known["model"]["vocab"].items():
            byte = re.fullmatch(r"<0x([0-9A-F]{2})>", piece)
            letters[n] = bytes([int(byte[1], 16)]) if byte else b"" if n in special else piece.replace("\u2581", " ").encode()
        self._net = encoder, decoder, letters

    def warm(self) -> None:
        with self._one:
            try:
                self._load()
            except Exception as e:  # noqa: BLE001 - said when the sentence is there
                self.problem = f"{type(e).__name__}: {e}"

    def check(self) -> str:
        """What is wrong with it, or nothing. Downloads the model when it is not here yet."""
        return "" if self(np.zeros(RATE, "float32")) is not None else self.problem

    def __call__(self, sound: np.ndarray, names: list[str] = (), wanted=lambda: True) -> str | None:
        """The words, "" when there are none, or None when it does not work. It cannot be told which names to expect."""
        with self._one:
            if not wanted():
                return None
            try:
                self._load()
                sound = sound.astype("float32")
                sound = sound * (0.9 / max(float(np.abs(sound).max(initial=0)), 0.01))     # quiet speech is heard badly
                text = self._read(sound)
                if not text:             # now and then it hears nothing in clear speech; a moment of silence in front helps
                    text = self._read(np.concatenate([np.zeros(RATE // 10, "float32"), sound]))
                self.problem = ""
                return text
            except Exception as e:  # noqa: BLE001 - no internet for the download, or a broken file
                self.problem = f"{type(e).__name__}: {str(e)[:160]}"
                return None

    def _read(self, sound: np.ndarray) -> str:
        encoder, decoder, letters = self._net
        heard = encoder.run(None, {"input_values": sound[None]})[0]
        outs = [x.name for x in decoder.get_outputs()]
        past = {x.name: np.zeros((1, x.shape[1], 0, x.shape[3]), "float32") for x in decoder.get_inputs() if x.name.startswith("past")}
        token, found = self.START, []
        for n in range(int(len(sound) / RATE * 6.5) + 8):        # nobody speaks faster; without an end it could repeat itself
            out = dict(zip(outs, decoder.run(None, {"input_ids": np.array([[token]], "int64"), "encoder_hidden_states": heard,
                                                    "use_cache_branch": np.array([n > 0]), **past})))
            token = int(out["logits"][0, -1].argmax())
            if token == self.END:
                break
            found.append(token)
            for name in past:
                if n == 0 or ".decoder." in name:                # what it heard stays the same after the first step
                    past[name] = out[name.replace("past_key_values", "present")]
        return re.sub(r"\s+", " ", b"".join(letters.get(x, b"") for x in found).decode("utf-8", "ignore")).strip()


def service(spec: str) -> Live | Careful | OnPC | None:
    """'openrouter:mistralai/voxtral-small-transcribe-3-1'. None without a model or its key."""
    if not can_hear(spec):
        return None
    if spec == PC_EARS:
        return OnPC()
    provider, _, model = spec.partition(":")
    return Live(model, CONFIG["OPENROUTER_API_KEY"]) if listens_live(spec) else Careful(model, provider)


def services(spec: str = "") -> dict:
    """What the ear needs, for this model, for the one chosen in the window, or for what .env says. Without any of them, this PC listens."""
    chosen = spec or EARS.get("model", "")
    first = service(chosen or CONFIG.get("ZERODIVE_STT", ""))
    found = {"live": first if isinstance(first, Live) else None, "careful": first if isinstance(first, (Careful, OnPC)) else None, "backup": None}
    if not chosen:                       # a service chosen in the window is the only one that hears anything
        final, backup = (service(CONFIG.get(name, "")) for name in ("ZERODIVE_STT_FINAL", "ZERODIVE_STT_BACKUP"))
        found.update(careful=final or found["careful"], backup=backup)
    if not spec and not any(found.values()):
        found["careful"] = OnPC()
    return found


class Sentence:
    """What the user said. It stays open while its exact words are on their way, and while the user talks on after a pause."""

    def __init__(self, sound: np.ndarray, draft: str):
        self.sound, self.draft = sound, draft
        self.text: str | None = None
        self.talking = self.taken = False
        self.version = 0
        self.wanted = [True]             # turns False when the request for these words is out of date
        self.ended = time.perf_counter()
        self._lock = threading.Condition()

    def go_on(self) -> bool:
        """The user speaks again. False when somebody already works with the words: then it is a new sentence."""
        with self._lock:
            self.talking = not self.taken
            return self.talking

    def settle(self) -> None:
        """It was only a cough."""
        with self._lock:
            self.talking, self.ended = False, time.perf_counter()
            self._lock.notify_all()

    def more(self, sound: np.ndarray, draft: str) -> int:
        """The user said more, so everything is written down again, in one piece."""
        with self._lock:
            self.sound, self.draft, self.text = sound, draft, None
            self.talking, self.ended = False, time.perf_counter()
            self.version += 1
            return self.version

    def write(self, version: int, text: str) -> None:
        with self._lock:
            if version == self.version:
                self.text = text
                self._lock.notify_all()

    def take(self, seconds: float = 30, quiet: float = 0) -> str:
        """The exact words, as soon as they are there and the user was silent for `quiet` seconds, longer when the
        sentence cannot be over yet. After this, more words are a new sentence."""
        end = time.perf_counter() + seconds
        with self._lock:
            while (now := time.perf_counter()) < end:
                if self.text is None or self.talking:
                    self._lock.wait(end - now)
                    continue
                rest = self.ended + (max(quiet, 2.0) if unfinished(self.text) else quiet) - now
                if rest <= 0:
                    break
                self._lock.wait(rest)
            self.taken = True
            return self.draft if self.text is None else self.text


class Ear:
    """Microphone to sentences. `heard` gets a finished sentence, `partial` the words so far.

    Listening never waits: a sentence can be spoken while the one before it is still being written down, and while
    ZeroDive itself is talking.
    """

    START, KEEP = 0.4, 0.3       # how sure the detector must be to begin, and to go on
    QUIET = 0.75                 # seconds of silence that end a sentence. Shorter ones cut sentences at a pause for breath
    PAUSE = 1.40                 # the same, when the words so far cannot be the whole sentence ("open the ...")
    EARLY = 0.45                 # start writing it down this early, so the text is ready when the silence is up
    LEAD, LONGEST, SHORTEST = 0.50, 25.0, 0.20
    JOIN = 2.0                   # speaking on this soon after a sentence makes it longer, unless ZeroDive already acts on it

    def __init__(self, heard, partial=lambda text: None, live: Live | None = None, public=None, careful: Careful | None = None,
                 backup: Careful | None = None):
        """heard(words so far, over, sentence) comes first. sentence.take() waits for the exact words: those of `careful`
        when there is one, otherwise the live ones, or those of `backup` when the live service did not answer."""
        self.heard, self.partial = heard, partial
        self.careful, self.public = careful or (None if live else backup), public or (lambda: [])
        self.backup = backup
        if not live and not self.careful:
            raise ValueError("no transcription model is set up. Right-click the bar to choose one")
        self.started = lambda: None      # somebody begins to speak
        self.trouble = lambda problem: None       # nobody could write down what was said
        self.wrote = lambda **entry: None         # who wrote down what, for the log
        self._last: Sentence | None = None    # the sentence before this one
        self._goes_on: Sentence | None = None  # the sentence that is being continued
        self._pool = ThreadPoolExecutor(8)
        self._exact: tuple = (0, 0, None, [True])     # the same sound, already on its way to be written down
        self.gate = SpeechGate()
        self.live = live
        if live:
            live.names, live.changed = public or (lambda: []), self._words
        self._more: tuple = (0, 0)   # the sentence that still sounds unfinished
        self.saying = ""             # what ZeroDive itself is saying aloud
        self.said_until = 0.0        # when it stopped
        self.interrupted = lambda: None   # the user talks over ZeroDive
        self.level = 0.0             # how loud the microphone is, for the window
        self._last_said = ""
        self._echo: list[float] = []     # loudness while ZeroDive talks
        self._line: Line | None = None
        self.last_voice = time.perf_counter()
        self._blocks: queue.Queue = queue.Queue()
        self._stream = None
        self._jobs: queue.Queue = queue.Queue()
        self._reset()
        threading.Thread(target=self._listen, daemon=True).start()
        threading.Thread(target=self._write_down, daemon=True).start()

    # --- microphone -----------------------------------------------------------------------
    @property
    def on(self) -> bool:
        return self._stream is not None

    def open(self) -> None:
        if not self._stream:
            import sounddevice as sd
            self.last_voice = time.perf_counter()
            self._stream = sd.InputStream(samplerate=RATE, blocksize=BLOCK, channels=1, dtype="float32",
                                          callback=lambda data, *_: self._blocks.put(data[:, 0].copy()))
            self._stream.start()
            if self.live:
                self.live.want(True)

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream:
            stream.stop()
            stream.close()
        if self.live:
            self.live.want(False)
        self._blocks.put(None)  # forget a half-spoken sentence

    def retire(self) -> None:
        """Another ear takes over. What was said already is still written down."""
        self.close()
        self._blocks.put(False)

    def _words(self, line: Line, text: str, final: bool) -> None:
        """From the live service."""
        if line is not self._line:
            return                       # still about the sentence before this one
        if final and unfinished(text):
            self._more = (self._ticket, self._early_at)
        self._so_far(text)

    def _so_far(self, text: str) -> None:
        over = self._over
        text = without_echo(text, over)
        if text:
            if over and self.saying:
                self.interrupted()
            self.partial(text)

    def feed(self, sound: np.ndarray, real_time: bool = True) -> None:
        """For tests: play a recording into the ear instead of the microphone."""
        for i in range(0, len(sound) - BLOCK + 1, BLOCK):
            self._blocks.put(sound[i:i + BLOCK].astype("float32"))
            if real_time:
                time.sleep(BLOCK / RATE)

    # --- sentences ------------------------------------------------------------------------
    def _reset(self) -> None:
        self.gate.reset()
        self._lead: deque = deque(maxlen=int(self.LEAD * RATE / BLOCK))
        self._sound: list[np.ndarray] = []
        self._voiced = self._silent = 0
        self._early_at = -1          # length of the sound that was already sent to be written down
        self._sent = 0               # blocks that the live service has
        self._over = ""              # what ZeroDive was saying during this sentence
        self._ticket = getattr(self, "_ticket", 0) + 1
        self._line = None
        if self._goes_on:
            self._goes_on.settle()       # nothing was added to it
            self._goes_on = None

    def _drop_line(self) -> None:
        if self.live and self._line:
            self.live.forget(self._line)

    def _stream_on(self) -> None:
        """Send everything the service does not have yet, the quiet start of a word included."""
        self.live.feed(self._line, self._sound[self._sent:])
        self._sent = len(self._sound)

    def _listen(self) -> None:
        per = BLOCK / RATE
        while True:
            block = self._blocks.get()
            if block is False:
                self._jobs.put(None)
                return
            if block is None:
                self._drop_line()
                self._reset()
                self.level = 0.0
                continue
            loud = float(np.sqrt(np.mean(block * block)))
            self.level = max(loud, self.level * 0.8)
            sure = self.gate(block)
            if self.saying and self._louder(loud):
                self.interrupted()
                if self.live and self._sound and (self.live.ready() or not (self.careful or self.backup)):
                    self._split()
            if not self._sound:
                self._lead.append(block)
                if sure >= self.START:
                    self._sound, self._voiced, self._silent = list(self._lead), 1, 0
                    self.last_voice = time.perf_counter()
                    self.started()
                    if service := self.careful or (self.backup if not self.live.ready() else None):
                        self._pool.submit(service.warm)
                    last = self._last
                    if last and not self.saying and self.last_voice - last.ended < self.JOIN and len(last.sound) < self.LONGEST * RATE and last.go_on():
                        self._goes_on = last
                    if self.live:
                        self._line = self.live.begin()
                        self._stream_on()
                continue
            self._sound.append(block)
            if self.saying or time.perf_counter() - self.said_until < 0.3 and not self._over:
                self._over = self.saying or self._last_said
            if self.live and (self._early_at < 0 or sure >= self.KEEP):
                self._stream_on()
            if sure >= self.KEEP:
                if self._early_at >= 0:
                    self._exact[3][0] = False        # there is more to come, so that request is out of date
                self._voiced += 1
                self._silent = 0
                self._early_at = -1
                self.last_voice = time.perf_counter()
            else:
                self._silent += 1
            quiet, length = self._silent * per, len(self._sound)
            if self._voiced * per < self.SHORTEST:
                if quiet >= self.QUIET:
                    self._drop_line()    # a click or a cough
                    self._reset()
                continue
            if quiet >= self.EARLY and self._early_at < 0:
                self._early_at = length
                if self.careful:
                    sound = np.concatenate(self._sound)
                    if self._goes_on:
                        sound = np.concatenate([self._goes_on.sound, sound])
                    wanted = [True]
                    self._exact = (self._ticket, length, self._pool.submit(self.careful, sound, self._terms(), lambda: wanted[0]), wanted)
                if self.live:
                    self.live.pause(self._line)
            enough = self.PAUSE if self._more == (self._ticket, self._early_at) else self.QUIET
            if quiet >= enough or length * per >= self.LONGEST:
                if self.live and self._early_at < 0:
                    self.live.pause(self._line)
                self._finish()

    def _terms(self) -> list[str]:
        """A few names to expect, in letters that every service accepts."""
        names = (re.sub(r"[^\w .'-]|_", " ", n).strip() for n in self.public()[:40])
        return list(dict.fromkeys(n for n in names if 2 < len(n) <= 40))

    def _finish(self) -> None:
        """The sentence seems to be over. Its exact words are on their way; until somebody uses them, the user can still add to it."""
        sound, before, over = np.concatenate(self._sound), self._goes_on, self._over
        ready = self._exact[:2] == (self._ticket, self._early_at)
        if before:
            sound = np.concatenate([before.sound, sound])
            before.wanted[0] = False
            sentence, version = before, before.more(sound, before.draft)
        else:
            sentence, version = Sentence(sound, ""), 0
        self._goes_on, self._last = None, sentence
        sentence.wanted = wanted = self._exact[3] if ready else [True]
        exact = self._exact[2] if ready else self._pool.submit(self.careful, sound, self._terms(), lambda: wanted[0]) if self.careful else None
        self._jobs.put(("exact", over, self._line, sentence, version, exact))
        self._reset()

    def _exactly(self, sentence: Sentence, version: int, exact: Future, over: str, draft: str) -> None:
        """Wait for the careful service, or the second try. When there is no answer, the words that were shown live have to do."""
        text = exact.result()
        text, by, problem = text if isinstance(text, tuple) else (text, self.careful.model, self.careful.problem)
        if version != sentence.version:
            return                       # the user said more meanwhile
        problem = problem if text is None else ""
        final = draft if text is None else without_echo(text, over)
        self.wrote(by=by if text is not None else "live draft", text=final, draft=draft,
                   seconds=round(time.perf_counter() - sentence.ended + self.QUIET, 2), **({"problem": problem} if problem else {}))
        if text is None and not draft:
            self.trouble(problem)
        sentence.write(version, "" if plain(final) in PHANTOMS else final)

    def _once_more(self, sound: np.ndarray, wanted) -> tuple[str | None, str, str]:
        """The live service lost this sentence, mostly because its connection broke. Say it again on a new one, or ask the backup."""
        if self.live.ready(6) and wanted():          # a new connection takes about 3 seconds
            line = self.live.begin()
            self.live.feed(line, [sound[i:i + 1600] for i in range(0, len(sound), 1600)])
            self.live.pause(line)
            text = self.live.result(line, 5)
            if text is not None:
                return text, self.live.model, ""
        text = self.backup(sound, self._terms(), wanted) if self.backup and wanted() else None
        return text, self.backup.model if self.backup else "", self.backup.problem if self.backup else self.live.problem

    def _write_down(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                if self.live:
                    self.live.retire()
                return
            kind, over, line, *more = job
            try:
                # Without a connection, do not wait for it when the careful service writes the words down anyway.
                draft = self.live.result(line, 2.5 if self.live.ready() or not (self.careful or self.backup) else 0) if line else None
                said = without_echo(draft or "", over)
                if kind == "exact":
                    sentence, version, exact = more
                    sentence.draft = joined([sentence.draft, said]) if version else said
                    if exact is None and draft is None:
                        exact = self._pool.submit(self._once_more, sentence.sound, lambda s=sentence, v=version: s.version == v)
                    if exact:
                        self._pool.submit(self._exactly, sentence, version, exact, over, sentence.draft)
                    else:
                        self.wrote(by=self.live.model, text=sentence.draft, seconds=round(time.perf_counter() - sentence.ended + self.QUIET, 2))
                        sentence.write(version, "" if plain(sentence.draft) in PHANTOMS else sentence.draft)
                    if not version:
                        self.heard(said, bool(over), sentence)
                    continue
                self.wrote(by="live", text=said)
                if draft is None:
                    self.trouble(self.live.problem)
                if said and plain(said) not in PHANTOMS:
                    self.heard(said, bool(over))
                elif not self._sound:
                    self.partial("")
            except Exception as e:  # noqa: BLE001 - one bad sentence must not end the listening
                print("could not write down the speech:", type(e).__name__, e)

    def _louder(self, loud: float) -> bool:
        """Clearly louder than ZeroDive's own voice in the microphone: somebody talks over it, so it should be quiet."""
        self._echo.append(loud)
        if len(self._echo) > 25:         # the first 0.8 s show how loud ZeroDive is here
            usual = sorted(self._echo[:-6])[int(len(self._echo[:-6]) * 0.95)]
            if sum(x > max(usual * 1.35, 0.01) for x in self._echo[-6:]) >= 3:
                self._echo.clear()
                return True
        return False

    def _split(self) -> None:
        """ZeroDive's words end here and the user's begin. In one piece, the service would write down only one voice."""
        self.live.pause(self._line)
        self._goes_on = None
        self._jobs.put(("final", self.saying or self._last_said, self._line))
        recent, over = self._sound[-12:], self.saying or self._last_said
        self._reset()
        self._sound, self._voiced, self._over = recent, 6, over
        self._line = self.live.begin()
        self._stream_on()

    def zerodive_says(self, text: str) -> None:
        """Called when ZeroDive starts ("...") and stops ("") talking."""
        self._echo.clear()
        if text:
            self._last_said = text
        elif self.saying:
            self.said_until = time.perf_counter()
        self.saying = text


class Mouth:
    """A natural voice, or the built-in one of Windows or macOS until that is ready and whenever it fails.
    Tells the ear what it says, so ZeroDive does not obey itself."""

    MORE = "The rest is in the window."

    def __init__(self, ear: Ear | None = None, voice: str = natural.DEFAULT):
        self.ear = ear
        self.enabled = True
        self.more = self.MORE
        self.voice = voice if voice in natural.VOICES else natural.BUILT_IN
        self.natural = natural.Kokoro()
        self._lines: queue.Queue = queue.Queue()
        self._hush = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text: str, whole: bool = False) -> None:
        text = re.sub(r"\s+", " ", text).strip()
        if text and self.enabled:
            self._lines.put(text if whole or len(text) <= 260 else text[:260].rsplit(" ", 1)[0] + f". {self.more}")

    def prepare(self) -> None:
        """Get the natural voice ready in the background. Without it, the built-in one speaks."""
        if self.enabled and self.voice != natural.BUILT_IN and not self.natural.ready:
            def work():
                problem = self.natural.prepare()
                if problem:
                    print("the built-in voice speaks:", problem)
            threading.Thread(target=work, daemon=True).start()

    def hush(self) -> None:
        while not self._lines.empty():
            self._lines.get_nowait()
        self._hush.set()

    def _windows(self):
        import comtypes
        import comtypes.client
        comtypes.CoInitialize()
        voice = comtypes.client.CreateObject("SAPI.SpVoice")
        voice.Rate = 2

        def speak(text: str) -> None:
            voice.Speak(text, 1 | 2 | 16)  # in the background, replacing what is being said, as plain text
            while not voice.WaitUntilDone(50):
                if self._hush.is_set() or not self.enabled:
                    voice.Speak("", 1 | 2)
                    break
        return speak

    def _mac(self):
        import subprocess

        def speak(text: str) -> None:
            talk = subprocess.Popen(["/usr/bin/say", "-r", "210", "-f", "-"], stdin=subprocess.PIPE)
            talk.stdin.write(text.encode("utf-8"))
            talk.stdin.close()
            while talk.poll() is None:
                if self._hush.wait(0.05) or not self.enabled:
                    talk.terminate()
                    talk.wait()
        return speak

    @staticmethod
    def _play(sound: np.ndarray, stopped) -> None:
        if sys.platform == "darwin":     # afplay uses the speakers or headphones of this moment; sounddevice those of the start
            import os
            import subprocess
            import tempfile
            handle, name = tempfile.mkstemp(".wav")
            try:
                with os.fdopen(handle, "wb") as f, wave.open(f, "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(natural.RATE)
                    w.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
                talk = subprocess.Popen(["/usr/bin/afplay", name])
                while talk.poll() is None:
                    if stopped():
                        talk.terminate()
                        talk.wait()
                    time.sleep(0.03)
                if talk.returncode > 0:
                    raise OSError("afplay could not play it")
            finally:
                os.unlink(name)
            return
        import sounddevice as sd
        step = natural.RATE // 25        # 40 ms
        with sd.OutputStream(samplerate=natural.RATE, channels=1, dtype="float32", latency=0.12) as out:
            for at in range(0, len(sound), step):
                if stopped():
                    out.abort()
                    return
                out.write(np.ascontiguousarray(sound[at:at + step, None], "float32"))

    def _run(self) -> None:
        built_in = self._mac() if sys.platform == "darwin" else self._windows()
        stopped = lambda: self._hush.is_set() or not self.enabled
        while True:
            text = self._lines.get()
            self._hush.clear()
            if not self.enabled:
                continue
            try:
                says = lambda whole=text: self.ear and self.ear.zerodive_says(whole)
                rest = text
                if self.voice != natural.BUILT_IN and self.natural.ready and natural.readable(text):
                    rest = self.natural.speak(text, self.voice, stopped, says, self._play)
                if rest and not stopped():
                    says()
                    built_in(rest)
            except Exception as e:  # noqa: BLE001
                print("could not speak:", type(e).__name__)
            if self.ear:
                self.ear.zerodive_says("")
