// The panel above the tray icon. The twin of mac/Panel.swift.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Effects;

namespace Multflow
{
    public class PanelView : Grid
    {
        readonly AppState app;
        readonly double maxHeight;
        TextBlock copyDetail, copyFile, copyPercent;
        ProgressBar copyBar;

        public PanelView(AppState app, double maxHeight = double.PositiveInfinity)
        {
            this.app = app;
            this.maxHeight = maxHeight;
            Width = 320;
            Rebuild();
        }

        public void Rebuild()
        {
            Children.Clear();
            copyBar = null;
            var body = new StackPanel();
            if (app.Configured == false) body.Children.Add(Margined(Setup(), 10, 0, 10, 10));
            else
            {
                body.Children.Add(Margined(Tiles(), 10, 0, 10, 0));
                body.Children.Add(List());
            }
            // Header and footer always stay; only the middle scrolls on a short screen.
            var scroll = new ScrollViewer
            {
                Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false,
                MaxHeight = Math.Max(120, maxHeight - 100)
            };
            var all = Theme.Stack(Header(), scroll, new Border { Height = 1, Background = Theme.Raised }, Footer());
            Children.Add(new Border
            {
                Background = Theme.Ground, BorderBrush = Theme.Line, BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(16), Child = all
            });
        }

        static FrameworkElement Margined(FrameworkElement element, double l, double t, double r, double b)
        {
            element.Margin = new Thickness(l, t, r, b);
            return element;
        }

        FrameworkElement Header()
        {
            var connected = app.Overview == null ? (bool?)null : app.Overview.connected;
            var unmounted = connected == true && !app.Overview.mounted;
            var color = connected == false || unmounted ? Theme.Danger : Theme.Quiet;
            var row = new DockPanel { Margin = new Thickness(16, 13, 16, 11) };
            var name = new StackPanel { Orientation = Orientation.Horizontal };
            name.Children.Add(Theme.Mark(15));
            name.Children.Add(Margined(Theme.Label("multflow", 13, null, FontWeights.SemiBold), 9, 0, 0, 1));  // Segoe sits low
            DockPanel.SetDock(name, Dock.Left);
            row.Children.Add(name);
            var state = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            string words;
            if (app.Configured == false) words = "Not set up";
            else if (connected != null)
            {
                state.Children.Add(new System.Windows.Shapes.Ellipse
                {
                    Width = 7, Height = 7, Margin = new Thickness(0, 1, 6, 0),
                    Fill = connected == true && !unmounted ? Theme.Text : Theme.Danger
                });
                words = unmounted ? "Shared folder not connected" : connected == true ? "Storage connected" : "Storage not reachable";
            }
            else words = app.OverviewError == null ? "Checking storage\u2026" : "Storage status unknown";
            state.Children.Add(Theme.Label(words, 12, color));
            row.Children.Add(state);
            return row;
        }

        static Border Tile(params UIElement[] content)
        {
            var card = Theme.Card(Theme.Stack(content));
            card.Margin = new Thickness(0, 0, 0, 8);
            return card;
        }

        static FrameworkElement Heading(Glyph glyph, Brush color, string title, TextBlock detail)
        {
            var row = new DockPanel();
            var tile = Theme.DeviceTile(glyph, 40, color);
            tile.Margin = new Thickness(0, 0, 12, 0);
            DockPanel.SetDock(tile, Dock.Left);
            row.Children.Add(tile);
            var words = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            var head = Theme.Label(title, 14, null, FontWeights.SemiBold);
            head.ToolTip = title;
            words.Children.Add(head);
            if (detail != null && detail.Text.Length > 0) words.Children.Add(Margined(detail, 0, 1, 0, 0));
            row.Children.Add(words);
            return row;
        }

        static TextBlock Detail(string text) { return Theme.Label(text, 13, Theme.Quiet, null, true); }

        static FrameworkElement Spaced(FrameworkElement element, double top) { return Margined(element, 0, top, 0, 0); }

        FrameworkElement Setup()
        {
            return Tile(Heading(Glyph.Link, Theme.Text, "Set up multflow", Detail("Connect your storage computer to start.")),
                        Spaced(Theme.Button("Set up", "primary", app.ShowSettings, "Set up multflow"), 12));
        }

