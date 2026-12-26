#Requires -Version 7.0
<#
.SYNOPSIS
HarneSSS PowerShell bootstrap: acquire, checksum-verify, unpack, and launch the
pinned release installer.

.DESCRIPTION
Mirrors bootstrap.sh. Release metadata comes from release.lock (beside this
script by default). Network downloads accept only HTTPS or exact loopback HTTP
URLs with a numeric port and no userinfo; -Archive uses a local pinned archive
and -Offline resolves the archive beside -Lock without network access. Every
archive is verified by SHA-256 from the lock and validated for traversal,
absolute paths, symlinks, hardlinks, and special files before extraction.

The only published release target is linux-x86_64-v3; this script fails closed
on other hosts until additional platform rows are claimed and published.

.EXAMPLE
pwsh ./install.ps1 -- --dry-run --json --profile recommended

.EXAMPLE
pwsh ./install.ps1 -Offline -Archive ./harness-0.1.0-linux-x86_64-v3.tar.gz -- --yes --profile recommended
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$Lock = (Join-Path $PSScriptRoot 'release.lock'),
    [string]$Url = '',
    [string]$Archive = '',
    [string]$Prefix = '',
    [switch]$Offline,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$InstallArgs = @()
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$script:Tar = '/usr/bin/tar'
$script:Test = '/usr/bin/test'
$script:ExpectedPlatform = 'linux-x86_64-v3'

function Assert-AllowedUrl([string]$Candidate) {
    if ($Candidate -match '\s') {
        throw "refusing URL with whitespace: $Candidate"
    }
    if ($Candidate.StartsWith('https://', [StringComparison]::Ordinal)) {
        if ($Candidate -notmatch '^https://[^/\s]+(/.*)?$') {
            throw "refusing invalid HTTPS URL: $Candidate"
        }
        return
    }
    if ($Candidate.StartsWith('http://', [StringComparison]::Ordinal)) {
        if ($Candidate -match '@') {
            throw "refusing loopback URL with invalid authority: $Candidate"
        }
        $match = [regex]::Match($Candidate, '^http://(127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})(/.*)?$')
        if (-not $match.Success) {
            throw "refusing non-HTTPS/non-loopback URL: $Candidate"
        }
        $port = [int]$match.Groups[2].Value
        if ($port -lt 1 -or $port -gt 65535) {
            throw "refusing loopback URL with invalid port: $Candidate"
        }
        return
    }
    throw "refusing non-HTTPS/non-loopback URL: $Candidate"
}

