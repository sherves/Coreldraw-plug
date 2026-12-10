using System.Runtime.InteropServices;

namespace WindowsCdrBridge;

internal static class CorelDrawSession
{
    private static readonly string[] ProgIds =
        ["CorelDRAW.Application", "CorelDRAW.Application.24", "CorelDRAW.Application.23", "CorelDRAW.Application.22"];

    public static object GetActiveDocument()
    {
        if (!OperatingSystem.IsWindows())
            throw new BridgeException(ErrorCode.CdrNotRunning, "CorelDRAW COM requires Windows.");

        bool foundApplication = false;
        var visited = new HashSet<Guid>();
        foreach (var progId in ProgIds)
        {
            var status = CLSIDFromProgIDEx(progId, out var classId);
            if (status == unchecked((int)0x800401F3) || status == unchecked((int)0x80040154))
                continue; // CO_E_CLASSSTRING or REGDB_E_CLASSNOTREG.
            Marshal.ThrowExceptionForHR(status);
            if (!visited.Add(classId))
                continue;

            status = GetActiveObject(in classId, IntPtr.Zero, out var instance);
            if (status == unchecked((int)0x800401E3))
                continue; // MK_E_UNAVAILABLE: no entry in the Running Object Table.
            Marshal.ThrowExceptionForHR(status);
            if (instance is null)
                continue;

            foundApplication = true;
            dynamic application = instance;
            if ((int)application.Documents.Count > 0 && (object?)application.ActiveDocument is { } document)
                return document;
        }

        throw foundApplication
            ? new BridgeException(ErrorCode.NoSelection, "Open a CorelDRAW document and select an object.", "no-active-document")
            : new BridgeException(ErrorCode.CdrNotRunning, "No running CorelDRAW instance is registered for this desktop session.");
    }

    [DllImport("ole32.dll", ExactSpelling = true, CharSet = CharSet.Unicode)]
    private static extern int CLSIDFromProgIDEx(string progId, out Guid classId);

    // .NET 8 lacks the .NET Framework Marshal.GetActiveObject API. Use its native ROT equivalent.
    [DllImport("oleaut32.dll", ExactSpelling = true)]
    private static extern int GetActiveObject(in Guid classId, IntPtr reserved, [MarshalAs(UnmanagedType.IUnknown)] out object? instance);
}
