$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

# Prefer the project's environment, then an installed Python.
$candidates = @(
    @{ File = (Join-Path $PSScriptRoot '.venv\Scripts\python.exe'); Args = @() },
    @{ File = 'python.exe'; Args = @() },
    @{ File = 'py.exe'; Args = @('-3') }
)

foreach ($candidate in $candidates) {
    $command = Get-Command $candidate.File -ErrorAction SilentlyContinue
    if (-not $command) { continue }
    $pythonArgs = $candidate.Args
    # A real Tk window also checks that Tcl/Tk is installed correctly.
    $probe = 'import sys; assert sys.version_info >= (3, 10); import tkinter as tk; r=tk.Tk(); r.withdraw(); r.destroy()'
    try {
        & $command.Source @pythonArgs -c $probe 2>&1 | Out-Null
    } catch {
        continue
    }
    if ($LASTEXITCODE -ne 0) { continue }

    & $command.Source @pythonArgs (Join-Path $PSScriptRoot 'app.py')
    exit $LASTEXITCODE
}

Write-Host 'No usable Python found. Install Python 3.10 or later with Tcl/Tk and add it to PATH.' -ForegroundColor Red
exit 1
