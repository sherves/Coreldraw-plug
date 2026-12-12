using System.Runtime.InteropServices;
using System.Text;
using System.Text.Json;

namespace WindowsCdrBridge;

internal static class Program
{
    private const string JsonRpcVersion = "2.0";
    private static readonly JsonSerializerOptions WireOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
    };

    [STAThread]
    private static int Main(string[] args)
    {
        var utf8 = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false);
        Console.InputEncoding = utf8;
        Console.OutputEncoding = utf8;
        Environment.SetEnvironmentVariable("MAGICK_OCL_DEVICE", "OFF");
        var colors = new ColorCmykConverter();

        if (args is ["--convert-cmyk", var source, var output])
        {
            try
            {
                colors.ConvertToTiff(source, output);
                return 0;
            }
            catch (BridgeException exception)
            {
                Console.Error.WriteLine($"{exception.Code} {exception.Message}");
                if (exception.InnerException is { } cause)
                    Console.Error.WriteLine(cause.Message);
                return 1;
            }
        }

        if (args.Length != 0)
        {
            Console.Error.WriteLine("Usage: windows-cdr-bridge [--convert-cmyk <source> <output.tif>]");
            return 2;
        }

        IHostBridge bridge = new CdrComController(colors);
        using var input = new StreamReader(Console.OpenStandardInput(), utf8, detectEncodingFromByteOrderMarks: false);
        using var outputStream = new StreamWriter(Console.OpenStandardOutput(), utf8) { NewLine = "\n", AutoFlush = true };
        while (input.ReadLine() is { } line)
        {
            outputStream.WriteLine(JsonSerializer.Serialize(HandleRequest(line, bridge), WireOptions));
        }

        return 0;
    }

    private static object HandleRequest(string line, IHostBridge bridge)
    {
        string? id = null;
        try
        {
            using var json = JsonDocument.Parse(line);
            var request = json.RootElement;
            if (request.ValueKind != JsonValueKind.Object)
                throw new BridgeException(ErrorCode.InvalidRequest, "Expected one JSON-RPC request object per line.");

            if (request.TryGetProperty("id", out var requestId) && requestId.ValueKind == JsonValueKind.String)
                id = requestId.GetString();

            if (id is null || !request.TryGetProperty("jsonrpc", out var version) ||
                version.ValueKind != JsonValueKind.String || version.GetString() != JsonRpcVersion ||
                !request.TryGetProperty("method", out var method) || method.ValueKind != JsonValueKind.String)
            {
                throw new BridgeException(ErrorCode.InvalidRequest, "Expected jsonrpc 2.0, a string id, and a method.");
            }

            if (!request.TryGetProperty("params", out var parameters) || parameters.ValueKind != JsonValueKind.Object)
                throw new BridgeException(ErrorCode.InvalidParams, "Expected a params object.");

            var result = Dispatch(bridge, method.GetString()!, parameters);
            return new { jsonrpc = JsonRpcVersion, id, result };
        }
        catch (JsonException)
        {
            return ErrorResponse(id, ErrorCode.ParseError, "Malformed JSON.");
        }
        catch (BridgeException exception)
        {
            if (exception.InnerException is { } cause)
                Console.Error.WriteLine($"{exception.Message} {cause}");

            return ErrorResponse(id, exception.Code, exception.Message, exception.Reason);
        }
        catch (COMException exception)
        {
            Console.Error.WriteLine(exception);
            return exception.HResult switch
            {
                // RPC_E_CALL_REJECTED, RPC_E_SERVERCALL_RETRYLATER, RPC_E_TIMEOUT.
                unchecked((int)0x80010001) or unchecked((int)0x8001010A) or unchecked((int)0x8001011F) =>
                    ErrorResponse(id, ErrorCode.SidecarTimeout, "CorelDRAW is busy or the COM call timed out."),
                // RPC_E_DISCONNECTED, RPC_E_SERVER_DIED, RPC_E_SERVER_DIED_DNE, RPC_S_SERVER_UNAVAILABLE.
                unchecked((int)0x80010108) or unchecked((int)0x80010007) or unchecked((int)0x80010012) or unchecked((int)0x800706BA) =>
                    ErrorResponse(id, ErrorCode.CdrNotRunning, "The connection to CorelDRAW was lost."),
                _ => ErrorResponse(id, ErrorCode.InternalError, "CorelDRAW automation failed."),
            };
        }
        catch (Exception exception)
        {
            Console.Error.WriteLine(exception);
            return ErrorResponse(id, ErrorCode.InternalError, "The host bridge operation failed.");
        }
    }

    private static object Dispatch(IHostBridge bridge, string method, JsonElement parameters) => method switch
    {
        "inspect_document" => bridge.InspectDocument(),
        "inspect_selection" => bridge.InspectSelection(ReadParams<InspectSelectionRequest>(parameters)),
        "import_and_powerclip" => bridge.ImportAndPowerClip(ReadParams<ImportAndPowerClipRequest>(parameters)),
        "import_transparent_with_cutline" => bridge.ImportTransparentWithCutline(ReadParams<ImportTransparentWithCutlineRequest>(parameters)),
        "replace_bitmap_inplace" => bridge.ReplaceBitmapInPlace(ReadParams<ReplaceBitmapInPlaceRequest>(parameters)),
        "trace_clean_bitmap_to_vector" => bridge.TraceCleanBitmapToVector(ReadParams<TraceCleanBitmapRequest>(parameters)),
        "assemble_editable_poster" => bridge.AssembleEditablePoster(ReadParams<AssembleEditablePosterRequest>(parameters)),
        _ => throw new BridgeException(ErrorCode.MethodNotFound, "Unknown JSON-RPC method."),
    };

    private static T ReadParams<T>(JsonElement parameters) where T : class
    {
        try
        {
            return parameters.Deserialize<T>(WireOptions)!;
        }
        catch (JsonException)
        {
            throw new BridgeException(ErrorCode.InvalidParams, "Invalid method parameters.");
        }
    }

    private static object ErrorResponse(string? id, int code, string message, string? reason = null)
    {
        object error = reason is null ? new { code, message } : new { code, message, data = new { kind = reason } };
        return new { jsonrpc = JsonRpcVersion, id, error };
    }
}
