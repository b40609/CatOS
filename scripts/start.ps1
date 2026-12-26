[CmdletBinding()]
param(
    [switch]$NoBrowser,
    [switch]$Rebuild,
    [ValidateRange(1024, 65535)][int]$Port = 8770,
    [ValidateRange(5, 300)][int]$TimeoutSeconds = 40
)

# One command for the whole app: create the virtual environment, install the pinned
# requirements, build the React UI when it is missing or stale, then run CatOS on
# http://127.0.0.1:8770/ in this window (another port: start.bat -Port 8771). Ctrl+C stops it.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$ui = Join-Path $root 'frontend\cat-os-vite'
$url = "http://127.0.0.1:$Port"
$server = $null
$script:setupLock = $null
$script:setupLockOwned = $false

function Get-Json($path, $base = $url) {
    try {
        # Windows PowerShell 5.1 may decode application/json without a charset as Latin-1.
        $response = Invoke-WebRequest -UseBasicParsing -Uri "$base$path" -TimeoutSec 2
        [Text.Encoding]::UTF8.GetString($response.RawContentStream.ToArray()) | ConvertFrom-Json
    } catch { $null }
}

# Runs one slow setup step with its own output visible, then says how long it took.
function Invoke-Step($title, [scriptblock]$action) {
    Write-Host "== $title"
    $watch = [Diagnostics.Stopwatch]::StartNew()
    & $action
    Write-Host ('   done in {0:0} s' -f $watch.Elapsed.TotalSeconds)
}

function Test-PortOccupied {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Parse('127.0.0.1'), $Port)
    $listener.Server.ExclusiveAddressUse = $true
    try { $listener.Start(); return $false } catch { return $true } finally { $listener.Stop() }
}

function Find-Python {
    foreach ($candidate in @(@('py', '-3'), @('python'), @('python3'))) {
        if (-not (Get-Command $candidate[0] -ErrorAction SilentlyContinue)) { continue }
        $rest = @($candidate | Select-Object -Skip 1)
        try {
            $found = & $candidate[0] @rest -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        } catch { continue }
        if ($LASTEXITCODE -eq 0 -and $found -and [version]$found -ge [version]'3.11') { return , $candidate }
    }
    throw 'Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/ and run this again.'
}

