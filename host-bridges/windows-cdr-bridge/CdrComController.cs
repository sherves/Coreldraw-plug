using System.Globalization;

namespace WindowsCdrBridge;

internal sealed class CdrComController(ColorCmykConverter colors) : IHostBridge
{
    // Numeric COM enum values from the CorelDRAW automation type library.
    private const int CdrMillimeter = 3;
    private const int CdrRectangleShape = 1;
    private const int CdrCurveShape = 3;
    private const int CdrBitmapShape = 5;
    private const int CdrGroupShape = 7;
    private const int CdrAutoSense = 0;
    private const int CdrPng = 802;
    private const int CdrSelection = 2;
    private const int CdrRgbColorImage = 4;
    private const int CdrCmykColorImage = 5;
    private const int CdrNormalAntiAliasing = 1;
    private const int CdrCenter = 9;
    private const int CdrTrue = -1;
    private const int ClrAssignBaselineProfile = 0;

    private static readonly (string Name, double Ratio)[] AspectRatios =
    [
        ("1:1", 1), ("4:3", 4d / 3), ("3:4", 3d / 4), ("16:9", 16d / 9), ("9:16", 9d / 16),
        ("3:2", 3d / 2), ("2:3", 2d / 3), ("21:9", 21d / 9), ("1:4", 1d / 4), ("4:1", 4),
        ("1:8", 1d / 8), ("8:1", 8),
    ];

    public InspectSelectionResult InspectSelection(InspectSelectionRequest request)
    {
        object document = CorelDrawSession.GetActiveDocument();
        dynamic doc = document;
        dynamic selection = doc.SelectionRange;
        int count = (int)selection.Count;
        if (count == 0)
            throw new BridgeException(ErrorCode.NoSelection, "Select an object in CorelDRAW.");

        string? referencePath = null;
        try
        {
            // ExportBitmap writes a file. This group contains no changes to the document.
            return InCommandGroup<InspectSelectionResult>(document, () =>
            {
                string objectType = count == 1 ? DescribeShape((object)selection.FirstShape) : "mixed";
                var bounds = ReadBoundsMm(document, (object)selection);
                string aspect = ClosestAspectRatio(bounds.Width, bounds.Height);
                if (request.ExportReferencePng)
                {
                    referencePath = Path.Combine(Path.GetTempPath(), $"cdr-reference-{Guid.NewGuid():N}.png");
                    ExportSelectionPng(document, bounds, referencePath);
                }

                return new(bounds.CenterX, bounds.CenterY, bounds.Width, bounds.Height, objectType, aspect, referencePath);
            });
        }
        catch
        {
            if (referencePath is not null)
                LocalFiles.DeleteTemporaryFile(referencePath);
            throw;
        }
    }

