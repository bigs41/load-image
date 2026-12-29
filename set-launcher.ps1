param(
    [Parameter(Mandatory = $true)]
    [string]$ProjectRoot,
    [Parameter(Mandatory = $true)]
    [string]$TargetExe
)

$shortcutPath = Join-Path $ProjectRoot "LoadImage.lnk"
$target = [System.IO.Path]::GetFullPath($TargetExe)
$workingDirectory = Split-Path -Parent $target
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $target
$shortcut.WorkingDirectory = $workingDirectory
$shortcut.Save()
