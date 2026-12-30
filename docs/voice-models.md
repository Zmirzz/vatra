# Voice control

Vatra's own code: `crates/vatra-voice` (fixed rules, microphone, reading and pressing what is on the screen) and
`crates/vatra-service/src/voice` (setup, hearing and deciding, the conversation). The bar is
`apps/desktop/src/window/VoiceBar.tsx`. An earlier version was built on ZeroDive; nothing of it is left.

## What happens with a sentence

1. A voice detector cuts the sentence out of the sound. Nothing is written to the disk.
2. Qwen3-ASR 0.6B turns it into words, on the processor. It is told the names on the screen, so it expects them.
3. Fixed rules carry out what is certain: sites, programs, dictating, keys, scrolling, closing.
4. Otherwise the decision model says what kind of request it is: press something, write a new text, or put in one that exists.
5. **Press:** Windows UI Automation lists the controls of the window in front, and each one gets a probability. At 60% it
   presses, between 25% and 60% it asks, below that it says it isn't sure. Then it looks again, and a separate yes/no
   question tells whether something is left to do; later steps need 75%. Right before pressing, the control is read again: if
   something else took its place, nothing is pressed. A press that may have worked is never repeated another way.
   A switch that already is as asked is left alone, by a fixed rule. "Set the brightness to 40 percent" moves a slider.
6. **Look:** when no name fits well, Holo 3.1 0.8B gets a picture of the window. It is first asked whether the thing is there,
   because a model that is told to point always points somewhere. Then it looks again at the half of the window around that
   place. When both looks agree it clicks; otherwise the mouse points there and Vatra asks.
7. **Write:** a new text comes from the first local model of the person (or the online AI). It needs the whole card, so the
   others leave for about three seconds each way; the bar shows it, and the text arrives before they come back.
8. **Existing texts** are copied from Wikisource, Wikipedia, Wikibooks or the web, never recalled by a model (`texts.rs`). The
   author is found by a fuzzy search in the person's keyboard languages and English, the title by its sound among that
   author's works. A page is accepted only if the decision model takes it for the text itself, and the person confirms.

The last four requests are remembered and given to the decision model when the words refer to them ("the other one").
On a chess board the person says both squares; Vatra moves the piece but never suggests a move.

Closing buttons are not even offered unless the person spoke of closing. Buying and deleting are always confirmed;
sending, posting and the like when the person's words don't name them (`safety.rs`).

## Which models, and why (2026-12-26, RTX 5060 8 GB, llama.cpp b13721)

One step for a spoken request, with the real controls of YouTube, Wikipedia, GitHub and BBC News, 45 requests:

| Model | Right | Middle time |
|---|---:|---:|
| Nemotron 3.5 Decision 8B, Q4_K_M, CUDA | 42 | 0.75 s |
| LiquidAI d1 2B, Q4_K_M | 37 | 0.2 s |
| Nemotron 3.5 Bolt E4B | 32 | 0.44 s |

The Vulkan build of llama.cpp ran the decision model ten times slower here, so the CUDA build is used.

Hearing, 40 sentences from four generated voices, two of them Romanian voices reading English: Moonshine Tiny 16 right,
Whisper Small 29, Qwen3-ASR 0.6B with English set and names given 35. Through the whole of our own code, 33 led to the right action,
and hum, clicks and noise led to none. `recordings_are_understood` in `brain.rs` repeats this with your own recordings.

Seeing (public web pages, a drawn chess board): Holo 3.1 4B 13 of 16 at 0.55 s, Holo 3.1 0.8B 9 of 16 at 0.2 s (7 of 8 on web
pages), Qwen3.5 4B 5 of 16. The small one stays loaded beside the decision model (569 MB of the card left); changing models
takes 2.5 to 3 s even from memory. "Is it there?" was right 12 of 12 times.

Looking twice (2026-12-30, 1920x1080 pictures of 8 public pages, named buttons and links): one look was right 50 of 90 times;
where the second look agreed, 37 of 42. On 78 other targets from the same pages: 38 of 78, and 25 of 29. It takes 0.23 s more.
Using the close-up as the answer instead was worse (46 of 90). Telling the decision model how each switch is set was worse too
(23 of 28 instead of 28), so that stays out of its options.

Ten existing texts, three of them badly misheard, asked one at a time: six arrived complete, one page was wrong (the person
would say no), three were not found. DuckDuckGo refused automated searches here, so a search account in Settings finds more.

Not measured: opening Word and pasting on a real desktop, real people speaking, a noisy room, and ordinary Windows programs beyond a browser.

## What came from NVIDIA NOCA

[NOCA](https://github.com/NVIDIA/NOCA) (Apache 2.0) is a research agent that uses a computer; it has no voice part. Its ideas are
used here, not its code: check a target again right before acting, never repeat an action that may have worked, read back what
was set, know how switches and sliders are set, and look closer at a part of the picture. NOCA itself was not built in: it runs
as Python services plus a sandbox for a separate machine, and its results come from large online models.

## Trying it without touching your own windows

A debug build with `VATRA_VOICE_WINDOW=<part of a title>` works only in that window: it opens nothing, moves no mouse, and
types only if that window is in front.
