// The Connection page and the folder check (mac/Connection.swift). Stubs: replace the bodies.
using System.Windows;
using System.Windows.Controls;

namespace Multflow
{
    public class ConnectionPage : UserControl
    {
        public ConnectionPage(AppState app) { Content = Theme.Label("Connection", 13, Theme.Quiet); }
    }

    /// Which folders are projects. Close it when answered or put off.
    public class FolderCheckWindow : Window
    {
        public FolderCheckWindow(AppState app, Folders found)
        {
            Theme.Dialog(this, "Projects", 460, 0);
            ((Grid)Content).Children.Add(Theme.Label("Folders", 13, Theme.Quiet));
        }
    }
}