        FrameworkElement Tiles()
        {
            var tiles = new StackPanel();
            var cards = app.Data == null ? new List<Card>() : app.Data.cards;
            if (app.Notice != null) tiles.Children.Add(Error(app.Notice));
            if (app.Stranger != null)
                tiles.Children.Add(Tile(Heading(Glyph.Warn, Theme.Danger, "Different library", Detail(app.Stranger.message)),
                                        Spaced(Theme.Button("Use this library", "secondary", app.UseLibrary), 12)));
            var copying = app.Copying;
            if (copying != null) tiles.Children.Add(Progress(copying));
            // The card being copied is already the tile above.
            var shown = cards.Where(c => copying == null || c.path != copying.Path).ToList();
            // One white button per screen.
            var first = app.Notice == null && copying == null && app.Stranger == null ? shown.FirstOrDefault(c => c.new_count > 0) : null;
            foreach (var card in shown) tiles.Children.Add(CardTile(card, card == first));
            var unreadable = app.Data == null || app.Data.unreadable == null ? new List<string>() : app.Data.unreadable;
            foreach (var name in unreadable)
                tiles.Children.Add(Tile(Heading(Glyph.Warn, Theme.Danger, "Can't read " + name, Detail("Eject it and connect it again."))));
            if (app.Upload.files > 0)
            {
                var note = Theme.Label("You can edit now. Keep the card\u2019s files until this is done.", 12, Theme.Quiet, null, true);
                tiles.Children.Add(Tile(
                    Heading(Glyph.Up, Theme.Accent, "Sending to storage", Detail(Fmt.Counted(app.Upload.files, app.Upload.bytes) + " left")),
                    Spaced(note, 10)));
            }
            if (cards.Count == 0 && unreadable.Count == 0 && copying == null && app.Upload.files == 0 && app.Notice == null)
                tiles.Children.Add(Tile(Heading(Glyph.Card, Theme.Faint,
                    app.Data == null ? "Looking for cards\u2026" : "No card connected",
                    Detail(app.Data == null ? "" : "Plug one in to import"))));
            return tiles;
        }

        FrameworkElement CardTile(Card card, bool main)
        {
            var detail = card.new_count > 0 ? card.Summary() : card.count > 0 ? "Nothing new" : "No clips";
            var row = new DockPanel { Margin = new Thickness(0, 12, 0, 0) };
            var eject = Theme.IconButton(Glyph.Eject, "Eject " + card.name, () => app.Eject(card), true);
            eject.Margin = new Thickness(8, 0, 0, 0);
            DockPanel.SetDock(eject, Dock.Right);
            row.Children.Add(eject);
            var import = Theme.Button(card.new_count == 0 && card.count > 0 ? "Import again" : "Import",
                                      main ? "primary" : "secondary", () => app.OpenImport(card.path), "Import from " + card.name);
            row.Children.Add(import);
            eject.IsEnabled = import.IsEnabled = app.Copying == null;
            return Tile(Heading(Theme.Device(card.icon), Theme.Text, card.name, Detail(detail)), row);
        }

        FrameworkElement Progress(Copying copying)
        {
            copyDetail = Detail(" ");
            copyFile = Theme.Label("", 12, Theme.Quiet);
            copyFile.FontFamily = Theme.Mono;
            copyPercent = Theme.Label("", 13, null, FontWeights.Medium);
            copyPercent.Margin = new Thickness(8, 0, 0, 0);
            copyBar = Theme.Progress(0);
            var row = new DockPanel { Margin = new Thickness(0, 8, 0, 0) };
            DockPanel.SetDock(copyPercent, Dock.Right);
            row.Children.Add(copyPercent);
            row.Children.Add(copyFile);
            var tile = Tile(Heading(Theme.Device(copying.Icon), Theme.Text, "Copying from " + copying.Name, copyDetail),
                            Spaced(copyBar, 14), row,
                            Spaced(Theme.Button("Cancel", "secondary", app.CancelImport, "Cancel import"), 12));
            UpdateCopy();
            return tile;
        }

        /// Progress arrives often: change the text in place so focus and clicks survive.
        public void UpdateCopy()
        {
            var copying = app.Copying;
            if (copying == null || copyBar == null) return;
            copyDetail.Text = copying.Total > 0 ? Fmt.Gb((long)copying.Done) + " of " + Fmt.Gb((long)copying.Total) : "Starting\u2026";
            copyFile.Text = copying.File;
            copyPercent.Text = copying.Percent + "%";
            copyBar.Value = copying.Percent / 100.0;
            AutomationProperties.SetName(copyBar, "Progress, " + copying.Percent + " percent");
        }

