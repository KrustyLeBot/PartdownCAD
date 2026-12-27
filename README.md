# Partdown CAD

[![Tests](https://github.com/KrustyLeBot/PartdownCAD/actions/workflows/tests.yml/badge.svg)](https://github.com/KrustyLeBot/PartdownCAD/actions/workflows/tests.yml)

A visual editor for **Partdown**, the text-based CAD format that Claude writes (`.part`, `.asm`, `.test`). Open the files, change them with the mouse like in any parametric CAD program, save, and hand them back to Claude: they are still the same readable text, with their parameters, names and comments.

It is an extension for [FreeCAD](https://www.freecad.org), delivered as a ready-to-run Windows archive.

![A part with a boss extruded from a circle drawn on its top face](docs/part.jpg)

## Download and run

1. Get `PartdownCAD-…-Windows-x86_64.7z` from the [latest release](https://github.com/KrustyLeBot/PartdownCAD/releases/latest).
2. Unpack it anywhere (Windows 11 opens `.7z` files; otherwise use [7-Zip](https://www.7-zip.org)).
3. Double-click `bin\freecad.exe`.

Nothing to install, and nothing to move: FreeCAD is inside, with the extension in place. Its settings stay apart from any FreeCAD you already have. The program is not signed, so Windows may ask for a confirmation the first time.

Then click **Open a folder…** and pick the folder with your files, or try [`examples/bracket`](examples/bracket). The interface is in English or French, following your system.

## What you can do

- **Parts**: sketch on a plane or on a face, extrude, cut, revolve, drill, fillet, chamfer, shell, add ribs and patterns, change parameters and materials.
- **Assemblies**: insert parts, mate two faces, add moving joints, drag the joints, list the parts, look for collisions along a movement.
- **Stress tests**: solve a `.test` file and see the stresses on the part. When a dimension changes, the tests that depend on it are flagged as out of date, with the reason.
- **Scenes**: play a `.tab` file's scenes in the 3D view, with its sliders and buttons: motors move, things stretch, break or fade as the file's own formulas say.
- **Exports**: STEP and STL, for one part or a whole assembly.
- **Text**: the source is always one tab away, and edits there show in 3D.

| Sketch on a face | Stress test |
|---|---|
| ![Sketch editor](docs/sketch.jpg) | ![Stress result](docs/stress.jpg) |

## Working with Claude

The text file is the only source: there is no hidden project file. An edit rewrites only the lines it concerns. This is what drawing a circle on the top face and extruding it adds:

```
  sketch sketch_2 on plate.top {
    circle1 = circle(d: 20 mm, center: [20 mm, 0])
  }
  extrusion = extrude(sketch_2, 15 mm)
```

So the loop is: ask Claude for a design, save its files in a folder, adjust them here, give the folder back.

## Limits

This is a young, independent reimplementation of the format, built by comparing with real files. Rebuilt shapes can differ from the original tool on unusual features. Known gaps:

- Not supported: `sculpt`, lattices (`cut(where:)`), STL files inside a part or an assembly, `import(named:)`, mirrored subassemblies.
- Approximate: lofts with guides, sweeps that change shape along the way, text that names no font.
- Read and kept in the file, but without effect: `physics`, `arm`, tolerances and datums, and the checks on wall thickness, overhangs and bolts.
- `.test` files can be adjusted and solved, not created from scratch. Scenes in `.tab` files follow the file's formulas only: weight, contacts, liquids and ready-made objects are not simulated, and other `.tab` files are shown as text.
- The stress solver is linear and static: no fatigue, impact or plasticity. **Its results help to compare designs; they don't certify a part that people's safety depends on.**

Anything the program can't read is reported in the Messages panel with its line, never dropped silently from the file.

## Development

`PartdownCAD/partdown` reads and edits the language and builds the shapes; `PartdownCAD/partdown_ui` is the interface. To work on it, link `PartdownCAD` into the `Mod` folder of FreeCAD 26.3 or later.

```
<FreeCAD's python> tests/run.py        # tests
freecad tests/ui_smoke.py              # drives the real window, saves screenshots
python scripts/build_release.py        # makes the Windows archive (needs 7-Zip)
```

Every push is tested on Linux and on Windows, there with the very archive users get. Each run takes the latest stable FreeCAD. To make a release, change the version in `PartdownCAD/package.xml`: it is published once all the tests pass.

To add a language, copy `PartdownCAD/resources/translations/fr.json` and translate its right-hand side.

## License

LGPL-2.1-or-later, like FreeCAD. The archive also contains Gmsh and CalculiX (GPL), run as separate programs; the source code of all three is attached to each release.

Partdown CAD is an independent project, neither made nor endorsed by the FreeCAD project or by Anthropic.
