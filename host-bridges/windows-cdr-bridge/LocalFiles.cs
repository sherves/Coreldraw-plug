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
