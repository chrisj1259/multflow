// Colors, icons and controls. White is what you press, blue is what is moving, red is errors and clearing files.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Documents;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Xml.Linq;

namespace Multflow
{
    public enum Glyph
    {
        Mirrorless, Action, Cinema, Drone, Card, Drive, Eject, Folder, Gear, Grid, Power, Check,
        Chev, Down, Plus, X, Search, Up, Warn, Laptop, Pc, Film, Link, Note
    }

    public class DeviceKind
    {
        public string Id, Label;
        public Glyph Glyph;
        public DeviceKind(string id, string label, Glyph glyph) { Id = id; Label = label; Glyph = glyph; }
    }

    public static class Theme
    {
        public static readonly Brush Ground = Hex(0x0B0B0C), Surface = Hex(0x151517), Raised = Hex(0x1F1F22),
            Line = Hex(0x29292D), Text = Hex(0xF4F4F5), Quiet = Hex(0x9A9AA2), Accent = Hex(0x4D9FFF),
            Danger = Hex(0xFF8178), DangerFill = Hex(0x2A1716), Faint = Hex(0x6B6B73);
        public static readonly FontFamily Font = new FontFamily("Segoe UI Variable Text, Segoe UI");
        public static readonly FontFamily Mono = new FontFamily("Cascadia Mono, Consolas");

        public static Brush Hex(int rgb)
        {
            var brush = new SolidColorBrush(Color.FromRgb((byte)(rgb >> 16), (byte)(rgb >> 8), (byte)rgb));
            brush.Freeze();
            return brush;
        }

        /// Call once, before any control is made.
        public static void Init(Application app)
        {
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("Theme.xaml"))
                app.Resources.MergedDictionaries.Add((ResourceDictionary)XamlReader.Load(stream));
        }

        public static Style Style(string key) { return (Style)Application.Current.Resources[key]; }

        // ---- Icons: one stroke set on a 24-point grid, the same markup as mac/Theme.swift

