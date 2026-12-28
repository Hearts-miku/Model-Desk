param([string]$OutputPath = '')
$ErrorActionPreference = 'Stop'
$deskRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
$out = Join-Path $deskRoot 'tools\desktop-build'
New-Item -ItemType Directory -Force -Path $out | Out-Null
& (Join-Path $deskRoot 'tools\python\python.exe') (Join-Path $PSScriptRoot 'bundle.py')
if ($LASTEXITCODE -ne 0) { throw 'Payload build failed' }

Add-Type -AssemblyName System.Drawing
$bitmap = New-Object Drawing.Bitmap 64,64
$graphics = [Drawing.Graphics]::FromImage($bitmap)
$graphics.SmoothingMode = [Drawing.Drawing2D.SmoothingMode]::AntiAlias
$graphics.Clear([Drawing.Color]::FromArgb(18,39,39))
$font = New-Object Drawing.Font 'Segoe UI',36,([Drawing.FontStyle]::Bold),([Drawing.GraphicsUnit]::Pixel)
$brush = New-Object Drawing.SolidBrush ([Drawing.Color]::FromArgb(129,214,183))
$format = New-Object Drawing.StringFormat
$format.Alignment = [Drawing.StringAlignment]::Center
$format.LineAlignment = [Drawing.StringAlignment]::Center
$graphics.DrawString('M',$font,$brush,([Drawing.RectangleF]::new(0,0,64,64)),$format)
$png = New-Object IO.MemoryStream
$bitmap.Save($png,[Drawing.Imaging.ImageFormat]::Png)
$iconPath = Join-Path $out 'app.ico'
$iconFile = [IO.File]::Create($iconPath)
$writer = New-Object IO.BinaryWriter $iconFile
$writer.Write([UInt16]0); $writer.Write([UInt16]1); $writer.Write([UInt16]1)
$writer.Write([byte]64); $writer.Write([byte]64); $writer.Write([byte]0); $writer.Write([byte]0)
$writer.Write([UInt16]1); $writer.Write([UInt16]32); $writer.Write([UInt32]$png.Length); $writer.Write([UInt32]22)
$writer.Write($png.ToArray()); $writer.Dispose(); $png.Dispose(); $graphics.Dispose(); $bitmap.Dispose(); $font.Dispose(); $brush.Dispose(); $format.Dispose()

$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
$exe = Join-Path $deskRoot 'Model Desk.exe'
if ($OutputPath) { $exe = [IO.Path]::GetFullPath($OutputPath); New-Item -ItemType Directory -Force -Path (Split-Path -Parent $exe) | Out-Null }
$arguments = @('/nologo','/target:winexe','/platform:anycpu','/optimize+','/utf8output',('/out:'+$exe),('/win32manifest:'+(Join-Path $PSScriptRoot 'desktop.manifest')),('/win32icon:'+$iconPath),('/resource:'+(Join-Path $out 'payload.zip')+',payload.zip'),('/resource:'+(Join-Path $PSScriptRoot 'Card.xaml')+',Card.xaml'),('/resource:'+$iconPath+',app.ico'))
foreach($reference in @('WPF\PresentationFramework.dll','WPF\PresentationCore.dll','WPF\WindowsBase.dll','System.Xaml.dll','System.Web.Extensions.dll','System.Net.Http.dll','System.IO.Compression.dll','System.IO.Compression.FileSystem.dll','System.Windows.Forms.dll','System.Drawing.dll')) {
    $arguments += '/reference:'+(Join-Path $framework $reference)
}
$arguments += '/resource:'+(Join-Path $deskRoot 'manager\web\en.json')+',en.json'
$arguments += (Join-Path $PSScriptRoot 'Language.cs')
$arguments += (Join-Path $PSScriptRoot 'Desktop.cs')
$arguments += (Join-Path $out 'PayloadInfo.cs')
& $compiler @arguments
if ($LASTEXITCODE -ne 0) { throw 'Desktop compilation failed' }
Get-Item -LiteralPath $exe | Select-Object FullName,Length
Get-FileHash -LiteralPath $exe -Algorithm SHA256 | Select-Object Hash
