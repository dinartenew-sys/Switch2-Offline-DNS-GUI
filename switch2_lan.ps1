#Requires -Version 5.1
# -Elevated is accepted but unused: the app runs as administrator and older command lines still pass it.
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSReviewUnusedParameter', 'Elevated')]
param(
    [Parameter(Mandatory)]
    [ValidateSet('apply', 'restore', 'renew', 'cleanup')]
    [string]$Action,
    [Parameter(Mandatory)]
    [Guid]$AdapterId,
    # The profile address and subnet to apply. Defaults keep older command lines
    # (and the historical 192.168.77.1/24 profile) working unchanged.
    [string]$TargetIp = '192.168.77.1',
    [ValidateRange(16, 30)]
    [int]$TargetPrefix = 24,
    # Dual-network mode: refuse an adapter with a default gateway, because there it is
    # the one carrying the PC's internet. Off otherwise: applying the profile to the
    # adapter on the dock's router is the normal flow, and Restore puts the gateway back.
    [switch]$RefuseInternetAdapter,
    [switch]$Elevated
)

$ErrorActionPreference = 'Stop'
# Python decodes this helper's stderr as UTF-8.
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$id = $AdapterId.ToString('D')

$principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    exit 12
}

$targetIp = $TargetIp
$maskBits = ('1' * $TargetPrefix).PadRight(32, '0')
$targetMask = (0..3 | ForEach-Object { [Convert]::ToByte($maskBits.Substring($_ * 8, 8), 2) }) -join '.'
$backupKey = 'SOFTWARE\CivSwitchLan'
$ipv4Key = 'SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\' + $AdapterId.ToString('B')
$netsh = Join-Path ([Environment]::SystemDirectory) 'netsh.exe'

function Get-SelectedAdapter {
    $adapters = @(Get-NetAdapter -Physical | Where-Object {
        [string]$_.InterfaceGuid -in @($id, $AdapterId.ToString('B')) -and $_.InterfaceType -eq 6 -and
        $_.HardwareInterface -and -not $_.Virtual -and $_.NdisPhysicalMedium -in @(0, 14)
    })
    if ($adapters.Count -ne 1 -or $adapters[0].InterfaceIndex -le 0) {
        throw 'The selected physical Ethernet adapter is unavailable.'
    }
    return $adapters[0]
}

