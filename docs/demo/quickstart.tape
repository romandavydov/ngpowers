# NGPowers 25s CLI-First Demo (Charm VHS)
# Run from repo root: vhs docs/demo/quickstart.tape

Output docs/demo/quickstart.gif
Output docs/demo/quickstart.cast

Set Shell "bash"
Set FontFamily "JetBrains Mono"
Set FontSize 15
Set Width 1120
Set Height 680
Set Padding 22
Set Theme "Catppuccin Mocha"
Set TypingSpeed 35ms

Hide
Type "TMP_DEMO=$(mktemp -d) && cd \"$TMP_DEMO\" && mkdir billing-api && cd billing-api"
Enter
Type "printf 'module example.com/billing\n\ngo 1.22\n' > go.mod"
Enter
Type "printf 'package main\n\nfunc Allow(rpm int) bool { return rpm <= 100 }\n' > main.go"
Enter
Type "printf 'package main\n\nimport \"testing\"\n\nfunc TestRateLimit(t *testing.T) {\n\tif Allow(150) { t.Fatalf(\"expected 429 for 150 rpm\") }\n}\n' > main_test.go"
Enter
Type "git init -b master && git config user.email demo@ngpowers.dev && git config user.name NGPowers && git add . && git commit -m init"
Enter
Type "clear"
Enter
Show

Type "# 1. Zero-MCP CLI-first setup (pdlc-lite, 0 Turn-0 MCP tools)"
Enter
Sleep 400ms
Type "ngpowers init --preset pdlc-lite --env cursor --non-interactive"
Enter
Sleep 3s

Type "# 2. Isolated Git Worktree + SQLite WAL task state"
Enter
Sleep 400ms
Type "ngpowers worktree spawn feat/NGP-1_rate-limit --task-id NGP-1 --title \"Rate limiter\""
Enter
Sleep 3s

Hide
Type "mkdir -p docs/active/NGP-1 && printf '# PRD: NGP-1\n## 1.1 Delta Specs\n- **[MODIFIED]** `main.go` — enforce 100 rpm cap\n' > docs/active/NGP-1/prd.md && printf '# Task: NGP-1\n- [ ] Phase 3: enforce `Allow(rpm <= 100)` in `main.go`\n' > docs/active/NGP-1/task.md"
Enter
Show

Type "# 3. Phase-sliced context (only Phase 3 checklist + Delta Spec)"
Enter
Sleep 400ms
Type "ngpowers context-slice --task NGP-1 --phase 3"
Enter
Sleep 3s

Hide
Type "printf 'package main\n\nfunc Allow(rpm int) bool { return rpm <= 200 }\n' > .ngpowers/workspaces/feat/NGP-1_rate-limit/main.go"
Enter
Show

Type "# 4. Token-efficient test triage (top-3 errors as compact JSON)"
Enter
Sleep 400ms
Type "(cd .ngpowers/workspaces/feat/NGP-1_rate-limit && ngpowers triage-go test)"
Enter
Sleep 4s