        FrameworkElement Error(Notice notice)
        {
            var isLong = notice.Text.Length > 160;
            var parts = new List<UIElement> { Heading(Glyph.Warn, Theme.Danger, notice.Title, Detail(isLong ? "" : notice.Text)) };
            if (isLong)
                parts.Add(new TextBox
                {
                    Text = notice.Text, IsReadOnly = true, TextWrapping = TextWrapping.Wrap, Height = 110,
                    Background = Brushes.Transparent, BorderBrush = Brushes.Transparent, Foreground = Theme.Quiet, Padding = new Thickness(0),
                    VerticalContentAlignment = VerticalAlignment.Top, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                    Margin = new Thickness(0, 10, 0, 0)
                });
            parts.Add(Spaced(Theme.Button("Dismiss", "primary", app.DismissNotice), 12));
            return Tile(parts.ToArray());
        }

        FrameworkElement List()
        {
            var active = app.Overview == null ? new List<Overview.Project>() : app.Overview.projects.Where(p => p.active).ToList();
            var waiting = app.Upload.files == 0 && app.Overview != null ? app.Overview.waiting : 0;
            var list = new StackPanel { Margin = new Thickness(16, 6, 16, 6) };
            var title = app.Overview == null ? (app.OverviewError == null ? "Loading projects\u2026" : "Projects")
                : active.Count == 0 ? "No projects on this PC" : "Projects on this PC";
            list.Children.Add(Margined(Theme.Label(title, 12, Theme.Quiet), 0, 0, 0, 1));
            foreach (var project in active.Take(4))
            {
                var row = new DockPanel();
                var status = Theme.Label(project.Status(true), 12, Theme.Quiet);
                status.Margin = new Thickness(8, 0, 0, 0);
                DockPanel.SetDock(status, Dock.Right);
                row.Children.Add(status);
                var name = Theme.Label(project.name, 13, null, FontWeights.Medium);
                name.ToolTip = project.name;
                name.Margin = new Thickness(0, 0, 0, 1);  // level with the smaller value beside it
                row.Children.Add(name);
                var item = Theme.Stack(row);
                item.Margin = new Thickness(0, 7, 0, 7);
                if (project.Unfinished) item.Children.Add(Spaced(Theme.Progress(project.Progress), 6));
                list.Children.Add(item);
            }
            if (waiting > 0)
                list.Children.Add(Margined(Theme.Label(Fmt.Plural(waiting, "file") + " waiting to upload", 12, Theme.Quiet), 0, 4, 0, 4));
            var problems = app.Problems();
            if (problems.Count > 0)
            {
                var row = new DockPanel();
                var icon = Theme.Icon(Glyph.Warn, 15);
                icon.Margin = new Thickness(0, 0, 7, 0);
                DockPanel.SetDock(icon, Dock.Left);
                row.Children.Add(icon);
                if (problems.Count > 1)
                {
                    var more = Theme.Label("+" + (problems.Count - 1), 12);
                    DockPanel.SetDock(more, Dock.Right);
                    row.Children.Add(more);
                }
                var text = Theme.Label(problems[0], 12, null, null, true);  // two lines: the advice is at the end
                text.TextTrimming = TextTrimming.CharacterEllipsis;
                text.MaxHeight = 34;
                row.Children.Add(text);
                var button = new Button
                {
                    Content = row, Style = Theme.Style("plain"), Foreground = Theme.Danger, Padding = new Thickness(0),
                    MinHeight = 24, HorizontalContentAlignment = HorizontalAlignment.Stretch, ToolTip = problems[0]
                };
                AutomationProperties.SetName(button, "Problem: " + problems[0] + ". Open Projects");
                button.Click += delegate { app.ShowProjects(); };
                list.Children.Add(button);
            }
            return list;
        }

        FrameworkElement Footer()
        {
            var row = new DockPanel { Margin = new Thickness(8, 6, 8, 6), LastChildFill = false };
            var projects = Item(Glyph.Grid, "Projects", app.ShowProjects);
            DockPanel.SetDock(projects, Dock.Left);
            row.Children.Add(projects);
            var quit = Item(Glyph.Power, "", app.Quit);
            quit.ToolTip = "Quit multflow";
            AutomationProperties.SetName(quit, "Quit multflow");
            DockPanel.SetDock(quit, Dock.Right);
            row.Children.Add(quit);
            var settings = Item(Glyph.Gear, "Settings", app.ShowSettings);
            DockPanel.SetDock(settings, Dock.Right);
            row.Children.Add(settings);
            return row;
        }

