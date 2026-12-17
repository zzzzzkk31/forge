# Creates FORGE shortcuts on the Desktop and in the Start Menu. The shortcut runs forge_app.pyw with pythonw (no console).
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$pyw = (& python -c "import sys,os;print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))").Trim()
if (-not (Test-Path $pyw)) { Write-Host "pythonw.exe not found next to python.exe"; exit 1 }
$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
    $lnk = $shell.CreateShortcut((Join-Path $dir 'FORGE.lnk'))
    $lnk.TargetPath = $pyw
    $lnk.Arguments = '"' + (Join-Path $here 'forge_app.pyw') + '"'
    $lnk.WorkingDirectory = $here
    $lnk.IconLocation = (Join-Path $here 'forge.ico') + ',0'
    $lnk.Description = 'FORGE engineering intelligence'
    $lnk.Save()
    Write-Host "created $(Join-Path $dir 'FORGE.lnk')"
}
