# PitOpt

[![CI](https://github.com/ghoziankarami/pitopt/actions/workflows/ci.yml/badge.svg)](https://github.com/ghoziankarami/pitopt/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![Live demo](https://img.shields.io/badge/live%20demo-pitopt.orebit.id-C9A97A.svg)](https://pitopt.orebit.id)

PitOpt is open-source software for open-pit mine planning. It reads a block
model (CSV) and a topography surface (DXF or CSV XYZ), then computes nested
revenue-factor shells, a discounted pit-by-pit analysis, the final pit chosen
on NPV, pushbacks, a period-by-period production schedule, and a benched pit
design with ramps. Results export as Excel and PDF reports, DXF surfaces, and an
interactive 3D viewer that works offline. It runs on your own computer; your
data stays on it.

![PitOpt results summary for the synthetic porphyry example](docs/images/screenshot-summary.png)

**[Open the live workspace →](https://pitopt.orebit.id/demo)** (synthetic case study, read-only, no sign-up)
&nbsp;·&nbsp; **[Demo vs Local matrix →](docs/FEATURE-MATRIX.md)**
&nbsp;·&nbsp; **[MineLib real-data tutorial →](docs/TUTORIAL.md)**
&nbsp;·&nbsp; **[Install it locally →](#install)**

[PitOpt documentation](https://pitopt.orebit.id/docs/) · [Open-pit datasets](https://github.com/ghoziankarami/orebit-datasets/blob/main/docs/USE_WITH_OREBIT_APPS.md) · [MCP setup](https://orebit.id/mcp.html) · [Orebit FAQ](https://orebit.id/docs.html#faq) · [Explain](https://orebit.id/explain/) · [Wiki](https://blog.orebit.id/)

## Features

- **Exact ultimate-pit optimisation.** Every shell is a maximum closure solved
  with SciPy Dinic max-flow (`scipy_dinic`) and cross-checked against NetworkX
  preflow-push and brute force.
- **Strategic workflow.** Nested RF shells, best- and worst-case NPV, final pit
  selection, pushbacks, a capacity-constrained schedule, and price sensitivity.
- **Detailed design.** Benches, berms and ramps per geotechnical sector, checked
  against inter-ramp and overall slope limits and reconciled to the optimised shell.
- **Your data, as delivered.** Map CSV column names from common exports (Surpac,
  Datamine, Vulcan, GEMS, Leapfrog); multi-product and by-product economics;
  `pitopt reblock` regularises sub-celled models.
- **Desktop app, AI chat, CLI, and MCP.** Native desktop installers (macOS `.dmg`
  and Windows `Setup.exe`, no Python required), a local browser app in English or
  Indonesian with optional AI Chat (1-click OpenRouter Free, BYOK, or local
  Ollama/LM Studio), a `pitopt` CLI, and an optional local MCP server
  ([step-by-step MCP tutorial](https://orebit.id/mcp.html)).

<details>
<summary>More screenshots</summary>

![3D view with topography, pit shell and pushbacks](docs/images/screenshot-3d.png)

</details>

## Install

### Desktop App (Recommended, No Python Required)

Download the latest standalone build from [GitHub Releases](https://github.com/ghoziankarami/pitopt/releases):

- **macOS (Apple Silicon / Intel):** open `PitOpt-macos-*.dmg`, drag **PitOpt** to Applications, then open it from there.
- **Windows (x64):** run `PitOpt-Setup-windows-x64.exe` (installs per-user without Admin privileges; click **More info -> Run anyway** if SmartScreen prompts).

The desktop app opens in a native window (`pywebview`), bundles verified sample datasets (`openpit_gold` Au-Ag and `openpit_nickel` Ni-Co from [orebit-datasets](https://github.com/ghoziankarami/orebit-datasets)), and stores your own projects in `~/PitOpt/projects/`.

### From Source (Python 3.10+ & Git)

Check with `python3 --version` (on Windows, `py -3 --version`). Full steps for each platform are in
[docs/INSTALLATION.md](docs/INSTALLATION.md).

**Windows** (in PowerShell or Command Prompt, from the folder where you want PitOpt):

```bat
git clone https://github.com/ghoziankarami/pitopt.git && cd pitopt && PitOpt.bat
```

**macOS** (in Terminal):

```bash
git clone https://github.com/ghoziankarami/pitopt.git && cd pitopt && bash PitOpt.command
```

**Linux** (in a terminal):

```bash
git clone https://github.com/ghoziankarami/pitopt.git && cd pitopt && bash scripts/start_ui.sh
```

The first launch creates a local `.venv`, installs PitOpt, runs the bundled
synthetic examples, and opens <http://127.0.0.1:8765>. The first start takes a
few minutes; later starts take seconds. Keep the launcher window open while you
work and press **Ctrl+C** to stop. Without Git, download the
[ZIP archive](https://github.com/ghoziankarami/pitopt/archive/refs/heads/main.zip),
extract it, and start the launcher for your platform.

## Use it

**With your own data:** in the app, open **Manage → New project**, then upload a
block model (CSV) and, optionally, a topography (DXF or CSV XYZ). The wizard
detects coordinate columns and block size, asks for prices, costs, recoveries
and slopes, and marks every value you did not enter as an assumption.

**From the command line** (after installation, in the `pitopt` folder):

```bash
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pitopt validate --config projects/example_tin/project.yaml   # checks inputs, prints the cutoff grade
pitopt run      --config projects/example_tin/project.yaml   # writes reports to outputs/example_tin/
pitopt ui                                                    # starts the web app
```

Copy `projects/example_tin/` to start your own project; its `project.yaml` is the
fully commented template.

## Documentation

| Document | Contents |
|---|---|
| [INSTALLATION.md](docs/INSTALLATION.md) | Install steps per platform, troubleshooting, optional extras |
| [FEATURE-MATRIX.md](docs/FEATURE-MATRIX.md) | Web demo vs local install matrix across all 23 views &amp; demo warning guide (ID / EN) |
| [TUTORIAL.md](docs/TUTORIAL.md) | Step-by-step walkthrough on real public MineLib `marvin` Cu-Au data (ID / EN) |
| [TECHNICAL.md](docs/TECHNICAL.md) | Outputs, configuration, block valuation, workflow, design, verification, CLI and MCP reference |
| [METODOLOGI.md](docs/METODOLOGI.md) | Calculation rules end to end with a worked example (Indonesian) |
| [RELEASE_AUDIT.md](docs/RELEASE_AUDIT.md) | Release audit and known numerical limitations |
| [PRD.md](docs/PRD.md) | Product requirements for the app |

## Scope and limitations

The closure solve is exact. Everything around it is approximate: the slope
template, flat costs, a single process destination, a schedule that follows a
specified sequence rather than optimising every block, and in-memory graphs that
limit models to the low hundreds of thousands of blocks. An optimum of the
discrete block graph is **not** a mineral resource or reserve estimate, a
geotechnically approved pit, or an optimal production schedule. Design outputs
must be reviewed by a Competent Person under the applicable industry standard
before use. Read [What this is not](docs/TECHNICAL.md#what-this-is-not) before
taking a number into a study.

## Contributing

Bug reports, ideas and pull requests are welcome. See
[CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md).
Report security issues privately as described in [SECURITY.md](SECURITY.md).
If PitOpt is useful to you, a ⭐ on GitHub helps others find it.

## License and citation

PitOpt is released under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-only): you may use, study, change and share it, and if you distribute a modified version or run one as a network service, you must offer its complete source under the same licence. Keep the copyright notice and [NOTICE](NOTICE) in every copy. Releases up to v0.4.0 were published under the MIT License and remain available under it. The names "PitOpt" and "Orebit" and the logo are not licensed for forks or competing products; see [TRADEMARKS.md](TRADEMARKS.md). Bundled fonts (OFL-1.1) and
MineLib benchmark files (CC BY-SA 3.0) keep their own licenses; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). If you use PitOpt in research,
please cite it using [CITATION.cff](CITATION.cff) (GitHub's "Cite this repository" button).
