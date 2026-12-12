using System.Globalization;

namespace WindowsCdrBridge;

internal sealed partial class CdrComController(ColorCmykConverter colors) : IHostBridge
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
    private readonly Dictionary<object, string> documentIds = new(ReferenceEqualityComparer.Instance);

    private static readonly (string Name, double Ratio)[] AspectRatios =
    [
        ("1:1", 1), ("4:3", 4d / 3), ("3:4", 3d / 4), ("16:9", 16d / 9), ("9:16", 9d / 16),
        ("3:2", 3d / 2), ("2:3", 2d / 3), ("21:9", 21d / 9), ("1:4", 1d / 4), ("4:1", 4),
        ("1:8", 1d / 8), ("8:1", 8),
    ];

    public DocumentContext InspectDocument()
    {
        object document = CorelDrawSession.GetActiveDocument();
        return new(GetDocumentId(document), (int)((dynamic)document).ActivePage.Index);
    }

    private void RequireTarget(object document, string? documentId, int? pageIndex, string? selectionId = null)
    {
        // An unbound legacy request cannot safely disambiguate IDs after a document switch.
        if (documentId is null && pageIndex is null)
        {
            if (selectionId is not null && documentIds.Count != 0 &&
                (documentIds.Count != 1 || !documentIds.ContainsKey(document)))
                throw new BridgeException(ErrorCode.NoSelection, "Bind this request to the active document.", "document-mismatch");
            return;
        }
        dynamic doc = document;
        if (documentId != GetDocumentId(document) || !(bool)doc.Active ||
            (pageIndex.HasValue && (int)doc.ActivePage.Index != pageIndex.Value))
            throw new BridgeException(ErrorCode.NoSelection, "The document or page changed.", "document-mismatch");
        if (selectionId is not null)
        {
            dynamic selected = doc.SelectionRange;
            if ((int)selected.Count != 1 || ShapeId((object)selected.FirstShape) != selectionId)
                throw new BridgeException(ErrorCode.NoSelection, "The selected object changed.", "selection-changed");
        }
    }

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
            object? shape = count == 1 ? (object)selection.FirstShape : null;
            string objectType = shape is null ? "mixed" : DescribeShape(shape);
            string? shapeId = shape is null ? null : ShapeId(shape);
            string documentId = GetDocumentId(document);
            var bounds = ReadBoundsMm(document, (object)selection);
            int pageIndex = (int)doc.ActivePage.Index;
            (int Width, int Height)? pixels = objectType == "bitmap"
                ? ReadBitmapPixels((object)((dynamic)shape!).Bitmap) : null;
            int? bitmapDpi = null;
            if (pixels.HasValue)
            {
                dynamic bitmap = ((dynamic)shape!).Bitmap;
                bitmapDpi = Math.Min((int)bitmap.ResolutionX, (int)bitmap.ResolutionY);
            }
            if (request.ExportReferencePng)
            {
                referencePath = LocalFiles.CreateTemporaryPath("cdr-reference", ".png");
                ExportSelectionPng(document, bounds, pixels is null ? null : shape, referencePath);
                dynamic current = doc.SelectionRange;
                if (!(bool)doc.Active || (int)doc.ActivePage.Index != pageIndex || (int)current.Count != count ||
                    (shapeId is not null && ShapeId((object)current.FirstShape) != shapeId))
                {
                    throw new BridgeException(ErrorCode.NoSelection, "The selection changed during reference export.", "selection-changed");
                }
            }

            return new(bounds.CenterX, bounds.CenterY, bounds.Width, bounds.Height, objectType,
                ClosestAspectRatio(bounds.Width, bounds.Height), referencePath, shapeId, documentId,
                pixels?.Width, pixels?.Height,
                pixels is { } size ? ClosestAspectRatio(size.Width, size.Height) : null, bitmapDpi,
                pageIndex);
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
        RequireTarget(document, request.DocumentId, request.PageIndex, request.TargetFrameId);
        var target = FindTarget(document, request.TargetFrameId);
        dynamic containerShape = target.Shape;
        if (!IsFrame(target.Shape))
            throw new BridgeException(ErrorCode.UnsupportedObjectType, "PowerClip requires a rectangle or a closed curve.");

        string powerClipId = ((int)containerShape.StaticID).ToString(CultureInfo.InvariantCulture);
        dynamic layer = containerShape.Layer;
        dynamic importOptions = CreateImportOptions(document, cmyk: true);

        int[] previousIds = [];
        int? importedId = null;
        bool importAttempted = false;
        string undoGroupId = Guid.NewGuid().ToString("N");
        return InCommandGroup<ImportAndPowerClipResult>(document, PlaceBitmap, RollBackImport);

        ImportAndPowerClipResult PlaceBitmap()
        {
            RequireTarget(document, request.DocumentId, request.PageIndex, request.TargetFrameId);
            if (target.PageToActivate is { } page)
                ((dynamic)page).Activate();

            var frame = ReadBoundsMm(document, target.Shape);
            previousIds = ReadStaticIds((object)layer.Shapes);
            importAttempted = true;
            layer.Import(imagePath, CdrAutoSense, importOptions);

            // Layer.Import selects the imported shapes on return.
            dynamic imported = doc.SelectionRange;
            if ((int)imported.Count != 1)
                throw new BridgeException(ErrorCode.UnsupportedObjectType, "The file must import as one bitmap.");

            dynamic bitmap = imported.FirstShape;
            int newId = (int)bitmap.StaticID;
            int[] current = ReadStaticIds((object)layer.Shapes);
            if (previousIds.Contains(newId) || !current.Contains(newId) ||
                !current.Where(id => id != newId).SequenceEqual(previousIds))
                throw new BridgeException(ErrorCode.UnsupportedObjectType, "Could not identify the imported bitmap.");
            importedId = newId;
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
            if (!importAttempted)
                return;
            int[] current = ReadStaticIds((object)layer.Shapes);
            if (current.SequenceEqual(previousIds) && importedId is null)
                return;
            if (!(bool)doc.Active || importedId is not int owned ||
                !current.Where(id => id != owned).SequenceEqual(previousIds) ||
                (!current.Contains(owned) && FindBitmapLocation((object)layer.Shapes, owned) is null))
                throw new InvalidOperationException("Cannot attribute the undo item to this import.");
            doc.Undo();
            if (!ReadStaticIds((object)layer.Shapes).SequenceEqual(previousIds) ||
                FindBitmapLocation((object)layer.Shapes, owned) is not null)
                throw new InvalidOperationException("PowerClip rollback could not be verified.");
        }
    }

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

    private static void ExportSelectionPng(object document, BoundsMm bounds, object? bitmapShape, string path)
    {
        dynamic doc = document;
        const int dpi = 150;
        const int maxEdge = 4096;
        const int maxBytes = 12 * 1024 * 1024;
        double targetWidth = bounds.Width * (dpi / 25.4);
        double targetHeight = bounds.Height * (dpi / 25.4);
        if (bitmapShape is not null)
        {
            // Export untransformed pixels: the original shape retains its rotation on replacement.
            dynamic bitmap = ((dynamic)bitmapShape).Bitmap;
            bitmap.SaveAs(path, CdrPng, 0).Finish();
            using var image = new ImageMagick.MagickImage(path);
            if (Math.Max(image.Width, image.Height) <= maxEdge && new FileInfo(path).Length <= maxBytes)
                return;
            for (uint edge = maxEdge; edge >= 512; edge = edge * 3 / 4)
            {
                if (Math.Max(image.Width, image.Height) > edge)
                    image.Resize(edge, edge);
                image.Write(path, ImageMagick.MagickFormat.Png);
                if (new FileInfo(path).Length is > 0 and <= maxBytes)
                    return;
            }
            throw Unsupported("The bitmap reference exceeds the upload limit.");
        }
        double pixelScale = Math.Min(1, maxEdge / Math.Max(targetWidth, targetHeight));
        for (int attempt = 0; attempt < 6; attempt++)
        {
            int width = Math.Max(1, (int)Math.Round(targetWidth * pixelScale));
            int height = Math.Max(1, (int)Math.Round(targetHeight * pixelScale));
            dynamic filter = doc.ExportBitmap(path, CdrPng, CdrSelection, CdrRgbColorImage, width, height,
                dpi, dpi, CdrNormalAntiAliasing, false, true);
            filter.Finish();
            long bytes = new FileInfo(path).Length;
            if (bytes is > 0 and <= maxBytes)
                return;
            if (bytes == 0)
                break;
            File.Delete(path);
            pixelScale *= Math.Min(0.8, 0.9 * Math.Sqrt((double)maxBytes / bytes));
        }
        throw new BridgeException(ErrorCode.InternalError, "CorelDRAW did not produce a reference PNG within the upload limit.");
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
                    throw new BridgeException(ErrorCode.UndoTransactionFailed, "Could not roll back the failed CorelDRAW operation.", "rollback", exception);
                }
            }
        }
    }

    private readonly record struct BoundsMm(double CenterX, double CenterY, double Width, double Height);
}
