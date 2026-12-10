using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using Microsoft.CSharp.RuntimeBinder;
using Microsoft.Win32;

namespace WindowsCdrBridge;

internal static class CorelDrawSession
{
    private const int MkEUnavailable = unchecked((int)0x800401E3);
    private const uint ClsctxLocalServer = 4;
    private const uint GaRoot = 2;
    private static readonly Guid ClassFactoryId = new("00000001-0000-0000-C000-000000000046");
    private static readonly Guid UnknownId = new("00000000-0000-0000-C000-000000000046");

    public static object GetActiveDocument()
    {
        using var self = Process.GetCurrentProcess();
        int sessionId = self.SessionId;
        if (sessionId == 0 || !Environment.UserInteractive)
            throw new BridgeException(ErrorCode.CdrNotRunning,
                "CorelDRAW automation requires the same interactive Windows desktop.", "no-interactive-desktop");

        using var host = FindSingleHost(sessionId);
        // Keep the original process handle open so checks refer to that process across COM calls.
        _ = host.SafeHandle;
        nint window = host.MainWindowHandle;
        if (!IsHostWindow(host, window))
            throw UnverifiedHost("The running CorelDRAW process has no visible application window.");

        string? executable = host.MainModule?.FileName;
        if (executable is null || !Path.GetFileName(executable).Equals("CorelDRW.exe", StringComparison.OrdinalIgnoreCase))
            throw UnverifiedHost("Could not verify the CorelDRAW process executable.");

        int major = FileVersionInfo.GetVersionInfo(executable).FileMajorPart;
        if (major is < 22 or > 24)
            throw UnverifiedHost("The running CorelDRAW version is outside the supported 2020–2022 range.");

        using var registration = Registry.ClassesRoot.OpenSubKey($@"CorelDRAW.Application.{major}\CLSID");
        if (!Guid.TryParse(registration?.GetValue(null) as string, out Guid classId))
            throw UnverifiedHost("The running CorelDRAW version has no matching automation registration.");

        int status = GetActiveObject(in classId, IntPtr.Zero, out object? instance);
        if (status == MkEUnavailable)
        {
            VerifyLocalServer(classId, executable);
            VerifyHostStillRunning(host, window, sessionId);
            instance = GetFromClassFactory(in classId, host, window, sessionId);
        }
        else
        {
            Marshal.ThrowExceptionForHR(status);
        }

        if (instance is null)
            throw UnverifiedHost("CorelDRAW returned no automation object.");

        dynamic application = instance;
        nint applicationWindow;
        try
        {
            // The CorelDRAW 2020–2022 SDK exposes the main HWND as a signed Int32.
            if ((int)application.VersionMajor != major)
                throw UnverifiedHost("The automation object reported a different CorelDRAW version.");
            applicationWindow = (nint)(int)application.AppWindow.Handle;
        }
        catch (RuntimeBinderException exception)
        {
            throw new BridgeException(ErrorCode.CdrNotRunning,
                "Could not read the CorelDRAW automation object's version or window.", "unverified-host", exception);
        }

        VerifyHostStillRunning(host, applicationWindow, sessionId);
        if ((int)application.Documents.Count > 0 && (object?)application.ActiveDocument is { } document)
            return document;

        throw new BridgeException(ErrorCode.NoSelection,
            "Open a CorelDRAW document and select an object.", "no-active-document");
    }

    private static Process FindSingleHost(int sessionId)
    {
        Process? host = null;
        Process[] processes = Process.GetProcessesByName("CorelDRW");
        try
        {
            Process[] matches = processes.Where(process => process.SessionId == sessionId && !process.HasExited)
                .Take(2).ToArray();
            if (matches.Length != 1)
            {
                throw matches.Length == 0
                    ? new BridgeException(ErrorCode.CdrNotRunning,
                        "No CorelDRAW process is running in this Windows session.", "no-host-in-session")
                    : new BridgeException(ErrorCode.CdrNotRunning,
                        "More than one CorelDRAW process is running in this Windows session.", "ambiguous-host");
            }

            host = matches[0];
            return host;
        }
        catch (Exception exception) when (exception is InvalidOperationException or Win32Exception)
        {
            throw new BridgeException(ErrorCode.CdrNotRunning,
                "Could not verify running CorelDRAW processes in this Windows session.", "unverified-host", exception);
        }
        finally
        {
            foreach (Process process in processes)
            {
                if (process != host)
                    process.Dispose();
            }
        }
    }

