# Windows PowerShell 5.1. Keep the original external block in place throughout
# reconfiguration. A single address is excluded only after all guards exist.
[CmdletBinding()]
param(
    [ValidateSet('Status','Enable','Disable')][string]$Mode = 'Status',
    [string]$ComputerIP, [string]$PhoneIP, [string]$ComputerID, [string]$PhoneID
)
$ErrorActionPreference = 'Stop'
$program = Join-Path $env:LOCALAPPDATA 'GTA6Home\Sunshine\sunshine.exe'
$block = 'GTA6-Home-Deny-External'
$group = 'GTA6-Remote-Stream'
$prefix = 'GTA6-Remote-'
$tcp = @('47984','48010')
$udp = @('47998','47999','48000')

function Test-StreamAddress([string]$IP) {
    $parsed = $null
    if (![ipaddress]::TryParse($IP, [ref]$parsed) -or $parsed.ToString() -cne $IP) { return $false }
    $b = $parsed.GetAddressBytes()
    return ($b.Length -eq 4 -and $b[0] -eq 100 -and $b[1] -ge 64 -and $b[1] -le 127 -and
        $IP -notin '100.64.0.0','100.127.255.255','100.101.102.103' -and
        !($b[1] -eq 100 -and $b[2] -in 0,100) -and !($b[1] -eq 115 -and $b[2] -in 92,93))
}

function Get-OtherAddresses([string]$Except, [string]$Upper='255.255.255.255') {
    if (!(Test-StreamAddress $Except)) { throw 'Expected a Tailscale IPv4 address.' }
    $bytes = ([ipaddress]$Except).GetAddressBytes()
    [array]::Reverse($bytes)
    $n = [BitConverter]::ToUInt32($bytes,0)
    $low = [BitConverter]::GetBytes([uint32]($n-1))
    $high = [BitConverter]::GetBytes([uint32]($n+1))
    [array]::Reverse($low)
    [array]::Reverse($high)
    "0.0.0.0-$($low -join '.')"
    "$($high -join '.')-$Upper"
}

function Get-ExternalAddresses([string]$Except) {
    if ($Except) { Get-OtherAddresses $Except '126.255.255.255' }
    else { '0.0.0.0-126.255.255.255' }
    '128.0.0.0-192.168.0.255'
    '192.168.2.0-255.255.255.255'
}

function Assert-StreamPeer($Data, $Computer, $Phone, $SelfID, $PeerID) {
    if (!(Test-StreamAddress $Computer) -or !(Test-StreamAddress $Phone) -or $Phone -eq $Computer -or
        $SelfID -cnotmatch '\An[A-Za-z0-9]{8,24}CNTRL\z' -or $PeerID -cnotmatch '\An[A-Za-z0-9]{8,24}CNTRL\z' -or
        $SelfID -ceq $PeerID) { throw 'Invalid node selection.' }
    $local = $Data.Self
    $peers = @($Data.Peer.PSObject.Properties.Value | Where-Object {
        $_.TailscaleIPs -contains $Phone -or $_.ID -ceq $PeerID
    })
    if ($Data.BackendState -ne 'Running' -or !$Data.HaveNodeKey -or !$Data.TUN -or
        $local.ID -cne $SelfID -or !$local.Online -or $local.TailscaleIPs -notcontains $Computer -or
        $Data.TailscaleIPs -notcontains $Computer -or $peers.Count -ne 1) { throw 'Tailscale identity changed.' }
    $peer = $peers[0]
    if ($peer.ID -cne $PeerID -or $peer.TailscaleIPs -notcontains $Phone -or
        $peer.OS -ne 'android' -or !$local.UserID -or $local.UserID -ne $peer.UserID) {
        throw 'Select an Android device on the same account.'
    }
    foreach ($node in @($local,$peer)) {
        if (!$node.InNetworkMap -or $node.Expired -or $node.ShareeNode -or $node.Shared -or $node.AltSharerUserID -or
            $node.Tags -or ($node.KeyExpiry -and [datetimeoffset]$node.KeyExpiry -le [datetimeoffset]::UtcNow)) {
            throw 'Untrusted or expired Tailscale node.'
        }
    }
}

