#Requires -Version 5.1
# -Elevated is accepted but unused: the app runs as administrator and older command lines still pass it.
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSReviewUnusedParameter', 'Elevated')]
param(
    [Parameter(Mandatory)]
    [ValidateSet('disable', 'enable')]
    [string]$Action,
    [Parameter(Mandatory)]
    [Guid]$AdapterId,
    # The profile address this helper must never disable an adapter for; the
    # default keeps older command lines and the historical profile working.
    [string]$ProfileIp = '192.168.77.1',
    [switch]$Elevated
)

$ErrorActionPreference = 'Stop'
# Python decodes this helper's stderr as UTF-8.
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$id = $AdapterId.ToString('D')

function Write-Detail($Message) {
    $text = if ($Message -is [Management.Automation.ErrorRecord]) { $Message.Exception.Message } else { [string]$Message }
    [Console]::Error.WriteLine($text)
}

$principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    exit 12
}

# .NET reports NetworkInterface.Id with braces ({...}) while the app passes the plain
# form, so compare the parsed GUID values; a string compare never matches.
function Test-SameAdapterId([string]$InterfaceId, [Guid]$Expected) {
    $parsed = [Guid]::Empty
    return [Guid]::TryParse($InterfaceId, [ref]$parsed) -and $parsed -eq $Expected
}

# Defense in depth: refuse to touch the adapter currently holding the Switch 2
# profile address, even if the caller's own adapter list were somehow stale.
function Test-HoldsProfileAddress([Guid]$TargetId) {
    foreach ($iface in [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
        if (-not (Test-SameAdapterId $iface.Id $TargetId)) { continue }
        foreach ($addr in $iface.GetIPProperties().UnicastAddresses) {
            if ($addr.Address.ToString() -eq $ProfileIp) { return $true }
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

    if (Test-HoldsProfileAddress $AdapterId) {
        Write-Detail "Refused: the selected adapter currently holds the $ProfileIp Switch 2 profile address."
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
            Disable-NetAdapter -InputObject $adapter -Confirm:$false -ErrorAction Stop
        }
        else {
            if ($adapter.Status -ne 'Disabled') { exit 0 }
            Enable-NetAdapter -InputObject $adapter -Confirm:$false -ErrorAction Stop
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
}
