// The icon beside the clock with its menu, and what holds window and background host together.
using System;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

internal sealed class Tray : IDisposable
{
    readonly BackHost host = new BackHost();
    readonly Window window;
    readonly NotifyIcon icon = new NotifyIcon();
    readonly MenuItem line = new MenuItem { Enabled = false }, stopRun = new MenuItem("&Stop the run");
#if CHECK
    const int ProvingTime = 12000;
#else
    const int ProvingTime = 120000;
#endif
    readonly Update update;
    readonly System.Windows.Forms.Timer proving = new System.Windows.Forms.Timer { Interval = ProvingTime };
    Phase phase = Phase.Starting;
    RunState run = new RunState();
    bool fresh, leaving, asking, over;
    string shown = "";

    public bool Back { get; private set; }                     // the version before is to be opened
    public bool Hidden { get { return !window.Visible; } }

    public Tray(bool hidden, bool wentBack, bool fresh)
    {
        this.fresh = fresh;
        window = new Window(host, Act) { Session = Session };
        window.FirstClose += () => Tell(Product.Name + " stays open here", "A working run goes on. Click this icon to open the window again, right-click it to quit.");
        var open = new MenuItem("&Open", (s, e) => window.Open()) { DefaultItem = true };
        stopRun.Click += (s, e) => StopRun();
        icon.ContextMenu = new ContextMenu(new[] {
            line, new MenuItem("-"), open, new MenuItem("Open in the &browser", (s, e) => Act("browser")), new MenuItem("-"),
            stopRun, new MenuItem("&Emergency stop (all runs on this PC)", (s, e) => Act("emergency")), new MenuItem("-"), new MenuItem("&Quit", (s, e) => Quit()) });
        update = new Update(wentBack, Hinder, (title, words, choices) => Ask(title, words, choices), Tell);
        if (update.Items.Length > 0)
        {
            int at = icon.ContextMenu.MenuItems.Count - 1;                // before Quit, with a line of their own
            icon.ContextMenu.MenuItems.Add(at, new MenuItem("-"));
            foreach (var item in update.Items) icon.ContextMenu.MenuItems.Add(at++, item);
        }
        icon.MouseClick += (s, e) => { if (e.Button == MouseButtons.Left) window.Open(); };
        icon.BalloonTipClicked += (s, e) => window.Open();
        Microsoft.Win32.SystemEvents.DisplaySettingsChanged += Redraw;
        Show();
        icon.Visible = true;
        host.Changed += (to, state) => Later(() => Changed(to, state));
        proving.Tick += (s, e) => { proving.Stop(); if (host.Answered) NotWell(); else host.GiveUp(); };
        if (fresh) proving.Start();
        host.Watch();
        if (!hidden) window.Open();
        if (wentBack) Tell("The update was taken back", "The new version did not start properly, so the version before it is open again. Nothing was lost.");
    }

    void Later(Action what)
    {
        try { window.BeginInvoke(what); }
        catch (InvalidOperationException) { }                   // the window is gone: the program is ending
    }

    public void ShowFromOutside() { Later(window.Open); }
    public void EndFromOutside()
    {
        Later(() =>
        {
            if (!host.Answered) host.EndIfStartedHere();        // one that never got ready would stay behind
            End();
        });
    }

    void End()
    {
        window.Keep();
        Application.ExitThread();
    }

    // ---- what the background host says ----------------------------------------------------------

    void Changed(Phase to, RunState state)
    {
        if (to == Phase.Over) { over = true; if (!leaving) End(); return; }
        bool alarm = state != null && state.Attention && !run.Attention;
        bool turned = to != phase;
        phase = to;
        if (state != null) run = state;
        Show();
        if (leaving) return;
        if (to == Phase.Ready)
        {
            if (turned) window.Ready();
            if (fresh && state.Healthy && host.HostVersion == Product.Version) Well();
            if (alarm) Tell(Product.Name, state.Line == "" ? "The run needs attention." : state.Line);
        }
        else if (!turned) return;
        else if (to == Phase.Starting) window.Starting();
        else if (to == Phase.Silent) window.NoAnswer();
        else if (to == Phase.Down)
        {
            window.Down();
            if (fresh) NotWell();
            else if (!window.Visible) Tell(Product.Name + " needs attention", "Its background part could not be started. A working run goes on. Click here for more.");
        }
    }

    // ---- after an update ------------------------------------------------------------------------

