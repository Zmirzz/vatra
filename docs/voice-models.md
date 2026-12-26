# Voice control

Vatra's own code: `crates/vatra-voice` (fixed rules, microphone, reading and pressing what is on the screen) and
`crates/vatra-service/src/voice` (setup, hearing and deciding, the conversation). The bar is
`apps/desktop/src/window/VoiceBar.tsx`. An earlier version was built on ZeroDive; nothing of it is left.

## What happens with a sentence

1. A voice detector cuts the sentence out of the sound. Nothing is written to the disk.
2. Qwen3-ASR 0.6B turns it into words, on the processor. It is told the names on the screen, so it expects them.
3. Fixed rules carry out what is certain: sites, programs, dictating, keys, scrolling, closing.
4. Otherwise Windows UI Automation lists the controls of the window in front, and the decision model gives each one a
   probability. At 60% it presses, between 25% and 60% it asks, below that it says it isn't sure.
5. It looks again. A separate yes/no question tells whether something is left to do; later steps need 75%.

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

Not measured: real people speaking, a noisy room, and ordinary Windows programs beyond a browser.

## Trying it without touching your own windows

A debug build with `VATRA_VOICE_WINDOW=<part of a title>` works only in that window: it opens nothing, moves no mouse, and
types only if that window is in front.
