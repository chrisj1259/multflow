// The Settings window (mac/Settings.swift). Stub: replace the body.
using System.Windows;
using System.Windows.Controls;

namespace Multflow
{
    public class SettingsWindow : Window
    {
        /// select: "connection" on first launch, else null.
        public SettingsWindow(AppState app, string select)
        {
            Theme.Dialog(this, "Settings", 760, 500);
            ((Grid)Content).Children.Add(new ConnectionPage(app));
        }
    }
}
