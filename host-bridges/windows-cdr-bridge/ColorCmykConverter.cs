using ImageMagick;

namespace WindowsCdrBridge;

internal sealed class ColorCmykConverter
{
    private const string ProfileVariable = "CDR_CMYK_ICC_PROFILE";
    private const string DefaultProfileName = "JapanColor2011Coated.icc";

    public void ConvertToTiff(string sourcePath, string outputPath)
    {
        string? temporaryPath = null;
        try
        {
            string output = Path.GetFullPath(outputPath);
            if (!Path.GetExtension(output).Equals(".tif", StringComparison.OrdinalIgnoreCase) &&
                !Path.GetExtension(output).Equals(".tiff", StringComparison.OrdinalIgnoreCase))
            {
                throw new BridgeException(ErrorCode.InvalidParams, "The CMYK output path must end in .tif or .tiff.");
            }

            var profile = LoadTargetProfile();
            using var source = File.OpenRead(sourcePath);
            using var image = new MagickImage(source);
            image.AutoOrient();
            ConvertToCmyk(image, profile);
            image.Depth = 8;
            image.Settings.Compression = CompressionMethod.LZW;

            string stagingPath = Path.Combine(Path.GetDirectoryName(output)!, $".cdr-cmyk-{Guid.NewGuid():N}.tif");
            using (var destination = new FileStream(stagingPath, FileMode.CreateNew))
            {
                temporaryPath = stagingPath;
                image.Write(destination, MagickFormat.Tiff);
            }

            File.Move(stagingPath, output);
            temporaryPath = null;
        }
        catch (Exception exception) when (IsColorOrFileError(exception))
        {
            throw new BridgeException(ErrorCode.IccConversionFailed, "Could not create the CMYK TIFF.", inner: exception);
        }
        finally
        {
            if (temporaryPath is not null)
                LocalFiles.DeleteTemporaryFile(temporaryPath);
        }
    }

    public void RequireCmykBitmap(string imagePath)
    {
        try
        {
            using var source = File.OpenRead(imagePath);
            using var image = new MagickImage();
            image.Ping(source);
            if (image.ColorSpace != ColorSpace.CMYK)
            {
                throw new BridgeException(ErrorCode.IccConversionFailed,
                    "imagePath must be a locally converted CMYK bitmap.", "cmyk-image-required");
            }
        }
        catch (Exception exception) when (IsColorOrFileError(exception))
        {
            throw new BridgeException(ErrorCode.IccConversionFailed, "Could not read the CMYK bitmap.", inner: exception);
        }
    }

    public (int Cyan, int Magenta, int Yellow, int Black) ConvertSrgbSample(byte red, byte green, byte blue)
    {
        try
        {
            using var image = new MagickImage(new MagickColor(red, green, blue), 1, 1);
            ConvertToCmyk(image, LoadTargetProfile());
            using var pixels = image.GetPixels();
            var sample = pixels.ToByteArray(0, 0, 1, 1, "CMYK");
            if (sample is not { Length: 4 })
                throw new BridgeException(ErrorCode.IccConversionFailed, "Could not read the converted CMYK sample.");

            // Convert LittleCMS's Q8 channel values to CorelDRAW's 0–100 channel scale.
            return (ToPercent(sample[0]), ToPercent(sample[1]), ToPercent(sample[2]), ToPercent(sample[3]));
        }
        catch (Exception exception) when (IsColorOrFileError(exception))
        {
            throw new BridgeException(ErrorCode.IccConversionFailed, "Could not convert the text color sample.", inner: exception);
        }
    }

    private static int ToPercent(byte channel) => (int)Math.Round(channel * (100d / 255));

    private static void ConvertToCmyk(MagickImage image, IColorProfile target)
    {
        if (image.ColorSpace == ColorSpace.CMYK)
            throw new BridgeException(ErrorCode.IccConversionFailed, "Use the existing CMYK bitmap directly or provide an RGB source.");

        image.BlackPointCompensation = true;
        image.RenderingIntent = RenderingIntent.Relative;
        if (image.GetColorProfile() is not null)
        {
            image.TransformColorSpace(ColorProfiles.SRGB);
        }
        else
        {
            // Untagged generated images are treated as sRGB. Normalize grayscale/linear inputs before adding the ICC tag.
            image.ColorSpace = ColorSpace.sRGB;
        }

        if (image.HasAlpha)
        {
            image.BackgroundColor = MagickColors.White;
            image.Alpha(AlphaAction.Remove);
        }

        if (!image.TransformColorSpace(ColorProfiles.SRGB, target) ||
            image.ColorSpace != ColorSpace.CMYK || image.GetColorProfile()?.ColorSpace != ColorSpace.CMYK)
        {
            throw new BridgeException(ErrorCode.IccConversionFailed, "LittleCMS did not produce a profiled CMYK image.");
        }
    }

    private static IColorProfile LoadTargetProfile()
    {
        string? configured = Environment.GetEnvironmentVariable(ProfileVariable);
        if (!string.IsNullOrWhiteSpace(configured))
        {
            try
            {
                return ReadCmykProfile(configured);
            }
            catch (Exception exception) when (IsColorOrFileError(exception))
            {
                Console.Error.WriteLine($"Could not load {ProfileVariable}. Trying {DefaultProfileName}. {exception.Message}");
            }
        }

        string defaultPath = Path.Combine(AppContext.BaseDirectory, "icc-profiles", DefaultProfileName);
        try
        {
            return ReadCmykProfile(defaultPath);
        }
        catch (Exception exception) when (IsColorOrFileError(exception))
        {
            throw new BridgeException(ErrorCode.IccConversionFailed,
                $"Could not load {DefaultProfileName}. Install it beside the sidecar under icc-profiles or set {ProfileVariable}.",
                "icc-profile-unavailable", exception);
        }
    }

    private static IColorProfile ReadCmykProfile(string path)
    {
        if (!Path.IsPathFullyQualified(path))
            throw new ArgumentException("The ICC profile path must be absolute.");

        var profile = new ColorProfile(path);
        if (profile.ColorSpace != ColorSpace.CMYK)
            throw new InvalidDataException("The destination ICC profile must be CMYK.");
        return profile;
    }

    private static bool IsColorOrFileError(Exception exception) =>
        exception is MagickException or IOException or InvalidDataException or UnauthorizedAccessException or ArgumentException
            or NotSupportedException or DllNotFoundException or BadImageFormatException or TypeInitializationException;
}
