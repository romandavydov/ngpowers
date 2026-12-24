# Changelog Format Mapping & Channel Templates

Load this reference only when mapping non-standard commit prefixes or formatting channel-specific release notes.

## 1. Commit-to-Category & SemVer Mapping

Match commit types case-insensitively (e.g., `feat`, `Feat`, `FEAT`).

| Commit Pattern | Keep a Changelog 2.0.0 Section | SemVer Hint | Notes |
| :--- | :--- | :--- | :--- |
| `feat!`, `<type>!`, `BREAKING CHANGE:` footer | `Changed` / `Removed` (highlight **Breaking** first) | `MAJOR` | Include concrete migration action. |
| `feat` | `Added` | `MINOR` | New user-facing capability. |
| `perf`, behavior-changing `feat(ux)` | `Changed` | `MINOR` or `PATCH` | **MUST NOT** cite numeric speedups without benchmark evidence in the commit/diff. |
| `deprecate` / deprecation notices | `Deprecated` | `MINOR` | State planned removal version/date only if documented. |
| Removal of public API, flag, or feature | `Removed` | `MAJOR` | Mark **Breaking** if externally consumed. |
| `fix` | `Fixed` | `PATCH` | Omit internal-only fixes with zero user impact. |
| `security` / vulnerability patch | `Security` | `PATCH` / `MINOR` | Summarize impact only; redact exploit details for unpatched issues. |
| `revert` | Cancel matching commit in same range | Recompute | Keep entry only if reverting a previously released version (place in `Removed` / `Fixed`). |
| `chore`, `ci`, `build`, `test`, `style`, internal `refactor`, internal `docs` | Exclude | `None` | Include `docs` only when public user documentation changes materially. |
| `TRACKER-ID: <summary>` (non-conventional) | Infer from diff & subject | Confirm with user | Inspect `git show --stat <sha>` or bounded diff; **MUST NOT** guess Breaking vs Added. |

## 2. Repository Style Precedence

| Priority | File / Source | How to Apply |
| :---: | :--- | :--- |
| 1 | `CHANGELOG_STYLE.md` | Follow repository-specific tone, headings, and exclusions verbatim. |
| 2 | `cliff.toml` / `release-please-config.json` | Mirror configured commit groups, skip rules, and version heading patterns. |
| 3 | Existing `CHANGELOG.md` | Match existing heading level, bullet style, link format, and release ordering. |
| 4 | Keep a Changelog 2.0.0 (default) | Use `Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`, `Security`, ISO-8601 `YYYY-MM-DD`, `[Unreleased]`, `[YANKED]`. |

## 3. Channel-Specific Formats

### `CHANGELOG.md` (Keep a Changelog 2.0.0)
- Keep `[Unreleased]` at the top and reverse-chronological `[X.Y.Z] - YYYY-MM-DD` sections below.
- Append `[YANKED]` only for releases explicitly confirmed as yanked.
- Place compare-diff links at the bottom (`[X.Y.Z]: https://github.com/<org>/<repo>/compare/v<prev>...v<X.Y.Z>`) only when the real repository remote URL is verified.

### GitHub / GitLab Releases
- Lead with **Breaking Changes** and upgrade/migration commands when present.
- Group remaining items under concise `Added`, `Changed`, `Fixed`, and `Security` bullets.
- Reference verified PR numbers or tags only; strip internal emails, private tracker links, and hostnames.

### App Store & Google Play
- **App Store (`What's New`):** plain text, `<= 4000` characters, no Markdown headings or raw commit hashes.
- **Google Play (`Release Notes`):** plain text, `<= 500` characters, highlight top user-visible changes only.
- Confirm character count before outputting store copy.

### Weekly / Chat Product Digest
- Limit to `3–5` plain bullets focused on user outcomes.
- Omit commit hashes, internal module names, and developer-only chores.
