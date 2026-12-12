using System.Globalization;

namespace WindowsCdrBridge;

internal sealed partial class CdrComController
{
    private const int CdrTiff = 772;
    private const int CdrTraceLineArt = 1;
    private const int CdrTraceHighQualityImage = 6;
    private const int CdrColorRgb = 5;
    private const int CdrCustomPalette = 0;
    private const int CdrCurveSegment = 1;
    private const int CdrNoTransparency = 0;
    private const int CdrFalse = 0;

    private const string CutContour = "CutContour";
    private const string CutPalette = """
        <?xml version="1.0" encoding="UTF-8"?>
        <palette name="CDR Prepress CutContour" guid="19b421d7-c638-4e20-ae84-5f86a32c9759" prefix="CDR" locked="true">
          <colorspaces>
            <cs name="CutContour" fixedID="1" version="1500">
              <color cs="CMYK" tints="0,1,0,0"/>
            </cs>
          </colorspaces>
          <colors><page><color name="CutContour" cs="CutContour" tints="1"/></page></colors>
        </palette>
        """;

    public ReplaceBitmapInPlaceResult ReplaceBitmapInPlace(ReplaceBitmapInPlaceRequest request)
    {
        if (!int.TryParse(request.OldBitmapId, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out int id) || id == 0)
            throw new BridgeException(ErrorCode.InvalidParams, "oldBitmapId must be a CorelDRAW shape StaticID.");

        string imagePath = LocalFiles.ResolvePhase2BitmapPath(request.NewImagePath);
        using var source = File.OpenRead(imagePath);
        var expectedPixels = Phase2Image.InspectCmykTiff(source);
        object document = CorelDrawSession.GetActiveDocument();
        dynamic doc = document;
        // A PowerClip child can be addressed after exiting edit mode, when it is no longer selected.
        RequireTarget(document, request.DocumentId, request.PageIndex,
            request.DocumentId is null ? request.OldBitmapId : null);

        object layer = GetStagingLayer(document);
        object page = doc.ActivePage;
        object pageShapes = ((dynamic)page).Shapes;
        var location = FindBitmapLocation(pageShapes, id) ??
            throw new BridgeException(ErrorCode.NoSelection, "The bitmap no longer exists on the active page.", "bitmap-not-found");
        if (request.PageIndex.HasValue && !location.Ancestors.Any(item => item.IsPowerClip))
            RequireTarget(document, request.DocumentId, request.PageIndex, request.OldBitmapId);
        dynamic shape = location.Shape;
        if ((int)shape.Type != CdrBitmapShape)
            throw Unsupported("The target must be a bitmap.");

        dynamic original = shape.Bitmap;
        object? cloneLink = shape.CloneLink;
        object? clones = shape.Clones;
        if ((bool)shape.Locked || !(bool)shape.Visible || !(bool)shape.Layer.Editable ||
            !(bool)original.Embedded || (bool)original.ExternallyLinked || (bool)original.OPILinked ||
            (bool)original.IsEPS || (bool)original.Watermarked || (bool)original.CropEnvelopeModified ||
            (bool)original.Transparent || (int)shape.Transparency.Type != CdrNoTransparency ||
            (int)shape.Effects.Count != 0 || (object?)shape.PowerClip is not null ||
            (cloneLink is not null && (object?)((dynamic)cloneLink).CloneParent is not null) ||
            (clones is not null && (int)((dynamic)clones).Count != 0))
        {
            throw Unsupported("The bitmap is linked, locked, non-opaque, cropped, or has dependent objects or effects.");
        }

        var originalMatrix = BitmapMatrix.Read(location.Shape);
        originalMatrix.RequireSupported();
        var originalBounds = ReadBoundsMm(document, location.Shape);
        double pivotX = (double)shape.RotationCenterX, pivotY = (double)shape.RotationCenterY;
        var originalPixels = ReadBitmapPixels((object)original);
        int originalMode = (int)original.Mode;
        var oldSiblings = ReadStaticIds(location.Siblings);
        int layerIndex = (int)shape.Layer.AbsoluteIndex;
        int pageIndex = (int)((dynamic)page).Index;
        object options = CreateImportOptions(document, cmyk: true);
        bool changingOriginal = false;

        return WithStagedBitmap<ReplaceBitmapInPlaceResult>(document, layer, imagePath, CdrTiff, options,
            (staged, undoGroupId, _) =>
            {
                dynamic donor = staged;
                if ((int)donor.Bitmap.Mode != CdrCmykColorImage || (bool)donor.Bitmap.Transparent ||
                    ReadBitmapPixels((object)donor.Bitmap) != expectedPixels)
                    throw new BridgeException(ErrorCode.IccConversionFailed, "CorelDRAW did not import the expected opaque CMYK pixels.");

                RequireActivePage(document, pageIndex);
                if (ReadBitmapPixels((object)original) != originalPixels || (int)original.Mode != originalMode ||
                    BitmapMatrix.Read(location.Shape) != originalMatrix)
                    throw Unsupported("The source bitmap changed while the replacement was being imported.");
                changingOriginal = true;
                // Modify the original bitmap object. Its group, PowerClip and StaticID stay in place.
                // CorelDRAW 2020 requires a typed null IDispatch for the optional alpha image.
                object target = original;
                target.GetType().InvokeMember("SetImageData", System.Reflection.BindingFlags.InvokeMethod,
                    null, target, new object[] { donor.Bitmap.Image, new System.Runtime.InteropServices.DispatchWrapper(null), 0, 0 });
                var actual = BitmapMatrix.Read(location.Shape);
                double scaleX = originalMatrix.OriginalWidth / actual.OriginalWidth;
                double scaleY = originalMatrix.OriginalHeight / actual.OriginalHeight;
                if (!double.IsFinite(scaleX) || !double.IsFinite(scaleY) || scaleX <= 0 || scaleY <= 0)
                    throw Unsupported("CorelDRAW returned invalid replacement geometry.");

                shape.SetMatrix(originalMatrix.A * scaleX, originalMatrix.B * scaleY,
                    originalMatrix.C * scaleX, originalMatrix.D * scaleY, originalMatrix.X, originalMatrix.Y);
                shape.SetPositionEx(CdrCenter, (double)doc.ToUnits(originalBounds.CenterX, CdrMillimeter),
                    (double)doc.ToUnits(originalBounds.CenterY, CdrMillimeter));
                if ((double)shape.RotationCenterX != pivotX)
                    shape.RotationCenterX = pivotX;
                if ((double)shape.RotationCenterY != pivotY)
                    shape.RotationCenterY = pivotY;
                VerifyOriginalObject(expectedPixels, CdrCmykColorImage, (int)donor.StaticID);
                return (new(true, undoGroupId), null);
            },
            removeStaged: true,
            verifyRollback: () =>
            {
                if (changingOriginal)
                    VerifyOriginalObject(originalPixels, originalMode);
            },
            hasOwnedChange: () => changingOriginal &&
                (ReadBitmapPixels((object)shape.Bitmap) != originalPixels || (int)shape.Bitmap.Mode != originalMode));

        void VerifyOriginalObject((int Width, int Height) pixels, int mode, int? donorId = null)
        {
            // Reacquire the object after both replacement and Undo. An undo can invalidate old COM shape references.
            var current = FindBitmapLocation((object)((dynamic)page).Shapes, id);
            if (current is null || !current.Ancestors.SequenceEqual(location.Ancestors) ||
                !ReadStaticIds(current.Siblings).Where(siblingId => siblingId != donorId).SequenceEqual(oldSiblings))
            {
                throw Unsupported("CorelDRAW changed the original bitmap's container or stacking order.");
            }

            dynamic bitmapShape = current.Shape;
            dynamic bitmap = bitmapShape.Bitmap;
            var bounds = ReadBoundsMm(document, current.Shape);
            if ((int)bitmapShape.Layer.AbsoluteIndex != layerIndex || (int)bitmap.Mode != mode ||
                (bool)bitmap.Transparent || (bool)bitmap.CropEnvelopeModified ||
                ReadBitmapPixels((object)bitmap) != pixels ||
                !BitmapMatrix.Read(current.Shape).HasSameAxes(originalMatrix) ||
                !CloseMm(bounds.CenterX, originalBounds.CenterX) || !CloseMm(bounds.CenterY, originalBounds.CenterY) ||
                !CloseMm(bounds.Width, originalBounds.Width) || !CloseMm(bounds.Height, originalBounds.Height))
            {
                throw Unsupported("CorelDRAW changed the original geometry or did not apply the expected bitmap data.");
            }
        }
    }