function Confirm-StreamPeer {
    $exe = Join-Path ([Environment]::GetFolderPath('ProgramFiles')) 'Tailscale\tailscale.exe'
    $result = & $exe status --json
    if ($LASTEXITCODE) { throw 'Tailscale is not running.' }
    Assert-StreamPeer (($result -join "`n") | ConvertFrom-Json) $ComputerIP $PhoneIP $ComputerID $PhoneID
    $ip = @(Get-NetIPAddress -InterfaceAlias Tailscale -AddressFamily IPv4 -AddressState Preferred)
    if ($ip.Count -ne 1 -or $ip[0].IPAddress -ne $ComputerIP) { throw 'Check the Tailscale adapter.' }
    foreach ($profile in Get-NetFirewallProfile -PolicyStore ActiveStore) {
        if ($profile.Enabled -ne 'True' -or $profile.DefaultInboundAction -ne 'Block') {
            throw 'Windows Firewall must block unsolicited inbound connections.'
        }
    }
}

function Get-StreamBase {
    $rule = Get-NetFirewallRule -Name $block -PolicyStore ActiveStore
    if ($rule.Enabled -ne 'True' -or $rule.Direction -ne 'Inbound' -or $rule.Action -ne 'Block' -or
        $rule.Group -ne 'GTA6-Home-Stream' -or $rule.Profile -ne 'Any' -or
        ($rule | Get-NetFirewallApplicationFilter).Program -ne $program -or
        (($rule | Get-NetFirewallInterfaceFilter).InterfaceAlias -join ',') -ne 'Any' -or
        ($rule | Get-NetFirewallPortFilter).Protocol -ne 'Any') { throw 'Unexpected Sunshine block policy.' }
    $addresses = $rule | Get-NetFirewallAddressFilter
    if (($addresses.LocalAddress -join ',') -ne 'Any') { throw 'Unexpected Sunshine block scope.' }
    $addresses.RemoteAddress
}

function Get-StreamRules {
    $all = @(Get-NetFirewallRule -Name "$prefix*" -PolicyStore ActiveStore -ErrorAction SilentlyContinue)
    foreach ($rule in $all) {
        if ($rule.Group -ne $group -or ($rule | Get-NetFirewallApplicationFilter).Program -ne $program -or
            $rule.Name -notin 'GTA6-Remote-TCP','GTA6-Remote-UDP','GTA6-Remote-LocalGuard','GTA6-Remote-PortGuard') {
            throw 'Conflicting firewall policy. No unrelated rules will be modified.'
        }
    }
    $all
}

function Get-StreamPolicy {
    $external = @(Get-StreamBase)
    $rules = @(Get-StreamRules)
    if (!$rules.Count -and ($external -join ',') -eq ((Get-ExternalAddresses) -join ',')) {
        return @{enabled=$false;phone='';computer=''}
    }
    if ($rules.Count -ne 4) { throw 'Incomplete remote policy.' }
    $target = ($rules | Where-Object Name -eq 'GTA6-Remote-TCP' | Get-NetFirewallAddressFilter)
    $pc = $target.LocalAddress -join ','
    $mobile = $target.RemoteAddress -join ','
    if (!(Test-StreamAddress $pc) -or !(Test-StreamAddress $mobile) -or $pc -eq $mobile -or
        ($external -join ',') -ne ((Get-ExternalAddresses $mobile) -join ',')) { throw 'Remote scope mismatch.' }
    foreach ($rule in $rules) {
        $a = $rule | Get-NetFirewallAddressFilter
        $p = $rule | Get-NetFirewallPortFilter
        $iface = ($rule | Get-NetFirewallInterfaceFilter).InterfaceAlias -join ','
        if ($rule.Direction -ne 'Inbound' -or $rule.Enabled -ne 'True' -or $rule.Profile -ne 'Any' -or
            ($a.RemoteAddress -join ',') -ne $mobile) { throw 'Unexpected remote rule.' }
        if ($rule.Name -eq 'GTA6-Remote-LocalGuard') {
            if ($rule.Action -ne 'Block' -or $p.Protocol -ne 'Any' -or $iface -ne 'Any' -or
                ($a.LocalAddress -join ',') -ne ((Get-OtherAddresses $pc) -join ',')) { throw 'Invalid local guard.' }
        } elseif ($rule.Name -eq 'GTA6-Remote-PortGuard') {
            if ($rule.Action -ne 'Block' -or $p.Protocol -ne 'TCP' -or $iface -ne 'Any' -or
                ($a.LocalAddress -join ',') -ne 'Any' -or
                ($p.LocalPort -join ',') -ne '1-47983,47985-48009,48011-65535') { throw 'Invalid port guard.' }
        } else {
            $protocol = $rule.Name.Substring($prefix.Length)
            $expected = if ($protocol -eq 'TCP') { $tcp } else { $udp }
            if ($rule.Action -ne 'Allow' -or $iface -ne 'Tailscale' -or ($a.LocalAddress -join ',') -ne $pc -or
                $p.Protocol -ne $protocol -or ($p.LocalPort -join ',') -ne ($expected -join ',')) {
                throw 'Invalid stream ports or interface.'
            }
        }
    }
    return @{enabled=$true;computer=$pc;phone=$mobile}
}

