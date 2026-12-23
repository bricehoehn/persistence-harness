// The window: the page in WebView2, or a plain message when there is no page to show. It never leaves
// the local page and hands the page nothing of its own. What closing it does, the tray decides.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Win32;

// Colours of the page (ui/static/style.css), for what is drawn before or instead of it.
internal static class Look
{
    public static bool WindowsDark
    {
        get
        {
            object light = Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1);
            return light is int && (int)light == 0;
        }
    }

    public static Color Back(bool dark) { return dark ? Color.FromArgb(0x21, 0x21, 0x21) : Color.White; }
    public static Color Text(bool dark) { return dark ? Color.FromArgb(0xEC, 0xEC, 0xEC) : Color.FromArgb(0x17, 0x17, 0x17); }
    public static Color Muted(bool dark) { return dark ? Color.FromArgb(0xAF, 0xAF, 0xAF) : Color.FromArgb(0x60, 0x60, 0x60); }
    public static Font Font(float pixels, FontStyle style) { return new Font("Segoe UI", pixels, style, GraphicsUnit.Pixel); }
    public static Icon Icon(string name, int size)
    {
        using (var from = typeof(Look).Assembly.GetManifestResourceStream(name + ".ico")) return new Icon(from, size, size);
    }
}

// A heading, a text and a few buttons, laid out for the scaling of the screen it is on.
internal sealed class Notice : Panel
{
    readonly Label heading = new Label { TextAlign = ContentAlignment.MiddleCenter, UseMnemonic = false };
    readonly Label text = new Label { TextAlign = ContentAlignment.TopCenter, UseMnemonic = false };
    readonly PictureBox picture = new PictureBox { SizeMode = PictureBoxSizeMode.Zoom };
    readonly List<Button> buttons = new List<Button>();
    float scale;
    bool dark;

    public Notice()
    {
        Controls.Add(picture);
        Controls.Add(heading);
        Controls.Add(text);
    }

    public void Focus(int number) { buttons[number].Focus(); }

    // choices: a name and what it does, in turn.
    public void Say(string title, string words, params KeyValuePair<string, Action>[] choices)
    {
        heading.Text = title;
        text.Text = words;
        foreach (var old in buttons) old.Dispose();
        buttons.Clear();
        foreach (var choice in choices)
        {
            var act = choice.Value;
            var button = new Button { Text = choice.Key, FlatStyle = FlatStyle.System, UseMnemonic = false };
            button.Click += (s, e) => act();
            buttons.Add(button);
            Controls.Add(button);
        }
        Arrange(scale, dark);
    }

    public void Arrange(float newScale, bool newDark)
    {
        if (newScale <= 0) return;
        if (picture.Image == null || scale != newScale)
        {
            scale = newScale;
            heading.Font = Look.Font(20 * scale, FontStyle.Bold);
            text.Font = Look.Font(15 * scale, FontStyle.Regular);
            using (var icon = Look.Icon("app", (int)(64 * scale))) picture.Image = icon.ToBitmap();
        }
        dark = newDark;
        BackColor = Look.Back(dark);
        heading.ForeColor = Look.Text(dark);
        text.ForeColor = Look.Muted(dark);
        Func<float, int> px = value => (int)Math.Round(value * scale);
        int width = Math.Max(px(200), Math.Min(px(520), Width - px(48)));
        int left = (Width - width) / 2;
        int high = heading.GetPreferredSize(new Size(width, 0)).Height, tall = text.GetPreferredSize(new Size(width, 0)).Height;
        int top = Math.Max(px(16), (Height - (px(64 + 16 + 8 + 24 + 34) + high + tall)) / 2);
        picture.SetBounds(left, top, width, px(64));
        heading.SetBounds(left, picture.Bottom + px(16), width, high);
        text.SetBounds(left, heading.Bottom + px(8), width, tall);
        int all = -px(8);
        foreach (var button in buttons)
        {
            button.Font = Look.Font(14 * scale, FontStyle.Regular);
            button.Size = new Size(TextRenderer.MeasureText(button.Text, button.Font).Width + px(28), px(34));
            Native.DarkControl(button.Handle, dark);
            all += button.Width + px(8);
        }
        int x = (Width - all) / 2;
        foreach (var button in buttons) { button.Location = new Point(x, text.Bottom + px(24)); x = button.Right + px(8); }
        Needed = px(64 + 16 + 8 + 24 + 34 + 48) + high + tall;
    }

