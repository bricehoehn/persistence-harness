// The few calls into Windows that .NET Framework has no name for.
using System;
using System.Collections;
using System.Collections.Generic;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

internal static class Native
{
    public const int WM_QUERYENDSESSION = 0x11, WM_ENDSESSION = 0x16, WM_SETTINGCHANGE = 0x1A, WM_DPICHANGED = 0x2E0;

    [StructLayout(LayoutKind.Sequential)]
    public struct Rect { public int Left, Top, Right, Bottom; }

    [DllImport("user32.dll")] public static extern int GetDpiForWindow(IntPtr window);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] public static extern bool AllowSetForegroundWindow(int process);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool ShutdownBlockReasonCreate(IntPtr window, string reason);
    [DllImport("user32.dll")] public static extern bool ShutdownBlockReasonDestroy(IntPtr window);
    [DllImport("kernel32.dll")] public static extern bool SetProcessShutdownParameters(int level, int flags);
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)] public static extern int SetCurrentProcessExplicitAppUserModelID(string id);
    [DllImport("uxtheme.dll", CharSet = CharSet.Unicode)] static extern int SetWindowTheme(IntPtr window, string name, string ids);
    [DllImport("uxtheme.dll", EntryPoint = "#135")] static extern int SetPreferredAppMode(int mode);
    [DllImport("uxtheme.dll", EntryPoint = "#136")] static extern void FlushMenuThemes();
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr window, int what, ref int value, int size);

    // ---- dark and light ---------------------------------------------------------------------

    // The menu beside the clock follows Windows only through these two calls, which have no name.
    // Where they are missing the menu stays light.
    public static void MenusFollowWindows()
    {
        try { SetPreferredAppMode(1); FlushMenuThemes(); }
        catch (EntryPointNotFoundException) { }
    }

    public static void DarkTitle(IntPtr window, bool dark)
    {
        int value = dark ? 1 : 0;
        DwmSetWindowAttribute(window, 20, ref value, 4);
    }

    public static void DarkControl(IntPtr control, bool dark) { SetWindowTheme(control, dark ? "DarkMode_Explorer" : "Explorer", null); }

    // ---- processes --------------------------------------------------------------------------

    [DllImport("kernel32.dll", SetLastError = true)] static extern SafeProcess OpenProcess(int access, bool inherit, int id);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll")] static extern bool GetProcessTimes(SafeProcess process, out long created, out long ended, out long kernel, out long user);
    [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(SafeProcess process, out uint code);
    [DllImport("kernel32.dll")] static extern bool TerminateProcess(SafeProcess process, uint code);
    [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(SafeProcess process, uint milliseconds);

    // A process held by its handle, so its number cannot pass to another one meanwhile.
    public sealed class SafeProcess : SafeHandleZeroOrMinusOneIsInvalid
    {
        public SafeProcess() : base(true) { }
        public SafeProcess(IntPtr handle) : base(true) { SetHandle(handle); }
        protected override bool ReleaseHandle() { return CloseHandle(handle); }

        // The process with this number and this creation time, or null when it is gone.
        public static SafeProcess Find(int id, long created)
        {
            var found = OpenProcess(0x101001, false, id);     // synchronize, limited query, terminate
            long made, x;
            if (!found.IsInvalid && GetProcessTimes(found, out made, out x, out x, out x) && made == created && !found.Ended(0)) return found;
            found.Dispose();
            return null;
        }

        public bool Ended(int milliseconds) { return WaitForSingleObject(this, (uint)milliseconds) == 0; }
        public uint Code { get { uint code; return GetExitCodeProcess(this, out code) ? code : uint.MaxValue; } }
        public void End() { TerminateProcess(this, 1); }
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct StartupInfo
    {
        public int Size; public string Reserved, Desktop, Title;
        public int X, Y, Width, Height, Columns, Rows, Fill, Flags;
        public short Show, ReservedSize; public IntPtr ReservedData, Input, Output, Error, Attributes;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ProcessInfo { public IntPtr Process, Thread; public int Id, ThreadId; }

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateProcess(string program, StringBuilder command, IntPtr processSecurity, IntPtr threadSecurity, bool inherit, int flags,
                                     IntPtr environment, string folder, ref StartupInfo start, out ProcessInfo made);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool InitializeProcThreadAttributeList(IntPtr list, int count, int flags, ref IntPtr size);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool UpdateProcThreadAttribute(IntPtr list, uint flags, IntPtr what, IntPtr value, IntPtr size, IntPtr previous, IntPtr returned);
    [DllImport("kernel32.dll")] static extern void DeleteProcThreadAttributeList(IntPtr list);
    [DllImport("kernel32.dll")] static extern bool SetHandleInformation(SafeFileHandle handle, int mask, int flags);

    // Starts a program without a console; what it writes goes into the log. It gets the log and
    // nothing else: with Process.Start it would also hold the installer's pipe open. The secret stands
    // in its environment alone, never in ours, where whatever starts at the same moment would get it.
    public static SafeProcess StartQuiet(string program, string arguments, string folder, FileStream log, string name, string secret)
    {
        IntPtr surroundings = Marshal.StringToHGlobalUni(OurEnvironmentWith(name, secret));
        var size = IntPtr.Zero;
        InitializeProcThreadAttributeList(IntPtr.Zero, 1, 0, ref size);
        IntPtr list = Marshal.AllocHGlobal(size), handles = Marshal.AllocHGlobal(IntPtr.Size);
        bool ready = false;
        try
        {
            IntPtr output = log.SafeFileHandle.DangerousGetHandle();
            SetHandleInformation(log.SafeFileHandle, 1, 1);
            Marshal.WriteIntPtr(handles, output);
            ready = InitializeProcThreadAttributeList(list, 1, 0, ref size);
            if (!ready || !UpdateProcThreadAttribute(list, 0, (IntPtr)0x20002, handles, (IntPtr)IntPtr.Size, IntPtr.Zero, IntPtr.Zero))
                throw new Win32Exception();
            var start = new StartupInfo { Flags = 0x100, Output = output, Error = output, Attributes = list };
            start.Size = Marshal.SizeOf(start);
            ProcessInfo made;
            var command = new StringBuilder("\"" + program + "\" " + arguments);
            const int extended = 0x80000, noWindow = 0x8000000, unicode = 0x400;
            if (!CreateProcess(program, command, IntPtr.Zero, IntPtr.Zero, true, extended | noWindow | unicode, surroundings, folder, ref start, out made))
                throw new Win32Exception();
            CloseHandle(made.Thread);
            return new SafeProcess(made.Process);
        }
        finally
        {
            if (ready) DeleteProcThreadAttributeList(list);
            Marshal.FreeHGlobal(list);
            Marshal.FreeHGlobal(handles);
            Marshal.FreeHGlobal(surroundings);
            GC.KeepAlive(log);
        }
    }

    // As CreateProcess wants it: "name=value" and a zero each, by name, and one zero more at the end.
    static string OurEnvironmentWith(string name, string value)
    {
        var all = new SortedDictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (DictionaryEntry one in Environment.GetEnvironmentVariables()) all[(string)one.Key] = (string)one.Value;
        all[name] = value;
        var text = new StringBuilder();
        foreach (var one in all) text.Append(one.Key).Append('=').Append(one.Value).Append('\0');
        return text.Append('\0').ToString();
    }

    // ---- the taskbar ------------------------------------------------------------------------

    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct PropertyKey { public Guid Set; public int Id; }

    [StructLayout(LayoutKind.Sequential)]
    struct PropertyText { public short Kind, A, B, C; public IntPtr Text, Rest; }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IPropertyStore
    {
        void GetCount(out int count);
        void GetAt(int index, out PropertyKey key);
        void GetValue(ref PropertyKey key, out PropertyText value);
        void SetValue(ref PropertyKey key, ref PropertyText value);
        void Commit();
    }

    [DllImport("shell32.dll", PreserveSig = false)] static extern void SHGetPropertyStoreForWindow(IntPtr window, ref Guid what, out IPropertyStore store);

    // Pinned to the taskbar, the window must start the launcher, not this version's own file:
    // that one is gone after an update.
    public static void Relaunch(IntPtr window, string id, string name, string launcher)
    {
        var what = typeof(IPropertyStore).GUID;
        IPropertyStore store;
        SHGetPropertyStoreForWindow(window, ref what, out store);
        SetText(store, 2, "\"" + launcher + "\"");
        SetText(store, 3, launcher + ",0");
        SetText(store, 4, name);
        SetText(store, 5, id);
        store.Commit();
        Marshal.ReleaseComObject(store);
    }

    static void SetText(IPropertyStore store, int id, string text)
    {
        var key = new PropertyKey { Set = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), Id = id };
        var value = new PropertyText { Kind = 31, Text = Marshal.StringToCoTaskMemUni(text) };
        try { store.SetValue(ref key, ref value); }
        finally { Marshal.FreeCoTaskMem(value.Text); }
    }

    // ---- choosing a folder ------------------------------------------------------------------

    [ComImport, Guid("DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7")] class FileOpenDialog { }

    [ComImport, Guid("42F85136-DB7E-439C-85F1-E4075D135FC8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IFileDialog
    {
        [PreserveSig] int Show(IntPtr owner);
        void SetFileTypes(int count, IntPtr types);
        void SetFileTypeIndex(int index);
        void GetFileTypeIndex(out int index);
        void Advise(IntPtr events, out int cookie);
        void Unadvise(int cookie);
        void SetOptions(int options);
        void GetOptions(out int options);
        void SetDefaultFolder(IntPtr item);
        void SetFolder(IntPtr item);
        void GetFolder(out IntPtr item);
        void GetCurrentSelection(out IntPtr item);
        void SetFileName([MarshalAs(UnmanagedType.LPWStr)] string name);
        void GetFileName([MarshalAs(UnmanagedType.LPWStr)] out string name);
        void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
        void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
        void SetFileNameLabel([MarshalAs(UnmanagedType.LPWStr)] string label);
        void GetResult(out IShellItem item);
    }

    [ComImport, Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IShellItem
    {
        void BindToHandler(IntPtr context, ref Guid handler, ref Guid what, out IntPtr found);
        void GetParent(out IShellItem parent);
        void GetDisplayName(uint form, [MarshalAs(UnmanagedType.LPWStr)] out string name);
    }

    // The folder, or the file, chosen in Windows' own dialog, or null.
    public static string Pick(IntPtr owner, bool folder)
    {
        var dialog = (IFileDialog)new FileOpenDialog();
        try
        {
            int options;
            dialog.GetOptions(out options);
            dialog.SetOptions(options | (folder ? 0x20 : 0x1000) | 0x40);         // folders, or a file that is there; on a real drive only
            if (dialog.Show(owner) != 0) return null;
            IShellItem item;
            string path;
            dialog.GetResult(out item);
            item.GetDisplayName(0x80058000, out path);
            return path;
        }
        finally { Marshal.ReleaseComObject(dialog); }
    }
}