    public ImportTransparentWithCutlineResult ImportTransparentWithCutline(ImportTransparentWithCutlineRequest request)
    {
        if (!double.IsFinite(request.Bleed) || request.Bleed is < -1 or > 10)
            throw new BridgeException(ErrorCode.InvalidParams, "bleed_mm must be between -1 and 10.");
        if (request.CutlinePoints is null)
            throw new BridgeException(ErrorCode.InvalidParams, "cutlinePoints_mm must be an array.");

        string imagePath = LocalFiles.ResolvePhase2BitmapPath(request.ImagePath);
        using var source = File.OpenRead(imagePath);
        var (pixelWidth, pixelHeight, alpha) = Phase2Image.ReadTransparentPng(source);
        var (width, height) = CutoutSize(request, pixelWidth, pixelHeight);
        bool autoCutline = request.CutlinePoints.Length == 0;
        var segments = autoCutline
            ? CutlineVectorizer.FromAlpha(alpha, pixelWidth, pixelHeight, width, height, request.Bleed)
            : CutlineVectorizer.ReadLegacyPoints(request.CutlinePoints);

        object document = CorelDrawSession.GetActiveDocument();
        RequireTarget(document, request.DocumentId, request.PageIndex);
        dynamic doc = document;
        dynamic app = doc.Application;
        object layer = GetStagingLayer(document);
        object options = CreateImportOptions(document, cmyk: false);
        string palettePath = LocalFiles.CreateTemporaryPath("cdr-cutcontour", ".xml");
        object? palette = null;
        try
        {
            using (var file = new FileStream(palettePath, FileMode.CreateNew))
            using (var writer = new StreamWriter(file))
                writer.Write(CutPalette);
            palette = app.Palettes.Open(palettePath);
            dynamic opened = palette!;
            dynamic spot = opened.Colors[opened.FindColor(CutContour)];
            RequireCutContour((object)spot);

            return WithStagedBitmap<ImportTransparentWithCutlineResult>(document, layer, imagePath, CdrPng, options,
                (staged, undoGroupId, trackShape) =>
                {
                    dynamic bitmapShape = staged;
                    dynamic bitmap = bitmapShape.Bitmap;
                    if (!(bool)bitmap.Transparent || ReadBitmapPixels((object)bitmap) != (pixelWidth, pixelHeight))
                        throw Unsupported("CorelDRAW did not import the original bitmap pixels and transparency.");

                    if (autoCutline || request.TargetWidth is not null || request.TargetHeight is not null)
                        bitmapShape.SetSize((double)doc.ToUnits(width, CdrMillimeter), (double)doc.ToUnits(height, CdrMillimeter));
                    var bounds = ReadBoundsMm(document, staged);
                    if (autoCutline && (!CloseMm(bounds.Width, width) || !CloseMm(bounds.Height, height)))
                        throw Unsupported("CorelDRAW did not apply the physical size used to generate the cutline.");

                    dynamic curve = app.CreateCurve(doc);
                    double shiftX = autoCutline ? bounds.CenterX : 0;
                    double shiftY = autoCutline ? bounds.CenterY : 0;
                    dynamic path = curve.CreateSubPath(X(segments[0].Start), Y(segments[0].Start));
                    for (int index = 0; index < segments.Count - 1; index++)
                    {
                        var segment = segments[index];
                        path.AppendCurveSegment2(X(segment.End), Y(segment.End), X(segment.Control1), Y(segment.Control1),
                            X(segment.Control2), Y(segment.Control2), false);
                    }
                    path.Closed = true;
                    dynamic closing = path.LastSegment;
                    var last = segments[^1];
                    closing.Type = CdrCurveSegment;
                    closing.SetStartingControlPointPosition(X(last.Control1), Y(last.Control1));
                    closing.SetEndingControlPointPosition(X(last.Control2), Y(last.Control2));
                    if (!(bool)path.Closed || (int)path.Nodes.Count != segments.Count)
                        throw Unsupported("CorelDRAW did not build the requested closed cutline.");

                    dynamic outlineShape = ((dynamic)layer).CreateCurve(curve);
                    trackShape((int)outlineShape.StaticID);
                    outlineShape.Name = CutContour;
                    outlineShape.Fill.ApplyNoFill();
                    dynamic outline = outlineShape.Outline;
                    // CorelDRAW's hairline preset is 0.003 inches. The COM setter uses document units.
                    double hairline = (double)doc.ToUnits(0.0762, CdrMillimeter);
                    outline.SetProperties(hairline, app.OutlineStyles[0], spot,
                        app.ArrowHeads[0], app.ArrowHeads[0], CdrFalse, CdrFalse);
                    RequireCutContour((object)outline.Color);
                    if ((int)outline.Style.DashCount != 0 ||
                        !CloseMm((double)doc.FromUnits((double)outline.Width, CdrMillimeter), 0.0762))
                        throw Unsupported("CorelDRAW did not apply the hairline width.");

                    dynamic range = app.CreateShapeRange();
                    range.Add(bitmapShape);
                    range.Add(outlineShape);
                    dynamic group = RequireGroup((object)range);
                    int groupId = (int)group.StaticID;
                    trackShape(groupId);
                    int nodeCount = (int)outlineShape.Curve.Nodes.Count;
                    if ((int)group.Shapes.Count != 2 || nodeCount != segments.Count || !(bool)outlineShape.Curve.Closed)
                        throw Unsupported("CorelDRAW did not group the cutline with the bitmap.");
                    return (new(ShapeId((object)group), nodeCount, undoGroupId), groupId);

                    double X(CutPoint point) => (double)doc.ToUnits(point.X + shiftX, CdrMillimeter);
                    double Y(CutPoint point) => (double)doc.ToUnits(point.Y + shiftY, CdrMillimeter);
                });
        }
        finally
        {
            try
            {
                if (palette is not null)
                    ((dynamic)palette).Close();
            }
            catch (System.Runtime.InteropServices.COMException exception)
            {
                Console.Error.WriteLine($"Could not close the temporary CutContour palette. {exception}");
            }
            finally
            {
                LocalFiles.DeleteTemporaryFile(palettePath);
            }
        }
    }

