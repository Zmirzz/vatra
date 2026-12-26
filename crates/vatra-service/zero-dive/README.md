# ZeroDive, as Vatra ships it

Voice control of the computer. `zerodive/` is an unchanged copy of the Windows files of
https://github.com/ZeroTheGOAT/zero-dive at commit `fd49900bae29a22d4605daefb2f3320e42738804` (MIT, see `LICENSE`).
The Mac files (`mac*.py`) are left out. `vatra_bar.py` is Vatra's own: it starts the bar with the AI chosen in Vatra
and closes it when Vatra says so. `vatra_fixes.py` is what Vatra changes: better hearing on this computer (Whisper
Small, MIT), sites opened without the AI, and nothing closed unasked. `test_vatra_fixes.py` tests it.

`src/voice.rs` puts these files in `%LOCALAPPDATA%\Vatra\voice-control` when the person agrees to set it up.

To update: read the upstream changes, copy the files again, change the commit above, and lock the packages:

    uv pip compile requirements.in --generate-hashes --python-version 3.13 --python-platform x86_64-pc-windows-msvc --only-binary :all: --no-header --no-annotate -o requirements.txt

A new or removed file must also be changed in the list in `src/voice.rs`; a test checks it.
