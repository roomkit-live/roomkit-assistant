# Install the app with its Windows installer, start it, install it again over the
# running app, then remove it. For a CI runner: it installs for the current user.
param([Parameter(Mandatory)][string]$Setup)
$ErrorActionPreference = "Stop"
$folder = "$env:LOCALAPPDATA\Programs\roomkit assistant"
$app = "$folder\roomkit assistant.exe"
$shortcut = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\roomkit assistant.lnk"
$silent = "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"

function Assert([bool]$condition, [string]$message) {
    if (-not $condition) { throw $message }
    Write-Output "ok: $message"
}

function Invoke-Program([string]$path, [string[]]$options) {
    $given = if ($options) { @{ ArgumentList = $options } } else { @{} }
    $process = Start-Process $path @given -PassThru
    $null = $process.Handle  # else PowerShell forgets the exit code
    if (-not $process.WaitForExit(300000)) { throw "$path did not finish" }
    return $process.ExitCode
}

Assert (-not (Test-Path $folder)) "no app installed before"

Assert ((Invoke-Program $Setup $silent) -eq 0) "installs"
Assert (Test-Path $shortcut) "is in the Start menu"
Assert ((Invoke-Program $app "--doctor") -eq 0) "runs --doctor"

$running = Start-Process $app -PassThru
Start-Sleep 15
Assert (-not $running.HasExited) "starts and stays open"
Assert ((Invoke-Program $app) -eq 0) "started again, leaves the place to the open one"
Assert (-not $running.HasExited) "the open one goes on"

$uninstaller = "$folder\unins000.exe"
Assert ((Invoke-Program $uninstaller $silent) -ne 0) "is not removed while it runs"
Assert (-not $running.HasExited -and (Test-Path $app)) "still runs after that"

New-Item "$folder\_internal\module_of_the_previous_version.py" | Out-Null
Assert ((Invoke-Program $Setup $silent) -eq 0) "updates while the app runs"
Assert ($running.WaitForExit(10000)) "the update quits the app"
Assert (-not (Test-Path "$folder\_internal\module_of_the_previous_version.py")) "the update leaves no old module"

Assert ((Invoke-Program $uninstaller $silent) -eq 0) "is removed"
# The uninstaller deletes itself from a copy, a moment after it ends.
for ($i = 0; $i -lt 20 -and (Test-Path $folder); $i++) { Start-Sleep 1 }
Assert (-not (Test-Path $folder) -and -not (Test-Path $shortcut)) "leaves no file and no shortcut"