function Restore-StreamPolicy {
    # Reinstate the original block before removing any guards or allows.
    Set-NetFirewallRule -Name $block -RemoteAddress @(Get-ExternalAddresses) | Out-Null
    if (((Get-StreamBase) -join ',') -ne ((Get-ExternalAddresses) -join ',')) { throw 'Restore failed.' }
    foreach ($rule in @(Get-StreamRules)) { Remove-NetFirewallRule -Name $rule.Name }
}

function Enable-StreamPolicy {
    $common = @{Group=$group; Direction='Inbound'; Program=$program; Profile='Any'; Enabled='True'
                RemoteAddress=$PhoneIP; EdgeTraversalPolicy='Block'}
    $local = @{Action='Allow'; InterfaceAlias='Tailscale'; LocalAddress=$ComputerIP}
    try {
        New-NetFirewallRule @common -Name 'GTA6-Remote-LocalGuard' -DisplayName 'GTA6 - other interfaces blocked' `
            -Action Block -LocalAddress @(Get-OtherAddresses $ComputerIP) | Out-Null
        New-NetFirewallRule @common -Name 'GTA6-Remote-PortGuard' -DisplayName 'GTA6 - no remote admin or pairing' `
            -Action Block -Protocol TCP -LocalPort '1-47983','47985-48009','48011-65535' | Out-Null
        New-NetFirewallRule @common @local -Name 'GTA6-Remote-TCP' -DisplayName 'GTA6 - Tailscale stream TCP' `
            -Protocol TCP -LocalPort $tcp | Out-Null
        New-NetFirewallRule @common @local -Name 'GTA6-Remote-UDP' -DisplayName 'GTA6 - Tailscale stream UDP' `
            -Protocol UDP -LocalPort $udp | Out-Null
        Set-NetFirewallRule -Name $block -RemoteAddress @(Get-ExternalAddresses $PhoneIP) | Out-Null
        $policy = Get-StreamPolicy
        if (!$policy.enabled -or $policy.phone -ne $PhoneIP -or $policy.computer -ne $ComputerIP) {
            throw 'Remote firewall verification failed.'
        }
    } catch {
        Restore-StreamPolicy
        throw
    }
}

if ($MyInvocation.InvocationName -eq '.') { return }
if ($Mode -eq 'Status') {
    Get-StreamPolicy | ConvertTo-Json -Compress
    return
}
$who = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (!$who.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Administrator required.' }
$lock = New-Object System.Threading.Mutex($false, 'Local\GTA6HomeRemotePolicy')
try {
    try { $held = $lock.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
    if (!$held) { throw 'Another change is in progress.' }
    if ($Mode -eq 'Enable') {
        Confirm-StreamPeer
        $existing = Get-StreamPolicy
        if ($existing.enabled -and $existing.phone -eq $PhoneIP -and $existing.computer -eq $ComputerIP) { return }
        if ($existing.enabled) { Restore-StreamPolicy }
        Enable-StreamPolicy
    } else {
        $null = Get-StreamBase
        $null = Get-StreamRules
        Restore-StreamPolicy
    }
} finally {
    if ($held) { $lock.ReleaseMutex() }
    $lock.Dispose()
}
