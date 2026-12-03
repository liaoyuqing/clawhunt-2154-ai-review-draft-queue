# Re-run every check and record the raw output plus exit codes under docs\checks.
#
#   $env:DATABASE_URL = '<postgres url>'
#   $env:TEST_DATABASE_URL = $env:DATABASE_URL
#   $env:REVIEW_SERVICE_TOKEN = '<service token>'
#   $env:PYTHON = '<path to python.exe in the virtualenv>'
#   pwsh -File scripts\run-checks.ps1

$ErrorActionPreference = 'Continue'
# Force UTF-8 for every child process so the logs stay readable.
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = if ($env:PYTHON) { $env:PYTHON } else { 'python' }
$log = Join-Path $root 'docs\checks\commands.log'
$script:rows = @('# command | EXIT | seconds | key output (raw logs live next to this file)')

function Invoke-Check {
    param([string]$Label, [string[]]$Arguments, [string]$OutFile)
    $target = Join-Path $root $OutFile
    $started = Get-Date
    $process = Start-Process -FilePath $python -ArgumentList $Arguments -NoNewWindow -Wait `
        -PassThru -RedirectStandardOutput $target -RedirectStandardError "$target.err"
    $seconds = [int]((Get-Date) - $started).TotalSeconds
    if (Test-Path "$target.err") {
        $stderrText = Get-Content -Path "$target.err" -Encoding utf8
        if ($stderrText) { Add-Content -Path $target -Value $stderrText -Encoding utf8 }
        Remove-Item "$target.err" -Force
    }
    $content = if (Test-Path $target) { Get-Content -Path $target -Encoding utf8 } else { @() }
    $tail = ($content | Where-Object {
        $_ -match 'passed|Success|All checks|routes:|wrote |0001 \(head\)|No new upgrade'
    } | Select-Object -Last 1)
    if (-not $tail) { $tail = ($content | Where-Object { $_.Trim() } | Select-Object -Last 1) }
    if (-not $tail) { $tail = 'no output, open the log' }
    $script:rows += "$Label | EXIT=$($process.ExitCode) | ${seconds}s | $($tail.Trim())"
    Write-Host "$Label EXIT=$($process.ExitCode)"
}

Invoke-Check 'python scripts/offline_selfcheck.py' @('scripts\offline_selfcheck.py') 'docs\checks\offline-selfcheck.log'
Invoke-Check 'python scripts/hygiene_scan.py' @('scripts\hygiene_scan.py') 'docs\checks\hygiene-scan-out.log'
Invoke-Check 'python -m mypy' @('-m', 'mypy') 'docs\checks\mypy.log'
Invoke-Check 'python -m ruff check .' @('-m', 'ruff', 'check', '.') 'docs\checks\ruff.log'
Invoke-Check 'python -m ruff format --check .' @('-m', 'ruff', 'format', '--check', '.') 'docs\checks\ruff-format.log'
Invoke-Check 'python -m pytest -v --tb=short' @('-m', 'pytest', '-v', '--tb=short') 'docs\checks\pytest.log'
Invoke-Check 'python -m compileall -q app alembic tests' @('-m', 'compileall', '-q', 'app', 'alembic', 'tests') 'docs\checks\build.log'
Invoke-Check 'python scripts/import_check.py' @('scripts\import_check.py') 'docs\checks\build-import.log'
Invoke-Check 'alembic upgrade head' @('-m', 'alembic', 'upgrade', 'head') 'docs\checks\alembic-upgrade.log'
Invoke-Check 'alembic current' @('-m', 'alembic', 'current') 'docs\checks\alembic-current.log'
Invoke-Check 'alembic check' @('-m', 'alembic', 'check') 'docs\checks\alembic-check.log'
Invoke-Check 'python scripts/schema_snapshot.py' @('scripts\schema_snapshot.py') 'docs\checks\schema-snapshot-out.log'
Invoke-Check 'python scripts/build_evidence_page.py' @('scripts\build_evidence_page.py') 'docs\checks\report-build.log'

$script:rows | Out-File -FilePath $log -Encoding utf8
Write-Host "wrote docs\checks\commands.log"