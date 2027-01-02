# Stops the Streamlit frontend, the MCP servers and the docker compose stack.
# Data volumes are never removed. Local dev use only.
#
# Usage:
#   .\scripts\app-stop.ps1            # stop apps and remove the containers
#   .\scripts\app-stop.ps1 -Clean     # also remove all images of this stack and the docker build cache
param(
    [switch]$Clean
)

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

function Write-Step($message) {
    Write-Host ""
    Write-Host "==> $message" -ForegroundColor Cyan
}

# Processes are matched by command line, not by port, so that an unrelated program
# on the same port is left alone. The powershell match closes the MCP server windows.
Write-Step "Stopping Streamlit and MCP servers"
$appProcesses = Get-CimInstance Win32_Process | Where-Object {
    $_.ProcessId -ne $PID -and
    $_.Name -match '^(python|pythonw|streamlit|powershell|pwsh)' -and
    $_.CommandLine -match 'agentic_core\.mcp_servers|Smart_Search\.py'
}
foreach ($process in $appProcesses) {
    Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "Stopped $($process.Name) (PID $($process.ProcessId))."
}
if (-not $appProcesses) { Write-Host "Nothing was running." }

Write-Step "Stopping the docker compose stack"
$downArguments = @("compose", "down", "--remove-orphans")
if ($Clean) { $downArguments += @("--rmi", "all") }
docker @downArguments
if ($LASTEXITCODE -ne 0) { throw "docker compose down failed. Is Docker Desktop running?" }

if ($Clean) {
    # The build cache is shared by all docker projects on this machine.
    Write-Step "Removing the docker build cache"
    docker builder prune -f
    if ($LASTEXITCODE -ne 0) { throw "docker builder prune failed." }
}

Write-Host ""
Write-Host "Done. Start again with .\scripts\app-start.ps1"
