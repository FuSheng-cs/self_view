$ErrorActionPreference = 'Stop'
$passwordPath = Join-Path (Split-Path -Parent $PSScriptRoot) '.local/owner-password.txt'
if (Test-Path -LiteralPath $passwordPath) {
    Set-Clipboard -Value ((Get-Content -LiteralPath $passwordPath -Raw).Trim())
    Write-Host '访问密码已复制。请在登录页粘贴；不要把密码发到聊天或分享给他人。'
}
Start-Process 'https://selfview.tiantaishiju.top'