    private static bool IsHostWindow(Process host, nint window) =>
        window != 0 && !host.HasExited && IsWindowVisible(window) &&
        GetAncestor(window, GaRoot) == window &&
        GetWindowThreadProcessId(window, out uint owner) != 0 && owner == (uint)host.Id;

    private static void VerifyHostStillRunning(Process host, nint window, int sessionId)
    {
        using var current = FindSingleHost(sessionId);
        if (current.Id != host.Id || !IsHostWindow(host, window))
            throw UnverifiedHost("The CorelDRAW window could not be bound to the original process.");
    }

    private static void VerifyLocalServer(Guid classId, string executable)
    {
        using var server = Registry.ClassesRoot.OpenSubKey($@"CLSID\{classId:B}\LocalServer32");
        string? command = (server?.GetValue(null) as string)?.TrimStart();
        string? serverExecutable = server?.GetValue("ServerExecutable") as string;
        if (command is null ||
            (!StartsWithPath(command, $"\"{executable}\"") &&
             (executable.Any(char.IsWhiteSpace) || !StartsWithPath(command, executable))) ||
            (serverExecutable is not null && !serverExecutable.Equals(executable, StringComparison.OrdinalIgnoreCase)))
        {
            throw UnverifiedHost("The versioned COM server does not match the running CorelDRAW executable.");
        }
    }

    private static bool StartsWithPath(string command, string path) =>
        command.StartsWith(path, StringComparison.OrdinalIgnoreCase) &&
        (command.Length == path.Length || char.IsWhiteSpace(command[path.Length]));

    private static object? GetFromClassFactory(in Guid classId, Process host, nint window, int sessionId)
    {
        // Corel's class factory can serve a running instance without a ROT entry.
        // COM can also launch a local server if its registration disappears during lookup.
        IClassFactory? factory = null;
        try
        {
            int status = CoGetClassObject(in classId, ClsctxLocalServer, IntPtr.Zero, in ClassFactoryId, out factory);
            VerifyHostStillRunning(host, window, sessionId);
            Marshal.ThrowExceptionForHR(status);
            if (factory is null)
                throw UnverifiedHost("CorelDRAW returned no class factory.");

            // Creation through this proxy is bound to the existing factory connection.
            status = factory.CreateInstance(IntPtr.Zero, in UnknownId, out object? application);
            Marshal.ThrowExceptionForHR(status);
            VerifyHostStillRunning(host, window, sessionId);
            return application;
        }
        catch (Exception exception) when (exception is BridgeException || (exception is COMException && host.HasExited))
        {
            throw new BridgeException(ErrorCode.CdrNotRunning,
                "Could not verify the original CorelDRAW host after class-factory lookup. Windows may have launched a new instance. No document was accessed.",
                "host-activation-race", exception);
        }
        finally
        {
            if (factory is not null)
                Marshal.ReleaseComObject(factory);
        }
    }

    private static BridgeException UnverifiedHost(string message) =>
        new(ErrorCode.CdrNotRunning, message, "unverified-host");

    // .NET 8 lacks the .NET Framework Marshal.GetActiveObject API. Use its native ROT equivalent.
    [DllImport("oleaut32.dll", ExactSpelling = true)]
    private static extern int GetActiveObject(in Guid classId, IntPtr reserved,
        [MarshalAs(UnmanagedType.IUnknown)] out object? instance);

    [DllImport("ole32.dll", ExactSpelling = true)]
    private static extern int CoGetClassObject(in Guid classId, uint context, IntPtr serverInfo, in Guid interfaceId,
        [MarshalAs(UnmanagedType.Interface)] out IClassFactory? factory);

    [ComImport, Guid("00000001-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IClassFactory
    {
        [PreserveSig]
        int CreateInstance(IntPtr outer, in Guid interfaceId, [MarshalAs(UnmanagedType.IUnknown)] out object? instance);
    }

    [DllImport("user32.dll", ExactSpelling = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool IsWindowVisible(nint window);

    [DllImport("user32.dll", ExactSpelling = true)]
    private static extern nint GetAncestor(nint window, uint flags);

    [DllImport("user32.dll", ExactSpelling = true)]
    private static extern uint GetWindowThreadProcessId(nint window, out uint processId);
}
