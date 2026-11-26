param([int]$Port = 8765, [string]$CodexHome = "", [int]$Sessions = 50, [switch]$NoBrowser, [switch]$Cli, [switch]$Otel, [double]$Interval = 1, [string]$Session = "", [switch]$Once, [switch]$Stream)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$venv = Join-Path $PSScriptRoot ".venv"
$python = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $python)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv $venv }
    else { python -m venv $venv }
    if ($LASTEXITCODE -ne 0) { throw "Python 3.10+ is required." }
}
& $python -c "import psutil; import opentelemetry.proto"
if ($LASTEXITCODE -ne 0) {
    & $python -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed." }
}
$monitorArgs = @("monitor.py", "--port", "$Port", "--sessions", "$Sessions")
if ($CodexHome) { $monitorArgs += @("--home", $CodexHome) }
if ($Cli -or $Once -or $Stream) {
    $monitorArgs += @("--cli", "--interval", $Interval.ToString([System.Globalization.CultureInfo]::InvariantCulture))
    if ($Session) { $monitorArgs += @("--session", $Session) }
    if ($Otel) { $monitorArgs += "--otel" }
    if ($Once) { $monitorArgs += "--once" }
    if ($Stream) { $monitorArgs += "--stream" }
} elseif (-not $NoBrowser) { Start-Process "http://127.0.0.1:$Port" }
& $python @monitorArgs
exit $LASTEXITCODE
