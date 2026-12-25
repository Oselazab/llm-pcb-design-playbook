# Contributing to LLM PCB Design Playbook

Contributions that make the process more deterministic, reusable, and tool-agnostic are welcome.

---

## Engineering Standards

1. **No board-specific constants in scripts.** Every outline, netclass, clearance, layer count, and path belongs in data files (`templates/*.yaml`, `templates/*.csv`, `router/config.yaml`)—never hardcoded in Python modules.
2. **No client or proprietary details.** Keep all examples, fixtures, and documentation free of client names, confidential schematics, or proprietary part numbers.
3. **Every gate is a number.** New checks in `tools/pcbgate` must produce deterministic `PASS` / `FAIL` / `SKIP` verdicts and never silently pass on exceptions.
4. **Tests required.** Add unit tests in `tests/` for any new gate logic, parser behavior, router clearance rule, or smoothing/nudging pass.

---

## Running Tests

From the repository root:

```sh
pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

Verify the worked example lints cleanly from `tools/`:

```sh
cd tools
python -m pcbgate lint ../examples/small_board
```

---

## Releasing a Version

`VERSION` holds the current number. For a new version, change it together with the version line and badge at the top of `README.md`, the version line in `PLAYBOOK.md`, and a new top entry in `CHANGELOG.md`. `tests/test_version.py` fails if any of them disagree.

---

## High-Impact Areas for Contribution

- **Rebuilding Placement Scripts:** `scripts_catalog.csv` catalogs the placement, silkscreen, and delivery helper scripts not yet rebuilt against `templates/`.
- **Fab DRC Profiles:** Adding tested manufacturer DRC profiles compatible with `router/fab_drc.py` and `tools/pcbgate/rules.py`.
- **KiCad IPC API (`kicad-python`):** Expanding `router/export_geom.py` and `router/apply_fastroute.py` alongside the `pcbnew` scripts.
- **Worked Examples:** Adding a minimal 4-layer or mixed-domain example board with `kicad-cli` integration tests.

---

## License

By contributing, you agree that your contributions will be licensed under the repository's **CC BY-NC-SA 4.0** license (`LICENSE`).
