# Reel Organizer environment launcher (D-drive-only caches).
# Usage: powershell -File D:\ReelOrganizer\launcher.ps1 -m app <command>
$root = "D:\ReelOrganizer"
$env:PIP_CACHE_HOME      = "$root\.cache\pip"
$env:HF_HOME             = "$root\.cache\huggingface"
$env:TORCH_HOME          = "$root\.cache\torch"
$env:XDG_CACHE_HOME      = "$root\.cache\xdg"
$env:TMP                 = "$root\.tmp"
$env:TEMP                = "$root\.tmp"
$env:PYTHONUTF8          = "1"
$env:PYTHONIOENCODING    = "utf-8"
$env:PYTHONPATH          = $root
Set-Location $root
& "$root\.venv\Scripts\python.exe" @args
