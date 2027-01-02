# XCX Recomp mods

The mod library for [XCX Recomp](https://github.com/jmars125/xcx-recomp). The game's mod manager (F1 > Mods) and XCX Setup read
this repository's lists, so players install, update, turn on, turn off and remove mods with a click.

Making a mod, or thinking about it? Questions and works in progress are welcome in #mod-dev on
[our Discord](https://discord.gg/AHdrBzVWJs).

Two kinds of entry:

- **Hosted mods** (`mods/<id>/`): scripts that run sandboxed inside the game, and mods made of settings and rules alone.
  Their files are in this repository. One that also changes the game's own files brings small patches of them, or a zip on its
  author's page.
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
  script, with a `.wasm`, `text/`, `tutorial/`, `art/`, `romfs/` or game files, or with settings or rules in its `mod.json`. `python tools/build_index.py --entries` names these.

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
   | `mod.json` that names `main.wasm` as its `"script"`, its `"draw"` or the `"screen"` of its `"menu"`, `main.wasm` and its source | a mod with a [WebAssembly module](#a-webassembly-module) |
   | `mod.json` | a mod of settings, rules, flags, [features of the game](#features-of-the-game) or collections, without a script |
   | `mod.json` and `romfs/`, with or without a script | a mod with [patches of the game's files](#patches-of-the-games-files) |

   Without a `mod.ini`, `mod.json` needs a `version` of three numbers, like `"1.0.0"`. The formats are in xcx-recomp's docs:
   [Lua mods](https://github.com/jmars125/xcx-recomp/blob/master/docs/lua-mods.md),
   [settings](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-settings.md),
   [rules](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-logic.md),
   [flags and `requires`](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-state.md).

3. Add `info.ini`, which only this list reads:
   ```ini
   description=One sentence on what the mod does.
   author=Your name
   owner=your-github-account
   license=MIT
   homepage=https://example.com/optional
   description.de=Optional: the sentence in another language (ja fr de it es ko nl pt zh-Hans zh-Hant).
   ```
   At most 399 bytes for `description`, 160 for each translation, 63 for `author`, 199 for the others.
   `owner` is explained [below](#who-may-change-a-mod).
4. Try the mod in the game. If you have Python 3.12 or newer, run `python tools/build_index.py --entries`: it checks the files, limits
   and texts. It doesn't run the script, or read every rule as the game does.
   Save texts with LF line endings, as GitHub's own editor does.
5. Open a pull request with the mod's folder alone. CI runs the same check, and asks for `owner=`. **Leave `index.json`, `index-3.json` and `index-4.json` out**: a
   maintainer adds them [just before the merge](#merging-a-pull-request), as a commit on your branch.

Raise the version for every change, so players see the update. Scripts run sandboxed: no file, network or OS access.
Native code (DLL or SO) is not accepted here.

### A WebAssembly module

A script, a box drawn on the field, or a page in the game's menu can be a `.wasm` file made from C or another language. The game makes a library of
it on each player's PC, so the package has the `.wasm` and never a DLL or SO. The game's `docs/wasm-mods.md` says what a
module can do and how to build one.

A script in Lua can be read in a review, and a `.wasm` can't. So a mod with one also has:

- **Its source**: in `src/`, as texts in UTF-8, or, when it is larger, behind a link to one commit: `source=` in `info.ini`,
  such as `https://github.com/you/mod/tree/<40 digits>` (also gitlab.com and codeberg.org). A link to a branch or tag is
  refused, since what it shows can change. Players don't download `src/`. Its file and folder names are of A-Z a-z 0-9 `_` `-`
  `.` and don't start with a dot.
- **How it is built**: `build=` in `info.ini`, with the compiler, its version and the command that makes the file, in one line
  of at most 600 bytes. Build without debug information, which holds the name of your folder, so that others get the same file:
  `-Wl,--strip-all` in C, `-C strip=symbols` in Rust.
- Give the memory a largest size, which the game asks for: `-Wl,--max-memory=131072` in C, `-C link-arg=-zstack-size=8192 -C link-arg=--max-memory=1048576` in Rust.

```ini
description=Counts what you defeat, and says so at every tenth.
author=Your name
owner=your-github-account
license=MIT
build=clang 23.1.4: clang --target=wasm32 -O2 -nostdlib -ffreestanding -I <xcx-recomp>/tools/wasm_mod -Wl,--no-entry,--strip-all,-z,stack-size=8192,--max-memory=131072 src/main.c -o main.wasm
```

`mod.json` says in `"requires"` what the module needs of the game, so that one without it leaves the mod out: `wasm-mods` for a
`"script"`, `wasm-draw` for a `"draw"`, `mod-screens` for a `"menu"`. It has no `author` (that is in `info.ini`), and no `mod.ini` stands
beside it. A mod has one script: `main.lua` or a `.wasm`.
Before you open the pull request, try the mod in the game. That also shows what the check here doesn't look at, such as the
module's code itself.

**In review** the source and the `build=` line are read first. Then the module is built again, in a container or virtual machine
that is thrown away, since the line and the files it uses are a stranger's. The result is compared with the `.wasm` of the pull
request, byte for byte. A commit behind `source=` has to be one of that repository: GitHub also shows those of its forks there, with a
note.

Such a mod is only in `index-4.json`, with `"install": 2`. A game or XCX Setup that can't use a `.wasm` shows it as a mod for
a newer version and doesn't download it. None is listed before a release that runs these mods is out.

### Words and a tutorial in the game

A mod without a `mod.ini` may bring the words it shows in the game and a tutorial in the game's tip window. The formats are in xcx-recomp's docs:
[texts](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-folders.md#texts),
[tutorials](https://github.com/jmars125/xcx-recomp/blob/master/docs/tutorials.md#from-any-mod).

- `text/en.json` and one file for each other language of the game's own screens (ja fr de it es ko zh-Hans zh-Hant). Each text has to be
  in English; the others are translations of those.
- `text/words.json` says where words of the game's own are, so that no text of the game is in here.
- `tutorial/<name>.jpg`, the pictures of the tutorial in `mod.json`: baseline JPEGs of 704 x 400. `"requires": ["mod-tutorials"]` leaves the
  mod out of a game without tutorials.

A mod with these has `"install": 2` too.

### Features of the game

Some mods turn on something the game's own code can do, and bring its page, settings, texts and artwork. Such a `mod.json` names it:

| Key | |
|---|---|
| `features` | one or more of: `battle-spoils`, `creator-facial-hair`, `creator-hairstyles`, `enemy-index-stages`, `feats`, `positioning`, `stack-size`, `target-lines`. Each `creator-` one also needs its own name in `"requires"` |
| `build` | files the game makes from the player's own copy: `facial-hair`. It needs `"requires": ["mod-builds"]` ([docs](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-builds.md)) |
| `positions` | `back` and `side`, the numbers of arts that are done from there ([docs](https://github.com/jmars125/xcx-recomp/blob/master/docs/squad-positioning.md)) |

A name is taken here once the game's code has it. `art/` holds the artwork, `.png` or `.jpg`, with the limits of
[other pictures](#the-mods-page) and names in lower case; no folder in it is named `romfs`.

A mod with `features` or `art/` has no `mod.ini` and no zip, and is only in `index-4.json`, with `"install": 4`. An older version shows it as a
mod for a newer one and downloads nothing. None is listed before a release that installs these is out.

### Patches of the game's files

A mod may change the game's files from here, as long as **nothing of the game's is in the repository**: no whole file, no whole table, and
none of the game's rows or texts copied out. `romfs/` holds only:

| Files | |
|---|---|
| `romfs/bdat/<file>/<table>.json`, or `romfs/bdat/us/<file>/<table>.json` for one with the game's English texts (`jp`, `fr`, `ge`, `it`, `sp`, `kr`, `cn`, `tw`) | [a table of only some rows](https://github.com/jmars125/xcx-recomp/blob/master/docs/bdat-merge.md#tables-of-only-some-rows), with `"patch": true`: the rows the mod adds, and of those it changes only the cells it changes. A new row like one of the game's says `"$like"` and copies nothing |
| `romfs/gimmick/<zone>/arrangement_enemypopdata/<name>.json` | [groups of enemies](https://github.com/jmars125/xcx-recomp/blob/master/docs/placement-files.md#records-as-json), each with the `"like"` of one of the game's |
| `romfs/<path>.xpatch` | [a file patch](https://github.com/jmars125/xcx-recomp/blob/master/docs/file-patches.md), made by `tools/file_patch.py` of xcx-recomp; not of a table |

- Parts of a name are of A-Z a-z 0-9 `_` `.` `-`, with no dot at either end. Nothing is below `romfs/mod/`.
- At most 64 KB a file and 256 KB together.
- A new row leaves out its key: it has a `"$name"`, or a `"$key"` when nothing points at it. In a table of labels it gives its label and no `"$key"`
  ([docs](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-ids.md#row-keys)). The game leaves out a mod that writes the key by hand.
- Name what the files use in `"requires"`: `row-like` for `"$like"`, `row-keys` for `"$key"`, `"$of"` and for `"$name"` in a table with keys, `row-remove` for `"$remove"`, `patch-names` for a name in a file patch.
- `mod.json` and no `mod.ini`; a script is welcome. No zip: a mod whose files don't fit these goes the way below.

**In review** a person looks for text and numbers of the game's, since a check can't tell them from yours. `python tools/build_index.py --entries`
prints a count for it: files, rows, columns, texts, and how many rows may change one of the game's. A file patch is checked against the
reviewer's own copy of the game with `tools/file_patch.py check`.

Such a mod has `"install": 4` too.

### A script and game files

One mod can have a script (Lua or a `.wasm`), a drawing or a page, and files that take the place of the game's own. The two parts come from two places:

- **The program is here**, in `mods/<id>/`, where a review reads it: `mod.json`, the script, the page, texts and pictures.
- **The game files stay on your own page**, such as GameBanana, in a zip with a `romfs/` folder. This repository never holds them.

`info.ini` names the zip, with three lines that go together, and the page it is on:

```ini
homepage=https://gamebanana.com/mods/123456
url=https://gamebanana.com/dl/1234567
sha256=SHA-256 of the zip, lowercase
size=Size of the zip in bytes
```

`python tools/mod_zip.py your.zip` prints the last two lines, and lists what an install takes from the zip.

- The game takes `romfs/` and, from the same folder, `minimap/`, `mapscreen/`, `collectopedia/`, `variants/` and `art/`. **It leaves out
  everything else, a script too**: what runs is what is here. So the zip may be the whole mod, as players install it by hand.
- One `romfs/` folder, with at least one file. A plain zip of at most 1 GB: no RAR, no Zip64, no password, compressed with "deflate" or not at all, names with accents marked as UTF-8 (in 7-Zip the parameter `cu=on`).
- An address that gives the file at once. A mod that can only be downloaded from its page, or in parts, can't be listed this way.
- `mod.json` and no `mod.ini`. It may have [`"variants"`](https://github.com/jmars125/xcx-recomp/blob/master/docs/mod-settings.md#variants).
- With each new zip, change `url`, `sha256`, `size` **and the version**. If the file behind `url` changes, installs stop until the entry follows.

**In review** `python tools/mod_zip.py <id>` (with the pull request checked out, after `git checkout origin/main -- tools`: its own tools are not reviewed yet) downloads the zip, compares it with `info.ini` and lists what is taken and what is left out. It
unpacks nothing to disk and runs nothing.

Such a mod is only in `index-4.json`, with `"install": 3` and the zip's address, hash and size as `"zip"`. An older version shows it as a mod for a newer
one and downloads nothing. None is listed before a release that installs these is out.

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
| `category` | one or a list of: battle, exploration, story, characters, gear, visuals, audio, interface, quality-of-life, cheats, online, classic, progress, content, other |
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
| `text/`, `tutorial/` | what the mod says in the game, [as above](#words-and-a-tutorial-in-the-game) |
| `art/`, `romfs/` | [artwork](#features-of-the-game) and [patches of the game's files](#patches-of-the-games-files) |
| `src/` | the source of a `.wasm`, [as above](#a-webassembly-module) |

Limits:

| | At most |
|---|---|
| Cover | 300 KB, 1280 x 720, 16:9 |
| Gallery picture (8 of them) | 500 KB, 1920 x 1080, 16:9 |
| Other picture | 500 KB, 1920 x 1080 |
| All pictures of a mod | 4 MB |
| Picture names | lower case, `.png` or `.jpg`, 96 characters with the folder; no names Windows keeps (`aux`, `con`, `nul`) |
| `main.lua`, `mod.json` | 64 KB each; `main.lua` returns a table with the functions `init` and `shutdown` |
| A `.wasm` | 1 MB, with at most 256 KB of code and 32 KB in one function; a memory with a largest size, 1 MB at most; 1,000 functions, 256 types and globals; no exports but those the game calls, taking and giving what the game's do; a name of a-z 0-9 `_` `-`, 58 characters before the ending |
| A file of `text/` | 256 KB, 1,024 texts of 2,046 bytes with their words filled in; 256 words in `words.json` |
| A tutorial | 8 pages of 3 lines and 511 bytes; pictures of 500 KB, 704 x 400, with a path of 79 characters |
| `src/` | 32 files, 256 KB together |
| Files | 64 besides `src/`, none empty; texts with LF line endings |

This repository keeps every version of a picture forever, which is why they are smaller than what the game would take.

Whole files made for the game, such as models and textures, are not accepted here: they go in a zip on your page, [beside a script](#a-script-and-game-files) or listed as below.

## Listing a linked mod

Game-file mods use the Switch release's layout: a zip with a `romfs/` folder (`romfs/chr/np/np009001.wimdo`), or
`romfs/mod/` for mods made for the XCXDE mod loader. Files in `exefs/` are Switch code and are not used.

Add `links/<id>.ini` (the file name is the id: a-z first, then a-z 0-9 . _ -, at most 64, not ending in a dot):

```ini
name=Potato Tatsu
version=1
description=One sentence on what the mod does.
author=The author's name, as on their page
owner=your-github-account
license=Optional
homepage=https://gamebanana.com/mods/651545
url=https://gamebanana.com/dl/1619737
sha256=SHA-256 of the zip, lowercase
size=Size of the zip in bytes, at most 1 GB
notes=Optional: what players should know, such as "restart after turning it on"
```

When the author uploads a new zip, update `url`, `sha256`, `size` and `version`. List a mod only if its author allows
it to be shared or linked, and credit them as on their page. Open a pull request with this file and its pictures alone, without the
three lists, as [above](#adding-a-hosted-mod).

A zip listed by `url` must have that `romfs/` folder (or `gamefiles=no`, below), since the game unpacks only it. The
download may also be a RAR: add `archive=rar`, which keeps the entry out of `index.json`. A RAR, or a file the player
downloads from its page (below), need not have a `romfs/` folder: when the game folders (`bdat/`, `chr/`, ...) sit in a
folder of their own, the manager finds them by the player's game files. Put the layout in `notes` when it is unusual.

More optional lines:

| Line | |
|---|---|
| `category=gear,visuals` | the catalog's categories, [as above](#the-mods-page) |
| `description.de=` and the like | the description in another language, 160 bytes |
| `point.1=` to `point.6=` | the Overview of the mod's page in the catalog: one fact a line, 160 bytes each. Write it in your own words; the author's text needs their OK |
| `point.1.zh-Hans=` and the like | the same line in another language: all of them, or none |
| `needs=mod-rules` | capabilities of the game the mod needs, as in its `mod.json`'s `requires`: answer-chest-bonus, ask-chest-bonus, chest-events, creator-facial-hair, creator-hairstyles, flag-answers, game-events, mod-builds, mod-rules, mod-tutorials, patch-names, row-keys, row-like, row-remove, setting-flags, setting-variants, settings-pages. The mod is then only in `index-4.json`. Not wasm-mods, wasm-draw or mod-screens: a mod with a `.wasm` is hosted here |
| `saves_need=none` | saves keep working without the mod: its card says **Save safe**. Only when that is known, not guessed |
| `coop=never` | the mod isn't for co-op: its page in the catalog says so, and the game keeps it out of co-op rooms |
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
page=https://www.nexusmods.com/xenobladechroniclesx/mods/10?tab=files&file_id=18
file=probe tweak-10-1-0-1745514623.rar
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
part.probe.name=Probe tweak
part.probe.description=Optional: what this file has
part.probe.page=https://www.nexusmods.com/xenobladechroniclesx/mods/10?tab=files&file_id=18
part.probe.file=probe tweak-10-1-0-1745514623.rar
part.probe.sha256=SHA-256 of that file, lowercase
part.probe.size=Its size in bytes
part.full.includes=probe,treasure-sensor
```

A part of a `download=manual` entry has `page` and `file`, a part of any other entry `url`. `includes` names the
other parts this one already contains, so the manager can warn when both are on; a part can't contain itself,
directly or through others, and no two parts may have the same SHA-256. A part's mod id may not be the id of
another entry. The manager installs each part the player picks as a mod of its own, `<id>.<part id>`, grouped under the
entry, and matches the files the player picks to parts by SHA-256. For a `download=manual`
part, `python tools/build_index.py --part ID FILE` prints its `file`, `sha256` and `size` lines from the
downloaded file (check that `file` is the name as the site gives it, not a renamed copy). Entries in parts are not in
`index.json`.

## Who may change a mod

`owner=` in `info.ini` or `links/<id>.ini` names the GitHub accounts that may change or withdraw the mod, up to 8, separated by commas and
without `@`. A new mod needs it. For a linked mod that is whoever keeps the entry up to date; `author=` stays its author's name.

The check of a pull request compares its account with the `owner=` that `main` has, not with the pull request's own. Anyone may send a fix
for a mod that isn't theirs: the check then leaves it to a maintainer, who asks the owner. An owner may hand the mod on by changing the line. If you rename your account, send the new name: somebody else can
take the old one.

## Merging a pull request

Players download the lists and the mods' files from `main`, so a merge is a release, and both have to get there in the same one. Merged without its
lists, an updated mod can't be installed until they follow. For a maintainer:

1. Read what the check says. It runs `main`'s tools on the pull request's files, and runs nothing of the pull request. A red **for a maintainer
   to decide** isn't an error of the author's. Its warnings say what to look at:
   - somebody changes a mod who isn't its owner, or `main` has no `owner=` for it yet
   - a new mod names another owner than its sender, or has an id that could be that of another mod's part
   - a mod leaves without a record, or a record is undone or names a mod that isn't listed
   - a file is none of a mod's
   - the check itself is changed (`tools/`, `.github/`, `.gitattributes`). Read that as code, and trust no green mark: it can add its own.
     Lists that aren't what `main`'s tools make are named too.

   The job **tools** of an author's first pull request may wait for **Approve and run**. Look at what the pull request changes in `tools/` and `.github/`
   before you click it: for a mod, nothing.
2. Review the mod, and copy the full number of the commit you reviewed.
3. In an up-to-date checkout of `main`, run `python tools/pull_request.py lists <number> <commit>`, and again with `--push`. When there was something to
   decide, and you have, add `--decided`. It adds one commit to the pull request, with `main` and the lists, or puts that on a branch of this repository when the fork takes
   no push. It needs [`gh`](https://cli.github.com), and prints the command for the merge.
4. Merge when the check is called **lists ready**. If something else was merged in the meantime, do step 3 again, with the number of the commit it made. For a
   branch of this repository that is still the author's commit.

Use a merge commit, not a squash or a rebase. The command leaves a pull request that changes the check alone. Its author merges `main` into it, runs its own
`python tools/build_index.py` and commits the lists. If its tools write other lists and its author has no role here, it is never called **lists ready**: somebody who
has one reviews it, and opens a pull request of their own with its commits. The mods that need the change come in a later one, since `main`'s tools can't check them yet.

## Withdrawing a mod

A mod that has to leave the library gets a record in `withdrawn/`, so that it can be told apart from a mod that was
never listed, and those who have it can be told why. `index-4.json` carries the records as `"withdrawn"`; the older
lists don't.

| `reason` | When | Who asks |
|---|---|---|
| `author` | The author wants it gone | the author, by a pull request or issue from their account |
| `broken` | It crashes, hangs or no longer works | anyone reports it; the maintainer confirms |
| `saves` | It damages saves | the same |
| `unsafe` | It does something it doesn't say it does | the same; acted on at once |
| `rights` | It was not the uploader's to share | the rights holder; the maintainer checks |

Taste, age or a better mod are no reason. The maintainer merges every record.

The record is `withdrawn/<id>.ini`, named after the id the mod installs as; for one part of a mod in parts,
`withdrawn/<id>.<part>.ini`:

```ini
name=Example Mod
date=2000-12-31
reason=broken
versions=1.2.0,1.2.1
note=Freezes when a second player joins.
note.de=Optional: the note in another language, with the codes of description.<lang>.
```

| Line | |
|---|---|
| `name` | the mod's name, for whoever reads the record; at most 95 bytes |
| `date` | the day of the record |
| `reason` | one of the five above |
| `versions` | the withdrawn versions, exactly as they were listed, separated by commas. Left out, the whole mod is withdrawn |
| `part` | in a part's record, the part's id: `part=<part>`. Without it, dots in the name are part of the mod's id |
| `note` | optional: one line of your own words, at most 160 bytes, with no text of the game. Translations need the English one |

- **A whole mod:** delete its `mods/<id>/` or `links/<id>.ini` (and pictures) and add the record. The id can't be
  listed again while the record is there, and no listed mod may require it, no collection name it.
- **Some versions:** the mod stays listed at a higher version, and the record names the bad ones. Don't go back to a lower
  number: an installed copy may not be offered it.
- **Prefer the second for `unsafe`, `saves` and bad `broken` cases** of a hosted mod: publish a higher version with the
  last good content, or a script that does nothing, and withdraw the bad versions. Installed copies that update can
  then move to it; a mod that is only removed stays as it is on a PC that has it.
- **Undoing it:** delete the record, and restore the entry, in a pull request.

The lists are added [just before the merge](#merging-a-pull-request). A record has at most 4 KB, and the library at most 256 records; each id has one
record, with one reason and date for all its versions. The check can't know what was listed before, so in review,
compare the record's id, part and versions with the list's history: a typo matches no installed mod. Where a part's own
record and its entry's both match, the part's counts.

## License

The tooling is MIT. Each mod's license is its author's: see `info.ini` or the mod's own page.
