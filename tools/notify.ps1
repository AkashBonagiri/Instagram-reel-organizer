# Reel Organizer toast notifications (WinRT).
# Usage:
#   notify.ps1 -Title "..." -Message "..."                     # plain toast
#   notify.ps1 -Title "..." -Percent 48 -ProgressText "158/330" `
#              -Status "~2h left"                              # progress-bar toast
# Same Tag/Group => an on-screen popup is visually replaced by the next one.
param(
  [Parameter(Mandatory=$true)][string]$Title,
  [string]$Message = "",
  [double]$Percent = -1,          # -1 => no progress bar
  [string]$ProgressText = "",
  [string]$Status = ""
)

$ErrorActionPreference = "Stop"

try {
  [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
  [Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
  [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime] | Out-Null
} catch {
  exit 1
}

$launchUrl = "http://127.0.0.1:8321"
$escTitle  = [System.Security.SecurityElement]::Escape($Title)
$escMsg    = [System.Security.SecurityElement]::Escape($Message)
$hasBar    = ($Percent -ge 0)
$pct       = [Math]::Max(0.0, [Math]::Min(1.0, $Percent / 100.0))

if ($hasBar) {
  $escProg = [System.Security.SecurityElement]::Escape($ProgressText)
  $escStat = [System.Security.SecurityElement]::Escape($Status)
  $xmlText = @"
<toast activationType="protocol" launch="$launchUrl">
  <visual>
    <binding template="ToastGeneric">
      <text>$escTitle</text>
      <text>$escMsg</text>
      <progress title="$escProg" value="$pct" valueStringOverride="$([int][Math]::Round($Percent))%" status="$escStat"/>
    </binding>
  </visual>
</toast>
"@
} else {
  $xmlText = @"
<toast activationType="protocol" launch="$launchUrl">
  <visual>
    <binding template="ToastGeneric">
      <text>$escTitle</text>
      <text>$escMsg</text>
    </binding>
  </visual>
</toast>
"@
}

$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($xmlText)
$toast = New-Object Windows.UI.Notifications.ToastNotification($xml)

$aumid = "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($aumid)
$toast.Tag   = "reelsweep"
$toast.Group = "reelorganizer"
$notifier.Show($toast)
Write-Output ("toast shown (bar={0})" -f $hasBar)
