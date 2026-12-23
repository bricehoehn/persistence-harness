// The program people start. It lies at a fixed place, finds the version named in current.txt and
// starts that version's Host.exe. After an update it stays until the new version is well or has
// settled the matter itself (Tray.cs). If the new version breaks off, the one before comes back, but
// only when it is proven that nothing of the new one works any more. Then it ends.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading;
using System.Windows.Forms;

internal static class Launcher
{
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
    static readonly string Data = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), Product.Name);

    [STAThread]
    static int Main(string[] arguments)
    {
        Application.EnableVisualStyles();
        try
        {
            if (Changing.Now)
            {
                if (Array.IndexOf(arguments, "--hidden") < 0) Changing.Say();
                return 0;
            }
            var versions = new Versions(Root);
            if (versions.Current == null)
            {
                MessageBox.Show("No installed version was found beside this file. Please install " + Product.Name + " again.",
                                Product.Name, MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
            string line = string.Join(" ", arguments.Select(a => "\"" + a.Replace("\"", "") + "\""));
            if (versions.Previous == "") Start(versions.Current, line).Dispose();
            else while (Fresh(versions, line)) { }
            return 0;
        }
        catch (Exception fault)
        {
            MessageBox.Show(Product.Name + " could not be started.\n\n" + fault.Message, Product.Name, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    // Starts a version just installed; true when it is to be tried once more.
    static bool Fresh(Versions versions, string line)
    {
        using (var well = new EventWaitHandle(false, EventResetMode.ManualReset, @"Local\" + Product.Id + ".well"))
        {
            try
            {
                using (var host = Start(versions.Current, "--fresh " + line))
                    for (int tenths = 0; ; tenths++)
                    {
                        // Neither well nor over: the window itself asks and settles it.
                        if (well.WaitOne(0) || tenths > 1800) return false;
                        if (!host.WaitForExit(100)) continue;
                        if (host.ExitCode == 0) return false;               // closed by the user, already open, or gone back
                        break;
                    }
            }
            catch (Win32Exception) { }                                      // Windows cannot start it
        }
        if (Changing.Now) return false;                                     // a setup is at work: the matter is its own now
        string left = StillWorking(versions.Current);
        if (left == null)
        {
            if (Changing.Now) return false;
            versions.Settle(versions.Previous);
            Start(versions.Current, "--went-back " + line).Dispose();
            return false;
        }
        return MessageBox.Show("The new version of " + Product.Name + " closed unexpectedly.\n\nThe version before comes back only when nothing of the new one works any more. "
                               + "Now it is still there: " + left + ".\n\nOpen the new version again? There you can stop the run. If that does not help, use \"Emergency stop\" "
                               + "in the start menu, or restart the PC.", Product.Name, MessageBoxButtons.YesNo, MessageBoxIcon.Warning) == DialogResult.Yes;
    }

    // Null when nothing works. The new version is asked first and stops no run for this; where it
    // cannot even answer, the list of programs decides.
    static string StillWorking(string version)
    {
        string folder = Path.Combine(Root, version);
        try
        {
            var ask = new ProcessStartInfo(Path.Combine(folder, "Host.exe"), "--quit --for-update --if-idle")
                { WorkingDirectory = folder, UseShellExecute = false, RedirectStandardOutput = true, StandardOutputEncoding = System.Text.Encoding.UTF8 };
            using (var host = Process.Start(ask))
            {
                string said = host.StandardOutput.ReadToEnd().Trim();
                host.WaitForExit();
                if (host.ExitCode == 0 && said == "all gone") return null;
                const string still = "still there: ";
                if (host.ExitCode == 1 && said.StartsWith(still)) return said.Substring(still.Length).TrimEnd('.');
            }
        }
        catch (Win32Exception) { }
        return Programs.Left(Root, Data, folder, true, true);
    }

    static Process Start(string version, string line)
    {
        string folder = Path.Combine(Root, version);
        return Process.Start(new ProcessStartInfo(Path.Combine(folder, "Host.exe"), line) { WorkingDirectory = folder, UseShellExecute = false });
    }
}
