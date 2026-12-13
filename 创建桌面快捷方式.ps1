$ErrorActionPreference = "Stop"
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$IconPath = Join-Path $AppDir "app\static\app_icon.ico"
$TargetVbs = Join-Path $AppDir "启动_Colab_GPU_Studio.vbs"

# Ensure icon exists
& (Join-Path $AppDir ".venv\Scripts\python.exe") -c "from app.tray import ensure_icon_files; ensure_icon_files()"

$Desktop = [Environment]::GetFolderPath("Desktop")
$ShortcutPath = Join-Path $Desktop "Colab GPU Studio.lnk"

$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = "wscript.exe"
$Shortcut.Arguments = "`"$TargetVbs`""
$Shortcut.WorkingDirectory = $AppDir
$Shortcut.Description = "Colab GPU Studio - 抽卡、多机保活、一键部署与本地固定 OpenAI 网关"
if (Test-Path $IconPath) {
    $Shortcut.IconLocation = "$IconPath,0"
}
$Shortcut.Save()
Write-Output "CREATED_SHORTCUT: $ShortcutPath"
