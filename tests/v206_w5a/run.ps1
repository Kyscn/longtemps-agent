$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath "$PSScriptRoot/../.."
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$parent = Get-Process -Id $PID
$parent.ProcessorAffinity = 0xfff
$parent.PriorityClass = 'BelowNormal'
$start = New-Object System.Diagnostics.ProcessStartInfo
$start.FileName = (Get-Command python.exe).Source
$start.WorkingDirectory = (Get-Location).Path
$start.UseShellExecute = $false
$start.CreateNoWindow = $true
$start.Arguments = '-B tests/v206_w5a/' + ($args -join ' ')
$start.RedirectStandardOutput = $true
$start.RedirectStandardError = $true
$start.StandardOutputEncoding = [Text.Encoding]::UTF8
$start.StandardErrorEncoding = [Text.Encoding]::UTF8
$proc = [Diagnostics.Process]::Start($start)
$err = $proc.StandardError.ReadToEndAsync()
while ($null -ne ($line=$proc.StandardOutput.ReadLine())) { Write-Output $line }
$proc.WaitForExit()
Write-Output $err.Result
exit $proc.ExitCode
