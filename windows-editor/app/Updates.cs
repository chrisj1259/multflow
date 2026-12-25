using System;
using System.Collections;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;

namespace Multflow
{
    /// The Windows twin of mac/Updates.swift. The public members need no window.
    public static class Updates
    {
        public const string Modulus = "v2Snmf1OjeVr9l1GRRt/YXsQC6MYSNI0BBGNObrJwIjt9afQnwRd02BggBQrVgAPp3aPgPoj5xxAXf/Kk3bNjZkMC9UFqlFUwTpUAvjxnFNiZn5lC5f77AV9mYDLKGrO2xUyK0VS3zJybSavLB7L2avFoSpbK1OMnTVi76AY8MNWCHrDNUdcny9PA/dK9NyYlhwWX3pKLevWKohjLH/0LgMZ/qfdLVDNH4xo8uUBv5OQT2LW8sHlXskra0b3PuPWV6RI2AZQnLPPTvalBjRrLlfuEZyYGIUqH/54dz0YyRHCLSXP0gzfUQc+NYaOeH7S14Kzy3ERC7eEuCh0xPfRuqkrAbNDZ6Uwgi+LZaLU/JZUKi5DZB62q9NT0ecUFLim3kFtDsoX9Fu/T2LobJe2RF72Z5fG1tC5G9JBqgjiIB8F3eNnKgGLzOeZ42FjLF2hevvygQygdIpuKWgLZ2fjKHK4HGsAqecs6EReGB/SoOlYfoo9ncwfoZ8sIzmhTth/";
        const string Repo = "chrisj1259/multflow";
        public const string SetupName = "multflow-setup.exe", ManifestName = "multflow-windows-update.json";
        public const long ManifestLimit = 64 * 1024, SetupLimit = 200 * 1024 * 1024;
        const string Unverified = "The update could not be verified.";

        public class Release { public string Tag, Version, Sha256; public bool ViaGh; }

        public static string Current { get { return Assembly.GetExecutingAssembly().GetName().Version.ToString(3); } }

        static string Preference { get { return Path.Combine(Paths.Data, "updates.txt"); } }
        static string Marker { get { return Path.Combine(Paths.Data, "updating.txt"); } }
        static string Folder { get { return Path.Combine(Paths.Data, "updates"); } }

        public static bool Automatic
        {
            get
            {
                try { return !File.Exists(Preference) || File.ReadAllText(Preference).Trim() != "off"; }
                catch (IOException) { return true; }
            }
            set
            {
                try { Directory.CreateDirectory(Paths.Data); File.WriteAllText(Preference, value ? "on" : "off"); }
                catch (Exception e) { Paths.Write("update: " + e.Message); }
                if (value && state != null) Offer(false);
            }
        }

        static string status = "";
        public static string Status { get { return status; } }
        public static event Action StatusChanged;

        static void Say(string text)
        {
            status = text;
            if (StatusChanged != null) StatusChanged();
        }

        // ---- the core ----

        static int[] Parts(string version)
        {
            var match = Regex.Match(version ?? "", @"^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\z");
            if (!match.Success) return null;
            return new[] { 1, 2, 3 }.Select(i => int.Parse(match.Groups[i].Value, CultureInfo.InvariantCulture)).ToArray();
        }

        public static bool Newer(string version, string installed)
        {
            int[] a = Parts(version), b = Parts(installed);
            if (a == null || b == null) return false;
            for (var i = 0; i < 3; i++) if (a[i] != b[i]) return a[i] > b[i];
            return false;
        }

        /// The highest published windows-v tag that carries both assets, or null.
        public static string Pick(string releases)
        {
            string best = null;
            foreach (var item in (IEnumerable)new System.Web.Script.Serialization.JavaScriptSerializer
                { MaxJsonLength = int.MaxValue }.DeserializeObject(releases))
            {
                var release = item as IDictionary<string, object>;
                object tag, draft, assets;
                if (release == null || !release.TryGetValue("tag_name", out tag) || !release.TryGetValue("assets", out assets)) continue;
                if (release.TryGetValue("draft", out draft) && Equals(draft, true)) continue;
                var name = tag as string;
                if (name == null || !name.StartsWith("windows-v", StringComparison.Ordinal) || Parts(name.Substring(9)) == null) continue;
                var names = ((IEnumerable)assets).OfType<IDictionary<string, object>>()
                    .Select(a => a.ContainsKey("name") ? a["name"] as string : null).ToList();
                if (!names.Contains(SetupName) || !names.Contains(ManifestName)) continue;
                if (best == null || Newer(name.Substring(9), best.Substring(9))) best = name;
            }
            return best;
        }

