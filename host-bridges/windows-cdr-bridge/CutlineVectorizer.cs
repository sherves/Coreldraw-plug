namespace WindowsCdrBridge;

internal readonly record struct CutPoint(double X, double Y)
{
    public static CutPoint operator +(CutPoint a, CutPoint b) => new(a.X + b.X, a.Y + b.Y);
    public static CutPoint operator -(CutPoint a, CutPoint b) => new(a.X - b.X, a.Y - b.Y);
    public static CutPoint operator *(CutPoint point, double scale) => new(point.X * scale, point.Y * scale);
    public double LengthSquared => X * X + Y * Y;
    public double Cross(CutPoint other) => X * other.Y - Y * other.X;
    public double Dot(CutPoint other) => X * other.X + Y * other.Y;
}

internal readonly record struct CubicSegment(CutPoint Start, CutPoint Control1, CutPoint Control2, CutPoint End)
{
    public (CubicSegment Left, CubicSegment Right) Split()
    {
        var a = (Start + Control1) * 0.5;
        var b = (Control1 + Control2) * 0.5;
        var c = (Control2 + End) * 0.5;
        var d = (a + b) * 0.5;
        var e = (b + c) * 0.5;
        var midpoint = (d + e) * 0.5;
        return (new(Start, a, d, midpoint), new(midpoint, e, c, End));
    }
}

internal static class CutlineVectorizer
{
    internal const byte ForegroundAlphaThreshold = 128;
    private const int MinNodes = 30;
    private const int MaxNodes = 150;
    private const int GridEdge = 1400;

    public static List<CubicSegment> ReadLegacyPoints(CutlinePoint[] points)
    {
        if (points.Length < 10 || points.Length > 1 + 3 * MaxNodes || (points.Length - 1) % 3 != 0 ||
            points.Any(point => point is null || !double.IsFinite(point.X) || !double.IsFinite(point.Y) ||
                Math.Abs(point.X) > 100000 || Math.Abs(point.Y) > 100000))
        {
            throw Invalid("Expected the start point followed by cubic control/control/end triples in millimeters.");
        }

        var first = new CutPoint(points[0].X, points[0].Y);
        var last = new CutPoint(points[^1].X, points[^1].Y);
        if ((last - first).LengthSquared > 1e-12)
            throw Invalid("The last cubic endpoint must close the cutline.");

        var segments = new List<CubicSegment>();
        var start = first;
        for (int index = 1; index < points.Length; index += 3)
        {
            var end = index + 3 == points.Length ? first : new CutPoint(points[index + 2].X, points[index + 2].Y);
            segments.Add(new(start, new(points[index].X, points[index].Y), new(points[index + 1].X, points[index + 1].Y), end));
            start = end;
        }
        return ValidateAndSubdivide(segments, validateLegacyCurves: true);
    }

