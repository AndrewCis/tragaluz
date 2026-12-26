// SPDX-License-Identifier: GPL-3.0-or-later
// Tragaluz-Setup.exe: puts Tragaluz in a folder of the person's own, with everything it needs, leaves a shortcut and opens it.
// It asks for no administrator rights and changes nothing else in Windows: no registry, no services, no drivers. It never touches the camera.
// The folder `reports` is never replaced nor deleted: what is in it is needed to take the permanent version out of the camera.
//
//   Tragaluz-Setup.exe [/dir FOLDER] [/links FOLDER] [/quiet]        /quiet: no window, and it does not open Tragaluz
//
// What comes back: 0 done, 1 it could not, 2 Tragaluz is open.
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Tragaluz Setup")]
[assembly: AssemblyProduct("Tragaluz")]
[assembly: AssemblyDescription("3:2 open gate for the Sony ZV-E1. Unofficial, not related to Sony")]
[assembly: AssemblyCopyright("GPL-3.0-or-later")]

class Busy : Exception { }

static class Put
{
    public const string List = "installed.txt";                 // what this program put in the folder: only that is replaced
    static readonly string[] Theirs = { "reports", ".venv", ".git" };

    public static string Home()
    {
        string user = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        foreach (string name in new[] { "Tragaluz", "Tragaluz ZV-E1", "Tragaluz ZV-E1 2" })
        {
            string d = Path.Combine(user, name);
            if (!Directory.Exists(d) || File.Exists(Path.Combine(d, List)) || !Directory.EnumerateFileSystemEntries(d).Any()) return d;
        }
        throw new IOException(Path.Combine(user, "Tragaluz"));
    }

    // The window holds this name while it is open, and it does not close in the middle of a step.
    public static bool Open(string dir)
    {
        Mutex m;
        if (!Mutex.TryOpenExisting("Tragaluz ZV-E1 " + dir.ToLowerInvariant().Replace('\\', '/'), out m)) return false;
        m.Dispose();
        return true;
    }

    static Stream Payload() { return Assembly.GetExecutingAssembly().GetManifestResourceStream("payload.zip"); }

    static void Away(string d)
    {
        for (int i = 0; Directory.Exists(d); i++)
        {
            try { Directory.Delete(d, true); }
            catch (Exception) { if (i > 20) throw; Thread.Sleep(100); }          // an antivirus looks at new files for a moment
        }
    }

    static void Move(string from, string to)
    {
        for (int i = 0; ; i++)
        {
            try { if (Directory.Exists(from)) Directory.Move(from, to); else File.Move(from, to); return; }
            catch (Exception) { if (i > 20) throw; Thread.Sleep(100); }
        }
    }

    // Everything is unpacked beside the old version, and only then do they change places. If something fails, the old one comes back.
    public static void All(string dir, Action<int> tell)
    {
        if (Open(dir)) throw new Busy();
        string fresh = Path.Combine(dir, ".new"), old = Path.Combine(dir, ".old"), list = Path.Combine(dir, List);
        Directory.CreateDirectory(dir);
        Back(dir, old);                                         // a change of places that was cut in half another time
        Away(fresh);
        Directory.CreateDirectory(fresh);
        using (Stream s = Payload())
        {
            using (SHA256 h = SHA256.Create())
                if (BitConverter.ToString(h.ComputeHash(s)).Replace("-", "").ToLowerInvariant() != Whole.Sum) throw new IOException("this file is damaged: download it again");
            s.Position = 0;
            using (var zip = new ZipArchive(s, ZipArchiveMode.Read))
            {
                long all = zip.Entries.Sum(e => e.Length + 4096), done = 0;
                foreach (ZipArchiveEntry e in zip.Entries)
                {
                    string to = Path.GetFullPath(Path.Combine(fresh, e.FullName.Replace('/', '\\')));
                    if (!to.StartsWith(fresh + "\\", StringComparison.OrdinalIgnoreCase)) throw new IOException(e.FullName);
                    if (Theirs.Contains(e.FullName.Split('/')[0])) throw new IOException(e.FullName);
                    Directory.CreateDirectory(Path.GetDirectoryName(to));
                    using (Stream i = e.Open()) using (Stream o = File.Create(to)) i.CopyTo(o);
                    if (new FileInfo(to).Length != e.Length) throw new IOException(e.FullName);
                    done += e.Length + 4096;
                    tell((int)(done * 92 / all));
                }
            }
        }
        string[] now = Directory.GetFileSystemEntries(fresh).Select(Path.GetFileName).ToArray();
        string[] before = File.Exists(list) ? File.ReadAllLines(list, Encoding.UTF8).Where(x => x.Length > 0 && x.IndexOfAny(Path.GetInvalidFileNameChars()) < 0 && !Theirs.Contains(x) && x != "." && x != "..").ToArray() : new string[0];
        if (Open(dir)) throw new Busy();
        Directory.CreateDirectory(old);
        try
        {
            foreach (string x in now.Union(before))
            {
                string at = Path.Combine(dir, x);
                if (Directory.Exists(at) || File.Exists(at)) Move(at, Path.Combine(old, x));
            }
            foreach (string x in now) Move(Path.Combine(fresh, x), Path.Combine(dir, x));
            File.WriteAllLines(list, now, new UTF8Encoding(false));
        }
        catch (Exception)
        {
            Back(dir, old);
            throw;
        }
        tell(97);
        File.WriteAllText(Path.Combine(old, List + ".done"), "");              // from here on the new one is the good one
        try { Away(old); Away(fresh); } catch (Exception) { }  // what is left goes the next time
        tell(100);
    }

