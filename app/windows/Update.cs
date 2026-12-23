// Updates: looks for a newer version, asks, loads it, proves it and hands over to its installer.
// Where product.json names no address and no key, nothing of this exists: no menu entry, no timer, no
// connection.
//
// At the address lies a short text (JSON), beside it its signature (the same address with ".sig").
// Nothing in the text is looked at before the signature is proven with a key built into this file.
// It names one installer with size and SHA-256. The installer itself refuses while a run or its
// machine works or while that is not known; here it is not even started then.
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

// One version that may be put in, as its maker signed it.
internal sealed class Offer
{
    public string Version, Address, File, Sha256, Notes;
    public long Size;

    const int MostNotes = 2000;
    const long MostSize = 2L << 30;

    // Reads a signed text for the version that is in use now, or says why it is refused.
    public static Offer Read(byte[] text, byte[] signature, IEnumerable<string> keys, string id, string current, DateTime now)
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
            if (!Regex.IsMatch(offer.Version, form) || !Regex.IsMatch(word("follows"), form) || !Usable(offer.Address)
                || !Regex.IsMatch(offer.File, @"\A[\w][\w .-]{0,90}\.exe\z") || !Regex.IsMatch(offer.Sha256, @"\A[0-9a-f]{64}\z")
                || offer.Size <= 0 || offer.Size > MostSize || offer.Notes.Length > MostNotes) throw new FormatException();
            var ends = DateTime.ParseExact(word("ends"), "yyyy-MM-dd'T'HH:mm:ss'Z'", System.Globalization.CultureInfo.InvariantCulture,
                                           System.Globalization.DateTimeStyles.AssumeUniversal | System.Globalization.DateTimeStyles.AdjustToUniversal);
            // (First of all: an old text could also be one that hides a newer version.)
            if (ends <= now) throw new UpdateException("What was found is out of date, so it says nothing about newer versions. The date of this PC may be wrong too.");
            if (new Version(offer.Version) <= new Version(current)) return null;
            if (new Version(word("follows")) > new Version(current))
                throw new UpdateException("Version " + offer.Version + " cannot be put over this one. Please load version " + word("follows") + " or its installer by hand.");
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

