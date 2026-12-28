// Updates: looks for a newer version, asks, loads it, proves it and hands over to its installer.
// Where product.json names no address, nothing of this exists: no question and no connection.
//
// At the address lies a short text (JSON): update.json of the newest release of the product's own page. It
// names one installer with size and SHA-256, and only one of that same page is loaded. Beside it lies its
// signature (the same address with ".sig"), and nothing in the text is looked at before that is proven. How
// far this can be trusted stands in app/updates.py.
// The installer itself refuses while a run or its machine works or while that is not known.
// Sent is only what any download needs: no version, no name, no number of this PC.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;

// Why there is no update, in words for the user. The one is a fault of the network, the other of what came.
internal sealed class UpdateException : Exception
{
    public readonly bool Offline;
    public UpdateException(string words, bool offline = false) : base(words) { Offline = offline; }
}

// One version that may be put in, as its maker named it.
internal sealed class Offer
{
    public string Version, Address, File, Sha256, Notes;
    public long Size;

    public const int MostNotes = 2000;
    const long MostSize = 2L << 30;

    // Reads the text for the version that is in use now, or says why it is refused. `from`: how the address of
    // each installer begins.
    public static Offer Read(byte[] text, byte[] signature, IEnumerable<string> keys, string from, string id, string current, DateTime now)
    {
        if (!Signed(text, signature, keys)) throw new UpdateException("Its signature is not the maker's, so it is not used.");
        try
        {
            var said = (Dictionary<string, object>)new JavaScriptSerializer().DeserializeObject(new UTF8Encoding(false, true).GetString(text));
            Func<string, string> word = name => (string)said[name];
            var offer = new Offer { Version = word("version"), Address = word("address"), File = word("file"), Sha256 = word("sha256"),
                                    Notes = word("notes"), Size = Convert.ToInt64(said["size"]) };
            if (word("id") != id) throw new UpdateException("It belongs to another program.");
            const string form = @"\A\d{1,5}\.\d{1,5}\.\d{1,5}\z";
            if (!Regex.IsMatch(offer.Version, form) || !Regex.IsMatch(word("follows"), form) || !Usable(offer.Address) || !Within(offer.Address, from)
                || !Regex.IsMatch(offer.File, @"\A[\w][\w .-]{0,90}\.exe\z") || !Regex.IsMatch(offer.Sha256, @"\A[0-9a-f]{64}\z")
                || offer.Size <= 0 || offer.Size > MostSize || offer.Notes.Length > MostNotes) throw new FormatException();
            var ends = DateTime.ParseExact(word("ends"), "yyyy-MM-dd'T'HH:mm:ss'Z'", System.Globalization.CultureInfo.InvariantCulture,
                                           System.Globalization.DateTimeStyles.AssumeUniversal | System.Globalization.DateTimeStyles.AdjustToUniversal);
            // (First of all: an old text could be one that hides a newer version.)
            if (ends <= now) throw new UpdateException("What was found is out of date, so it says nothing about newer versions. The date of this PC may be wrong too.");
            if (new Version(offer.Version) <= new Version(current)) return null;
            if (new Version(word("follows")) > new Version(current))
                throw new UpdateException("Version " + offer.Version + " cannot be installed over this version. Please download version " + word("follows") + " or its installer by hand.");
            return offer;
        }
        catch (Exception fault)
        {
            if (fault is UpdateException) throw;
            if (fault is ArgumentException || fault is FormatException || fault is InvalidOperationException || fault is InvalidCastException
                || fault is KeyNotFoundException || fault is NullReferenceException || fault is OverflowException)
                throw new UpdateException("What was found could not be read.");
            throw;
        }
    }

    // An address below another one, with nothing in it that leads out again.
    static bool Within(string address, string from)
    {
        return address.StartsWith(from, StringComparison.Ordinal) && Regex.IsMatch(address.Substring(from.Length), @"\A[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)?\z")
            && !address.Substring(from.Length).Contains("..");
    }