function Get-Sha256Hex([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Assert-SafeRelativePath([string]$Relative) {
    if ([string]::IsNullOrEmpty($Relative) -or $Relative.StartsWith('/') -or $Relative.Contains('\') -or $Relative.Contains("`0")) {
        throw "unsafe release path: $Relative"
    }
    foreach ($part in $Relative.Split('/')) {
        if ($part -eq '' -or $part -eq '.' -or $part -eq '..') {
            throw "unsafe release path: $Relative"
        }
    }
}

function Invoke-Tar([string[]]$Arguments) {
    $output = @(& $script:Tar @Arguments 2>$null)
    if ($LASTEXITCODE -ne 0) {
        return $null
    }
    return ,$output
}

$tmp = ''
$stage = ''
$backup = ''
$placed = $false
$installing = $false
$exitCode = 0

try {
    if (-not $IsLinux) {
        throw 'unsupported host platform; only linux-x86_64-v3 release archives are published'
    }
    if ([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne [System.Runtime.InteropServices.Architecture]::X64) {
        throw 'unsupported host platform; only linux-x86_64-v3 release archives are published'
    }
    if ($Url -ne '' -and $Archive -ne '') {
        throw '-Url and -Archive are mutually exclusive'
    }
    if ($Url -ne '' -and $Offline) {
        throw '-Url cannot be combined with -Offline'
    }
    if (-not (Test-Path -LiteralPath $Lock -PathType Leaf)) {
        throw "release lock not found: $Lock"
    }
    $lockPath = (Resolve-Path -LiteralPath $Lock).ProviderPath
    $values = @{}
    foreach ($line in [System.IO.File]::ReadAllLines($lockPath)) {
        if ($line -match '^\s*$' -or $line -match '^\s*#') { continue }
        $index = $line.IndexOf('=')
        if ($index -lt 1) {
            throw 'invalid release.lock line'
        }
        $key = $line.Substring(0, $index).Trim()
        $value = $line.Substring($index + 1).Trim()
        if ($key -notin @('version', 'platform', 'channel', 'archive', 'sha256', 'url')) {
            throw "unknown release.lock key: $key"
        }
        if ($values.ContainsKey($key)) {
            throw "duplicate release.lock key: $key"
        }
        $values[$key] = $value
    }
    foreach ($requiredKey in @('version', 'platform', 'archive', 'sha256')) {
        if (-not $values.ContainsKey($requiredKey) -or $values[$requiredKey] -eq '') {
            throw "release.lock is missing $requiredKey="
        }
    }
    $archiveName = $values['archive']
    if ($archiveName -notmatch '^[A-Za-z0-9._-]+$' -or $archiveName -match '\.\.') {
        throw 'invalid archive name in release lock'
    }
    $expected = $values['sha256']
    if ($expected -cnotmatch '^[0-9a-f]{64}$') {
        throw 'release.lock sha256 must be lowercase hex'
    }
    $version = $values['version']
    if ($version -notmatch '^[0-9A-Za-z][0-9A-Za-z.+-]*$') {
        throw 'release.lock has invalid version'
    }
    $platform = $values['platform']
    if ($platform -ne $script:ExpectedPlatform) {
        throw "unsupported release platform: $platform"
    }
    $channel = 'stable'
    if ($values.ContainsKey('channel') -and $values['channel'] -ne '') {
        $channel = $values['channel']
    }
    if ($channel -ne 'stable') {
        throw "release.lock channel is not stable: $channel"
    }

    $downloadUrl = $Url
    if ([string]::IsNullOrEmpty($downloadUrl) -and $values.ContainsKey('url')) {
        $downloadUrl = $values['url']
    }
    if ($downloadUrl -ne '') {
        Assert-AllowedUrl $downloadUrl
    }

    $sourceArchive = ''
    if ($Archive -ne '') {
        $sourceArchive = $Archive
    } elseif ($Offline) {
        $lockDir = [System.IO.Path]::GetDirectoryName($lockPath)
        if ([string]::IsNullOrEmpty($lockDir)) { $lockDir = '.' }
        $sourceArchive = Join-Path $lockDir $archiveName
        if (-not (Test-Path -LiteralPath $sourceArchive -PathType Leaf)) {
            throw "offline mode requires -Archive or $sourceArchive"
        }
    }
    if ($sourceArchive -ne '') {
        if (-not (Test-Path -LiteralPath $sourceArchive -PathType Leaf)) {
            throw "local archive not found: $sourceArchive"
        }
        $archiveItem = Get-Item -LiteralPath $sourceArchive -Force
        if ($archiveItem.LinkType) {
            throw 'local archive must not be a symlink'
        }
    }
    if ($sourceArchive -eq '' -and $downloadUrl -eq '') {
        throw 'release lock has no url and -Url/-Archive was not provided'
    }

    if ($Prefix -eq '') {
        $xdgDataHome = [Environment]::GetEnvironmentVariable('XDG_DATA_HOME')
        if (-not [string]::IsNullOrEmpty($xdgDataHome)) {
            if (-not $xdgDataHome.StartsWith('/')) {
                throw 'XDG_DATA_HOME must be absolute'
            }
            $Prefix = Join-Path $xdgDataHome 'harness'
        } else {
            $homeDir = [Environment]::GetEnvironmentVariable('HOME')
            if ([string]::IsNullOrEmpty($homeDir) -or -not $homeDir.StartsWith('/')) {
                throw 'HOME must be absolute or pass -Prefix'
            }
            $Prefix = Join-Path $homeDir '.local/share/harness'
        }
    }
    if (-not $Prefix.StartsWith('/')) {
        throw '-Prefix must be absolute'
    }
    while ($Prefix.Length -gt 1 -and $Prefix.EndsWith('/')) {
        $Prefix = $Prefix.Substring(0, $Prefix.Length - 1)
    }
    if ($Prefix -eq '/' -or $Prefix -eq '') {
        throw 'refusing to install over /'
    }
    if (Test-Path -LiteralPath $Prefix) {
        $prefixItem = Get-Item -LiteralPath $Prefix -Force
        if ($prefixItem.LinkType) {
            throw 'install prefix must not be a symlink'
        }
        if (-not $prefixItem.PSIsContainer) {
            throw 'install prefix exists and is not a directory'
        }
    } elseif ([System.IO.FileInfo]::new($Prefix).LinkTarget) {
        throw 'install prefix must not be a symlink'
    }

    if (-not (Test-Path -LiteralPath $script:Tar -PathType Leaf)) {
        throw "required tool missing: $script:Tar"
    }
    if (-not (Test-Path -LiteralPath $script:Test -PathType Leaf)) {
        throw "required tool missing: $script:Test"
    }

    $tempRoot = [Environment]::GetEnvironmentVariable('TMPDIR')
    if ([string]::IsNullOrEmpty($tempRoot)) {
        $tempRoot = [System.IO.Path]::GetTempPath()
    }
    if (-not $tempRoot.StartsWith('/')) {
        throw 'TMPDIR must be absolute'
    }
    $tmp = Join-Path $tempRoot ('harness-bootstrap.' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $tmp -Force | Out-Null
    $archivePath = Join-Path $tmp $archiveName

    if ($sourceArchive -ne '') {
        [System.IO.File]::Copy($sourceArchive, $archivePath, $true)
    } else {
        Invoke-WebRequest -Uri $downloadUrl -OutFile $archivePath -MaximumRedirection 0 -NoProxy -TimeoutSec 120 -ErrorAction Stop
        if (-not (Test-Path -LiteralPath $archivePath -PathType Leaf)) {
            throw "download failed: $downloadUrl"
        }
    }

    $actual = Get-Sha256Hex $archivePath
    if (-not [string]::Equals($actual, $expected, [StringComparison]::Ordinal)) {
        throw "SHA-256 verification failed for $archiveName"
    }

    $members = Invoke-Tar @('-tzf', $archivePath)
    if ($null -eq $members) {
        throw 'release archive is not a valid gzip tar'
    }
    if ($members.Count -eq 0) {
        throw 'release archive contains an empty member name'
    }
    foreach ($member in $members) {
        if ($null -eq $member -or $member -eq '') {
            throw 'release archive contains an empty member name'
        }
        if ($member.StartsWith('/')) {
            throw "release archive contains an absolute path: $member"
        }
        if ($member.Contains('\') -or ('/' + $member + '/').Contains('/../')) {
            throw "release archive contains parent traversal: $member"
        }
    }
    $verbose = Invoke-Tar @('-tvzf', $archivePath)
    if ($null -eq $verbose) {
        throw 'release archive is not a valid gzip tar'
    }
    foreach ($line in $verbose) {
        if ([string]::IsNullOrEmpty($line) -or ($line.Substring(0, 1) -ne '-' -and $line.Substring(0, 1) -ne 'd')) {
            throw 'release archive contains symlinks, hardlinks, or special files'
        }
    }

    $parent = [System.IO.Path]::GetDirectoryName($Prefix)
    if (-not [string]::IsNullOrEmpty($parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $stage = "$Prefix.stage.$PID"
    if (Test-Path -LiteralPath $stage) {
        throw "staging directory already exists: $stage"
    }
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    & $script:Tar '-xzf' $archivePath '-C' $stage '--no-same-owner' '--no-same-permissions'
    if ($LASTEXITCODE -ne 0) {
        throw 'release archive extraction failed'
    }

    $requiredFiles = @(
        'harness', 'harness-runtime', 'harness-manager', 'harness-acp', 'harness-native',
        'harness-find', 'harness-find-fd', 'harness-json', 'harness-json-jq', 'harness-pick',
        'harness-pick-fzf', 'harness-diff', 'harness-web-search', 'harness-echo',
        'components.json', 'catalog/SHA256SUMS', 'LICENSE'
    )
    foreach ($requiredFile in $requiredFiles) {
        if (-not (Test-Path -LiteralPath (Join-Path $stage $requiredFile) -PathType Leaf)) {
            throw "release archive is missing $requiredFile"
        }
    }
    & $script:Test '-x' (Join-Path $stage 'harness')
    if ($LASTEXITCODE -ne 0) {
        throw 'release harness is not executable'
    }

    $manifestPath = Join-Path $stage 'components.json'
    $manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
    if ($manifest.format_version -ne 1) {
        throw 'release manifest format is unsupported'
    }
    if ($manifest.version -ne $version) {
        throw 'release manifest version mismatch'
    }
    if ($manifest.channel -ne $channel) {
        throw 'release manifest channel mismatch'
    }
    if ($manifest.platform -ne $platform) {
        throw 'release manifest platform mismatch'
    }
    $manifestFiles = 0
    foreach ($component in @($manifest.components)) {
        foreach ($file in @($component.files)) {
            $relative = [string]$file.path
            Assert-SafeRelativePath $relative
            $target = Join-Path $stage $relative
            if (-not (Test-Path -LiteralPath $target -PathType Leaf)) {
                throw "release manifest file missing: $relative"
            }
            $actual = Get-Sha256Hex $target
            if (-not [string]::Equals($actual, [string]$file.sha256, [StringComparison]::Ordinal)) {
                throw "release manifest checksum mismatch: $relative"
            }
            $length = (Get-Item -LiteralPath $target).Length
            if ([int64]$file.bytes -ne $length) {
                throw "release manifest size mismatch: $relative"
            }
            $manifestFiles += 1
        }
    }
    if ($manifestFiles -eq 0) {
        throw 'release manifest lists no files'
    }

    $catalogDir = Join-Path $stage 'catalog'
    $sumsPath = Join-Path $catalogDir 'SHA256SUMS'
    $verifiedCatalog = 0
    foreach ($line in [System.IO.File]::ReadAllLines($sumsPath)) {
        if ($line -eq '') { continue }
        if ($line -notmatch '^([0-9a-f]{64})  (.+)$') {
            throw 'catalog SHA256SUMS has an invalid line'
        }
        $digest = $Matches[1]
        $relative = $Matches[2]
        Assert-SafeRelativePath $relative
        $target = Join-Path $catalogDir $relative
        if (-not (Test-Path -LiteralPath $target -PathType Leaf)) {
            throw "catalog checksum target missing: $relative"
        }
        $actual = Get-Sha256Hex $target
        if (-not [string]::Equals($actual, $digest, [StringComparison]::Ordinal)) {
            throw 'catalog checksum verification failed'
        }
        $verifiedCatalog += 1
    }
    if ($verifiedCatalog -eq 0) {
        throw 'catalog SHA256SUMS is empty'
    }

    if (Test-Path -LiteralPath $Prefix) {
        $backup = "$Prefix.backup.$PID"
        if (Test-Path -LiteralPath $backup) {
            throw "backup directory already exists: $backup"
        }
        $installing = $true
        Move-Item -LiteralPath $Prefix -Destination $backup
    }
    $installing = $true
    Move-Item -LiteralPath $stage -Destination $Prefix
    $stage = ''
    $placed = $true

    & (Join-Path $Prefix 'harness') 'install' @InstallArgs
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        if (Test-Path -LiteralPath $Prefix) {
            Remove-Item -LiteralPath $Prefix -Recurse -Force
        }
        $placed = $false
        if ($backup -ne '' -and (Test-Path -LiteralPath $backup)) {
            Move-Item -LiteralPath $backup -Destination $Prefix
            $backup = ''
        }
        $installing = $false
    } else {
        $installing = $false
        $placed = $false
        if ($backup -ne '' -and (Test-Path -LiteralPath $backup)) {
            Remove-Item -LiteralPath $backup -Recurse -Force
            $backup = ''
        }
    }
} catch {
    if ($exitCode -eq 0) {
        $exitCode = 1
    }
    [Console]::Error.WriteLine("bootstrap: $($_.Exception.Message)")
} finally {
    if ($tmp -ne '' -and (Test-Path -LiteralPath $tmp)) {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($stage -ne '' -and (Test-Path -LiteralPath $stage)) {
        Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
    }
    if ($backup -ne '' -and (Test-Path -LiteralPath $backup)) {
        if ($installing -or -not (Test-Path -LiteralPath $Prefix)) {
            if (Test-Path -LiteralPath $Prefix) {
                Remove-Item -LiteralPath $Prefix -Recurse -Force -ErrorAction SilentlyContinue
            }
            Move-Item -LiteralPath $backup -Destination $Prefix -ErrorAction SilentlyContinue
        } else {
            Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
        }
    } elseif ($placed -and (Test-Path -LiteralPath $Prefix)) {
        Remove-Item -LiteralPath $Prefix -Recurse -Force -ErrorAction SilentlyContinue
    }
}
exit $exitCode
