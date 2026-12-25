// multflow.exe --snapshot <folder>: every screen with sample data as PNG at 2x, without a window. Sample data lives here only.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace Multflow
{
    static class Screens
    {
        static string folder;

        public static int Draw(string to)
        {
            folder = to;
            Directory.CreateDirectory(folder);
            try
            {
                var application = new Application();
                Script.Ui = application.Dispatcher;
                Theme.Init(application);
                All();
                return 0;
            }
            catch (Exception e)
            {
                File.WriteAllText(Path.Combine(folder, "error.txt"), e.ToString());
                return 1;
            }
        }

        /// Lays out an element off screen and writes it.
        public static void Render(string name, FrameworkElement element, int scale = 2)
        {
            var frame = new Border { Child = element, Background = Theme.Ground, UseLayoutRounding = true, SnapsToDevicePixels = true };
            System.Windows.Documents.TextElement.SetForeground(frame, Theme.Text);
            System.Windows.Documents.TextElement.SetFontFamily(frame, Theme.Font);
            System.Windows.Documents.TextElement.SetFontSize(frame, 13);
            if (scale == 1) TextOptions.SetTextFormattingMode(frame, TextFormattingMode.Display);  // as the windows do at 100%
            for (var pass = 0; pass < 2; pass++)
            {
                frame.Measure(new Size(double.PositiveInfinity, double.PositiveInfinity));
                frame.Arrange(new Rect(frame.DesiredSize));
                frame.UpdateLayout();
                Dispatcher.CurrentDispatcher.Invoke(DispatcherPriority.ApplicationIdle, new Action(delegate { }));
            }
            var bitmap = new RenderTargetBitmap((int)Math.Ceiling(frame.ActualWidth * scale), (int)Math.Ceiling(frame.ActualHeight * scale), 96 * scale, 96 * scale, PixelFormats.Pbgra32);
            bitmap.Render(frame);
            var png = new PngBitmapEncoder();
            png.Frames.Add(BitmapFrame.Create(bitmap));
            using (var file = File.Create(Path.Combine(folder, name + ".png"))) png.Save(file);
            frame.Child = null;
        }

        /// Menus and tooltips refuse a parent, so they are laid out on their own.
        static void Alone(string name, FrameworkElement element)
        {
            element.ApplyTemplate();
            element.Measure(new Size(double.PositiveInfinity, double.PositiveInfinity));
            element.Arrange(new Rect(element.DesiredSize));
            element.UpdateLayout();
            var bitmap = new RenderTargetBitmap((int)Math.Ceiling(element.ActualWidth * 2), (int)Math.Ceiling(element.ActualHeight * 2), 192, 192, PixelFormats.Pbgra32);
            bitmap.Render(element);
            var png = new PngBitmapEncoder();
            png.Frames.Add(BitmapFrame.Create(bitmap));
            using (var file = File.Create(Path.Combine(folder, name + ".png"))) png.Save(file);
        }

        public static void Render(string name, Window window)
        {
            var content = (FrameworkElement)window.Content;
            window.Content = null;
            Render(name, content);
        }

        static Card MakeCard(string name, string icon, long fresh, long bytes)
        {
            var card = new Card { path = "E:\\", name = name, id = name, icon = icon, saved = true, count = 20, bytes = 500000000, new_count = fresh, new_bytes = bytes, folder = "footage" };
            card.shoots.Add(new Shoot { start = 1797000000, end = 1797003600, count = 20, bytes = 500000000, new_count = fresh, new_bytes = bytes });
            return card;
        }

        public static Snapshot SampleData(params Card[] cards)
        {
            return new Snapshot
            {
                cards = cards.ToList(), folders = new List<string> { "music", "final" },
                projects = new List<string> { "projects/video/2026/Coast drive" }, share = @"\\100.64.0.10\Media", settings = new Preferences()
            };
        }

        static Overview.Project Project(string name, string group, bool active, long clips = 40, long ready = 40, double gb = 0)
        {
            return new Overview.Project
            {
                path = group + "/" + name, name = name, group = group, active = active, clips = clips, ready = ready,
                files = clips, local_files = clips, local_bytes = (long)(gb * 1e9)
            };
        }

        public static Overview SampleOverview(bool panel = false, bool connected = true)
        {
            var projects = new List<Overview.Project>
            {
                Project("Coast drive", "2026", true, 78, 78, 42.1),
                Project("Harbor detail", "Cars", true, 103, 102, 61.8),
                Project("Night market", "2026", true, 15, 0, 9.4),
                Project("Test shoot", "2026", true, 6, 6, 1.2),
            };
            if (panel) projects.RemoveAt(2);
            foreach (var pair in new[] { "Canyon run|2026", "Studio reel|2025", "Winter meet|2026", "Garage tour|Cars", "Lake house|2025" })
                projects.Add(Project(pair.Split('|')[0], pair.Split('|')[1], false, pair.StartsWith("Lake") ? 0 : 40));
            for (var i = 6; i <= 36; i++) projects.Add(Project("Archive " + i, "2026", false));
            return new Overview
            {
                connected = connected, mounted = connected, projects = projects,
                keep = new List<Overview.Kept> { new Overview.Kept { name = "Shared audio", files = 90, local_files = 90, local_bytes = 6300000000 } }
            };
        }

        static AppState State(params Card[] cards)
        {
            return new AppState { Configured = true, Data = SampleData(cards), Overview = SampleOverview(true) };
        }

        static void All()
        {
            var camera = MakeCard("a6400", "mirrorless", 20, 500000000);
            var action = MakeCard("Osmo Action 5", "action", 0, 0);
            var s = State(camera, action);
            Render("panel", new PanelView(s));
            Render("panel-1x", new PanelView(s), 1);
            Render("panel-short-screen", new PanelView(s, 420));
            Render("panel-empty", new PanelView(State()));
            Render("panel-not-set-up", new PanelView(new AppState { Configured = false }));
            Render("panel-loading", new PanelView(new AppState()));

            s = State(camera, action);
            s.Copying = new Copying { Path = camera.path, Name = camera.name, Icon = camera.icon, File = "C0042.MP4", Done = 210000000, Total = 500000000 };
            s.Data.cards.RemoveAt(1);
            Render("panel-copying", new PanelView(s));

            s = State(action);
            s.Upload = new Upload { files = 14, bytes = 3200000000 };
            Render("panel-uploading", new PanelView(s));

            s = State(camera);
            s.Notice = new Notice("Import stopped", "The card was removed while copying. 12 files were copied.");
            Render("panel-error", new PanelView(s));
            s.Notice = new Notice("Import stopped", string.Concat(Enumerable.Repeat("The storage computer did not answer in time. ", 8)));
            Render("panel-error-long", new PanelView(s));

            s = State(MakeCard("A card with a very long name from a drone", "drone", 3, 12000000000));
            s.Overview = SampleOverview(true, false);
            s.Overview.problems.Add("The storage computer is not reachable.");
            s.Overview.problems.Add("Not enough space on this PC.");
            s.Overview.waiting = 3;
            s.Stranger = new Stranger { id = "x", message = "The storage computer now holds another media folder. Syncing is paused." };
            s.Data.unreadable = new List<string> { "Drive F" };
            Render("panel-offline", new PanelView(s));

            Render("controls", Controls());
            // The dropdown list lives in a popup window, so it is drawn on its own.
            var combo = new ComboBox { Width = 220, ItemsSource = new[] { "Mirrorless camera", "Action camera", "Drone" }, SelectedIndex = 0 };
            Render("dropdown-closed", combo);
            var popup = (System.Windows.Controls.Primitives.Popup)combo.Template.FindName("PART_Popup", combo);
            var list = (FrameworkElement)popup.Child;
            popup.Child = null;
            list.MinWidth = 220;
            Alone("dropdown", list);
            var menu = new ContextMenu();
            foreach (var title in new[] { "Open", "Projects", "Settings", "Open log", "Quit" }) menu.Items.Add(new MenuItem { Header = title });
            Alone("menu", menu);
            Alone("tooltip", new ToolTip { Content = "Eject a6400" });

            s = State(camera);
            s.Overview = SampleOverview();
            Render("projects", new ProjectsWindow(s));
            Render("import", new ImportWindow(s, camera));
            Render("settings", new SettingsWindow(s, null));
        }

        /// Every restyled control once, to check the look.
        static FrameworkElement Controls()
        {
            var panel = new StackPanel { Width = 360, Margin = new Thickness(16) };
            Action<FrameworkElement> add = e => { e.Margin = new Thickness(0, 0, 0, 10); panel.Children.Add(e); };
            add(Theme.Button("Primary", "primary", null));
            add(Theme.Button("Secondary", "secondary", null));
            add(Theme.Button("Clear files", "danger", null));
            var off = Theme.Button("Disabled", "primary", null);
            off.IsEnabled = false;
            add(off);
            var icons = new WrapPanel();
            foreach (Glyph glyph in Enum.GetValues(typeof(Glyph))) icons.Children.Add(Theme.IconButton(glyph, glyph.ToString(), null));
            add(icons);
            add(Theme.DeviceTile(Glyph.Cinema, 56));
            add(Theme.Toggle("Tell me when proxies are ready", true, null));
            add(Theme.Toggle("Slow down while Resolve is open", false, null));
            add(new CheckBox { Content = "Keep full-size files", IsChecked = true });
            add(new CheckBox { Content = "Off" });
            add(new TextBox { Tag = "Project name" });
            add(new TextBox { Text = "Coast drive" });
            TextBox box;
            add(Theme.Search("Search projects", out box));
            var combo = new ComboBox { ItemsSource = new[] { "Mirrorless camera", "Drone" }, SelectedIndex = 0 };
            add(combo);
            add(Theme.Progress(0.6));
            add(Theme.Tabs(new[] { "On this PC", "On the storage computer" }, 0, null));
            add(Theme.Card(Theme.Label("A surface card")));
            var scroll = new ScrollViewer { Height = 60, VerticalScrollBarVisibility = ScrollBarVisibility.Visible, Content = new Border { Height = 200, Background = Theme.Surface } };
            add(scroll);
            return panel;
        }
    }
}
