// Stand-in for GitHub CLI, used by test-install.ps1. It answers only the exact calls Updates.cs makes,
// for the tag in feed\expected-tag.txt; anything else is logged as REFUSED and fails.
using System; using System.IO;
class P {
    const string Repo = "chrisj1259/multflow";
    static int Main(string[] a) {
        var feed = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "feed");
        var call = string.Join(" ", a);
        if (a.Length == 2 && a[0] == "api" && a[1] == "repos/" + Repo + "/releases?per_page=100") {
            Log(feed, call);
            var bytes = File.ReadAllBytes(Path.Combine(feed, "releases.json"));
            Console.OpenStandardOutput().Write(bytes, 0, bytes.Length);
            return 0;
        }
        var updates = Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), @"multflow\updates") + "\\";
        if (a.Length == 9 && a[0] == "release" && a[1] == "download"
            && a[2] == File.ReadAllText(Path.Combine(feed, "expected-tag.txt")).Trim()
            && a[3] == "--repo" && a[4] == Repo && a[5] == "--pattern"
            && (a[6] == "multflow-setup.exe" || a[6] == "multflow-windows-update.json")
            && a[7] == "--dir" && a[8].StartsWith(updates, StringComparison.OrdinalIgnoreCase)) {
            Log(feed, call);
            File.Copy(Path.Combine(feed, a[6]), Path.Combine(a[8], a[6]));
            return 0;
        }
        Log(feed, "REFUSED " + call);
        return 1;
    }
    static void Log(string feed, string line) { File.AppendAllText(Path.Combine(feed, "log.txt"), line + "\r\n"); }
}
