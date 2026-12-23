// Host.exe: the window and the icon beside the clock, one per signed-in user. It starts and watches
// the background host (python -m app.host) and talks to it through one private file and four requests.
// It never owns a run: the background host starts runs apart from both, so nothing here can end one.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class Program
{
    public static readonly string Version = Trimmed(AppDomain.CurrentDomain.BaseDirectory);
    public static readonly string Root = Path.GetDirectoryName(Version);
    public static readonly string Data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), Product.Name);
    const string Names = @"Local\" + Product.Id;

    static string Trimmed(string folder) { return folder.TrimEnd('\\'); }

    // Hands an address or a file to Windows. The checks' build (-Check) only writes down what is no
    // stop file, so that they open nothing on the desktop of whoever runs them.
    public static void Open(string what)
    {
#if CHECK
        if (!what.EndsWith(".cmd")) { File.AppendAllText(Path.Combine(Data, "opened.txt"), what + "\n"); return; }
#endif
        using (Process.Start(new ProcessStartInfo(what) { UseShellExecute = true, WorkingDirectory = Root })) { }
    }

    [STAThread]
    static int Main(string[] arguments)
    {
        Func<string, bool> asked = name => Array.IndexOf(arguments, name) >= 0;
        using (var only = new Mutex(false, Names + ".only"))
        using (var show = new EventWaitHandle(false, EventResetMode.AutoReset, Names + ".show"))
        using (var shown = new EventWaitHandle(false, EventResetMode.AutoReset, Names + ".shown"))
        using (var end = new EventWaitHandle(false, EventResetMode.ManualReset, Names + ".end"))
        {
            if (asked("--quit"))
            {
                string note = "";
                string answer = Quit(asked("--for-uninstall") ? "uninstall" : asked("--for-update") ? "update" : "quit", asked("--if-idle"), only, end, ref note);
                if (answer != null) answer = "still there: " + answer;
                var said = Encoding.UTF8.GetBytes((answer ?? "all gone") + "\r\n" + (note == "" ? "" : note + "\r\n"));
                using (var output = Console.OpenStandardOutput()) output.Write(said, 0, said.Length);
                return answer == null ? 0 : 1;
            }
            Native.SetCurrentProcessExplicitAppUserModelID(Product.Id);
            Native.MenusFollowWindows();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            bool hidden = asked("--hidden"), back = false;
            if (!Take(only, 0))
            {
                if (hidden) return 0;
                Native.AllowSetForegroundWindow(-1);
                shown.Reset();
                show.Set();
                // Either the open program answers, or it was just closing and this one takes its place.
                int who = WaitAny(only, shown);
                if (who == 1) return 0;
                if (who != 0)
                {
                    MessageBox.Show(Product.Name + " is already open but does not answer. Please try again in a moment, or sign out of Windows and in again.",
                                    Product.Name, MessageBoxButtons.OK, MessageBoxIcon.Warning);
                    return 1;
                }
                show.Reset();
            }
            if (Changing.Now)                                      // looked at only now, so that no opening slips past a setup
            {
                only.ReleaseMutex();
                if (!hidden) Changing.Say();
                return 0;
            }
            try
            {
                end.Reset();
                Native.SetProcessShutdownParameters(0x3FF, 0);     // asked first at sign-out, while the others still work
                using (var tray = new Tray(hidden, asked("--went-back"), asked("--fresh")))
                {
                    var signals = new Thread(() =>
                    {
                        while (WaitHandle.WaitAny(new WaitHandle[] { end, show }) == 1) { tray.ShowFromOutside(); shown.Set(); }
                        tray.EndFromOutside();
                    }) { IsBackground = true };
                    signals.Start();
                    Application.Run();
                    back = tray.Back;
                    hidden = tray.Hidden;
                }
            }
            finally { only.ReleaseMutex(); }
            return back ? GoBack(hidden) : 0;
        }
    }

    // Only after everything of this version is proven gone (Tray.TryBack), and with the place free for the other one.
    static int GoBack(bool hidden)
    {
        try
        {
            if (Changing.Now) return 0;                            // current.txt is the setup's now
            var versions = new Versions(Root);
            if (versions.Previous == "") throw new IOException("The version before is not there any more.");
            versions.Settle(versions.Previous);
            string folder = Path.Combine(Root, versions.Current);
            using (Process.Start(new ProcessStartInfo(Path.Combine(folder, "Host.exe"), "--went-back" + (hidden ? " --hidden" : ""))
                                 { WorkingDirectory = folder, UseShellExecute = false })) { }
            return 0;
        }
        catch (Exception fault)
        {
            if (!(fault is IOException || fault is UnauthorizedAccessException || fault is System.ComponentModel.Win32Exception)) throw;
            MessageBox.Show("The version before could not be opened.\n\n" + fault.Message, Product.Name, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 0;                                              // settled as far as it can be: the launcher must not try again
        }
    }

    static bool Take(Mutex only, int milliseconds)
    {
        try { return only.WaitOne(milliseconds); }
        catch (AbandonedMutexException) { return true; }
    }

    static int WaitAny(Mutex only, WaitHandle shown)
    {
        try { return WaitHandle.WaitAny(new[] { only, shown }, 8000); }
        catch (AbandonedMutexException) { return 0; }
    }

    // Without the background host nobody takes the address for other devices out of Tailscale. "" when there is none.
    static string Address()
    {
        try
        {
            string kept = File.ReadAllText(Path.Combine(Data, "host", "remote.json"));
            var port = Regex.Match(kept, @"""port"": ([0-9]{1,5})\b");
            if (!kept.Contains("\"placed\": true") || !port.Success) return "";
            return "The address for your other devices may still be set up in Tailscale. To remove it, run this line in PowerShell as administrator: "
                 + "tailscale serve --https=" + port.Groups[1].Value + " --set-path=/ off";
        }
        catch (IOException) { return ""; }
        catch (UnauthorizedAccessException) { return ""; }
    }

    // For installer and launcher: null when everything is proven gone, else what is still there. The run
    // and its machine are the background host's to stop; that nothing is left, the list of programs shows.
    // idle: only if no run works; then none is stopped.
    static string Quit(string reason, bool idle, Mutex only, EventWaitHandle end, ref string note)
    {
        bool alone;
        using (var host = new BackHost())
        {
            alone = !host.Connect(60000);
            string left;
            if (alone)
            {
                // Damaged: no background host can be started. Then the list alone decides.
                host.EndIfStartedHere();
                left = Programs.Left(Root, Data, Version, true, false);
                if (left != null) return left + ". Use Emergency stop, then try again.";
                note = Address();
            }
            else
            {
                left = host.Quit(reason, idle);
                if (idle && left != null) left = host.AtWork() ?? left; // (the run by its name)
                note = host.Note;
                if (left != null)
                {
                    host.EndIfStartedHere();
                    return left;
                }
                if (!host.Process.Ended(20000)) return "the background host";
            }
        }
        end.Set();
        if (!Take(only, 20000)) return "the window";
        only.ReleaseMutex();
        return Programs.Left(Root, Data, Version, alone, true);
    }
}

internal enum Phase { Starting, Ready, Silent, Down, Over }

// What the background host last said about the run.
internal sealed class RunState
{
    public string Run = "", Line = "", Loading = "", NoticeTitle = "", NoticeText = "", Wish = "", WishRun = "";
    public bool Working, Attention, Healthy, LookForUpdates;
    public long Notice, WishNumber;                                 // each told, or done, once

    public static RunState Read(Dictionary<string, object> said)
    {
        var state = new RunState {
            Run = said["run"] as string ?? "", Line = said["line"] as string ?? "", Working = (bool)said["working"],
            Attention = (bool)said["attention"], Healthy = (bool)said["healthy"], LookForUpdates = (bool)said["look_for_updates"] };
        var load = said["loading"] as Dictionary<string, object>;
        if (load != null) state.Loading = load.ContainsKey("failed") || load.ContainsKey("paused") ? "" : load["percent"] == null ? "downloading" : "downloading, " + Convert.ToInt32(load["percent"]) + " %";
        var notice = said["notice"] as Dictionary<string, object>;
        if (notice != null) { state.Notice = Convert.ToInt64(notice["id"]); state.NoticeTitle = (string)notice["title"]; state.NoticeText = (string)notice["text"]; }
        var wish = (Dictionary<string, object>)said["wish"];
        state.WishNumber = Convert.ToInt64(wish["id"]);
        state.Wish = (string)wish["act"];
        state.WishRun = (string)wish["run"];
        return state;
    }
}

// The background host: found or started, watched, started again, asked.
internal sealed class BackHost : IDisposable
{
    const int Restarts = 3;
    static readonly TimeSpan Within = TimeSpan.FromMinutes(10);
    static readonly string HostFile = Path.Combine(Program.Data, "host", "host.json");
    public static readonly string Log = Path.Combine(Program.Data, "logs", "host-start.log");

    readonly Queue<DateTime> starts = new Queue<DateTime>();
    readonly ManualResetEvent stop = new ManualResetEvent(false);
    readonly AutoResetEvent again = new AutoResetEvent(false);
    Native.SafeProcess started;                                     // the last one started here
    string key = "";
    // The page's session and key. Only this memory has them: every background host started here gets the same, so an
    // open tab goes on when one ended, and they are gone with this program.
    readonly string pageKeys = Secret() + " " + Secret();
    volatile bool tired;

    public Native.SafeProcess Process { get; private set; }
    public Uri Address { get; private set; }
    public string HostVersion { get; private set; }
    public string Note { get; private set; }                         // what the user has to know after a quit, or ""
    public bool Answered { get; private set; }                      // whether any gave a proper answer here
    public event Action<Phase, RunState> Changed;                   // on the watching thread

    // ---- finding and starting ---------------------------------------------------------------

    // Reads host.json; true when it names a process that is there now. The process number alone is
    // not enough: Windows gives numbers again.
    public bool Find()
    {
        try
        {
            var said = Parse(File.ReadAllText(HostFile));
            Uri address;
            if (!Uri.TryCreate(said["address"] as string, UriKind.Absolute, out address)) return false;
            if (address.Scheme != "http" || address.Host != "127.0.0.1" || address.AbsolutePath != "/" || address.Query != "") return false;
            var process = Native.SafeProcess.Find(Convert.ToInt32(said["pid"]), Convert.ToInt64(said["created"]));
            if (process == null) return false;
            Process = process;
            Address = address;
            key = (string)said["key"];
            HostVersion = said["version"] as string;
            return true;
        }
        catch (Exception fault)
        {
            if (fault is IOException || fault is UnauthorizedAccessException || Unreadable(fault)) return false;
            throw;
        }
    }

    // Attaches to the background host that is there, or starts one and waits for it.
    public bool Connect(int milliseconds)
    {
        if (Find()) return true;
        if (!Start()) return false;
        for (var until = DateTime.UtcNow.AddMilliseconds(milliseconds); DateTime.UtcNow < until && !stop.WaitOne(0); )
        {
            // Ended at once: perhaps another one, started at the same moment, holds the storage and is just getting ready.
            if (started.Ended(100) && until > DateTime.UtcNow.AddSeconds(3)) until = DateTime.UtcNow.AddSeconds(3);
            if (Find()) return true;
            stop.WaitOne(50);
        }
        return false;
    }

    static string Secret()
    {
        var bytes = new byte[32];
        using (var random = System.Security.Cryptography.RandomNumberGenerator.Create()) random.GetBytes(bytes);
        return Convert.ToBase64String(bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_');
    }

    bool Start()
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Log));
            using (var log = new FileStream(Log, FileMode.Create, FileAccess.Write, FileShare.ReadWrite | FileShare.Delete))
            {
                started = null;
                try
                {
                    started = Native.StartQuiet(Path.Combine(Program.Version, @".venv\Scripts\pythonw.exe"),
                                                "-B -m app.host --data \"" + Program.Data + "\"", Program.Version, log,
                                                "APP_PAGE_KEYS", pageKeys);              // (a command line can be listed)
                    return true;
                }
                catch (System.ComponentModel.Win32Exception fault)
                {
                    var text = Encoding.UTF8.GetBytes("The background host could not be started: " + fault.Message + "\r\n");
                    log.Write(text, 0, text.Length);
                    return false;
                }
            }
        }
        catch (IOException) { return false; }                       // the log is held or the disk is full
        catch (UnauthorizedAccessException) { return false; }
    }

    public void EndIfStartedHere()
    {
        if (started == null || started.Ended(0)) return;
        if (Process != null) Process.End();
        started.End();
    }

    // ---- watching ---------------------------------------------------------------------------

    public void Watch() { new Thread(Work) { IsBackground = true, Name = "background host" }.Start(); }

    // The user's "Try again": a host that is there but does not answer is ended first. A run is apart from it.
    public void Restart()
    {
        if (Process != null && !Process.Ended(0)) Process.End();
        again.Set();
    }

    // After an update nothing came in time: ends the trying, so that "Down" is said.
    public void GiveUp()
    {
        tired = true;
        EndIfStartedHere();
    }

    void Say(Phase phase, RunState state) { var to = Changed; if (to != null && !stop.WaitOne(0)) to(phase, state); }

    void Work()
    {
        while (!stop.WaitOne(0))
        {
            if (!Find())
            {
                var now = DateTime.UtcNow;
                while (starts.Count > 0 && now - starts.Peek() > Within) starts.Dequeue();
                if (tired || starts.Count > Restarts)
                {
                    Say(Phase.Down, null);
                    if (WaitHandle.WaitAny(new WaitHandle[] { stop, again }) == 0) return;
                    starts.Clear();
                    tired = false;
                    continue;
                }
                Say(Phase.Starting, null);
                if (starts.Count > 0 && stop.WaitOne(1000)) return;
                starts.Enqueue(now);
                if (!Connect(60000))
                {
                    if (started != null) started.End();             // it never got ready
                    continue;
                }
            }
            if (Follow()) { Say(Phase.Over, null); return; }
        }
    }

    // Until the background host ends; true when it ended because it was asked to (exit code 0).
    bool Follow()
    {
        long seen = 0;
        DateTime failing = DateTime.MinValue;
        while (!stop.WaitOne(0))
        {
            var asked = DateTime.UtcNow;
            try
            {
                var said = Ask("GET", "/host/state?after=" + seen, null, 75000);
                long next = Convert.ToInt64(said["seq"]);
                var state = RunState.Read(said);
                failing = DateTime.MinValue;
                Answered = true;
                Say(Phase.Ready, state);
                if (next == seen && DateTime.UtcNow - asked < TimeSpan.FromSeconds(1)) stop.WaitOne(1000);
                seen = next;
            }
            catch (Exception fault)
            {
                if (!NoAnswer(fault)) throw;
                if (Process.Ended(1000)) return Process.Code == 0;
                if (failing == DateTime.MinValue) failing = asked;
                if (DateTime.UtcNow - failing > TimeSpan.FromSeconds(5)) Say(Phase.Silent, null);
                Find();                                             // perhaps a new one with a new key
                seen = 0;
            }
        }
        return false;
    }

    // ---- asking -----------------------------------------------------------------------------

    public static bool NoAnswer(Exception fault) { return fault is IOException || Unreadable(fault); }

    static bool Unreadable(Exception fault)
    {
        return fault is ArgumentException || fault is InvalidOperationException || fault is KeyNotFoundException || fault is InvalidCastException
            || fault is FormatException || fault is OverflowException || fault is NullReferenceException;
    }

    static Dictionary<string, object> Parse(string text) { return (Dictionary<string, object>)new JavaScriptSerializer().DeserializeObject(text); }

    // One connection, one request, one answer. .NET's own web classes send a request again by themselves
    // when a connection breaks, key and all, to whoever listens there by then. So: the key is sent only
    // when the host still lives after the connection stands, and an answer counts only if it lives after
    // it, or has ended properly (code 0) with it.
    Dictionary<string, object> Ask(string method, string path, object body, int milliseconds)
    {
        var ended = new IOException("the background host has ended");
        var until = DateTime.UtcNow.AddMilliseconds(milliseconds);
        var words = body == null ? new byte[0] : Encoding.UTF8.GetBytes(new JavaScriptSerializer().Serialize(body));
        var head = Encoding.ASCII.GetBytes(method + " " + path + " HTTP/1.0\r\nHost: " + Address.Authority + "\r\nX-Host-Key: " + key
            + "\r\nContent-Type: application/json\r\nContent-Length: " + words.Length + "\r\nConnection: close\r\n\r\n");
        using (var line = new TcpClient(AddressFamily.InterNetwork))
        {
            try { line.Connect(IPAddress.Loopback, Address.Port); }
            catch (SocketException fault) { throw new IOException(fault.Message, fault); }
            if (Process.Ended(0)) throw ended;
            using (var stream = line.GetStream())
            {
                stream.WriteTimeout = milliseconds;
                stream.Write(head, 0, head.Length);
                stream.Write(words, 0, words.Length);
                var read = new byte[131072];
                int length = 0, got, start = -1, whole = int.MaxValue;
                do
                {
                    int left = (int)(until - DateTime.UtcNow).TotalMilliseconds;
                    if (left <= 0 || length == read.Length) throw new IOException("no whole answer");
                    stream.ReadTimeout = left;
                    got = stream.Read(read, length, read.Length - length);
                    length += got;
                    if (start < 0 && (start = Encoding.ASCII.GetString(read, 0, length).IndexOf("\r\n\r\n", StringComparison.Ordinal)) >= 0)
                    {
                        // (Not until the connection closes: a host that ends right after its answer breaks it off.)
                        var size = Regex.Match(Encoding.ASCII.GetString(read, 0, start), @"\r\nContent-Length: *([0-9]{1,6})(\r|\z)", RegexOptions.IgnoreCase);
                        if (size.Success) whole = start + 4 + int.Parse(size.Groups[1].Value);
                    }
                } while (got > 0 && length < whole);
                if (whole != int.MaxValue && length < whole) throw new IOException("no whole answer");
                if (Process.Ended(0) && Process.Code != 0) throw ended;
                if (start < 0 || !Regex.IsMatch(Encoding.ASCII.GetString(read, 0, start), @"\AHTTP/1\.[01] 200( |\r|\z)")) throw new IOException("unexpected answer");
                return Parse(Encoding.UTF8.GetString(read, start + 4, length - start - 4));
            }
        }
    }

    // An address that opens the page once, within a minute. Null: no answer.
    public Task<Uri> Entry()
    {
        return Task.Run(() =>
        {
            try { return new Uri(Address, "/host/enter?ticket=" + Uri.EscapeDataString((string)Ask("POST", "/host/ticket", new { }, 8000)["ticket"])); }
            catch (Exception fault) { if (!NoAnswer(fault)) throw; return null; }
        });
    }

    public Task<bool> StopRun()
    {
        return Task.Run(() =>
        {
            try { return (bool)Ask("POST", "/host/stop-run", new { }, 15000)["accepted"]; }
            catch (Exception fault) { if (!NoAnswer(fault)) throw; return false; }
        });
    }

    // The run that works, or null when none does.
    public string AtWork()
    {
        try
        {
            var said = Ask("GET", "/host/state?after=0", null, 10000);
            string run = said["run"] as string ?? "";
            return (bool)said["working"] ? run == "" ? "a run" : "the run \"" + run + "\"" : null;
        }
        catch (Exception fault)
        {
            if (!NoAnswer(fault)) throw;
            return Silent;
        }
    }

    public const string Silent = "not known, the background host did not answer";

    // How an update stands, for the page. It does no harm when it is not heard: it is said again.
    public void Tell(object update)
    {
        Task.Run(() =>
        {
            try { Ask("POST", "/host/update", update, 8000); }
            catch (Exception fault) { if (!NoAnswer(fault)) throw; }
        });
    }

    // Stops the run with its machine, then the host itself. Null when all is gone, else what is left.
    // idle: only when nothing works; then nothing is stopped, and what works is named at once.
    public string Quit(string reason, bool idle = false)
    {
        Note = "";
        try
        {
            Ask("GET", "/host/state?after=0", null, 10000);         // a hanging host is not waited for as long as a stop may take
            var said = Ask("POST", "/host/quit", idle ? (object)new { reason = reason, idle = true } : new { reason = reason }, 300000);
            var left = new List<string>();
            foreach (var name in (object[])said["still"]) left.Add((string)name);
            object note;
            if (said.TryGetValue("note", out note)) Note = note as string ?? "";
            if ((bool)said["gone"] && left.Count == 0) return null;
            return left.Count > 0 ? string.Join(", ", left) : "not known";
        }
        catch (Exception fault)
        {
            if (!NoAnswer(fault)) throw;
            return Silent;
        }
    }

    // Windows ends the session now: only the address for other devices is taken out of Tailscale. Windows
    // gives five seconds, and what fails here is put right at the next start.
    public void SignOut()
    {
        try { Ask("POST", "/host/sign-out", new { }, 4500); }
        catch (Exception fault) { if (!NoAnswer(fault)) throw; }
    }

    // (The process handles are left to the finalizer: the watching thread may still look at one.)
    public void Dispose() { stop.Set(); }
}