    public static List<CubicSegment> FromAlpha(byte[] alpha, int pixelWidth, int pixelHeight,
        double widthMm, double heightMm, double bleedMm)
    {
        double outerPadding = Math.Max(0, bleedMm);
        double longest = Math.Max(widthMm, heightMm);
        double pitch = Math.Max((longest + 2 * outerPadding) / (GridEdge - 12),
            longest / Math.Max(512, Math.Max(pixelWidth, pixelHeight)));
        int padding = (int)Math.Ceiling(outerPadding / pitch) + 5;
        int width = (int)Math.Ceiling(widthMm / pitch) + 2 * padding;
        int height = (int)Math.Ceiling(heightMm / pitch) + 2 * padding;
        var mask = new bool[width * height];

        // Sample an isotropic physical grid. Alpha below 50% is outside the printable silhouette.
        for (int y = padding; y < height - padding; y++)
        {
            double imageY = (y + 0.5 - height / 2d) * pitch / heightMm + 0.5;
            if (imageY is < 0 or >= 1)
                continue;
            int sourceRow = (int)(imageY * pixelHeight) * pixelWidth;
            for (int x = padding; x < width - padding; x++)
            {
                double imageX = (x + 0.5 - width / 2d) * pitch / widthMm + 0.5;
                if (imageX is >= 0 and < 1)
                    mask[y * width + x] = alpha[sourceRow + (int)(imageX * pixelWidth)] >= ForegroundAlphaThreshold;
            }
        }
        if (!Array.Exists(mask, value => value))
            throw Invalid("No printable silhouette was found at this physical size.");

        var inside = SquaredDistances(mask, width, height, toForeground: true);
        var outside = SquaredDistances(mask, width, height, toForeground: false);
        // Shifting signed Euclidean distance is a circular dilation or erosion in millimeters.
        for (int index = 0; index < inside.Length; index++)
        {
            double signed = mask[index] ? Math.Sqrt(outside[index]) - 0.5 : 0.5 - Math.Sqrt(inside[index]);
            inside[index] = signed + bleedMm / pitch;
        }
        Smooth(inside, outside, width, height);

        var contour = FindOuterContour(inside, width, height);
        var points = contour.Select(point => new CutPoint(
            (point.X + 0.5 - width / 2d) * pitch, (height / 2d - point.Y - 0.5) * pitch)).ToArray();
        double tolerance = Math.Max(0.035, pitch * 0.65);
        var anchors = SimplifyClosed(points, tolerance);
        if (anchors.Count > MaxNodes)
        {
            tolerance = Math.Max(0.35, pitch * 2);
            anchors = SimplifyClosed(points, tolerance);
        }
        if (anchors.Count is < 3 or > MaxNodes)
            throw Invalid("The silhouette cannot be represented by a simple cutline within the node limit.");

        var segments = new List<CubicSegment>(anchors.Count);
        var handles = new CutPoint[anchors.Count];
        for (int index = 0; index < anchors.Count; index++)
        {
            var incoming = anchors[index] - anchors[(index + anchors.Count - 1) % anchors.Count];
            var outgoing = anchors[(index + 1) % anchors.Count] - anchors[index];
            double inLength = Math.Sqrt(incoming.LengthSquared);
            double outLength = Math.Sqrt(outgoing.LengthSquared);
            if (inLength == 0 || outLength == 0)
                throw Invalid("The cutline contains coincident nodes.");
            var direction = incoming * (1 / inLength) + outgoing * (1 / outLength);
            if (direction.LengthSquared < 1e-12)
                throw Invalid("The silhouette contains a reversal that cannot be smoothed.");
            var tangent = direction * (1 / Math.Sqrt(direction.LengthSquared));
            double side = Math.Max(Math.Abs(tangent.Cross(incoming)) / inLength,
                Math.Abs(tangent.Cross(outgoing)) / outLength);
            double length = Math.Min(0.25 * Math.Min(inLength, outLength), tolerance / Math.Max(side, 1e-6));
            handles[index] = tangent * length;
        }
        for (int index = 0; index < anchors.Count; index++)
        {
            int next = (index + 1) % anchors.Count;
            segments.Add(new(anchors[index], anchors[index] + handles[index], anchors[next] - handles[next], anchors[next]));
        }
        return ValidateAndSubdivide(segments);
    }