function ConvertTo-CanonicalPath($p) {
    $text = [string]$p
    try {
        if ($env:OS -eq 'Windows_NT' -and (Test-Path -LiteralPath $text)) {
            if (-not ('CatOsWinPath' -as [type])) {
                Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class CatOsWinPath {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern int GetLongPathNameW(string shortPath, StringBuilder longPath, int bufferLength);
    public static string GetLongPath(string path) {
        var sb = new StringBuilder(1024);
        int len = GetLongPathNameW(path, sb, sb.Capacity);
        if (len > sb.Capacity) {
            sb = new StringBuilder(len + 1);
            len = GetLongPathNameW(path, sb, sb.Capacity);
        }
        return len > 0 ? sb.ToString() : path;
    }
}
'@
            }
            $text = [CatOsWinPath]::GetLongPath($text)
        }
    } catch { }
    try { return [IO.Path]::GetFullPath($text).TrimEnd('\', '/') } catch { return $text.TrimEnd('\', '/') }
}

function Test-SameWorkspace($left, $right) {
    if (-not $left -or -not $right) { return $false }
    return [string]::Equals((ConvertTo-CanonicalPath $left), (ConvertTo-CanonicalPath $right), [StringComparison]::OrdinalIgnoreCase)
}

function Enter-SetupLock($workspaceRoot) {
    $canonical = (ConvertTo-CanonicalPath $workspaceRoot).ToLowerInvariant()
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes($canonical)
        $hex = -join ($sha.ComputeHash($bytes) | ForEach-Object { $_.ToString('x2') })
    } finally { $sha.Dispose() }
    $lockName = "Local\CatOS-Start-$($hex.Substring(0, 32))"
    $script:setupLock = New-Object System.Threading.Mutex($false, $lockName)
    $acquired = $false
    try {
        $acquired = $script:setupLock.WaitOne(0)
    } catch {
        if ($_.Exception -is [System.Threading.AbandonedMutexException] -or
            $_.Exception.InnerException -is [System.Threading.AbandonedMutexException]) {
            $acquired = $true
        } else {
            throw
        }
    }
    if (-not $acquired) {
        throw 'CatOS is already setting up or starting in another window for this folder. Wait for that window to finish and do not close it.'
    }
    $script:setupLockOwned = $true
}

function Exit-SetupLock {
    if ($script:setupLockOwned -and $script:setupLock) {
        try { $script:setupLock.ReleaseMutex() } catch { }
        $script:setupLockOwned = $false
    }
    if ($script:setupLock) {
        try { $script:setupLock.Dispose() } catch { }
        $script:setupLock = $null
    }
}

function Test-ExistingInstance {
    # 1. Check the requested port first.
    $running = Get-Json '/api/research/version'
    if ($running) {
        if (-not (Test-SameWorkspace $running.workspace $root)) {
            throw "$url is serving another CatOS checkout ($($running.workspace)). It was not stopped."
        }
        Write-Host "CatOS is already running: $url/"
        if ($running.restart_required) { Write-Warning 'Its source changed since it started; stop it and run this again to load the update.' }
        if (-not $NoBrowser) { Start-Process "$url/" }
        return $true
    }
    # 2. Fail fast if the requested port is busy with another program (avoids touching .venv or probing 8770).
    if (Test-PortOccupied) {
        throw "Port $Port is in use by another program. It was not stopped. To use another port: start.bat -Port $(if ($Port -lt 65535) { $Port + 1 } else { 8770 })"
    }
    # 3. Only one CatOS may run on this computer, so a custom port also looks at the default port (8770).
    if ($Port -ne 8770) {
        $defaultUrl = 'http://127.0.0.1:8770'
        $defaultRunning = Get-Json '/api/research/version' $defaultUrl
        if ($defaultRunning -and $defaultRunning.workspace) {
            if (-not (Test-SameWorkspace $defaultRunning.workspace $root)) {
                throw "$defaultUrl is serving another CatOS checkout ($($defaultRunning.workspace)). It was not stopped."
            }
            Write-Host "CatOS is already running: $defaultUrl/"
            if ($defaultRunning.restart_required) { Write-Warning 'Its source changed since it started; stop it and run this again to load the update.' }
            if (-not $NoBrowser) { Start-Process "$defaultUrl/" }
            return $true
        }
        $defaultWorkspace = Get-Json '/api/workspace/version' $defaultUrl
        if ($defaultWorkspace -and $defaultWorkspace.contract -eq 'catos.workspace.v1') {
            throw "$defaultUrl is already running CatOS; only one CatOS may run on this computer. It was not stopped."
        }
    }
    return $false
}

function Test-PythonPackagesMatch($venvPython, $lockFile) {
    $doctorScript = Join-Path $root 'tools\selfhost_doctor.py'
    if (-not (Test-Path -LiteralPath $doctorScript)) { return $false }
    $probe = "import sys; sys.path.insert(0, sys.argv[1]); import selfhost_doctor as d; m = d.lockfile_missing_packages(sys.argv[2]); sys.exit(0 if m == [] else 1)"
    try {
        & $venvPython -B -c $probe (Join-Path $root 'tools') $lockFile 2>$null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

function Test-UiPackagesMatch($uiDir) {
    $checker = Join-Path $root 'scripts\check_ui_lock.mjs'
    if (-not (Test-Path -LiteralPath $checker)) { return $false }
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { return $false }
    try {
        & node $checker $uiDir 2>$null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}

try {
    # 0. Serialize setup/startup per checkout so double-clicking start.bat twice
    # does not race pip install or npm ci on the same .venv / node_modules.
    Enter-SetupLock $root

    # Check for an already-running CatOS or occupied port before creating .venv or installing packages.
    if (Test-ExistingInstance) { exit 0 }

    $venvPython = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venvPython)) {
        Write-Host 'First run: setting up CatOS. This took about 7 minutes on the test computer and can take longer'
        Write-Host 'on a slow connection. Keep this window open; the steps below show their own progress.'
    }

    # 1. Python environment
    if (-not (Test-Path -LiteralPath $venvPython)) {
        $python = Find-Python
        $rest = @($python | Select-Object -Skip 1)
        Invoke-Step 'Creating the Python environment (.venv)' {
            & $python[0] @rest -m venv (Join-Path $root '.venv')
            if ($LASTEXITCODE -ne 0) { throw "python -m venv failed: $LASTEXITCODE" }
        }
    }
    $lockFile = Join-Path $root 'requirements-lock.txt'
    $stamp = Join-Path $root '.venv\.catos-requirements'
    $wanted = (Get-FileHash -LiteralPath $lockFile).Hash
    if (-not (Test-Path -LiteralPath $stamp) -or ([string](Get-Content -LiteralPath $stamp -Raw)).Trim() -ne $wanted) {
        if (Test-PythonPackagesMatch $venvPython $lockFile) {
            Write-Host '== Python packages already match requirements-lock.txt; skipping pip install.'
        } else {
            Invoke-Step 'Installing Python packages (pip; "Installing collected packages" can stay still for minutes)' {
                & $venvPython -m pip install --disable-pip-version-check -r $lockFile
                if ($LASTEXITCODE -ne 0) { throw "pip install failed: $LASTEXITCODE. Check the error above and your Internet connection, then run start.bat again." }
            }
        }
        Set-Content -LiteralPath $stamp -Value $wanted -Encoding ascii
    }

    # 2. React UI: build when missing, or when a source file is newer than the build
    $index = Join-Path $ui 'dist\index.html'
    $needsBuild = $Rebuild -or -not (Test-Path -LiteralPath $index)
    if (-not $needsBuild) {
        $built = (Get-Item -LiteralPath $index).LastWriteTimeUtc
        $sources = @(Get-ChildItem -LiteralPath (Join-Path $ui 'src') -Recurse -File)
        foreach ($name in 'index.html', 'package.json', 'package-lock.json', 'vite.config.ts') {
            $sources += Get-Item -LiteralPath (Join-Path $ui $name)
        }
        $needsBuild = [bool]($sources | Where-Object { $_.LastWriteTimeUtc -gt $built } | Select-Object -First 1)
    }
    if ($needsBuild) {
        if (-not (Get-Command npm.cmd -ErrorAction SilentlyContinue) -or
            -not (Get-Command node.exe -ErrorAction SilentlyContinue) -or
            [version](& node.exe -p 'process.versions.node') -lt [version]'22.12.0') {
            throw 'Building the UI requires Node.js 22.12.0 or newer with npm. Install it from https://nodejs.org/ and run this again.'
        }
        Push-Location -LiteralPath $ui
        try {
            # Reinstall when package-lock.json changed, so updated packages reach existing installs.
            # npm ci empties node_modules first, so a failed install leaves no stamp behind.
            $uiStamp = Join-Path $ui 'node_modules\.catos-package-lock'
            $uiWanted = (Get-FileHash -LiteralPath (Join-Path $ui 'package-lock.json')).Hash
            if (-not (Test-Path -LiteralPath $uiStamp) -or
                ([string](Get-Content -LiteralPath $uiStamp -Raw)).Trim() -ne $uiWanted) {
                if (Test-UiPackagesMatch $ui) {
                    Write-Host '== UI packages already match package-lock.json; skipping npm ci.'
                } else {
                    Invoke-Step 'Installing UI packages (npm ci)' {
                        & npm.cmd ci
                        if ($LASTEXITCODE -ne 0) { throw "npm ci failed: $LASTEXITCODE. Check the error above and your Internet connection, then run start.bat again." }
                    }
                }
                Set-Content -LiteralPath $uiStamp -Value $uiWanted -Encoding ascii
            }
            Invoke-Step 'Building the UI' {
                & npm.cmd run build
                if ($LASTEXITCODE -ne 0) { throw "npm run build failed: $LASTEXITCODE" }
            }
        } finally { Pop-Location }
    }

    # 3. Server: re-check right before starting in case another instance grabbed the port during setup.
    if (Test-ExistingInstance) { exit 0 }

    $server = Start-Process -FilePath $venvPython -ArgumentList @('-B', '-m', 'catos.workspace_api', '--port', $Port) `
        -WorkingDirectory $root -NoNewWindow -PassThru
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $ready = $null
    do {
        $server.Refresh()
        if ($server.HasExited) { throw "CatOS exited during startup: $($server.ExitCode)" }
        $ready = Get-Json '/api/workspace/version'
        if ($ready) { break }
        Start-Sleep -Milliseconds 300
    } while ([DateTime]::UtcNow -lt $deadline)
    if (-not $ready) { throw 'CatOS did not become ready in time.' }
    Exit-SetupLock
    Write-Host "CatOS ready: $url/   (Ctrl+C to stop)"
    if (-not $NoBrowser) { Start-Process "$url/" }
    $server.WaitForExit()
    exit $server.ExitCode
} catch {
    Write-Error $_ -ErrorAction Continue
    exit 1
} finally {
    Exit-SetupLock
    if ($server) {
        $server.Refresh()
        if (-not $server.HasExited) { Stop-Process -Id $server.Id -ErrorAction SilentlyContinue }
    }
}