    static void Back(string dir, string old)
    {
        if (!Directory.Exists(old)) return;
        if (!File.Exists(Path.Combine(old, List + ".done")))
            foreach (string x in Directory.GetFileSystemEntries(old))
            {
                string at = Path.Combine(dir, Path.GetFileName(x));
                if (Directory.Exists(at)) Away(at);
                else if (File.Exists(at)) File.Delete(at);
                Move(x, at);
            }
        Away(old);
    }

    public static ProcessStartInfo Line(string dir)
    {
        return new ProcessStartInfo(Path.Combine(dir, @"python\pythonw.exe"), @"-I -B -X utf8 window\tragaluz.py") { WorkingDirectory = dir, UseShellExecute = false };
    }

    public static void Link(string folder, string dir)
    {
        Directory.CreateDirectory(folder);
        var link = (IShellLinkW)new ShellLink();
        ProcessStartInfo p = Line(dir);
        link.SetPath(p.FileName);
        link.SetArguments(p.Arguments);
        link.SetWorkingDirectory(dir);
        link.SetIconLocation(Path.Combine(dir, @"window\art\icon.ico"), 0);
        link.SetDescription("3:2 open gate, Sony ZV-E1");
        ((System.Runtime.InteropServices.ComTypes.IPersistFile)link).Save(Path.Combine(folder, "Tragaluz.lnk"), true);
    }

    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class ShellLink { }

    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int n, IntPtr d, uint f);
        void GetIDList(out IntPtr p);
        void SetIDList(IntPtr p);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int n);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int n);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int n);
        void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string s);
        void GetHotkey(out short k);
        void SetHotkey(short k);
        void GetShowCmd(out int c);
        void SetShowCmd(int c);
        void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int n, out int i);
        void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string s, int i);
        void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string s, uint r);
        void Resolve(IntPtr w, uint f);
        void SetPath([MarshalAs(UnmanagedType.LPWStr)] string s);
    }
}

// The room of the window, with one line of words and how far it is.
class Room : Form
{
    readonly Image wall;
    readonly string words;
    readonly float k;
    int done;
    public Exception Bad;

    public Room(string dir, string[] links, string words)
    {
        this.words = words;
        using (Graphics g = CreateGraphics()) k = g.DpiX / 96f;
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("wall.png")) wall = Image.FromStream(new MemoryStream(Read(s)));
        Text = "Tragaluz";
        Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size((int)(624 * k), (int)(396 * k));
        DoubleBuffered = true;
        var work = new BackgroundWorker { WorkerReportsProgress = true };
        work.DoWork += (s, e) =>
        {
            Put.All(dir, n => work.ReportProgress(n));
            foreach (string l in links) try { Put.Link(l, dir); } catch (Exception) { }          // without a shortcut there is still Tragaluz.cmd in the folder
        };
        work.ProgressChanged += (s, e) => { if (e.ProgressPercentage != done) { done = e.ProgressPercentage; Invalidate(); } };
        work.RunWorkerCompleted += (s, e) => { Bad = e.Error; busy = false; Close(); };
        Shown += (s, e) => work.RunWorkerAsync();
        FormClosing += (s, e) => e.Cancel = busy;               // it takes seconds, and it does not stop half way
    }

    bool busy = true;

    static byte[] Read(Stream s) { using (var m = new MemoryStream()) { s.CopyTo(m); return m.ToArray(); } }

    protected override void OnPaint(PaintEventArgs e)
    {
        Graphics g = e.Graphics;
        g.InterpolationMode = InterpolationMode.HighQualityBicubic;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        g.DrawImage(wall, 0, 0, ClientSize.Width, ClientSize.Height);
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;
        Color ink = Color.FromArgb(0x10, 0x1B, 0x26);
        using (var big = new Font("Bahnschrift SemiBold Condensed", 26 * k, GraphicsUnit.Pixel)) TextRenderer.DrawText(g, "Tragaluz", big, new Point((int)(47 * k), (int)(66 * k)), ink);
        using (var small = new Font("Segoe UI", 13 * k, GraphicsUnit.Pixel)) TextRenderer.DrawText(g, words, small, new Rectangle((int)(50 * k), (int)(108 * k), (int)(240 * k), (int)(60 * k)), ink, TextFormatFlags.WordBreak);
        var bar = new RectangleF(54 * k, 172 * k, 226 * k, 6 * k);
        using (var b = new SolidBrush(Color.FromArgb(60, ink))) g.FillRectangle(b, bar);
        using (var b = new SolidBrush(ink)) g.FillRectangle(b, bar.X, bar.Y, bar.Width * done / 100f, bar.Height);
    }
}