        static Button Item(Glyph glyph, string title, Action click)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal };
            var icon = Theme.Icon(glyph, 16);
            if (title.Length > 0) icon.RenderTransform = new TranslateTransform(0, 1);  // stays put while the label is lifted
            row.Children.Add(icon);
            if (title.Length > 0) row.Children.Add(Margined(Theme.Label(title), 7, 0, 0, 0));
            var button = new Button { Content = row, Style = Theme.Style("plain") };
            if (title.Length > 0) AutomationProperties.SetName(button, title);
            button.Click += delegate { click(); };
            return button;
        }
    }

    public class PanelWindow : Window
    {
        const int Shadow = 14;  // room around the panel for its shadow
        public readonly PanelView View;
        readonly System.Drawing.Point anchor;
        readonly System.Drawing.Rectangle area;
        bool closing;

        [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int w, int h, uint flags);
        [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr window);
        [DllImport("user32.dll")] static extern IntPtr MonitorFromPoint(System.Drawing.Point point, uint flags);
        [DllImport("shcore.dll")] static extern int GetDpiForMonitor(IntPtr monitor, int type, out uint x, out uint y);

        /// cursor: where the tray icon was clicked; null puts it in the primary screen's tray corner.
        public PanelWindow(AppState app, System.Drawing.Point? cursor)
        {
            var screen = cursor == null ? System.Windows.Forms.Screen.PrimaryScreen : System.Windows.Forms.Screen.FromPoint(cursor.Value);
            area = screen.WorkingArea;
            anchor = cursor ?? new System.Drawing.Point(area.Right, area.Bottom);
            uint dpi = 96, unused;
            GetDpiForMonitor(MonitorFromPoint(anchor, 2), 0, out dpi, out unused);

            Theme.Dark(this);
            Title = "multflow";
            WindowStyle = WindowStyle.None;
            AllowsTransparency = true;
            Background = Brushes.Transparent;
            ResizeMode = ResizeMode.NoResize;
            ShowInTaskbar = false;
            Topmost = true;
            SizeToContent = SizeToContent.WidthAndHeight;
            WindowStartupLocation = WindowStartupLocation.Manual;
            Left = -10000;  // placed once it has a size
            View = new PanelView(app, area.Height * 96.0 / dpi - 16);
            var root = new Grid { Margin = new Thickness(Shadow) };
            // A sibling, so the effect does not blur the text.
            root.Children.Add(new Border
            {
                Background = Theme.Ground, CornerRadius = new CornerRadius(16),
                Effect = new DropShadowEffect { BlurRadius = 18, ShadowDepth = 3, Direction = 270, Opacity = 0.55 }
            });
            root.Children.Add(View);
            Content = root;
            KeyDown += (s, e) => { if (e.Key == Key.Escape) Dismiss(); };
            Deactivated += delegate { Dismiss(); };
            Closing += delegate { closing = true; };
            SizeChanged += delegate { Place(); };
            DpiChanged += delegate { Dispatcher.BeginInvoke(new Action(Place)); };
            ContentRendered += delegate
            {
                Place();
                Activate();
                SetForegroundWindow(new WindowInteropHelper(this).Handle);
            };
        }

        public void Dismiss()
        {
            if (closing) return;
            closing = true;
            Close();
        }

        /// Above the tray icon (below it for a taskbar at the top), in physical pixels.
        void Place()
        {
            var source = (HwndSource)PresentationSource.FromVisual(this);
            if (source == null || closing) return;
            var scale = source.CompositionTarget.TransformToDevice.M11;
            int width = (int)Math.Round(ActualWidth * scale), height = (int)Math.Round(ActualHeight * scale);
            var edge = (int)((Shadow - 6) * scale);  // the shadow margin may hang over the taskbar gap
            var x = Math.Max(area.Left - edge, Math.Min(anchor.X - width / 2, area.Right - width + edge));
            var y = anchor.Y < area.Top + area.Height / 2 ? area.Top - edge : area.Bottom - height + edge;
            SetWindowPos(source.Handle, IntPtr.Zero, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010);  // no size, z-order, activate
        }
    }
}
