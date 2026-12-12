using System.Text.Json;
using System.Text.Json.Serialization;

namespace WindowsCdrBridge;

internal interface IHostBridge
{
    DocumentContext InspectDocument();
    InspectSelectionResult InspectSelection(InspectSelectionRequest request);
    ImportAndPowerClipResult ImportAndPowerClip(ImportAndPowerClipRequest request);
    ImportTransparentWithCutlineResult ImportTransparentWithCutline(ImportTransparentWithCutlineRequest request);
    ReplaceBitmapInPlaceResult ReplaceBitmapInPlace(ReplaceBitmapInPlaceRequest request);
    TraceCleanBitmapResult TraceCleanBitmapToVector(TraceCleanBitmapRequest request);
    AssembleEditablePosterResult AssembleEditablePoster(AssembleEditablePosterRequest request);
}

internal sealed record InspectSelectionRequest(
    [property: JsonPropertyName("export_reference_png")] bool ExportReferencePng = false);

internal sealed record InspectSelectionResult(
    [property: JsonPropertyName("centerX_mm")] double CenterX,
    [property: JsonPropertyName("centerY_mm")] double CenterY,
    [property: JsonPropertyName("width_mm")] double Width,
    [property: JsonPropertyName("height_mm")] double Height,
    string ObjectType,
    string ClosestAspectRatio,
    string? ReferencePngPath,
    string? ShapeId,
    string DocumentId,
    int? PixelWidth,
    int? PixelHeight,
    string? BitmapAspectRatio,
    int? BitmapDpi,
    int PageIndex);

internal sealed record DocumentContext(string DocumentId, int PageIndex);
internal sealed record ImportAndPowerClipRequest(string ImagePath, string? TargetFrameId = null,
    string? DocumentId = null, int? PageIndex = null);
internal sealed record ImportAndPowerClipResult(bool Placed, string PowerClipId, string UndoGroupId);

internal sealed record ImportTransparentWithCutlineRequest(
    string ImagePath,
    [property: JsonPropertyName("cutlinePoints_mm")] CutlinePoint[] CutlinePoints,
    [property: JsonPropertyName("bleed_mm")] double Bleed = 2,
    [property: JsonPropertyName("targetWidth_mm")] double? TargetWidth = null,
    [property: JsonPropertyName("targetHeight_mm")] double? TargetHeight = null,
    string? DocumentId = null, int? PageIndex = null);

internal sealed record CutlinePoint(
    [property: JsonPropertyName("x_mm")] double X,
    [property: JsonPropertyName("y_mm")] double Y);

internal sealed record ImportTransparentWithCutlineResult(string GroupId, int CutlineNodeCount, string UndoGroupId);
internal sealed record ReplaceBitmapInPlaceRequest(string OldBitmapId, string NewImagePath, string? DocumentId = null,
    int? PageIndex = null);
internal sealed record ReplaceBitmapInPlaceResult(bool Replaced, string UndoGroupId);
internal sealed record TraceCleanBitmapRequest(string ImagePath, string Style,
    string? DocumentId = null, int? PageIndex = null, string? SourceShapeId = null);
internal sealed record TraceCleanBitmapResult(string GroupId, int CurveCount, string UndoGroupId);
internal sealed record AssembleEditablePosterRequest(
    string BackgroundImagePath, ForegroundLayer[] ForegroundLayers, PosterText[] Texts);

internal sealed record ForegroundLayer(string ImagePath, int ZIndex);
internal sealed record PosterText(
    string Content,
    [property: JsonPropertyName("centerX_mm")] double CenterX,
    [property: JsonPropertyName("centerY_mm")] double CenterY,
    [property: JsonPropertyName("fontHeight_mm")] double FontHeight,
    bool IsDarkText,
    [property: JsonPropertyName("fillColorCMYK")] JsonElement? FillColorCmyk = null);

internal sealed record AssembleEditablePosterResult(string UndoGroupId, int LayerCount, int TextCount);

internal static class ErrorCode
{
    public const int NoSelection = -32001;
    public const int CdrNotRunning = -32002;
    public const int UnsupportedObjectType = -32003;
    public const int IccConversionFailed = -32004;
    public const int UndoTransactionFailed = -32005;
    public const int SidecarTimeout = -32006;

    public const int ParseError = -32700;
    public const int InvalidRequest = -32600;
    public const int MethodNotFound = -32601;
    public const int InvalidParams = -32602;
    public const int InternalError = -32603;
}

internal sealed class BridgeException(int code, string message, string? reason = null, Exception? inner = null)
    : Exception(message, inner)
{
    public int Code { get; } = code;
    public string? Reason { get; } = reason;

    public static BridgeException NotImplementedInPhase1() =>
        new(ErrorCode.UnsupportedObjectType, "Phase 1 未实现", "not-implemented-in-phase1");
}
