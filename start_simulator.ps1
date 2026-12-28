# Starts the fake DDS + WindFreak service from any working directory.
[CmdletBinding()]
param(
    [string]$PythonPath = '',
    [int]$WebPort = 18867,
    [int]$DdsPort = 18868,
    [int]$WindfreakPort = 18861,
    [string]$FakeDevices = '0443,0422',
    [string]$FakeComs = 'COM8',
    [string]$ConfigDir = ''
)

$ErrorActionPreference = 'Stop'
$serviceExit = 1
Push-Location -LiteralPath $PSScriptRoot
try {
    if (-not $PythonPath) {
        $PythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    }
    if (-not $ConfigDir) {
        $ConfigDir = Join-Path $PSScriptRoot '.simulator-config'
    }
    $ConfigDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ConfigDir)
    try {
        [System.IO.Directory]::CreateDirectory($ConfigDir) | Out-Null
        $probePath = Join-Path $ConfigDir ([System.IO.Path]::GetRandomFileName())
        $probe = [System.IO.File]::Open($probePath, [System.IO.FileMode]::CreateNew,
                                      [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        $probe.Dispose()
        Remove-Item -LiteralPath $probePath -ErrorAction Stop
    } catch {
        throw "Cannot write config directory '$ConfigDir'. Use -ConfigDir with a writable directory. Details: $($_.Exception.Message)"
    }
    if (-not (Get-Command -Name $PythonPath -CommandType Application -ErrorAction SilentlyContinue)) {
        throw "Python not found: $PythonPath. Create .venv or pass -PythonPath with your Python executable."
    }
    & $PythonPath -c "import rpyc, tornado"
    if ($LASTEXITCODE -ne 0) {
        throw "Missing dependencies. Run: & '$PythonPath' -m pip install tornado rpyc"
    }

    Write-Host 'DDS + WindFreak SIMULATOR (in-memory devices)'
    Write-Host "Web:       http://127.0.0.1:$WebPort/"
    Write-Host "DDS RPyC:  127.0.0.1:$DdsPort (devices: $FakeDevices)"
    Write-Host "WindFreak: 127.0.0.1:$WindfreakPort (COMs: $FakeComs)"
    Write-Host "Config:    $ConfigDir"
    Write-Host 'Press Ctrl+C to stop. Restart resets parameters and faults.'

    $serviceArgs = @(
        '-u', '-m', 'control_service.app',
        '--device-manager', 'fake', '--fake-devices', $FakeDevices,
        '--fake-coms', $FakeComs, '--config-dir', $ConfigDir,
        '--web-host', '127.0.0.1', '--web-port', $WebPort,
        '--rpyc-host', '127.0.0.1', '--rpyc-port', $DdsPort,
        '--windfreak-host', '127.0.0.1', '--windfreak-port', $WindfreakPort
    )
    & $PythonPath @serviceArgs
    $serviceExit = $LASTEXITCODE
} catch {
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
} finally {
    Pop-Location
}
exit $serviceExit
