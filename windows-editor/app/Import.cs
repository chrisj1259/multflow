// The Import window. The twin of mac/Import.swift.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Interop;
using System.Windows.Media;

namespace Multflow
{
    public class ImportWindow : Window
    {
        readonly AppState app;
        readonly Card card;
        readonly Snapshot data;
        readonly List<string> choices;  // recently used first
        readonly StackPanel body = new StackPanel { Margin = new Thickness(24, 8, 24, 24) };
        readonly HashSet<Shoot> ticked = new HashSet<Shoot>();
        string project = "", folderError, error, folder;
        bool isNew, all, remember, showOptions, starting, closed;
        // Rebuilt parts, so that typing and scrolling survive.
        StackPanel shootBox, projectBox, treeBox, footer;
        TextBlock errorLine;
        Button import;

        public ImportWindow(AppState app, Card card)
        {
            this.app = app;
            this.card = card;
            data = app.Data;
            // With nothing new ("Import again"), copy the latest shoot again rather than offer nothing.
            var again = card.new_count == 0 && card.count > 0;
            folder = card.folder ?? "";
            remember = !card.saved;
            showOptions = !card.saved || again;
            all = again;
            var first = again ? card.shoots.FirstOrDefault() : card.shoots.FirstOrDefault(s => s.new_count > 0);
            if (first != null) ticked.Add(first);
            var recent = Recent().Where(data.projects.Contains).ToList();
            choices = recent.Concat(data.projects.Where(p => !recent.Contains(p)).OrderBy(p => p, StringComparer.CurrentCultureIgnoreCase)).ToList();

            Theme.Dialog(this, "Import", 460, 0);
            ((Grid)Content).Children.Add(body);
            Build();
            Closed += delegate { closed = true; };
        }

        // ---- What would be copied

        bool Selectable(Shoot shoot) { return all || shoot.new_count > 0; }
        List<Shoot> Picked() { return card.shoots.Where(s => ticked.Contains(s) && Selectable(s)).ToList(); }
        long Copying() { return Picked().Sum(s => all ? s.count : s.new_count); }
        string Camera { get { return folder.Trim(); } }
        bool Finished { get { return data.finished.Any(p => string.Equals(p, project, StringComparison.OrdinalIgnoreCase)); } }
        bool Complete { get { return Picked().Count > 0 && project.Length > 0 && !Finished && Camera.Length > 0; } }

        static string Clips(long n) { return Fmt.Plural(n, "clip"); }

        /// The path under projects/video.
        static string TitleOf(string path) { return string.Join(" / ", path.Split('/').Skip(2)); }

        public void Select(string path)
        {
            project = path;
            isNew = HasNothing(path);
            folderError = null;
            // card-import.py refuses it too; say so before Import is pressed.
            error = Finished ? "This project is finished. Open Projects and choose Cache for it first, or use a new name." : null;
            ShowProject();
        }

        public void Choose(string path)
        {
            string found, message;
            ShootFolder(path, Paths.Farm, data.share, data.projects.Concat(data.finished), out found, out message);
            if (found != null) { Select(found); return; }
            project = "";  // never keep the shoot chosen before
            folderError = message;
            error = null;
            ShowProject();
        }

        /// The project a picked folder stands for: the known project holding it, or else the folder itself.
        /// Works on the text only, so the share is never touched.
        public static void ShootFolder(string path, string farm, string share, IEnumerable<string> known, out string found, out string message)
        {
            found = message = null;
            Func<string, string[]> split = p => p.Split(new[] { '/', '\\' }, StringSplitOptions.RemoveEmptyEntries);
            Func<string[], string[], bool> starts = (parts, prefix) => parts.Length >= prefix.Length
                && !prefix.Where((p, i) => !string.Equals(p, parts[i], StringComparison.OrdinalIgnoreCase)).Any();
            var chosen = split(path);
            var roots = new List<string[]> { split(farm + @"\projects\video") };
            // \\any-name-of-the-storage-computer\share\projects\video
            if (path.StartsWith(@"\\") && chosen.Length > 0 && !string.IsNullOrEmpty(share))
                roots.Add(new[] { chosen[0], share, "projects", "video" });
            foreach (var root in roots)
            {
                if (!starts(chosen, root)) continue;
                var picked = new[] { "projects", "video" }.Concat(chosen.Skip(root.Length)).ToArray();
                var projects = known.Select(split).Where(p => p.Length > 2).ToList();
                var holder = projects.Where(p => starts(picked, p)).OrderByDescending(p => p.Length).FirstOrDefault();
                if (holder != null) found = string.Join("/", holder);
                else if (picked.Length == 2 || projects.Any(p => starts(p, picked)))
                    message = "Choose or create a folder inside it for this project.";
                else found = string.Join("/", picked);
                return;
            }
            message = @"The folder must be inside ResolveLocal\projects\video, so it reaches the storage computer.";
        }