        static readonly string[] Svg = {
            "<path d=\"M4.500 7h15A1.500 1.500 0 0 1 21 8.500v9a1.500 1.500 0 0 1-1.500 1.500h-15A1.500 1.500 0 0 1 3 17.500v-9A1.500 1.500 0 0 1 4.500 7z\"/><path d=\"M8.500 7V5.200h4V7M17.300 7v12M18.300 5h1.700\"/><circle cx=\"10.200\" cy=\"13\" r=\"3.900\"/><circle cx=\"10.200\" cy=\"13\" r=\"1.500\"/>",
            "<rect x=\"3\" y=\"6.500\" width=\"18\" height=\"12.500\" rx=\"2.600\"/><path d=\"M6 4.500h3.500\"/><rect x=\"12.600\" y=\"8.700\" width=\"6.200\" height=\"6.200\" rx=\"1.600\"/><circle cx=\"15.700\" cy=\"11.800\" r=\"1.500\"/><rect x=\"5.400\" y=\"9\" width=\"4.800\" height=\"5.600\" rx=\"0.900\"/>",
            "<rect x=\"3\" y=\"9.500\" width=\"12.500\" height=\"9.500\" rx=\"1.500\"/><path d=\"M15.500 13l5.500-2.200v7L15.500 15.600M5 9.500V6h8.500v3.500M6 12.800h3.500\"/>",
            "<path d=\"M3 7h6.500M14.500 7H21M6.200 7v1.800L9.500 11M17.800 7v1.800L14.500 11M9.800 14.500L8 18M14.200 14.500L16 18\"/><rect x=\"9.300\" y=\"10\" width=\"5.400\" height=\"4.500\" rx=\"1.600\"/><circle cx=\"12\" cy=\"17\" r=\"1.100\"/>",
            "<path d=\"M7.500 3.500H14l4 4V19a1.500 1.500 0 0 1-1.500 1.500h-9A1.500 1.500 0 0 1 6 19V5a1.500 1.500 0 0 1 1.500-1.500zM9.500 6.500V9M12 6.500V9\"/>",
            "<rect x=\"4\" y=\"5\" width=\"16\" height=\"14\" rx=\"2\"/><path d=\"M4 14.500h16M16.500 16.800h.6\"/>",
            "<path d=\"M12 5.500l6.500 7.500h-13zM5.500 17.500h13\"/>",
            "<path d=\"M3.500 6.500h6l2 2.300h9v9.700h-17z\"/>",
            "<path d=\"M4 7h9M17 7h3M4 17h3M11 17h9\"/><circle cx=\"15\" cy=\"7\" r=\"2\"/><circle cx=\"9\" cy=\"17\" r=\"2\"/>",
            "<rect x=\"4\" y=\"5\" width=\"16\" height=\"4\" rx=\"1\"/><rect x=\"4\" y=\"11\" width=\"16\" height=\"4\" rx=\"1\"/><path d=\"M4 19h16\"/>",
            "<path d=\"M12 4v7M7.500 6.800a7 7 0 1 0 9 0\"/>",
            "<path d=\"M5.500 12.500l4.200 4.200 8.800-9.200\"/>",
            "<path d=\"M9.500 6l6 6-6 6\"/>",
            "<path d=\"M7 10l5 5 5-5\"/>",
            "<path d=\"M12 5.500v13M5.500 12h13\"/>",
            "<path d=\"M7 7l10 10M17 7L7 17\"/>",
            "<circle cx=\"11\" cy=\"11\" r=\"5.500\"/><path d=\"M15.200 15.200L19.500 19.500\"/>",
            "<path d=\"M12 19V6M6.500 11.500L12 6l5.500 5.500\"/>",
            "<path d=\"M12 4.500l8.500 14.500h-17zM12 10v4M12 16.400v.2\"/>",
            "<path d=\"M5 5.500h14v10H5zM2.500 19h19\"/>",
            "<rect x=\"6\" y=\"3.500\" width=\"12\" height=\"17\" rx=\"1.500\"/><path d=\"M9 7h6M9 10h6M12 16.500v.2\"/>",
            "<path d=\"M3.500 5.500h17v13h-17zM8 5.500v13M16 5.500v13M3.500 12h17\"/>",
            "<path d=\"M10 14l4-4M8.5 11l-2.5 2.5a3.5 3.5 0 0 0 5 5L13.5 16M15.5 13l2.5-2.5a3.5 3.5 0 0 0-5-5L10.5 8\"/>",
            "<path d=\"M9 17.500V5.500l10-2v12\"/><circle cx=\"6.500\" cy=\"17.500\" r=\"2.500\"/><circle cx=\"16.500\" cy=\"15.500\" r=\"2.500\"/>",
        };

        public static readonly DeviceKind[] Devices = {
            new DeviceKind("mirrorless", "Mirrorless camera", Glyph.Mirrorless), new DeviceKind("action", "Action camera", Glyph.Action),
            new DeviceKind("cinema", "Cinema camera", Glyph.Cinema), new DeviceKind("drone", "Drone", Glyph.Drone),
            new DeviceKind("card", "Card", Glyph.Card), new DeviceKind("drive", "Drive", Glyph.Drive),
        };

        public static Glyph Device(string id)
        {
            foreach (var kind in Devices) if (kind.Id == id) return kind.Glyph;
            return Glyph.Card;
        }

        static readonly Dictionary<Glyph, Geometry> cache = new Dictionary<Glyph, Geometry>();

        public static Geometry Geometry(Glyph glyph)
        {
            Geometry found;
            if (cache.TryGetValue(glyph, out found)) return found;
            var group = new GeometryGroup();
            foreach (var e in XElement.Parse("<g>" + Svg[(int)glyph] + "</g>").Elements())
            {
                Func<string, double> n = delegate(string name)
                {
                    var a = e.Attribute(name);
                    return a == null ? 0 : double.Parse(a.Value, CultureInfo.InvariantCulture);
                };
                if (e.Name == "path") group.Children.Add(System.Windows.Media.Geometry.Parse(e.Attribute("d").Value));
                else if (e.Name == "circle") group.Children.Add(new EllipseGeometry(new Point(n("cx"), n("cy")), n("r"), n("r")));
                else group.Children.Add(new RectangleGeometry(new Rect(n("x"), n("y"), n("width"), n("height")), n("rx"), n("rx")));
            }
            group.Freeze();
            return cache[glyph] = group;
        }

