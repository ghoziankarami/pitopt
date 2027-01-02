# Changelog

Notable changes to PitOpt. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.2.1] - 2027-01-02

Recalculate saved projects that use mixed-grade reblocking, volumetric units,
rectangular blocks or density-based cutoffs. Their results can change.

### Added
- Import a GeoSuite audit CSV from Workspace or Quick Pit, with the same checks as MCP.
- Open a GeoSuite Desktop handoff directly, whether PitOpt is running or closed.
- Reuse a local project profile for prices, costs and slopes after you confirm it.

### Changed
- Units, currency and period length follow the project on screen and in CSV, Excel, PDF and MCP results.
- The schedule shows actual capacity, target mine life and the NPV of the selected plan.
- Schedule and sensitivity use the same horizon, with a warning when blocks remain unscheduled.
- Reports explain the difference between the shell, the stepped raster and the design with a ramp.

### Fixed
- Reblocking conserves contained product for blocks with mixed grades.
- Cutoff grades use the correct density and costs.
- Plant feed volume is kept separate from mined volume.
- Slope checks and schedules handle rectangular cells.
- The pit optimum is preserved when block values are rounded.
- Minimal exports use the same block and pushback assignment as full exports.
- A failed run no longer replaces the last completed result.
- MCP tools return the reason for an error, warnings, the selected shell, NPV and the version.

## [1.2.0] - 2026-12-18

### Added
- `GET /api/blocks3d`: block indices plus one attribute, for the block-model layer.
- MCP tool `create_project_from_geosuite_csv`: a GeoSuite Resource CSV becomes a loaded project without editing YAML. Missing prices, costs, recoveries, slope, capacity, discount rate or density are returned as questions, never filled in.
- MCP tool `get_pit_images`: pushback section and plan as PNG images in the chat.
- `block_model.density_known: false` for kg/m3 and g/m3 grades with costs per m3. No rock density is needed and no rock tonnage is given.

### Changed
- **3D Studio on `#/3d`:** the 3D view now runs on Three.js with the layer tree, slices, section corridor, plan view, labels, legend, camera presets, PNG capture and full screen of the GeoSuite 3D Studio. Layers: topography, final pit, pushbacks, end-of-period surfaces and, new in 3D, the block model coloured by any attribute. The two-point 1:1 section below it is unchanged. The quick-estimate preview and the HTML export still use Plotly.
- **Detailed-design viewer on `#/d-generate`:** uses the same 3D Studio engine. Bench faces and berms are drawn as solid surfaces, the ramp at its design width, with an optional topography layer, camera presets, hover coordinates, PNG capture and full screen. Benches still stream in while the design is computed.
- Runs with kg/m3 or g/m3 grades report rock, ore, waste and strip ratio in m3 in the console report, review plot and MCP answers.
- Section and plan figures draw blocks at their real size instead of as small dots.

### Desktop
- Return PNG charts and explicitly confirmed PDF reports through desktop MCP.
- Preserve the selected shell highlight and bar colours in exported charts.
- Use the Field Teal icon and require notarization before publishing macOS binaries.

## [1.1.0] - 2026-12-05

### Changed
- Licence: source published from 2026-11-22 is AGPL-3.0-only (releases up to v0.4.0 stay MIT). Added NOTICE, TRADEMARKS.md, SPDX headers and a Developer Certificate of Origin sign-off for contributions.

### Added
- **JORC / KCMI / SNI 4726 Mineral Reserve Statement & CP Audit Reconciliation (`WP-32`, `WP-33`):** Proved / Probable / Total / In-Pit Inferred Waste reserve tables (shell, LoM schedule with optional `lom_limit_periods`, and practical design), Resource-to-Reserve Conversion Waterfall, Resources Exclusive of Reserves, footprint area (`ha`), optional `downgrade_measured_to_probable`, multi-stage recovery chain (`mining_recovery` × `washing_recovery` × `domain_recovery`), per-product `grade_basis`, `mining_mode` (`selective` / `total_mining`) with Dual Cut-Offs (Marginal & Breakeven), and Bab VII financial metrics (`currency`, `capex`, `npv_after_capex`, `irr`, `payback_years`) exported to Excel, PDF, JSON, UI Summary, and MCP.
- **Layered Domain Detailed Design, Azimuth Sectors & Large-Scale Solver Safety (`WP-34`):** Elevation-stratified domain IRA/berm validation in `design_detail`, `SlopeConfig.sector_angles` azimuth support in `precedence.py`/`verify.py`, and component-wise `int32` overflow & quantization guard in `scipy_dinic` with automatic `preflow_push` fallback.
- **GeoSuite-Parity AI Chat & Unified Orebit MCP (`WP-36`, `WP-37`):** 1-Click OpenRouter Free PKCE S256, multi-turn memory, image/CSV/DXF upload, inline plot PNG rendering (`plot.capture`, `plot.custom`), active UI commands (`window.OrebitCommands`), opt-in loopback Desktop MCP server (`pitopt/ui/mcp_controller.py`, `127.0.0.1:<port>/mcp`, Bearer token, off by default), and cross-app MCP/command parity with `Orebit GeoAtlas`.
- **Workspace Hub, 5-Step Offline Tutorial, 1-Click Orebit Datasets & Native Desktop Packaging (`WP-35`, `WP-38`, `WP-39`, `WP-40`):** Dedicated `#/workspace` hub separating user projects from SHA-256 verified sample datasets (`openpit_gold`, `openpit_nickel`), offline 5-step guided reserve tutorial, `pywebview` native desktop window, and standalone macOS `.dmg` / Windows Inno Setup `Setup.exe` builders.
- Input/result provenance, explicit shell-versus-bench readiness warnings, tested Python 3.12 dependencies and reproducible acceptance handover.
- Public demo: every action that needs a local install opens a "Use your own
  data" page with install steps instead of an error message.
- Phone layout for the web UI.
- Community files: code of conduct, issue and pull-request templates, citation file.

### Fixed
- Reject invalid/missing block values; preserve literal categories and source-row identities.
- Correct volumetric metal units and enforce whole-block scheduling capacity and cash timing.
- Detect stale results after input/parameter/engine changes and require reruns for derived exports.
- Bind asynchronous jobs, confirmations and design responses to their project/scenario context.
- Save scenarios and promote run outputs atomically; retain previous files after failures.
- Invalidate cached designs when optimisation results change; repair interrupted installations in place.
- The launcher now finds Python 3.10+ and explains clearly when only an older
  Python is installed, instead of failing inside pip.
- An interrupted first install no longer leaves a broken `.venv` behind.
- First launch generates the synthetic examples and runs the tin example, so
  the app no longer opens on an empty project whose run fails.
- The web UI could hang on "Loading PitOpt…" when the browser fetched its
  modules faster than the server's connection backlog allowed.

### Changed
- README shortened to an introduction; the full reference moved to
  `docs/TECHNICAL.md`.

## [0.4.0] - 2026-10-01

First public release.