    public static Offer Look(string address, IEnumerable<string> keys, string id, string current)
    {
        byte[] text = Text(address, MostText), signature;
        try { signature = Convert.FromBase64String(Encoding.ASCII.GetString(Text(address + ".sig", MostSignature)).Trim()); }
        catch (FormatException) { throw new UpdateException("Its signature could not be read, so it is not used."); }
        return Offer.Read(text, signature, keys, id, current, DateTime.UtcNow);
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
            if (held == null) throw new UpdateException("What was loaded is not what its maker signed. It was deleted.");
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
            throw new UpdateException("The update address leads round in circles.");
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
    public bool Look = true;                                            // once a day, by itself
    public DateTime Looked = DateTime.MinValue;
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

// What the icon's menu offers. All of it runs on the window's thread; only loading does not.
//   hinder  null when an update may be put in now, else why not (asked again right before)
//   ask     a question in the look of the window: title, words, buttons -> number of the button
//   tell    a note at the icon: title, words
internal sealed class Update : IDisposable
{
    static readonly string Address = Product.UpdateAddress;
    static readonly string[] Keys = Array.FindAll(new[] { Product.UpdateKey, Product.SecondUpdateKey }, key => key != "");
    static readonly string Folder = Path.Combine(Program.Data, "updates");
    public static bool Exists { get { return Address != "" && Keys.Length > 0; } }

#if CHECK
    const int Soon = 2000, Often = 2000;
#else
    const int Soon = 120000, Often = 3600000;                           // not into the start; then every hour
#endif

    readonly Func<Task<string>> hinder;
    readonly Func<string, string, string[], int> ask;
    readonly Action<string, string> tell;
    readonly MenuItem now = new MenuItem(), daily = new MenuItem("Look for updates once a &day");
    readonly Timer timer = new Timer();
    readonly UpdateState state;
    Offer offer;
    bool busy, ended;

    public readonly MenuItem[] Items = new MenuItem[0];

    public Update(bool wentBack, Func<Task<string>> hinder, Func<string, string, string[], int> ask, Action<string, string> tell)
    {
        if (!Exists) return;
        this.hinder = hinder;
        this.ask = ask;
        this.tell = tell;
        state = UpdateState.Read();
        Items = new[] { now, daily };
        now.Click += (s, e) => Find(true);                              // (an offer may be old by now)
        daily.Checked = state.Look;
        daily.Click += (s, e) => { daily.Checked = state.Look = !state.Look; state.Write(); };
        Name();
        AfterTry(wentBack);
        timer.Interval = Soon;
        timer.Tick += (s, e) =>
        {
            timer.Interval = Often;
            if (!busy) Clean();
            var since = DateTime.UtcNow - state.Looked;
            if (state.Look && (since > TimeSpan.FromDays(1) || since < TimeSpan.Zero)) Find(false);
        };
        timer.Start();
    }

    void Name(string words = null)
    {
        now.Text = words ?? (offer == null ? "Look for &updates" : "&Update to version " + offer.Version + "…");
        now.Enabled = !busy;
    }

    // How the last try went. Program and installer were both closed then, so nobody could say it.
    void AfterTry(bool wentBack)
    {
        if (state.Trying == "" || state.Trying == Product.Version) return;
        if (wentBack) state.Failed = state.Trying;                      // (said by the window)
        else tell("The update was not put in", "Version " + Product.Version + " is still in use and nothing was lost. You can try again from this icon's menu.");
        Forget();
    }

    // Some time after the start, when the installer has surely ended: this version is the one that was put in,
    // and the way back is closed.
    void Clean()
    {
        Loading.Clear(Folder, "*.exe");
        try { if (state.Trying != "" && new Versions(Program.Root).Previous == "") Forget(); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    // ---- looking ----------------------------------------------------------------------------

    // By itself it stays quiet when nothing is found, the PC is offline, or the version went back before.
    async void Find(bool asked)
    {
        if (busy) return;
        busy = true;
        Name("Looking for updates…");
        string words = null, known = offer == null ? state.Failed : offer.Version;
        bool offline = false;
        try { offer = await Task.Run(() => Loading.Look(Address, Keys, Product.Id, Product.Version)); }
        catch (UpdateException fault)
        {
            words = fault.Message;
            offline = fault.Offline;
            if (!offline) offer = null;
        }
        if (!offline)                                                   // (offline: tried again in an hour, not only tomorrow)
        {
            state.Looked = DateTime.UtcNow;
            state.Write();
        }
        busy = false;
        if (ended) return;
        Name();
        if (asked && words == null && offer != null) Offered();
        else if (asked) ask(words == null ? "No newer version" : "No update", words ?? "Version " + Product.Version + " is the newest one.", new[] { "OK" });
        else if (offer != null && offer.Version != known) tell("Version " + offer.Version + " is ready", "Right-click this icon to put it in. It is never put in by itself.");
    }

    // ---- putting it in ------------------------------------------------------------------------

    async void Offered()
    {
        if (busy) return;
        busy = true;
        Name();
        try { await PutIn(); }
        catch (UpdateException fault) { if (!ended) ask("The update was not put in", fault.Message + "\n\nVersion " + Product.Version + " stays in use.", new[] { "OK" }); }
        busy = false;
        if (!ended) Name();
    }

    async Task PutIn()
    {
        string why = await hinder();
        if (why != null) { Wait(why); return; }
        string notes = offer.Notes == "" ? "" : Shortened(offer.Notes) + "\n\n";
        string before = offer.Version == state.Failed ? "This version did not start properly here before.\n\n" : "";
        if (ask("Update to version " + offer.Version + "?", before + notes + "It loads " + Megabytes(offer.Size) + ". The program closes for a moment and opens again. "
                + "Runs, settings and memory stay as they are.", new[] { "Update now", "Later" }) != 0) return;
        Name("Loading the update…");
        var icon = System.Threading.SynchronizationContext.Current;
        int last = 0;
        var from = offer;
        using (var setup = await Task.Run(() => Loading.Load(from, Folder, percent =>
        {
            if (percent == last) return;
            last = percent;
            icon.Post(_ => { if (busy && !ended) Name("Loading the update… " + percent + " %"); }, null);
        })))
        {
            if (ended) return;
            why = await hinder();                                       // a run may have been started meanwhile
            if (why != null) { Wait(why); return; }
            state.Trying = offer.Version;
            if (!state.Write()) throw new UpdateException("The program's data folder cannot be written to.");
            Name("Putting the update in…");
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
                throw new UpdateException("Windows did not start its installer: " + fault.Message);
            }
            if (ended) return;
            throw new UpdateException("Its installer changed nothing, because something was still at work or could not be proven to be stopped (" + code + ").");
        }
    }

    void Forget()
    {
        state.Trying = "";
        state.Write();
    }

    void Wait(string why) { ask("Not now", why + "\n\nAn update is only put in when nothing works. Stop the run first, then choose it again in this icon's menu.", new[] { "OK" }); }

    static string Shortened(string notes)
    {
        notes = Regex.Replace(notes, @"\s+", " ");
        return notes.Length <= 200 ? notes : notes.Substring(0, 200) + "…";
    }
    static string Megabytes(long size) { return size < 1048576 ? "less than 1 MB" : (size / 1048576) + " MB"; }

    public void Dispose()
    {
        ended = true;
        timer.Dispose();
    }
}
