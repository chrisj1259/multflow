// The Connection page and the folder check (mac/Connection.swift).
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Shapes;

namespace Multflow
{
    /// Unlike the other pages this one saves only when asked.
    public class ConnectionPage : UserControl
    {
        static readonly string[][] Titles = {
            new[] { "reach", "Reach" }, new[] { "login", "Log in" }, new[] { "tools", "Tools" },
            new[] { "folder", "Media folder" }, new[] { "share", "Shared folder" }, new[] { "proxies", "Proxy maker" } };

        class Step
        {
            public string Id, Title, Mark = "Waiting", Message, Command;
        }

        public event Action<ConnectionState> StateRead;
        public event Action Saved;

        readonly AppState app;
        readonly Dictionary<string, TextBox> fields = new Dictionary<string, TextBox>();
        ConnectionState state;
        Connection stored = new Connection();
        List<Step> steps = new List<Step>();
        string loadError, error;
        bool testing, saving, filling;
        Process process;
        int attempt;
        StackPanel results;
        Button save, test;  // kept: a rebuilt button loses the keyboard
        TextBlock note;
        ScrollViewer scroll;

        public ConnectionPage(AppState app) : this(app, true) { }

        ConnectionPage(AppState app, bool live)
        {
            this.app = app;
            Action changed = Note;
            Loaded += delegate { app.Changed -= changed; app.Changed += changed; Note(); };
            Unloaded += delegate { app.Changed -= changed; };
            Draw();
            if (live) Load();
        }

        /// Made-up data for pictures: "empty", "saved", "testing", "failed", "connected", "locked" or "stranger". Runs no script.
        internal static ConnectionPage Sample(AppState app, string kind)
        {
            var page = new ConnectionPage(app, false);
            var empty = kind == "empty";
            var done = kind == "connected" || kind == "locked" || kind == "stranger";
            var saved = new ConnectionState
            {
                configured = done, locked = kind == "locked", host = empty ? "" : "editpc", login = "",
                address = empty ? "" : "100.64.0.10", root = empty ? "" : "D:/Media", share = empty ? "" : "Media", user = empty ? "" : "editor",
                stranger = kind == "stranger" ? new Stranger { id = "sample", message = "The storage computer now holds a different library than the one this PC follows." } : null
            };
            page.Apply(saved);
            if (kind != "testing" && kind != "failed") return page;
            page.steps = Titles.Select(t => new Step { Id = t[0], Title = t[1], Mark = "OK" }).ToList();
            if (kind == "testing")
            {
                page.testing = true;
                for (var i = 2; i < 6; i++) page.steps[i].Mark = i == 2 ? "Running" : "Waiting";
            }
            else
            {
                page.steps[4].Mark = "Failed";
                page.steps[4].Message = @"Windows could not open \\studio-pc.local\Media. Run the command below in PowerShell to save the password for the shared folder, then test again.";
                page.steps[4].Command = "cmdkey /add:studio-pc.local /user:editor /pass";
                page.steps[5].Mark = "Waiting";
            }
            page.Update();
            return page;
        }

        internal void ScrollToEnd() { if (scroll != null) scroll.ScrollToEnd(); }

        // ---- Data

        Connection Draft
        {
            get
            {
                return new Connection
                {
                    host = Text("host"), login = Text("login"), address = Text("address"),
                    root = Text("root"), share = Text("share"), user = Text("user")
                };
            }
        }

        string Text(string key) { return fields.ContainsKey(key) ? fields[key].Text : ""; }
        bool Changed { get { return Json.Write(Draft) != Json.Write(stored); } }
        bool Complete { get { var d = Draft; return new[] { d.host, d.address, d.root, d.share, d.user }.All(v => v.Length > 0); } }

        void Load()
        {
            loadError = null;
            Script.Connection((found, failed, raw) =>
            {
                if (found != null) Apply(found);
                else { loadError = failed ?? "The connection could not be read."; if (state == null) Draw(); }
            });
        }

