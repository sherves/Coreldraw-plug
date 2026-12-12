param(
    [Parameter(Mandatory)][string]$Bridge,
    [Parameter(Mandatory)][string]$CmykTiff,
    [Parameter(Mandatory)][string]$SourcePng,
    [Parameter(Mandatory)][string]$TransparentPng,
    [Parameter(Mandatory)][int]$Width,
    [Parameter(Mandatory)][int]$Height,
    [string]$ExportV14
)
# Run from the interactive Windows desktop. Only the two documents created here are closed.
$ErrorActionPreference = 'Stop'
$session = [Diagnostics.Process]::GetCurrentProcess().SessionId
$hosts = @(Get-Process CorelDRW | Where-Object SessionId -eq $session)
if (!$session -or $hosts.Count -ne 1 -or $hosts[0].Path -notlike '*Graphics Suite 2020\Programs64\CorelDRW.exe') {
    throw 'Expected exactly one interactive CorelDRAW 2020 instance.'
}
try {
    $app = [Runtime.InteropServices.Marshal]::GetActiveObject('CorelDRAW.Application.22')
} catch {
    if ($_.Exception.InnerException.HResult -ne -2147221021) { throw }
    $app = [Activator]::CreateInstance([Type]::GetTypeFromProgID('CorelDRAW.Application.22',$true))
}
$after = @(Get-Process CorelDRW | Where-Object SessionId -eq $session)
if ($after.Count -ne 1 -or $after[0].Id -ne $hosts[0].Id -or $app.VersionMajor -ne 22) { throw 'Unexpected host' }
foreach ($path in $Bridge,$CmykTiff,$SourcePng,$TransparentPng) {
    if (![IO.Path]::IsPathRooted($path) -or !(Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing $path" }
}
$start = New-Object Diagnostics.ProcessStartInfo($Bridge)
$start.UseShellExecute = $false
$start.CreateNoWindow = $true
$start.RedirectStandardInput = $true
$start.RedirectStandardOutput = $true
$start.StandardOutputEncoding = [Text.Encoding]::UTF8
$proc = [Diagnostics.Process]::Start($start)
function Rpc([string]$method,[hashtable]$body,[string]$expectedError='') {
    $id = [guid]::NewGuid().ToString('N')
    $line = @{jsonrpc='2.0';id=$id;method=$method;params=$body} | ConvertTo-Json -Compress -Depth 8
    $bytes = [Text.Encoding]::UTF8.GetBytes($line+"`n")
    $proc.StandardInput.BaseStream.Write($bytes,0,$bytes.Length)
    $proc.StandardInput.BaseStream.Flush()
    $reply = $proc.StandardOutput.ReadLine() | ConvertFrom-Json
    if ($reply.id -ne $id) { throw 'Uncorrelated reply' }
    if ($expectedError) {
        if ($reply.error.data.kind -ne $expectedError) { throw "$method did not reject $expectedError" }
    } elseif ($reply.error) { throw "$method : $($reply.error.message)" }
    return $reply.result
}
function New-Frame($doc) {
    $doc.Unit=3
    $doc.ActivePage.SetSize(600,400)
    $frame=$doc.ActiveLayer.CreateRectangle2(10,10,100,60)
    $frame.CreateSelection()
    return $frame
}
$a=$null
$b=$null
try {
    $a=$app.CreateDocument()
    $frameA=New-Frame $a
    $source=Rpc inspect_selection @{}
    $b=$app.CreateDocument()
    $frameB=New-Frame $b
    $dest=Rpc inspect_document @{}
    if ($source.documentId -eq $dest.documentId -or $source.shapeId -ne [string]$frameB.StaticID) { throw 'ID collision fixture not established' }
    $target=@{documentId=$source.documentId;pageIndex=$source.pageIndex}
    $clip=@{imagePath=$CmykTiff;targetFrameId=$source.shapeId}
    Rpc import_and_powerclip ($target+$clip) 'document-mismatch'
    Rpc import_and_powerclip $clip 'document-mismatch'
    Rpc replace_bitmap_inplace ($target+@{oldBitmapId=$source.shapeId;newImagePath=$CmykTiff}) 'document-mismatch'
    Rpc trace_clean_bitmap_to_vector ($target+@{imagePath=$SourcePng;style='monochrome';sourceShapeId=$source.shapeId}) 'document-mismatch'
    Rpc import_transparent_with_cutline ($target+@{imagePath=$TransparentPng;cutlinePoints_mm=@();targetWidth_mm=100;bleed_mm=2}) 'document-mismatch'
    $target.documentId=$dest.documentId
    $target.pageIndex=$dest.pageIndex+1
    Rpc import_and_powerclip ($target+$clip) 'document-mismatch'
    $target.pageIndex=$dest.pageIndex
    if ($frameB.PowerClip.Shapes.Count -or $frameA.PowerClip.Shapes.Count -or $b.ActivePage.Shapes.Count -ne 1) { throw 'Unexpected modification' }
    'PASS cross-document and wrong-page rejection'
    $result=Rpc import_and_powerclip ($target+$clip)
    if (!$result.placed -or $frameB.PowerClip.Shapes.Count -ne 1) { throw 'PowerClip placement failed' }
    $b.Undo()
    if ($b.ActivePage.Shapes.Count -ne 1 -or $b.ActivePage.Shapes.Item(1).PowerClip.Shapes.Count) { throw 'PowerClip undo failed' }
    'PASS bound PowerClip and single undo'
    $b.ActiveLayer.Import($SourcePng,0,$app.CreateStructImportOptions())
    $bitmap=$b.SelectionRange.FirstShape
    $bitmap.SetSize(105,85)
    $bitmap.Rotate(17)
    $bitmap.CreateSelection()
    $original=Rpc inspect_selection @{}
    $result=Rpc replace_bitmap_inplace ($target+@{oldBitmapId=$original.shapeId;newImagePath=$CmykTiff})
    if (!$result.replaced -or $bitmap.Bitmap.SizeWidth -ne $Width -or $bitmap.Bitmap.SizeHeight -ne $Height -or
        $bitmap.Bitmap.Mode -ne 5 -or [Math]::Abs($bitmap.RotationAngle-17) -gt 0.001) { throw 'Replacement mismatch' }
    if ($ExportV14) {
        if (Test-Path -LiteralPath $ExportV14) { throw 'Refusing to overwrite existing document' }
        $options=$app.CreateStructSaveAsOptions()
        $options.Version=14
        $options.EmbedVBAProject=$false
        $b.SaveAs($ExportV14,$options)
    }
    $b.Undo()
    $restored=$b.ActivePage.Shapes.Item(1)
    if ($restored.StaticID -ne [int]$original.shapeId -or $restored.Bitmap.SizeWidth -ne $original.pixelWidth -or
        $restored.Bitmap.SizeHeight -ne $original.pixelHeight) { throw 'Replacement undo failed' }
    "PASS $Width x $Height CMYK replacement, rotation and single undo"
} finally {
    $proc.StandardInput.Close()
    if ($b) { $b.Dirty=$false; $b.Close() }
    if ($a) { $a.Dirty=$false; $a.Close() }
    $proc.Dispose()
}
