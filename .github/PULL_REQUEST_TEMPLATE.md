## Summary

<!-- Describe what this PR changes and why. -->

## Related Issue

Closes #

## Verification

<!-- List the commands and test suites you ran locally after your final edit. -->

- `ngpowers test --fast --parallel 2`

## Checklist

- [ ] Tests pass locally (`ngpowers test --fast --parallel 2` / `ngpowers test --all --parallel 2`)
- [ ] If `README*` or `docs/` changed: both EN and RU files updated 1-to-1 and verified with `python -m ngpowers check-doc-slop --parity` and `python -m unittest tests/specs/test_docs_bilingual_parity.py tests/audit/test_e2e_fixes.py tests/cli/test_registry_consistency.py`
- [ ] If CLI commands, flags, or aliases changed: `ngpowers/cli/catalog.py` updated and verified with `python -m unittest tests/cli/test_help_ux.py tests/cli/test_registry_consistency.py`
- [ ] If `skills/` changed: `skills/skill-audit-lock.json` refreshed and verified (`python -m ngpowers skill-audit --root . --all --verify-lock --scanners native`)
- [ ] I confirm my contribution is licensed under the MIT License (`LICENSE`, Inbound = Outbound per `CONTRIBUTING.md`)
