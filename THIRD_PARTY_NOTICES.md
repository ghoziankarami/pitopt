# Third-party notices

The AGPL-3.0 licence covers PitOpt original code and public documentation. It does
not replace the licenses of dependencies, fonts or benchmark data.

## Bundled assets

- `pitopt/ui/static/fonts/*.woff2`: IBM Plex, Copyright 2017 IBM Corp.,
  Reserved Font Name Plex, SIL Open Font License 1.1. The complete upstream
  license accompanies the fonts in `pitopt/ui/static/fonts/OFL.txt`.
  Source: https://github.com/IBM/plex . Font files retain their own license.
- `benchmarks/minelib_zuck_small/*.blocks` and `*.prec`: MineLib data,
  CC BY-SA 3.0 Unported. Attribution, source and modifications are documented
  in that directory's README. https://minelib.org/v1/ . This dataset is a
  separate work; adapting or redistributing it requires its attribution and
  share-alike terms. It is not included in the Python wheel.
- `scripts/fetch_tutorial_data.py` (downloads on demand into
  `projects/tutorial_marvin/`, not committed to Git or bundled in the wheel):
  fetches the MineLib `marvin` Cu-Au instance (`marvin.blocks`, 53,271 blocks),
  CC BY-SA 3.0 Unported. Authors: Daniel Espinoza, Marcos Goycoolea, Eduardo
  Moreno, and Alexandra N. Newman (2013), *"MineLib: A Library of Open Pit Mining
  Problems"*, Annals of Operations Research 206(1), 91-114,
  DOI 10.1007/s10479-012-1258-3. Source: https://minelib.org/v1/marvin.xhtml .
- `scripts/fetch_openpit_gold.py` and `pitopt/io/datasets.py` (resolve on demand into
  `projects/openpit_gold/data/` and `projects/openpit_nickel/data/`, not committed to Git
  or bundled in the wheel):
  fetches the synthetic **Gunung Kencana** Au-Ag open-pit dataset
  (`04-emas-open-pit`: `block_model.csv`, 116,056 blocks, and
  `surface_topo.dxf`) and the synthetic **Nickel Laterite** Ni-Co open-pit dataset
  (`05-nikel-laterit-open-pit`: `block_model.csv`, and `surface_topo.dxf`),
  Creative Commons Attribution 4.0 International (CC BY 4.0), credit **Orebit.id**.
  Source: https://github.com/ghoziankarami/orebit-datasets .
- Generated tin/porphyry fixtures were authored for PitOpt; they represent
  synthetic deposits, not customer resource models.

## Vendored JavaScript

- Three.js r149 (`pitopt/ui/static/vendor/three.min.js`, unmodified release build):
  MIT, Copyright 2010-2023 Three.js Authors. SHA-256
  `8a5f7249903b54d30f79f708699d2fed2d6a1d0741a4cd41377d1f01bb5a2271`.
  The licence notice in the file header must remain intact.

## Installed dependencies (not vendored)

NetworkX: BSD-3-Clause; NumPy/SciPy/pandas: BSD-style licenses; PyYAML,
ezdxf, XlsxWriter, openpyxl and Plotly: MIT; Shapely: BSD-3-Clause;
Matplotlib: its PSF-based license; ReportLab: BSD-style; Pillow: HPND.
These packages may include additional bundled components and notices.
Preserve their installed license files when shipping binaries or containers.
Plotly's installed JavaScript bundle is served from the installed package;
its bundled notices must remain intact. Optional MCP SDK uses its own MIT
license; audit an actual frozen deployment when distributing it.

The historical `pseudoflow` package is explicitly noncommercial and not
open-source. It is removed from public-release dependencies and code. The
public solver is NetworkX preflow-push; no pseudoflow implementation is copied.

This inventory identifies known notices; it is not a legal warranty or a
claim of clearance of patents, ownership or contract obligations.
