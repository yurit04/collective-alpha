# Keeps a WSL2 distro running while you are logged on to Windows, so the collective-sync systemd
# timer can finish its runs. Without a Windows process attached, WSL stops the distro seconds
# after it boots, even mid-run. A scheduled task at logon runs `sleep infinity` in the distro
# with no window, and is started now as well. Installed by tools/bootstrap.sh (services step),
# removed by tools/reset.sh. Needs no administrator rights; run again to replace the task.
param([Parameter(Mandatory = $true)][string]$Distro)
$ErrorActionPreference = 'Stop'
$name = 'WSL keep-alive (collective-alpha)'
$action = New-ScheduledTaskAction -Execute "$env:WINDIR\System32\conhost.exe" `
    -Argument "--headless wsl.exe -d $Distro --exec sleep infinity"
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Principal $principal -Force `
    -Description "Keeps WSL ($Distro) running for the collective-alpha nightly run. tools/reset.sh removes it." |
    Out-Null
Start-ScheduledTask -TaskName $name
Write-Output "$name`: $((Get-ScheduledTask -TaskName $name).State), at logon, distro $Distro"