    private static double[] SquaredDistances(bool[] mask, int width, int height, bool toForeground)
    {
        // The separable squared Euclidean distance transform computes lower envelopes of parabolas.
        const double infinity = 1e10;
        int longest = Math.Max(width, height);
        var distance = new double[mask.Length];
        var input = new double[longest];
        var output = new double[longest];
        var sites = new int[longest];
        var boundaries = new double[longest + 1];
        for (int y = 0; y < height; y++)
        {
            for (int x = 0; x < width; x++)
                input[x] = mask[y * width + x] == toForeground ? 0 : infinity;
            Transform(width);
            Array.Copy(output, 0, distance, y * width, width);
        }
        for (int x = 0; x < width; x++)
        {
            for (int y = 0; y < height; y++)
                input[y] = distance[y * width + x];
            Transform(height);
            for (int y = 0; y < height; y++)
                distance[y * width + x] = output[y];
        }
        return distance;

        void Transform(int count)
        {
            int site = 0;
            sites[0] = 0;
            boundaries[0] = double.NegativeInfinity;
            boundaries[1] = double.PositiveInfinity;
            for (int q = 1; q < count; q++)
            {
                double crossing;
                while (true)
                {
                    int p = sites[site];
                    crossing = (input[q] - input[p] + q * q - p * p) / (2d * (q - p));
                    if (crossing > boundaries[site])
                        break;
                    site--;
                }
                sites[++site] = q;
                boundaries[site] = crossing;
                boundaries[site + 1] = double.PositiveInfinity;
            }
            site = 0;
            for (int q = 0; q < count; q++)
            {
                while (boundaries[site + 1] < q)
                    site++;
                int delta = q - sites[site];
                output[q] = delta * delta + input[sites[site]];
            }
        }
    }

    private static void Smooth(double[] field, double[] scratch, int width, int height)
    {
        // Separable five-tap binomial approximation to a Gaussian.
        Array.Copy(field, scratch, field.Length);
        for (int y = 0; y < height; y++)
        for (int x = 2; x < width - 2; x++)
        {
            int i = y * width + x;
            scratch[i] = (field[i - 2] + 4 * field[i - 1] + 6 * field[i] + 4 * field[i + 1] + field[i + 2]) / 16;
        }
        for (int y = 2; y < height - 2; y++)
        for (int x = 2; x < width - 2; x++)
        {
            int i = y * width + x;
            field[i] = (scratch[i - 2 * width] + 4 * scratch[i - width] +
                6 * scratch[i] + 4 * scratch[i + width] + scratch[i + 2 * width]) / 16;
        }
    }

    // An edge identifier is shared by the two grid cells adjacent to that edge.
    private readonly record struct Edge(int X, int Y, bool Vertical);

    private static List<CutPoint> FindOuterContour(double[] field, int width, int height)
    {
        var neighbors = new Dictionary<Edge, List<Edge>>();
        for (int y = 0; y < height - 1; y++)
        for (int x = 0; x < width - 1; x++)
        {
            int i = y * width + x;
            double a = field[i], b = field[i + 1], c = field[i + width + 1], d = field[i + width];
            if ((a > 0) == (b > 0) && (a > 0) == (c > 0) && (a > 0) == (d > 0))
                continue;

            Edge top = new(x, y, false), right = new(x + 1, y, true);
            Edge bottom = new(x, y + 1, false), left = new(x, y, true);
            // Resolve ambiguous saddle cells using the bilinear interpolant.
            if ((a > 0) == (c > 0) && (a > 0) != (b > 0) && (b > 0) == (d > 0))
            {
                if (a * c >= b * d)
                {
                    Link(top, right);
                    Link(bottom, left);
                }
                else
                {
                    Link(top, left);
                    Link(bottom, right);
                }
            }
            else
            {
                var first = (a > 0) != (b > 0) ? top : (b > 0) != (c > 0) ? right : bottom;
                var last = (d > 0) != (a > 0) ? left : (c > 0) != (d > 0) ? bottom : right;
                Link(first, last);
            }
        }

        if (neighbors.Count > 100000)
            throw Invalid("The transparency contains too many small edges to cut reliably.");

        var seen = new HashSet<Edge>();
        var loops = new List<List<CutPoint>>();
        foreach (var start in neighbors.Keys)
        {
            if (seen.Contains(start))
                continue;
            var loop = new List<CutPoint>();
            Edge next = start;
            Edge? previous = null;
            do
            {
                if (!seen.Add(next) || neighbors[next].Count != 2)
                    throw Invalid("Could not close the silhouette.");
                loop.Add(Interpolate(next));
                Edge candidate = neighbors[next][0] == previous ? neighbors[next][1] : neighbors[next][0];
                previous = next;
                next = candidate;
            } while (next != start);
            loops.Add(loop);
        }

        var outer = loops.MaxBy(loop => Math.Abs(SignedArea(loop)));
        if (outer is null || Math.Abs(SignedArea(outer)) < 4)
            throw Invalid("The bleed leaves no usable silhouette.");
        foreach (var loop in loops)
        {
            if (loop != outer && !Contains(outer, loop[0]))
                throw Invalid("The image has disconnected silhouettes. Use a single connected subject.");
        }
        return outer;

        void Link(Edge edge, Edge other)
        {
            if (!neighbors.TryGetValue(edge, out var pair))
                neighbors.Add(edge, pair = new List<Edge>(2));
            if (!neighbors.TryGetValue(other, out var otherPair))
                neighbors.Add(other, otherPair = new List<Edge>(2));
            pair.Add(other);
            otherPair.Add(edge);
        }

        CutPoint Interpolate(Edge edge)
        {
            int index = edge.Y * width + edge.X;
            double a = field[index];
            double b = field[index + (edge.Vertical ? width : 1)];
            // Keep crossings at grid corners distinct so each cell has a well-defined contour.
            double t = Math.Clamp(a / (a - b), 1e-5, 1 - 1e-5);
            return edge.Vertical ? new(edge.X, edge.Y + t) : new(edge.X + t, edge.Y);
        }
    }