        /// Decorative: give the control around it a name. No brush: follows the text color around it.
        public static Viewbox Icon(Glyph glyph, double size = 20, Brush brush = null)
        {
            var path = new Path
            {
                Data = Geometry(glyph), StrokeThickness = 1.5, StrokeLineJoin = PenLineJoin.Round,
                StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round
            };
            if (brush != null) path.Stroke = brush;
            else path.SetBinding(Shape.StrokeProperty, new Binding
            {
                Path = new PropertyPath(TextElement.ForegroundProperty),
                RelativeSource = new RelativeSource(RelativeSourceMode.Self)
            });
            var canvas = new Canvas { Width = 24, Height = 24 };
            canvas.Children.Add(path);
            return new Viewbox { Width = size, Height = size, Child = canvas };
        }

        /// The two play shapes of the logo.
        public static Viewbox Mark(double height = 14)
        {
            var canvas = new Canvas { Width = 268, Height = 234 };
            Action<double, Brush, double> draw = delegate(double left, Brush color, double edge)
            {
                var data = string.Format(CultureInfo.InvariantCulture, "M{0},38 L{0},196 L{1},117 Z", left, left + 128);
                canvas.Children.Add(new Path { Data = System.Windows.Media.Geometry.Parse(data), Fill = color, Stroke = color, StrokeThickness = edge, StrokeLineJoin = PenLineJoin.Round });
            };
            draw(22, Text, 40);
            draw(118, Ground, 76);
            draw(118, Accent, 40);
            return new Viewbox { Width = height * 268 / 234, Height = height, Child = canvas };
        }

        public static Border DeviceTile(Glyph glyph, double size = 40, Brush color = null)
        {
            return new Border
            {
                Width = size, Height = size, CornerRadius = new CornerRadius(size / 4), Background = Raised,
                Child = Icon(glyph, size * 0.6, color ?? Text), VerticalAlignment = VerticalAlignment.Center
            };
        }

        // ---- Controls

        public static TextBlock Label(string text, double size = 13, Brush brush = null, FontWeight? weight = null, bool wrap = false)
        {
            var block = new TextBlock { Text = text, FontSize = size, VerticalAlignment = VerticalAlignment.Center };
            if (brush != null) block.Foreground = brush;
            if (weight != null) block.FontWeight = weight.Value;
            if (wrap) block.TextWrapping = TextWrapping.Wrap;
            else block.TextTrimming = TextTrimming.CharacterEllipsis;
            return block;
        }

        /// style: "primary", "secondary" or "danger". name is what a screen reader says, when the text is not enough.
        public static Button Button(string text, string style, Action click, string name = null)
        {
            var button = new Button { Content = text, Style = Style(style) };
            if (name != null) AutomationProperties.SetName(button, name);
            if (click != null) button.Click += delegate { click(); };
            return button;
        }

        /// A square button holding only an icon. The label is spoken and shown as the tooltip.
        public static Button IconButton(Glyph glyph, string label, Action click, bool filled = false)
        {
            var button = new Button { Content = Icon(glyph, 17), Style = Style(filled ? "iconFilled" : "icon"), ToolTip = label };
            AutomationProperties.SetName(button, label);
            if (click != null) button.Click += delegate { click(); };
            return button;
        }

        public static CheckBox Toggle(string text, bool on, Action<bool> changed)
        {
            var box = new CheckBox { Content = text, IsChecked = on, Style = Style("toggle") };
            if (changed != null) box.Click += delegate { changed(box.IsChecked == true); };
            return box;
        }

        /// 3 px line, value 0 to 1. Blue while moving, white when done.
        public static ProgressBar Progress(double value)
        {
            var bar = new ProgressBar { Value = Math.Min(Math.Max(value, 0), 1) };
            if (value >= 1) bar.Foreground = Text;
            AutomationProperties.SetName(bar, "Progress, " + (int)(bar.Value * 100) + " percent");
            return bar;
        }