    public TraceCleanBitmapResult TraceCleanBitmapToVector(TraceCleanBitmapRequest request)
    {
        bool monochrome = request.Style switch
        {
            "monochrome" => true,
            "flat_color" => false,
            _ => throw new BridgeException(ErrorCode.InvalidParams, "style must be monochrome or flat_color."),
        };
        string sourcePath = LocalFiles.ResolvePhase2BitmapPath(request.ImagePath);
        string tracePath = LocalFiles.CreateTemporaryPath("cdr-trace", ".png");
        try
        {
            Phase2Image.PrepareTracePng(sourcePath, tracePath, monochrome);
            object document = CorelDrawSession.GetActiveDocument();
            RequireTarget(document, request.DocumentId, request.PageIndex, request.SourceShapeId);
            object layer = GetStagingLayer(document);
            object options = CreateImportOptions(document, cmyk: false);
            return WithStagedBitmap<TraceCleanBitmapResult>(document, layer, tracePath, CdrPng, options,
                (staged, undoGroupId, trackShape) =>
                {
                    dynamic donor = staged;
                    dynamic settings = donor.Bitmap.Trace(monochrome ? CdrTraceLineArt : CdrTraceHighQualityImage,
                        (short)55, (short)60, CdrColorRgb, CdrCustomPalette, monochrome ? 2 : 16, false, true, monochrome);
                    settings.MergeAdjacentObjects = true;
                    settings.GroupObjectsByColor = true;
                    settings.ApplyChanges();
                    dynamic traced = settings.Finish();
                    foreach (int id in ReadStaticIds((object)traced))
                        trackShape(id);
                    int curves = CountClosedCurves((object)traced);
                    if (curves == 0)
                        throw Unsupported("PowerTRACE did not return any closed curves.");

                    if ((int)traced.Count == 1 && (int)traced.FirstShape.Type != CdrGroupShape)
                        traced.Add(donor);
                    dynamic group = RequireGroup((object)traced);
                    int groupId = (int)group.StaticID;
                    trackShape(groupId);
                    donor.Delete();
                    if ((int)group.Type != CdrGroupShape)
                        throw Unsupported("CorelDRAW did not retain a native PowerTRACE group.");
                    if (CountClosedCurves((object)group.Shapes) != curves)
                        throw Unsupported("PowerTRACE grouping changed the curve count.");
                    return (new(ShapeId((object)group), curves, undoGroupId), groupId);
                });
        }
        finally
        {
            LocalFiles.DeleteTemporaryFile(tracePath);
        }
    }

