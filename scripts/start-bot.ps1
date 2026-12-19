# Starts the bot and its public ngrok address, and restarts either one if it stops.
# Run by the "FlightBot" scheduled task at logon (see install-autostart.ps1), or by hand.
# Needs in .env:  NGROK_DOMAIN=<your-name>.ngrok-free.app   (your free ngrok dev domain)
# and ngrok's authtoken saved once with:  ngrok config add-authtoken <token>
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$logs = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force -Path $logs | Out-Null

# Read NGROK_DOMAIN from .env without printing anything else from it.
$domain = (Get-Content (Join-Path $root ".env") -ErrorAction SilentlyContinue |
    Where-Object { $_ -match '^\s*NGROK_DOMAIN\s*=' } |
    ForEach-Object { ($_ -split '=', 2)[1].Trim().Trim('"') } | Select-Object -First 1)
$ngrok = (Get-Command ngrok -ErrorAction SilentlyContinue).Source
$python = Join-Path $root ".venv\Scripts\python.exe"

$bot = $null; $tunnel = $null
while ($true) {
    if (-not $bot -or $bot.HasExited) {
        $bot = Start-Process -FilePath $python -WindowStyle Hidden -PassThru `
            -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
            -RedirectStandardOutput "$logs\bot.out.log" -RedirectStandardError "$logs\bot.err.log"
    }
    if ($domain -and $ngrok -and (-not $tunnel -or $tunnel.HasExited)) {
        $tunnel = Start-Process -FilePath $ngrok -WindowStyle Hidden -PassThru `
            -ArgumentList "http", "--url=https://$domain", "8000", "--log=stdout" `
            -RedirectStandardOutput "$logs\ngrok.out.log" -RedirectStandardError "$logs\ngrok.err.log"
    }
    Start-Sleep -Seconds 30
}
