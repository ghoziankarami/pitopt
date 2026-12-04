# Open-Pit Gold — Gunung Kencana (`openpit_gold`)

Synthetic Au-Ag stockwork open-pit project powered by the **`04-emas-open-pit`** dataset from **Orebit Open-Pit Datasets** (`github.com/ghoziankarami/orebit-datasets`).

## Attribution & Cross-App Usage

- **Source:** `04-emas-open-pit` (`https://github.com/ghoziankarami/orebit-datasets/tree/main/04-emas-open-pit`)
- **Licence:** Creative Commons Attribution 4.0 International (**CC BY 4.0**) — credit **Orebit.id**
- **Coordinate Reference:** `EPSG:32748` (WGS 84 / UTM zone 48S), vertical datum `MSL` (metres, positive up)
- **Block Model:** `116,056` blocks (`15 × 15 × 10 m`), weathering domains `OXIDE`, `TRANS`, `FRESH`, synthetic `AU_GPT` and `AG_GPT` grades, `106,336` blocks at or below `surface_topo.dxf` (`R12 3DFACE` topography on layer `TOPOGRAPHY`)
- **Cross-App Continuity:** Co-located with `collar.csv`, `survey.csv`, `assay.csv`, and `litho.csv` in the upstream `04-emas-open-pit` dataset so the same Gunung Kencana deposit spans **Orebit GeoSuite** (drillhole QA/QC, compositing, resource estimation), **Orebit Desktop** (geological review & visualisation), and **PitOpt** (pit optimisation, scheduling, and bench/ramp design).

## Fetch & Verify Raw Data

Raw data files (`data/block_model.csv` and `data/surface_topo.dxf`) are **not committed** to Git. Fetch and SHA-256-verify them before running:

```bash
python scripts/fetch_openpit_gold.py
```

The script resolves files from `--source-dir`, a sibling `orebit-datasets-openpit/04-emas-open-pit` or `orebit-datasets/04-emas-open-pit` checkout, or GitHub raw URLs, and verifies the exact SHA-256 digests (`dcee87b2...` for `block_model.csv` and `7bd26b53...` for `surface_topo.dxf`) before placing them into `projects/openpit_gold/data/`.

## Scenarios

1. **`project.yaml` — `Domain Berlapis` (Layered-Domain Open-Pit Gold)**
   - Uses domain-dependent slope angles (`OXIDE: 35°`, `TRANS: 42°`, `FRESH: 48°`) over the unclipped pre-topography block model, producing a conservative elevation-envelope uniform bench design (`readiness.domain_angles_applied_to_uniform_benches: true`, `design.detail.enabled: false`).
2. **`uniform_detail.yaml` — `Desain Detail · Lereng Seragam 42°`**
   - Uses a uniform `42.0°` overall slope with `design.detail.enabled: true` (`anchor: floor`, `widen_floor_to_min_width: true`, `min_mining_width_m: 30.0`, 4 azimuth sectors, spiral haul ramp with `multi_part: primary_lobe`, 9% grade, 2 lanes).

Run either scenario with:

```bash
pitopt validate --config projects/openpit_gold/project.yaml
pitopt run --config projects/openpit_gold/project.yaml

pitopt validate --config projects/openpit_gold/uniform_detail.yaml
pitopt run --config projects/openpit_gold/uniform_detail.yaml
```

## Synthetic Disclaimer

This is a **deterministic synthetic teaching and verification dataset**. Geological geometry, grades, density, weathering domains, confidence classes (`Measured`/`Indicated`/`Inferred`), economic parameters, and geotechnical slope/fleet values are illustrative assumptions — **not** real mine data, **not** an operational mine design certification, and **not** compliant with JORC, KCMI, or any public resource/reserve reporting standard.