    private static int CountClosedCurves(object collection)
    {
        dynamic shapes = collection;
        int curves = 0;
        int count = (int)shapes.Count;
        for (int index = 1; index <= count; index++)
        {
            dynamic shape = shapes[index];
            if ((object?)shape.PowerClip is not null)
                throw Unsupported("PowerTRACE returned a clipped object.");
            if ((int)shape.Type == CdrGroupShape)
                curves += CountClosedCurves((object)shape.Shapes);
            else if ((int)shape.Type == CdrCurveShape && (bool)shape.Curve.Closed)
                curves++;
            else
                throw Unsupported("PowerTRACE returned an open curve or non-curve object.");
        }
        return curves;
    }

    private static object RequireGroup(object shapeRange)
    {
        dynamic range = shapeRange;
        if ((int)range.Count == 1 && (int)range.FirstShape.Type == CdrGroupShape)
            return range.FirstShape;
        dynamic group = range.Group();
        if ((object?)group is null || (int)group.Type != CdrGroupShape)
            throw Unsupported("CorelDRAW could not create a native group.");
        return group;
    }

    private static (double Width, double Height) CutoutSize(ImportTransparentWithCutlineRequest request, int pixelsX, int pixelsY)
    {
        const double defaultDpi = 300;
        double ratio = (double)pixelsX / pixelsY;
        double height = request.TargetHeight ?? (request.TargetWidth is { } supplied ? supplied / ratio : pixelsY * 25.4 / defaultDpi);
        double width = request.TargetWidth ?? height * ratio;
        if (!double.IsFinite(width) || !double.IsFinite(height) || width is < 0.1 or > 20000 || height is < 0.1 or > 20000 ||
            Math.Abs(width / height / ratio - 1) > 0.001)
        {
            throw new BridgeException(ErrorCode.InvalidParams,
                "Target dimensions must be 0.1 to 20000 mm and preserve the PNG aspect ratio.");
        }
        return (width, height);
    }