        /// Whether the import will add the new-project folders, decided as card-import.py does.
        bool HasNothing(string name)
        {
            if (data.projects.Concat(data.finished).Concat(data.filled).Any(p => string.Equals(p, name, StringComparison.OrdinalIgnoreCase)))
                return false;
            var path = Paths.Farm;
            var parts = name.Split('/');
            try
            {
                for (var i = 0; i < parts.Length; i++)
                {
                    path = Path.Combine(path, parts[i]);
                    // Attributes do not follow a link; Directory.Exists would, and waits while the storage computer is off.
                    var found = File.GetAttributes(path);
                    if ((found & FileAttributes.ReparsePoint) != 0) return i < parts.Length - 1;  // never look through a link
                    if ((found & FileAttributes.Directory) == 0) return true;
                }
                return Directory.EnumerateFileSystemEntries(path).All(e => Path.GetFileName(e).StartsWith("."));
            }
            catch (IOException) { return true; }
            catch (UnauthorizedAccessException) { return true; }
        }

        static string RecentFile { get { return Path.Combine(Paths.Data, "recent.json"); } }

        static List<string> Recent()
        {
            try { return File.Exists(RecentFile) ? Json.Parse<List<string>>(File.ReadAllText(RecentFile)) ?? new List<string>() : new List<string>(); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            catch (ArgumentException) { }
            catch (InvalidOperationException) { }
            return new List<string>();
        }

        string Request()
        {
            var recent = new[] { project }.Concat(Recent().Where(p => p != project)).Take(10).ToList();
            try { Directory.CreateDirectory(Paths.Data); File.WriteAllText(RecentFile, Json.Write(recent)); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            return Json.Write(new Dictionary<string, object>
            {
                { "path", card.path }, { "id", card.id }, { "name", card.name }, { "folder", Camera },
                { "project", project }, { "remember", remember }, { "all", all },
                { "shoots", Picked().Select(s => new[] { s.start, s.end }).ToList() }
            });
        }

        void Start()
        {
            if (!Complete || starting || app.Copying != null) return;
            SetStarting(true);
            app.StartImport(card, Request(), Close, message =>
            {
                if (closed) { app.Notice = new Notice("Import stopped", message); app.Raise(); return; }
                SetStarting(false);
                SetError(message);
            });
        }

        public void SetStarting(bool on)
        {
            starting = on;
            if (on) error = null;
            shootBox.IsEnabled = projectBox.IsEnabled = treeBox.IsEnabled = !on;
            Footer();
        }

        public void SetError(string message) { error = message; Footer(); }
        public void ShowOptions() { showOptions = true; Build(); }

        // ---- "Dec 22, 2:10 to 5:42 PM". The year shows only when it is not this one.

        public static string ShootTime(long start, long end)
        {
            var english = CultureInfo.GetCultureInfo("en-US");
            var dates = new[] { Fmt.Time(start), Fmt.Time(end) };
            var days = dates.Select(d => d.ToString(d.Year == DateTime.Now.Year ? "MMM d" : "MMM d, yyyy", english)).ToArray();
            var times = dates.Select(d => d.ToString("h:mm tt", english)).ToArray();
            if (dates[0].Date != dates[1].Date) return days[0] + ", " + times[0] + " to " + days[1] + ", " + times[1];
            if (times[0].Substring(times[0].Length - 2) == times[1].Substring(times[1].Length - 2))
                times[0] = times[0].Substring(0, times[0].Length - 3);
            return days[0] + ", " + times[0] + " to " + times[1];
        }

        // ---- The page

        static TextBlock Head(string text) { return Theme.Label(text, 13, null, FontWeights.SemiBold); }

        static TextBlock Message(string text, Brush color, double size = 13)
        {
            var block = Theme.Label(text, size, color, null, true);
            block.MaxHeight = size * 1.4 * 4;  // the buttons stay on screen
            block.TextTrimming = TextTrimming.CharacterEllipsis;
            block.ToolTip = text;
            return block;
        }

        void Build()
        {
            body.Children.Clear();
            var header = new DockPanel();
            var tile = Theme.DeviceTile(Theme.Device(card.icon), 52);
            tile.Margin = new Thickness(0, 0, 14, 0);
            DockPanel.SetDock(tile, Dock.Left);
            header.Children.Add(tile);
            var summary = card.Summary();
            if (card.new_count == 0) summary = summary.Substring(0, 1).ToUpper() + summary.Substring(1);
            var words = Theme.Stack(Theme.Label(card.name, 20, null, FontWeights.SemiBold), Theme.Label(summary, 13, Theme.Quiet, null, true));
            words.VerticalAlignment = VerticalAlignment.Center;
            header.Children.Add(words);
            body.Children.Add(header);

            shootBox = new StackPanel();
            projectBox = new StackPanel { Margin = new Thickness(0, 22, 0, 0) };
            treeBox = new StackPanel();
            body.Children.Add(shootBox);
            body.Children.Add(projectBox);
            body.Children.Add(treeBox);
            body.Children.Add(Options());
            var parts = (card.other ?? new Dictionary<string, int>()).OrderBy(p => p.Key, StringComparer.Ordinal)
                .Select(p => p.Value + " " + (p.Key.Length == 0 ? "without an extension" : p.Key)).ToList();
            if (parts.Count > 0)
            {
                var skipped = Message("Won\u2019t be copied: " + string.Join(", ", parts) + " files.", Theme.Quiet, 12);
                skipped.Margin = new Thickness(0, 14, 0, 0);
                body.Children.Add(skipped);
            }
            errorLine = Message("", Theme.Danger);
            errorLine.Margin = new Thickness(0, 12, 0, 0);
            body.Children.Add(errorLine);
            footer = new StackPanel { Margin = new Thickness(0, 20, 0, 0) };
            body.Children.Add(footer);
            Shoots();
            ShowProject();
        }

        void Shoots()
        {
            shootBox.Children.Clear();
            if (card.shoots.Count == 0) return;
            shootBox.Margin = new Thickness(0, 22, 0, 0);
            var picked = Picked();
            var every = picked.Count == card.shoots.Count(Selectable) && picked.Count > 0;
            var head = new DockPanel { LastChildFill = false };
            head.Children.Add(Head("Shoots"));
            var toggle = Theme.Button(every ? "Select none" : "Select all", "plain", () =>
            {
                var picks = Picked();
                if (picks.Count == card.shoots.Count(Selectable) && picks.Count > 0) ticked.Clear();
                else foreach (var s in card.shoots.Where(Selectable)) ticked.Add(s);
                Shoots();
                Footer();
                Tree();
            }, every ? "Untick all shoots" : "Tick all shoots");
            toggle.Foreground = Theme.Quiet;
            toggle.Padding = new Thickness(0);
            toggle.MinHeight = 18;
            DockPanel.SetDock(toggle, Dock.Right);
            head.Children.Add(toggle);
            shootBox.Children.Add(head);

            var rows = new StackPanel();
            foreach (var shoot in card.shoots) rows.Children.Add(Row(shoot));
            var most = showOptions ? 2.5 : 3.5;  // the half row shows there is more
            var count = card.shoots.Count;
            var scroll = new ScrollViewer
            {
                Content = rows, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false,
                Height = (count <= 3 && count <= Math.Ceiling(most) ? count : Math.Min(count, most)) * 55
            };
            var surface = Theme.Card(scroll, 0);
            surface.Padding = new Thickness(0, 4, 0, 4);
            surface.Margin = new Thickness(0, 8, 0, 0);
            shootBox.Children.Add(surface);
        }

        CheckBox Row(Shoot shoot)
        {
            var dates = ShootTime(shoot.start, shoot.end);
            var size = Clips(shoot.count) + ", " + Fmt.Gb(shoot.bytes);
            var there = shoot.count - shoot.new_count;
            var place = shoot.projects == null || shoot.projects.Count == 0 ? "your projects" : string.Join(", ", shoot.projects);
            var already = there == 0 ? "" : there + " already in " + place;
            var detail = there == 0 ? size : shoot.new_count == 0 ? "All " + already : size + " \u00b7 " + already;
            var box = new CheckBox
            {
                Style = Theme.Style("shoot"), Height = 55, IsChecked = ticked.Contains(shoot), IsEnabled = Selectable(shoot),
                Content = Theme.Stack(Theme.Label(dates, 13, null, FontWeights.Medium), Theme.Label(detail, 12, Theme.Quiet)),
                ToolTip = already.Length > 0 ? already : null
            };
            AutomationProperties.SetName(box, string.Join(", ", new[] { dates, size, already }.Where(s => s.Length > 0)));
            box.Click += delegate
            {
                if (box.IsChecked == true) ticked.Add(shoot); else ticked.Remove(shoot);
                var link = (Button)((DockPanel)shootBox.Children[0]).Children[1];
                var every = Picked().Count == card.shoots.Count(Selectable) && Picked().Count > 0;
                link.Content = every ? "Select none" : "Select all";
                AutomationProperties.SetName(link, every ? "Untick all shoots" : "Tick all shoots");
                Footer();
                Tree();
            };
            return box;
        }

        void ShowProject()
        {
            projectBox.Children.Clear();
            projectBox.Children.Add(Head("Project"));
            var shown = project.Length == 0 ? "Choose a folder" : TitleOf(project);
            var row = new DockPanel();
            var down = Theme.Icon(Glyph.Down, 16, Theme.Quiet);
            DockPanel.SetDock(down, Dock.Right);
            row.Children.Add(down);
            row.Children.Add(Theme.Label(shown));
            var button = new Button
            {
                Content = row, Style = Theme.Style("secondary"), Height = 36, FontWeight = FontWeights.Normal, Padding = new Thickness(10, 0, 10, 0),
                HorizontalContentAlignment = HorizontalAlignment.Stretch, Margin = new Thickness(0, 8, 0, 0)
            };
            AutomationProperties.SetName(button, "Shoot folder");
            AutomationProperties.SetHelpText(button, project.Length == 0 ? "none chosen" : shown);
            var menu = new ContextMenu { PlacementTarget = button, Placement = PlacementMode.Bottom, MinWidth = 412, MaxHeight = 320 };
            foreach (var path in choices)
            {
                var choice = path;
                var item = new MenuItem { Header = new TextBlock { Text = TitleOf(path) } };
                AutomationProperties.SetName(item, TitleOf(path));
                item.Click += delegate { Select(choice); };
                menu.Items.Add(item);
            }
            if (choices.Count > 0) menu.Items.Add(new Separator { Style = Theme.Style("separator") });
            var browse = new MenuItem { Header = "Choose or Create Folder\u2026" };
            browse.Click += delegate { Browse(); };
            menu.Items.Add(browse);
            button.Click += delegate { menu.IsOpen = true; };
            projectBox.Children.Add(button);
            if (folderError != null)
            {
                var text = Message(folderError, Theme.Danger);
                text.Margin = new Thickness(0, 8, 0, 0);
                projectBox.Children.Add(text);
            }
            Tree();
            Footer();
        }

        void Tree()
        {
            treeBox.Children.Clear();
            if (project.Length == 0 || Finished) return;
            var folders = new List<string>();
            if (Camera.Length > 0) folders.Add(Camera);
            if (isNew) folders.AddRange(data.folders.Where(f => !string.Equals(f, Camera, StringComparison.OrdinalIgnoreCase)));
            var rows = Theme.Stack(Branch(project.Substring(project.LastIndexOf('/') + 1), Theme.Text, Theme.Text, null));
            for (var i = 0; i < folders.Count; i++)
            {
                var filled = i == 0 && Camera.Length > 0;
                var branch = Branch(folders[i], filled ? Theme.Text : Theme.Quiet, filled ? Theme.Accent : Theme.Quiet, filled ? Clips(Copying()) : null);
                branch.Margin = new Thickness(17, 0, 0, 0);
                rows.Children.Add(branch);
            }
            treeBox.Children.Add(new ScrollViewer
            {
                Content = rows, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false,
                Height = Math.Min(folders.Count + 1, showOptions ? 4 : 6) * 24, Margin = new Thickness(2, 14, 0, 0)
            });
        }

        static DockPanel Branch(string name, Brush color, Brush iconColor, string note)
        {
            var row = new DockPanel { Height = 24 };
            var icon = Theme.Icon(Glyph.Folder, 15, iconColor);
            icon.Margin = new Thickness(0, 0, 8, 0);
            DockPanel.SetDock(icon, Dock.Left);
            row.Children.Add(icon);
            var text = Theme.Label(name, 12, color);
            text.FontFamily = Theme.Mono;
            DockPanel.SetDock(text, Dock.Left);
            row.Children.Add(text);
            var after = Theme.Label(note ?? "", 12, color);
            after.Margin = new Thickness(12, 0, 0, 0);
            row.Children.Add(after);
            return row;
        }

        FrameworkElement Options()
        {
            var box = new StackPanel { Margin = new Thickness(0, 14, 0, 0) };
            var head = new StackPanel { Orientation = Orientation.Horizontal };
            var chevron = Theme.Icon(Glyph.Chev, 14);
            chevron.RenderTransform = new RotateTransform(showOptions ? 90 : 0, 7, 7);
            chevron.Margin = new Thickness(0, 0, 6, 0);
            head.Children.Add(chevron);
            head.Children.Add(Theme.Label("Options"));
            var disclose = new Button
            {
                Content = head, Style = Theme.Style("plain"), Foreground = Theme.Quiet, Padding = new Thickness(0),
                MinHeight = 22, HorizontalAlignment = HorizontalAlignment.Left
            };
            AutomationProperties.SetName(disclose, "Options");
            AutomationProperties.SetHelpText(disclose, showOptions ? "expanded" : "collapsed");
            disclose.Click += delegate { showOptions = !showOptions; Build(); };
            box.Children.Add(disclose);
            if (!showOptions) return box;

            var row = new DockPanel { Margin = new Thickness(0, 10, 0, 0) };
            var label = Theme.Label("Camera folder");
            label.Margin = new Thickness(0, 0, 12, 0);
            DockPanel.SetDock(label, Dock.Left);
            row.Children.Add(label);
            var field = new TextBox { Text = folder };
            AutomationProperties.SetName(field, "Camera folder");
            field.TextChanged += delegate { folder = field.Text; Tree(); Footer(); };
            row.Children.Add(field);
            box.Children.Add(row);
            var keep = Theme.Toggle("Remember this device", remember, on => remember = on);
            keep.Margin = new Thickness(0, 6, 0, 0);
            box.Children.Add(keep);
            if (card.new_count < card.count)
                box.Children.Add(Theme.Toggle("Also copy clips already in your projects", all, on =>
                {
                    all = on;
                    if (!on) ticked.RemoveWhere(s => s.new_count == 0);
                    Shoots();
                    Tree();
                    Footer();
                }));
            return box;
        }

        void Footer()
        {
            errorLine.Text = error ?? "";
            errorLine.ToolTip = error;
            errorLine.Visibility = error == null ? Visibility.Collapsed : Visibility.Visible;
            footer.Children.Clear();
            var row = new DockPanel { LastChildFill = false };
            if (starting)
            {
                var spinner = Theme.Spinner();
                spinner.Margin = new Thickness(0, 0, 8, 0);
                row.Children.Add(spinner);
                row.Children.Add(Theme.Label("Starting\u2026", 13, Theme.Quiet));
            }
            var copying = Copying();
            import = Theme.Button(copying == 0 ? "Import" : "Import " + Clips(copying), "primary", Start);
            import.IsDefault = true;  // Return imports
            import.IsEnabled = Complete && !starting;
            import.ToolTip = "Will copy " + Fmt.Counted(copying, Picked().Sum(s => all ? s.bytes : s.new_bytes));
            import.Margin = new Thickness(8, 0, 0, 0);
            DockPanel.SetDock(import, Dock.Right);
            row.Children.Add(import);
            var cancel = Theme.Button("Cancel", "secondary", () =>
            {
                if (starting) app.CancelImport();
                Close();
            });
            cancel.IsCancel = true;  // Escape
            DockPanel.SetDock(cancel, Dock.Right);
            row.Children.Add(cancel);
            footer.Children.Add(row);
        }

        // ---- Windows' own folder picker, which can also make a new folder

        [ComImport, Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")]
        class FileOpenDialog { }

        [ComImport, Guid("42f85136-db7e-439c-85f1-e4075d135fc8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IFileDialog
        {
            [PreserveSig] int Show(IntPtr owner);
            void SetFileTypes(); void SetFileTypeIndex(); void GetFileTypeIndex(); void Advise(); void Unadvise();
            void SetOptions(uint options);
            void GetOptions(out uint options);
            void SetDefaultFolder(IShellItem item);
            void SetFolder(IShellItem item);
            void GetFolder(); void GetCurrentSelection(); void SetFileName(); void GetFileName();
            void SetTitle([MarshalAs(UnmanagedType.LPWStr)] string title);
            void SetOkButtonLabel([MarshalAs(UnmanagedType.LPWStr)] string text);
            void SetFileNameLabel();
            void GetResult(out IShellItem item);
        }

        [ComImport, Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface IShellItem
        {
            void BindToHandler(); void GetParent();
            void GetDisplayName(uint kind, [MarshalAs(UnmanagedType.LPWStr)] out string name);
        }

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        static extern void SHCreateItemFromParsingName(string path, IntPtr context, ref Guid id, out IShellItem item);

        /// A folder on this PC, with no link on the way to it: looking behind one can hang the window.
        static bool LocalFolder(string path)
        {
            try
            {
                for (var each = path; each != null && each.Length >= Paths.Farm.Length; each = Path.GetDirectoryName(each))
                {
                    var found = File.GetAttributes(each);
                    if ((found & FileAttributes.ReparsePoint) != 0 || (found & FileAttributes.Directory) == 0) return false;
                }
                return true;
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }

        void Browse()
        {
            var video = Path.Combine(Paths.Farm, @"projects\video");
            var last = Recent().FirstOrDefault();
            var start = video;
            if (last != null && last.Split('/').Length > 3)
                start = Path.Combine(video, string.Join(@"\", last.Split('/').Skip(2).Take(last.Split('/').Length - 3)));
            var dialog = (IFileDialog)new FileOpenDialog();
            uint options;
            dialog.GetOptions(out options);
            dialog.SetOptions(options | 0x20 | 0x40);  // pick folders, file system only
            dialog.SetTitle("Choose or create the project folder");
            dialog.SetOkButtonLabel("Use Folder");
            if (!LocalFolder(start)) start = video;
            if (LocalFolder(start))
            {
                var id = typeof(IShellItem).GUID;
                IShellItem folderItem;
                SHCreateItemFromParsingName(start, IntPtr.Zero, ref id, out folderItem);
                dialog.SetFolder(folderItem);
            }
            if (dialog.Show(new WindowInteropHelper(this).Handle) != 0) return;
            IShellItem result;
            dialog.GetResult(out result);
            string chosen;
            result.GetDisplayName(0x80058000, out chosen);  // the file system path
            Choose(chosen);
        }
    }
}
