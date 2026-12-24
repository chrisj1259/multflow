$ErrorActionPreference="Stop"
. "$PSScriptRoot\..\config.ps1"
$Root = (Read-Config).mediaRoot
Set-LocalUser -Name resolvemedia -PasswordNeverExpires $true -Description "SMB only: ResolveMedia share"
# keep it off the sign-in screen
$k="HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon\SpecialAccounts\UserList"
New-Item $k -Force | Out-Null; New-ItemProperty $k -Name resolvemedia -Value 0 -PropertyType DWord -Force | Out-Null
icacls $Root /grant "resolvemedia:(OI)(CI)M" /T /C /Q | Select-Object -Last 1
New-Item -ItemType Directory -Force "$Root\audio","$Root\projects\video" | Out-Null
if(-not (Get-SmbShare -Name ResolveMedia -EA 0)){
  New-SmbShare -Name ResolveMedia -Path $Root -ChangeAccess "$env:COMPUTERNAME\resolvemedia" -FullAccess ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -EncryptData $true -FolderEnumerationMode AccessBased | Out-Null }
Get-SmbShare ResolveMedia | % { "{0} -> {1} encrypt={2}" -f $_.Name,$_.Path,$_.EncryptData }
Get-SmbShareAccess ResolveMedia | % { "  {0} {1}" -f $_.AccountName,$_.AccessRight }