    public int Needed { get; private set; }                      // the height that shows all of it
}

// A question in the look of the window. Show gives the number of the button, -1 when it is closed.
internal sealed class Question : Form
{
    readonly Notice notice = new Notice { Dock = DockStyle.Fill };
    int answer = -1;

    Question(string title, string words, bool dark, string[] choices, int stands)
    {
        Text = Product.Name;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = MinimizeBox = ShowInTaskbar = false;
        AutoScaleMode = AutoScaleMode.None;
        StartPosition = FormStartPosition.Manual;
        KeyPreview = true;
        Controls.Add(notice);
        var made = new KeyValuePair<string, Action>[choices.Length];
        for (int i = 0; i < choices.Length; i++)
        {
            int number = i;
            made[i] = new KeyValuePair<string, Action>(choices[i], () => { answer = number; Close(); });
        }
        notice.Say(title, words, made);
        KeyDown += (s, e) => { if (e.KeyCode == Keys.Escape) Close(); };
        var area = Screen.FromPoint(Cursor.Position).WorkingArea;
        Location = area.Location;
        Native.DarkTitle(Handle, dark);
        float scale = Native.GetDpiForWindow(Handle) / 96f;
        ClientSize = new Size((int)(560 * scale), (int)(330 * scale));
        notice.Arrange(scale, dark);
        ClientSize = new Size(ClientSize.Width, Math.Min(Math.Max(ClientSize.Height, notice.Needed), area.Height * 9 / 10));
        Location = new Point(area.X + (area.Width - Width) / 2, area.Y + (area.Height - Height) / 2);
        notice.Arrange(scale, dark);
        AcceptButton = null;
        // (The keyboard is on the answer that changes nothing: a key meant for something else agrees to nothing.)
        if (stands < 0) stands = Math.Max(0, Array.FindIndex(choices, choice => choice == "Cancel" || choice == "Later" || choice == "Decide later"));
        Shown += (s, e) => { Native.SetForegroundWindow(Handle); notice.Focus(stands); };
    }

    public static int Ask(IWin32Window owner, bool dark, string title, string words, params string[] choices) { return Ask(owner, dark, -1, title, words, choices); }

    // `stands`: the answer that has the keyboard, for a question that only a deliberate click opens.
    public static int Ask(IWin32Window owner, bool dark, int stands, string title, string words, params string[] choices)
    {
        using (var question = new Question(title, words, dark, choices, stands))
        {
            question.ShowDialog(owner);
            return question.answer;
        }
    }
}

// What the window keeps between two starts: <data>\host\window.json.
internal sealed class Kept
{
    static readonly string Name = Path.Combine(Program.Data, "host", "window.json");
    public int X, Y, Width, Height;
    public bool Maximized, Told, Dark = Look.WindowsDark;
    public double Zoom = 1;

    public static Kept Read()
    {
        try { return new JavaScriptSerializer().Deserialize<Kept>(File.ReadAllText(Name)) ?? new Kept(); }
        catch (Exception fault)
        {
            if (fault is IOException || fault is UnauthorizedAccessException || fault is ArgumentException || fault is InvalidOperationException) return new Kept();
            throw;
        }
    }

    public void Write()
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Name));
            File.WriteAllText(Name + ".new", new JavaScriptSerializer().Serialize(this));
            if (File.Exists(Name)) File.Replace(Name + ".new", Name, null); else File.Move(Name + ".new", Name);
        }
        catch (IOException) { }                     // the place of a window is not worth a message
        catch (UnauthorizedAccessException) { }
    }
}

internal sealed class Window : Form
{
    // Tells the window which look the page has, now and when it changes.
    const string LookScript = "(() => { const say = () => { const m = document.querySelector('meta[name=\"color-scheme\"]');"
        + " if (m) chrome.webview.postMessage('look:' + m.content); };"
        + " document.addEventListener('appearance', say); document.addEventListener('DOMContentLoaded', say); })()";

