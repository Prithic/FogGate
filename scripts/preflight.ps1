# FogGate local environment preflight check (PowerShell 5.1+)
$ErrorActionPreference = "Continue"

Write-Host "=== FogGate Preflight Check ===" -ForegroundColor Cyan

$checks = @(
    @{ Name = "Git"; Cmd = { git --version } },
    @{ Name = "Venv Python"; Cmd = { .\.venv\Scripts\python.exe --version } },
    @{ Name = "Ruff"; Cmd = { .\.venv\Scripts\ruff.exe --version } },
    @{ Name = "Pytest"; Cmd = { .\.venv\Scripts\pytest.exe --version } },
    @{ Name = "Node"; Cmd = { node --version } },
    @{ Name = "npm"; Cmd = { npm --version } },
    @{ Name = "Docker"; Cmd = { docker --version } },
    @{ Name = "Docker Daemon"; Cmd = { docker info --format "Server {{.ServerVersion}} ({{.OSType}}/{{.Architecture}})" } },
    @{ Name = "AWS SAM CLI"; Cmd = { sam --version } },
    @{ Name = "GitHub CLI"; Cmd = { gh --version | Select-Object -First 1 } }
)

foreach ($check in $checks) {
    Write-Host -NoNewline ("{0,-16}: " -f $check.Name)
    try {
        $out = & $check.Cmd 2>&1
        if ($LASTEXITCODE -eq 0 -and $out) {
            Write-Host ($out -join " ") -ForegroundColor Green
        } else {
            Write-Host ("UNAVAILABLE ({0})" -f (($out -join " ").Trim())) -ForegroundColor Yellow
        }
    } catch {
        Write-Host ("NOT FOUND ({0})" -f $_.Exception.Message) -ForegroundColor Yellow
    }
}
