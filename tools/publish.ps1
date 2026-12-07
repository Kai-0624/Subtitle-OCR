<#
.SYNOPSIS
	Publish the subtitleOCR add-on source to GitHub.

.DESCRIPTION
	Verifies the release artifact against its recorded SHA-256, checks that the
	GitHub repository exists and is reachable, then pushes the local repository.

	The repository must be created first, empty (no README, no .gitignore, no
	licence), at https://github.com/Kai-0624/Subtitle-OCR .

.PARAMETER RemoteUrl
	Git remote to push to. Defaults to the repository used in the store metadata.

.PARAMETER DryRun
	Run every check but do not push.

.EXAMPLE
	powershell -ExecutionPolicy Bypass -File tools\publish.ps1
#>
[CmdletBinding()]
param(
	[string] $RemoteUrl = 'git@github.com:Kai-0624/Subtitle-OCR.git',
	[switch] $DryRun
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Fail([string] $message) {
	Write-Host "ERROR: $message" -ForegroundColor Red
	exit 1
}

# --- 1. The release artifact must match the checksum recorded next to it. ---
$addon = Join-Path $root 'dist\subtitleOCR-0.9.8.nvda-addon'
$checksumFile = "$addon.sha256"
if (-not (Test-Path $addon)) { Fail "missing release artifact: $addon`nRun 'python tools/build.py' first." }
if (-not (Test-Path $checksumFile)) { Fail "missing checksum file: $checksumFile" }

$actual = (Get-FileHash $addon -Algorithm SHA256).Hash
$expected = ([System.IO.File]::ReadAllText($checksumFile)).Trim()
if ($actual -ne $expected) {
	Fail "artifact checksum mismatch.`n  file:     $actual`n  recorded: $expected`nRebuild and re-record the checksum before publishing."
}
Write-Host "artifact : $([System.IO.Path]::GetFileName($addon))"
Write-Host "sha256   : $actual"
Write-Host ("size     : {0:N0} bytes" -f (Get-Item $addon).Length)

# --- 2. The repository must be reachable; this also works for a private repo. ---
if ($RemoteUrl -match '^git@github\.com:(.+?)(?:\.git)?$') {
	$repoPath = $Matches[1]
} elseif ($RemoteUrl -match '^https?://github\.com/(.+?)(?:\.git)?$') {
	$repoPath = $Matches[1]
} else {
	$repoPath = ''
}
$repoPath = $repoPath.Trim('/')
if ($repoPath -notmatch '^[^/]+/[^/]+$') {
	Fail "cannot derive owner/repo from remote URL: $RemoteUrl"
}

git ls-remote --heads $RemoteUrl *> $null
if ($LASTEXITCODE -ne 0) {
	Fail "repository https://github.com/$repoPath not found or not accessible.`nCreate it first (private, empty, no README): https://github.com/new"
}
Write-Host "repository: https://github.com/$repoPath"

# --- 3. Push. ---
if (-not (Test-Path (Join-Path $root '.git'))) { Fail "not a git repository: $root" }

$remotes = @(git remote)
if ($remotes -notcontains 'origin') {
	git remote add origin $RemoteUrl
	Write-Host "added remote origin -> $RemoteUrl"
}
else {
	$current = git remote get-url origin
	if ($current -ne $RemoteUrl) {
		Write-Host "WARNING: origin points at $current; leaving it unchanged." -ForegroundColor Yellow
	}
}

$branch = (git rev-parse --abbrev-ref HEAD).Trim()
if ($branch -ne 'main') { Write-Host "WARNING: current branch is '$branch', pushing it as 'main'." -ForegroundColor Yellow }

$uncommitted = @(git status --porcelain)
if ($uncommitted.Count -gt 0) {
	Write-Host "WARNING: working tree has $($uncommitted.Count) uncommitted change(s)." -ForegroundColor Yellow
}

if ($DryRun) {
	Write-Host "`nDry run: would push '$branch' to $RemoteUrl" -ForegroundColor Cyan
	exit 0
}

Write-Host "`nPushing to $RemoteUrl ..." -ForegroundColor Cyan
git push -u origin "${branch}:main"
if ($LASTEXITCODE -ne 0) {
	Fail @"
push failed. The usual cause is that the GitHub repository is not empty
(it must be created without a README, .gitignore or licence).
Either make it empty, or run:
    git pull --rebase origin main
and then run this script again.
"@
}

Write-Host @"

Source pushed.

Next, create the release that the Add-on Store will download:
  1. https://github.com/$repoPath/releases/new?tag=v0.9.8
  2. Tag: v0.9.8        Title: subtitleOCR 0.9.8
  3. Attach both files from dist\:
       subtitleOCR-0.9.8.nvda-addon
       subtitleOCR-0.9.8.nvda-addon.sha256
  4. Publish the release (not a draft, not a pre-release).

Then submit the store registration form; see docs/store-submission.md.
"@ -ForegroundColor Green