function Get-SelectedIpSnapshot([uint32]$Index) {
    $interfaces = @([Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | Where-Object {
        [string]$_.Id -in @($id, $AdapterId.ToString('B'))
    })
    if ($interfaces.Count -ne 1) { throw 'Windows did not report the selected Ethernet adapter.' }
    $properties = $interfaces[0].GetIPProperties()
    if ($properties.GetIPv4Properties().Index -ne $Index) {
        throw 'The selected Ethernet adapter IPv4 interface changed.'
    }
    return [pscustomobject]@{
        OperationalStatus = $interfaces[0].OperationalStatus
        Properties = $properties
    }
}

function Test-IPv4([string]$Address) {
    $parsed = $null
    return $Address -match '^(?:\d{1,3}\.){3}\d{1,3}$' -and
        [Net.IPAddress]::TryParse($Address, [ref]$parsed) -and
        $parsed.ToString() -eq $Address
}

function Get-PrefixLength([string]$Mask) {
    if (-not (Test-IPv4 $Mask)) { throw 'Unrecognized IPv4 subnet mask.' }
    $bits = -join ([Net.IPAddress]::Parse($Mask).GetAddressBytes() | ForEach-Object {
        [Convert]::ToString($_, 2).PadLeft(8, '0')
    })
    if ($bits -notmatch '^1+0*$') { throw 'The IPv4 subnet mask is not contiguous.' }
    return $bits.TrimEnd('0').Length
}

function Assert-Configuration($Config) {
    if ($Config.Version -ne 1 -or $Config.AdapterId -ne $id -or
        $Config.Mode -notin @('dhcp', 'static') -or $Config.Register -notin @('none', 'primary', 'both')) {
        throw 'Invalid saved adapter configuration.'
    }
    if ($Config.Mode -eq 'dhcp' -and ($Config.Address -or $Config.Mask -or $Config.Gateway)) {
        throw 'Mixed static IPv4 and DHCP settings are not supported.'
    }
    if ($Config.Mode -eq 'static') {
        if (-not (Test-IPv4 $Config.Address) -or $Config.Address -eq '0.0.0.0') {
            throw 'A single static IPv4 address is required.'
        }
        $null = Get-PrefixLength $Config.Mask
        if ($Config.Gateway -and -not (Test-IPv4 $Config.Gateway)) {
            throw 'Invalid IPv4 gateway address.'
        }
    }
    if ([string]$Config.GatewayMetric -notmatch '^\d{1,5}$' -or [int]$Config.GatewayMetric -gt 65535) {
        throw 'Invalid IPv4 gateway metric.'
    }
    foreach ($server in $Config.Dns) {
        if (-not (Test-IPv4 $server) -or $server -eq '0.0.0.0') { throw 'Invalid static IPv4 DNS address.' }
    }
}

function Read-Configuration([uint32]$Index, [switch]$AllowEmptyStatic) {
    $properties = $script:registry.OpenSubKey($ipv4Key)
    if ($null -eq $properties) { throw 'Windows did not provide the adapter IPv4 configuration.' }
    try {
        $dhcp = $properties.GetValue('EnableDHCP')
        $addresses = @($properties.GetValue('IPAddress', @()) | Where-Object { $_ -and $_ -ne '0.0.0.0' })
        $masks = @($properties.GetValue('SubnetMask', @()) | Where-Object { $_ -and $_ -ne '0.0.0.0' })
        $gateways = @($properties.GetValue('DefaultGateway', @()) | Where-Object { $_ -and $_ -ne '0.0.0.0' })
        $metrics = @($properties.GetValue('DefaultGatewayMetric', @()) | Where-Object { "$_" -ne '' })
        $manualDns = @((@($properties.GetValue('NameServer', '')) -join ',') -split '[,\s]+' | Where-Object { $_ })
        $registration = $properties.GetValue('RegistrationEnabled', 1)
        $registerAdapterName = $properties.GetValue('RegisterAdapterName', 0)
    }
    finally {
        $properties.Dispose()
    }
    if ($null -eq $dhcp -or $dhcp -notin @(0, 1) -or
        $addresses.Count -gt 1 -or $masks.Count -gt 1 -or $gateways.Count -gt 1 -or $metrics.Count -gt 1) {
        throw 'Only DHCP or one static IPv4 address and gateway are supported.'
    }
    if ($registration -notin @(0, 1) -or $registerAdapterName -notin @(0, 1) -or
        ($registration -eq 0 -and $registerAdapterName -eq 1)) {
        throw 'The DNS registration configuration cannot be safely restored.'
    }
    # Verify the address created by the app in PersistentStore when it
    # is absent from the legacy interface registry values.
    if ($dhcp -eq 0 -and -not ($addresses.Count -or $masks.Count)) {
        $savedAddresses = @(Read-ExistingItems { Get-NetIPAddress -AddressFamily IPv4 -PolicyStore PersistentStore } |
            Where-Object { $_.InterfaceIndex -eq $Index })
        if ($savedAddresses.Count) {
            $savedAddress = $savedAddresses[0]
            if ($savedAddresses.Count -ne 1 -or [string]$savedAddress.PrefixOrigin -notin @('Manual', '1') -or
                [string]$savedAddress.Type -notin @('Unicast', '1') -or $savedAddress.SkipAsSource -or
                $savedAddress.IPAddress -ne $targetIp -or $savedAddress.PrefixLength -ne $TargetPrefix) {
                throw 'An additional or advanced IPv4 address is saved on the selected adapter.'
            }
            $addresses = @($targetIp)
            $masks = @($targetMask)
        }
    }
    $register = if ($registration -eq 0) { 'none' }
        elseif ($registerAdapterName -eq 1) { 'both' } else { 'primary' }
    $config = [pscustomobject]@{
        Version = 1
        AdapterId = $id
        Mode = if ($dhcp -eq 1) { 'dhcp' } else { 'static' }
        Address = [string]$addresses[0]
        Mask = [string]$masks[0]
        Gateway = [string]$gateways[0]
        GatewayMetric = if ($gateways.Count -and $metrics.Count) { [string]$metrics[0] } else { '0' }
        Dns = $manualDns
        Register = $register
    }
    # Only the Restore path can recover an empty static state using a validated backup.
    if (-not ($AllowEmptyStatic -and $config.Mode -eq 'static' -and
        -not ($addresses.Count -or $masks.Count -or $gateways.Count -or $metrics.Count -or $manualDns.Count))) {
        Assert-Configuration $config
    }
    return $config
}

function Test-SameConfiguration($Actual, $Expected) {
    return $Actual.Mode -eq $Expected.Mode -and $Actual.Address -eq $Expected.Address -and
        $Actual.Mask -eq $Expected.Mask -and $Actual.Gateway -eq $Expected.Gateway -and
        [int]$Actual.GatewayMetric -eq [int]$Expected.GatewayMetric -and
        ($Actual.Dns -join ',') -eq ($Expected.Dns -join ',') -and $Actual.Register -eq $Expected.Register
}

function Read-ExistingItems([scriptblock]$Read) {
    try { & $Read }
    catch {
        # A store with no addresses or routes can be reported as ObjectNotFound.
        if ($_.FullyQualifiedErrorId -notlike 'CmdletizationQuery_NotFound*') { throw }
    }
}

function Read-DhcpGateways {
    $properties = $script:registry.OpenSubKey($ipv4Key)
    if ($null -eq $properties) { throw 'Windows did not report the DHCP gateway settings.' }
    try {
        $properties.GetValue('DhcpDefaultGateway', @()) | Where-Object { Test-IPv4 $_ }
    }
    finally {
        $properties.Dispose()
    }
}

function Assert-SupportedLiveSettings($Adapter, $Config) {
    $index = $Adapter.InterfaceIndex
    $dhcp = $Config.Mode -eq 'dhcp'
    $emptyStatic = -not $dhcp -and -not $Config.Address
    $properties = (Get-SelectedIpSnapshot $index).Properties
    $ipv4 = $properties.GetIPv4Properties()
    if ($ipv4.IsDhcpEnabled -ne $dhcp) { throw 'Active IPv4 settings differ from the saved configuration.' }
    $automaticAddress = $null
    if ($dhcp -or $emptyStatic) {
        $liveAddresses = @($properties.UnicastAddresses | Where-Object { $_.Address.AddressFamily -eq 'InterNetwork' })
        if ($ipv4.IsAutomaticPrivateAddressingActive -and $liveAddresses.Count -eq 1 -and
            $liveAddresses[0].Address.ToString() -like '169.254.*' -and $liveAddresses[0].PrefixLength -eq 16) {
            $automaticAddress = $liveAddresses[0].Address.ToString()
        }
        if ($emptyStatic -and $liveAddresses.Count -and -not $automaticAddress) {
            throw 'An unexpected IPv4 address is active on the selected adapter.'
        }
    }

    # A setting in either store that is absent from the snapshot must not be removed.
    foreach ($store in @('ActiveStore', 'PersistentStore')) {
        $addresses = Read-ExistingItems { Get-NetIPAddress -AddressFamily IPv4 -PolicyStore $store } | Where-Object {
            $_.InterfaceIndex -eq $index
        }
        foreach ($address in $addresses) {
            if (-not $emptyStatic -and [string]$address.PrefixOrigin -notin @('Manual', '1')) { continue }
            $ordinaryAddress = -not $address.SkipAsSource -and [string]$address.Type -in @('Unicast', '1')
            if ($ordinaryAddress -and ($dhcp -or $emptyStatic) -and $store -eq 'ActiveStore' -and
                $automaticAddress -and $address.IPAddress -eq $automaticAddress -and $address.PrefixLength -eq 16) { continue }
            if ($ordinaryAddress -and -not $dhcp -and -not $emptyStatic -and $address.IPAddress -eq $Config.Address -and
                $address.PrefixLength -eq (Get-PrefixLength $Config.Mask)) { continue }
            throw 'An additional or advanced IPv4 address is configured.'
        }
        $routes = Read-ExistingItems { Get-NetRoute -AddressFamily IPv4 -PolicyStore $store } | Where-Object {
            $_.InterfaceIndex -eq $index -and $_.DestinationPrefix -eq '0.0.0.0/0'
        }
        # Windows can label a DHCP default route NetMgmt. Confirm the lease gateway instead of the label.
        $dhcpGateways = if ($dhcp -and $store -eq 'ActiveStore' -and $routes) { @(Read-DhcpGateways) }
        foreach ($route in $routes) {
            if ($dhcp -and $store -eq 'ActiveStore' -and $route.NextHop -in $dhcpGateways) { continue }
            if (-not $dhcp -and -not $emptyStatic -and $route.NextHop -eq $Config.Gateway) { continue }
            throw 'An additional default IPv4 route is configured.'
        }
    }
}

function Test-DefaultRoute([uint32]$Index) {
    # An active default route (IPv4 or IPv6) means the adapter carries the PC's internet connection.
    foreach ($prefix in @('0.0.0.0/0', '::/0')) {
        $routes = @(Read-ExistingItems { Get-NetRoute -DestinationPrefix $prefix -PolicyStore ActiveStore } |
            Where-Object { $_.InterfaceIndex -eq $Index })
        if ($routes.Count) { return $true }
    }
    return $false
}

function Test-AddressInUse([string]$Address, [uint32]$Index) {
    foreach ($store in @('ActiveStore', 'PersistentStore')) {
        $owners = @(Read-ExistingItems { Get-NetIPAddress -AddressFamily IPv4 -PolicyStore $store } | Where-Object {
            $_.IPAddress -eq $Address -and $_.InterfaceIndex -ne $Index
        })
        if ($owners.Count) { return $true }
    }
    return $false
}

function Get-ManualIPv4Entries([uint32]$Index) {
    foreach ($store in @('ActiveStore', 'PersistentStore')) {
        Read-ExistingItems { Get-NetIPAddress -AddressFamily IPv4 -PolicyStore $store } | Where-Object {
            $_.InterfaceIndex -eq $Index -and [string]$_.PrefixOrigin -in @('Manual', '1')
        } | ForEach-Object { [pscustomobject]@{ Store = $store; Address = $_ } }
    }
}

function Test-ToolkitAddressConflict([uint32]$Index) {
    # The one conflict a cleanup may fix: Windows has automatic IPv4 turned back on but
    # still holds the profile address this toolkit applied. Any other manual address,
    # or the static profile still in force, is left for the user, never removed.
    $snapshot = Get-SelectedIpSnapshot $Index
    if ($snapshot.Properties.GetIPv4Properties().IsDhcpEnabled -ne $true) { return $false }
    $entries = @(Get-ManualIPv4Entries $Index)
    if (-not $entries.Count) { return $false }
    foreach ($entry in $entries) {
        if ($entry.Address.IPAddress -ne $targetIp -or $entry.Address.PrefixLength -ne $TargetPrefix) { return $false }
    }
    return $true
}

function Assert-SelectedAdapterIndex([uint32]$Index) {
    if ((Get-SelectedAdapter).InterfaceIndex -ne $Index) { throw 'The adapter index changed.' }
}

function Invoke-AdapterNetsh([uint32]$Index, [string[]]$Arguments) {
    Assert-SelectedAdapterIndex $Index
    $operation, $item, $settings = $Arguments
    $output = & $netsh interface ipv4 $operation $item "name=$Index" @settings
    if ($LASTEXITCODE -ne 0) {
        $details = ($output -join ' ').Trim()
        throw "Windows rejected the IPv4 $operation $item command. $details"
    }
}

function Set-AddressConfiguration($Config, [uint32]$Index, $Current) {
    $currentIsProfile = $Current.Address -eq $targetIp -and $Current.Mask -eq $targetMask -and -not $Current.Gateway
    if ($Config.Mode -eq 'dhcp' -and $Current -and (-not $Current.Address -or $currentIsProfile)) {
        if ($currentIsProfile) {
            foreach ($store in @('PersistentStore', 'ActiveStore')) {
                $address = Read-ExistingItems { Get-NetIPAddress -AddressFamily IPv4 -PolicyStore $store } |
                    Where-Object { $_.InterfaceIndex -eq $Index -and $_.IPAddress -eq $targetIp }
                if ($address) {
                    Assert-SelectedAdapterIndex $Index
                    $null = Remove-NetIPAddress -InterfaceIndex $Index -AddressFamily IPv4 -IPAddress $targetIp -PolicyStore $store -Confirm:$false -ErrorAction Stop
                }
            }
        }
        Assert-SelectedAdapterIndex $Index
        $null = Set-NetIPInterface -InterfaceIndex $Index -AddressFamily IPv4 -Dhcp Enabled -Confirm:$false -ErrorAction Stop
    }
    elseif ($Config.Mode -eq 'dhcp') {
        Invoke-AdapterNetsh $Index @('set', 'address', 'source=dhcp')
    }
    elseif ($Current.Mode -eq 'dhcp' -and $Config.Address -eq $targetIp -and
        $Config.Mask -eq $targetMask -and -not $Config.Gateway) {
        $prefix = Get-PrefixLength $Config.Mask
        Assert-SelectedAdapterIndex $Index
        $null = New-NetIPAddress -InterfaceIndex $Index -AddressFamily IPv4 -IPAddress $Config.Address -PrefixLength $prefix -Confirm:$false -ErrorAction Stop
    }
    else {
        $gateway = if ($Config.Gateway) { $Config.Gateway } else { 'none' }
        $arguments = @('set', 'address', 'source=static', "address=$($Config.Address)",
            "mask=$($Config.Mask)", "gateway=$gateway", 'store=persistent')
        if ($Config.Gateway) { $arguments += "gwmetric=$($Config.GatewayMetric)" }
        Invoke-AdapterNetsh $Index $arguments
    }
}

function Set-Configuration($Config, [uint32]$Index, $Current) {
    if (-not $Current -or -not (Test-SameConfiguration $Current $Config)) {
        Set-AddressConfiguration $Config $Index $Current
    }
    $servers = @($Config.Dns)
    $automaticDns = $Config.Mode -eq 'dhcp' -and $servers.Count -eq 0
    # An empty manual list can also mean static DNS with no servers.
    if (-not $automaticDns -and $Current -and
        ($Current.Dns -join ',') -eq ($Config.Dns -join ',') -and
        $Current.Register -eq $Config.Register) { return }
    $register = "register=$($Config.Register)"
    if ($servers.Count) {
        Invoke-AdapterNetsh $Index @('set', 'dnsservers', 'source=static', "address=$($servers[0])", $register, 'validate=no')
        for ($i = 1; $i -lt $servers.Count; $i++) {
            Invoke-AdapterNetsh $Index @('add', 'dnsservers', "address=$($servers[$i])", "index=$($i + 1)", 'validate=no')
        }
    }
    elseif ($automaticDns) {
        Invoke-AdapterNetsh $Index @('set', 'dnsservers', 'source=dhcp', $register, 'validate=no')
    }
    else {
        Invoke-AdapterNetsh $Index @('set', 'dnsservers', 'source=static', 'address=none', $register, 'validate=no')
    }
}

function Wait-StaticIPv4($Expected, [uint32]$Index) {
    $prefix = Get-PrefixLength $Expected.Mask
    $addressText = '{0}/{1}' -f $Expected.Address, $prefix
    # Windows IPv4 duplicate-address detection normally takes about three seconds.
    # Poll the live interface for up to ten seconds without changing its settings.
    for ($attempt = 0; $attempt -le 20; $attempt++) {
        if ($attempt) { Start-Sleep -Milliseconds 500 }
        $snapshot = Get-SelectedIpSnapshot $Index
        $addresses = @($snapshot.Properties.UnicastAddresses | Where-Object {
            $_.Address.ToString() -eq $Expected.Address
        })
        if ($addresses.Count -gt 1) {
            throw "Windows reported multiple entries for $($Expected.Address) on the selected adapter."
        }
        $address = $addresses[0]
        $state = [string]$address.DuplicateAddressDetectionState
        if ($state -eq 'Duplicate') {
            throw "Windows marked $addressText as a duplicate. Check for another device using this address."
        }
        $failure = $null
        if ($address -and $address.PrefixLength -ne $prefix) {
            $failure = "Windows reported $($Expected.Address)/$($address.PrefixLength) instead of $addressText."
        }
        elseif ($snapshot.OperationalStatus -ne 'Up') {
            $pending = "The Ethernet link is $($snapshot.OperationalStatus). Windows saved $addressText and is waiting for the link."
        }
        elseif (-not $address) {
            $pending = "The Ethernet link is up, but Windows has yet to list $addressText on the selected adapter."
        }
        elseif ($state -eq 'Preferred') {
            return
        }
        elseif ($state -eq 'Tentative') {
            $pending = "Windows is still checking $addressText for duplicates. Address state is Tentative."
        }
        else {
            $failure = "Windows reported an unusable address state ($state) for $addressText."
        }
    }
    if ($failure) { throw $failure }
    return $pending
}

function Confirm-ConfigurationApplied($Expected, [uint32]$Index) {
    for ($attempt = 1; $attempt -le 5; $attempt++) {
        try {
            $adapter = Get-SelectedAdapter
            if ($adapter.InterfaceIndex -ne $Index -or
                -not (Test-SameConfiguration (Read-Configuration $Index) $Expected)) {
                throw 'Windows did not report the expected persistent IPv4 settings.'
            }
            Assert-SupportedLiveSettings $adapter $Expected
            break
        }
        catch {
            if ($attempt -eq 5) { throw }
            Start-Sleep -Milliseconds 300
        }
    }
    if ($Expected.Mode -eq 'static') {
        $pending = Wait-StaticIPv4 $Expected $Index
        if (-not (Test-SameConfiguration (Read-Configuration $Index) $Expected)) {
            throw 'The persistent IPv4 settings changed while waiting for the address.'
        }
        return $pending
    }
}

function Write-Detail($Message) {
    $text = if ($Message -is [Management.Automation.ErrorRecord]) { $Message.Exception.Message }
        else { [string]$Message }
    [Console]::Error.WriteLine($text)
}

function Test-UsableRouterIPv4([Net.IPAddress]$Address) {
    if ($null -eq $Address -or $Address.AddressFamily -ne 'InterNetwork') { return $false }
    $bytes = $Address.GetAddressBytes()
    return $bytes[0] -gt 0 -and $bytes[0] -lt 224 -and $bytes[0] -ne 127 -and
        -not ($bytes[0] -eq 169 -and $bytes[1] -eq 254)
}

function Test-RouterReady($Properties) {
    # A usable (non-169.254) address and a router gateway; says nothing about DNS.
    $address = @($Properties.UnicastAddresses | Where-Object {
        [string]$_.DuplicateAddressDetectionState -eq 'Preferred' -and (Test-UsableRouterIPv4 $_.Address)
    })
    $gateway = @($Properties.GatewayAddresses | Where-Object { Test-UsableRouterIPv4 $_.Address })
    return [bool]($address.Count -and $gateway.Count)
}

function Invoke-AdapterIpconfig([string]$Verb, [string]$Name) {
    # Always names the adapter: a bare ipconfig /release or /renew would act on every adapter,
    # including the internet one in dual-network mode.
    $process = [Diagnostics.Process]::new()
    try {
        $process.StartInfo.FileName = Join-Path ([Environment]::SystemDirectory) 'ipconfig.exe'
        $process.StartInfo.Arguments = '/{0} "{1}"' -f $Verb, $Name
        $process.StartInfo.UseShellExecute = $false
        $process.StartInfo.CreateNoWindow = $true
        $process.StartInfo.RedirectStandardOutput = $true
        $process.StartInfo.RedirectStandardError = $true
        if (-not $process.Start()) { throw "Windows could not start the IPv4 $Verb request." }
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if (-not $process.WaitForExit(20000)) {
            try { $process.Kill(); $null = $process.WaitForExit(1000) } catch {}
            Write-Detail "Windows did not finish the Ethernet IPv4 $Verb within 20 seconds."
            return 52
        }
        if ($process.ExitCode -ne 0) {
            if ([Threading.Tasks.Task]::WaitAll([Threading.Tasks.Task[]]@($stdout, $stderr), 500)) {
                $output = if ($stderr.Result.Trim()) { $stderr.Result } else { $stdout.Result }
                $detail = $output -split '\r?\n' |
                    Where-Object { $_.Trim() } | Select-Object -Last 1
                if ($detail) { Write-Detail $detail.Trim() }
            }
            return 51
        }
        return 0
    }
    catch {
        Write-Detail $_
        return 51
    }
    finally { $process.Dispose() }
}

function Invoke-AdapterRenew($Adapter) {
    # Always renews when asked: an address and a gateway alone do not show that the
    # router's DNS works, so they are no reason to skip a requested recovery renewal.
    try {
        $index = $Adapter.InterfaceIndex
        $snapshot = Get-SelectedIpSnapshot $index
        if ($snapshot.OperationalStatus -ne 'Up') {
            throw 'Connect the Ethernet cable to your router before renewing IPv4.'
        }
        $properties = $snapshot.Properties
        if ($properties.GetIPv4Properties().IsDhcpEnabled -ne $true) {
            throw 'Renewing IPv4 requires the selected Ethernet adapter to use automatic IPv4 settings.'
        }

        $currentAdapter = Get-SelectedAdapter
        $name = [string]$currentAdapter.Name
        if ($currentAdapter.InterfaceIndex -ne $index -or $name -cne $Adapter.Name -or
            -not $name -or $name -cne $name.Trim() -or $name -match '^[-/]|[\x00-\x1f\x7f*?"\\]') {
            throw 'Windows could not safely target the selected Ethernet adapter by name.'
        }
    }
    catch {
        Write-Detail $_
        return 50
    }

    $result = Invoke-AdapterIpconfig 'renew' $name
    if ($result -eq 52) { return 52 }
    $ready = $false
    try { $ready = Test-RouterReady (Get-SelectedIpSnapshot $index).Properties } catch { $ready = $false }
    if ($ready) {
        Write-Detail 'Windows reports a router address and gateway for this adapter.'
        return 0
    }
    # Fallback, once and for this adapter only: a lease that renewal could not refresh
    # is dropped and requested again. Nothing else on the PC is touched.
    Write-Detail 'Renewal left this adapter without a router address. Releasing and renewing this adapter once.'
    if ((Invoke-AdapterIpconfig 'release' $name) -ne 0) {
        Write-Detail 'Windows could not release this adapter''s address; the restored settings are unchanged.'
        return 51
    }
    return (Invoke-AdapterIpconfig 'renew' $name)
}

function Format-Configuration($Config) {
    $address = if ($Config.Mode -eq 'dhcp') { 'automatic IPv4' }
        elseif ($Config.Address) { "static $($Config.Address)/$(Get-PrefixLength $Config.Mask)" }
        else { 'static, no address' }
    $gateway = if ($Config.Gateway) { ", gateway $($Config.Gateway)" } else { '' }
    $dns = if (@($Config.Dns).Count) { 'manual DNS ' + (@($Config.Dns) -join ', ') }
        elseif ($Config.Mode -eq 'dhcp') { 'automatic DNS' } else { 'no DNS servers' }
    return "$address$gateway, $dns"
}

function Invoke-LanAction {
    try {
        $adapter = Get-SelectedAdapter
    }
    catch {
        Write-Detail $_
        return 30
    }
    if ($Action -eq 'renew') { return (Invoke-AdapterRenew $adapter) }
    $index = $adapter.InterfaceIndex
    $key = $null
    try {
        $key = $script:registry.OpenSubKey($backupKey, $true)
        $previous = if ($null -ne $key) { $key.GetValue($id) }
        if ($null -ne $previous) {
            if ($key.GetValueKind($id) -ne [Microsoft.Win32.RegistryValueKind]::String) {
                throw 'Unrecognized backup data type.'
            }
            $saved = $previous | ConvertFrom-Json
            Assert-Configuration $saved
        }
    }
    catch {
        if ($null -ne $key) { $key.Dispose() }
        Write-Detail $_
        return 32
    }

    try {
        if ($Action -eq 'cleanup') {
            # Recovery for a failed Restore only: it needs a verified backup to restore
            # afterwards, and removes nothing but the toolkit's own profile address.
            if ($null -eq $previous) {
                Write-Detail 'No saved backup exists for this adapter, so there is nothing to recover.'
                return 32
            }
            try {
                if (-not (Test-ToolkitAddressConflict $index)) {
                    Write-Detail 'The adapter holds IPv4 settings other than the leftover profile address, so nothing was removed.'
                    return 45
                }
                foreach ($entry in @(Get-ManualIPv4Entries $index)) {
                    Assert-SelectedAdapterIndex $index
                    Write-Detail "Removing the leftover profile address $targetIp/$TargetPrefix ($($entry.Store))."
                    $null = Remove-NetIPAddress -InterfaceIndex $index -AddressFamily IPv4 -IPAddress $targetIp -PolicyStore $entry.Store -Confirm:$false -ErrorAction Stop
                }
                return 0
            }
            catch {
                Write-Detail $_
                return 45
            }
        }
        if ($Action -eq 'restore') {
            if ($null -eq $previous) { return 32 }
            Write-Detail "Saved settings: $(Format-Configuration $saved)."
            try {
                $current = Read-Configuration $index -AllowEmptyStatic
                Write-Detail "Before restore: $(Format-Configuration $current)."
                Assert-SupportedLiveSettings $adapter $current
                if ($saved.Mode -eq 'static' -and (Test-AddressInUse $saved.Address $index)) {
                    throw 'The original IPv4 address is currently assigned to another adapter.'
                }
                Set-Configuration $saved $index $current
                $pending = Confirm-ConfigurationApplied $saved $index
                if ($pending) { Write-Detail $pending; return 41 }
            }
            catch {
                Write-Detail $_
                # Only a leftover profile address is a conflict the app may clear for itself.
                $recoverable = $false
                try { $recoverable = Test-ToolkitAddressConflict $index } catch { $recoverable = $false }
                if ($recoverable) { return 44 }
                return 36
            }
            try { Write-Detail "After restore: $(Format-Configuration (Read-Configuration $index))." }
            catch { Write-Detail 'Windows reports the saved settings.' }
            try { $key.DeleteValue($id) } catch { Write-Detail $_; return 39 }
            if ($saved.Mode -eq 'dhcp') { return (Invoke-AdapterRenew $adapter) }
            return 0
        }

        try {
            if ($RefuseInternetAdapter -and $null -eq $previous -and (Test-DefaultRoute $index)) {
                Write-Detail 'The selected adapter has a default gateway, so it carries the internet connection.'
                return 42
            }
            if (Test-AddressInUse $targetIp $index) { return 38 }
            $original = Read-Configuration $index
            Assert-SupportedLiveSettings $adapter $original
        }
        catch {
            Write-Detail $_
            if ($null -ne $previous) { return 33 }
            return 31
        }
        $target = [pscustomobject]@{
            Version = 1; AdapterId = $id; Mode = 'static'; Address = $targetIp; Mask = $targetMask
            Gateway = ''; GatewayMetric = '0'; Dns = @(); Register = $original.Register
        }
        if ($null -ne $previous) {
            if (-not (Test-SameConfiguration $original $target)) { return 33 }
            try {
                $pending = Confirm-ConfigurationApplied $target $index
                if ($pending) { Write-Detail $pending; return 40 }
                return 0
            }
            catch {
                Write-Detail $_
                return 33
            }
        }
        try {
            if ($null -eq $key) { $key = $script:registry.CreateSubKey($backupKey) }
            $key.SetValue($id, (ConvertTo-Json -InputObject $original -Compress), [Microsoft.Win32.RegistryValueKind]::String)
            $key.Flush()
        }
        catch {
            Write-Detail $_
            return 32
        }

        try {
            Set-Configuration $target $index $original
            $pending = Confirm-ConfigurationApplied $target $index
            if ($pending) { Write-Detail $pending; return 40 }
        }
        catch {
            Write-Detail $_
            try {
                if ($original.Mode -eq 'static' -and (Test-AddressInUse $original.Address $index)) {
                    throw 'The original IPv4 address is currently assigned to another adapter.'
                }
                $partial = Read-Configuration $index -AllowEmptyStatic
                Assert-SupportedLiveSettings $adapter $partial
                Set-Configuration $original $index $partial
                $pending = Confirm-ConfigurationApplied $original $index
                if ($pending) { Write-Detail "Rollback saved the original IPv4 settings. $pending"; return 35 }
            }
            catch {
                Write-Detail $_
                return 35
            }
            try { $key.DeleteValue($id) } catch { Write-Detail $_; return 39 }
            return 34
        }
        return 0
    }
    finally {
        if ($null -ne $key) { $key.Dispose() }
    }
}

$mutex = $null
$locked = $false
$registry = $null
try {
    $mutex = [Threading.Mutex]::new($false, 'Global\CivSwitchLan-IPv4')
    try { $locked = $mutex.WaitOne([TimeSpan]::FromSeconds(12)) }
    catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { exit 37 }
    if ($Action -ne 'renew') {
        $registry = [Microsoft.Win32.RegistryKey]::OpenBaseKey(
            [Microsoft.Win32.RegistryHive]::LocalMachine, [Microsoft.Win32.RegistryView]::Registry64
        )
    }
    if (-not (Test-IPv4 $targetIp) -or $targetIp -eq '0.0.0.0') {
        Write-Detail 'The configured profile IPv4 address is invalid.'
        exit 43
    }
    exit (Invoke-LanAction)
}
catch {
    Write-Detail $_
    exit 37
}
finally {
    if ($null -ne $registry) { $registry.Dispose() }
    if ($locked) { $mutex.ReleaseMutex() }
    if ($null -ne $mutex) { $mutex.Dispose() }
}
