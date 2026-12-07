# Runtime self test for the subtitleOCR add-on.
#
# Starts an isolated, completely silent NVDA instance (own config directory,
# "silence" synthesizer, minimal UI, Insert-only NVDA modifier) with the add-on
# and a small harness, waits for the harness result in the log and lets the
# harness quit itself. It never touches the user's own NVDA configuration and
# never sends a global quit command.
#
# The add-on's region editor and result windows take keyboard focus for a
# moment while the test runs, so close other work or expect a brief focus
# change. Starting a second NVDA shuts down the running one, so this script
# always refuses to run while NVDA is running; quit NVDA first.
param(
	# NVDA interface language for the isolated instance, for example "en" or
	# "zh_CN". The add-on follows this language for its interface and help.
	[string]$Language = ''
)
$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $PSScriptRoot
$test = Join-Path $env:TEMP 'subtitleocr-nvda-selftest'
$config = Join-Path $test 'config'
$log = Join-Path $test 'nvda.log'
$nvda = 'C:\Program Files\NVDA\nvda.exe'

if (-not (Test-Path $nvda)) {
	Write-Output "ABORT: NVDA not found at $nvda"
	exit 4
}

if (Get-Process -Name 'nvda' -ErrorAction SilentlyContinue) {
	Write-Output 'ABORT: NVDA is running; quit NVDA before running the runtime self test.'
	exit 4
}

if (Test-Path $test) { Remove-Item $test -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $config 'addons\subtitleOCR') | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $config 'addons\tsSelftest') | Out-Null
Copy-Item (Join-Path $root 'addon\*') (Join-Path $config 'addons\subtitleOCR') -Recurse -Force
Copy-Item (Join-Path $root 'tests\nvda_selftest\*') (Join-Path $config 'addons\tsSelftest') -Recurse -Force

# Marker that enables the test harness.
New-Item -ItemType File -Force -Path (Join-Path $config 'addons\tsSelftest\RUN_SELFTEST') | Out-Null

# Silent, isolated configuration: no speech at all, no start/exit sounds,
# and only the Insert key acts as the NVDA modifier so Caps Lock keeps working.
$ini = @'
[speech]
synth = silence
[[espeak]]
volume = 0
[[oneCore]]
volume = 0
[general]
playStartAndExitSounds = False
showWelcomeDialogAtStartup = False
[keyboard]
NVDAModifierKeys = 4
'@
$utf8 = New-Object System.Text.UTF8Encoding($false)
[IO.File]::WriteAllText((Join-Path $config 'nvda.ini'), $ini, $utf8)

$arguments = @('-c', $config, '-m', '--no-sr-flag', '--debug-logging', '-f', $log)
if ($Language) { $arguments += @('-n', $Language) }
$proc = Start-Process -FilePath $nvda -ArgumentList $arguments -PassThru

$deadline = (Get-Date).AddSeconds(240)
$result = $null
while ((Get-Date) -lt $deadline) {
	Start-Sleep -Milliseconds 500
	if (Test-Path $log) {
		$match = Select-String -Path $log -Pattern 'TS-TEST: RESULT:' -ErrorAction SilentlyContinue | Select-Object -Last 1
		if ($match) { $result = $match.Line; break }
	}
	$proc.Refresh()
	if ($proc.HasExited) { break }
}

# Give the harness time to quit its own instance.
$exitDeadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $exitDeadline) {
	$proc.Refresh()
	if ($proc.HasExited) { break }
	Start-Sleep -Milliseconds 500
}
if (-not $proc.HasExited) {
	try {
		Stop-Process -Id $proc.Id -Force -ErrorAction Stop
	} catch {
		Write-Output "WARNING: could not stop the isolated test instance (PID $($proc.Id)): $($_.Exception.Message)"
	}
}

Write-Output '=== TS-TEST log lines ==='
if (Test-Path $log) {
	Select-String -Path $log -Pattern 'TS-TEST' | ForEach-Object { $_.Line }
} else {
	Write-Output "(no log file at $log)"
}
Write-Output '=== result ==='
if ($result) {
	Write-Output $result
	if ($result -match 'PASS') { exit 0 } else { exit 2 }
} else {
	Write-Output 'NO RESULT (NVDA may have failed to start)'
	if (Test-Path $log) {
		Write-Output '--- log tail ---'
		Get-Content $log -Tail 100
	}
	exit 3
}