    // RSA 3072 with SHA-256. A key is its modulus; the exponent is always 65537.
    static bool Signed(byte[] text, byte[] signature, IEnumerable<string> keys)
    {
        foreach (var key in keys)
            using (var rsa = new RSACng())
            {
                rsa.ImportParameters(new RSAParameters { Modulus = Convert.FromBase64String(key), Exponent = new byte[] { 1, 0, 1 } });
                if (rsa.VerifyData(text, signature, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1)) return true;
            }
        return false;
    }

    // Only https. The checks' build also takes this very PC, so that nothing goes out.
    public static bool Usable(string address)
    {
        Uri uri;
        if (!Uri.TryCreate(address, UriKind.Absolute, out uri) || uri.UserInfo != "") return false;
#if CHECK
        if (uri.Scheme == "http" && uri.Host == "127.0.0.1") return true;
#endif
        return uri.Scheme == "https";
    }
}

// Loads from the update address, within limits of size and time.
internal static class Loading
{
    const int MostText = 65536, MostSignature = 4096;

    public static Offer Look(string address, ICollection<string> keys, string from, string id, string current)
    {
        byte[] text = Text(address, MostText), signature;
        try { signature = Convert.FromBase64String(Encoding.ASCII.GetString(Text(address + ".sig", MostSignature)).Trim()); }
        catch (FormatException) { throw new UpdateException("Its signature could not be read, so it is not used."); }
        return Offer.Read(text, signature, keys, from, id, current, DateTime.UtcNow);
    }

    static byte[] Text(string address, int most)
    {
        using (var into = new MemoryStream())
        {
            Copy(address, into, most, TimeSpan.FromSeconds(60), null);
            return into.ToArray();
        }
    }

    // The installer, whole and proven, held open so that nobody can change it before it runs. What does
    // not fit is deleted.
    public static FileStream Load(Offer offer, string folder, Action<int> percent)
    {
        try
        {
            Directory.CreateDirectory(folder);
            string whole = Path.Combine(folder, offer.File), part = whole + ".part";
            var held = Proven(whole, offer);
            if (held != null) return held;                              // loaded before
            using (var into = new FileStream(part, FileMode.Create, FileAccess.Write, FileShare.None))
                Copy(offer.Address, into, offer.Size, TimeSpan.FromHours(6), got => percent((int)(got * 100 / offer.Size)));
            File.Delete(whole);
            File.Move(part, whole);
            held = Proven(whole, offer);
            if (held == null) throw new UpdateException("The downloaded file is not the one its maker named. It was deleted.");
            return held;
        }
        catch (IOException) { throw new UpdateException("It could not be saved. Is the drive full?"); }
        catch (UnauthorizedAccessException) { throw new UpdateException("It could not be saved in the program's data folder."); }
        finally { Clear(folder, "*.part"); }
    }

    static FileStream Proven(string file, Offer offer)
    {
        if (!File.Exists(file)) return null;
        // (Others may read it, which starting it needs, but not write, rename or delete it.)
        var held = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read);
        try
        {
            string hash = "";
            if (held.Length == offer.Size)
                using (var sha = SHA256.Create()) hash = BitConverter.ToString(sha.ComputeHash(held)).Replace("-", "").ToLowerInvariant();
            if (hash == offer.Sha256) return held;
        }
        catch { held.Dispose(); throw; }
        held.Dispose();
        File.Delete(file);
        return null;
    }

    public static void Clear(string folder, string what)
    {
        try { foreach (var file in Directory.GetFiles(folder, what)) File.Delete(file); }
        catch (IOException) { }                                         // still in use, or no such folder: the next time
        catch (UnauthorizedAccessException) { }
    }

    static void Copy(string address, Stream into, long most, TimeSpan time, Action<long> told)
    {
        const string offline = "The update address could not be reached.";
        var until = DateTime.UtcNow + time;
        try
        {
            for (int turn = 0; turn < 6; turn++)
            {
                if (!Offer.Usable(address)) throw new UpdateException("The update address leads to a place that is not secured.");
                var request = (HttpWebRequest)WebRequest.Create(address);
                request.AllowAutoRedirect = false;                      // looked at here, each time
                request.Timeout = request.ReadWriteTimeout = 30000;
                request.UserAgent = "updater";
                using (var answer = (HttpWebResponse)request.GetResponse())
                {
                    int code = (int)answer.StatusCode;
                    if (code >= 300 && code < 400 && answer.Headers["Location"] != null)
                    {
                        address = new Uri(new Uri(address), answer.Headers["Location"]).AbsoluteUri;
                        continue;
                    }
                    if (code != 200) throw new UpdateException(offline, true);
                    using (var from = answer.GetResponseStream())
                    {
                        var piece = new byte[81920];
                        long got = 0;
                        for (int length; (length = Next(from, piece)) > 0; )
                        {
                            got += length;
                            if (got > most) throw new UpdateException("What was found is larger than it may be. It was deleted.");
                            if (DateTime.UtcNow > until) throw new UpdateException(offline, true);
                            into.Write(piece, 0, length);
                            if (told != null) told(got);
                        }
                    }
                    return;
                }
            }
            throw new UpdateException("The update address does not work.");
        }
        catch (WebException) { throw new UpdateException(offline, true); }
        catch (UriFormatException) { throw new UpdateException("The update address leads to a place that is not secured."); }
    }

    static int Next(Stream from, byte[] piece)
    {
        try { return from.Read(piece, 0, piece.Length); }
        catch (IOException) { throw new UpdateException("The connection broke off.", true); }
    }
}

