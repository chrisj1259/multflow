// Running the scripts, the data they print, and the words the app shows. The twin of mac/Core.swift.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Threading;

namespace Multflow
{
    // ---- Where things are. From the environment, so a test can redirect the profile.

    public static class Paths
    {
        public static readonly string AppDir = AppDomain.CurrentDomain.BaseDirectory;
        public static string Data { get { return Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "multflow"); } }
        public static string Farm { get { return Path.Combine(Environment.GetEnvironmentVariable("USERPROFILE"), "ResolveLocal"); } }
        public static string Log { get { return Path.Combine(Data, "resolve-proxy-sync.log"); } }
        public static string AppLog { get { return Path.Combine(Data, "app.log"); } }
        /// MULTFLOW_BIN and MULTFLOW_PYTHON are for tests; installed, both sit next to the exe.
        public static string Bin { get { return Environment.GetEnvironmentVariable("MULTFLOW_BIN") ?? AppDir; } }
        public static string Python { get { return Environment.GetEnvironmentVariable("MULTFLOW_PYTHON") ?? Path.Combine(AppDir, "python", "python.exe"); } }

        public static void Write(string message)
        {
            try
            {
                Directory.CreateDirectory(Data);
                if (File.Exists(AppLog) && new FileInfo(AppLog).Length > 1000000) File.Delete(AppLog);
                File.AppendAllText(AppLog, DateTime.Now.ToString("s") + " " + message + Environment.NewLine);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    public static class Json
    {
        static JavaScriptSerializer Serializer() { return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }; }
        public static T Parse<T>(string text) { return Serializer().Deserialize<T>(text); }
        public static string Write(object value) { return Serializer().Serialize(value); }
    }

    // ---- Script data: field names are the JSON keys

    public class Shoot
    {
        public long start, end, count, bytes, new_count, new_bytes;
        public List<string> projects = new List<string>();
    }

    public class Card
    {
        public string path, name, id, folder, icon;
        public bool saved;
        public long count, bytes, new_count, new_bytes;
        public Dictionary<string, int> other = new Dictionary<string, int>();
        public List<Shoot> shoots = new List<Shoot>();  // newest first

        public string Summary()
        {
            var shoot = shoots.FirstOrDefault(s => s.new_count > 0);
            if (shoot == null)
                return count == 0 ? "0 files" : "nothing new, all " + count + " files are already in your projects";
            // Only the newest shoot: a card that is never formatted would show thousands. The date says which one.
            return Fmt.Plural(shoot.new_count, "new clip") + " from " + Fmt.Day(shoot.start) + ", " + Fmt.Gb(shoot.new_bytes);
        }
    }

    public class OtherVolume { public string path, name, id, icon; }
    public class Device { public string name, folder, icon; }

    /// The behavior keys of config.json, always sent complete with their defaults.
    public class Preferences
    {
        public string menu_icon = "always";    // always, needed
        public string card_action = "notify";  // notify, import, none
        public bool notify_ready = true;
        public int shoot_gap_hours = 4;
        public bool cache_new = true;
        public int reserve_gb = 30;
        public bool slow_with_resolve = true;
    }

    /// card-import.py --config: the settings alone, without looking at any drive.
    public class Setup
    {
        public Dictionary<string, int> categories;  // name: how deep its project folders sit
        public List<string> folders, keep_local;
        public Dictionary<string, Device> devices;
        public Preferences settings;
    }

    /// resolve-proxy-sync.py --status-json
    public class Overview
    {
        public class Project
        {
            public string path, name, group;  // group: the folders above it, "" at the top
            public bool active;
            public long clips, ready, files, local_files, local_bytes, left_bytes;

            public bool ProxiesDone { get { return ready >= clips; } }
            // Fresh clips wait for proxies, but older shoots never get any: say what is true for both.
            bool FullSizeOnly { get { return clips > 0 && ready == 0 && left_bytes == 0 && active; } }
            public bool Unfinished { get { return !FullSizeOnly && (!ProxiesDone || (active && left_bytes > 0)); } }
            public double Progress
            {
                get
                {
                    if (FullSizeOnly) return 1;
                    if (!ProxiesDone) return (double)ready / clips;
                    return Unfinished ? (double)local_bytes / (local_bytes + left_bytes) : 1;
                }
            }
            /// The panel has less room, so it leaves out "clips".
            public string Status(bool brief = false)
            {
                if (FullSizeOnly) return Fmt.Plural(clips, "clip") + ", no proxies yet";
                if (!ProxiesDone) return ready + " of " + clips + (brief ? " ready" : " clips ready");
                if (Unfinished) return "Copying, " + Fmt.Gb(left_bytes) + " left";
                return Fmt.Plural(clips, "clip") + " ready";
            }
        }
        public class Kept { public string name; public long files, local_files, local_bytes; }
        public bool connected, mounted;
        public List<Project> projects = new List<Project>();
        public List<Kept> keep = new List<Kept>();
        public List<string> problems = new List<string>();
        public long waiting;  // files on this PC still to upload
    }

    public class Upload { public long files, bytes; }

    /// card-import.py --cards
    public class Snapshot
    {
        public List<Card> cards = new List<Card>();
        public List<OtherVolume> others = new List<OtherVolume>();
        public List<string> folders = new List<string>(), projects = new List<string>(),
            finished = new List<string>(), filled = new List<string>(), unreadable;
        public Dictionary<string, Device> devices = new Dictionary<string, Device>();
        public string share;
        public Upload upload = new Upload();
        public Preferences settings;
    }

    public class ImportLine { public double? done, total; public string file, result; }

    public class Stranger { public string id, message; }

    public class Connection { public string host = "", login = "", address = "", root = "", share = "", user = ""; }

    /// card-import.py --connection
    public class ConnectionState
    {
        public bool configured, locked;
        public string problem, host, login, address, root, share, user;
        public Stranger stranger;  // the storage computer now holds a library this PC does not know
    }

    public class TestLine { public string step, message, command; public bool ok; }

    /// card-import.py --folders
    public class Folders
    {
        public class Folder
        {
            public string path;
            public long videos;
            public long? loose;     // videos directly inside, which only a whole-folder project can hold
            public bool? deep;      // its folders have folders of their own
            public List<Folder> children;
        }
        public List<Folder> folders;
        public bool? ready;  // false until the storage computer has sent its first file list
    }

    // ---- Words

    public static class Fmt
    {
        static readonly CultureInfo English = CultureInfo.GetCultureInfo("en-US");
        public static string Gb(long bytes) { return (bytes / 1e9).ToString("0.0", CultureInfo.InvariantCulture) + " GB"; }
        public static string Plural(long n, string word) { return n + " " + word + (n == 1 ? "" : "s"); }
        public static string Counted(long files, long bytes) { return Plural(files, "file") + ", " + Gb(bytes); }
        public static DateTime Time(long unix) { return new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(unix).ToLocalTime(); }
        public static string Day(long unix) { return Time(unix).ToString("MMM d", English); }
        /// "Dec 11, 2026, 3:00 PM - 4:00 PM", with both dates when the shoot crosses midnight.
        public static string ShootDates(long start, long end)
        {
            DateTime a = Time(start), b = Time(end);
            var full = "MMM d, yyyy, h:mm tt";
            return a.ToString(full, English) + " \u2013 " + b.ToString(a.Date == b.Date ? "h:mm tt" : full, English);
        }
    }

    // ---- Running the scripts

    public class ScriptResult
    {
        public int Status;
        public string Out = "", Err = "";
        public string Error
        {
            get
            {
                if (Status == 0) return null;
                return Err.Length > 0 ? Err : "The script stopped unexpectedly (" + Status + ").";
            }
        }
    }

    public static class Script
    {
        public const string Sync = "resolve-proxy-sync.py", Card = "card-import.py";
        /// Set by the app: every callback runs there.
        public static Dispatcher Ui;

        static string Quote(string value)
        {
            if (value.Length > 0 && value.IndexOfAny(new[] { ' ', '\t', '\n', '"' }) < 0) return value;
            var result = new StringBuilder("\"");
            var slashes = 0;
            foreach (var c in value)
            {
                if (c == '\\') { slashes++; continue; }
                result.Append('\\', c == '"' ? slashes * 2 + 1 : slashes).Append(c);
                slashes = 0;
            }
            return result.Append('\\', slashes * 2).Append('"').ToString();
        }

        /// No window, UTF-8 both ways, input (JSON) on stdin. With `line`, output arrives line by line and Out stays empty.
        /// hold: stdin stays open after the input (--import).
        /// timeout in seconds kills the script: only for calls that change nothing. 0 means never.
        public static Process Run(string script, string[] args, string input, Action<string> line,
                                  Action<ScriptResult> done, int timeout = 0, bool hold = false, ManualResetEvent sent = null)
        {
            var all = new[] { "-I", "-X", "utf8", Path.Combine(Paths.Bin, script) }.Concat(args);
            var start = new ProcessStartInfo(Paths.Python, string.Join(" ", all.Select(Quote)))
            {
                UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = new UTF8Encoding(false), StandardErrorEncoding = new UTF8Encoding(false)
            };
            var process = new Process { StartInfo = start };
            try { process.Start(); }
            catch (Exception e)
            {
                var failed = new ScriptResult { Status = -1, Err = e.Message };
                Ui.BeginInvoke(new Action(() => done(failed)));
                return null;
            }
            new Thread(() =>
            {
                var result = new ScriptResult();
                string errors = "";
                var errorThread = new Thread(() => errors = process.StandardError.ReadToEnd()) { IsBackground = true };
                errorThread.Start();
                var writer = new Thread(() =>
                {
                    try
                    {
                        if (input != null)
                        {
                            var bytes = new UTF8Encoding(false).GetBytes(hold ? input + "\n" : input);  // the default writer may add a BOM
                            process.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
                            process.StandardInput.BaseStream.Flush();
                        }
                        if (!hold) process.StandardInput.BaseStream.Close();  // held: a "cancel" line may follow
                    }
                    catch (IOException) { }  // the script ended without reading
                    finally { if (sent != null) sent.Set(); }  // whatever follows on stdin goes after the request
                }) { IsBackground = true };
                writer.Start();
                Timer killer = null;
                var timedOut = false;
                if (timeout > 0) killer = new Timer(_ =>
                {
                    try { timedOut = true; process.Kill(); }
                    catch (InvalidOperationException) { }
                    catch (System.ComponentModel.Win32Exception) { }
                }, null, timeout * 1000, Timeout.Infinite);
                if (line == null) result.Out = process.StandardOutput.ReadToEnd();
                else
                {
                    string one;
                    while ((one = process.StandardOutput.ReadLine()) != null)
                    {
                        var copy = one;
                        Ui.BeginInvoke(new Action(() => line(copy)));
                    }
                }
                process.WaitForExit();
                errorThread.Join(5000);
                if (killer != null) killer.Dispose();
                errors = errors.Trim();
                result.Err = errors.Length > 2000 ? errors.Substring(errors.Length - 2000) : errors;
                result.Status = process.ExitCode;
                if (timedOut && result.Status != 0)
                    result.Err = "The request timed out. Try again when the storage computer is available.";
                process.Dispose();
                Ui.BeginInvoke(new Action(() => done(result)));
            }) { IsBackground = true }.Start();
            return process;
        }

        static void Load<T>(string script, string flag, Action<T, string, string> done) where T : class
        {
            Run(script, new[] { flag }, null, null, result =>
            {
                if (result.Error != null) { done(null, result.Error, null); return; }
                T value = null;
                try { value = Json.Parse<T>(result.Out); }
                catch (ArgumentException) { }
                catch (InvalidOperationException) { }
                done(value, value == null ? "multflow could not read its own answer. Install it again." : null, result.Out);
            }, 120);
        }

        // done(value, error, raw): raw lets a caller skip redrawing when nothing changed.
        public static void Cards(Action<Snapshot, string, string> done) { Load(Card, "--cards", done); }
        public static void Setup(Action<Setup, string, string> done) { Load(Card, "--config", done); }
        public static void Connection(Action<ConnectionState, string, string> done) { Load(Card, "--connection", done); }
        public static void Folders(Action<Folders, string, string> done) { Load(Card, "--folders", done); }
        public static void Overview(Action<Overview, string, string> done) { Load(Sync, "--status-json", done); }

        public static void Save(Dictionary<string, object> settings, Action<string> done)
        {
            Run(Card, new[] { "--settings" }, Json.Write(settings), null, result => done(result.Error));
        }
    }
}
