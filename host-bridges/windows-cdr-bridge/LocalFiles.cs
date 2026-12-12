namespace WindowsCdrBridge;

internal static class LocalFiles
{
    public static string ResolveBitmapPath(string? path)
    {
        const string message = "imagePath must identify an existing absolute local file.";
        if (string.IsNullOrWhiteSpace(path) || !Path.IsPathFullyQualified(path))
            throw new BridgeException(ErrorCode.InvalidParams, message);

        string fullPath;
        try
        {
            fullPath = Path.GetFullPath(path);
        }
        catch (Exception exception) when (exception is ArgumentException or IOException or NotSupportedException)
        {
            throw new BridgeException(ErrorCode.InvalidParams, message, inner: exception);
        }

        // Accept drive paths, including the Windows extended-length form. Exclude UNC and device paths.
        var drivePath = fullPath.StartsWith(@"\\?\", StringComparison.Ordinal) ? fullPath.AsSpan(4) : fullPath.AsSpan();
        if (drivePath.Length < 3 || !char.IsAsciiLetter(drivePath[0]) || drivePath[1] != ':' ||
            drivePath[2] != '\\' || !File.Exists(fullPath))
        {
            throw new BridgeException(ErrorCode.InvalidParams, message);
        }

        return fullPath;
    }

    public static string ResolvePhase2BitmapPath(string? path) => ResolveLocalPath(path, directory: false);

    public static string CreateTemporaryPath(string prefix, string extension) =>
        Path.Combine(ResolveLocalPath(Path.TrimEndingDirectorySeparator(Path.GetTempPath()), directory: true),
            $"{prefix}-{Guid.NewGuid():N}{extension}");

    private static string ResolveLocalPath(string? path, bool directory)
    {
        const string message = "Use a bitmap on a local Windows drive without junctions or symbolic links.";
        if (string.IsNullOrWhiteSpace(path) || !Path.IsPathFullyQualified(path))
            throw new BridgeException(ErrorCode.InvalidParams, message);

        try
        {
            string fullPath = Path.GetFullPath(path);
            // Exclude UNC (including extended UNC), device paths, ADS, and mapped drives before touching the file.
            string drivePath = fullPath.StartsWith(@"\\?\", StringComparison.Ordinal) ? fullPath[4..] : fullPath;
            if (drivePath.Length < 3 || !char.IsAsciiLetter(drivePath[0]) || drivePath[1] != ':' ||
                drivePath[2] != '\\' || drivePath.AsSpan(3).Contains(':') ||
                new DriveInfo(drivePath[..3]).DriveType is not (DriveType.Fixed or DriveType.Removable or DriveType.Ram))
            {
                throw new BridgeException(ErrorCode.InvalidParams, message);
            }

            string current = fullPath[..(fullPath.Length - drivePath.Length + 3)];
            foreach (string part in drivePath[3..].Split('\\', StringSplitOptions.RemoveEmptyEntries))
            {
                current = Path.Combine(current, part);
                if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
                    throw new BridgeException(ErrorCode.InvalidParams, message);
            }
            if (!(directory ? Directory.Exists(fullPath) : File.Exists(fullPath)))
                throw new BridgeException(ErrorCode.InvalidParams, message);
            return fullPath;
        }
        catch (Exception exception) when (exception is ArgumentException or IOException or NotSupportedException or UnauthorizedAccessException)
        {
            throw new BridgeException(ErrorCode.InvalidParams, message, inner: exception);
        }
    }

    public static void DeleteTemporaryFile(string path)
    {
        try
        {
            File.Delete(path);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
        {
            Console.Error.WriteLine($"Could not delete temporary file '{path}'. {exception.Message}");
        }
    }
}
