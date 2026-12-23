# XCX Recomp mods

The mod library for [XCX Recomp](https://github.com/jmars125/xcx-recomp). The game's mod manager (F1 > Mods) and XCX Setup read
this repository's lists, so players install, update, turn on, turn off and remove mods with a click.

Two kinds of entry:

- **Hosted mods** (`mods/<id>/`): scripts that run sandboxed inside the game, and mods made of settings and rules alone.
  Their files are in this repository.
- **Linked mods** (`links/<id>.ini`), hosted by their authors, for example on GameBanana: models, textures and data files
  that replace the game's own. This repository holds only a link, the download's SHA-256, credits and, if the author
  agrees, a few pictures. No game files are stored here.

`tools/build_index.py` checks every entry and writes three lists, so no version is handed a mod it can't install:

| List | Read by | Holds |
|---|---|---|
| `index.json` (format 2) | XCX Setup up to 0.1.22, and the game until a release reads `index-4.json` | Lua mods and single zips |
| `index-3.json` (format 3) | XCX Setup from 0.1.23, until a release reads `index-4.json` | also mods from their own page, in parts or as RAR |
| `index-4.json` (format 4) | no release yet; support in the game and XCX Setup comes with a later one | every mod, with its page and what it needs from the game |

The older lists hold what the versions that read them can run:

- A hosted mod is in them when it has a `mod.ini` with `api=1` and no `coop=` line. It may have a page: pictures, texts, and
  a `mod.json` of only `id`, `name`, `version`, `scope`, `coop`, `applies`, `credits` and `card`. Those versions install the
  mod without them. Each mod it `requires` must be in them too.
- A linked mod is in them unless it has a `needs=` or `gamefiles=no` line.
- Every other mod is only in `index-4.json`, so **no released version can install it yet**: one with `api=2`, without a
  script, or with settings or rules in its `mod.json`. `python tools/build_index.py` names these.

## Playing with mods

Open XCX Setup, pick your install folder and choose **Mods**. Select a mod and choose **Install**, then turn it on or
off. Game-file mods switch while the game runs: a change applies the next time the game loads that file, so some
(data tables read at start-up) need a restart; each entry's notes say so. Your saves are never touched, but a save made
with a mod that adds missions or items can lose them when the mod is removed.

## Adding a hosted mod

1. Fork this repository and add a folder `mods/<id>/`. The id is the folder's name: a-z first, then a-z 0-9 `.` `_` `-`, at
   most 64 characters (63 without a `mod.ini`), not ending in a dot.
2. Put the mod in it, in one of these forms ([mod guides](https://github.com/jmars125/xcx-recomp/blob/master/docs/mods/README.md)):

   | Files | The mod |
   |---|---|
   | `mod.ini`, `main.lua` | a Lua mod, `api=1` or `api=2`; a `mod.json` beside them may add its page and settings |
   | `mod.json` with `"script": "main.lua"`, `main.lua` | a Lua mod that also has rules, flags or other data |
   | `mod.json` | a mod of settings, rules, flags or collections, without a script |

   Without a `mod.ini`, `mod.json` needs a `version` of three numbers, like `"1.0.0"`. The formats are in xcx-recomp's docs:
   [Lua mods](https://github.com/jmars125/xcx-recomp/blob/master/docs/lua-mods.md),
   [settings](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-settings.md),
   [rules](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-logic.md),
   [flags and `requires`](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-state.md).

3. Add `info.ini`, which only this list reads:
   ```ini
   description=One sentence on what the mod does.
   author=Your name
   license=MIT
   homepage=https://example.com/optional
   description.ru=Optional: the sentence in another language (ja fr de it es ko zh-Hans zh-Hant ru).
   ```
   At most 399 bytes for `description`, 160 for each translation, 63 for `author`, 199 for the others.
4. Try the mod in the game, then run `python tools/build_index.py`. It checks the files, limits and texts, and rewrites the
   lists. It doesn't run the script, or read every rule as the game does.
5. Open a pull request. CI runs the same check. If the lists conflict with another pull request's, merge `main` and run the
   script again instead of editing them.

Raise the version for every change, so players see the update. Scripts run sandboxed: no file, network or OS access.
Compiled code (DLL or SO) is not accepted here.

### The mod's page

What the catalog shows of a mod, also before it is installed, comes from the `card` in `mod.json`. Everything in it is
optional:

```json
{
  "id": "weather-front",
  "card": {
    "tagline": "Storms that roll in over Primordia.",
    "points": ["Weather that builds up", "A forecast for each continent"],
    "category": "exploration",
    "tags": ["weather", "rain"],
    "cover": "pictures/cover.jpg",
    "gallery": [{"file": "pictures/storm.jpg", "caption": "A storm over the plains"}, "pictures/forecast.jpg"],
    "links": {"source": "https://example.com/weather-front"},
    "text": {"de": {"tagline": "Stürme, die über Primordia aufziehen."}}
  }
}
```

| Key | |
|---|---|
| `tagline`, `points` | one line, and up to 6 of them; 160 bytes each |
| `category` | one or a list of: battle, exploration, story, characters, gear, visuals, audio, interface, quality-of-life, cheats, online, classic, other |
| `tags` | up to 8 search words of a-z 0-9 `-`, 32 bytes each |
| `cover`, `gallery` | pictures of the mod's folder; a caption has 160 bytes, and translations in its own `text` (`{"de": "..."}`) |
| `links` | `docs`, `source` and `support`, and beside them a `video`: https links of 256 bytes |
| `author`, `hue` | the name on the card, 63 bytes; the color of a card without a cover, 0 to 359 |
| `perf`, `perf_deck` | what the mod costs on a PC and on a Steam Deck, 160 bytes each |
| `library` | `true` for code other mods build on |
| `text` | `name` (95 bytes), `tagline`, `points`, `perf`, `perf_deck` and `saves_need` in the languages above |

The mod may also hold:

| Files | |
|---|---|
| `README.md`, `CHANGELOG.md` | the page's Overview and Changelog, at most 64 KB each, 8 pictures each |
| `README.<lang>.md`, `CHANGELOG.<lang>.md` | the same in another language, such as `README.zh-Hans.md` |
| `pictures/`, `card/` | the pictures the card and these texts show, and no others. In a text, a picture is a line of its own, `![caption](pictures/storm.jpg)`; one from another site is refused |
| `collections/<id>.json` | up to 4 shelves of mods for the catalog, such as `{"format": 1, "id": "calm", "name": "Calm nights", "pitch": "...", "mods": ["weather-front"]}`, with 1 to 64 mods |
| `LICENSE` or `LICENSE.txt` | |

Limits:

| | At most |
|---|---|
| Cover | 300 KB, 1280 x 720, 16:9 |
| Gallery picture (8 of them) | 500 KB, 1920 x 1080, 16:9 |
| Other picture | 500 KB, 1920 x 1080 |
| All pictures of a mod | 4 MB |
| Picture names | lower case, `.png` or `.jpg`, 96 characters with the folder; no names Windows keeps (`aux`, `con`, `nul`) |
| `main.lua`, `mod.json` | 64 KB each; `main.lua` returns a table with the functions `init` and `shutdown` |
| Files | 48, none empty; texts with LF line endings |

This repository keeps every version of a picture forever, which is why they are smaller than what the game would take.

`romfs/` is not accepted in a hosted mod: anything made for the game's own files goes in a zip on your page, listed as below.

## Listing a linked mod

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

A zip listed by `url` must have that `romfs/` folder (or `gamefiles=no`, below), since the game unpacks only it. The
download may also be a RAR: add `archive=rar`, which keeps the entry out of `index.json`. A RAR, or a file the player
downloads from its page (below), need not have a `romfs/` folder: when the game folders (`bdat/`, `chr/`, ...) sit in a
folder of their own, the manager finds them by the player's game files. Put the layout in `notes` when it is unusual.

More optional lines:

| Line | |
|---|---|
| `category=gear,visuals` | the catalog's categories, [as above](#the-mods-page) |
| `description.ru=` and the like | the description in another language, 160 bytes |
| `needs=mod-rules` | capabilities of the game the mod needs, as in its `mod.json`'s `requires`: flag-answers, game-events, mod-rules, patch-names, row-keys, setting-flags, setting-variants, settings-pages. The mod is then only in `index-4.json` |
| `gamefiles=no` | the zip has no `romfs/`: a `mod.json` and the files of its page, nothing else. Such a mod can't bring a script |
| `pictures_from=` | whose the pictures below are, and where they allow their use here |

For pictures in the catalog add a folder `links/<id>/` with `cover.jpg` and `1.jpg` to `8.jpg` (or `.png`), with the limits
[above](#the-mods-page).

Limits: `name` at most 95 bytes, `version` 31, `description`, `url` and `page` 399, `author` 63, `homepage` and `license` 199,
`file` 200, `notes` 599, and the whole file 16 KB.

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
get both. These entries are not in `index.json`.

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
downloaded file (check that `file` is the name as the site gives it, not a renamed copy). Entries in parts are not in
`index.json`.

## License

The tooling is MIT. Each mod's license is its author's: see `info.ini` or the mod's own page.
