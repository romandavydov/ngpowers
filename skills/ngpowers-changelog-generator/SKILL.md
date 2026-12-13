---
name: ngpowers-changelog-generator
description: 'Generate user-facing changelogs and release notes from Git commit history by grouping and filtering internal noise. Triggers: changelog, release notes.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Changelog Generator

Transform technical Git commit history into concise, customer-facing changelogs and release notes.

## When to Use

- Preparing release notes for a new version or app store submission (App Store / Google Play).
- Generating weekly/monthly product update digests or internal release summaries.
- Updating `CHANGELOG.md` or a public product changelog page.

## Execution Steps

1. **Scan Git history:** Inspect commits across a date range or between tags/refs from the repository root.
2. **Filter internal noise:** Exclude internal-only commits (refactors, test-only updates, CI/CD plumbing, formatting).
3. **Categorize changes:** Group into logical user-facing sections (New Features, Improvements, Bug Fixes, Breaking Changes, Security).
4. **Translate to user impact:** Rewrite developer jargon and implementation details into clear customer benefits.
5. **Apply formatting & style:** Produce clean Markdown; follow `CHANGELOG_STYLE.md` if present in the repository.

## Usage Prompt Examples

- `"Create a changelog from commits since the last release"`
- `"Generate a changelog for all commits in the past week"`
- `"Create release notes for version 2.5.0"`
- `"Create a changelog for commits between March 1 and March 15"`
- `"Create a changelog since v2.4.0 using rules from CHANGELOG_STYLE.md"`

## Example Output

```markdown
# Updates — Week of March 10, 2024

## New Features

- **Team Workspaces**: Create dedicated spaces per project, invite teammates, and keep tasks organized.
- **Keyboard Shortcuts**: Press `?` to view available shortcuts and navigate without a mouse.

## Improvements

- **Faster Sync**: Cross-device file sync is now 2x faster.
- **Full-Text Search**: Search now indexes file contents in addition to filenames.

## Bug Fixes

- Fixed upload failures for large images.
- Resolved timezone mismatches in scheduled posts.
- Fixed notification badge counts on the app icon.
```

## Guidelines

- Run from the Git repository root.
- Follow [ngpowers-doc-craft](file:///.ngpowers/skills/ngpowers-doc-craft/SKILL.md) to eliminate hype adjectives and filler phrasing (`ngpowers check-doc-slop`).
- Specify explicit tag or date ranges for deterministic output.
- Review and edit generated notes before publishing or committing to `CHANGELOG.md`.
