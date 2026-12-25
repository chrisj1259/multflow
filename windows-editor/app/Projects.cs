// The Projects window, with the Cache and Finish dialogs. The twin of mac/Projects.swift.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;

namespace Multflow
{
    public class ProjectsWindow : Window
    {
        const string Importing = "Wait for the import to finish first.";
        readonly AppState app;
        readonly DockPanel page = new DockPanel();
        readonly Grid cover = new Grid { Background = new SolidColorBrush(Color.FromArgb(153, 0, 0, 0)), Visibility = Visibility.Collapsed };
        readonly StackPanel list = new StackPanel();
        readonly RadioButton here, there;
        TextBox search;
        bool finished;
        string dialogKey;

        public ProjectsWindow(AppState app)
        {
            this.app = app;
            Theme.Dialog(this, "Projects", 680, 398);  // 430 with the title bar

            here = Tab(false);
            there = Tab(true);
            here.IsChecked = true;
            var tabs = new StackPanel { Orientation = Orientation.Horizontal };
            tabs.Children.Add(here);
            tabs.Children.Add(there);
            var bar = new DockPanel { Margin = new Thickness(20, 14, 20, 16), LastChildFill = false };
            bar.Children.Add(new Border { Background = Theme.Surface, CornerRadius = new CornerRadius(8), Padding = new Thickness(2), Child = tabs });
            var field = Theme.Search("Search", out search);
            field.Width = 190;
            field.Height = 32;
            AutomationProperties.SetName(search, "Search projects");
            search.TextChanged += delegate { Fill(); };
            DockPanel.SetDock(field, Dock.Right);
            bar.Children.Add(field);

            DockPanel.SetDock(bar, Dock.Top);
            page.Children.Add(bar);
            var line = Line();
            DockPanel.SetDock(line, Dock.Top);
            page.Children.Add(line);
            page.Children.Add(new ScrollViewer { Content = list, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Focusable = false });
            var body = (Grid)Content;
            body.Children.Add(page);
            body.Children.Add(cover);

            app.Changed += Fill;
            Closed += delegate { app.Changed -= Fill; };
            // Escape is Cancel, Done or Close. Return is never wired to Finish: it must not clear files.
            PreviewKeyDown += (s, e) =>
            {
                if (e.Key == Key.Escape && app.Flow != null && app.Flow.State != ProjectFlow.Stage.Busy) { app.EndFlow(); e.Handled = true; }
            };
            Fill();
        }

        // For the pictures.
        public void ShowTab(bool storage) { (storage ? there : here).IsChecked = true; }
        public void SetSearch(string text) { search.Text = text; }

        RadioButton Tab(bool storage)
        {
            var tab = new RadioButton { Style = Theme.Style("tab"), GroupName = "projects", FontWeight = FontWeights.Medium, MinHeight = 28 };
            tab.Checked += delegate { finished = storage; if (search != null) Fill(); };
            return tab;
        }

        static Border Line() { return new Border { Height = 1, Background = Theme.Raised }; }

        void Fill()
        {
            var overview = app.Overview;
            var all = overview == null ? new List<Overview.Project>() : overview.projects;
            Label(here, "On this PC", all.Count(p => p.active));
            Label(there, "On the storage computer", all.Count(p => !p.active));
            var term = search.Text;
            var shown = all.Where(p => p.active != finished && (term.Length == 0
                || (p.group + " " + p.name).IndexOf(term, StringComparison.CurrentCultureIgnoreCase) >= 0)).ToList();

            list.Children.Clear();
            var problems = new List<string>();
            if (overview != null && !overview.connected) problems.Add("The storage computer is not reachable.");
            else if (overview != null && !overview.mounted) problems.Add("Shared folder not connected.");
            if (overview != null) problems.AddRange(overview.problems);
            if (app.Stranger != null) problems.Add(app.Stranger.message);
            if (app.OverviewError != null) problems.Add(app.OverviewError);
            foreach (var problem in problems) Note(Glyph.Warn, problem, Theme.Danger);
            if (overview != null && overview.waiting > 0)
                Note(Glyph.Up, Fmt.Plural(overview.waiting, "file") + " on this PC still to upload to the storage computer", Theme.Quiet);

            foreach (var project in shown) Row(project);
            if (shown.Count == 0)
            {
                var empty = Theme.Label(overview == null ? (app.OverviewError == null ? "Loading projects\u2026" : "")
                    : term.Length > 0 ? "No projects match your search"
                    : finished ? "Nothing else on the storage computer" : "No projects on this PC", 13, Theme.Quiet);
                empty.HorizontalAlignment = HorizontalAlignment.Center;
                empty.Margin = new Thickness(32);
                list.Children.Add(empty);
            }
            if (!finished && term.Length == 0 && overview != null)
                foreach (var kept in overview.keep)
                {
                    var row = new DockPanel { Margin = new Thickness(20, 14, 20, 14) };
                    var size = Theme.Label(Fmt.Gb(kept.local_bytes), 13, Theme.Quiet);
                    DockPanel.SetDock(size, Dock.Right);
                    row.Children.Add(size);
                    var name = kept.name.TrimEnd('/', '\\');
                    name = name.Substring(name.LastIndexOfAny(new[] { '/', '\\' }) + 1);
                    row.Children.Add(Theme.Label(name + " stays on this PC", 13, Theme.Quiet));
                    list.Children.Add(row);
                }
            Dialogs();
        }

