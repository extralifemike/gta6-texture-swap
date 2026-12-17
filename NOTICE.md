# Notices

gta6-texture-swap is Copyright (C) 2026 extralifemike and is licensed under GPL-3.0-only (see `LICENSE`).
It includes or builds on these parts from other projects:

- **OpenRAGE** by Two-Play (Two-Play/openrage on GitHub): `tool\dgtex_layout.py` is a line-for-line port of
  OpenRAGE's texture layout code (`crates/rage-formats/src/texture/ttpf/layout.rs`), 2D textures only. The pool
  format that `dgtex.py` reads follows OpenRAGE's `ttpf.rs`. That code is GPL-3.0-only (OpenRAGE's only AGPL-3.0
  part, `crates/rage-tfit2`, is not used here). OpenRAGE credits its texture pool format knowledge to the
  documentation of Leonida (ItsNotRexed/Leonida on GitHub, GPL-3.0).
- **VISE** by letilav0 ([github.com/letilav0/VISE](https://github.com/letilav0/VISE), MIT): the SDK headers in
  `plugin\third_party\vise\` and the helpers in `tool\stream-prop\` (`map_types.py`, `rhash.py`, `rsc8.py`).
  Their MIT licence is in `LICENSE-VISE.txt` in each of those folders.
- **vicerpf** by Ethan Aldrich ([github.com/0x000NULL/vicerpf](https://github.com/0x000NULL/vicerpf), MIT): not included. The build
  step runs a `vicerpf.exe` that you download yourself.
