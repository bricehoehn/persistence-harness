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
    readonly MenuItem line = new MenuItem { Enabled = false }, stopRun = new MenuItem("&Stop"), newer = new MenuItem { Visible = false };
    Action clicked;                                             // what a click on the note at the icon does, beside opening the window
#if CHECK
    const int ProvingTime = 12000;
#else
    const int ProvingTime = 120000;
#endif
    readonly Update update;
    readonly System.Windows.Forms.Timer proving = new System.Windows.Forms.Timer { Interval = ProvingTime };
    readonly System.Windows.Forms.Timer hourly = new System.Windows.Forms.Timer { Interval = 3600000 };
    Phase phase = Phase.Starting;
    RunState run = new RunState();
    bool fresh, leaving, asking, over;
    string shown = "";
    long told, wished;                                          // the last notice and the last wish of the page

    public bool Back { get; private set; }                     // the version before is to be opened
    public bool Hidden { get { return !window.Visible; } }

    public Tray(bool hidden, bool wentBack, bool fresh)
    {
        this.fresh = fresh;
        window = new Window(host, Act) { Session = Session };
        window.CloseAsked += Closing;
        window.FirstHidden += () => Tell(Product.Name + " stays open here", "Click this icon to open the window again, right-click it to quit.");
        var open = new MenuItem("&Open", (s, e) => window.Open()) { DefaultItem = true };
        stopRun.Click += (s, e) => StopRun();
        icon.ContextMenu = new ContextMenu(new[] {
            line, new MenuItem("-"), open, stopRun, newer, new MenuItem("&Quit", (s, e) => Quit()),
            new MenuItem("-"), new MenuItem("-"), new MenuItem("&Emergency stop…", (s, e) => Act("emergency")) });
        icon.MouseClick += (s, e) => { if (e.Button == MouseButtons.Left) window.Open(); };
        icon.BalloonTipClicked += (s, e) => { window.Open(); if (clicked != null) clicked(); };
        Microsoft.Win32.SystemEvents.DisplaySettingsChanged += Redraw;
        Show();
        icon.Visible = true;                                    // (a note needs it, and Update may have one at once)
        update = new Update(wentBack, Hinder, () => run.Working ? run.Run == "" ? "The run" : run.Run : "", StopFirst,
                            (title, words, choices) => Ask(title, words, choices), Tell, host.Tell);
        newer.Click += (s, e) => update.Asked();
        icon.ContextMenu.Popup += (s, e) => { newer.Visible = update.Waiting != ""; newer.Text = "&Update to " + update.Waiting + "…"; };
        window.Opened += () => { if (phase == Phase.Ready) update.Opened(run.LookForUpdates); };
        hourly.Tick += (s, e) => { if (phase == Phase.Ready && !leaving) update.Daily(run.LookForUpdates); };
        hourly.Start();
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
        bool turned = to != phase;
        phase = to;
        if (state != null) run = state;
        Show();
        if (leaving) return;
        if (to == Phase.Ready)
        {
            if (turned) window.Ready();
            if (fresh && state.Healthy && host.HostVersion == Product.Version) Well();
            if (state.Notice != told) { told = state.Notice; if (told != 0) Tell(state.NoticeTitle, state.NoticeText); }
            if (turned) { wished = state.WishNumber; update.Again(); if (window.Visible) update.Opened(state.LookForUpdates); }
            else if (state.WishNumber != wished) { wished = state.WishNumber; update.Wished(state.Wish, state.WishRun); }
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
    async Task<string> Gone(string reason, bool idle = false)
    {
        bool alone = phase == Phase.Down;
        string left = null;
        if (alone) await Task.Run(() => host.EndIfStartedHere());
        else left = await Leave(reason, idle);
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
                     : run.Loading != "" && !run.Working ? run.Loading : run.Line != "" ? run.Line : run.Working ? "running" : "stopped";
        string text = Product.Name + ": " + words;
        icon.Text = text.Length > 63 ? text.Substring(0, 62) + "…" : text;
        line.Text = (run.Run == "" ? words : run.Run + ": " + words).Replace("&", "&&");
        stopRun.Enabled = phase == Phase.Ready && run.Working && !leaving;
        string kind = phase == Phase.Down || phase == Phase.Silent || run.Attention ? "attention" : phase == Phase.Ready && (run.Working || run.Loading != "") ? "working" : "idle";
        if (kind == shown) return;
        shown = kind;
        var old = icon.Icon;
        icon.Icon = Look.Icon(kind, SystemInformation.SmallIconSize.Width);
        if (old != null) old.Dispose();
    }

    void Redraw(object sender, EventArgs e) { Later(() => { shown = ""; Show(); }); }

    void Tell(string title, string text, Action click = null)
    {
        clicked = click;
        icon.ShowBalloonTip(10000, title, text, ToolTipIcon.None);
    }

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
    void Emergency(bool sure = false)
    {
        // (Nobody comes to this question by accident, and it is in a hurry: Enter confirms.)
        if (!sure && Question.Ask(window.Visible ? window : null, window.Dark, 0, "Emergency stop?",
                                  "Every run on this PC is ended at once, without saving first. To end one properly, use Stop.", "Emergency stop", "Cancel") != 0) return;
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

    // The X. It closes the program when nothing works. Whether something does, the background host is asked at
    // this moment: a run that was started just now must not be ended by it.
    async void Closing()
    {
        if (leaving || asking) return;
        if (phase != Phase.Ready || update.Installing) { Quit(); return; }
        asking = true;
        bool quick = !run.Working && run.Loading == "";         // (nothing is to be waited for, as far as is known)
        if (quick) window.Hide();
        try
        {
            string left = await Gone("quit", true);
            if (left == null) { Closed(); return; }
            if (quick) window.Open();
            string what = run.Working ? (run.Run == "" ? "The run" : "\"" + run.Run + "\"") + " is working."
                        : run.Loading != "" ? "A download is not finished. If you quit, it goes on from here the next time." : Known(left);
            int answer = Ask("Keep it running?", what, "Keep it running", "Stop and quit");
            if (answer == 0) window.PutAway();
            else if (answer == 1) await StopAndQuit();
        }
        finally { asking = false; }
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
        if (update.Installing && Ask("An update is being installed", "If you quit, it is not installed. It is offered again the next time.", "Quit", "Cancel") != 0) return;
        if (run.Working && Ask("A run is working", (run.Run == "" ? "The run" : "\"" + run.Run + "\"") + " and its machine are stopped properly first. This can take a few minutes. "
                               + "To let it go on without this window, close the window and choose \"Keep it running\".", "Stop the run and quit", "Cancel") != 0) return;
        if (!run.Working && run.Loading != "" && Ask("A download is not finished", "If you quit, it goes on from here the next time.", "Quit", "Cancel") != 0) return;
        await StopAndQuit();
    }

    async Task StopAndQuit()
    {
        string left = await Gone("quit");
        if (left == null) Closed();
        else if (Ask("Not everything could be stopped", Known(left) + "\n\nThe program stays open. The emergency stop ends everything at once.", "OK", "Emergency stop") == 1) Emergency(true);
    }

    void Closed()
    {
        if (!string.IsNullOrEmpty(host.Note)) Ask("Closed, with one thing left", host.Note, "OK");
        End();
    }

    // Null when run, machine and background host are gone.
    async Task<string> Leave(string reason, bool idle = false)
    {
        leaving = true;
        if (!idle) window.Leaving(run.Working ? "The run is being stopped and saved. This can take a few minutes." : "");
        Show();
        string left = await Task.Run(() => host.Quit(reason, idle));
        if (left == null) return null;
        leaving = false;
        Show();
        if (idle) return left;                                  // (the page never went)
        if (phase == Phase.Ready) window.Ready(); else window.NoAnswer();
        return left;
    }

    // Why no update may be put in now, or null. Asked from the background host at this moment. A run that works
    // is none of the reasons: the user's yes was to stop it (Update.Hindered, StopFirst).
    async Task<string> Hinder()
    {
        if (fresh) return "This version is itself new and still has to show that it works.";
        if (leaving) return "The program is just closing.";
        if (phase != Phase.Ready) return "It is not known whether a run works.";
        string work = await Task.Run(() => host.AtWork());
        if (work == BackHost.Silent) return "It is not known whether a run works.";
        if (run.Loading != "") return "A download is still going on. The update can wait for its end.";
        return leaving ? "The program is just closing." : null;
    }

    // Stops and saves the run that works. Null when none works any more, else what is still there.
    async Task<string> StopFirst()
    {
        string left = await Task.Run(() => host.AtWork());
        if (left == null) return null;
        await host.StopRun();
        for (var until = DateTime.UtcNow.AddMinutes(5); left != null && !leaving && DateTime.UtcNow < until; )
        {
            await Task.Delay(1000);
            left = await Task.Run(() => host.AtWork());
        }
        return left;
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
        hourly.Dispose();
        update.Dispose();
        icon.Visible = false;
        icon.Dispose();
        window.Dispose();
        host.Dispose();
    }
}