    private static List<CutPoint> SimplifyClosed(CutPoint[] points, double tolerance)
    {
        int opposite = 1;
        for (int index = 2; index < points.Length; index++)
        {
            if ((points[index] - points[0]).LengthSquared > (points[opposite] - points[0]).LengthSquared)
                opposite = index;
        }
        var retained = new bool[points.Length];
        retained[0] = retained[opposite] = true;
        var spans = new Stack<(int Start, int End)>();
        spans.Push((0, opposite));
        spans.Push((opposite, points.Length));
        while (spans.TryPop(out var span))
        {
            double maximum = tolerance * tolerance;
            int farthest = 0;
            for (int index = span.Start + 1; index < span.End; index++)
            {
                double distance = DistanceSquared(points[index], points[span.Start], points[span.End % points.Length]);
                if (distance > maximum)
                {
                    maximum = distance;
                    farthest = index;
                }
            }
            if (farthest == 0)
                continue;
            retained[farthest] = true;
            spans.Push((span.Start, farthest));
            spans.Push((farthest, span.End));
        }
        return points.Where((_, index) => retained[index]).ToList();
    }

    private static List<CubicSegment> ValidateAndSubdivide(List<CubicSegment> segments, bool validateLegacyCurves = false)
    {
        if (segments.Any(segment => (segment.End - segment.Start).LengthSquared < 1e-12))
            throw Invalid("The cutline contains a zero-length segment.");
        if (validateLegacyCurves)
            ValidateLegacyCurves(segments);
        while (segments.Count < MinNodes)
        {
            int longest = 0;
            for (int index = 1; index < segments.Count; index++)
            {
                if ((segments[index].End - segments[index].Start).LengthSquared >
                    (segments[longest].End - segments[longest].Start).LengthSquared)
                    longest = index;
            }
            var (left, right) = segments[longest].Split();
            segments[longest] = left;
            segments.Insert(longest + 1, right);
        }

        // Flatten for topology validation. A bounded recursion depth prevents pathological input
        // from turning the intersection check into an unbounded computation.
        var polygon = new List<CutPoint>();
        foreach (var segment in segments)
            Flatten(segment, 0);
        if (Math.Abs(SignedArea(polygon)) < 1e-6)
            throw Invalid("The cutline does not enclose an area.");
        for (int i = 0; i < polygon.Count; i++)
        for (int j = i + 2; j < polygon.Count; j++)
        {
            if (i == 0 && j == polygon.Count - 1)
                continue;
            if (Intersects(polygon[i], polygon[(i + 1) % polygon.Count],
                    polygon[j], polygon[(j + 1) % polygon.Count]))
                throw Invalid("The fitted cutline intersects itself.");
        }
        return segments;

        void Flatten(CubicSegment segment, int depth)
        {
            const double flatnessSquared = 0.01 * 0.01;
            if (DistanceSquared(segment.Control1, segment.Start, segment.End) <= flatnessSquared &&
                DistanceSquared(segment.Control2, segment.Start, segment.End) <= flatnessSquared)
            {
                polygon.Add(segment.Start);
                if (polygon.Count > 4096)
                    throw Invalid("The cutline is too complex to validate.");
                return;
            }
            if (depth == 12)
                throw Invalid("The cutline is too complex to validate.");
            var (left, right) = segment.Split();
            Flatten(left, depth + 1);
            Flatten(right, depth + 1);
        }
    }