static class Setup
{
    // getting ready, it is open, it could not
    static readonly Dictionary<string, string[]> Words = new Dictionary<string, string[]> {
        { "en", new[] { "Getting everything ready. It takes a few seconds.", "Tragaluz is open. Close it and press OK.", "Tragaluz could not be installed:" } },
        { "es", new[] { "Preparando todo. Tarda unos segundos.", "Tragaluz está abierto. Ciérralo y presiona Aceptar.", "No se pudo instalar Tragaluz:" } },
        { "pt", new[] { "Preparando tudo. Leva alguns segundos.", "O Tragaluz está aberto. Feche-o e pressione OK.", "Não foi possível instalar o Tragaluz:" } },
        { "fr", new[] { "Préparation en cours. Cela prend quelques secondes.", "Tragaluz est ouvert. Fermez-le et appuyez sur OK.", "Impossible d'installer Tragaluz :" } },
        { "de", new[] { "Alles wird vorbereitet. Das dauert ein paar Sekunden.", "Tragaluz ist geöffnet. Schließ es und drück OK.", "Tragaluz konnte nicht installiert werden:" } },
        { "it", new[] { "Preparo tutto. Ci vogliono pochi secondi.", "Tragaluz è aperto. Chiudilo e premi OK.", "Impossibile installare Tragaluz:" } },
        { "ru", new[] { "Подготовка. Это займёт несколько секунд.", "Tragaluz открыт. Закройте его и нажмите OK.", "Не удалось установить Tragaluz:" } },
        { "ja", new[] { "準備しています。数秒かかります。", "Tragaluzが開いています。閉じてからOKを押してください。", "Tragaluzをインストールできませんでした：" } },
        { "ko", new[] { "준비하는 중입니다. 몇 초 걸립니다.", "Tragaluz가 열려 있습니다. 닫은 다음 확인을 누르세요.", "Tragaluz를 설치하지 못했습니다:" } },
        { "zh", new[] { "正在准备，需要几秒钟。", "Tragaluz 正在运行。请关闭它，然后按“确定”。", "无法安装 Tragaluz：" } } };

    static string After(string[] a, string name)
    {
        int i = Array.FindIndex(a, x => x.Equals(name, StringComparison.OrdinalIgnoreCase));
        return i >= 0 && i + 1 < a.Length ? Path.GetFullPath(a[i + 1]) : null;
    }

    [STAThread]
    static int Main(string[] a)
    {
        bool quiet = a.Any(x => x.Equals("/quiet", StringComparison.OrdinalIgnoreCase));
        string[] w;
        if (!Words.TryGetValue(CultureInfo.CurrentUICulture.TwoLetterISOLanguageName, out w)) w = Words["en"];
        Application.EnableVisualStyles();
        try
        {
            string dir = After(a, "/dir") ?? Put.Home(), to = After(a, "/links");
            string[] links = to != null ? new[] { to } : new[] { Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), Environment.GetFolderPath(Environment.SpecialFolder.Programs) };
            if (quiet)
            {
                Put.All(dir, n => { });
                if (to != null) Put.Link(to, dir);
                return 0;
            }
            for (; ; )
            {
                var room = new Room(dir, links, w[0]);
                Application.Run(room);
                if (room.Bad == null) break;
                if (!(room.Bad is Busy)) throw room.Bad;
                if (MessageBox.Show(w[1], "Tragaluz", MessageBoxButtons.OKCancel, MessageBoxIcon.Information) != DialogResult.OK) return 2;
            }
            Process.Start(Put.Line(dir)).Dispose();
            return 0;
        }
        catch (Busy) { return 2; }
        catch (Exception e)
        {
            if (quiet) Console.Error.WriteLine(e);
            else MessageBox.Show(w[2] + "\n\n" + e.Message, "Tragaluz", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