    private string GetDocumentId(object document)
    {
        if (documentIds.TryGetValue(document, out string? id))
            return id;

        dynamic open = ((dynamic)document).Application.Documents;
        var stillOpen = new HashSet<object>(ReferenceEqualityComparer.Instance) { document };
        int count = (int)open.Count;
        for (int index = 1; index <= count; index++)
            stillOpen.Add((object)open[index]);
        foreach (object previous in documentIds.Keys.Where(previous => !stillOpen.Contains(previous)).ToArray())
            documentIds.Remove(previous);

        id = Guid.NewGuid().ToString("N");
        documentIds.Add(document, id);
        return id;
    }

    private static object CreateImportOptions(object document, bool cmyk)
    {
        dynamic options = ((dynamic)document).Application.CreateStructImportOptions();
        options.LinkBitmapExternally = false;
        dynamic policy = options.ColorConversionOptions.ColorPolicy;
        if (cmyk)
            policy.ActionForCMYK = ClrAssignBaselineProfile;
        policy.WarnOnMismatchedProfiles = false;
        policy.WarnOnMissingProfiles = false;
        return options;
    }

    private static object GetStagingLayer(object document)
    {
        dynamic doc = document;
        if ((object?)doc.ActivePowerClip is not null)
            throw Unsupported("Exit PowerClip editing before placing or replacing artwork.");
        dynamic layer = doc.ActiveLayer;
        if (!(bool)layer.Editable || !(bool)layer.Visible || (bool)layer.IsSpecialLayer || (bool)layer.Master)
            throw Unsupported("Activate a visible, editable page layer.");
        return layer;
    }

    private static void RequireActivePage(object document, int pageIndex)
    {
        dynamic doc = document;
        if (!(bool)doc.Active || (int)doc.ActivePage.Index != pageIndex || (object?)doc.ActivePowerClip is not null)
            throw new BridgeException(ErrorCode.NoSelection, "The active document or editing context changed.", "document-mismatch");
    }