// What is kept between two starts: <data>\updates\state.json.
internal sealed class UpdateState
{
    static readonly string Name = Path.Combine(Program.Data, "updates", "state.json");
    public string Trying = "", Failed = "";                             // being put in; went back from

    public static UpdateState Read()
    {
        try { return new JavaScriptSerializer().Deserialize<UpdateState>(File.ReadAllText(Name)) ?? new UpdateState(); }
        catch (Exception fault)
        {
            if (fault is IOException || fault is UnauthorizedAccessException || fault is ArgumentException || fault is InvalidOperationException) return new UpdateState();
            throw;
        }
    }

    // False when it could not be written.
    public bool Write()
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Name));
            File.WriteAllText(Name + ".new", new JavaScriptSerializer().Serialize(this));
            if (File.Exists(Name)) File.Replace(Name + ".new", Name, null); else File.Move(Name + ".new", Name);
            return true;
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }
}

// Looks each time the window is opened, and once a day while the program is open, if that is not switched off. What
// it finds is told by a note at the icon, never by a question: that could come up while the user types. The question,
// "Update now" or "Later", comes when he clicks the note or the icon's menu. Nothing is ever installed without a yes,
// and a yes counts for the run it named and no other. The page (every open one, also on added devices) sees how it
// stands through `report` and can say the same (Wished). All of it runs on the window's thread; only loading does not.
//   hinder  null when an update may be installed now, else why not (asked again right before)
//   works   the name of the run that works now, or ""
//   stop    stops and saves it; null, or what is still there
//   ask     a question in the look of the window: title, words, buttons -> number of the button
//   tell    a note at the icon: title, words, what a click on it does (or null)
//   report  how it stands, for the page (app/updates.py)
internal sealed class Update : IDisposable
{
    static readonly string Address = Product.UpdateAddress;
    static readonly string[] Keys = Array.FindAll(new[] { Product.UpdateKey, Product.SecondUpdateKey }, key => key != "");
    static readonly string Folder = Path.Combine(Program.Data, "updates");
    public static bool Exists { get { return Address != ""; } }

#if CHECK
    const int Settled = 2000;
#else
    const int Settled = 120000;                                         // the installer has surely ended by then
#endif
    static readonly TimeSpan Pause = TimeSpan.FromHours(1);            // a window opened again and again looks once
    static readonly TimeSpan Day = TimeSpan.FromDays(1);

    readonly Func<Task<string>> hinder, stop;
    readonly Func<string> works;
    readonly Func<string, string, string[], int> ask;
    readonly Action<string, string, Action> tell;
    readonly Action<object> report;
    readonly Timer timer = new Timer { Interval = Settled };
    readonly UpdateState state;
    DateTime looked = DateTime.MinValue;
    object stands = new { state = "" };
    string after = "";                                                  // what became of the last try, until the page asks for something
    Offer offer;
    bool busy, asking, ended;
    Action waits;                                                       // the page's last wish, while it is still being looked