        public static Grid Search(string placeholder, out TextBox box)
        {
            var grid = new Grid();
            box = new TextBox { Tag = placeholder, Padding = new Thickness(30, 0, 8, 0) };
            AutomationProperties.SetName(box, placeholder);
            var icon = Icon(Glyph.Search, 15, Quiet);
            icon.HorizontalAlignment = HorizontalAlignment.Left;
            icon.Margin = new Thickness(10, 0, 0, 0);
            icon.IsHitTestVisible = false;
            grid.Children.Add(box);
            grid.Children.Add(icon);
            return grid;
        }

        /// Segmented tabs. Arrow keys and Space work as on any radio group.
        public static Border Tabs(string[] names, int selected, Action<int> changed)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal };
            var group = Guid.NewGuid().ToString();
            for (var i = 0; i < names.Length; i++)
            {
                var index = i;
                var tab = new RadioButton { Content = names[i], GroupName = group, IsChecked = i == selected, Style = Style("tab") };
                tab.Checked += delegate { if (changed != null) changed(index); };
                row.Children.Add(tab);
            }
            return new Border { Background = Raised, CornerRadius = new CornerRadius(8), Padding = new Thickness(3), Child = row, HorizontalAlignment = HorizontalAlignment.Left };
        }

        /// The dark card: Surface with 12 px corners.
        public static Border Card(UIElement content, double padding = 12)
        {
            return new Border { Background = Surface, CornerRadius = new CornerRadius(12), Padding = new Thickness(padding), Child = content };
        }

        public static StackPanel Stack(params UIElement[] children)
        {
            var panel = new StackPanel();
            foreach (var child in children) panel.Children.Add(child);
            return panel;
        }

        /// The small wheel of work in progress.
        public static FrameworkElement Spinner(double size = 16)
        {
            var turn = new RotateTransform(0, size / 2, size / 2);
            var arc = new Path
            {
                Data = System.Windows.Media.Geometry.Parse("M8,1.5 A6.5,6.5 0 1 1 1.5,8"), Stroke = Quiet, StrokeThickness = 2,
                StrokeStartLineCap = PenLineCap.Round, StrokeEndLineCap = PenLineCap.Round, Width = 16, Height = 16
            };
            var view = new Viewbox { Width = size, Height = size, Child = arc, RenderTransform = turn, VerticalAlignment = VerticalAlignment.Center };
            turn.BeginAnimation(RotateTransform.AngleProperty, new System.Windows.Media.Animation.DoubleAnimation(0, 360, TimeSpan.FromSeconds(0.9))
            {
                RepeatBehavior = System.Windows.Media.Animation.RepeatBehavior.Forever
            });
            return view;
        }

        // ---- Windows: always black, title bar too

        [DllImport("dwmapi.dll")]
        static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);

        public static void Dark(Window window)
        {
            window.Background = Ground;
            window.Foreground = Text;
            window.FontFamily = Font;
            window.FontSize = 13;
            window.UseLayoutRounding = true;
            window.SnapsToDevicePixels = true;
            TextOptions.SetTextFormattingMode(window, TextFormattingMode.Display);
            window.SourceInitialized += delegate
            {
                var handle = new WindowInteropHelper(window).Handle;
                int on = 1, round = 2, caption = 0x0C0B0B;  // BGR
                DwmSetWindowAttribute(handle, 20, ref on, 4);
                DwmSetWindowAttribute(handle, 33, ref round, 4);
                DwmSetWindowAttribute(handle, 35, ref caption, 4);
            };
        }

        /// A fixed-size dialog window in the app's look. Height 0: as tall as its content.
        public static void Dialog(Window window, string title, double width, double height)
        {
            Dark(window);
            window.Title = title;
            window.ResizeMode = ResizeMode.CanMinimize;
            window.WindowStartupLocation = WindowStartupLocation.CenterScreen;
            var icon = System.IO.Path.Combine(Paths.AppDir, "multflow.ico");
            if (System.IO.File.Exists(icon)) window.Icon = System.Windows.Media.Imaging.BitmapFrame.Create(new Uri(icon));
            var body = new Grid { Width = width };
            if (height > 0) body.Height = height;
            window.SizeToContent = SizeToContent.WidthAndHeight;
            window.Content = body;
        }
    }
}