    private static T WithStagedBitmap<T>(object document, object layerObject, string path, int filter, object options,
        Func<object, string, Action<int>, (T Result, int? GroupId)> work, bool removeStaged = false, Action? verifyRollback = null,
        Func<bool>? hasOwnedChange = null)
    {
        dynamic doc = document;
        dynamic layer = layerObject;
        string undoGroupId = Guid.NewGuid().ToString("N");
        int pageIndex = (int)layer.Page.Index;
        RequireActivePage(document, pageIndex);
        int[] before = ReadStaticIds((object)layer.Shapes);
        var oldIds = before.ToHashSet();
        bool importStarted = false;
        var tracked = new HashSet<int>();
        object originalSelection = doc.SelectionRange;
        bool applyToDuplicate = (bool)doc.ApplyToDuplicate;

        return InCommandGroup<T>(document, Write, Rollback);

        T Write()
        {
            RequireActivePage(document, pageIndex);
            importStarted = true;
            layer.Import(path, filter, (dynamic)options);
            var added = ReadStaticIds((object)layer.Shapes).Where(id => !oldIds.Contains(id)).ToArray();
            dynamic selection = doc.SelectionRange;
            if (added.ToHashSet().SetEquals(ReadStaticIds((object)selection)))
                tracked.UnionWith(added);
            if (added.Length != 1 || (int)selection.Count != 1)
                throw Unsupported("The file must import as one embedded bitmap.");

            dynamic bitmap = selection.FirstShape;
            if ((int)bitmap.StaticID != added[0] || (int)bitmap.Type != CdrBitmapShape ||
                !(bool)bitmap.Bitmap.Embedded)
                throw Unsupported("The file must import as one embedded bitmap.");
            RequireActivePage(document, pageIndex);

            (T Result, int? GroupId) output;
            if (applyToDuplicate)
                doc.ApplyToDuplicate = false;
            try
            {
                output = work((object)bitmap, undoGroupId, TrackShape);
            }
            finally
            {
                if (applyToDuplicate)
                    doc.ApplyToDuplicate = true;
            }
            RequireActivePage(document, pageIndex);
            int expectedNewId = output.GroupId ?? added[0];
            int[] current = ReadStaticIds((object)layer.Shapes);
            if (!current.Contains(expectedNewId) || !current.Where(id => id != expectedNewId).SequenceEqual(before))
                throw Unsupported("CorelDRAW created unexpected objects or changed the existing layer order.");
            if (removeStaged)
                bitmap.Delete();
            return output.Result;
        }

        void TrackShape(int shapeId)
        {
            if (shapeId == 0 || oldIds.Contains(shapeId))
                throw Unsupported("CorelDRAW returned an existing object as newly created artwork.");
            tracked.Add(shapeId);
        }

        void Rollback()
        {
            if (!importStarted)
                return;

            int[] after = ReadStaticIds((object)layer.Shapes);
            int[] added = after.Where(id => !oldIds.Contains(id)).ToArray();
            bool originalChanged = hasOwnedChange?.Invoke() == true;
            if (added.Length == 0 && !originalChanged)
            {
                verifyRollback?.Invoke();
                return;
            }
            if (!after.Where(oldIds.Contains).SequenceEqual(before))
                throw new InvalidOperationException("Existing objects on the import layer changed during the operation.");
            RequireActivePage(document, pageIndex);
            bool ownsNewShape = added.Any(tracked.Contains);
            if (!ownsNewShape && tracked.Count != 0)
                ownsNewShape = tracked.Any(id => FindBitmapLocation((object)layer.Shapes, id) is not null);
            if (!ownsNewShape && !originalChanged)
            {
                // On a throwing import, selection must identify the newly created shapes.
                int[] selected = ReadStaticIds((object)doc.SelectionRange);
                if (tracked.Count != 0 || !added.ToHashSet().SetEquals(selected))
                    throw new InvalidOperationException("Could not attribute the new shapes to the current import.");
            }

            doc.Undo(1);
            if (!ReadStaticIds((object)layer.Shapes).SequenceEqual(before))
                throw new InvalidOperationException("The document layer did not return to its pre-import state.");
            verifyRollback?.Invoke();
            dynamic selection = originalSelection;
            if ((int)selection.Count == 0)
                doc.ClearSelection();
            else
                selection.CreateSelection();
        }
    }