    public Update(bool wentBack, Func<Task<string>> hinder, Func<string> works, Func<Task<string>> stop,
                  Func<string, string, string[], int> ask, Action<string, string, Action> tell, Action<object> report)
    {
        if (!Exists) return;
        this.hinder = hinder;
        this.works = works;
        this.stop = stop;
        this.ask = ask;
        this.tell = tell;
        this.report = report;
        state = UpdateState.Read();
        AfterTry(wentBack);
        timer.Tick += (s, e) => { timer.Stop(); if (!busy) Clean(); };
        timer.Start();
    }

    // How the last try went. Program and installer were both closed then, so nobody could say it.
    void AfterTry(bool wentBack)
    {
        if (state.Trying == "" || state.Trying == Product.Version) return;
        if (wentBack) state.Failed = state.Trying;                      // (said by the window)
        else
        {
            after = "Version " + Product.Version + " is still in use and nothing was lost.";
            tell("The update was not installed", after, null);
            stands = new { state = "", said = after = "The update was not installed. " + after };
        }
        Forget();
    }

    // This version is the one that was put in, and the way back is closed.
    void Clean()
    {
        Loading.Clear(Folder, "*.exe");
        try { if (state.Trying != "" && new Versions(Program.Root).Previous == "") Forget(); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    void Forget()
    {
        state.Trying = "";
        state.Write();
    }

    // ---- what the page is told, and what it asks for --------------------------------------------

    // said: a sentence for whoever looked by hand. how: "" where the page shall offer nothing.
    void Report(string how, int percent = 0, string words = "", string said = "")
    {
        if (said == "") said = after;
        if (how == "offer") words = Before(offer) ? DidNotStart : after;
        stands = offer == null || how == "" ? new { state = "", said = said }
               : (object)new { state = how, version = offer.Version, notes = offer.Notes, bytes = offer.Size, percent = percent, words = words, said = said };
        report(stands);
    }

    const string DidNotStart = "This version did not start properly here before.";
    bool Before(Offer it) { return it != null && it.Version == state.Failed; }

    // The version that waits for an answer, or "".
    public string Waiting { get { return offer == null || busy ? "" : offer.Version; } }
    public bool Installing { get; private set; }

    // The background host was started again and knows nothing.
    public void Again() { if (Exists) report(stands); }

    // run: the one the page named beside "Update now", or "".
    public void Wished(string act, string run)
    {
        if (!Exists) return;
        if (busy)
        {
            if (Installing) return;
            // It is looked at this moment, and the wish is not lost. A yes counts for the version it saw, and no other.
            string seen = offer == null ? "" : offer.Version;
            waits = () => { if (act != "now" || (offer != null && offer.Version == seen)) Wished(act, run); };
            return;
        }
        after = "";
        if (act == "look") Find(true);
        else if (act == "now" && offer != null) Agreed(run, true);
        else if (act == "later") { offer = null; Report(""); }
    }

    // ---- looking ----------------------------------------------------------------------------

    // The window was opened. No connection, or a strange answer: nothing is said. A version that did not start
    // properly here before is offered to whoever looks by hand (Settings), and in the icon's menu.
    public void Opened(bool wanted)
    {
        if (!Exists || !wanted || busy || DateTime.UtcNow - looked < Pause) return;
        Find(false);
    }

    // Asked every hour, for a program that stays open for weeks, also without its window.
    public void Daily(bool wanted) { if (DateTime.UtcNow - looked >= Day) Opened(wanted); }

    async void Find(bool asked)
    {
        busy = true;
        looked = DateTime.UtcNow;
        string words = null;
        try { offer = await Task.Run(() => Loading.Look(Address, Keys, Product.UpdateFrom, Product.Id, Product.Version)); }
        catch (UpdateException fault)
        {
            words = fault.Message;
            if (!fault.Offline) offer = null;
        }
        busy = false;
        if (ended) return;
        if (asked && words == null && offer == null)
            words = "Installed version " + Product.Version + ". No newer Windows release is available.";
        Report(asked || !Before(offer) ? "offer" : "", 0, "", asked ? words ?? "" : "");
        if (!asked && words == null && offer != null && !Before(offer))
            tell("Version " + offer.Version + " is available", "Click here to see what is new. Nothing is installed without your yes.", Asked);
        var then = waits;
        waits = null;
        if (then != null) then();
    }

    // ---- installing it ------------------------------------------------------------------------

    // The question, after a click. A yes from the page counts while it stands open.
    public void Asked()
    {
        if (Waiting == "" || asking) return;
        asking = true;
        var it = offer;
        string run = works();
        string before = Before(it) ? DidNotStart + "\n\n" : "";
        string first = run == "" ? "" : run + " is stopped and saved first. You start it again yourself afterwards. ";
        int answer = ask("Version " + it.Version + " is available", before + Shortened(it.Notes) + first + "Download size: " + Megabytes(it.Size)
                         + ". The program closes for a moment and opens again. Your runs and settings stay.", new[] { "Update now", "Later" });
        asking = false;
        if (answer == 0 && !ended && !busy && offer == it) Agreed(run, false);
    }

    // run: the one that may be stopped for it. page: the yes came from there, and so what is to be said goes there.
    async void Agreed(string run, bool page)
    {
        busy = Installing = true;
        string fault;
        try { fault = await Install(run); }
        catch (UpdateException why) { fault = why.Message; }
        busy = Installing = false;
        if (ended) return;
        Report("failed", 0, fault);
        if (!page) ask("The update was not installed", fault + "\n\nVersion " + Product.Version + " stays in use.", new[] { "OK" });
    }

    // Why nothing may be installed now, or null.
    async Task<string> Hindered(string run)
    {
        string why = await hinder(), now = works();
        return why ?? (now == "" || now == run ? null : now + " was started meanwhile. Nothing was installed and it goes on. Choose Update now again if it may be stopped.");
    }

    // Why it was not installed. Once it is, this program has ended.
    async Task<string> Install(string run)
    {
        string why = await Hindered(run);
        if (why != null) return why;
        Report("loading");
        var icon = System.Threading.SynchronizationContext.Current;
        int last = 0;
        var from = offer;
        using (var setup = await Task.Run(() => Loading.Load(from, Folder, percent =>
        {
            if (percent == last) return;
            last = percent;
            icon.Post(_ => { if (busy && !ended) Report("loading", percent); }, null);
        })))
        {
            if (ended) return "";
            why = await Hindered(run);                                  // (loading takes a while)
            if (why != null) return why;
            string stopped = works();
            if (stopped != "")                                          // (else a run of this very moment is not stopped, but refused by the installer)
            {
                Report("stopping");
                string left = await stop();
                if (ended) return "";
                if (left != null) return stopped + " could not be stopped. Still there: " + left + ".";
                stopped += " has been stopped and saved. You can start it again. ";
            }
            state.Trying = offer.Version;
            if (!state.Write()) return "The program's data folder cannot be written to.";
            Report("installing");
            int code;
            try
            {
                using (var installer = Process.Start(new ProcessStartInfo(setup.Name, "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /START /IFIDLE /LOG=\""
                                                     + Path.Combine(Program.Data, "logs", "update.log") + "\"") { UseShellExecute = false, WorkingDirectory = Folder }))
                {
                    // It closes this program by itself, once nothing works any more. Still here at its end: it refused.
                    await Task.Run(() => installer.WaitForExit());
                    code = installer.ExitCode;
                }
                if (!ended) Forget();
            }
            catch (System.ComponentModel.Win32Exception fault)
            {
                Forget();
                return stopped + "Windows did not start the installer: " + fault.Message;
            }
            return stopped + "The installer changed nothing, because something was still at work or could not be proven to be stopped (" + code + ").";
        }
    }

    // What is new, as its maker wrote it, but no longer than the question can show.
    static string Shortened(string notes)
    {
        const int most = 900;
        notes = Regex.Replace(Regex.Replace(notes, @"[^\S\n]+", " "), @"\s*\n\s*", "\n").Trim();
        return notes == "" ? "" : (notes.Length <= most ? notes : notes.Substring(0, most) + "…") + "\n\n";
    }
    static string Megabytes(long size) { return size < 1048576 ? "less than 1 MB" : (size / 1048576) + " MB"; }

    public void Dispose()
    {
        ended = true;
        timer.Dispose();
    }
}
