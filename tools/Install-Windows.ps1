param([string]$Server = 'https://selfview.tiantaishiju.top', [string]$PairCode = '', [string]$InstallDirectory = '')
$ErrorActionPreference = 'Stop'
$selfViewDir = if ($InstallDirectory) { [IO.Path]::GetFullPath($InstallDirectory) } else { Join-Path $env:LOCALAPPDATA 'SelfView' }
New-Item -ItemType Directory -Path $selfViewDir -Force | Out-Null
$sourceScript = Join-Path $PSScriptRoot 'windows.py'
if (-not (Test-Path -LiteralPath $sourceScript)) { $sourceScript = Join-Path (Split-Path -Parent $PSScriptRoot) 'collectors/windows.py' }
if ([IO.Path]::GetFullPath($sourceScript) -ne [IO.Path]::GetFullPath((Join-Path $selfViewDir 'windows.py'))) {
    Copy-Item -LiteralPath $sourceScript -Destination (Join-Path $selfViewDir 'windows.py') -Force
}
$metricsSource = Join-Path (Split-Path -Parent $sourceScript) 'windows_metrics.py'
if (-not (Test-Path -LiteralPath $metricsSource)) { throw '缺少 windows_metrics.py，请完整解压新版安装包。' }
if ([IO.Path]::GetFullPath($metricsSource) -ne [IO.Path]::GetFullPath((Join-Path $selfViewDir 'windows_metrics.py'))) {
    Copy-Item -LiteralPath $metricsSource -Destination (Join-Path $selfViewDir 'windows_metrics.py') -Force
}
$pythonLauncher = Get-Command py -ErrorAction SilentlyContinue
if ($pythonLauncher) {
    $consolePython = (& $pythonLauncher.Source -3 -c 'import sys; print(sys.executable)').Trim()
} else {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pythonCommand) { throw '请先安装 Python 3.11 或更高版本，然后重新运行此脚本。' }
    $consolePython = $pythonCommand.Source
}
$pythonPath = Join-Path (Split-Path -Parent $consolePython) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) { $pythonPath = $consolePython }
$scriptPath = Join-Path $selfViewDir 'windows.py'
$configPath = Join-Path $selfViewDir 'config.json'
if ($PairCode -or -not (Test-Path -LiteralPath $configPath)) {
    $existingCollector = Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" | Where-Object { $_.CommandLine -like ('*"{0}"*' -f $scriptPath) }
    if ($existingCollector) { throw '重新配对前请先在任务计划程序中停止 SelfView Collector，保留本机队列。' }
    if (-not $PairCode) { $PairCode = Read-Host '输入网站“我的设备”生成的配对码' }
    & $consolePython $scriptPath --config $configPath --url $Server --pair $PairCode
    if ($LASTEXITCODE -ne 0) { throw '配对未完成；尚未设置开机启动。' }
}
$startupFolder = [Environment]::GetFolderPath('Startup')
$shortcutPath = Join-Path $startupFolder 'SelfView.lnk'
$shellObject = New-Object -ComObject WScript.Shell
$shortcut = $shellObject.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $pythonPath
$shortcut.Arguments = ('"{0}" --config "{1}"' -f $scriptPath,$configPath)
$shortcut.WorkingDirectory = $selfViewDir
$shortcut.WindowStyle = 7
$shortcut.Description = 'Self View 本机应用记录与批量上传'
$shortcut.Save()
$selfViewIdentity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$taskAction = New-ScheduledTaskAction -Execute $pythonPath -Argument $shortcut.Arguments
$taskTrigger = New-ScheduledTaskTrigger -AtLogOn -User $selfViewIdentity
$taskRecoveryTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $selfViewIdentity -LogonType Interactive -RunLevel Limited
$taskSettings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
try {
    Register-ScheduledTask -TaskName 'SelfView Collector' -Action $taskAction -Trigger @($taskTrigger,$taskRecoveryTrigger) -Principal $taskPrincipal -Settings $taskSettings -Description 'Self View 本机记录，登录启动，异常后重启，每 5 分钟检查运行' -Force | Out-Null
    # Retain a recoverable backup while avoiding two competing startup paths.
    Copy-Item -LiteralPath $shortcutPath -Destination (Join-Path $selfViewDir 'SelfView-startup-backup.lnk') -Force
    Remove-Item -LiteralPath $shortcutPath
    Start-ScheduledTask -TaskName 'SelfView Collector'
    Write-Host 'Self View 已配置后台启动；异常退出后自动恢复，运行检查间隔 5 分钟。'
} catch {
    if (-not (Test-Path -LiteralPath $shortcutPath)) { $shortcut.Save() }
    Start-Process -FilePath $pythonPath -ArgumentList $shortcut.Arguments -WorkingDirectory $selfViewDir -WindowStyle Hidden
    Write-Warning '系统未允许注册恢复任务，已保留登录启动快捷方式；异常重启尚未配置。'
}
Write-Host "日志和本地离线缓存：$selfViewDir"
Write-Host '停用：在任务计划程序中停止并禁用 SelfView Collector。卸载时移除该任务和旧启动项；是否删除本地缓存由你决定。'