        void Apply(ConnectionState found)
        {
            var typed = state != null && Changed ? Draft : null;  // typed since the last save: keep it
            state = found;
            stored = new Connection
            {
                host = found.host ?? "", login = found.login ?? "", address = found.address ?? "",
                root = found.root ?? "", share = found.share ?? "", user = found.user ?? ""
            };
            Draw();
            var show = typed ?? stored;
            filling = true;
            fields["host"].Text = show.host; fields["login"].Text = show.login; fields["address"].Text = show.address;
            fields["root"].Text = show.root; fields["share"].Text = show.share; fields["user"].Text = show.user;
            filling = false;
            Update();
            if (StateRead != null) StateRead(found);
        }

        public void StopTest()
        {
            attempt++;
            try { if (process != null && !process.HasExited) process.Kill(); }
            catch (InvalidOperationException) { }
            catch (System.ComponentModel.Win32Exception) { }
            process = null;
            if (testing) { testing = false; steps.Clear(); }
        }

        void Test()
        {
            StopTest();
            error = null;
            steps = Titles.Select(t => new Step { Id = t[0], Title = t[1] }).ToList();
            steps[0].Mark = "Running";
            testing = true;
            var mine = attempt;
            process = Script.Run(Script.Card, new[] { "--test-connection" }, Json.Write(Draft), text =>
            {
                if (mine != attempt) return;
                TestLine line = null;
                try { line = Json.Parse<TestLine>(text); }
                catch (ArgumentException) { }
                catch (InvalidOperationException) { }
                if (line == null) return;
                var index = steps.FindIndex(s => s.Id == line.step);
                if (index < 0) return;
                steps[index].Mark = line.ok ? "OK" : "Failed";
                steps[index].Message = line.message;
                steps[index].Command = line.command;
                foreach (var s in steps) if (s.Mark == "Running") s.Mark = "Waiting";
                var next = steps.Skip(index + 1).FirstOrDefault(s => s.Mark == "Waiting");
                if (next != null) next.Mark = "Running";
                Update();
            }, result =>
            {
                if (mine != attempt) return;
                testing = false;
                process = null;
                foreach (var s in steps) if (s.Mark == "Running") s.Mark = "Waiting";
                // With a failed step the rest is explained; without one, every step must have answered.
                if (!steps.Any(s => s.Mark == "Failed") && (result.Error != null || steps.Any(s => s.Mark == "Waiting")))
                    error = result.Error ?? "The test did not finish. Try again.";
                Update();
            });
            Update();
        }

        public bool Saving { get { return saving; } }
        public bool Unsaved { get { return state != null && !saving && Changed; } }

        public void Save(Action done = null)
        {
            if (saving) return;
            StopTest();
            error = null;
            saving = true;
            var sending = Draft;
            SettingsWindow.Pending++;
            Update();
            Script.Run(Script.Card, new[] { "--connect" }, Json.Write(sending), null, result =>
            {
                saving = false;
                SettingsWindow.Pending--;
                if (result.Error != null) { error = result.Error; Update(); return; }
                stored = sending;
                if (Saved != null) Saved();
                app.Connected();
                Load();
                Update();
                if (done != null) done();
            });
        }

        void UseLibrary(Stranger stranger)
        {
            // Cancel is the default, so Enter never accepts.
            if (MessageBox.Show("This PC will follow the new library. Files that are only in the old one are no longer updated.",
                    "Use this library?", MessageBoxButton.OKCancel, MessageBoxImage.Warning, MessageBoxResult.Cancel) != MessageBoxResult.OK) return;
            Script.Run(Script.Card, new[] { "--accept-library" }, Json.Write(new Dictionary<string, string> { { "library", stranger.id } }), null, result =>
            {
                if (result.Error != null) { error = result.Error; Update(); }
                else { app.Connected(); Load(); }
            });
        }

        // ---- Page

        static TextBlock Words(string text, double size, Brush color, double top)
        {
            var label = Theme.Label(text, size, color, null, true);
            label.Margin = new Thickness(0, top, 0, 0);
            return label;
        }

