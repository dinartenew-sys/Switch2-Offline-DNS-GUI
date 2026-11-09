#Requires -Version 5.1
param(
    [Parameter(Mandatory)]
    [ValidateSet('add', 'remove')]
    [string]$Action,
    [switch]$Elevated
)

$ErrorActionPreference = 'Stop'

if (-not $Elevated) {
    try {
        # A Windows filename cannot contain a double quote. Quoting the full
        # filename keeps spaces and apostrophes literal for PowerShell -File.
        $arguments = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
            '-File', ('"{0}"' -f $PSCommandPath), '-Action', $Action, '-Elevated')
        $process = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') `
            -ArgumentList $arguments -Verb RunAs -WindowStyle Hidden -Wait -PassThru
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
}

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    exit 12
}

function Update-Switch2Firewall {
    $localAddress = '192.168.77.1'
    $remoteAddress = '192.168.77.2'
    $group = 'Switch2 Offline DNS GUI'
    $store = 'PersistentStore'
    $rules = @(
        @{ Name = 'Switch2OfflineDnsGui-53Udp'; DisplayName = 'Switch2 Offline DNS Local Only'; Protocol = 'UDP'; ProtocolNumber = '17'; Port = '53' },
        @{ Name = 'Switch2OfflineDnsGui-80Tcp'; DisplayName = 'Switch2 Offline HTTP Local Only'; Protocol = 'TCP'; ProtocolNumber = '6'; Port = '80' }
    )

    try {
        $existing = @{}
        $names = @($rules.Name)
        foreach ($rule in Get-NetFirewallRule -PolicyStore $store) {
            if ($rule.Name -in $names) {
                if ($rule.Group -ne $group) { return 25 }
                $existing[$rule.Name] = $rule
            }
        }
    }
    catch { return 24 }

    if ($Action -eq 'remove') {
        $failed = $false
        foreach ($rule in $existing.Values) {
            try { $rule | Remove-NetFirewallRule | Out-Null }
            catch { $failed = $true }
        }
        if ($failed) { return 22 }
        return 0
    }

    try {
        # A repeated Add checks both existing rules before making changes.
        foreach ($spec in $rules) {
            if (-not $existing.ContainsKey($spec.Name)) { continue }
            $rule = $existing[$spec.Name]
            $address = Get-NetFirewallAddressFilter -AssociatedNetFirewallRule $rule
            $port = Get-NetFirewallPortFilter -AssociatedNetFirewallRule $rule
            if ($rule.Enabled -ne 'True' -or $rule.Direction -ne 'Inbound' -or $rule.Action -ne 'Allow' -or
                ($address.LocalAddress -join ',') -notin @($localAddress, "$localAddress/32", "$localAddress/255.255.255.255") -or
                ($address.RemoteAddress -join ',') -notin @($remoteAddress, "$remoteAddress/32", "$remoteAddress/255.255.255.255") -or
                [string]$port.Protocol -notin @($spec.Protocol, $spec.ProtocolNumber) -or
                ($port.LocalPort -join ',') -ne $spec.Port) {
                return 23
            }
        }
    }
    catch { return 24 }

    $created = @()
    try {
        foreach ($spec in $rules) {
            if ($existing.ContainsKey($spec.Name)) { continue }
            $created += New-NetFirewallRule -PolicyStore $store -Group $group `
                -Name $spec.Name -DisplayName $spec.DisplayName -Direction Inbound `
                -Action Allow -Enabled True -Profile Any -Protocol $spec.Protocol `
                -LocalAddress $localAddress -RemoteAddress $remoteAddress -LocalPort $spec.Port
        }
    }
    catch {
        $rollbackFailed = $false
        foreach ($rule in $created) {
            try { $rule | Remove-NetFirewallRule | Out-Null }
            catch { $rollbackFailed = $true }
        }
        if ($rollbackFailed) { return 21 }
        return 20
    }

    return 0
}

# Serialize GUI requests across processes, including copies of the GUI.
$mutex = $null
$ownsMutex = $false
try {
    $mutex = [System.Threading.Mutex]::new($false, 'Global\Switch2OfflineDnsGui-Firewall')
    try { $ownsMutex = $mutex.WaitOne([TimeSpan]::FromSeconds(15)) }
    catch [System.Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) { exit 26 }
    exit (Update-Switch2Firewall)
}
catch { exit 26 }
finally {
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    if ($null -ne $mutex) { $mutex.Dispose() }
}
