# Compiles app\*.cs into multflow.exe with the compiler that ships in Windows.
param([Parameter(Mandatory=$true)][ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version,
      [Parameter(Mandatory=$true)][string]$Out)
$ErrorActionPreference = 'Stop'
$app = $PSScriptRoot
$fx = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319"
New-Item -ItemType Directory -Force $Out | Out-Null
$Out = (Resolve-Path $Out).Path
$gen = Join-Path $Out 'obj'
New-Item -ItemType Directory -Force $gen | Out-Null

@"
using System.Reflection;
[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8", FrameworkDisplayName = ".NET Framework 4.8")]
[assembly: AssemblyTitle("multflow")]
[assembly: AssemblyProduct("multflow")]
[assembly: AssemblyVersion("$Version.0")]
[assembly: AssemblyFileVersion("$Version.0")]
[assembly: AssemblyInformationalVersion("$Version")]
"@ | Set-Content -Encoding UTF8 "$gen\AssemblyInfo.cs"

@"
<?xml version="1.0" encoding="utf-8"?>
<assembly manifestVersion="1.0" xmlns="urn:schemas-microsoft-com:asm.v1">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges>
    <requestedExecutionLevel level="asInvoker" uiAccess="false"/>
  </requestedPrivileges></security></trustInfo>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application>
    <supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/>
  </application></compatibility>
  <application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings>
    <dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware>
    <dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2, PerMonitor</dpiAwareness>
  </windowsSettings></application>
</assembly>
"@ | Set-Content -Encoding UTF8 "$gen\app.manifest"

$refs = @("WPF\PresentationFramework.dll", "WPF\PresentationCore.dll", "WPF\WindowsBase.dll", "System.Xaml.dll",
          "System.dll", "System.Core.dll", "System.Windows.Forms.dll", "System.Drawing.dll",
          "System.Web.Extensions.dll", "System.Xml.dll", "System.Xml.Linq.dll") | ForEach-Object { "/reference:$fx\$_" }
$icon = Join-Path $app '..\multflow.ico'
$sources = @(Get-ChildItem "$app\*.cs" | ForEach-Object { $_.FullName }) + "$gen\AssemblyInfo.cs"
& "$fx\csc.exe" /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /warn:4 `
    "/out:$Out\multflow.exe" "/win32icon:$icon" "/win32manifest:$gen\app.manifest" `
    "/resource:$app\Theme.xaml,Theme.xaml" $refs $sources
if ($LASTEXITCODE -ne 0) { throw "csc failed ($LASTEXITCODE)" }
Copy-Item $icon "$Out\multflow.ico" -Force
Remove-Item $gen -Recurse -Force
Write-Output "Built $Out\multflow.exe $Version"