        /// Checks the signature over the exact manifest bytes, then what the manifest says.
        public static Release Verify(byte[] envelope, string tag, string installed, string modulus)
        {
            try
            {
                var outer = Json(envelope);
                var manifest = Convert.FromBase64String((string)outer["manifest"]);
                var signature = Convert.FromBase64String((string)outer["signature"]);
                using (var rsa = new RSACryptoServiceProvider())
                {
                    rsa.PersistKeyInCsp = false;
                    rsa.ImportParameters(new RSAParameters { Modulus = Convert.FromBase64String(modulus), Exponent = new byte[] { 1, 0, 1 } });
                    if (!rsa.VerifyData(manifest, CryptoConfig.MapNameToOID("SHA256"), signature)) throw new InvalidDataException(Unverified);
                }
                var inner = Json(manifest);
                var version = (string)inner["version"];
                var sha = (string)inner["sha256"];
                if (tag != "windows-v" + version || !Newer(version, installed) || !Regex.IsMatch(sha, @"^[0-9a-f]{64}\z"))
                    throw new InvalidDataException(Unverified);
                return new Release { Tag = tag, Version = version, Sha256 = sha };
            }
            catch (Exception e)
            {
                if (e is InvalidDataException) throw;
                throw new InvalidDataException(Unverified, e);
            }
        }

        static IDictionary<string, object> Json(byte[] bytes)
        {
            return (IDictionary<string, object>)new System.Web.Script.Serialization.JavaScriptSerializer()
                .DeserializeObject(Encoding.UTF8.GetString(bytes));
        }

        // Null: GitHub says the repository is not public to us (401, 403, 404).
        static byte[] Web(string url, Stream into, long limit)
        {
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            var request = (HttpWebRequest)WebRequest.Create(url);
            request.UserAgent = "multflow";
            request.Timeout = request.ReadWriteTimeout = 20000;
            try
            {
                using (var response = request.GetResponse())
                using (var stream = response.GetResponseStream())
                {
                    var target = into ?? new MemoryStream();
                    var buffer = new byte[65536];
                    var clock = Stopwatch.StartNew();
                    long total = 0;
                    for (int n; (n = stream.Read(buffer, 0, buffer.Length)) > 0; )
                    {
                        if ((total += n) > limit || clock.Elapsed.TotalMinutes > 30) throw new InvalidDataException(Unverified);
                        target.Write(buffer, 0, n);
                    }
                    return into == null ? ((MemoryStream)target).ToArray() : new byte[0];
                }
            }
            catch (WebException e)
            {
                var response = e.Response as HttpWebResponse;
                var code = response == null ? 0 : (int)response.StatusCode;
                if (code == 401 || code == 403 || code == 404) return null;
                throw new IOException("GitHub could not be reached.", e);
            }
        }

        static string Gh()
        {
            var folders = (Environment.GetEnvironmentVariable("PATH") ?? "").Split(';').ToList();
            folders.Add(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "GitHub CLI"));
            foreach (var folder in folders)
                foreach (var name in new[] { "gh.exe", "gh.cmd" })
                {
                    var file = folder.Trim().Trim('"');
                    if (file.Length == 0 || !Path.IsPathRooted(file)) continue;
                    try { file = Path.Combine(file, name); } catch (ArgumentException) { continue; }
                    if (File.Exists(file)) return file;
                }
            return null;
        }

