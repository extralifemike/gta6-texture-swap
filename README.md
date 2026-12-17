# gta6-texture-swap

Put your own pictures on objects in the GTA VI world. You point at an object in the game and mark it, pick a
picture on your desktop, and next time you play that one object wears your picture. Other objects of the same
model stay as they are, and no game file is changed.

Made by extralifemike. Early version (0.7.2): it works on the author's PC; please report what you find.

## What you need

- **GTA VI for PC, build 1.0.2.1, run through Vodka, with VISE.** Tested with VISE 0.7.1. The plugin checks the
  game build when it loads and does nothing on any other build.
- **Your Vodka folder next to the game folder**, like this:
  `...\Grand Theft Auto VI\game` and `...\Grand Theft Auto VI\Vodka`. The plugin finds the game that way.
- **Python 3 with numpy and Pillow** for the desktop tool. Tested with Python 3.15.2, numpy 2.5.5 and Pillow 13.0.0.
  Install the two packages once with `py -m pip install numpy pillow`.
- **vicerpf.exe** from [vicerpf](https://github.com/0x000NULL/vicerpf) (MIT licence, not included here). Tested
  with vicerpf 0.3.3. The tool uses it to read models out of the game's archives.

## Install

**Easiest:** download `gta6-texture-swap-0.7.2.zip` from the Releases page and unzip it into your
`...\Grand Theft Auto VI` folder (the one with `game` and `Vodka` in it). Then put `vicerpf.exe` in
`texswap-tool\`.

**By hand**, from this repo:

1. Copy `plugin\bin\texswap.asi` to `Vodka\plugins\`.
2. Make an empty folder `Vodka\plugins\texswap\`. Texture files and the plugin's log go there.
3. Copy `scripts\texswap.luau` to `Vodka\scripts\`.
4. Copy the `tool` folder to `...\Grand Theft Auto VI\texswap-tool\` (next to `game` and `Vodka`), and put
   `vicerpf.exe` in it. If your folders are laid out differently, open `texswap_build.bat` in Notepad and put
   your paths on its `GAME` and `VODKA` lines.

## Use

1. **Mark objects in the game.** A small dot shows in the middle of the screen. Look at an object and press
   **F9** to see what the dot points at, then **F10** to mark it. F10 on a marked object takes the mark off.
   Only objects can be marked for now, not people or vehicles.
2. **Quit the game and run `texswap-tool\texswap_build.bat`.** The first run lists the game's `levels.rpf` once,
   which takes a minute or two. For each marked object it opens a folder of numbered preview pictures of the
   object's textures and asks:
   - which textures to change: type numbers like `2,7`, or drag the preview pictures into the window
     (Enter picks the colour textures it found by name);
   - a picture for each one: drag a picture file into the window, or type `color:R,G,B` for one flat colour.
     Pictures are resized to the texture's size.
3. **Start the game.** When you come within 120 m, the marked object is hidden and a copy wearing your picture
   is put in exactly its place. The copy is removed again when you leave.

Each run of `texswap_build.bat` rebuilds every copy it made before, so earlier objects keep their pictures.

**Tip:** not every texture is colour. Some hold masks or surface data, and a picture on those looks wrong (on the
stop sign, one texture turned the white letters into a pale green block). Look at the previews and pick the ones
that show the object's colours.

## Turn it off or undo

- Delete `Vodka\scripts\texswap.luau` and no copies are placed.
- Delete `Vodka\plugins\texswap.asi` and no textures are changed.
- The files a build made are listed under `generated` in `Vodka\plugins\texswap\texswap_build.json` (copies in
  `Vodka\mods\stream\addon\`, archetype files in `Vodka\mods\stream\`, texture files in `Vodka\plugins\texswap\`).
  Delete those to remove the copies.

## Logs

- `Vodka\plugins\texswap\texswap.log`: the plugin's own log, rewritten each time the game starts.
- `vise.log`: lines that start with `[texswap]` (plugin) and `texswap:` (in-game script).

## Known limits

- Only objects whose model is in `levels.rpf`. Vehicles, people and models in DLC packs aren't supported yet.
- Scaled, moving or breakable objects are untested. The copy is frozen in place.
- Some textures are stored in Xbox BCPack form. The tool can't show previews of those, but it can still replace them.
- `texswap_build.bat` writes its own version of an object's archetype file (`.ztyp`) into `Vodka\mods\stream\`.
  If one is already there from another mod, the build keeps that file's contents and adds its copies to it.

## The desktop tool on its own

`tool\dgtex.py` has more commands (look up a texture, export textures as pictures, make a texture file that
replaces a game texture everywhere, copy a model with new textures). Run `py dgtex.py` with no arguments to see
them. Set `DGTEX_GAME` to your game folder if it isn't `C:\Games\Grand Theft Auto VI\game`.

## How it works

- `texswap.asi` (VISE plugin) loads every `.dgtex` file in `plugins\texswap\`. Each one either replaces a game
  texture's data or adds a new texture to one of the game's texture pools (`.ttpf`). It does this by answering
  the game's DirectStorage reads of the pool index and the new data from memory, and by pointing the game at a
  longer chunk table for that pool. No game file is touched.
- `dgtex.py build` makes, for each marked object, a copy of its model under a new name (`tsNNN_<model>`) whose
  chosen texture slots point at new textures made from your pictures, plus the archetype entry that makes the
  new name known to the game.
- `texswap.luau` (VISE script) does the in-game part: the picker, the marks, and putting the copies in place.

## Building the plugin

`plugin\` holds the source. You need CMake 3.24 or newer and Microsoft's C++ build tools (MSVC, x64). The author
builds it with Visual Studio 18 2026 (Community, MSVC v180 tools); other versions are untested.

```
cmake -S plugin -B build -G "Visual Studio 18 2026" -A x64
cmake --build build --config Release
```

The plugin comes out as `build\Release\texswap.asi`.

## Licence

GPL-3.0-only. Copyright (C) 2026 extralifemike. See `LICENSE`, and `NOTICE.md` for the parts that come from other
projects. Not affiliated with Rockstar Games or Take-Two Interactive.
