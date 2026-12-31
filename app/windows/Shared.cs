// What launcher and Host.exe both need: the version named in current.txt, and a look through the list
// of running programs for anything of this application.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Management;
using System.Text;
using System.Text.RegularExpressions;

// Setup and uninstaller hold this mark from before they ask whether something works until the program is
// whole again. While it is there nothing opens and current.txt is theirs alone.
internal static class Changing
{
    public static bool Now
    {
        get
        {
            System.Threading.Mutex held;
            try
            {
                if (!System.Threading.Mutex.TryOpenExisting(@"Local\" + Product.Id + ".changing", System.Security.AccessControl.MutexRights.Synchronize, out held)) return false;
                held.Dispose();
                return true;
            }
            catch (UnauthorizedAccessException) { return true; }        // there, but not ours to open
        }
    }

    // Closes by itself: a program of this folder that stays open would hold the setup up.
    public static void Say()
    {
        var type = Type.GetTypeFromProgID("WScript.Shell", true);
        object shell = Activator.CreateInstance(type);
        try
        {
            const int seconds = 5, information = 0x40, front = 0x10000;
            type.InvokeMember("Popup", System.Reflection.BindingFlags.InvokeMethod, null, shell, new object[] {
                Product.Name + " is being installed or removed just now. Please open it again when that is done.", seconds, Product.Name, information | front });
        }
        finally { System.Runtime.InteropServices.Marshal.ReleaseComObject(shell); }
    }
}

// current.txt in the program folder. First line: the version. A second line "previous=..." stands there
// from an update until the new version has shown that it works, or the user has chosen.
internal sealed class Versions
{
    readonly string root, file;
    public string Current = "", Previous = "";

    public Versions(string root)
    {
        this.root = root;
        file = Path.Combine(root, "current.txt");
        string[] lines = File.Exists(file) ? File.ReadAllLines(file) : new string[0];
        if (lines.Length > 0) Current = lines[0].Trim();
        if (lines.Length > 1 && lines[1].StartsWith("previous=")) Previous = lines[1].Substring(9).Trim();
        if (!Usable(Current)) { Current = Newest(); Previous = ""; }
        if (Previous == Current || !Usable(Previous)) Previous = "";
    }

    bool Usable(string version)
    {
        return Regex.IsMatch(version, @"^app-\d+(\.\d+){1,3}$") && File.Exists(Path.Combine(root, version, "Host.exe"));
    }

    // The newest by number, or null.
    string Newest()
    {
        return Directory.GetDirectories(root, "app-*").Select(Path.GetFileName).Where(Usable)
                        .OrderByDescending(v => new Version(v.Substring(4))).FirstOrDefault();
    }

    // Names one version alone: the update is settled.
    public void Settle(string version)
    {
        string draft = file + ".new";
        File.WriteAllText(draft, version + "\r\n");
        if (File.Exists(file)) File.Replace(draft, file, null); else File.Move(draft, file);
        Current = version;
        Previous = "";
    }
}

internal static class Programs
{
    // Programs that work for others: known by what they were started with.
    const string Helpers = @"^(python.*|cmd|powershell|ssh)\.exe$";
    const string Workers = @"^(llama-server.*|qemu-system.*)\.exe$";

    sealed class Row { public int Id, Parent; public uint Session; public string Name, Path, Line; public DateTime Made; }

    // Null when the whole list was read and nothing of this application is in it; else what is there, or
    // "not known ...". alone: no background host could say anything; if the place file does not say either
    // where engine and machine are, every such program of this session counts. windows: whether other Host.exe count too.
    public static string Left(string root, string data, string version, bool alone, bool windows)
    {
        string left = null;
        for (int look = 0; look < 4; look++)                    // (what is just ending gets its moment)
        {
            if (look > 0) System.Threading.Thread.Sleep(1000);
            left = Look(root, data, version, alone, windows);
            if (left == null) return null;
        }
        return left;
    }

    static string Look(string root, string data, string version, bool alone, bool windows)
    {
        try
        {
            var before = Numbers();
            var rows = new Dictionary<int, Row>();
            using (var search = new ManagementObjectSearcher(@"root\cimv2",
                "SELECT ProcessId, ParentProcessId, SessionId, Name, ExecutablePath, CommandLine, CreationDate FROM Win32_Process",
                new EnumerationOptions { Timeout = TimeSpan.FromSeconds(30), ReturnImmediately = false }))
            using (var found = search.Get())
                foreach (ManagementObject one in found)
                    using (one)
                    {
                        var made = one["CreationDate"] as string;
                        var row = new Row { Id = (int)(uint)one["ProcessId"], Parent = (int)(uint)one["ParentProcessId"], Session = (uint)one["SessionId"],
                                            Name = ((string)one["Name"] ?? "").ToLowerInvariant(), Path = one["ExecutablePath"] as string, Line = one["CommandLine"] as string,
                                            Made = made == null ? DateTime.MinValue : ManagementDateTimeConverter.ToDateTime(made) };
                        rows[row.Id] = row;
                    }
            // Whole only if this program is in it, and every program that was there before and is there still.
            int self = Process.GetCurrentProcess().Id;
            before.IntersectWith(Numbers());
            if (!rows.ContainsKey(self) || before.Any(id => !rows.ContainsKey(id))) return "not known, the list of programs is not whole";

            // Who asked (the installer, the launcher) is not what is asked about.
            var asking = new HashSet<int> { self };
            for (Row at = rows[self], up; rows.TryGetValue(at.Parent, out up) && up.Made <= at.Made && asking.Add(up.Id); at = up)
                if (up.Name == "host.exe" || Regex.IsMatch(up.Name, Helpers) || Regex.IsMatch(up.Name, Workers)) { asking.Remove(up.Id); break; }

            var folders = new List<string> { root, data };
            if (AddPlaces(folders, data, version)) alone = false;
            uint session = rows[self].Session;
            var names = new SortedSet<string>();
            foreach (var row in rows.Values)
            {
                if (asking.Contains(row.Id) || (!windows && row.Name == "host.exe")) continue;
                bool helper = Regex.IsMatch(row.Name, Helpers), worker = Regex.IsMatch(row.Name, Workers);
                bool ours = folders.Any(folder => Lies(row.Path, folder)) || (helper && folders.Any(folder => Names(row.Line, folder)));
                // The machine's tunnel, also when the place file no longer says where the machine is.
                ours = ours || (alone && row.Name == "ssh.exe" && row.Line != null && row.Line.IndexOf(@"\keys\", StringComparison.OrdinalIgnoreCase) >= 0);
                ours = ours || (alone && worker && row.Session == session);
                if (ours) names.Add(row.Name);
                // One of this session that does not let itself be looked at may be ours.
                else if (row.Session == session && (row.Path == null || row.Line == null)
                         && (worker || row.Name == "host.exe" || row.Name == "ssh.exe" || row.Name.StartsWith("python")))
                    names.Add(row.Name + " (number " + row.Id + " in Task Manager; it cannot be looked at and may belong to another program that runs as administrator: close that one first)");
            }
            return names.Count == 0 ? null : string.Join(", ", names);
        }
        catch (Exception fault)
        {
            // Whatever went wrong: it was not read, and that is the answer.
            return "not known, the list of programs could not be read (" + fault.Message.Trim() + ")";
        }
    }

    static HashSet<int> Numbers()
    {
        var numbers = new HashSet<int>();
        foreach (var one in Process.GetProcesses()) using (one) numbers.Add(one.Id);
        return numbers;
    }

    static bool Lies(string path, string folder)
    {
        return path != null && (path.Equals(folder, StringComparison.OrdinalIgnoreCase) || path.StartsWith(folder + "\\", StringComparison.OrdinalIgnoreCase));
    }

    static bool Names(string line, string folder) { return line != null && line.IndexOf(folder + "\\", StringComparison.OrdinalIgnoreCase) >= 0; }

    // Program folder, data folder, every own engine program, and every full path the place file names. Its strict readers are
    // harness\place.py and vm\place.ps1; here a line too many does no harm, a line too few might.
    // True when it was there and says where the machine is, or that there is none.
    static bool AddPlaces(List<string> folders, string data, string version)
    {
        bool known = false;
        string place = Path.Combine(data, "place.txt"), pointer = Path.Combine(version, "place-pointer.txt");
        if (File.Exists(pointer))
        {
            string line = (File.ReadAllLines(pointer).FirstOrDefault(l => l != "" && !l.StartsWith("#")) ?? "").Trim();
            const string local = @"%LOCALAPPDATA%\";
            if (line.StartsWith(local)) line = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), line.Substring(local.Length));
            else if (line.StartsWith(@".\")) line = Path.Combine(version, line.Substring(2));
            if (Regex.IsMatch(line, @"^[A-Za-z]:\\[^<>""|?*]+$")) place = line;
        }
        if (File.Exists(place))
            foreach (var line in File.ReadAllLines(place, Encoding.UTF8))
            {
                var value = line.Substring(line.IndexOf('=') + 1).Trim().TrimEnd('\\');
                bool machine = line.StartsWith("machine=");
                known = known || machine;
                if (line.StartsWith("#") || !Regex.IsMatch(value, @"^[A-Za-z]:\\.")) continue;
                folders.Add(value);
                // The second machine, if there is one, is always beside it (harness\place.py).
                if (machine) folders.Add(Path.Combine(Path.GetDirectoryName(value), "machine-2"));
            }
        // The user's own engine programs, as setup wrote them down (harness\own_engine.py).
        string own = Path.Combine(data, @"storage\engines\programs.txt");
        if (File.Exists(own)) folders.AddRange(File.ReadAllLines(own, Encoding.UTF8).Where(line => line.Trim() != ""));
        return known;
    }
}
