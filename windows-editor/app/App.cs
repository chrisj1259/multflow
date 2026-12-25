// Main, the shared state every screen reads, and the tray icon. The twin of mac/multflow.swift.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Threading;
using D = System.Drawing;
using WF = System.Windows.Forms;

namespace Multflow
{
    public class Copying
    {
        public string Path, Name, Icon, File = "";
        public double Done, Total;  // bytes
        public int Percent { get { return Total > 0 ? (int)Math.Min(100, Math.Max(0, Done / Total * 100)) : 0; } }
    }

    public class Notice
    {
        public string Title, Text;
        public Notice(string title, string text) { Title = title; Text = text; }
    }

    /// The one Cache or Finish in progress. Kept here so closing the window never loses its result.
    public class ProjectFlow
    {
        public enum Stage { Busy, Confirm, Done, Failed }
        public string Path, Name;
        public Stage State;
        public string Title, Text;   // Busy: Text. Done and Failed: Title and Text.
        public long Files, Bytes;    // Confirm
    }

    public class AppState
    {
        public Snapshot Data;
        public Upload Upload = new Upload();
        public Overview Overview;
        public string OverviewError, ScanError;
        public Copying Copying;
        public Notice Notice;
        public ProjectFlow Flow;
        public bool? Configured;  // null: not asked yet, or the script could not say
        public Stranger Stranger;

        /// Something on screen changed. Progress: only the copy numbers did.
        public event Action Changed, Progress;
        public Preferences Preferences { get { return Data != null && Data.settings != null ? Data.settings : new Preferences(); } }
        /// True while quitting would break something.
        public bool Busy { get { return importer != null || (Flow != null && Flow.State == ProjectFlow.Stage.Busy); } }

        // The tray sets these; sample data leaves them empty.
        public Action ShowPanel = delegate { }, ShowProjects = delegate { }, ShowSettings = delegate { }, Quit = delegate { };
        public Action<string> OpenImport = delegate { };          // card path
        public Func<bool> Choosing = () => false;                // an Import window is on screen
        public Action<string, string> Notify = delegate { };      // text, card path or null
        public Func<bool> Watching = () => false;                 // is the Projects window on screen
        public Action Connected = delegate { };                   // the Connection page saved

        /// The storage computer has not sent its first file list yet.
        public bool Waiting;
        public void Raise() { if (Changed != null) Changed(); }

        public string TaskError;
        bool askingTask;