        static string RunGh(string arguments, int minutes)
        {
            const string help = "The release is private. Install GitHub CLI and sign in (gh auth login).";
            var gh = Gh();
            if (gh == null) throw new IOException(help);
            var info = new ProcessStartInfo(gh, arguments)
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true,
                RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8
            };
            info.EnvironmentVariables["GH_PROMPT_DISABLED"] = "1";
            using (var process = Process.Start(info))
            {
                process.StandardInput.Close();
                var output = process.StandardOutput.ReadToEndAsync();
                var errors = process.StandardError.ReadToEndAsync();
                if (!process.WaitForExit(minutes * 60000))
                {
                    process.Kill();
                    throw new IOException("GitHub CLI did not answer.");
                }
                if (process.ExitCode != 0)
                {
                    Paths.Write("update: gh: " + errors.Result.Trim());
                    throw new IOException(help);
                }
                return output.Result;
            }
        }

        static void Fetch(Release release, string name, string folder, long limit)
        {
            var file = Path.Combine(folder, name);
            if (!release.ViaGh)
            {
                using (var stream = new FileStream(file, FileMode.CreateNew))
                    if (Web("https://github.com/" + Repo + "/releases/download/" + release.Tag + "/" + name, stream, limit) != null) return;
                File.Delete(file);
                release.ViaGh = true;
            }
            // The tag passed Pick, so it is safe on a command line.
            RunGh("release download " + release.Tag + " --repo " + Repo + " --pattern " + name + " --dir \"" + folder + "\"", 30);
            if (!File.Exists(file) || new FileInfo(file).Length > limit) throw new InvalidDataException(Unverified);
        }

        static string NewFolder()
        {
            var folder = Path.Combine(Folder, Path.GetRandomFileName());
            Directory.CreateDirectory(folder);
            return folder;
        }

        static void Remove(string folder)
        {
            try { Directory.Delete(folder, true); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        /// The newer release with a verified manifest, or null when up to date.
        public static Release Find(string installed, string modulus)
        {
            var listed = Web("https://api.github.com/repos/" + Repo + "/releases?per_page=100", null, 20 * 1024 * 1024);
            var tag = Pick(listed != null ? Encoding.UTF8.GetString(listed)
                : RunGh("api \"repos/" + Repo + "/releases?per_page=100\"", 2));
            if (tag == null || !Newer(tag.Substring(9), installed)) return null;
            var release = new Release { Tag = tag, ViaGh = listed == null };
            var folder = NewFolder();
            try
            {
                Fetch(release, ManifestName, folder, ManifestLimit);
                var found = Verify(File.ReadAllBytes(Path.Combine(folder, ManifestName)), tag, installed, modulus);
                found.ViaGh = release.ViaGh;
                return found;
            }
            finally { Remove(folder); }
        }

        /// Opens without write or delete sharing, then hashes: what was checked is what gets started.
        public static FileStream Hold(string file, string sha256)
        {
            var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.Read);
            try
            {
                using (var sha = SHA256.Create())
                    if (stream.Length <= SetupLimit &&
                        BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant() == sha256) return stream;
            }
            catch { stream.Dispose(); throw; }
            stream.Dispose();
            throw new InvalidDataException(Unverified);
        }

        public static FileStream Download(Release release)
        {
            var folder = NewFolder();
            try
            {
                Fetch(release, SetupName, folder, SetupLimit);
                return Hold(Path.Combine(folder, SetupName), release.Sha256);
            }
            catch { Remove(folder); throw; }
        }

        public static Process Launch(FileStream setup)
        {
            var log = Path.Combine(Paths.Data, "update.log");
            return Process.Start(new ProcessStartInfo(setup.Name,
                "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART \"/LOG=" + log + "\"") { UseShellExecute = false });
        }

        // ---- the app ----

        static AppState state;
        static Release pending;
        static bool working, installing, asked;
        static string noticed;
        static readonly List<DispatcherTimer> timers = new List<DispatcherTimer>();

        static void Every(TimeSpan span, Action work)
        {
            var timer = new DispatcherTimer { Interval = span };
            timer.Tick += delegate { work(); };
            timer.Start();
            timers.Add(timer);
        }

        internal static void Start(AppState app)
        {
            state = app;
            try
            {
                if (Directory.Exists(Folder)) foreach (var old in Directory.GetDirectories(Folder)) Remove(old);
                if (File.Exists(Marker))
                {
                    if (File.ReadAllText(Marker).Trim() == Current)
                    {
                        Say("multflow is now " + Current);
                        app.Notify(status, null);
                    }
                    File.Delete(Marker);
                }
            }
            catch (Exception e) { Paths.Write("update: " + e.Message); }
            var first = new DispatcherTimer { Interval = TimeSpan.FromMinutes(1) };
            first.Tick += delegate { first.Stop(); Look(false); };
            first.Start();
            timers.Add(first);
            Every(TimeSpan.FromHours(12), () => Look(false));
            // An update that had to wait for the app to be idle.
            Every(TimeSpan.FromMinutes(5), () => { if (Automatic) Offer(false); });
        }

        internal static void Check(AppState app)
        {
            state = app;
            Look(true);
        }

        static void Background<T>(Func<T> work, Action<T, Exception> done)
        {
            var ui = Dispatcher.CurrentDispatcher;
            ThreadPool.QueueUserWorkItem(delegate
            {
                var result = default(T);
                Exception error = null;
                try { result = work(); }
                catch (Exception e) { error = e; }
                ui.BeginInvoke(new Action(() => done(result, error)));
            });
        }

        static void Look(bool manual)
        {
            if (working) asked |= manual;  // the running check answers the click
            if (working || installing) return;
            working = true;
            var before = status;
            Say("Checking for updates…");
            Background(() => Find(Current, Modulus), (found, error) =>
            {
                working = false;
                manual |= asked;
                asked = false;
                if (error != null)
                {
                    Paths.Write("update: " + error);
                    var plain = error is IOException || error is InvalidDataException ? error.Message : "Could not check for updates.";
                    // A background failure is only logged.
                    Say(manual ? plain : before);
                    if (manual) Ask("Could not check for updates", plain, null);
                    return;
                }
                pending = found;
                if (found == null)
                {
                    Say("multflow is up to date.");
                    if (manual) Ask("multflow is up to date", "Installed version: " + Current, null);
                    return;
                }
                Say("multflow " + found.Version + " is ready.");
                Offer(manual);
            });
        }

        // Quitting would break something, or a window holds the person's work.
        static bool Waiting(bool manual)
        {
            if (state.Busy) return true;
            if (manual) return false;
            return state.Upload.files > 0 || Application.Current.Windows.Cast<Window>().Any(w => w.IsVisible && !(w is PanelWindow));
        }

        static void Offer(bool manual)
        {
            var release = pending;
            if (release == null || working || installing) return;
            if (manual)
            {
                if (!Ask("multflow " + release.Version + " is ready", "multflow restarts to finish the update.", "Install")) return;
                if (Waiting(true))
                {
                    Ask("multflow is busy", "Wait for the import or project to finish, then check again.", null);
                    return;
                }
            }
            else if (!Automatic)
            {
                if (noticed != release.Version)
                {
                    noticed = release.Version;
                    state.Notify("multflow " + release.Version + " is ready. Check for updates to install it.", null);
                }
                return;
            }
            else if (Waiting(false)) return;
            Install(release, manual);
        }

        static void Install(Release release, bool manual)
        {
            installing = true;
            Say("Downloading multflow " + release.Version + "…");
            Background(() => Download(release), (setup, error) =>
            {
                if (error != null) { Failed(error, manual); return; }
                // Things may have started while it downloaded.
                if (Waiting(manual) || (!manual && !Automatic))
                {
                    setup.Dispose();
                    installing = false;
                    Say("multflow " + release.Version + " is ready.");
                    return;
                }
                try
                {
                    File.WriteAllText(Marker, release.Version);
                    Say("Installing multflow " + release.Version + "…");
                    Process process;
                    process = Launch(setup);
                    // The installer quits this app. Ending while we still run with a failure means it gave up.
                    // The verified file stays held until Setup is done with it.
                    Background(() => { using (setup) { process.WaitForExit(); return process.ExitCode; } }, (code, failed) =>
                    {
                        if (code != 0 || failed != null) Failed(new IOException("Setup ended with code " + code.ToString(CultureInfo.InvariantCulture)), manual);
                        else { installing = false; pending = null; }  // not over and over
                    });
                }
                catch (Exception e) { setup.Dispose(); Failed(e, manual); }
            });
        }

        static void Failed(Exception error, bool manual)
        {
            installing = false;
            pending = null;  // the next check finds it again
            Paths.Write("update: " + error);
            try { File.Delete(Marker); }
            catch (IOException) { }
            var plain = error is InvalidDataException ? error.Message : "The update could not be installed.";
            Say(plain);
            if (manual) Ask("Could not install the update", plain, null);
        }

        // yes == null: a single OK button.
        static bool Ask(string title, string text, string yes) { return Prompt(title, text, yes).ShowDialog() == true; }

        internal static Window Prompt(string title, string text, string yes)
        {
            var window = new Window();
            Theme.Dialog(window, "multflow", 380, 0);
            var stack = new StackPanel { Margin = new Thickness(22) };
            stack.Children.Add(Theme.Label(title, 16, Theme.Text, FontWeights.SemiBold, true));
            var detail = Theme.Label(text, 13, Theme.Quiet, null, true);
            detail.Margin = new Thickness(0, 8, 0, 18);
            stack.Children.Add(detail);
            var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            var later = Theme.Button(yes == null ? "OK" : "Later", yes == null ? "primary" : "secondary", () => window.Close());
            later.IsCancel = true;
            row.Children.Add(later);
            if (yes != null)
            {
                var install = Theme.Button(yes, "primary", () => window.DialogResult = true);
                install.IsDefault = true;
                install.Margin = new Thickness(8, 0, 0, 0);
                row.Children.Add(install);
            }
            stack.Children.Add(row);
            ((Grid)window.Content).Children.Add(stack);
            window.Loaded += delegate { window.Activate(); };
            return window;
        }
    }
}
