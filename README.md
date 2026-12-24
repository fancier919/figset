# figset

Streamlined PySide6 + matplotlib desktop studio for turning Excel chart JSON exports into publication-ready figures and copying clean SVGs in one click.

## Features

- **Open multiple charts in tabs**: Open one or more Excel chart JSON or `.mplchart` files via **開く...** or drag & drop. Closing the last tab keeps the window open on the drop screen.
- **Style Recipes**: Apply consistent fonts, sizes, line/marker palettes, and axis styles while preserving data-dependent axis ranges and labels.
- **PlotArea Alignment**: Align `PlotArea` dimensions and positions across multiple charts using presets, **PlotArea固定**, real bounding-box auto margins, or **全タブの余白からPlotAreaを自動揃え** (rounded to crisp 10px multiples).
- **Axis Formatting (`10ⁿ` Superscripts)**: Configure linear/log scales, live resolved auto limits, `a×10ⁿ` tick labels, and `×10ⁿ` axis-end tags.
- **External SVG Overlays**: Embed external `.svg` logos, diagrams, or illustrations as vectors via file picker, clipboard (`Ctrl+Shift+V`), or drag & drop, with ChartArea or PlotArea anchoring and direct canvas dragging.
- **One-Click SVG Export**: Copy crisp SVG directly to the clipboard (`Ctrl+Shift+C`) for pasting into PowerPoint, Word, or vector editors.
- **Single-Instance File Opening**: Launching `figset` with file arguments forwards them to the already-running window as tabs (use `--new-window` to open a separate window).

## Install

```powershell
pip install -e .
```

## Run

```powershell
python main.py
```

Or after installing as a package:

```powershell
figset "C:\path\to\chart1.json" "C:\path\to\chart2.json"
```

## Tests

```powershell
python -u tests/test_studio_core.py -v
```

## License

`figset` is licensed under the [MIT License](LICENSE). Third-party dependencies such as PySide6 (LGPL-3.0) and matplotlib remain under their respective licenses.