        static void Label(RadioButton tab, string title, int count)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal };
            row.Children.Add(new TextBlock { Text = title });
            row.Children.Add(new TextBlock { Text = count.ToString(), Foreground = Theme.Quiet, Margin = new Thickness(6, 0, 0, 0) });
            tab.Content = row;
            AutomationProperties.SetName(tab, title + " " + count);
        }

        void Note(Glyph glyph, string text, Brush color)
        {
            var row = new DockPanel { Margin = new Thickness(20, 10, 20, 10) };
            var icon = Theme.Icon(glyph, 16, color);
            icon.Margin = new Thickness(0, 1, 10, 0);
            icon.VerticalAlignment = VerticalAlignment.Top;
            DockPanel.SetDock(icon, Dock.Left);
            row.Children.Add(icon);
            row.Children.Add(Theme.Label(text, 13, color, null, true));
            list.Children.Add(row);
            list.Children.Add(Line());
        }

        void Row(Overview.Project project)
        {
            var row = new Grid { Margin = new Thickness(20, 13, 20, 13) };
            foreach (var width in new[] { double.NaN, 150, 64, 76 })
            {
                if (row.ColumnDefinitions.Count > 0) row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(20) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = double.IsNaN(width) ? new GridLength(1, GridUnitType.Star) : new GridLength(width) });
            }
            Action<FrameworkElement, int> put = (element, column) => { Grid.SetColumn(element, column * 2); row.Children.Add(element); };

            var name = Theme.Stack(Theme.Label(project.name, 14, null, FontWeights.SemiBold));
            if (project.group.Length > 0) name.Children.Add(Theme.Label(project.group, 12, Theme.Quiet));
            name.ToolTip = project.path;
            name.VerticalAlignment = VerticalAlignment.Center;
            put(name, 0);

            var state = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            // A stub of blue shows that a project with nothing ready yet is still moving.
            if (!finished) state.Children.Add(Theme.Progress(Math.Max(project.Progress, 0.03)));
            var words = Theme.Label(!finished ? project.Status() : project.files == 0 ? "Not found in storage"
                : project.clips > 0 && project.ProxiesDone ? "Stored, proxies here" : "Stored", 12, Theme.Quiet);
            words.Margin = new Thickness(0, finished ? 0 : 7, 0, 0);
            words.ToolTip = words.Text;
            state.Children.Add(words);
            put(state, 1);

            var size = Theme.Label(finished ? "" : Fmt.Gb(project.local_bytes), 13, Theme.Quiet);
            size.HorizontalAlignment = HorizontalAlignment.Right;
            put(size, 2);

            if (!(finished && project.files == 0))
            {
                var verb = finished ? "Cache" : "Finish";
                var button = Theme.Button(verb, "secondary", () => { if (finished) app.Cache(project); else app.Finish(project); },
                                          verb + " " + project.name + ", " + project.group);
                button.Padding = new Thickness(0);
                button.HorizontalContentAlignment = HorizontalAlignment.Center;
                button.IsEnabled = finished || (app.Copying == null && app.Stranger == null);
                if (!finished && app.Copying != null)
                {
                    button.ToolTip = Importing;
                    ToolTipService.SetShowOnDisabled(button, true);
                    AutomationProperties.SetHelpText(button, Importing);
                }
                button.VerticalAlignment = VerticalAlignment.Center;
                put(button, 3);
            }
            list.Children.Add(row);
            list.Children.Add(Line());
        }

        // ---- Cache and Finish dialogs

        void Dialogs()
        {
            var flow = app.Flow;
            page.IsEnabled = flow == null;
            cover.Visibility = flow == null ? Visibility.Collapsed : Visibility.Visible;
            var key = flow == null ? null : string.Join("|", new[] { flow.State.ToString(), flow.Title, flow.Text, flow.Name,
                flow.Files.ToString(), (app.Copying != null).ToString(), (app.Stranger != null).ToString() });
            if (key == dialogKey) return;  // keep the focus where it is
            dialogKey = key;
            cover.Children.Clear();
            if (flow == null) return;

            var body = new StackPanel { Width = 332 };
            Button focus = null;
            if (flow.State == ProjectFlow.Stage.Busy)
            {
                var row = new DockPanel();
                var spinner = Theme.Spinner();
                spinner.Margin = new Thickness(0, 0, 12, 0);
                DockPanel.SetDock(spinner, Dock.Left);
                row.Children.Add(spinner);
                row.Children.Add(Theme.Label(flow.Text, 13, null, null, true));
                body.Children.Add(row);
            }
            else if (flow.State == ProjectFlow.Stage.Confirm)
            {
                body.Children.Add(Heading("Finish " + flow.Name + "?"));
                var freed = Theme.Label(Fmt.Gb(flow.Bytes), 30, null, FontWeights.SemiBold);
                freed.Margin = new Thickness(0, 12, 0, 0);
                body.Children.Add(freed);
                body.Children.Add(Theme.Label("freed on this PC, from " + Fmt.Plural(flow.Files, "file"), 13, Theme.Quiet));
                var checks = new StackPanel { Margin = new Thickness(0, 11, 0, 0) };
                foreach (var text in new[] { "Every file is checked against the storage computer first", "The storage computer keeps all originals and proxies" })
                {
                    var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 9, 0, 0) };
                    var icon = Theme.Icon(Glyph.Check, 16);
                    icon.Margin = new Thickness(0, 0, 10, 0);
                    row.Children.Add(icon);
                    row.Children.Add(Theme.Label(text, 12, Theme.Quiet));
                    checks.Children.Add(row);
                }
                body.Children.Add(checks);
                var warn = Theme.Label(app.Copying == null ? "Quit Resolve before you start." : Importing, 13, null, null, true);
                warn.Margin = new Thickness(0, 16, 0, 0);
                body.Children.Add(warn);
                var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 24, 0, 0) };
                focus = Theme.Button("Cancel", "secondary", app.EndFlow);
                buttons.Children.Add(focus);
                var finish = Theme.Button("Finish project", "danger", app.ConfirmFinish);
                finish.Margin = new Thickness(8, 0, 0, 0);
                finish.IsEnabled = app.Copying == null && app.Stranger == null;
                buttons.Children.Add(finish);
                body.Children.Add(buttons);
            }
            else
            {
                var failed = flow.State == ProjectFlow.Stage.Failed;
                body.Children.Add(Heading(flow.Title));
                var message = new TextBox
                {
                    Text = flow.Text, IsReadOnly = true, TextWrapping = TextWrapping.Wrap, MaxHeight = 180, MinHeight = 0,
                    Background = Brushes.Transparent, BorderBrush = Brushes.Transparent, Padding = new Thickness(0),
                    Foreground = failed ? Theme.Danger : Theme.Quiet, VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                    Margin = new Thickness(-3, 6, 0, 0)
                };
                AutomationProperties.SetName(message, flow.Text);
                body.Children.Add(message);
                focus = Theme.Button(failed ? "Close" : "Done", "primary", app.EndFlow);
                focus.HorizontalAlignment = HorizontalAlignment.Right;
                focus.Margin = new Thickness(0, 20, 0, 0);
                body.Children.Add(focus);
            }
            var card = new Border
            {
                Background = Theme.Ground, BorderBrush = Theme.Line, BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(14),
                Padding = new Thickness(24), Child = body, HorizontalAlignment = HorizontalAlignment.Center, VerticalAlignment = VerticalAlignment.Center
            };
            AutomationProperties.SetName(card, "Dialog");
            cover.Children.Add(card);
            if (focus != null) Dispatcher.BeginInvoke(new Action(() => focus.Focus()));
        }

        static TextBlock Heading(string text) { return Theme.Label(text, 18, null, FontWeights.SemiBold, true); }
    }
}