    public ImportAndPowerClipResult ImportAndPowerClip(ImportAndPowerClipRequest request)
    {
        string imagePath = LocalFiles.ResolveBitmapPath(request.ImagePath);
        colors.RequireCmykBitmap(imagePath);
        object document = CorelDrawSession.GetActiveDocument();
        dynamic doc = document;
        var target = FindTarget(document, request.TargetFrameId);
        dynamic containerShape = target.Shape;
        if (!IsFrame(target.Shape))
            throw new BridgeException(ErrorCode.UnsupportedObjectType, "PowerClip requires a rectangle or a closed curve.");

        string powerClipId = ((int)containerShape.StaticID).ToString(CultureInfo.InvariantCulture);
        dynamic layer = containerShape.Layer;
        dynamic importOptions = doc.Application.CreateStructImportOptions();
        importOptions.LinkBitmapExternally = false;
        // Preserve CMYK channel values already prepared by LittleCMS. This policy is scoped to this import.
        dynamic colorPolicy = importOptions.ColorConversionOptions.ColorPolicy;
        colorPolicy.ActionForCMYK = ClrAssignBaselineProfile;
        colorPolicy.WarnOnMismatchedProfiles = false;
        colorPolicy.WarnOnMissingProfiles = false;

        int previousShapeCount = 0;
        bool importAttempted = false;
        bool importedShapes = false;
        string undoGroupId = Guid.NewGuid().ToString("N");
        return InCommandGroup<ImportAndPowerClipResult>(document, PlaceBitmap, RollBackImport);

        ImportAndPowerClipResult PlaceBitmap()
        {
            if (target.PageToActivate is { } page)
                ((dynamic)page).Activate();

            var frame = ReadBoundsMm(document, target.Shape);
            previousShapeCount = (int)layer.Shapes.Count;
            importAttempted = true;
            layer.Import(imagePath, CdrAutoSense, importOptions);
            importedShapes = (int)layer.Shapes.Count > previousShapeCount;

            // Layer.Import selects the imported shapes on return.
            dynamic imported = doc.SelectionRange;
            if (!importedShapes || (int)imported.Count != 1)
                throw new BridgeException(ErrorCode.UnsupportedObjectType, "The file must import as one bitmap.");

            dynamic bitmap = imported.FirstShape;
            if ((int)bitmap.Type != CdrBitmapShape)
                throw new BridgeException(ErrorCode.UnsupportedObjectType, "The imported object must be a bitmap.");
            if ((int)bitmap.Bitmap.Mode != CdrCmykColorImage)
                throw new BridgeException(ErrorCode.IccConversionFailed, "CorelDRAW did not import a CMYK bitmap.");

            var image = ReadBoundsMm(document, (object)bitmap);
            double scale = Math.Min(frame.Width / image.Width, frame.Height / image.Height);
            bool applyToDuplicate = (bool)doc.ApplyToDuplicate;
            if (applyToDuplicate)
                doc.ApplyToDuplicate = false;
            try
            {
                bitmap.SetSize(
                    (double)doc.ToUnits(image.Width * scale, CdrMillimeter),
                    (double)doc.ToUnits(image.Height * scale, CdrMillimeter));
                bitmap.SetPositionEx(CdrCenter,
                    (double)doc.ToUnits(frame.CenterX, CdrMillimeter),
                    (double)doc.ToUnits(frame.CenterY, CdrMillimeter));
            }
            finally
            {
                if (applyToDuplicate)
                    doc.ApplyToDuplicate = true;
            }

            bitmap.AddToPowerClip(containerShape, CdrTrue);
            return new(true, powerClipId, undoGroupId);
        }

        void RollBackImport()
        {
            // An empty group may have no undo entry. Never undo the user's previous command.
            if (importAttempted && (importedShapes || (int)layer.Shapes.Count > previousShapeCount))
                doc.Undo();
        }
    }

    public ImportTransparentWithCutlineResult ImportTransparentWithCutline(ImportTransparentWithCutlineRequest request) =>
        throw BridgeException.NotImplementedInPhase1();

    public ReplaceBitmapInPlaceResult ReplaceBitmapInPlace(ReplaceBitmapInPlaceRequest request) =>
        throw BridgeException.NotImplementedInPhase1();

    public AssembleEditablePosterResult AssembleEditablePoster(AssembleEditablePosterRequest request) =>
        throw BridgeException.NotImplementedInPhase1();

    internal object CreateTextFillColor(object application, byte red, byte green, byte blue)
    {
        dynamic app = application;
        if (red < 45 && green < 45 && blue < 45)
            return app.CreateCMYKColor(0, 0, 0, 100);

        var sample = colors.ConvertSrgbSample(red, green, blue);
        return app.CreateCMYKColor(sample.Cyan, sample.Magenta, sample.Yellow, sample.Black);
    }

    private static (object Shape, object? PageToActivate) FindTarget(object document, string? frameId)
    {
        dynamic doc = document;
        if (frameId is null)
        {
            dynamic selection = doc.SelectionRange;
            int count = (int)selection.Count;
            if (count == 0)
                throw new BridgeException(ErrorCode.NoSelection, "Select a PowerClip frame in CorelDRAW.");
            if (count != 1)
                throw new BridgeException(ErrorCode.UnsupportedObjectType, "Select exactly one PowerClip frame.");
            return ((object)selection.FirstShape, null);
        }

        if (!int.TryParse(frameId, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out int staticId) || staticId == 0)
            throw new BridgeException(ErrorCode.InvalidParams, "targetFrameId must be a CorelDRAW shape StaticID.");

        dynamic activePage = doc.ActivePage;
        // Page.FindShape(Name, Type, StaticID, Recursive). Empty Name and cdrNoShape select by ID only.
        if ((object?)activePage.FindShape("", 0, staticId, true) is { } activeShape)
            return (activeShape, null);

        int activeIndex = (int)activePage.Index;
        dynamic pages = doc.Pages;
        int pageCount = (int)pages.Count;
        for (int index = 1; index <= pageCount; index++)
        {
            if (index == activeIndex)
                continue;
            dynamic page = pages[index];
            if ((object?)page.FindShape("", 0, staticId, true) is { } shape)
                return (shape, (object)page);
        }

        throw new BridgeException(ErrorCode.NoSelection, "The target frame does not exist in the active document.", "frame-not-found");
    }