    private static void ValidateLegacyCurves(List<CubicSegment> segments)
    {
        const int maxDepth = 64;
        int remainingChecks = 200000;
        foreach (var segment in segments)
            CheckSimple(segment, 0);
        for (int i = 0; i < segments.Count; i++)
        for (int j = i + 1; j < segments.Count; j++)
        {
            if (i == 0 && j == segments.Count - 1)
                CheckPair(segments[j], segments[i], sharedJoin: true, depth: 0);
            else
                CheckPair(segments[i], segments[j], sharedJoin: j == i + 1, depth: 0);
        }

        void CheckSimple(CubicSegment curve, int depth)
        {
            // The projected derivative is quadratic in Bernstein form. Nonnegative endpoint
            // coefficients and middle >= -sqrt(first * last) make the projection monotone.
            var chord = curve.End - curve.Start;
            double first = (curve.Control1 - curve.Start).Dot(chord);
            double middle = (curve.Control2 - curve.Control1).Dot(chord);
            double last = (curve.End - curve.Control2).Dot(chord);
            if (chord.LengthSquared > 0 && first >= 0 && last >= 0 && (middle >= 0 || middle * middle <= first * last))
                return;

            RequireBudget(depth);
            var (left, right) = curve.Split();
            CheckSimple(left, depth + 1);
            CheckSimple(right, depth + 1);
            CheckPair(left, right, sharedJoin: true, depth: 0);
        }

        void CheckPair(CubicSegment a, CubicSegment b, bool sharedJoin, int depth)
        {
            RequireBudget(depth);
            var ax = Project(a, a.Start, new(1, 0));
            var bx = Project(b, a.Start, new(1, 0));
            if (Disjoint(ax, bx))
                return;
            var ay = Project(a, a.Start, new(0, 1));
            var by = Project(b, a.Start, new(0, 1));
            if (Disjoint(ay, by))
                return;

            // Every projection of a cubic stays within the range of its control points.
            // Chord normals also separate long, nearly parallel pieces with overlapping boxes.
            var normalA = Normal(a.End - a.Start);
            var normalB = Normal(b.End - b.Start);
            if (Disjoint(Project(a, a.Start, normalA), Project(b, a.Start, normalA)) ||
                Disjoint(Project(a, a.Start, normalB), Project(b, a.Start, normalB)) ||
                (sharedJoin && SeparatedAtJoin(a, b)))
                return;

            double sizeA = Math.Max(ax.Max - ax.Min, ay.Max - ay.Min);
            double sizeB = Math.Max(bx.Max - bx.Min, by.Max - by.Min);
            if (sizeA >= sizeB)
            {
                var (left, right) = a.Split();
                CheckPair(left, b, sharedJoin: false, depth: depth + 1);
                CheckPair(right, b, sharedJoin, depth + 1);
            }
            else
            {
                var (left, right) = b.Split();
                CheckPair(a, left, sharedJoin, depth + 1);
                CheckPair(a, right, sharedJoin: false, depth: depth + 1);
            }
        }

        void RequireBudget(int depth)
        {
            if (depth >= maxDepth || --remainingChecks < 0)
                throw Invalid("The cutline intersects itself or has curves too close to validate.");
        }
    }

