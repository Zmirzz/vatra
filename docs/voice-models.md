# Local models for voice control

The suggestion in the voice control window has its own list, `crates/vatra-models/data/voice-suggestions.json`. It is
not the list of the models page: here a model must answer at once and carry out steps exactly.

## How it is chosen

The first model of the list that fits on the graphics card whole, with its pictures part, and 1 GB to spare. No fit, no
suggestion. Local models run without thinking first.

## Measured on 2026-12-26

RTX 5060 8 GB, llama.cpp build 12019, 4-bit files, thinking off, no pictures. The 43 made-up screens of
`bench/choices.py` in ZeroDive (commit fd49900), one at a time; nothing is clicked. "Right" is the first plan only:
in use the bar also checks each step and tries again. ZeroDive was tuned on these cases, so expect less on others.

| Model | Right | Middle time for a whole plan |
|---|---:|---:|
| Nemotron 3.5 Bolt E4B | 104/129 (81%) | 0.38 s |
| Qwen3.5 4B | 94/129 (73%) | 0.26 s |
| Gemma 4 E4B | 90/129 (70%) | 0.29 s |
| Qwen3.5 9B | 30/43 (70%), one round | 2.0 s |

Text after `ignore` is not counted, because the app stops reading there. (The 9B was run once and corrected by hand.)
Nemotron uses 4.6 GB of the card with its pictures part and 32K context.

Gemma 4 26B, for cards of about 24 GB, was not measured. It is first because its maker reports 68% on Tau2 against 42%
for the E4B tested here, with the same 3.8 to 4 billion active parameters per word.

## In real use (2026-12-26)

The 81% did not hold up. In a real browser, with misheard words, Nemotron closed a tab nobody asked to close, invented
addresses and said "done" without doing anything. So an online model is preferred, the local one is described as making
many more mistakes, it gets no pictures (seven seconds each), and code, not the model, stops unasked closing.

Hearing: 40 sentences from four generated voices, two of them Romanian voices reading English, on the processor.
Moonshine Tiny, ZeroDive's own: 16 right. Parakeet v3: 19. Whisper large-v3-turbo: 21, at 4.5 s each. Whisper Small
(English) as `vatra_fixes.py` uses it: about 30, at 1.1 s each. No real person has been measured.