    private static (int Width, int Height) ReadBitmapPixels(object bitmapObject)
    {
        dynamic bitmap = bitmapObject;
        int width = (int)bitmap.SizeWidth, height = (int)bitmap.SizeHeight;
        if (width < 1 || height < 1)
            throw Unsupported("CorelDRAW could not read the bitmap's pixel dimensions.");
        return (width, height);
    }

    private static string ShapeId(object shape) =>
        ((int)((dynamic)shape).StaticID).ToString(CultureInfo.InvariantCulture);

    private static int[] ReadStaticIds(object collection)
    {
        dynamic shapes = collection;
        var ids = new int[(int)shapes.Count];
        for (int index = 0; index < ids.Length; index++)
            ids[index] = (int)shapes[index + 1].StaticID;
        return ids;
    }

    private static BitmapLocation? FindBitmapLocation(object shapes, int id) => Search(shapes, id, [], 0);

    private static BitmapLocation? Search(object collection, int id, ContainerKey[] ancestors, int depth)
    {
        if (depth > 64)
            throw Unsupported("The bitmap container hierarchy is too deep.");
        dynamic shapes = collection;
        int count = (int)shapes.Count;
        for (int index = 1; index <= count; index++)
        {
            dynamic shape = shapes[index];
            int currentId = (int)shape.StaticID;
            if (currentId == id)
                return new((object)shape, collection, ancestors);

            if ((int)shape.Type == CdrGroupShape &&
                Search((object)shape.Shapes, id, [.. ancestors, new(currentId, false)], depth + 1) is { } groupChild)
            {
                return groupChild;
            }

            object? clip = shape.PowerClip;
            if (clip is not null &&
                Search((object)((dynamic)clip).Shapes, id, [.. ancestors, new(currentId, true)], depth + 1) is { } clipChild)
            {
                return clipChild;
            }
        }
        return null;
    }

    private static void RequireCutContour(object colorObject)
    {
        dynamic color = colorObject;
        if (!(bool)color.IsSpot || !string.Equals((string)color.SpotColorName, CutContour, StringComparison.Ordinal))
            throw Unsupported("CorelDRAW could not assign the CutContour spot ink.");
    }

    private static bool CloseMm(double a, double b) => Math.Abs(a - b) <= 0.005;
    private static BridgeException Unsupported(string message) => new(ErrorCode.UnsupportedObjectType, message);

    private readonly record struct ContainerKey(int StaticId, bool IsPowerClip);
    private sealed record BitmapLocation(object Shape, object Siblings, ContainerKey[] Ancestors);

    private readonly record struct BitmapMatrix(double A, double B, double C, double D, double X, double Y,
        double OriginalWidth, double OriginalHeight)
    {
        public static BitmapMatrix Read(object shapeObject)
        {
            dynamic shape = shapeObject;
            double a = 0, b = 0, c = 0, d = 0, x = 0, y = 0;
            shape.GetMatrix(ref a, ref b, ref c, ref d, ref x, ref y);
            return new(a, b, c, d, x, y, (double)shape.OriginalWidth, (double)shape.OriginalHeight);
        }

        public void RequireSupported()
        {
            double xScale = Math.Sqrt(A * A + C * C);
            double yScale = Math.Sqrt(B * B + D * D);
            if (!double.IsFinite(xScale) || !double.IsFinite(yScale) || xScale < 1e-10 || yScale < 1e-10 ||
                !double.IsFinite(X) || !double.IsFinite(Y) ||
                !double.IsFinite(OriginalWidth) || !double.IsFinite(OriginalHeight) ||
                OriginalWidth <= 0 || OriginalHeight <= 0 || A * D - B * C <= 0 ||
                Math.Abs(A * B + C * D) > 1e-6 * xScale * yScale)
            {
                throw Unsupported("Mirrored, skewed, or degenerate bitmaps cannot be safely replaced.");
            }
        }

        public bool HasSameAxes(BitmapMatrix other) =>
            NearlyEqual(A * OriginalWidth, other.A * other.OriginalWidth) &&
            NearlyEqual(C * OriginalWidth, other.C * other.OriginalWidth) &&
            NearlyEqual(B * OriginalHeight, other.B * other.OriginalHeight) &&
            NearlyEqual(D * OriginalHeight, other.D * other.OriginalHeight);

        private static bool NearlyEqual(double left, double right) =>
            Math.Abs(left - right) <= 1e-6 * Math.Max(1, Math.Abs(right));
    }
}
