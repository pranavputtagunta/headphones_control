# Creates a "Headphones" shortcut on the desktop. Run again if you move the folder.
$ErrorActionPreference = 'Stop'
$python = & py -3 -c "import sys; print(sys.executable)"
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
$path = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Headphones.lnk'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
$link.TargetPath = $pythonw
$link.Arguments = '-m xm4'
$link.WorkingDirectory = $PSScriptRoot
$link.IconLocation = Join-Path $PSScriptRoot 'xm4\icon.ico'
$link.Description = 'Control Sony WH-1000XM4 headphones'
$link.Save()
"Created $path"
