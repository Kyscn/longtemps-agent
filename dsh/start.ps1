[CmdletBinding()]
param(
  [ValidateSet('desktop','web','headless','tui')][string]$ProfileName = 'desktop',
  [string]$DataDir,
  [Parameter(ValueFromRemainingArguments)][string[]]$AppArguments
)
$ErrorActionPreference='Stop'
$modulePath=Join-Path $PSScriptRoot 'dist/index.js'
if (!(Test-Path -LiteralPath $modulePath)) {
  Push-Location -LiteralPath $PSScriptRoot
  try { & npm run build; if ($LASTEXITCODE) {throw 'DSH 插件构建失败。'} } finally {Pop-Location}
}
if ($ProfileName -eq 'desktop') {
  $installer = Join-Path $PSScriptRoot 'install_desktop.py'
  $arguments = @()
  if ($DataDir) { $arguments += @('--data-dir', [IO.Path]::GetFullPath($DataDir)) }
  & python -X utf8 $installer --check @arguments
  if ($LASTEXITCODE) { exit $LASTEXITCODE }
  $cliDir = Split-Path -Parent (Get-Command dsh.cmd -ErrorAction Stop).Source
  $desktopExe = [IO.Path]::GetFullPath((Join-Path $cliDir '..\..\..\..\DeepSeek Harness.exe'))
  if (!(Test-Path -LiteralPath $desktopExe -PathType Leaf)) {
    throw '请通过原来的 DeepSeek Harness 桌面快捷方式启动。'
  }
  if ($AppArguments) { throw '桌面启动请在打开的对话窗口中输入消息。' }
  Start-Process -FilePath $desktopExe
  return
}
$overlayPath=Join-Path ([IO.Path]::GetTempPath()) ("persona-memory-"+[guid]::NewGuid()+".yml")
$env:PERSONA_MEMORY_PROJECT=(Split-Path -Parent $PSScriptRoot)
if ($DataDir) {$env:PERSONA_MEMORY_DATA=[IO.Path]::GetFullPath($DataDir)}
# JSON strings are YAML scalars, including Windows paths with Unicode or spaces.
$quoted=ConvertTo-Json ($modulePath.Replace('\','/')) -Compress
$overlay="- insert:`n    - id: persona-memory`n      name: $quoted`n"
[IO.File]::WriteAllText($overlayPath,$overlay,[Text.UTF8Encoding]::new($false))
try {
  & dsh --profile $ProfileName --patch $overlayPath @AppArguments
  exit $LASTEXITCODE
} finally {
  if (Test-Path -LiteralPath $overlayPath) {Remove-Item -LiteralPath $overlayPath}
}
