if (-not (Get-Module -ListAvailable PSScriptAnalyzer)) {
    Write-Host 'PSScriptAnalyzer is not installed. Run: Install-Module PSScriptAnalyzer -Scope CurrentUser'
    exit 1
}
$findings = Get-ChildItem -Path (Join-Path $PSScriptRoot '..\*.ps1') |
    ForEach-Object { Invoke-ScriptAnalyzer -Path $_.FullName -Severity Error, ParseError }
if ($findings) {
    $findings | Format-Table RuleName, Line, ScriptName, Message -Wrap | Out-String | Write-Host
    exit 1
}
Write-Host 'PSScriptAnalyzer: no errors.'
