#Requires -Version 5.1
param(
    [Parameter(Mandatory)]
    [ValidateSet('disable', 'enable')]
    [string]$Action,
    [Parameter(Mandatory)]
    [Guid]$AdapterId,
    [ValidatePattern('^CivSwitchLan-[a-f0-9]{32}$')]
    [string]$DetailPipe,
    [switch]$Elevated
)

$ErrorActionPreference = 'Stop'
$id = $AdapterId.ToString('D')
. (Join-Path $PSScriptRoot 'ipc.ps1')
$script:adapterDetails = [Collections.Generic.List[string]]::new()

function Write-Detail($Message) {
    $text = if ($Message -is [Management.Automation.ErrorRecord]) { $Message.Exception.Message } else { [string]$Message }
    if ($null -ne $script:adapterDetails) { $script:adapterDetails.Add($text) }
    [Console]::Error.WriteLine($text)
}

if (-not $Elevated) {
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $pipe = $null
    try {
        # Use the same, fully qualified script path even when it contains spaces.
        $arguments = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', ('"{0}"' -f $PSCommandPath), '-Action', $Action, '-AdapterId', $id, '-Elevated')
        try {
            $pipeName = 'CivSwitchLan-' + [Guid]::NewGuid().ToString('N')
            $pipe = New-LanDetailPipe $pipeName
            if ($null -ne $pipe) { $arguments += @('-DetailPipe', $pipeName) }
        }
        catch {}
        $process = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') `
            -ArgumentList $arguments -Verb RunAs -WindowStyle Hidden -Wait -PassThru
        if ($null -ne $pipe) {
            try {
                $message = Read-LanDetailPipe $pipe
                if ($message) { [Console]::Error.WriteLine($message) }
            }
            catch {}
        }
        exit $process.ExitCode
    }
    catch {
        for ($cause = $_.Exception; $null -ne $cause; $cause = $cause.InnerException) {
            if ($cause -is [System.ComponentModel.Win32Exception] -and $cause.NativeErrorCode -eq 1223) {
                exit 10
            }
        }
        exit 11
    }
    finally {
        if ($null -ne $pipe) { $pipe.Server.Dispose() }
    }
}

$principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    exit 12
}

# Defense in depth: refuse to touch the adapter currently holding the Switch 2
# profile address, even if the caller's own adapter list were somehow stale.
function Test-HoldsProfileAddress([string]$TargetId) {
    foreach ($iface in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if ($iface.Id -ne $TargetId) { continue }
        foreach ($addr in $iface.GetIPProperties().UnicastAddresses) {
            if ($addr.Address.ToString() -eq '192.168.77.1') { return $true }
        }
    }
    return $false
}

function Get-TargetAdapter {
    $adapters = @(Get-NetAdapter | Where-Object { [string]$_.InterfaceGuid -in @($id, $AdapterId.ToString('B')) })
    if ($adapters.Count -ne 1) { throw 'Windows did not report the selected network adapter.' }
    return $adapters[0]
}

$mutex = $null
$locked = $false
try {
    $mutex = [Threading.Mutex]::new($false, 'Global\CivSwitchLan-Adapter')
    try { $locked = $mutex.WaitOne([TimeSpan]::FromSeconds(12)) }
    catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { exit 64 }

    if (Test-HoldsProfileAddress $id) {
        Write-Detail 'Refused: the selected adapter currently holds the 192.168.77.1 Switch 2 profile address.'
        exit 65
    }

    try {
        $adapter = Get-TargetAdapter
    }
    catch {
        Write-Detail $_
        exit 60
    }

    try {
        if ($Action -eq 'disable') {
            if ($adapter.Status -eq 'Disabled') { exit 0 }
            Disable-NetAdapter -InterfaceGuid $adapter.InterfaceGuid -Confirm:$false -ErrorAction Stop
        }
        else {
            if ($adapter.Status -ne 'Disabled') { exit 0 }
            Enable-NetAdapter -InterfaceGuid $adapter.InterfaceGuid -Confirm:$false -ErrorAction Stop
        }
        exit 0
    }
    catch {
        Write-Detail $_
        exit 61
    }
}
catch {
    Write-Detail $_
    exit 66
}
finally {
    if ($locked) { $mutex.ReleaseMutex() }
    if ($null -ne $mutex) { $mutex.Dispose() }
    if ($DetailPipe -and $script:adapterDetails.Count) { Send-LanDetailPipe $DetailPipe $script:adapterDetails }
}