    private static string DescribeShape(object shapeObject)
    {
        dynamic shape = shapeObject;
        return (int)shape.Type switch
        {
            CdrRectangleShape => "rect_frame",
            CdrCurveShape when (bool)shape.Curve.Closed => "curve_container",
            CdrBitmapShape => "bitmap",
            CdrGroupShape => "group",
            _ => throw new BridgeException(ErrorCode.UnsupportedObjectType, "This selection type is not supported."),
        };
    }

    private static bool IsFrame(object shapeObject)
    {
        dynamic shape = shapeObject;
        int type = (int)shape.Type;
        return type == CdrRectangleShape || (type == CdrCurveShape && (bool)shape.Curve.Closed);
    }

    private static BoundsMm ReadBoundsMm(object document, object shapeOrRange)
    {
        dynamic doc = document;
        dynamic shape = shapeOrRange;
        var bounds = new BoundsMm(
            (double)doc.FromUnits((double)shape.CenterX, CdrMillimeter),
            (double)doc.FromUnits((double)shape.CenterY, CdrMillimeter),
            (double)doc.FromUnits((double)shape.SizeWidth, CdrMillimeter),
            (double)doc.FromUnits((double)shape.SizeHeight, CdrMillimeter));

        if (!double.IsFinite(bounds.CenterX) || !double.IsFinite(bounds.CenterY) ||
            !double.IsFinite(bounds.Width) || !double.IsFinite(bounds.Height) || bounds.Width <= 0 || bounds.Height <= 0)
        {
            throw new BridgeException(ErrorCode.UnsupportedObjectType, "The object must have finite bounds and positive dimensions.");
        }

        return bounds;
    }

    private static string ClosestAspectRatio(double width, double height)
    {
        // Log distance treats equivalent percentage changes in landscape and portrait alike.
        double logRatio = Math.Log(width) - Math.Log(height);
        return AspectRatios.MinBy(candidate => Math.Abs(logRatio - Math.Log(candidate.Ratio))).Name;
    }

    private static void ExportSelectionPng(object document, BoundsMm bounds, string path)
    {
        dynamic doc = document;
        const int dpi = 150;
        const int maxEdge = 4096;
        double pixelScale = Math.Min(dpi / 25.4, maxEdge / Math.Max(bounds.Width, bounds.Height));
        int width = Math.Max(1, (int)Math.Round(bounds.Width * pixelScale));
        int height = Math.Max(1, (int)Math.Round(bounds.Height * pixelScale));

        dynamic filter = doc.ExportBitmap(path, CdrPng, CdrSelection, CdrRgbColorImage, width, height,
            dpi, dpi, CdrNormalAntiAliasing, false, true);
        filter.Finish();
        if (!File.Exists(path) || new FileInfo(path).Length == 0)
            throw new BridgeException(ErrorCode.InternalError, "CorelDRAW did not produce the reference PNG.");
    }

    private static T InCommandGroup<T>(object document, Func<T> operation, Action? rollback = null)
    {
        dynamic doc = document;
        try
        {
            doc.BeginCommandGroup("AI 印前生成");
        }
        catch (Exception exception)
        {
            throw new BridgeException(ErrorCode.UndoTransactionFailed, "Could not start the CorelDRAW undo group.", "begin", exception);
        }

        bool failed = true;
        try
        {
            var result = operation();
            failed = false;
            return result;
        }
        finally
        {
            try
            {
                doc.EndCommandGroup();
            }
            catch (Exception exception)
            {
                throw new BridgeException(ErrorCode.UndoTransactionFailed, "Could not close the CorelDRAW undo group.", "end", exception);
            }

            if (failed && rollback is not null)
            {
                try
                {
                    rollback();
                }
                catch (Exception exception)
                {
                    throw new BridgeException(ErrorCode.UndoTransactionFailed, "Could not undo the failed CorelDRAW import.", "rollback", exception);
                }
            }
        }
    }

    private readonly record struct BoundsMm(double CenterX, double CenterY, double Width, double Height);
}
