#Requires -Version 5.1
# -Elevated is accepted but unused: the app runs as administrator and older command lines still pass it.
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSReviewUnusedParameter', 'Elevated')]
param(
    [Parameter(Mandatory)]
    [ValidateSet('add', 'remove')]
    [string]$Action,
    # Dual-network mode: tie the rules to the offline adapter so nothing listens on the internet side.
    [ValidatePattern('^[^\x00-\x1f\x7f]{0,255}$')]
    [string]$InterfaceAlias,
    # The LAN profile the rules allow: traffic from the Switch (remote) to this PC (local).
    # The defaults keep older command lines and the historical profile working.
    [ValidatePattern('^((25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)$')]
    [string]$LocalAddress = '192.168.77.1',
    [ValidatePattern('^((25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)$')]
    [string]$RemoteAddress = '192.168.77.2',
    # The listener ports set in Advanced settings; the rule names stay fixed so that
    # Remove always finds them.
    [ValidateRange(1, 65535)]
    [int]$DnsPort = 53,
    [ValidateRange(1, 65535)]
    [int]$HttpPort = 80,
    [switch]$Elevated
)

$ErrorActionPreference = 'Stop'

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    exit 12
}

function Update-Switch2Firewall([string]$Action, [string]$InterfaceAlias, [string]$LocalAddress, [string]$RemoteAddress,
    [int]$DnsPort, [int]$HttpPort) {
    $group = 'Switch2 Offline DNS GUI'
    $store = 'PersistentStore'
    $rules = @(
        @{ Name = 'Switch2OfflineDnsGui-53Udp'; DisplayName = 'Switch2 Offline DNS Local Only'; Protocol = 'UDP'; ProtocolNumber = '17'; Port = [string]$DnsPort },
        @{ Name = 'Switch2OfflineDnsGui-80Tcp'; DisplayName = 'Switch2 Offline HTTP Local Only'; Protocol = 'TCP'; ProtocolNumber = '6'; Port = [string]$HttpPort }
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
            $interface = @((Get-NetFirewallInterfaceFilter -AssociatedNetFirewallRule $rule).InterfaceAlias)
            $expectedInterface = if ($InterfaceAlias) { $InterfaceAlias } else { 'Any' }
            if (($interface -join ',') -ne $expectedInterface) { return 23 }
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
            $arguments = @{
                PolicyStore = $store; Group = $group; Name = $spec.Name; DisplayName = $spec.DisplayName
                Direction = 'Inbound'; Action = 'Allow'; Enabled = 'True'; Profile = 'Any'
                Protocol = $spec.Protocol; LocalAddress = $localAddress; RemoteAddress = $remoteAddress
                LocalPort = $spec.Port
            }
            if ($InterfaceAlias) { $arguments.InterfaceAlias = $InterfaceAlias }
            $created += New-NetFirewallRule @arguments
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
    exit (Update-Switch2Firewall -Action $Action -InterfaceAlias $InterfaceAlias -LocalAddress $LocalAddress -RemoteAddress $RemoteAddress -DnsPort $DnsPort -HttpPort $HttpPort)
}
catch { exit 26 }
finally {
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    if ($null -ne $mutex) { $mutex.Dispose() }
}