    // This version works, or the user keeps it: the way back is closed, and the launcher may end.
    void Well()
    {
        fresh = false;
        proving.Stop();
        try
        {
            var versions = new Versions(Program.Root);
            if (versions.Previous != "") versions.Settle(versions.Current);
        }
        catch (IOException) { }                                 // asked again at the next start
        catch (UnauthorizedAccessException) { }
        EventWaitHandle well;
        if (!EventWaitHandle.TryOpenExisting(@"Local\" + Product.Id + ".well", out well)) return;
        using (well) well.Set();
    }

    // The new version is not well. The one before comes back by itself only when it is known that no run
    // works, and proven that nothing of this version is left: its stop files do not know this version's
    // programs. In every other case the user is told and chooses.
    async void NotWell()
    {
        proving.Stop();
        if (!fresh || leaving || asking) return;
        asking = true;
        try
        {
            string left = phase == Phase.Down && !host.Answered || phase == Phase.Ready && !run.Working ? await TryBack() : "";
            while (fresh && !Back && left != null)
            {
                string known = left != "" ? Known(left) + " If it cannot be stopped here, use the emergency stop."
                             : run.Working ? (run.Run == "" ? "A run" : "\"" + run.Run + "\"") + " is working and goes on."
                             : "It is not known whether a run works.";
                int answer = Ask("The new version has a problem", known + "\n\nThe version before can come back, but only when nothing of the new one works any more. "
                                 + "Stopping a run properly can take a few minutes.", "Stop the run and go back", "Keep the new version", "Decide later");
                if (answer == 1) Well();
                if (answer != 0) break;
                left = await TryBack();
            }
        }
        finally { asking = false; }
        if (Back) End();
    }

    static string Known(string left)
    {
        return left.StartsWith("not known") ? "It is not known whether something still works" + left.Substring(9) + "." : "Still there: " + left + ".";
    }

    // Null when the way back is free.
    async Task<string> TryBack()
    {
        string left = await Gone("update");
        Back = left == null;
        return left;
    }

    // Stops what works, then proves by the list of programs that nothing is left. Null when that is so.
    async Task<string> Gone(string reason)
    {
        bool alone = phase == Phase.Down;
        string left = null;
        if (alone) await Task.Run(() => host.EndIfStartedHere());
        else left = await Leave(reason);
        if (left == null) left = await Task.Run(() => Programs.Left(Program.Root, Program.Data, Program.Version, alone, true));
        if (left == null || alone || !leaving) return left;
        // The background host ended when asked, yet something is left: it is needed again.
        while (!over) await Task.Delay(50);
        leaving = over = false;
        window.Starting();
        host.Watch();
        return left;
    }

    void Show()
    {
        string words = phase == Phase.Starting ? "starting" : phase == Phase.Silent ? "does not answer" : phase == Phase.Down ? "not working"
                     : run.Line != "" ? run.Line : run.Working ? "running" : "stopped";
        string text = Product.Name + ": " + words;
        icon.Text = text.Length > 63 ? text.Substring(0, 62) + "…" : text;
        line.Text = (run.Run == "" ? words : run.Run + ": " + words).Replace("&", "&&");
        stopRun.Enabled = phase == Phase.Ready && run.Working && !leaving;
        string kind = phase == Phase.Down || phase == Phase.Silent || run.Attention ? "attention" : phase == Phase.Ready && run.Working ? "working" : "idle";
        if (kind == shown) return;
        shown = kind;
        var old = icon.Icon;
        icon.Icon = Look.Icon(kind, SystemInformation.SmallIconSize.Width);
        if (old != null) old.Dispose();
    }

    void Redraw(object sender, EventArgs e) { Later(() => { shown = ""; Show(); }); }

    void Tell(string title, string text) { icon.ShowBalloonTip(10000, title, text, ToolTipIcon.None); }

    // ---- what the user asks for --------------------------------------------------------------------

    async void Act(string what)
    {
        if (what == "restart") { window.Starting(); await Task.Run(() => host.Restart()); }
        else if (what == "log") Start(BackHost.Log);
        else if (what == "emergency") Emergency();
        else if (what == "browser")
        {
            var entry = phase == Phase.Ready ? await host.Entry() : null;
            if (entry != null) Start(entry.AbsoluteUri);
            else { window.Open(); if (phase == Phase.Ready) window.NoAnswer(); }
        }
    }

    // Never asks the background host: this must work when nothing else does.
    void Emergency()
    {
        string file = Path.Combine(Program.Root, "Emergency stop.cmd");
        if (!File.Exists(file)) file = Path.Combine(Program.Version, "Emergency stop.cmd");
        Start(file);
    }

    void Start(string what)
    {
        try { Program.Open(what); }
        catch (System.ComponentModel.Win32Exception fault) { Ask("That did not work", what + "\n\n" + fault.Message, "OK"); }
    }

    int Ask(string title, string words, params string[] choices) { return Question.Ask(window.Visible ? window : null, window.Dark, title, words, choices); }

    async void StopRun()
    {
        if (!await host.StopRun()) Ask("Not every run could be asked to stop", "Look in the window what still works, or use the emergency stop.", "OK");
    }

    async void Quit()
    {
        if (leaving) { window.Open(); return; }
        if (phase != Phase.Ready)
        {
            int answer = Ask("Close the program?", "Its background part does not answer now, so it is not known whether a run works. "
                             + "Closing ends only the window and this icon. A working run would go on.", "Close window and icon", "Cancel");
            if (answer != 0) return;
            await Task.Run(() => host.EndIfStartedHere());
            End();
            return;
        }
        if (run.Working && Ask("A run is working", (run.Run == "" ? "The run" : "\"" + run.Run + "\"") + " and its machine are stopped properly first. This can take a few minutes. "
                               + "To let it go on, only close the window.", "Stop the run and quit", "Cancel") != 0) return;
        string left = await Gone("quit");
        if (left == null)
        {
            if (!string.IsNullOrEmpty(host.Note)) Ask("Closed, with one thing left", host.Note, "OK");
            End();
            return;
        }
        if (Ask("Not everything could be stopped", Known(left) + "\n\nThe program stays open. The emergency stop ends everything at once.", "OK", "Emergency stop") == 1) Emergency();
    }

    // Null when run, machine and background host are gone.
    async Task<string> Leave(string reason)
    {
        leaving = true;
        window.Leaving(run.Working ? "The run is being stopped. This can take a few minutes." : "");
        Show();
        string left = await Task.Run(() => host.Quit(reason));
        if (left == null) return null;
        leaving = false;
        Show();
        if (phase == Phase.Ready) window.Ready(); else window.NoAnswer();
        return left;
    }

    // Why no update may be put in now, or null. Asked from the background host at this moment: a run must
    // never be stopped by an update.
    async Task<string> Hinder()
    {
        if (fresh) return "This version is itself new and still has to show that it works.";
        if (leaving) return "The program is just closing.";
        if (phase != Phase.Ready) return "It is not known whether a run works.";
        string work = await Task.Run(() => host.AtWork());
        if (work == null) return leaving ? "The program is just closing." : null;
        return work == BackHost.Silent ? "It is not known whether a run works." : "Still at work: " + work + ".";
    }

    // ---- sign-out and shutdown -----------------------------------------------------------------------

    // Windows asks first (0x11) and tells afterwards (0x16). While a run works the answer is "not yet",
    // with a reason Windows shows; the user may go on without waiting.
    IntPtr? Session(Message m)
    {
        if (m.Msg == Native.WM_ENDSESSION)
        {
            if (m.WParam != IntPtr.Zero) { if (host.Answered) host.SignOut(); End(); }
            return IntPtr.Zero;
        }
        if (leaving) return IntPtr.Zero;
        // What the background host said last counts when it is silent just now; if it never said anything, a run may work.
        if (!run.Working && (host.Answered || phase == Phase.Down)) return (IntPtr)1;
        Native.ShutdownBlockReasonCreate(m.HWnd, "Trying to stop the run");
        StopForSession(m.HWnd);
        return IntPtr.Zero;
    }

    async void StopForSession(IntPtr handle)
    {
        // It may be silent only for a moment, or just starting again.
        string left = null;
        for (var until = DateTime.UtcNow.AddSeconds(60); ; await Task.Delay(1000))
        {
            left = await Leave("sign-out");
            if (left != BackHost.Silent || DateTime.UtcNow > until) break;
        }
        bool gone = left == null;
        Native.ShutdownBlockReasonDestroy(handle);
        if (gone) End();
    }

    public void Dispose()
    {
        Microsoft.Win32.SystemEvents.DisplaySettingsChanged -= Redraw;
        update.Dispose();
        icon.Visible = false;
        icon.Dispose();
        window.Dispose();
        host.Dispose();
    }
}
