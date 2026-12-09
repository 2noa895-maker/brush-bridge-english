# Brush Bridge

**A desktop tool that moves brushes between Photoshop, Clip Studio Paint (CSP), Procreate, SAI2, Krita, GIMP and MyPaint.**
Made for artists: no command line needed. Check the brushes, pick the target app, and click "Start import".

This is an English fork of https://github.com/CanderFlower/brush-bridge that also fixes damaged `.abr` export (pattern channel slots, emoji names).

[Upstream releases (Chinese-language build)](https://github.com/CanderFlower/brush-bridge/releases/latest) · MIT License

---

## What it does

| Feature | Description |
|---|---|
| 💻 Detects apps and versions | Finds the painting apps installed on your computer, their versions, whether they are running and where brushes are saved |
| 🖌 Browses installed brushes | Reads the Photoshop brush library, CSP sub tools, SAI2 custom tools, Krita bundles and GIMP brushes, with thumbnails and search, shown as a folder tree that follows each app's own grouping (e.g. nested brush groups in PS, "tool → sub tool group" in CSP) |
| 📄 Opens external brush files | Drag `.abr` `.sut` `.brush` `.brushset` `.bundle` `.kpp` `.gbr` `.gih` `.myb` or PNG images into the window |
| 🚚 One-click import | Pick the target app and the brushes are converted and imported; where full automation isn't possible, you get clear instructions |
| 🔧 Fixes failed imports | For example, when CSP rejects an ABR v10 exported by a newer Photoshop, convert it losslessly to the widely supported v6.2 format in one click |

## Support

| App | Read installed brushes | Open files | Export files | Automatic import |
|---|---|---|---|---|
| Photoshop | ✅ Brushes.psp library (with groups) | ✅ .abr v1/v2/v6/v10 | ✅ .abr v6.2 | ✅ Sent to Photoshop to load |
| Clip Studio Paint | ✅ Sub tools | ✅ .sut | ✅ .sut | ⚠️ Experimental (CSP must be closed; automatic backup) |
| SAI2 | ✅ Custom tools | ✅ | ✅ | ✅ Writes SAI2 settings (SAI2 must be closed; automatic backup) |
| Procreate (iPad) | — Can't be detected from a computer | ✅ .brush / .brushset | ✅ .brushset | 📱 Creates a file; copy it to the iPad and tap it |
| Krita | ✅ Bundles | ✅ .bundle / .kpp | ✅ .bundle | ✅ Copied to the resource folder; restart Krita |
| GIMP | ✅ User brushes | ✅ .gbr / .gih / .vbr | ✅ .gbr | ✅ Copied to the brush folder; just refresh |
| MyPaint | ✅ User brushes | ✅ .myb v1/v2/v3 | ✅ .myb v3 / v2 | ✅ Copied to the brush folder; restart MyPaint |
| Images | — | ✅ PNG/JPG etc. as brush tips | ✅ PNG | — |

> Moving brushes within the same app (e.g. Photoshop library → .abr file → CSP) keeps the original data, with no parameters lost.
> Conversion between different apps maps tips, spacing, pressure, scatter, texture, dual brush, color dynamics, color mixing and other settings where possible;
> effects with no equivalent are reported in the result. When converting to CSP, Procreate's wet/burnt edges become the "watercolor edge",
> pressure/tilt color (hue, saturation, brightness) becomes pressure/tilt input for tip color jitter, and tilt bleed/gradation becomes tilt-controlled density.
> Custom tips, paper grain and dual brushes are generated as CSP materials at their original resolution and embedded in the .sut.

## App versions

When exporting you can choose the target app version, and the file is written in a format that version can read. The default is the most widely compatible format.

| App | Compatibility |
|---|---|
| Photoshop | Exports .abr v6.2, readable by Photoshop 7.0 and later; reads v1/v2/v6/v10 |
| Clip Studio Paint | Writes the common 2.x–5.x format by default; optional 1.x format (drops parameters 1.x doesn't know) |
| Procreate | Exports the Procreate 5+ format (Procreate 4 can't import version 5 brushes) |
| Krita | Krita 5 bundle by default; optional Krita 4 and earlier (.kpp 2.2) |
| MyPaint | v3 by default (readable by MyPaint 1.1+, GIMP 2.10+, Krita 5); optional v2 for older versions |
| SAI2 / GIMP | Each written in its common format |

> Conversion has been tested with more than 600 public brushes (ABR, SUT, Krita, MyPaint, SAI2, Procreate) from various sites and in various styles, and all of them could be read.
> The remaining differences are mostly effects the target format doesn't support, and these are reported in the result.

## Usage

1. Get the app: for the English version, run it from source or build the .exe (see below).
2. **① Pick a source**: click an app on the left, or drag brush files into the window.
3. **② Check brushes**: search, filter by group, or select all.
4. **③ Import into**: pick the target app (or "Export to file") and click **Start import**.

**FAQ**

- *CSP says the file cannot be added to the tool group palette*: drag the .abr / .sut onto the **Sub Tool** palette, not the Tool palette.
- *CSP can't read an .abr*: it is probably the v10 format from a newer Photoshop. Drag the file into the "🔧 Fix import problems" tab and click "Convert to the widely supported v6.2 format".
- *Can writing app settings directly break them?* Settings are backed up first to a `brush-bridge-backups` folder in the same directory, and the target app must be closed.
- *A Procreate brush reports that it "uses Procreate's built-in grain/shape"*: these brushes reference images from Procreate's own library, which aren't in the brush file.
  Put those images (file names like `Acrylic-Mix.jpg`, `Brush-Preset-Ink.jpg`) in the `%LOCALAPPDATA%\BrushBridge\procreate_library`
  folder (subfolders allowed) and convert again to use them. Without them, a similar procedurally generated texture is used.
  Those assets are copyrighted by Procreate and are not shipped with this project.

## Running from source / development

```bash
git clone <this fork>
cd brush-bridge
python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"
brush-bridge            # GUI
brush-bridge-cli apps   # CLI: detect apps
python -m pytest        # tests
python scripts/build_exe.py   # build dist/BrushBridge.exe
```

Architecture: `brush_bridge/core/model.py` defines an app-independent brush model; `formats/` has one codec per file format and `apps/` one adapter per app (detect, list, install). Adding an app only takes one plugin file. Reverse-engineering notes for each format are in [docs/formats](docs/formats).

Issues with brush files that fail to import are welcome (please make sure you have the right to share them).

## License

MIT. This repository contains no commercial brushes; the public brushes used in tests are downloaded at test time. See [docs/THIRD_PARTY.md](docs/THIRD_PARTY.md) for sources and licenses.
Photoshop, Clip Studio Paint, Procreate, PaintTool SAI, Krita, GIMP and MyPaint are trademarks of their respective owners; this project is not affiliated with them.
