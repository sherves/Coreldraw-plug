using ImageMagick;

namespace WindowsCdrBridge;

internal static class Phase2Image
{
    private const long MaxFileBytes = 128L * 1024 * 1024;
    private const ulong MaxPixels = 64UL * 1024 * 1024;

    public static (int Width, int Height, byte[] Alpha) ReadTransparentPng(FileStream source)
    {
        using var image = Decode(source, pngOnly: true);
        if (!image.HasAlpha || image.Orientation is not (Orientation.Undefined or Orientation.TopLeft))
            throw Invalid("A transparent PNG with normal orientation is required.");

        using var pixels = image.GetPixels();
        byte[]? alpha = pixels.ToByteArray(0, 0, image.Width, image.Height, "A");
        if (alpha is null || alpha.LongLength != (long)image.Width * image.Height ||
            !Array.Exists(alpha, value => value == 0) || !Array.Exists(alpha, value => value >= 128))
        {
            throw Invalid("The PNG must contain a fully transparent background and a visible subject.");
        }
        return (checked((int)image.Width), checked((int)image.Height), alpha);
    }

    public static void PrepareTracePng(string imagePath, string outputPath, bool monochrome)
    {
        using var source = File.OpenRead(imagePath);
        using var image = Decode(source, pngOnly: false);
        image.AutoOrient();
        if (image.GetColorProfile() is not null)
            image.TransformColorSpace(ColorProfiles.SRGB);
        else
            image.ColorSpace = ColorSpace.sRGB;

        if (image.HasAlpha)
        {
            image.BackgroundColor = MagickColors.White;
            image.Alpha(AlphaAction.Remove);
        }
        const uint maxEdge = 2500;
        if (Math.Max(image.Width, image.Height) > maxEdge)
            image.Resize(maxEdge, maxEdge);
        if (monochrome)
        {
            image.ColorSpace = ColorSpace.Gray;
            image.Threshold(new Percentage(50), Channels.Undefined);
        }
        using var destination = new FileStream(outputPath, FileMode.CreateNew);
        image.Write(destination, MagickFormat.Png);
    }

    public static (int Width, int Height) InspectCmykTiff(FileStream source)
    {
        if (ReadFormat(source) != MagickFormat.Tiff)
            throw Invalid("Use a locally converted CMYK TIFF for replacement.");
        try
        {
            using var header = new MagickImage();
            header.Ping(source, new MagickReadSettings { Format = MagickFormat.Tiff });
            ValidateDimensions(header.Width, header.Height);
            if (header.ColorSpace != ColorSpace.CMYK || header.HasAlpha ||
                header.Orientation is not (Orientation.Undefined or Orientation.TopLeft))
            {
                throw new BridgeException(ErrorCode.IccConversionFailed, "Use an opaque, normally oriented CMYK TIFF for replacement.");
            }
            source.Position = 0;
            return (checked((int)header.Width), checked((int)header.Height));
        }
        catch (MagickException exception)
        {
            throw new BridgeException(ErrorCode.IccConversionFailed, "Could not read the CMYK TIFF.", inner: exception);
        }
    }

    private static MagickImage Decode(FileStream source, bool pngOnly)
    {
        MagickFormat format = ReadFormat(source);
        if (format != MagickFormat.Png && (pngOnly || format is not (MagickFormat.Jpeg or MagickFormat.WebP)))
            throw Invalid(pngOnly ? "Expected a transparent PNG." : "Expected a PNG, JPEG or WebP bitmap.");
        try
        {
            using var header = new MagickImage();
            header.Ping(source, new MagickReadSettings { Format = format });
            ValidateDimensions(header.Width, header.Height);
            source.Position = 0;
            return new MagickImage(source, format);
        }
        catch (MagickException exception)
        {
            throw new BridgeException(ErrorCode.InvalidParams, "Could not decode the bitmap.", "invalid-bitmap", exception);
        }
    }

    private static MagickFormat ReadFormat(FileStream source)
    {
        Span<byte> header = stackalloc byte[12];
        if (source.Length < header.Length || source.Length > MaxFileBytes)
            throw Invalid("Bitmap file size is out of range.");
        source.ReadExactly(header);
        source.Position = 0;
        if (header[..8].SequenceEqual(new byte[] { 137, 80, 78, 71, 13, 10, 26, 10 }))
            return MagickFormat.Png;
        if (header[0] == 0xff && header[1] == 0xd8 && header[2] == 0xff)
            return MagickFormat.Jpeg;
        if (header[..4].SequenceEqual("RIFF"u8) && header[8..].SequenceEqual("WEBP"u8))
            return MagickFormat.WebP;
        if (header[..4].SequenceEqual("II\x2a\0"u8) || header[..4].SequenceEqual("MM\0\x2a"u8))
            return MagickFormat.Tiff;
        throw Invalid("Unsupported bitmap format.");
    }

    private static void ValidateDimensions(uint width, uint height)
    {
        if (width == 0 || height == 0 || (ulong)width * height > MaxPixels)
            throw Invalid("Bitmap dimensions are out of range.");
    }

    private static BridgeException Invalid(string message) =>
        new(ErrorCode.InvalidParams, message, "invalid-bitmap");
}