        static UIElement Warning(string message)
        {
            var row = new DockPanel();
            var icon = Theme.Icon(Glyph.Warn, 16, Theme.Danger);
            icon.VerticalAlignment = VerticalAlignment.Top;
            icon.Margin = new Thickness(0, 1, 10, 0);
            row.Children.Add(icon);
            row.Children.Add(Words(message, 13, Theme.Danger, 0));
            return row;
        }

        void Draw()
        {
            fields.Clear();
            results = null;
            save = null;
            if (state == null)
            {
                var wait = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(32) };
                if (loadError == null) wait.Children.Add(new TextBlock { Text = "Loading\u2026", Foreground = Theme.Quiet, HorizontalAlignment = HorizontalAlignment.Center });
                else
                {
                    wait.Children.Add(new TextBlock { Text = "multflow could not read the connection.", FontWeight = FontWeights.SemiBold, HorizontalAlignment = HorizontalAlignment.Center, TextWrapping = TextWrapping.Wrap });
                    wait.Children.Add(new ScrollViewer { MaxHeight = 160, Margin = new Thickness(0, 12, 0, 12), VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Content = Words(loadError, 13, Theme.Quiet, 0) });
                    var again = Theme.Button("Try again", "secondary", () => { Load(); Draw(); });
                    again.HorizontalAlignment = HorizontalAlignment.Center;
                    wait.Children.Add(again);
                }
                Content = wait;
                return;
            }
            var page = new StackPanel { Margin = new Thickness(24, 14, 24, 16) };
            var title = Theme.Label("Connection", 18, null, FontWeights.SemiBold);
            AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level1);
            page.Children.Add(title);
            page.Children.Add(Words("The computer that keeps your media. It can be a Windows PC or a Mac.", 13, Theme.Quiet, 4));
            if (state.stranger != null)
            {
                var stranger = state.stranger;
                var use = Theme.Button("Use this library", "secondary", () => UseLibrary(stranger));
                use.HorizontalAlignment = HorizontalAlignment.Left;
                use.Margin = new Thickness(0, 10, 0, 0);
                page.Children.Add(new Border
                {
                    Background = Theme.DangerFill, CornerRadius = new CornerRadius(12), Padding = new Thickness(12), Margin = new Thickness(0, 12, 0, 0),
                    Child = Theme.Stack(Warning(stranger.message), use)
                });
            }
            if (state.problem != null) page.Children.Add(Words(state.problem, 13, Theme.Danger, 10));
            if (state.locked)
                page.Children.Add(Words("This PC already holds projects from that computer, so its name, shared folder and media folder can\u2019t change.", 12, Theme.Quiet, 8));
            var grid = new Grid { Margin = new Thickness(0, 14, 0, 0) };
            grid.ColumnDefinitions.Add(new ColumnDefinition());
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(16) });
            grid.ColumnDefinitions.Add(new ColumnDefinition());
            for (var i = 0; i < 3; i++) grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            AddField(grid, 0, 0, "host", "Storage computer", "studio-pc", "Its name, IP address or SSH name", state.locked);
            AddField(grid, 0, 2, "address", "Address", "studio-pc.local", "Where the shared folder is reached", false);
            AddField(grid, 1, 0, "login", "Login name", "Optional", "For SSH, if your SSH setup has none", false);
            AddField(grid, 1, 2, "user", "Share user", "editor", "The account for the shared folder", false);
            AddField(grid, 2, 0, "share", "Shared folder", "Media", "The share\u2019s name on that computer", state.locked);
            AddField(grid, 2, 2, "root", "Media folder on that computer", "D:/Media or /Users/you/Media", "Where your projects are kept", state.locked);
            page.Children.Add(grid);
            page.Children.Add(Words("Any address this PC can reach works: home network, Ethernet or a VPN such as Tailscale. Windows asks for the share\u2019s password and stores it itself.", 12, Theme.Quiet, 2));
            if (state.configured) page.Children.Add(Mapping());
            results = new StackPanel();
            page.Children.Add(results);
            scroll = new ScrollViewer { Content = page, Focusable = false, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
            save = Theme.Button("Save", "primary", () => Save());
            save.Margin = new Thickness(8, 0, 0, 0);
            test = Theme.Button("Test connection", "secondary", () => { if (testing) { StopTest(); Update(); } else Test(); });
            note = Theme.Label("", 13, Theme.Quiet, null, true);
            var bar = new DockPanel { Margin = new Thickness(24, 10, 24, 10) };
            save.VerticalAlignment = test.VerticalAlignment = VerticalAlignment.Center;
            DockPanel.SetDock(save, Dock.Right);
            DockPanel.SetDock(test, Dock.Right);
            bar.Children.Add(save);
            bar.Children.Add(test);
            bar.Children.Add(new ScrollViewer
            {
                MaxHeight = 48, Margin = new Thickness(0, 0, 8, 0), Content = note, Focusable = false,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto
            });
            var dock = new DockPanel();
            var footer = new Border { BorderBrush = Theme.Raised, BorderThickness = new Thickness(0, 1, 0, 0), Child = bar };
            DockPanel.SetDock(footer, Dock.Bottom);
            dock.Children.Add(footer);
            dock.Children.Add(scroll);
            Content = dock;
        }

        void AddField(Grid grid, int row, int column, string key, string title, string example, string help, bool locked)
        {
            var box = new TextBox { Tag = example, IsEnabled = !locked && !saving };
            if (locked) { box.Background = Theme.Surface; box.Foreground = Theme.Quiet; }
            AutomationProperties.SetName(box, title);
            AutomationProperties.SetHelpText(box, help);
            box.TextChanged += delegate
            {
                if (filling) return;
                StopTest();  // old results say nothing now
                steps.Clear();
                error = null;
                Update();
            };
            fields[key] = box;
            var label = Theme.Label(title, 13, null, FontWeights.Medium);
            label.Margin = new Thickness(0, 0, 0, 4);
            var cell = Theme.Stack(label, box, Words(help, 12, Theme.Quiet, 4));
            cell.Margin = new Thickness(0, 0, 0, 10);
            Grid.SetRow(cell, row);
            Grid.SetColumn(cell, column);
            grid.Children.Add(cell);
        }

        /// A command or path in a mono box with a Copy button.
        static FrameworkElement Copyable(string text, string name, string fill)
        {
            var copy = Theme.Button("Copy", "secondary", () =>
            {
                try { Clipboard.SetText(text); }
                catch (System.Runtime.InteropServices.ExternalException) { }  // another program holds the clipboard
            }, name);
            copy.VerticalAlignment = VerticalAlignment.Top;
            copy.Height = 32;
            copy.Margin = new Thickness(8, 0, 0, 0);
            DockPanel.SetDock(copy, Dock.Right);
            var box = new TextBox
            {
                Text = text, IsReadOnly = true, TextWrapping = TextWrapping.Wrap, FontFamily = Theme.Mono, FontSize = 12,
                Background = Theme.Ground, BorderBrush = Theme.Ground, Padding = new Thickness(8, 6, 8, 6)
            };
            AutomationProperties.SetName(box, fill);
            var row = new DockPanel { Margin = new Thickness(0, 8, 0, 0) };
            row.Children.Add(copy);
            row.Children.Add(box);
            return row;
        }

        /// Resolve has to be told that both computers mean the same folder.
        FrameworkElement Mapping()
        {
            var local = Paths.Farm;
            if (Environment.GetCommandLineArgs().Contains("--snapshot")) local = @"C:\Users\you\ResolveLocal";  // no real names in pictures
            var there = stored.root.StartsWith("/") ? stored.root : stored.root.Replace('/', '\\');
            var panel = Theme.Stack(
                Theme.Label("One thing to set in Resolve", 13, null, FontWeights.SemiBold),
                Words("In Resolve, Preferences > System > Media Storage, set Mapped Mount on both computers.", 12, Theme.Quiet, 2));
            foreach (var row in new[] { new[] { "This PC", local, there }, new[] { "Storage computer", there, local } })
            {
                panel.Children.Add(Words(row[0] + ": Location", 12, Theme.Quiet, 8));
                panel.Children.Add(Copyable(row[1], "Copy Location for " + row[0], "Location for " + row[0]));
                panel.Children.Add(Words("Mapped Mount", 12, Theme.Quiet, 6));
                panel.Children.Add(Copyable(row[2], "Copy Mapped Mount for " + row[0], "Mapped Mount for " + row[0]));
            }
            var card = Theme.Card(panel);
            card.Margin = new Thickness(0, 14, 0, 0);
            return card;
        }

        void Update()
        {
            if (save == null) return;
            foreach (var pair in fields)
                pair.Value.IsEnabled = !saving && !(state.locked && (pair.Key == "host" || pair.Key == "share" || pair.Key == "root"));
            var hadResults = results.Children.Count > 0;
            results.Children.Clear();
            if (steps.Count > 0)
            {
                var grid = new System.Windows.Controls.Primitives.UniformGrid { Columns = 2 };
                foreach (var step in steps) grid.Children.Add(Result(step));
                var panel = Theme.Stack(grid);
                foreach (var step in steps.Where(s => s.Mark == "Failed")) panel.Children.Add(Failure(step));
                var card = Theme.Card(panel);
                card.Margin = new Thickness(0, 14, 0, 0);
                results.Children.Add(card);
                if (!hadResults || !testing) Dispatcher.BeginInvoke(new Action(card.BringIntoView));
            }

            save.IsEnabled = Changed && !saving;
            test.Content = testing ? "Cancel test" : "Test connection";
            test.IsEnabled = testing || (Complete && !saving);
            Note();
        }

        void Note()
        {
            if (note == null) return;
            note.Text = error ?? (saving ? "Saving\u2026" : app.Waiting ? "Waiting for the list of your folders\u2026" : "");
            note.Foreground = error != null ? Theme.Danger : Theme.Quiet;
        }

        static UIElement Result(Step step)
        {
            var mark = new Grid { Width = 16, Height = 16, Margin = new Thickness(0, 0, 8, 0) };
            if (step.Mark == "OK") mark.Children.Add(Theme.Icon(Glyph.Check, 16, Theme.Text));
            else if (step.Mark == "Failed") mark.Children.Add(Theme.Icon(Glyph.Warn, 16, Theme.Danger));
            else
            {
                var ring = new Ellipse { Width = 12, Height = 12, StrokeThickness = 1.5, Stroke = Theme.Line };
                if (step.Mark == "Running")
                {
                    ring.Stroke = Theme.Accent;
                    ring.StrokeDashArray = new DoubleCollection { 5, 3 };
                    var turn = new RotateTransform();
                    ring.RenderTransform = turn;
                    ring.RenderTransformOrigin = new Point(0.5, 0.5);
                    turn.BeginAnimation(RotateTransform.AngleProperty,
                        new DoubleAnimation(0, 360, TimeSpan.FromSeconds(1)) { RepeatBehavior = RepeatBehavior.Forever });
                }
                mark.Children.Add(ring);
            }
            var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 4, 0, 4) };
            row.Children.Add(mark);
            var label = Theme.Label(step.Title, 13, step.Mark == "Failed" ? Theme.Danger : step.Mark == "Waiting" ? Theme.Quiet : Theme.Text);
            AutomationProperties.SetName(label, step.Title + ", " + step.Mark);
            row.Children.Add(label);
            return row;
        }

        UIElement Failure(Step step)
        {
            var message = string.IsNullOrEmpty(step.Message) ? step.Title + " failed." : step.Message;
            var panel = Theme.Stack(Words(message.Replace("Terminal", "PowerShell"), 13, Theme.Text, 0));
            panel.Margin = new Thickness(0, 8, 0, 0);
            if (step.Command != null) panel.Children.Add(Copyable(step.Command, "Copy the command", "Command to run in PowerShell"));
            if (step.Id == "share")
            {
                var open = Theme.Button("Sign in to the share", "secondary", SignIn);
                open.HorizontalAlignment = HorizontalAlignment.Left;
                open.Margin = new Thickness(0, 8, 0, 0);
                panel.Children.Add(open);
            }
            return panel;
        }

        /// Windows shows its own sign-in dialog and keeps the password; multflow never sees it.
        void SignIn()
        {
            var d = Draft;
            var safe = new Regex(@"^[A-Za-z0-9._\- $]+\z");
            if (!safe.IsMatch(d.address) || !safe.IsMatch(d.share))
            {
                error = "The address or shared folder holds a character that cannot be opened.";
                Update();
                return;
            }
            try { Process.Start("explorer.exe", "\"\\\\" + d.address + "\\" + d.share + "\""); }
            catch (System.ComponentModel.Win32Exception e) { error = e.Message; Update(); }
        }
    }

    /// Which folders are projects. Close it when answered or put off.
    public class FolderCheckWindow : Window
    {
        const string RadioXaml = "<ControlTemplate xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation' xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml' TargetType='RadioButton'>" +
            "<StackPanel Orientation='Horizontal' Background='Transparent' x:Name='all'><Grid Width='16' Height='16' Margin='0,0,8,0' VerticalAlignment='Center'>" +
            "<Ellipse x:Name='ring' Stroke='#4A4A52' StrokeThickness='1.5'/></Grid><ContentPresenter VerticalAlignment='Center'/></StackPanel>" +
            "<ControlTemplate.Triggers><Trigger Property='IsChecked' Value='True'><Setter TargetName='ring' Property='Stroke' Value='#F4F4F5'/><Setter TargetName='ring' Property='StrokeThickness' Value='5'/></Trigger>" +
            "<Trigger Property='IsEnabled' Value='False'><Setter TargetName='all' Property='Opacity' Value='0.4'/></Trigger></ControlTemplate.Triggers></ControlTemplate>";

        readonly List<Folders.Folder> folders;
        readonly HashSet<string> split;  // folders whose folders are each a project
        readonly StackPanel list = new StackPanel(), bottom = new StackPanel();
        readonly ControlTemplate radio = (ControlTemplate)XamlReader.Parse(RadioXaml);
        bool saving;
        string error;

        public FolderCheckWindow(AppState app, Folders found)
        {
            folders = found.folders;
            split = new HashSet<string>(folders.Where(f => (f.loose ?? 0) == 0).Select(f => f.path));
            Theme.Dialog(this, "Projects", 460, 0);
            var title = Theme.Label("Which of these are projects?", 18, null, FontWeights.SemiBold);
            AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level1);
            var subtitle = Theme.Label("These folders keep videos in folders of their own.", 13, Theme.Quiet, null, true);
            subtitle.Margin = new Thickness(0, 4, 0, 14);
            var body = Theme.Stack(title, subtitle,
                new ScrollViewer { Content = list, MaxHeight = 380, Focusable = false, VerticalScrollBarVisibility = ScrollBarVisibility.Auto }, bottom);
            body.Margin = new Thickness(20);
            ((Grid)Content).Children.Add(body);
            Draw();
        }

        internal static Folders Sample()
        {
            Func<string, long, List<Folders.Folder>, Folders.Folder> make = (path, videos, children) =>
                new Folders.Folder { path = "projects/video/" + path, videos = videos, children = children };
            var cars = make("2026/Cars", 45, new List<Folders.Folder> { make("2026/Cars/Blue coupe", 30, null), make("2026/Cars/Red wagon", 15, null) });
            cars.deep = true;
            var harbor = make("Harbor detail", 103, new List<Folders.Folder> { make("Harbor detail/broll", 99, null) });
            harbor.loose = 4;
            return new Folders { folders = new List<Folders.Folder> { make("2026", 123, new List<Folders.Folder> { make("2026/Coast drive", 78, null), cars }), harbor } };
        }

        IEnumerable<string> Projects(Folders.Folder folder)
        {
            return split.Contains(folder.path) ? (folder.children ?? new List<Folders.Folder>()).SelectMany(Projects) : new[] { folder.path };
        }

        void Confirm()
        {
            if (saving) return;
            saving = true;
            error = null;
            Draw();
            var request = new Dictionary<string, List<string>> {
                { "projects", folders.SelectMany(Projects).ToList() }, { "confirmed", folders.Select(f => f.path).ToList() } };
            SettingsWindow.Pending++;
            Script.Run(Script.Card, new[] { "--mark-projects" }, Json.Write(request), null, result =>
            {
                saving = false;
                SettingsWindow.Pending--;
                if (result.Error == null) { Close(); return; }
                error = result.Error;
                Draw();
            });
        }

        void Draw()
        {
            list.Children.Clear();
            list.IsEnabled = !saving;
            foreach (var folder in folders)
            {
                var card = Theme.Card(Theme.Stack(Heading(folder, false), Choices(folder, "This whole folder is one project", "Each folder inside is a project")));
                card.Margin = new Thickness(0, 0, 0, 8);
                list.Children.Add(card);
            }
            bottom.Children.Clear();
            if (error != null)
                bottom.Children.Add(new ScrollViewer
                {
                    MaxHeight = 72, Margin = new Thickness(0, 6, 0, 0), VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                    Content = Theme.Label(error, 13, Theme.Danger, null, true)
                });
            var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 8, 0, 0) };
            var later = Theme.Button("Later", "secondary", Close);
            later.IsCancel = true;
            var confirm = Theme.Button("Confirm", "primary", Confirm);
            confirm.IsDefault = true;
            confirm.Margin = new Thickness(8, 0, 0, 0);
            later.IsEnabled = confirm.IsEnabled = !saving;
            row.Children.Add(later);
            row.Children.Add(confirm);
            bottom.Children.Add(row);
        }

        static FrameworkElement Heading(Folders.Folder folder, bool brief)
        {
            var parts = folder.path.Split('/');
            var count = Theme.Label(Fmt.Plural(folder.videos, "video"), 12, Theme.Quiet, FontWeights.Normal);
            count.Margin = new Thickness(12, 0, 0, 0);
            DockPanel.SetDock(count, Dock.Right);
            var name = Theme.Label(brief ? parts.Last() : string.Join(" / ", parts.Skip(2)), 13, null, brief ? FontWeights.Normal : FontWeights.SemiBold);
            name.ToolTip = folder.path;
            var row = new DockPanel { Margin = new Thickness(0, 0, 0, 8) };
            row.Children.Add(count);
            row.Children.Add(name);
            return row;
        }

        /// Whole or split, and when split the folders inside, which may offer the same again.
        UIElement Choices(Folders.Folder folder, string whole, string each)
        {
            var loose = (folder.loose ?? 0) > 0;
            var group = folder.path;
            var panel = new StackPanel();
            Func<string, bool, RadioButton> choice = (text, splits) =>
            {
                var button = new RadioButton
                {
                    Content = text, GroupName = group, Template = radio, Foreground = Theme.Text,
                    IsChecked = split.Contains(folder.path) == splits, Margin = new Thickness(0, 0, 0, 8)
                };
                AutomationProperties.SetName(button, text + ", " + folder.path);
                button.FocusVisualStyle = Theme.Style("ring");
                button.Checked += delegate  // not Click: a screen reader selects without clicking
                {
                    if (!(splits ? split.Add(folder.path) : split.Remove(folder.path))) return;
                    var name = AutomationProperties.GetName(button);
                    Draw();
                    Dispatcher.BeginInvoke(new Action(() => SettingsWindow.Refocus(this, name)));  // the redraw replaced the radio
                };
                panel.Children.Add(button);
                return button;
            };
            choice(whole, false);
            choice(each, true).IsEnabled = !loose;
            if (loose)
            {
                var note = Theme.Label("Some videos are directly in this folder.", 12, Theme.Quiet, null, true);
                note.Margin = new Thickness(24, 0, 0, 0);
                panel.Children.Add(note);
            }
            if (split.Contains(folder.path))
                foreach (var child in folder.children ?? new List<Folders.Folder>())
                {
                    var inner = Theme.Stack(Heading(child, true));
                    if (child.deep == true) inner.Children.Add(Choices(child, "One project", "Each folder inside it is a project"));
                    inner.Margin = new Thickness(24, 0, 0, 0);
                    panel.Children.Add(inner);
                }
            return panel;
        }
    }
}
