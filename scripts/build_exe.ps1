[CmdletBinding()]
param(
    [string]$Python = "py"
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$oldPythonPath = $env:PYTHONPATH
Push-Location $projectRoot
try {
    $packages = Join-Path $projectRoot ".tools\packages"
    if (-not (Test-Path -LiteralPath (Join-Path $packages "PyInstaller"))) {
        throw "PyInstaller is not installed in workspace .tools\packages. Follow the README packaging steps first."
    }
    $env:PYTHONPATH = if ($oldPythonPath) { "$packages;$oldPythonPath" } else { $packages }
    if ($Python -eq "py") {
        & py -X utf8 -m PyInstaller --noconfirm --clean mc-backup-cleaner.spec
    }
    else {
        & $Python -X utf8 -m PyInstaller --noconfirm --clean mc-backup-cleaner.spec
    }
    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller failed with exit code $LASTEXITCODE"
    }
    $exe = Join-Path $projectRoot "dist\MCBackupCleaner.exe"
    if (-not (Test-Path -LiteralPath $exe)) {
        throw "Build finished but the expected output was not found: $exe"
    }
    Write-Host "Built: $exe"
}
finally {
    if ($null -eq $oldPythonPath) { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue } else { $env:PYTHONPATH = $oldPythonPath }
    Pop-Location
}