    private static bool SeparatedAtJoin(CubicSegment a, CubicSegment b)
    {
        var join = a.End;
        var incoming = join - a.Control2;
        if (incoming.LengthSquared == 0)
            incoming = join - (a.Control1 == join ? a.Start : a.Control1);
        var outgoing = b.Control1 - join;
        if (outgoing.LengthSquared == 0)
            outgoing = (b.Control2 == join ? b.End : b.Control2) - join;
        if (incoming.LengthSquared == 0 || outgoing.LengthSquared == 0)
            return false;

        var bisector = incoming * (1 / Math.Sqrt(incoming.LengthSquared)) +
            outgoing * (1 / Math.Sqrt(outgoing.LengthSquared));
        return Separates(bisector) || Separates(Normal(incoming)) || Separates(Normal(outgoing));

        bool Separates(CutPoint axis)
        {
            var ra = Project(a, join, axis);
            var rb = Project(b, join, axis);
            double start = (a.Start - join).Dot(axis);
            double end = (b.End - join).Dot(axis);
            // Both cubics are simple by now. If one stays strictly on its side except at the
            // join, their only possible common point on the separating line is the join.
            return (ra.Max <= 0 && rb.Min >= 0 && (start < 0 || end > 0)) ||
                (rb.Max <= 0 && ra.Min >= 0 && (end < 0 || start > 0));
        }
    }

    private static CutPoint Normal(CutPoint vector) => new(-vector.Y, vector.X);

    private static (double Min, double Max) Project(CubicSegment curve, CutPoint origin, CutPoint axis)
    {
        double start = (curve.Start - origin).Dot(axis), end = (curve.End - origin).Dot(axis);
        double first = (curve.Control1 - origin).Dot(axis), second = (curve.Control2 - origin).Dot(axis);
        return (Math.Min(Math.Min(start, end), Math.Min(first, second)),
            Math.Max(Math.Max(start, end), Math.Max(first, second)));
    }

    private static bool Disjoint((double Min, double Max) a, (double Min, double Max) b) =>
        a.Max < b.Min || b.Max < a.Min;

    private static double DistanceSquared(CutPoint point, CutPoint start, CutPoint end)
    {
        var chord = end - start;
        double length = chord.LengthSquared;
        if (length == 0)
            return (point - start).LengthSquared;
        double t = Math.Clamp((point - start).Dot(chord) / length, 0, 1);
        return (point - (start + chord * t)).LengthSquared;
    }

    private static double SignedArea(List<CutPoint> polygon)
    {
        double twiceArea = 0;
        for (int i = 0; i < polygon.Count; i++)
            twiceArea += polygon[i].Cross(polygon[(i + 1) % polygon.Count]);
        return twiceArea / 2;
    }

    private static bool Contains(List<CutPoint> polygon, CutPoint probe)
    {
        bool inside = false;
        for (int i = 0; i < polygon.Count; i++)
        {
            var a = polygon[i];
            var b = polygon[(i + 1) % polygon.Count];
            if ((a.Y > probe.Y) != (b.Y > probe.Y) &&
                probe.X < a.X + (b.X - a.X) * (probe.Y - a.Y) / (b.Y - a.Y))
                inside = !inside;
        }
        return inside;
    }

    private static bool Intersects(CutPoint a, CutPoint b, CutPoint c, CutPoint d)
    {
        if (Math.Max(a.X, b.X) < Math.Min(c.X, d.X) || Math.Max(c.X, d.X) < Math.Min(a.X, b.X) ||
            Math.Max(a.Y, b.Y) < Math.Min(c.Y, d.Y) || Math.Max(c.Y, d.Y) < Math.Min(a.Y, b.Y))
            return false;

        return Math.Sign((b - a).Cross(c - a)) * Math.Sign((b - a).Cross(d - a)) <= 0 &&
            Math.Sign((d - c).Cross(a - c)) * Math.Sign((d - c).Cross(b - c)) <= 0;
    }

    private static BridgeException Invalid(string message) =>
        new(ErrorCode.InvalidParams, message, "invalid-cutline");
}
