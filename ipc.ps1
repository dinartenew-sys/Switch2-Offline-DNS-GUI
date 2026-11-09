# A bounded, one-way diagnostic channel from the elevated helper to its caller.
function New-LanDetailPipe([string]$Name) {
    $security = [IO.Pipes.PipeSecurity]::new()
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    try { $caller = $identity.User } finally { $identity.Dispose() }
    $admins = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
    $network = [Security.Principal.SecurityIdentifier]::new('S-1-5-2')
    $security.AddAccessRule([IO.Pipes.PipeAccessRule]::new($network, 'FullControl', 'Deny'))
    $security.AddAccessRule([IO.Pipes.PipeAccessRule]::new($caller, 'FullControl', 'Allow'))
    $security.AddAccessRule([IO.Pipes.PipeAccessRule]::new($admins, 'WriteData', 'Allow'))

    $server = [IO.Pipes.NamedPipeServerStream]::new(
        ('LOCAL\' + $Name), 'In', 1, 'Message', 'Asynchronous', 8192, 0, $security
    )
    try {
        return [pscustomobject]@{ Server = $server; Connection = $server.WaitForConnectionAsync() }
    }
    catch {
        $server.Dispose()
        throw
    }
}

function Read-LanDetailPipe($Detail) {
    try {
        if (-not $Detail.Connection.Wait(300)) { return }
        $buffer = [byte[]]::new(8192)
        $read = $Detail.Server.ReadAsync($buffer, 0, $buffer.Length)
        if ($read.Wait(300) -and $read.Result -gt 0) {
            return [Text.Encoding]::UTF8.GetString($buffer, 0, $read.Result)
        }
    }
    catch {
        # Diagnostics do not affect the helper's result.
    }
}

function Send-LanDetailPipe([string]$Name, [string[]]$Lines) {
    if (-not $Name -or -not $Lines.Count) { return }
    try {
        # Anonymous impersonation prevents the caller from using the elevated token.
        $client = [IO.Pipes.NamedPipeClientStream]::new(
            '.', ('LOCAL\' + $Name), [IO.Pipes.PipeAccessRights]::WriteData, 'Asynchronous', 'Anonymous', 'None'
        )
        try {
            $client.Connect(500)
            $message = $Lines -join [Environment]::NewLine
            if ($message.Length -gt 1500) { $message = $message.Substring(0, 1500) + '...' }
            $payload = [Text.Encoding]::UTF8.GetBytes($message)
            $write = $client.WriteAsync($payload, 0, $payload.Length)
            $null = $write.Wait(500)
        }
        finally {
            $client.Dispose()
        }
    }
    catch {
        # The helper still returns its normal exit code if the caller is gone.
    }
}