        /// Without the background task nothing syncs, and nothing else would say so. Only an installed app has one.
        public void CheckTask()
        {
            if (askingTask || !Directory.Exists(Path.Combine(Paths.AppDir, "python"))) return;
            askingTask = true;
            var ui = Dispatcher.CurrentDispatcher;
            ThreadPool.QueueUserWorkItem(delegate
            {
                string problem = null;
                try
                {
                    var start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "schtasks.exe"), "/Query /TN \"multflow sync\" /XML")
                    { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true };
                    using (var process = Process.Start(start))
                    {
                        process.ErrorDataReceived += delegate { };
                        process.BeginErrorReadLine();
                        var xml = process.StandardOutput.ReadToEnd();
                        process.WaitForExit();
                        if (process.ExitCode != 0 || xml.Contains("<Enabled>false</Enabled>"))
                            problem = "The background sync is not set up. Run the multflow installer again.";
                    }
                }
                catch (Exception e) { Paths.Write("task: " + e.Message); }
                ui.BeginInvoke(new Action(() =>
                {
                    askingTask = false;
                    if (problem == TaskError) return;
                    TaskError = problem;
                    Raise();
                }));
            });
        }

        public List<string> Problems()
        {
            var all = Overview == null ? new List<string>() : new List<string>(Overview.problems);
            if (OverviewError != null) all.Add(OverviewError);
            if (ScanError != null) all.Add(ScanError);
            if (TaskError != null) all.Add(TaskError);
            return all;
        }

        // ---- Scanning

        bool scanning, scanAgain, loading, loadAgain, uploading;
        string cardsRaw, overviewRaw;
        DispatcherTimer uploadTimer;
        HashSet<string> announced = new HashSet<string>();

        public void Scan()
        {
            if (Configured == false) return;
            if (scanning) { scanAgain = true; return; }
            scanning = true;
            Script.Cards((data, error, raw) =>
            {
                scanning = false;
                var changed = error != ScanError || raw != cardsRaw;
                ScanError = error;
                if (error != null) Paths.Write("cards: " + error);
                if (data != null && changed) { cardsRaw = raw; Apply(data); }
                if (changed) Raise();
                if (scanAgain) { scanAgain = false; Scan(); }
            });
        }

        void Apply(Snapshot data)
        {
            var first = Data == null;
            Data = data;
            // Two cards can report the same id.
            Func<Card, string> key = c => c.path + "\n" + c.id;
            var fresh = data.cards.Where(c => !announced.Contains(key(c))).ToList();
            announced = new HashSet<string>(data.cards.Select(key));
            SetUpload(data.upload ?? new Upload());
            var action = Preferences.card_action;
            // A card that is already in at launch is only announced, never opened.
            var opened = action == "import" && !first && importer == null && !Choosing() && fresh.Count > 0 ? fresh[0].path : null;
            if (action != "none")
                foreach (var card in fresh.Where(c => c.path != opened))
                    Notify(card.name + " connected: " + card.Summary(), card.path);
            if (opened != null) OpenImport(opened);
        }

        void SetUpload(Upload value)
        {
            // What was uploading is stored now, so the cards' "new" counts have changed.
            if (Upload.files > 0 && value.files == 0) Scan();
            var changed = value.files != Upload.files || value.bytes != Upload.bytes;
            Upload = value;
            if (value.files == 0) { if (uploadTimer != null) uploadTimer.Stop(); uploadTimer = null; }
            else if (uploadTimer == null) uploadTimer = Every(10, () =>
            {
                if (uploading) return;
                uploading = true;
                Script.Run(Script.Card, new[] { "--upload" }, null, null, result =>
                {
                    uploading = false;
                    if (result.Status != 0) return;
                    try { SetUpload(Json.Parse<Upload>(result.Out)); }
                    catch (ArgumentException) { }
                }, 60);
            });
            if (changed) Raise();
        }

        /// Runs in the background (it may ask the storage computer); the views keep showing the last answer.
        public void RefreshOverview()
        {
            if (Configured == false) return;
            Script.Connection((state, error, raw) =>
            {
                if (state == null) return;
                var before = Stranger == null ? null : Stranger.id;
                Stranger = state.stranger;
                if (before != (Stranger == null ? null : Stranger.id)) Raise();
            });
            if (loading) { loadAgain = true; return; }
            loading = true;
            Script.Overview((overview, error, raw) =>
            {
                loading = false;
                var changed = error != OverviewError || (overview != null && raw != overviewRaw);
                if (overview != null) { Overview = overview; overviewRaw = raw; }
                OverviewError = error;
                if (changed) Raise();
                if (loadAgain) { loadAgain = false; RefreshOverview(); }
            });
        }

        public static DispatcherTimer Every(double seconds, Action work)
        {
            var timer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(seconds) };
            timer.Tick += delegate { work(); };
            timer.Start();
            return timer;
        }

        public static void After(double seconds, Action work)
        {
            DispatcherTimer timer = null;
            timer = Every(seconds, () => { timer.Stop(); work(); });
        }

        // ---- Import

        Process importer;
        bool cancelled;

        /// request: the JSON for --import. started: the first line arrived, close the window.
        /// failed: it ended before starting; when null or when it had started, the panel shows a notice.
        public void StartImport(Card card, string request, Action started, Action<string> failed)
        {
            if (importer != null) return;
            var begun = false;
            ImportLine last = null;
            cancelled = false;
            var written = requested = new ManualResetEvent(false);
            Copying = new Copying { Path = card.path, Name = card.name, Icon = card.icon };
            Notice = null;
            importer = Script.Run(Script.Card, new[] { "--import" }, request, line =>
            {
                ImportLine step;
                try { step = Json.Parse<ImportLine>(line); }
                catch (ArgumentException) { return; }
                if (step == null) return;
                if (step.result != null) last = step;
                if (Copying != null && step.done != null && step.total > 0)
                {
                    Copying.Done = step.done.Value;
                    Copying.Total = step.total.Value;
                    Copying.File = step.file ?? "";
                    if (Progress != null) Progress();
                }
                if (!begun) { begun = true; if (started != null) started(); }
            }, result =>
            {
                importer = null;
                Copying = null;
                if (last != null && result.Status == 0) Notify(last.result, null);
                else if (!cancelled)
                {
                    var error = result.Error ?? "The import ended without a result.";
                    Paths.Write("import: " + error);
                    if (!begun && failed != null) failed(error);
                    else
                    {
                        Notice = new Notice("Import stopped", error);
                        Notify("Import failed: " + error, null);
                    }
                }
                Raise();
                Scan();
            }, 0, true, written);
            Raise();
        }

        ManualResetEvent requested;

        public void CancelImport()
        {
            var process = importer;
            if (process == null) return;
            cancelled = true;
            // Windows has no SIGTERM: card-import.py stops cleanly on this line. An import is never killed.
            var written = requested;
            ThreadPool.QueueUserWorkItem(delegate
            {
                try
                {
                    written.WaitOne();  // a line ahead of the request would spoil it
                    var line = System.Text.Encoding.ASCII.GetBytes("cancel\n");
                    process.StandardInput.BaseStream.Write(line, 0, line.Length);
                    process.StandardInput.BaseStream.Flush();
                }
                catch (IOException) { }
                catch (InvalidOperationException) { }  // already gone
            });
        }

        // ---- Eject

        public void Eject(Card card)
        {
            if (Copying != null && Copying.Path == card.path) return;
            var request = Json.Write(new Dictionary<string, string> { { "path", card.path }, { "id", card.id } });
            Script.Run(Script.Card, new[] { "--eject" }, request, null, result =>
            {
                if (result.Error == null) { Scan(); return; }
                Notice = new Notice("Could not eject", result.Error);
                Raise();
                ShowPanel();
            });
        }

        // ---- Cache and Finish

        public void Cache(Overview.Project project)
        {
            if (Flow != null) return;
            Flow = new ProjectFlow { Path = project.path, Name = project.name, State = ProjectFlow.Stage.Busy, Text = "Asking to cache " + project.name + "\u2026" };
            RunFlow(new[] { "--resume", project.path }, "Could not cache " + project.name, output => Done("Caching " + project.name, output), 0);
        }

        public void Finish(Overview.Project project)
        {
            if (Flow != null || Stranger != null) return;
            Flow = new ProjectFlow { Path = project.path, Name = project.name, State = ProjectFlow.Stage.Busy, Text = "Checking " + project.name + "\u2026" };
            RunFlow(new[] { "--size-json", project.path }, "Could not check " + project.name, output =>
            {
                Upload size = null;
                try { size = Json.Parse<Upload>(output); }
                catch (ArgumentException) { }
                if (size == null) { Failed("Could not check " + project.name, "multflow could not read its own answer. Install it again."); return; }
                Flow.State = ProjectFlow.Stage.Confirm;
                Flow.Files = size.files;
                Flow.Bytes = size.bytes;
            }, 300);
        }

        public void ConfirmFinish()
        {
            // An import may have started since the dialog opened.
            if (Copying != null || Stranger != null || Flow == null || Flow.State != ProjectFlow.Stage.Confirm) return;
            var flow = Flow;
            flow.State = ProjectFlow.Stage.Busy;
            flow.Text = "Checking every file against the storage computer. This can take a few minutes.";
            RunFlow(new[] { "--finish", flow.Path, flow.Files.ToString(CultureInfo.InvariantCulture), flow.Bytes.ToString(CultureInfo.InvariantCulture) }, "Could not finish " + flow.Name, output =>
            {
                var cleared = System.Text.RegularExpressions.Regex.Match(output, @"Cleared ([\d.]+) GB");
                Done(flow.Name + " is finished", cleared.Success
                    ? cleared.Groups[1].Value + " GB freed. Choose Cache any time to bring the full-size files back." : output);
            }, 0);
        }

        public void EndFlow() { Flow = null; Raise(); }

        void Done(string title, string text) { Flow.State = ProjectFlow.Stage.Done; Flow.Title = title; Flow.Text = text; }
        void Failed(string title, string text) { Flow.State = ProjectFlow.Stage.Failed; Flow.Title = title; Flow.Text = text; }

        void RunFlow(string[] args, string failure, Action<string> then, int timeout)
        {
            Raise();
            Script.Run(Script.Sync, args, null, null, result =>
            {
                if (result.Error != null) Failed(failure, result.Error);
                else then(result.Out.Trim());
                // Nothing on screen: say how it ended.
                if (!Watching() && (Flow.State == ProjectFlow.Stage.Done || Flow.State == ProjectFlow.Stage.Failed))
                    Notify(Flow.Title + ". Open Projects for details.", null);
                Raise();
                RefreshOverview();
                Scan();
            }, timeout);
        }

        public void DismissNotice() { Notice = null; Raise(); }

        public void UseLibrary()
        {
            if (Stranger == null) return;
            Script.Run(Script.Card, new[] { "--accept-library" }, Json.Write(new Dictionary<string, string> { { "library", Stranger.id } }), null, result =>
            {
                if (result.Error != null) { Notice = new Notice("The library was not changed", result.Error); Raise(); ShowPanel(); return; }
                Stranger = null;
                Raise();
                Scan();
                RefreshOverview();
            });
        }
    }

    // ---- The running app

    class Tray
    {
        readonly Application application;
        readonly AppState state = new AppState();
        readonly WF.NotifyIcon icon = new WF.NotifyIcon();
        readonly D.Icon plain;
        D.Icon badged;
        string badge;
        readonly HwndSource hidden;
        PanelWindow panel;
        DateTime panelClosed;
        ProjectsWindow projects;
        SettingsWindow settings;
        ImportWindow import;
        Window folderCheck;
        DispatcherTimer overviewTimer, folderTimer;
        readonly List<DispatcherTimer> scanTimers = new List<DispatcherTimer>();
        string balloonCard;
        bool checking;

        [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
        [DllImport("user32.dll")] static extern bool DestroyIcon(IntPtr icon);

        public Tray(Application application)
        {
            this.application = application;
            // A hidden top-level window: it receives drive arrivals and owns the menu's focus.
            var parameters = new HwndSourceParameters("multflow-events") { WindowStyle = unchecked((int)0x80000000), Width = 0, Height = 0 };
            hidden = new HwndSource(parameters);
            hidden.AddHook(Messages);

            var file = Path.Combine(Paths.AppDir, "multflow.ico");
            plain = File.Exists(file) ? new D.Icon(file, WF.SystemInformation.SmallIconSize)
                : D.Icon.ExtractAssociatedIcon(System.Reflection.Assembly.GetExecutingAssembly().Location);
            icon.Icon = plain;
            icon.Text = "multflow";
            icon.Visible = true;
            icon.MouseUp += (s, e) =>
            {
                if (e.Button == WF.MouseButtons.Left) Toggle(WF.Cursor.Position);
                else if (e.Button == WF.MouseButtons.Right) Menu();
            };
            icon.BalloonTipClicked += delegate
            {
                if (balloonCard != null) OpenImport(balloonCard);
                else if (state.Flow != null) ShowProjects();
                else ShowPanel(null);
            };

            state.ShowPanel = () => ShowPanel(null);
            state.ShowProjects = ShowProjects;
            state.ShowSettings = ShowSettings;
            state.OpenImport = OpenImport;
            state.Choosing = () => import != null && import.IsVisible;
            state.Quit = Quit;
            state.Watching = () => projects != null && projects.IsVisible;
            state.Connected = Connected;
            state.Notify = (text, card) =>
            {
                balloonCard = card;
                icon.Visible = true;
                icon.ShowBalloonTip(8000, "multflow", text.Length > 250 ? text.Substring(0, 250) : text, WF.ToolTipIcon.None);
            };
            state.Changed += () => { if (panel != null) panel.View.Rebuild(); Refresh(); };
            state.Progress += () => { if (panel != null) panel.View.UpdateCopy(); Refresh(); };
        }

        public void Start(bool open)
        {
            Updates.Start(state);
            state.CheckTask();
            Connect(open);
        }

        void Connect(bool open)
        {
            Script.Connection((connection, error, raw) =>
            {
                if (connection != null) { state.Configured = connection.configured; state.Stranger = connection.stranger; }
                if (error != null) { Paths.Write("connection: " + error); state.ScanError = error; }
                state.Raise();
                if (state.Configured == false) ShowSettings();  // once per launch: nothing works before this
                else
                {
                    state.RefreshOverview();
                    state.Scan();
                    CheckFolders(true);
                    if (open) ShowPanel(null);
                }
                // The script could not say: ask again instead of staying dead.
                if (connection == null && state.Configured == null)
                {
                    var retry = new DispatcherTimer { Interval = TimeSpan.FromSeconds(30) };
                    retry.Tick += delegate { retry.Stop(); Connect(false); };
                    retry.Start();
                }
            });
        }

        // Drive arrived or left.
        IntPtr Messages(IntPtr window, int message, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            var change = wParam.ToInt64();
            if (message == 0x0219 && (change == 0x8000 || change == 0x8004 || change == 0x0007))
            {
                foreach (var old in scanTimers) old.Stop();
                scanTimers.Clear();
                foreach (var seconds in change == 0x8004 ? new[] { 1 } : new[] { 1, 4 })
                {
                    DispatcherTimer timer = null;
                    timer = AppState.Every(seconds, () => { timer.Stop(); state.Scan(); });
                    scanTimers.Add(timer);
                }
            }
            return IntPtr.Zero;
        }

        void Refresh()
        {
            var kind = state.Notice != null ? "error" : state.Copying != null || state.Upload.files > 0 ? "moving" : null;
            var text = state.Notice != null ? "multflow: " + state.Notice.Title
                : state.Copying != null ? "multflow: copying " + state.Copying.Percent + "%"
                : state.Upload.files > 0 ? "multflow: uploading" : "multflow";
            icon.Text = text.Length > 63 ? text.Substring(0, 63) : text;
            if (kind != badge)
            {
                badge = kind;
                var old = badged;
                badged = null;
                if (kind != null) badged = Badge(kind == "error" ? D.Color.FromArgb(255, 129, 120) : D.Color.FromArgb(77, 159, 255));
                icon.Icon = badged ?? plain;
                if (old != null) { DestroyIcon(old.Handle); old.Dispose(); }
            }
            var data = state.Data;
            icon.Visible = state.Preferences.menu_icon == "always" || (data != null && data.cards.Count > 0)
                || (data != null && data.unreadable != null && data.unreadable.Count > 0) || state.Configured == false
                || kind != null || state.Busy || panel != null
                || (projects != null && projects.IsVisible) || (settings != null && settings.IsVisible) || (import != null && import.IsVisible);
        }

        D.Icon Badge(D.Color color)
        {
            using (var bitmap = plain.ToBitmap())
            {
                using (var g = D.Graphics.FromImage(bitmap))
                using (var brush = new D.SolidBrush(color))
                {
                    g.SmoothingMode = D.Drawing2D.SmoothingMode.AntiAlias;
                    var size = bitmap.Width * 0.5f;
                    g.FillEllipse(brush, bitmap.Width - size, bitmap.Height - size, size - 1, size - 1);
                }
                return D.Icon.FromHandle(bitmap.GetHicon());
            }
        }

        void Toggle(D.Point cursor)
        {
            if (panel != null) panel.Dismiss();
            // The click that takes focus away has just closed it: do not open it again.
            else if ((DateTime.UtcNow - panelClosed).TotalMilliseconds > 300) ShowPanel(cursor);
        }

        void ShowPanel(D.Point? cursor)
        {
            if (panel != null) { panel.Activate(); return; }
            var made = new PanelWindow(state, cursor);
            made.Closed += delegate
            {
                panel = null;
                panelClosed = DateTime.UtcNow;
                if (state.Notice != null) { state.Notice = null; }  // it was on screen
                Refresh();
            };
            panel = made;
            made.Show();
            state.CheckTask();
            Watch();
            Refresh();
        }

        /// Every 10 seconds while something on screen shows projects.
        void Watch()
        {
            state.RefreshOverview();
            if (overviewTimer != null) return;
            overviewTimer = AppState.Every(10, () =>
            {
                if (panel != null || state.Watching()) { state.RefreshOverview(); return; }
                overviewTimer.Stop();
                overviewTimer = null;
            });
        }

        static void Front(Window window)
        {
            window.Show();
            if (window.WindowState == WindowState.Minimized) window.WindowState = WindowState.Normal;
            window.Activate();
        }

        void ClosePanel() { if (panel != null) panel.Dismiss(); }

        void ShowProjects()
        {
            if (state.Configured == false) { ShowSettings(); return; }
            ClosePanel();
            if (projects == null)
            {
                projects = new ProjectsWindow(state);
                // A closed window forgets its dialog, but never a script that is still running.
                projects.Closed += delegate
                {
                    projects = null;
                    if (state.Flow != null && state.Flow.State != ProjectFlow.Stage.Busy) state.EndFlow();
                    Refresh();
                };
            }
            Front(projects);
            Watch();
        }

        void ShowSettings()
        {
            ClosePanel();
            if (settings == null)
            {
                settings = new SettingsWindow(state, state.Configured == false ? "connection" : null);
                settings.Closed += delegate
                {
                    settings = null;
                    Connected();
                    Refresh();
                };
            }
            Front(settings);
        }

        /// Settings may have changed the connection.
        void Connected()
        {
            Script.Connection((c, e, raw) =>
            {
                if (c == null) return;
                var fresh = state.Configured != true && c.configured;
                state.Configured = c.configured;
                state.Stranger = c.stranger;
                state.Raise();
                state.Scan();
                state.RefreshOverview();
                if (fresh) CheckFolders(false);
            });
        }

        void OpenImport(string path)
        {
            if (state.Copying != null || state.Data == null) return;
            var card = state.Data.cards.FirstOrDefault(c => c.path == path);
            if (card == null) return;
            ClosePanel();
            if (import != null) import.Close();
            var made = new ImportWindow(state, card);
            made.Closed += delegate { if (import == made) import = null; Refresh(); };
            import = made;
            Front(made);
        }

        /// Asks which folders are projects, at every launch until it is answered: a new setup files nothing before that.
        void CheckFolders(bool launch)
        {
            if (folderTimer != null) folderTimer.Stop();
            folderTimer = null;
            if (folderCheck != null || checking) return;
            checking = true;
            Script.Folders((found, error, raw) =>
            {
                checking = false;
                state.Waiting = found != null && found.ready == false;
                state.Raise();
                if (error != null) Paths.Write("folders: " + error);
                // After an error too: nothing else would ask again until the next start.
                if (found == null || found.ready == false)
                {
                    // Ask until the storage computer's first list is here.
                    folderTimer = AppState.Every(launch ? 15 : 3, () => CheckFolders(launch));
                    return;
                }
                if (found.folders == null || found.folders.Count == 0 || folderCheck != null) return;
                folderCheck = new FolderCheckWindow(state, found);
                folderCheck.Closed += delegate { folderCheck = null; state.Scan(); state.RefreshOverview(); };
                Front(folderCheck);
            });
        }

        void Menu()
        {
            var menu = new ContextMenu { Placement = System.Windows.Controls.Primitives.PlacementMode.MousePoint };
            Action<string, Action> add = (title, work) =>
            {
                var item = new MenuItem { Header = title };
                item.Click += delegate { work(); };
                menu.Items.Add(item);
            };
            add("Open", () => ShowPanel(null));
            add("Projects", ShowProjects);
            add("Settings", ShowSettings);
            add("Open log", () =>
            {
                var log = File.Exists(Paths.Log) ? Paths.Log : Paths.AppLog;
                if (File.Exists(log)) Process.Start("notepad.exe", "\"" + log + "\"");
                else state.Notify("There is no log yet.", null);
            });
            add("Check for updates", () => Updates.Check(state));
            var automatic = new MenuItem { Header = "Install updates automatically", IsCheckable = true, IsChecked = Updates.Automatic };
            automatic.Click += delegate { Updates.Automatic = automatic.IsChecked; };
            menu.Items.Add(automatic);
            add("Quit", Quit);
            // Without the foreground a click elsewhere would not close the menu.
            SetForegroundWindow(hidden.Handle);
            menu.IsOpen = true;
        }

        public void Quit()
        {
            if (state.Busy)
            {
                state.Notify("multflow is still working. Quit again when the import or project is done.", null);
                return;
            }
            var unsaved = application.Windows.OfType<SettingsWindow>().FirstOrDefault(w => w.Unsaved);
            if (unsaved != null)
            {
                ClosePanel();
                var answer = SettingsWindow.AskUnsaved();
                if (answer == null) return;
                if (answer == true) { unsaved.SaveThen(Quit); return; }  // a refusal keeps the app open and shows why
                unsaved.Discard();
            }
            // A window may refuse to close (a save running).
            foreach (var window in application.Windows.Cast<Window>().ToList())
            {
                if (window is PanelWindow) { ((PanelWindow)window).Dismiss(); continue; }
                var closed = false;
                window.Closed += delegate { closed = true; };
                var shown = window.IsVisible;
                window.Close();
                if (shown && !closed) return;
            }
            ShutdownWhenSaved();
        }

        bool leaving;

        /// A settings save still running gets 10 s, like the Mac.
        void ShutdownWhenSaved()
        {
            if (leaving) return;
            leaving = true;
            var clock = System.Diagnostics.Stopwatch.StartNew();
            var wait = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(100) };
            wait.Tick += delegate
            {
                if (SettingsWindow.Pending > 0 && clock.Elapsed.TotalSeconds < 10) return;
                wait.Stop();
                application.Shutdown();
            };
            wait.Start();
        }

        /// --quit: the installer's request. Nothing is asked, but a copy or a project is never cut off.
        public void Leave()
        {
            if (state.Busy) return;
            // Closing Settings saves a half-typed field. Shutdown closes the rest; their refusals no longer count.
            foreach (var window in application.Windows.OfType<SettingsWindow>().ToList()) { window.Discard(); window.Close(); }  // never asks
            ShutdownWhenSaved();
        }

        public void Dispose()
        {
            icon.Visible = false;
            icon.Dispose();
            hidden.Dispose();
        }

        public void Open() { ShowPanel(null); }

        public void Notes() { Program.ShowNotes(state); }
    }

    static class Program
    {
        [DllImport("user32.dll")] static extern bool AllowSetForegroundWindow(int process);

        const string Instance = @"Local\multflow-app", ShowEvent = @"Local\multflow-show",
            QuitEvent = @"Local\multflow-quit", NoteEvent = @"Local\multflow-note";

        static string Notes { get { return Path.Combine(Paths.Data, "notes"); } }

        // One file per note, so two senders never collide. The text is only ever shown.
        static void LeaveNote(string text)
        {
            try
            {
                Directory.CreateDirectory(Notes);
                var file = Path.Combine(Notes, Guid.NewGuid().ToString("N"));
                File.WriteAllText(file + ".part", text.Length > 250 ? text.Substring(0, 250) : text);
                File.Move(file + ".part", file + ".txt");
            }
            catch (Exception e) { Paths.Write("note: " + e.Message); }
        }

        internal static void ShowNotes(AppState state)
        {
            try
            {
                if (!Directory.Exists(Notes)) return;
                foreach (var file in Directory.GetFiles(Notes, "*.txt"))
                {
                    var fresh = File.GetLastWriteTimeUtc(file) > DateTime.UtcNow.AddMinutes(-10);
                    var text = File.ReadAllText(file);
                    File.Delete(file);
                    if (fresh && text.Length > 0) state.Notify(text, null);
                }
            }
            catch (Exception e) { Paths.Write("note: " + e.Message); }
        }

        // 0: it ended or none was running. 1: busy, or still there after 30 s.
        static int AskToQuit()
        {
            Mutex running;
            if (!Mutex.TryOpenExisting(Instance, out running)) return 0;
            using (running)
            {
                EventWaitHandle quit;
                var clock = Stopwatch.StartNew();
                while (clock.Elapsed.TotalSeconds < 30)
                {
                    if (EventWaitHandle.TryOpenExisting(QuitEvent, out quit)) using (quit) quit.Set();
                    try
                    {
                        if (running.WaitOne(1000)) { running.ReleaseMutex(); return 0; }
                    }
                    catch (AbandonedMutexException) { running.ReleaseMutex(); return 0; }
                }
                return 1;
            }
        }

        /// multflow.exe [--background | --quit | --note <text> | --snapshot <folder>]. --background: started at sign-in, show nothing.
        [STAThread]
        static int Main(string[] args)
        {
            if (args.Length == 2 && args[0] == "--snapshot") return Screens.Draw(args[1]);
            if (args.Length == 1 && args[0] == "--quit") return AskToQuit();
            var noting = args.Length == 2 && args[0] == "--note";
            if (noting) LeaveNote(args[1]);

            bool first;
            using (var mutex = new Mutex(true, Instance, out first))
            using (var show = new EventWaitHandle(false, EventResetMode.AutoReset, ShowEvent))
            using (var quit = new EventWaitHandle(false, EventResetMode.AutoReset, QuitEvent))
            using (var note = new EventWaitHandle(false, EventResetMode.AutoReset, NoteEvent))
            {
                if (!first)
                {
                    if (noting) { note.Set(); return 0; }
                    AllowSetForegroundWindow(-1);
                    show.Set();
                    return 0;
                }
                quit.Reset();
                var application = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
                Script.Ui = application.Dispatcher;
                AppDomain.CurrentDomain.UnhandledException += (s, e) => Paths.Write("crash: " + e.ExceptionObject);
                application.DispatcherUnhandledException += (s, e) => { Paths.Write("error: " + e.Exception); e.Handled = true; };
                Theme.Init(application);
                var tray = new Tray(application);
                var waiting = ThreadPool.RegisterWaitForSingleObject(show,
                    delegate { application.Dispatcher.BeginInvoke(new Action(tray.Open)); }, null, -1, false);
                // A busy app ignores this; --quit keeps asking until its time is up.
                var quitting = ThreadPool.RegisterWaitForSingleObject(quit,
                    delegate { application.Dispatcher.BeginInvoke(new Action(tray.Leave)); }, null, -1, false);
                var noted = ThreadPool.RegisterWaitForSingleObject(note,
                    delegate { application.Dispatcher.BeginInvoke(new Action(tray.Notes)); }, null, -1, false);
                tray.Start(!noting && !args.Contains("--background"));
                tray.Notes();
                Paths.Write("started");
                application.Run();
                waiting.Unregister(null);
                quitting.Unregister(null);
                noted.Unregister(null);
                tray.Dispose();
                Paths.Write("quit");
                return 0;
            }
        }
    }
}