    readonly BackHost host;
    readonly Kept kept;
    readonly Notice notice = new Notice();
    readonly Timer later = new Timer();
    readonly Action<string> act;
    WebView2 view;
    Action then;
    bool placed, entering, wanted, missing, page, picking;

    public bool Dark { get { return kept.Dark; } }
    public event Action CloseAsked;                                // the X was pressed: nothing has happened yet
    public event Action FirstHidden, Opened;
    public Func<Message, IntPtr?> Session;                      // sign-out and shutdown, answered by the tray

    public Window(BackHost host, Action<string> act)
    {
        this.host = host;
        this.act = act;
        kept = Kept.Read();
        Text = Product.Name;
        AutoScaleMode = AutoScaleMode.None;
        StartPosition = FormStartPosition.Manual;
        KeyPreview = false;
        Icon = Look.Icon("app", 256);
        Controls.Add(notice);
        Place();
        if (Handle == IntPtr.Zero) throw new InvalidOperationException();       // made now, so that it hears of a sign-out even when never shown
        Native.Relaunch(Handle, Product.Id, Product.Name, Path.Combine(Program.Root, Product.Name + ".exe"));
        Colour(kept.Dark);
        later.Tick += (s, e) => { later.Stop(); then(); };
        Starting();
    }

    float Scaling { get { return Native.GetDpiForWindow(Handle) / 96f; } }

    // ---- place and size ---------------------------------------------------------------------

    void Place()
    {
        var saved = new Rectangle(kept.X, kept.Y, kept.Width, kept.Height);
        var bar = new Rectangle(saved.X, saved.Y, saved.Width, 30);                       // what one takes a window by
        bool seen = false;
        foreach (var screen in Screen.AllScreens)
        {
            var part = Rectangle.Intersect(screen.WorkingArea, bar);
            if (saved.Width >= 300 && saved.Height >= 200 && part.Width >= 100 && part.Height >= 20) seen = true;
        }
        if (seen)
        {
            Bounds = saved;                                     // made on that screen, with that screen's scaling
            if (Handle != IntPtr.Zero) Bounds = saved;
            if (kept.Maximized) WindowState = FormWindowState.Maximized;
        }
        else
        {
            var area = Screen.FromPoint(Cursor.Position).WorkingArea;
            Location = area.Location;
            float scale = Scaling;
            var size = new Size(Math.Min((int)(1280 * scale), area.Width * 9 / 10), Math.Min((int)(860 * scale), area.Height * 9 / 10));
            Bounds = new Rectangle(area.X + (area.Width - size.Width) / 2, area.Y + (area.Height - size.Height) / 2, size.Width, size.Height);
        }
        MinimumSize = new Size((int)(420 * Scaling), (int)(360 * Scaling));
        placed = true;
    }

    public void Keep()
    {
        var normal = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
        if (normal.Width > 0) { kept.X = normal.X; kept.Y = normal.Y; kept.Width = normal.Width; kept.Height = normal.Height; }
        if (WindowState != FormWindowState.Minimized) kept.Maximized = WindowState == FormWindowState.Maximized;
        kept.Write();
    }

    protected override void OnResizeEnd(EventArgs e) { base.OnResizeEnd(e); if (placed) Keep(); }

    protected override void OnLayout(LayoutEventArgs e)
    {
        base.OnLayout(e);
        if (!IsHandleCreated || WindowState == FormWindowState.Minimized) return;
        notice.Bounds = ClientRectangle;
        notice.Arrange(Scaling, kept.Dark);
        if (view != null) view.Bounds = ClientRectangle;
    }

    void Colour(bool dark)
    {
        BackColor = Look.Back(dark);
        Native.DarkTitle(Handle, dark);
        notice.Arrange(Scaling, dark);
        if (view != null) view.DefaultBackgroundColor = BackColor;
    }

    protected override void WndProc(ref Message m)
    {
        if ((m.Msg == Native.WM_QUERYENDSESSION || m.Msg == Native.WM_ENDSESSION) && Session != null)
        {
            var answer = Session(m);
            if (answer != null) { m.Result = answer.Value; return; }
        }
        if (m.Msg == Native.WM_DPICHANGED && placed)
        {
            var to = (Native.Rect)System.Runtime.InteropServices.Marshal.PtrToStructure(m.LParam, typeof(Native.Rect));
            float scale = (m.WParam.ToInt64() & 0xFFFF) / 96f;
            MinimumSize = new Size((int)(420 * scale), (int)(360 * scale));
            Bounds = Rectangle.FromLTRB(to.Left, to.Top, to.Right, to.Bottom);
            PerformLayout();
            return;
        }
        base.WndProc(ref m);
    }

