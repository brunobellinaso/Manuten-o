param([Parameter(Mandatory=$true)][string]$ImagePath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime

function Await-WinRt($Operation, [Type]$ResultType) {
    $method = [System.WindowsRuntimeSystemExtensions].GetMethods() |
        Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 } |
        Select-Object -First 1
    $task = $method.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    $task.Wait()
    return $task.Result
}

$storageFileType = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$decoderType = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$softwareBitmapType = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$ocrResultType = [Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime]
$ocrEngineType = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]

$file = Await-WinRt ($storageFileType::GetFileFromPathAsync((Resolve-Path -LiteralPath $ImagePath).Path)) $storageFileType
$stream = Await-WinRt ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await-WinRt ($decoderType::CreateAsync($stream)) $decoderType
$bitmap = Await-WinRt ($decoder.GetSoftwareBitmapAsync()) $softwareBitmapType
$engine = $ocrEngineType::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { throw 'OCR do Windows indisponível.' }
$result = Await-WinRt ($engine.RecognizeAsync($bitmap)) $ocrResultType
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Write-Output $result.Text
