# Contributing to NGPowers

Thank you for your interest in contributing to **NGPowers**! Contributions are welcome via Issues and Pull Requests targeting the `master` branch at [https://github.com/romandavydov/ngpowers](https://github.com/romandavydov/ngpowers).

## Development Setup

```bash
git clone -b master https://github.com/romandavydov/ngpowers.git
cd ngpowers

# Recommended editable install via uv (or pip install -e ".[mcp]")
uv tool install -e ".[mcp]"
```

Run tests locally before opening a pull request:

```bash
# Fast inner-loop suite
ngpowers test --fast --parallel 2

# Full suite before concluding changes
ngpowers test --all --parallel 2
```

## Repository Invariants

1. **Bilingual Documentation Parity (`EN` / `RU`):** Every public doc or README change must update both the English (`*.md`) and Russian (`*.ru.md`) files 1-to-1. Verify with:
   ```bash
   python -m ngpowers check-doc-slop --parity
   python -m unittest tests/specs/test_docs_bilingual_parity.py tests/audit/test_e2e_fixes.py tests/cli/test_registry_consistency.py
   ```
2. **Declarative Skills (`skills/`):** Keep skills strictly declarative (`SKILL.md` + `references/`, no executable `.py`/`.sh` scripts inside `skills/*/scripts/`). After any edit under `skills/`, refresh and verify the lockfile:
   ```bash
   python -m ngpowers skill-audit --root . --all --update-lock --scanners native
   python -m ngpowers skill-audit --root . --all --verify-lock --scanners native
   ```
3. **CLI Catalog (`ngpowers/cli/catalog.py`):** Register every new, renamed, or removed command/alias in `ngpowers/cli/catalog.py` and verify:
   ```bash
   python -m unittest tests/cli/test_help_ux.py tests/cli/test_registry_consistency.py
   ```

## License (Inbound = Outbound)

By submitting a pull request or other contribution to NGPowers, you agree that your contribution will be licensed under the project's [MIT License](LICENSE).

## Community & Security

* Please follow our [Code of Conduct](CODE_OF_CONDUCT.md).
* For undisclosed security vulnerabilities, follow [SECURITY.md](SECURITY.md) instead of opening a public issue.
