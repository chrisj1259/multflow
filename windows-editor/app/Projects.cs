// The Projects window (mac/Projects.swift). Stub: replace the body.
using System.Windows;
using System.Windows.Controls;

namespace Multflow
{
    public class ProjectsWindow : Window
    {
        public ProjectsWindow(AppState app)
        {
            Theme.Dialog(this, "Projects", 680, 430);
            ((Grid)Content).Children.Add(Theme.Label("Projects", 13, Theme.Quiet));
        }
    }
}
