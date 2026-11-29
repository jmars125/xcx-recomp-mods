# XCX Recomp mods

The mod library for [XCX Recomp](https://github.com/jmars125/xcx-recomp). The mod managers read this repository's
lists, so players install, update, turn on, turn off and remove mods with a click. `tools/build_index.py` writes both:

- `index.json` (format 2): the Lua mods and the game-file mods that download as one zip. XCX Setup up to 0.1.22 and
  the game's own library list (its F1 Mods tab) read this one.
- `index-3.json` (format 3): every entry, also the mods that download only from their own page, come in parts or
  as RAR. XCX Setup releases after 0.1.22 read this one, and fall back to `index.json` where it is missing.

So no manager is ever handed an entry it can't install.

Two kinds of mod are listed:

- **Lua mods** (`mods/<id>/`), hosted here: scripts that run sandboxed inside the game.
- **Game-file mods** (`links/<id>.ini`), hosted by their authors, for example on GameBanana: models, textures and
  data files that replace the game's own. This repository holds only a link or page, the file's SHA-256 and credits; the
  manager downloads the zip from the author's page and checks it before unpacking. No game files and no one else's
  files are stored here.

## Playing with mods

Open XCX Setup, pick your install folder and choose **Mods**. Select a mod and choose **Install**, then turn it on or
off. Game-file mods switch while the game runs: a change applies the next time the game loads that file, so some
(data tables read at start-up) need a restart; each entry's notes say so. Your saves are never touched, but a save made
with a mod that adds missions or items can lose them when the mod is removed.

## Adding a Lua mod

1. Fork this repository and add a folder `mods/<id>/` with:
   - `mod.ini` and `main.lua`, as described in the XCX Recomp mod guides
     ([start here](https://github.com/jmars125/xcx-recomp/blob/master/docs/mods/README.md)). The folder name must
     equal the `id` in `mod.ini`.
   - `info.ini`, read only by the mod manager:
     ```ini
     description=One sentence on what the mod does.
     author=Your name
     license=MIT
     homepage=https://example.com/optional
     ```
   - Optionally `README.md` and `LICENSE`. No other files.
2. Run `python tools/build_index.py`. It checks your package the way the game will and rewrites both lists.
3. Open a pull request. CI runs the same check.

Raise `version` in `mod.ini` for every change, so players see the update. Lua mods run sandboxed: no file, network or
OS access. Native providers (compiled DLL/SO code) are not accepted here for now.

## Listing a game-file mod

Game-file mods use the Switch release's layout: a zip with a `romfs/` folder (`romfs/chr/np/np009001.wimdo`), or
`romfs/mod/` for mods made for the XCXDE mod loader. Files in `exefs/` are Switch code and are not used.

Add `links/<id>.ini` (the file name is the id: a-z first, then a-z 0-9 . _ -, at most 64, not ending in a dot):

```ini
name=Potato Tatsu
version=1
description=One sentence on what the mod does.
author=The author's name, as on their page
license=Optional
homepage=https://gamebanana.com/mods/651545
url=https://gamebanana.com/dl/1619737
sha256=SHA-256 of the zip, lowercase
size=Size of the zip in bytes
notes=Optional: what players should know, such as "restart after turning it on"
```

When the author uploads a new zip, update `url`, `sha256`, `size` and `version`. List a mod only if its author allows
it to be shared or linked, and credit them as on their page. Run `python tools/build_index.py` and open a pull
request.

A zip listed by `url` must have that `romfs/` folder, since the game's own list and older managers unpack only
it. The download may also be a RAR: add `archive=rar`, which keeps the entry out of `index.json`. A RAR, or a
file the player downloads from its page (below), need not have a `romfs/` folder: when the game folders
(`bdat/`, `chr/`, ...) sit in a folder of their own, the manager finds them by the player's game files. Put the
layout in `notes` when it is unusual.

Limits: `name` at most 95 bytes, `version` 31, `url` and `page` 399, `file` 200, and the whole file 16 KB.

### Mods that can only be downloaded from their page

Some sites, such as Nexus Mods, allow downloads only from the mod's own page, so there is no link the manager can
download from. Such a mod is listed with `download=manual`, the page with the file (`page`) and the file's name as
it downloads (`file`) instead of `url`:

```ini
download=manual
page=https://www.nexusmods.com/xenobladechroniclesx/mods/10?tab=files&file_id=14
file=all tweaks mod-10-1-0-1745514276.rar
sha256=SHA-256 of that file, lowercase
size=Its size in bytes
```

**Install** then tells the player to download that file from the page, opens the page on request, and asks for the
downloaded file; it checks the file's size and SHA-256 before it unpacks anything. Download the file yourself to
get both. These entries are only in `index-3.json`.

### Mods in parts

A mod that comes as several files, such as a full version and optional pieces on Nexus Mods, is one entry with a
part per file. The download lines move from the top of the file onto each part, under `part.<part id>.`; a part id
is a-z first, then a-z 0-9 -, at most 32, and `<id>.<part id>` at most 64:

```ini
part.all.name=All tweaks
part.all.description=Optional: what this file has
part.all.page=https://www.nexusmods.com/xenobladechroniclesx/mods/10?tab=files&file_id=14
part.all.file=all tweaks mod-10-1-0-1745514276.rar
part.all.sha256=SHA-256 of that file, lowercase
part.all.size=Its size in bytes
part.all.includes=probe,treasure-sensor
```

A part of a `download=manual` entry has `page` and `file`, a part of any other entry `url`. `includes` names the
other parts this one already contains, so the manager can warn when both are on; a part can't contain itself,
directly or through others, and no two parts may have the same SHA-256. A part's mod id may not be the id of
another entry. The manager installs each part the player picks as a mod of its own, `<id>.<part id>`, grouped under the
entry, and matches the files the player picks to parts by SHA-256. For a `download=manual`
part, `python tools/build_index.py --part ID FILE` prints its `file`, `sha256` and `size` lines from the
downloaded file (check that `file` is the name as the site gives it, not a renamed copy). Entries in parts are only in
`index-3.json`.

## License

The tooling is MIT. Each mod's license is its author's: see `info.ini` or the mod's own page.