    // ---- showing and hiding -----------------------------------------------------------------

    public void Open()
    {
        if (!Visible) Show();
        if (WindowState == FormWindowState.Minimized) WindowState = kept.Maximized ? FormWindowState.Maximized : FormWindowState.Normal;
        Native.SetForegroundWindow(Handle);
        Activate();
        if (view != null && view.CoreWebView2 != null)
        {
            if (view.CoreWebView2.IsSuspended) view.CoreWebView2.Resume();
            view.CoreWebView2.MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Normal;
            view.Visible = page;
        }
        if (!page) OpenPage();
        if (Opened != null) Opened();
    }

    protected override void OnActivated(EventArgs e) { base.OnActivated(e); if (view != null && view.Visible) view.Focus(); }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        base.OnFormClosing(e);
        if (e.CloseReason == CloseReason.WindowsShutDown || e.CloseReason == CloseReason.ApplicationExitCall) return;
        e.Cancel = true;
        if (CloseAsked != null) BeginInvoke(CloseAsked);              // (it may ask, which must not happen inside this)
    }

    // The program goes on without its window.
    public void PutAway()
    {
        Keep();
        if (view != null) view.Visible = false;                 // (first: the control does not notice that its window goes)
        Hide();
        Rest();
        if (!kept.Told)
        {
            kept.Told = true;
            kept.Write();
            if (FirstHidden != null) FirstHidden();
        }
    }

    // Hidden, the page sleeps and gives back what memory it can. What was typed stays.
    async void Rest()
    {
        if (view == null || view.CoreWebView2 == null) return;
        await Task.Delay(1000);                                 // Windows refuses it to a page that was seen just now
        if (Visible || IsDisposed) return;
        try
        {
            await view.CoreWebView2.TrySuspendAsync();
            if (!Visible) view.CoreWebView2.MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Low;
        }
        catch (Exception fault) { if (!Gone(fault)) throw; }
    }

    // ---- the page ---------------------------------------------------------------------------

    // The background host answers (again): the page is opened with a fresh one-time ticket.
    public void Ready()
    {
        later.Stop();
        wanted = true;
        page = false;
        if (Visible) OpenPage();
    }

    async void OpenPage()
    {
        if (!wanted || entering) return;
        entering = true;
        try
        {
            if (view == null) await MakeView();
            if (view == null) return;
            var entry = await host.Entry();
            if (IsDisposed) return;
            if (entry == null) NoAnswer(); else view.CoreWebView2.Navigate(entry.AbsoluteUri);
        }
        catch (Exception fault)
        {
            if (!Gone(fault)) throw;
            Broken();
        }
        finally { entering = false; }
    }

    async Task MakeView()
    {
        var made = new WebView2 { Visible = false, DefaultBackgroundColor = BackColor, Bounds = ClientRectangle, TabStop = true };
        try
        {
            // Crash reports stay in the profile folder on this PC. Tracking protection is for foreign pages; none is ever shown.
            var options = new CoreWebView2EnvironmentOptions { IsCustomCrashReportingEnabled = true, EnableTrackingPrevention = false, AreBrowserExtensionsEnabled = false };
            var environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Program.Data, "webview"), options);
            Controls.Add(made);
            await made.EnsureCoreWebView2Async(environment);
        }
        catch (WebView2RuntimeNotFoundException)
        {
            made.Dispose();
            missing = true;
            NoBrowserPart();
            return;
        }
        catch { made.Dispose(); throw; }
        var core = made.CoreWebView2;
        var set = core.Settings;
        set.AreDevToolsEnabled = set.AreHostObjectsAllowed = set.IsBuiltInErrorPageEnabled = set.IsStatusBarEnabled = false;
        set.IsGeneralAutofillEnabled = set.IsPasswordAutosaveEnabled = set.IsReputationCheckingRequired = set.IsSwipeNavigationEnabled = false;
        await core.AddScriptToExecuteOnDocumentCreatedAsync(LookScript);
        core.NavigationStarting += (s, e) => { if (!Local(e.Uri)) { e.Cancel = true; if (e.IsUserInitiated) OpenOutside(e.Uri); } };
        core.FrameNavigationStarting += (s, e) => { if (!Local(e.Uri) && e.Uri != "about:blank" && e.Uri != "about:srcdoc") e.Cancel = true; };
        // Cancelling a frame's address can come after its request has left, so whatever goes to the web is answered here.
        foreach (var web in new[] { "https://*", "http://*" })
            core.AddWebResourceRequestedFilter(web, CoreWebView2WebResourceContext.All, CoreWebView2WebResourceRequestSourceKinds.All);
        core.WebResourceRequested += (s, e) => { if (!Local(e.Request.Uri)) e.Response = core.Environment.CreateWebResourceResponse(null, 403, "Not from here", ""); };
        core.NewWindowRequested += (s, e) =>
        {
            e.Handled = true;
            if (!e.IsUserInitiated) return;
            if (Local(e.Uri)) core.Navigate(e.Uri); else OpenOutside(e.Uri);
        };
        core.LaunchingExternalUriScheme += (s, e) => { e.Cancel = true; };
        core.PermissionRequested += (s, e) =>
        {
            // The microphone for dictation: after a press on our own page, asked anew each time. The page of a run
            // alone may ask at all (ui/server.py, Permissions-Policy).
            bool spoken = e.PermissionKind == CoreWebView2PermissionKind.Microphone && e.IsUserInitiated;
            bool asked = Local(e.Uri) && (spoken || e.PermissionKind == CoreWebView2PermissionKind.Notifications);
            if (spoken) e.SavesInProfile = false;
            e.State = asked ? CoreWebView2PermissionState.Allow : CoreWebView2PermissionState.Deny;
        };
        core.WebMessageReceived += Heard;
        core.ContextMenuRequested += (s, e) => { Trim(e.MenuItems); };
        core.NavigationCompleted += (s, e) => { Arrived(e.IsSuccess || e.HttpStatusCode == 503, e.WebErrorStatus); };       // (503: the program's own "One moment")
        core.ProcessFailed += (s, e) =>
        {
            if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited) Broken();
            else if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited) { page = false; if (Visible) OpenPage(); }
        };
        made.ZoomFactor = kept.Zoom >= 0.25 && kept.Zoom <= 5 ? kept.Zoom : 1;
        made.ZoomFactorChanged += (s, e) => { kept.Zoom = made.ZoomFactor; };
        view = made;
    }

    void Arrived(bool good, CoreWebView2WebErrorStatus why)
    {
        if (good)
        {
            page = true;
            view.Bounds = ClientRectangle;
            view.Visible = true;
            view.BringToFront();
            notice.Visible = false;
            if (ContainsFocus || ActiveForm == this) view.Focus();
        }
        else if (why != CoreWebView2WebErrorStatus.OperationCanceled) NoAnswer();        // (cancelled: a foreign link, or a newer one)
    }

    bool Local(string address)
    {
        Uri uri;
        return host.Address != null && Uri.TryCreate(address, UriKind.Absolute, out uri) && uri.UserInfo == ""
            && uri.Scheme == host.Address.Scheme && uri.Host == host.Address.Host && uri.Port == host.Address.Port;
    }

    static void OpenOutside(string address)
    {
        Uri uri;
        if (!Uri.TryCreate(address, UriKind.Absolute, out uri) || (uri.Scheme != "http" && uri.Scheme != "https")) return;
        try { Program.Open(uri.AbsoluteUri); }
        catch (System.ComponentModel.Win32Exception) { }                                 // no browser set
    }

    void Heard(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (!Local(e.Source)) return;
        string said;
        try { said = e.TryGetWebMessageAsString(); }
        catch (ArgumentException) { return; }                                            // not a text
        if (said == "look:dark" || said == "look:light")
        {
            bool dark = said == "look:dark";
            if (dark == kept.Dark) return;
            kept.Dark = dark;
            Colour(dark);
        }
        // The dialog runs its own message loop, so it must not open inside WebView2's event.
        else if ((said == "pick-folder" || said == "pick-file") && !picking) BeginInvoke(new Action(() =>
        {
            if (picking) return;                                                         // one dialog at a time
            picking = true;
            string path;
            string kind = said.Substring(5);
            try { path = Native.Pick(Handle, kind == "folder"); }
            finally { picking = false; }
            var answer = new { kind = kind, path = path };
            if (page && Local(view.CoreWebView2.Source)) view.CoreWebView2.PostWebMessageAsJson(new JavaScriptSerializer().Serialize(answer));
        }));
    }

    // Only what belongs to text: no "Back", "Save as", "Print" of a browser.
    static void Trim(IList<CoreWebView2ContextMenuItem> items)
    {
        var browser = new HashSet<string> { "back", "forward", "reload", "saveAs", "print", "share", "webCapture", "webSelect", "inspectElement", "createQrCode",
                                            "openLinkInNewWindow", "saveLinkAs", "saveImageAs", "copyImageLocation", "magnifyImage", "other" };
        for (int i = items.Count - 1; i >= 0; i--) if (browser.Contains(items[i].Name)) items.RemoveAt(i);
        for (int i = items.Count - 1; i >= 0; i--)
            if (items[i].Kind == CoreWebView2ContextMenuItemKind.Separator
                && (i == items.Count - 1 || i == 0 || items[i - 1].Kind == CoreWebView2ContextMenuItemKind.Separator)) items.RemoveAt(i);
    }

    static bool Gone(Exception fault)
    {
        return fault is InvalidOperationException || fault is System.Runtime.InteropServices.COMException || fault is IOException || fault is UnauthorizedAccessException;
    }

    // ---- what stands there when there is no page ----------------------------------------------

    static KeyValuePair<string, Action> Choice(string name, Action act) { return new KeyValuePair<string, Action>(name, act); }

    void Message(string title, string words, params KeyValuePair<string, Action>[] choices)
    {
        later.Stop();
        if (view != null) view.Visible = false;
        page = false;
        notice.Say(title, words, choices);
        notice.Visible = true;
        notice.BringToFront();
    }

    public void Starting()
    {
        wanted = false;
        if (page) { After(3000, () => { page = false; Starting(); }); return; }          // a short gap: the page stays where it is
        Message("Starting…", "");
        After(15000, () => Message("Starting…", "This takes longer than usual. A run that is already working is not affected.",
                                   Choice("Show the log", () => act("log"))));
    }

    void After(int milliseconds, Action what)
    {
        later.Stop();
        then = what;
        later.Interval = milliseconds;
        later.Start();
    }

    public void NoAnswer()
    {
        if (missing) return;
        Message("The program does not answer", "Its background part is there but does not answer. A working run is separate from it and goes on.\n\n"
                + "\"Try again\" starts the background part anew. The emergency stop works without it.",
                Choice("Try again", () => act("restart")), Choice("Show the log", () => act("log")), Choice("Emergency stop", () => act("emergency")));
        After(5000, () => { if (wanted && Visible) OpenPage(); });                      // it may only have been busy
    }

    public void Down()
    {
        Message("The program could not start", "Its background part ended several times in a row. A working run is separate from it and goes on.\n\n"
                + "The log says why. The emergency stop works without it.",
                Choice("Try again", () => act("restart")), Choice("Show the log", () => act("log")), Choice("Emergency stop", () => act("emergency")));
    }

    public void Leaving(string words) { wanted = false; Message("Closing…", words); }

    void Broken()
    {
        if (view != null) { view.Dispose(); view = null; }
        Message("The page could not be shown", "Windows' browser part (WebView2) stopped or could not start. The program itself goes on.",
                Choice("Try again", () => { Message("Starting…", ""); OpenPage(); }), Choice("Open in the browser", () => act("browser")));
    }

    void NoBrowserPart()
    {
        Message("This window needs WebView2", "This part of Windows is missing on this PC. Everything works in your browser instead. "
                + "To use the window, install \"Microsoft Edge WebView2 Runtime\" from Microsoft and start the program again.",
                Choice("Open in the browser", () => act("browser")));
        act("browser");
    }
}
