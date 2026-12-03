# Opt-in NGPowers Day 1 PSLC Gate snippet for PowerShell deploy scripts (deploy-release.ps1)
# Add these parameters to your script's param(...) block:
#   [switch]$PslcGate,
#   [switch]$AllowPslcHighRisk,
#   [string]$PslcTaskId = "",
#   [switch]$DryRun

function Invoke-NGPowersPreDeployGate {
    param(
        [Parameter(Mandatory = $true)][string[]]$Services,
        [string]$Env = "prod",
        [string]$BaseRef = "main",
        [string]$TaskId = "",
        [switch]$AllowHighRisk,
        [switch]$DryRun
    )
    $argsList = @("change", "pre-deploy", "--env", $Env, "--base", $BaseRef, "--json", "--services") + $Services
    if ($TaskId) { $argsList += @("--task", $TaskId) }
    if ($AllowHighRisk) { $argsList += "--allow-high-risk" }
    if ($DryRun) { $argsList += "--dry-run" }

    & ngpowers @argsList
    $rc = $LASTEXITCODE
    if ($rc -eq 3) {
        throw "[PSLC Gate] RELEASE_FREEZE: Error budget exhausted in '$Env'. Release blocked."
    }
    if ($rc -eq 2) {
        throw "[PSLC Gate] HITL approval required. Re-run with -AllowPslcHighRisk after human review."
    }
    if ($rc -ne 0) {
        throw "[PSLC Gate] Pre-deploy check failed (exit=$rc)."
    }
}

function Invoke-NGPowersPostDeployGate {
    param(
        [Parameter(Mandatory = $true)][string]$Service,
        [string]$Env = "prod",
        [string]$TaskId = "",
        [string]$VerifyCmd = "",
        [string]$Connector = ""
    )
    $argsList = @("change", "post-deploy", "--service", $Service, "--env", $Env, "--json")
    if ($TaskId) { $argsList += @("--task", $TaskId) }
    if ($VerifyCmd) { $argsList += @("--verify-cmd", $VerifyCmd) }
    if ($Connector) { $argsList += @("--connector", $Connector) }

    & ngpowers @argsList
    if ($LASTEXITCODE -ne 0) {
        throw "[PSLC Gate] Post-deploy verification DEGRADED for '$Service'. Halting before git tag; run rollback."
    }
}
