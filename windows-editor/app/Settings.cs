// The Settings window (mac/Settings.swift). Every change saves by itself.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace Multflow
{
    public class SettingsWindow : Window
    {
        static readonly string[][] Panes = {
            new[] { "connection", "Connection" }, new[] { "general", "General" }, new[] { "organization", "Organization" },
            new[] { "cameras", "Cameras" }, new[] { "storage", "Storage" } };
        static readonly Glyph[] PaneGlyphs = { Glyph.Link, Glyph.Gear, Glyph.Folder, Glyph.Mirrorless, Glyph.Drive };

        /// Saves running, so quitting can wait for them.
        public static int Pending;

        readonly AppState app;
        readonly bool live;
        readonly ConnectionPage connection;
        readonly StackPanel side = new StackPanel { Margin = new Thickness(10, 13, 10, 0) };
        readonly Grid main = new Grid();
        // stored is what config.json holds, draft what the window shows; only keys that differ are sent.
        readonly Dictionary<string, object> stored = new Dictionary<string, object>(), draft = new Dictionary<string, object>();
        string pane, loadError, error, adding;
        bool? configured;
        bool saving, closed, stale;
        int revision;
        Action flush;  // commits the focused field
        Action tree;   // redraws "What you'll get"
        TextBlock updateStatus;

        /// select: "connection" on first launch, else null.
        public SettingsWindow(AppState app, string select) : this(app, select, null, true) { }

        SettingsWindow(AppState app, string select, ConnectionPage sample, bool live)
        {
            this.app = app;
            this.live = live;
            pane = select ?? "general";
            configured = app.Configured;
            Theme.Dialog(this, "Settings", 760, 500);
            connection = sample ?? new ConnectionPage(app);
            connection.StateRead += state => { var was = configured; configured = state.configured; if (was != configured) Draw(); };
            connection.Saved += () => { configured = true; Load(); };

            var body = (Grid)Content;
            body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(172) });
            body.ColumnDefinitions.Add(new ColumnDefinition());
            var rail = new Border { BorderBrush = Theme.Raised, BorderThickness = new Thickness(0, 0, 1, 0), Child = side };
            KeyboardNavigation.SetDirectionalNavigation(side, KeyboardNavigationMode.Cycle);
            body.Children.Add(rail);
            Grid.SetColumn(main, 1);
            body.Children.Add(main);

            Action status = () => Dispatcher.BeginInvoke(new Action(() => { if (updateStatus != null) updateStatus.Text = UpdateNote(); }));
            if (live) Updates.StatusChanged += status;
            PreviewMouseLeftButtonUp += delegate { Dispatcher.BeginInvoke(new Action(() => { if (stale) Draw(); })); };  // after the Click
            Activated += delegate { Refresh(); };
            Closing += (s, e) =>
            {
                Commit();
                if (discarded) return;
                if (connection.Saving) { e.Cancel = true; return; }  // a refusal must have somewhere to show
                if (!connection.Unsaved) return;
                var answer = AskUnsaved();
                if (answer == false) { Discard(); return; }
                e.Cancel = true;
                if (answer == true) SaveThen(Close);
            };
            Closed += delegate { closed = true; connection.StopTest(); if (live) Updates.StatusChanged -= status; };
            PreviewKeyDown += (s, e) => { if (e.Key == Key.Escape && !(e.OriginalSource is ComboBoxItem)) { e.Handled = true; Close(); } };
            Draw();
            if (live) Load();
        }

        /// Made-up data for pictures. Runs no script.
        internal static SettingsWindow Sample(AppState app, string pane, ConnectionPage page = null)
        {
            var window = new SettingsWindow(app, pane, page ?? ConnectionPage.Sample(app, "saved"), false);
            window.configured = true;
            window.Apply(new Setup
            {
                folders = new List<string> { "music", "final" }, keep_local = new List<string> { "audio" },
                devices = new Dictionary<string, Device> {
                    { "sample:1", new Device { name = "a6400", folder = "a6400footage", icon = "mirrorless" } },
                    { "sample:2", new Device { name = "Osmo Action 5", folder = "osmoaction5footage", icon = "action" } } },
                settings = new Preferences { card_action = "import" }
            });
            return window;
        }

        // ---- Unsaved connection

        bool discarded;

        public bool Unsaved { get { return !discarded && connection.Unsaved; } }

        /// From here on closing does not ask.
        public void Discard() { discarded = true; }

        /// Stays on the Connection page until saved, so a refusal shows there.
        public void SaveThen(Action done)
        {
            Select("connection");
            Activate();
            connection.Save(done);
        }

        internal static Window UnsavedPrompt(Action<bool> picked)
        {
            var window = new Window();
            Theme.Dialog(window, "multflow", 380, 0);
            var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 18, 0, 0) };
            var discard = Theme.Button("Discard", "secondary", () => { picked(false); window.Close(); });
            var cancel = Theme.Button("Cancel", "secondary", window.Close);
            cancel.IsCancel = true;
            cancel.Margin = new Thickness(8, 0, 0, 0);
            var save = Theme.Button("Save", "primary", () => { picked(true); window.Close(); });
            save.IsDefault = true;
            save.Margin = new Thickness(8, 0, 0, 0);
            row.Children.Add(discard);
            row.Children.Add(cancel);
            row.Children.Add(save);
            var body = Theme.Stack(Theme.Label("Save the connection changes?", 16, Theme.Text, FontWeights.SemiBold, true), row);
            body.Margin = new Thickness(22);
            ((Grid)window.Content).Children.Add(body);
            window.Loaded += delegate { window.Activate(); };
            return window;
        }

        /// true: save. false: discard. null: stay.
        public static bool? AskUnsaved()
        {
            bool? answer = null;
            UnsavedPrompt(save => answer = save).ShowDialog();
            return answer;
        }

        // ---- Data

        void Load()
        {
            loadError = null;
            Script.Setup((setup, failed, raw) =>
            {
                if (setup != null) Apply(setup); else { loadError = failed ?? "The settings could not be read."; Draw(); }
            });
        }

        /// An import may have remembered a camera since: read again when the window comes back, if nothing is pending.
        void Refresh()
        {
            if (!live || stored.Count == 0 || saving || Keyboard.FocusedElement is TextBox) return;
            var before = revision;
            var shown = Json.Write(stored);
            Script.Setup((setup, failed, raw) =>
            {
                if (setup != null && before == revision && !saving && Json.Write(Values(setup)) != shown) Apply(setup);
            });
        }

        static Dictionary<string, object> Values(Setup setup)
        {
            var values = Json.Parse<Dictionary<string, object>>(Json.Write(setup.settings ?? new Preferences()));
            values["project_folders"] = setup.folders ?? new List<string>();
            values["keep_local"] = setup.keep_local ?? new List<string>();
            var devices = new Dictionary<string, Dictionary<string, string>>();
            foreach (var pair in setup.devices ?? new Dictionary<string, Device>())
            {
                var device = new Dictionary<string, string> { { "name", pair.Value.name }, { "folder", pair.Value.folder } };
                if (pair.Value.icon != null) device["icon"] = pair.Value.icon;
                devices[pair.Key] = device;
            }
            values["devices"] = devices;
            return values;
        }

        void Apply(Setup setup)
        {
            stored.Clear();
            draft.Clear();
            foreach (var pair in Values(setup)) { stored[pair.Key] = pair.Value; draft[pair.Key] = pair.Value; }
            Draw();
        }

        List<string> List(string key) { return (List<string>)draft[key]; }
        Dictionary<string, Dictionary<string, string>> Devices { get { return (Dictionary<string, Dictionary<string, string>>)draft["devices"]; } }

        void Change(string key, object value, bool redraw = true)
        {
            revision++;
            redraw |= error != null;  // an old error must not stay on screen
            error = null;
            draft[key] = value;
            Pump();
            if (redraw) Draw(); else if (tree != null) tree();
        }

        /// One save at a time.
        void Pump()
        {
            if (saving || !live) return;
            var key = draft.Keys.OrderBy(k => k, StringComparer.Ordinal).FirstOrDefault(k => Json.Write(draft[k]) != Json.Write(stored[k]));
            if (key == null) return;
            var value = draft[key];
            saving = true;
            Pending++;
            Script.Save(new Dictionary<string, object> { { key, value } }, failed =>
            {
                saving = false;
                if (failed != null)
                {
                    error = failed;
                    // A newer pick made while this one was saving still gets its turn.
                    if (ReferenceEquals(draft[key], value)) draft[key] = stored[key];
                    if (closed) MessageBox.Show(failed, "A setting was not saved", MessageBoxButton.OK, MessageBoxImage.Warning);
                    else Draw();
                }
                else
                {
                    stored[key] = value;
                    app.Scan();
                }
                Pump();
                Pending--;  // after Pump, so a queued save keeps the count above zero
            });
        }

        void Commit() { if (flush != null) flush(); }

        bool Refuse(string message) { error = message; Draw(); return false; }

        static bool Same(string a, string b) { return string.Equals(a, b, StringComparison.OrdinalIgnoreCase); }

        /// Camera folders and the other folders sit side by side in every project, so no name may repeat.
        bool Taken(string name, string device = null, string folder = null)
        {
            return Devices.Where(d => d.Key != device).Select(d => d.Value["folder"])
                .Concat(List("project_folders").Where(f => f != folder)).Any(n => Same(n, name));
        }

        bool SetDevice(string id, string key, string value, bool redraw)
        {
            if (value.Length == 0) return Refuse("A camera needs a " + key + ".");
            if (key == "folder" && Taken(value, id)) return Refuse("There is already a folder named " + value + ".");
            var all = Devices.ToDictionary(d => d.Key, d => new Dictionary<string, string>(d.Value));
            all[id][key] = value;
            Change("devices", all, redraw);
            return true;
        }

        /// The icon of a device saved before devices had one.
        string IconOf(string id)
        {
            string icon;
            if (Devices[id].TryGetValue("icon", out icon) && icon != null) return icon;
            if (id.StartsWith("sony:ILME")) return "cinema";
            if (id.StartsWith("sony:")) return "mirrorless";
            return id.StartsWith("dji:") ? "action" : "card";
        }

        /// Stable order, so a row does not jump while it is renamed.
        IEnumerable<string> Cameras { get { return Devices.Keys.OrderBy(k => k, StringComparer.Ordinal); } }

        // ---- Window

        void Draw()
        {
            // Mouse down takes the focus, which saves a field: a redraw now would remove the button before its Click.
            stale = live && Mouse.LeftButton == MouseButtonState.Pressed;
            if (stale) return;
            var focused = Keyboard.FocusedElement as DependencyObject;
            var had = focused == null ? "" : AutomationProperties.GetName(focused);
            side.Children.Clear();
            for (var i = 0; i < Panes.Length; i++) side.Children.Add(SideItem(Panes[i][0], Panes[i][1], PaneGlyphs[i]));
            main.Children.Clear();
            tree = null;
            flush = null;
            updateStatus = null;
            if (pane == "connection") main.Children.Add(connection);
            else if (configured == false) main.Children.Add(Center(
                Theme.Label("Connect your storage computer first.", 13, Theme.Quiet),
                Theme.Button("Open Connection", "secondary", () => Select("connection"))));
            else if (draft.Count == 0)
                main.Children.Add(loadError == null ? Center(Theme.Label("Loading settings\u2026", 13, Theme.Quiet)) : Center(
                    Theme.Label("multflow could not open your settings.", 13, null, FontWeights.SemiBold),
                    Scroller(Theme.Label(loadError, 13, Theme.Quiet, null, true), 140),
                    Theme.Button("Try again", "secondary", () => { Load(); Draw(); })));
            else main.Children.Add(Page());
            if (had.Length > 0) Dispatcher.BeginInvoke(new Action(() => Refocus(this, had)));
        }

        /// A redraw replaces the controls: put the keyboard back on the one with the same name.
        internal static bool Refocus(DependencyObject parent, string name)
        {
            for (var i = 0; i < VisualTreeHelper.GetChildrenCount(parent); i++)
            {
                var child = VisualTreeHelper.GetChild(parent, i);
                var element = child as Control;
                if (element != null && element.Focusable && AutomationProperties.GetName(element) == name) return element.Focus();
                if (Refocus(child, name)) return true;
            }
            return false;
        }

        void Select(string id)
        {
            Commit();
            pane = id;
            adding = null;
            error = null;
            Draw();
        }

        UIElement SideItem(string id, string title, Glyph glyph)
        {
            var selected = pane == id;
            var row = new StackPanel { Orientation = Orientation.Horizontal };
            row.Children.Add(Theme.Icon(glyph, 17));
            var label = Theme.Label(title);
            label.Margin = new Thickness(9, 0, 0, 0);
            row.Children.Add(label);
            var button = Theme.Button(null, "plain", () => Select(id), title);
            button.Content = row;
            button.HorizontalContentAlignment = HorizontalAlignment.Left;
            button.Padding = new Thickness(10, 0, 10, 0);
            button.Margin = new Thickness(0, 0, 0, 2);
            button.Foreground = selected ? Theme.Text : Theme.Quiet;
            if (selected) { button.Background = Theme.Raised; button.FontWeight = FontWeights.Medium; AutomationProperties.SetItemStatus(button, "Selected"); }
            return button;
        }

        static StackPanel Center(params UIElement[] children)
        {
            var panel = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(32) };
            foreach (FrameworkElement child in children)
            {
                child.HorizontalAlignment = HorizontalAlignment.Center;
                child.Margin = new Thickness(0, 0, 0, 12);
                panel.Children.Add(child);
            }
            return panel;
        }

        static ScrollViewer Scroller(UIElement content, double max = double.PositiveInfinity)
        {
            return new ScrollViewer { Content = content, MaxHeight = max, Focusable = false, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        }

        UIElement Page()
        {
            var content = new StackPanel { Margin = new Thickness(24, 14, 24, 20) };
            var title = Theme.Label(Panes.First(p => p[0] == pane)[1], 18, null, FontWeights.SemiBold);
            AutomationProperties.SetHeadingLevel(title, AutomationHeadingLevel.Level1);
            content.Children.Add(title);
            if (pane == "organization") Organization(content);
            else if (pane == "cameras") CamerasPage(content);
            else if (pane == "storage") Storage(content);
            else General(content);
            var dock = new DockPanel();
            if (error != null)
            {
                var message = Theme.Label(error, 13, Theme.Danger, null, true);
                var box = Scroller(message, 52);
                box.Margin = new Thickness(24, 10, 24, 10);
                box.ToolTip = error;
                AutomationProperties.SetName(message, error);
                DockPanel.SetDock(box, Dock.Bottom);
                dock.Children.Add(box);
            }
            dock.Children.Add(Scroller(content));
            return dock;
        }

        // ---- General and Storage

        static UIElement Row(string title, FrameworkElement note, FrameworkElement control, bool last = false)
        {
            var row = new DockPanel { Margin = new Thickness(0, 13, 0, 13) };
            control.VerticalAlignment = VerticalAlignment.Center;
            control.Margin = new Thickness(16, 0, 0, 0);
            DockPanel.SetDock(control, Dock.Right);
            row.Children.Add(control);
            var words = Theme.Stack(Theme.Label(title, 13, null, FontWeights.Medium, true));
            words.VerticalAlignment = VerticalAlignment.Center;
            if (note != null) words.Children.Add(note);
            row.Children.Add(words);
            return new Border { Child = row, BorderBrush = Theme.Raised, BorderThickness = new Thickness(0, 0, 0, last ? 0 : 1) };
        }

        static TextBlock Note(string text) { return Theme.Label(text, 12, Theme.Quiet, null, true); }

        CheckBox Switch(string key, string name)
        {
            return Flip((bool)draft[key], name, on => Change(key, on, false));
        }

        /// Not Click: a screen reader toggles without clicking.
        static CheckBox Flip(bool value, string name, Action<bool> changed)
        {
            var box = Theme.Toggle(null, value, null);
            AutomationProperties.SetName(box, name);
            box.Checked += delegate { changed(true); };
            box.Unchecked += delegate { changed(false); };
            return box;
        }

        ComboBox Menu(string key, string name, string[][] choices, double width = 150)
        {
            var value = Convert.ToString(draft[key]);
            var box = new ComboBox { Width = width };
            AutomationProperties.SetName(box, name);
            foreach (var choice in choices) box.Items.Add(new ComboBoxItem { Content = choice[1], Tag = choice[0], IsSelected = choice[0] == value });
            box.SelectionChanged += delegate
            {
                var item = box.SelectedItem as ComboBoxItem;
                if (item == null) return;
                var picked = (string)item.Tag;
                Change(key, draft[key] is int ? (object)int.Parse(picked) : picked, false);
            };
            return box;
        }

        ComboBox Numbers(string key, string name, int[] presets, Func<int, string> title, double width = 150)
        {
            var current = Convert.ToInt32(draft[key]);
            return Menu(key, name, presets.Concat(new[] { current }).Distinct().OrderBy(v => v)
                .Select(v => new[] { v.ToString(), title(v) }).ToArray(), width);
        }

        static string UpdateNote()
        {
            var status = Updates.Status;
            return "Version " + Updates.Current + (string.IsNullOrEmpty(status) ? "" : " \u00b7 " + status);
        }

        void General(StackPanel content)
        {
            var rows = Theme.Stack(
                Row("Tray icon", Note("When needed shows it only while a card or upload is active"),
                    Menu("menu_icon", "Tray icon", new[] { new[] { "always", "Always" }, new[] { "needed", "When needed" } })),
                Row("When a card connects", null, Menu("card_action", "When a card connects",
                    new[] { new[] { "import", "Open Import" }, new[] { "notify", "Notify me" }, new[] { "none", "Do nothing" } })),
                Row("Notify when clips are ready", null, Switch("notify_ready", "Notify when clips are ready")),
                Row("Start a new shoot after a pause of", Note("Groups the clips on a card by when you filmed them"),
                    Numbers("shoot_gap_hours", "Pause before a new shoot", new[] { 1, 2, 3, 4, 6, 8, 12, 24 }, v => Fmt.Plural(v, "hour"))));
            updateStatus = Note(UpdateNote());
            var controls = new StackPanel { Orientation = Orientation.Horizontal };
            controls.Children.Add(Theme.Button("Check for updates", "secondary", () => Updates.Check(app)));
            var auto = Flip(Updates.Automatic, "Install updates automatically", on => Updates.Automatic = on);
            auto.Margin = new Thickness(4, 0, 0, 0);
            controls.Children.Add(auto);
            rows.Children.Add(Row("Install updates automatically", updateStatus, controls, true));
            rows.Margin = new Thickness(0, 12, 0, 0);
            content.Children.Add(rows);
        }

        void Storage(StackPanel content)
        {
            var chips = Chips("keep_local", "Folder kept on this PC");
            chips.MaxWidth = 250;
            var rows = Theme.Stack(
                Row("Keep full-size files of new projects", Note("Off: only proxies download, until you import a card or choose Cache"),
                    Switch("cache_new", "Keep full-size files of new projects")),
                Row("Always leave free", Note("Full-size downloads stop before this"),
                    Numbers("reserve_gb", "Always leave free", new[] { 10, 20, 30, 50, 100, 200, 500 }, v => v + " GB", 110)),
                Row("Go slower while Resolve is open", Note("Leaves the network to your edit"),
                    Switch("slow_with_resolve", "Go slower while Resolve is open")),
                Row("Folders always kept on this PC", null, chips, true));
            rows.Margin = new Thickness(0, 12, 0, 0);
            content.Children.Add(rows);
        }

        // ---- Fields

        /// Its text reaches the config only on Enter, on leaving it, or when the window closes.
        TextBox Field(string name, string value, Func<string, bool> commit, bool mono = false)
        {
            var box = new TextBox { Text = value, ToolTip = null };
            if (mono) { box.FontFamily = Theme.Mono; box.FontSize = 12; }
            AutomationProperties.SetName(box, name);
            var saved = value;
            Action apply = () =>
            {
                var text = box.Text.Trim();
                if (text == saved) return;
                var before = saved;
                saved = text;  // set first: a refusal redraws, which takes the focus away again
                if (!commit(text)) saved = before;
            };
            box.GotKeyboardFocus += delegate { flush = apply; };
            box.LostKeyboardFocus += delegate { if (box.IsLoaded) apply(); };
            box.KeyDown += (s, e) => { if (e.Key == Key.Enter) apply(); };
            return box;
        }

        static Button Remove(string label, Action action)
        {
            var button = Theme.IconButton(Glyph.X, label, action);
            button.Content = Theme.Icon(Glyph.X, 14);
            button.Width = 24;
            button.Height = 28;
            button.MinHeight = 28;
            return button;
        }

        /// A quiet "+ Add" that turns into a field.
        FrameworkElement Adder(string id, string title, string placeholder, Func<string, bool> commit)
        {
            if (adding == id)
            {
                TextBox box = null;
                box = Field(placeholder, "", text =>
                {
                    if (text.Length == 0) return true;
                    adding = null;
                    return commit(text);
                });
                box.Tag = placeholder;
                box.Width = 150;
                box.HorizontalAlignment = HorizontalAlignment.Left;
                box.Loaded += delegate { box.Focus(); };
                box.LostKeyboardFocus += delegate { if (box.IsLoaded && adding == id && box.Text.Trim().Length == 0) { adding = null; Draw(); } };
                return box;
            }
            var row = new StackPanel { Orientation = Orientation.Horizontal };
            row.Children.Add(Theme.Icon(Glyph.Plus, 15));
            if (title != null) { var label = Theme.Label(title); label.Margin = new Thickness(6, 0, 0, 0); row.Children.Add(label); }
            var button = Theme.Button(null, "plain", () => { Commit(); adding = id; Draw(); }, title ?? "Add " + placeholder.ToLower());
            button.Content = row;
            button.Foreground = Theme.Quiet;
            button.Padding = new Thickness(4, 0, 4, 0);
            button.HorizontalAlignment = HorizontalAlignment.Left;
            return button;
        }

        FrameworkElement Chips(string key, string placeholder)
        {
            var wrap = new WrapPanel { HorizontalAlignment = HorizontalAlignment.Right };
            foreach (var each in List(key))
            {
                var name = each;
                var label = Theme.Label(name);
                label.MaxWidth = 190;
                label.ToolTip = name;
                var row = new StackPanel { Orientation = Orientation.Horizontal };
                row.Children.Add(label);
                row.Children.Add(Remove("Remove " + name, () => Change(key, List(key).Where(n => n != name).ToList())));
                wrap.Children.Add(new Border
                {
                    Child = row, Background = Theme.Raised, CornerRadius = new CornerRadius(7),
                    Padding = new Thickness(10, 0, 2, 0), Margin = new Thickness(8, 4, 0, 4)
                });
            }
            var adder = Adder(key, null, placeholder, name =>
            {
                if (List(key).Any(n => Same(n, name))) return Refuse(name + " is already in the list.");
                Change(key, List(key).Concat(new[] { name }).ToList());
                return true;
            });
            adder.Margin = new Thickness(8, 4, 0, 4);
            wrap.Children.Add(adder);
            return wrap;
        }

        // ---- Organization

        static Grid Columns(params double[] widths)  // 0: the rest
        {
            var grid = new Grid();
            foreach (var width in widths)
                grid.ColumnDefinitions.Add(new ColumnDefinition { Width = width == 0 ? new GridLength(1, GridUnitType.Star) : new GridLength(width) });
            return grid;
        }

        static void Put(Grid grid, UIElement element, int column)
        {
            Grid.SetColumn(element, column);
            grid.Children.Add(element);
        }

        static TextBlock Heading(string text)
        {
            var label = Theme.Label(text, 13, null, FontWeights.SemiBold);
            AutomationProperties.SetHeadingLevel(label, AutomationHeadingLevel.Level2);
            return label;
        }

        static TextBlock Subtitle(string text)
        {
            var label = Theme.Label(text, 13, Theme.Quiet, null, true);
            label.Margin = new Thickness(0, 4, 0, 0);
            return label;
        }

        /// icon, field, then a camera's name or the remove button, all as wide, so the fields line up.
        static Grid CategoryRow(Glyph glyph, Brush color, TextBox field, FrameworkElement last)
        {
            var grid = Columns(22, 0, 96);
            grid.Margin = new Thickness(0, 0, 0, 6);
            var icon = Theme.Icon(glyph, 17, color);
            icon.HorizontalAlignment = HorizontalAlignment.Center;
            Put(grid, icon, 0);
            field.Margin = new Thickness(8, 0, 8, 0);
            Put(grid, field, 1);
            Put(grid, last, 2);
            return grid;
        }

        void Organization(StackPanel content)
        {
            content.Children.Add(Subtitle("The folders inside every project"));
            var columns = Columns(0, 24, 224);
            columns.Margin = new Thickness(0, 16, 0, 0);
            var left = Theme.Stack(Heading("Categories"));
            ((TextBlock)left.Children[0]).Margin = new Thickness(0, 0, 0, 8);
            foreach (var each in Cameras)
            {
                var id = each;
                var name = Devices[id]["name"];
                var caption = Theme.Label(name, 12, Theme.Quiet);
                caption.ToolTip = name;
                left.Children.Add(CategoryRow(Theme.Device(IconOf(id)), Theme.Text,
                    Field("Footage folder for " + name, Devices[id]["folder"], text => SetDevice(id, "folder", text, false), true), caption));
            }
            foreach (var each in List("project_folders"))
            {
                var name = each;  // follows a rename, the row is not rebuilt
                var field = Field("Category " + name, name, text =>
                {
                    if (text.Length == 0) return Refuse("A category needs a name.");
                    if (Taken(text, null, name)) return Refuse("There is already a folder named " + text + ".");
                    var old = name;
                    name = text;
                    Change("project_folders", List("project_folders").Select(n => n == old ? text : n).ToList(), false);
                    return true;
                }, true);
                var remove = Remove("Remove category " + name, () => Change("project_folders", List("project_folders").Where(n => n != name).ToList()));
                remove.HorizontalAlignment = HorizontalAlignment.Left;
                left.Children.Add(CategoryRow(Glyph.Folder, Theme.Quiet, field, remove));
            }
            left.Children.Add(Adder("category", "Add category", "Category name", name =>
            {
                if (Taken(name)) return Refuse("There is already a folder named " + name + ".");
                Change("project_folders", List("project_folders").Concat(new[] { name }).ToList());
                return true;
            }));
            Put(columns, left, 0);

            var branches = new StackPanel();
            tree = () =>
            {
                branches.Children.Clear();
                var title = Theme.Label("What you\u2019ll get", 12, Theme.Quiet);
                title.Margin = new Thickness(0, 0, 0, 8);
                branches.Children.Add(title);
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                branches.Children.Add(Branch("Your project", 0, Theme.Text, Theme.Text));
                foreach (var folder in Cameras.Select(id => Devices[id]["folder"]).Where(seen.Add).ToList())
                    branches.Children.Add(Branch(folder, 1, Theme.Text, Theme.Accent));
                foreach (var folder in List("project_folders").Where(seen.Add).ToList())
                    branches.Children.Add(Branch(folder, 1, Theme.Quiet, Theme.Quiet));
            };
            tree();
            var card = Theme.Card(branches, 14);
            var note = Note("You choose where each project goes when you import. A camera\u2019s folder is added when you import from it.");
            note.Margin = new Thickness(0, 10, 0, 0);
            Put(columns, Theme.Stack(card, note), 2);
            content.Children.Add(columns);
        }

        static UIElement Branch(string name, int depth, Brush color, Brush icon)
        {
            var row = new DockPanel { Height = 24, Margin = new Thickness(depth * 17, 0, 0, 0) };
            var glyph = Theme.Icon(Glyph.Folder, 15, icon);
            glyph.Margin = new Thickness(0, 0, 8, 0);
            row.Children.Add(glyph);
            var label = Theme.Label(name, 12, color);
            label.FontFamily = Theme.Mono;
            label.ToolTip = name;
            row.Children.Add(label);
            return row;
        }

        // ---- Cameras

        void CamerasPage(StackPanel content)
        {
            content.Children.Add(Subtitle("Click an icon to change it. Clips go into the folder on the right."));
            var list = new StackPanel { Margin = new Thickness(0, 8, 0, 0) };
            foreach (var id in Cameras) list.Children.Add(CameraRow(id));
            if (Devices.Count == 0)
            {
                var none = Theme.Label("No cameras saved yet. They appear here after their first import.", 13, Theme.Quiet, null, true);
                none.Margin = new Thickness(0, 8, 0, 8);
                list.Children.Add(none);
            }
            content.Children.Add(list);
            var others = app.Data == null ? new List<OtherVolume>() : app.Data.others.Where(v => !Devices.ContainsKey(v.id)).ToList();
            if (others.Count == 0)
            {
                var note = Theme.Label("Recognized cameras work by themselves; other connected drives will show here.", 13, Theme.Quiet, null, true);
                note.Margin = new Thickness(0, 20, 0, 0);
                content.Children.Add(note);
                return;
            }
            var heading = Heading("Connected, not a camera");
            heading.Margin = new Thickness(0, 20, 0, 10);
            content.Children.Add(heading);
            foreach (var each in others)
            {
                var volume = each;
                var row = Columns(52, 0);
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                Put(row, Theme.DeviceTile(Theme.Device(volume.icon ?? "drive"), 40, Theme.Quiet), 0);
                var words = Theme.Stack(Theme.Label(volume.name, 13, null, FontWeights.Medium), Theme.Label("multflow ignores this drive", 12, Theme.Quiet));
                words.VerticalAlignment = VerticalAlignment.Center;
                Put(row, words, 1);
                Put(row, Theme.Button("Always detect", "secondary", () => AlwaysDetect(volume), "Always detect " + volume.name), 2);
                var card = Theme.Card(row, 10);
                card.Margin = new Thickness(0, 0, 0, 8);
                content.Children.Add(card);
            }
        }

        void AlwaysDetect(OtherVolume volume)
        {
            // A name Windows can store, and the folder card-import.py would suggest.
            var name = Regex.Replace(volume.name, "[<>:\"/|?*\\\\]", " ").Trim('.', ' ');
            var slug = Regex.Replace(volume.name.ToLowerInvariant(), "[^a-z0-9]", "");
            var folder = slug + "footage";
            for (var number = 2; Taken(folder, volume.id); number++) folder = slug + "footage " + number;
            var all = new Dictionary<string, Dictionary<string, string>>(Devices);
            all[volume.id] = new Dictionary<string, string> {
                { "name", name.Length == 0 ? "Drive" : name }, { "folder", folder }, { "icon", volume.icon ?? "drive" } };
            Change("devices", all);
        }

        UIElement CameraRow(string id)
        {
            var name = Devices[id]["name"];
            var kind = IconOf(id);
            var menu = new ContextMenu();
            foreach (var each in Theme.Devices)
            {
                var choice = each;
                var item = new MenuItem { Header = choice.Label, IsChecked = choice.Id == kind };
                item.Click += delegate { SetDevice(id, "icon", choice.Id, true); };
                menu.Items.Add(item);
            }
            var face = new StackPanel { Orientation = Orientation.Horizontal };
            face.Children.Add(Theme.DeviceTile(Theme.Device(kind)));
            var down = Theme.Icon(Glyph.Down, 14, Theme.Quiet);
            down.Margin = new Thickness(8, 0, 0, 0);
            face.Children.Add(down);
            var label = Theme.Devices.Where(d => d.Id == kind).Select(d => d.Label).FirstOrDefault() ?? kind;
            Button button = null;
            button = Theme.Button(null, "plain", () => { menu.PlacementTarget = button; menu.Placement = System.Windows.Controls.Primitives.PlacementMode.Bottom; menu.IsOpen = true; }, "Icon for " + name);
            button.Content = face;
            button.Padding = new Thickness(0);
            button.MinHeight = 40;
            AutomationProperties.SetHelpText(button, label);

            var row = Columns(74, 0, 0, 28);
            row.Height = 58;
            Put(row, button, 0);
            var title = Field("Camera name for " + name, name, text => SetDevice(id, "name", text, true));
            title.Margin = new Thickness(0, 0, 12, 0);
            title.VerticalAlignment = VerticalAlignment.Center;
            Put(row, title, 1);
            var folder = Field("Folder for " + name, Devices[id]["folder"], text => SetDevice(id, "folder", text, false), true);
            folder.Margin = new Thickness(0, 0, 8, 0);
            folder.VerticalAlignment = VerticalAlignment.Center;
            Put(row, folder, 2);
            Put(row, Remove("Remove " + name, () =>
            {
                var all = new Dictionary<string, Dictionary<string, string>>(Devices);
                all.Remove(id);
                Change("devices", all);
            }), 3);
            return new Border { Child = row, BorderBrush = Theme.Raised, BorderThickness = new Thickness(0, 0, 0, 1) };
        }
    }
}
