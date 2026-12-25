// The Import window (mac/Import.swift). Stub: replace the body.
using System.Windows;
using System.Windows.Controls;

namespace Multflow
{
    public class ImportWindow : Window
    {
        public ImportWindow(AppState app, Card card)
        {
            Theme.Dialog(this, "Import", 460, 0);
            ((Grid)Content).Children.Add(Theme.Label("Import from " + card.name, 13, Theme.Quiet));
        }
    }
}
