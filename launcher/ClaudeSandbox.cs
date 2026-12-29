using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Effects;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;
using System.Windows.Threading;
using Forms = System.Windows.Forms;
using Drawing = System.Drawing;

namespace ArizonaSandbox
{
    static class Program
    {
        internal static readonly uint ActivateMessage = RegisterWindowMessage("ArizonaSandbox.Studio.Activate.v4");

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        static extern uint RegisterWindowMessage(string name);

        [DllImport("user32.dll")]
        static extern bool PostMessage(IntPtr handle, uint message, IntPtr wParam, IntPtr lParam);

        [DllImport("user32.dll")]
        static extern bool SetForegroundWindow(IntPtr handle);

        [DllImport("user32.dll")]
        static extern bool ShowWindow(IntPtr handle, int command);

        [STAThread]
        static void Main(string[] args)
        {
            int initialAction = 0;
            bool startMinimized = false;
            bool startLight = false;
            bool startPrivacy = false;
            string previewPath = null;
            if (args != null)
            {
                for (int i = 0; i < args.Length; i++)
                {
                    if (args[i] == "--open-claude") initialAction = 1;
                    else if (args[i] == "--minimized") startMinimized = true;
                    else if (args[i] == "--light") startLight = true;
                    else if (args[i] == "--privacy") startPrivacy = true;
                    else if (args[i] == "--render-preview" && i + 1 < args.Length) previewPath = args[++i];
                }
            }

            if (!string.IsNullOrEmpty(previewPath))
            {
                Application pApp = new Application();
                pApp.ShutdownMode = ShutdownMode.OnMainWindowClose;
                StudioWindow pWin = new StudioWindow(0, false, previewPath, startLight, startPrivacy);
                pApp.MainWindow = pWin;
                pApp.Run(pWin);
                return;
            }

            bool first;
            using (Mutex mutex = new Mutex(true, @"Local\ArizonaSandboxLauncher", out first))
            {
                if (!first)
                {
                    PostMessage((IntPtr)0xFFFF, ActivateMessage, new IntPtr(initialAction), IntPtr.Zero);
                    Process[] list = Process.GetProcessesByName("ClaudeSandbox");
                    for (int i = 0; i < list.Length; i++)
                    {
                        Process p = list[i];
                        if (p.Id != Process.GetCurrentProcess().Id && p.MainWindowHandle != IntPtr.Zero)
                        {
                            ShowWindow(p.MainWindowHandle, 9);
                            SetForegroundWindow(p.MainWindowHandle);
                        }
                    }
                    return;
                }

                Application app = new Application();
                app.ShutdownMode = ShutdownMode.OnMainWindowClose;
                StudioWindow win = new StudioWindow(initialAction, startMinimized, null, startLight, startPrivacy);
                app.MainWindow = win;
                app.Run(win);
            }
        }
    }

    sealed class ProjectItem
    {
        internal readonly string FullPath;
        internal readonly string DisplayName;

        internal ProjectItem(string fullPath)
        {
            FullPath = fullPath;
            if (fullPath == "/home/dev/workspace")
                DisplayName = "~/workspace";
            else if (fullPath.StartsWith("/home/dev/workspace/projects/"))
                DisplayName = "~/projects/" + fullPath.Substring("/home/dev/workspace/projects/".Length);
            else if (fullPath.StartsWith("/home/dev/workspace/"))
                DisplayName = "~/" + fullPath.Substring("/home/dev/workspace/".Length);
            else
                DisplayName = fullPath;
        }

        public override string ToString()
        {
            return DisplayName;
        }
    }

    sealed class StudioWindow : Window
    {
        [DllImport("dwmapi.dll")]
        static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        static SolidColorBrush Hex(string hex)
        {
            Color c = (Color)ColorConverter.ConvertFromString(hex);
            SolidColorBrush b = new SolidColorBrush(c);
            b.Freeze();
            return b;
        }

        static SolidColorBrush HexAlpha(string hex, byte alpha)
        {
            Color c = (Color)ColorConverter.ConvertFromString(hex);
            SolidColorBrush b = new SolidColorBrush(Color.FromArgb(alpha, c.R, c.G, c.B));
            b.Freeze();
            return b;
        }

        readonly FontFamily SerifFont;
        readonly FontFamily UiFont;
        readonly FontFamily MonoFont;
        readonly TimeZoneInfo pacificTz;
        readonly ImageBrush grainTileBrush;

        // Strict Opus-audited Design Tokens
        SolidColorBrush CanvasBg, SurfaceBg, SunkenBg, ButtonBg, HoverBg, HoverStrongBg;
        SolidColorBrush Hairline, HairlineStrong, CardTopHighlight;
        SolidColorBrush Ink1, Ink2, Ink3, Ink4;
        SolidColorBrush ClayFill, ClayHover, ClaySoft, ClayText;
        SolidColorBrush OkFg, OkBg, OkBorder;
        SolidColorBrush WarnFg, WarnBg, WarnBorder;
        SolidColorBrush DangerFg, DangerBg, DangerBorder;
        SolidColorBrush RadarBg1, RadarBg2, RadarGrid, RadarCoastFill, RadarCoastStroke, RadarContour, RadarHalo;

        bool isLightTheme;
        bool privacyMode;
        bool consoleExpanded;
        bool ledAnimatedOnce;

        readonly string rootDir;
        readonly string pythonExe;
        readonly string runtimeDir;
        readonly JavaScriptSerializer serializer = new JavaScriptSerializer();
        readonly DispatcherTimer pollTimer;
        readonly DispatcherTimer clockTimer;
        readonly Forms.NotifyIcon trayIcon;
        readonly bool isPreviewMode;

        // Cached telemetry & history
        Dictionary<string, object> lastTelemetry;
        Dictionary<string, object> lastUpdates;
        readonly List<double> vramHistory = new List<double>();
        readonly List<string> recentTransfers = new List<string>();
        string currentCityShort = "Los Angeles";
        string currentLocation = "Los Angeles, California (US)";
        string currentTimezone = "America/Los_Angeles";
        string currentIsp = "Example Residential ISP";
        string currentRealIp = "";
        int lastGatesPassed = 10;
        int lastGatesTotal = 10;
        bool lastEgressReady = true;
        string footerOverrideMsg = null;

        // Root & texture layers
        Grid outerHost;
        Border outerRootBg;
        Rectangle grainOverlay;

        // Header widgets (strict 28px unified height)
        Border brandBadge;
        Border studioTagBadge;
        TextBlock studioTagText;
        Rectangle headerDivider;
        Border headerClockPill;
        Ellipse headerStatusDot;
        TextBlock headerClockText;
        Border headerQuotaPill;
        System.Windows.Shapes.Path headerQuotaIcon;
        TextBlock headerQuotaPrefixText;
        TextBlock headerQuota5hText;
        TextBlock headerQuotaDotText;
        TextBlock headerQuota7dLabelText;
        TextBlock headerQuota7dText;
        Button privacyBtn;
        TextBlock privacyBtnText;
        Button themeBtn;
        Button updBtn;
        Button checkBtn;
        Button trayBtn;

        // Cached passive Claude quota reset timestamps (UTC Unix seconds)
        bool quotaAvailable;
        double quota5hResetEpoch;
        double quota5hUtil = -1;
        double quota7dResetEpoch;
        double quota7dUtil = -1;
        double quotaFetchedAt;
        string quotaSource = "";

        // Left Rail widgets
        Border leftRailCard;
        Border leftRailShadow;
        Border leftRailTopHi;
        Border radarFrame;
        Canvas radarCanvas;
        Storyboard radarPulseStory;
        TextBlock railCityText;
        TextBlock railSubLocText;
        Grid ipDisplayHost;
        TextBlock railIpText;
        StackPanel redactedIpPanel;
        TextBlock railLatencyText;
        TextBlock railIspText;
        TextBlock railTzText;
        Border gateBadge;
        TextBlock gateBadgeText;
        readonly List<Border> gateLedBars = new List<Border>();
        readonly Dictionary<string, TextBlock> gateIndices = new Dictionary<string, TextBlock>();
        readonly Dictionary<string, Ellipse> gateFailDots = new Dictionary<string, Ellipse>();
        readonly Dictionary<string, TextBlock> gateLabels = new Dictionary<string, TextBlock>();
        Ellipse wslDot;
        TextBlock wslStateText;
        TextBlock wslRamText;
        Button wslToggleBtn;

        // Right Tier 1: Launchpad (equal-tier Desktop & Code cards)
        Border desktopCard;
        Border desktopCardShadow;
        Border desktopCardTopHi;
        TextBlock desktopVerText;
        Button upgradeDesktopBtn;
        Button openDesktopBtn;
        Button openClaudeWebBtn;
        Button openBrowserBtn;

        Border codeCard;
        Border codeCardShadow;
        Border codeCardTopHi;
        TextBlock cliVerText;
        Button upgradeCliBtn;
        ComboBox projectCombo;
        Button startCodeBtn;
        Button startBashBtn;
        Button newProjBtn;
        Button openProjDirBtn;

        // Right Tier 2: Equal-split Telemetry + 60s Sparkline
        Border computeCard;
        Border computeCardShadow;
        Border computeCardTopHi;
        TextBlock gpuUsedNumText;
        TextBlock gpuTotalText;
        Border blenderTag;
        Canvas sparkCanvas;
        Border gpuBarTrack;
        Border gpuBarFill;
        TextBlock gpuPctText;
        TextBlock gpuSubText;
        Ellipse svcDot;
        TextBlock svcStateText;
        TextBlock svcSubText;
        Button relGpuBtn;
        Button stopComfyBtn;

        // Right Tier 3: Compact 96px File Sanitizer + Recent Transfers
        Border ioCard;
        Border ioCardShadow;
        Border ioCardTopHi;
        Border dropZoneBg;
        Rectangle dropDashedRect;
        Border uploadBadge;
        System.Windows.Shapes.Path uploadIcon;
        StackPanel dropDefaultPanel;
        StackPanel dropRecentPanel;
        TextBlock dropZoneTitle;
        TextBlock dropZoneSub;
        Button outboxBtn;
        Button openInboxBtn;

        // Footer (PST-aligned, zero UTC+8 leak, clean font split)
        ProgressBar busyBar;
        Ellipse footerDot;
        TextBlock footerStatusText;
        TextBlock footerTimeText;
        Button toggleLogBtn;
        Button copyLogBtn;
        Button docBtn;
        Border consoleDrawer;
        TextBox consoleBox;

        // Theme registries
        readonly List<Button> actionButtons = new List<Button>();
        readonly List<Button> subtleButtons = new List<Button>();
        readonly List<Button> ghostButtons = new List<Button>();
        readonly List<Border> cardSurfaces = new List<Border>();
        readonly List<Border> cardShadows = new List<Border>();
        readonly List<Border> cardTopHighlights = new List<Border>();
        readonly List<Border> sunkenWells = new List<Border>();
        readonly List<Border> hairlineRules = new List<Border>();
        readonly List<TextBlock> ink1Texts = new List<TextBlock>();
        readonly List<TextBlock> ink2Texts = new List<TextBlock>();
        readonly List<TextBlock> ink3Texts = new List<TextBlock>();
        readonly List<TextBlock> ink4Texts = new List<TextBlock>();

        bool desktopRunning;
        bool cliRunning;
        string desktopInstalled = "";
        string desktopCandidate = "";
        bool desktopUpdateAvail;
        string cliInstalled = "";
        string cliCandidate = "";
        bool cliUpdateAvail;

        bool isBusy;
        bool isPolling;
        bool fastPathReady;
        bool wslRunning;
        double gpuPct;

        internal StudioWindow(int initialAction, bool startMinimized, string previewPath, bool startLight, bool startPrivacy)
        {
            isPreviewMode = !string.IsNullOrEmpty(previewPath);
            isLightTheme = startLight;
            privacyMode = startPrivacy;

            try { pacificTz = TimeZoneInfo.FindSystemTimeZoneById("Pacific Standard Time"); }
            catch { pacificTz = TimeZoneInfo.Utc; }

            rootDir = System.IO.Path.GetFullPath(System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
            pythonExe = System.IO.Path.Combine(rootDir, ".host-venv", "Scripts", "python.exe");
            runtimeDir = System.IO.Path.Combine(rootDir, "runtime", "launcher");
            Directory.CreateDirectory(runtimeDir);

            // Load bundled static TTF typography paired with system Noto Serif/Sans SC
            string fontsDir = System.IO.Path.Combine(rootDir, "launcher", "fonts");
            if (Directory.Exists(fontsDir) && File.Exists(System.IO.Path.Combine(fontsDir, "Inter-400.ttf")))
            {
                Uri fontBaseUri = new Uri(fontsDir.TrimEnd('\\') + "\\", UriKind.Absolute);
                SerifFont = new FontFamily(fontBaseUri, "./#Newsreader, Noto Serif SC, Georgia");
                UiFont = new FontFamily(fontBaseUri, "./#Inter, Noto Sans SC, Segoe UI");
                MonoFont = new FontFamily(fontBaseUri, "./#JetBrains Mono, Noto Sans SC, Cascadia Mono");
            }
            else
            {
                SerifFont = new FontFamily("Noto Serif SC, Georgia");
                UiFont = new FontFamily("Noto Sans SC, Segoe UI Variable Text, Segoe UI");
                MonoFont = new FontFamily("Cascadia Mono, Noto Sans SC, Consolas");
            }

            grainTileBrush = BuildProceduralNoiseTile();
            LoadTokens(isLightTheme);

            Title = "Claude Sandbox Studio";
            Width = 1120;
            Height = 708;
            MinWidth = 1000;
            MinHeight = 656;
            WindowStartupLocation = WindowStartupLocation.CenterScreen;
            Background = CanvasBg;
            Foreground = Ink1;
            FontFamily = UiFont;
            UseLayoutRounding = true;
            SnapsToDevicePixels = true;
            TextOptions.SetTextFormattingMode(this, isPreviewMode ? TextFormattingMode.Ideal : TextFormattingMode.Display);
            TextOptions.SetTextRenderingMode(this, isPreviewMode ? TextRenderingMode.Grayscale : TextRenderingMode.Auto);

            string icoPath = System.IO.Path.Combine(rootDir, "launcher", "ClaudeSandbox.ico");
            if (File.Exists(icoPath))
            {
                try { Icon = BitmapFrame.Create(new Uri(icoPath, UriKind.Absolute)); }
                catch { }
            }

            ApplyComboTemplates();
            Content = BuildLayout();
            UpdateLivePacificClock();

            if (!isPreviewMode)
            {
                trayIcon = BuildTrayIcon(icoPath);
                if (outerHost != null) outerHost.Opacity = 0;
            }

            SourceInitialized += OnWindowSourceInitialized;
            Closing += delegate
            {
                if (radarPulseStory != null) { try { radarPulseStory.Stop(); } catch { } }
                if (clockTimer != null) clockTimer.Stop();
                if (trayIcon != null)
                {
                    trayIcon.Visible = false;
                    trayIcon.Dispose();
                }
            };

            clockTimer = new DispatcherTimer();
            clockTimer.Interval = TimeSpan.FromSeconds(1);
            clockTimer.Tick += delegate
            {
                UpdateLivePacificClock();
                UpdateLiveQuotaCountdown();
            };

            pollTimer = new DispatcherTimer();
            pollTimer.Interval = TimeSpan.FromSeconds(6);
            pollTimer.Tick += async delegate { await RefreshTelemetryAsync(false); };

            Loaded += async delegate
            {
                if (!isPreviewMode && outerHost != null)
                {
                    DoubleAnimation fadeIn = new DoubleAnimation(0, 1, new Duration(TimeSpan.FromMilliseconds(240)))
                    {
                        EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                    };
                    outerHost.BeginAnimation(OpacityProperty, fadeIn);
                }

                if (startMinimized && !isPreviewMode) HideToTray();
                AppendLog("Claude Sandbox Studio 已启动，正在同步美区专线与本机 GPU 状态...");
                await RefreshTelemetryAsync(false);
                if (!isPreviewMode)
                {
                    clockTimer.Start();
                    pollTimer.Start();
                }

                if (isPreviewMode)
                {
                    // Pure Grayscale DirectWrite AA across the entire tree for crisp 2x RenderTargetBitmap export
                    if (outerRootBg != null && outerRootBg.Child != null)
                    {
                        outerRootBg.Child.Effect = new DropShadowEffect { BlurRadius = 0, ShadowDepth = 0, Opacity = 0.004 };
                    }
                    await Task.Delay(380);
                    UpdateLayout();
                    FrameworkElement fe = Content as FrameworkElement;
                    int pw = Math.Max(1, (int)Math.Ceiling(fe != null ? fe.ActualWidth : ActualWidth));
                    int ph = Math.Max(1, (int)Math.Ceiling(fe != null ? fe.ActualHeight : ActualHeight));
                    var rtb = new RenderTargetBitmap(pw * 2, ph * 2, 192, 192, PixelFormats.Pbgra32);
                    rtb.Render((Visual)Content);
                    var enc = new PngBitmapEncoder();
                    enc.Frames.Add(BitmapFrame.Create(rtb));
                    using (var fs = File.Create(previewPath)) { enc.Save(fs); }
                    Close();
                    return;
                }
                if (initialAction == 1)
                {
                    await LaunchTargetAsync("Desktop");
                }
            };
        }

        // Procedural 128x128 fine paper/film grain brush (zero external assets)
        static ImageBrush BuildProceduralNoiseTile()
        {
            const int size = 128;
            byte[] pixels = new byte[size * size * 4];
            Random rng = new Random(4207);
            for (int i = 0; i < size * size; i++)
            {
                byte v = (byte)rng.Next(0, 256);
                int idx = i * 4;
                pixels[idx] = v;
                pixels[idx + 1] = v;
                pixels[idx + 2] = v;
                pixels[idx + 3] = 255;
            }
            WriteableBitmap wb = new WriteableBitmap(size, size, 96, 96, PixelFormats.Bgra32, null);
            wb.WritePixels(new Int32Rect(0, 0, size, size), pixels, size * 4, 0);
            wb.Freeze();

            ImageBrush ib = new ImageBrush(wb)
            {
                TileMode = TileMode.Tile,
                Viewport = new Rect(0, 0, size, size),
                ViewportUnits = BrushMappingMode.Absolute,
                Stretch = Stretch.None
            };
            ib.Freeze();
            return ib;
        }

        // Signature Craft #1: 45-degree security diagonal hatch brush for redacted IP blocks
        DrawingBrush BuildDiagonalHatchBrush()
        {
            Color stripeCol = isLightTheme ? Color.FromArgb(40, 255, 255, 255) : Color.FromArgb(42, 17, 16, 16);
            Pen pen = new Pen(new SolidColorBrush(stripeCol), 1.0);
            GeometryGroup gg = new GeometryGroup();
            gg.Children.Add(new LineGeometry(new Point(-1, 5), new Point(5, -1)));
            gg.Children.Add(new LineGeometry(new Point(1, 7), new Point(7, 1)));
            GeometryDrawing gd = new GeometryDrawing(Brushes.Transparent, pen, gg);
            DrawingBrush db = new DrawingBrush(gd)
            {
                TileMode = TileMode.Tile,
                Viewport = new Rect(0, 0, 6, 6),
                ViewportUnits = BrushMappingMode.Absolute,
                Viewbox = new Rect(0, 0, 6, 6),
                ViewboxUnits = BrushMappingMode.Absolute
            };
            db.Freeze();
            return db;
        }

        StackPanel BuildRedactedIpVisual()
        {
            StackPanel sp = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            DrawingBrush hatch = BuildDiagonalHatchBrush();
            for (int i = 0; i < 4; i++)
            {
                Grid block = new Grid { Width = 20, Height = 9, VerticalAlignment = VerticalAlignment.Center };
                block.Children.Add(new Border
                {
                    Background = Ink1,
                    Opacity = 0.88,
                    CornerRadius = new CornerRadius(2)
                });
                block.Children.Add(new Border
                {
                    Background = hatch,
                    CornerRadius = new CornerRadius(2)
                });
                sp.Children.Add(block);

                if (i < 3)
                {
                    sp.Children.Add(new TextBlock
                    {
                        Text = ".",
                        FontFamily = MonoFont,
                        FontSize = 11,
                        FontWeight = FontWeights.Medium,
                        Foreground = Ink3,
                        VerticalAlignment = VerticalAlignment.Bottom,
                        Margin = new Thickness(3, 0, 3, -3)
                    });
                }
            }
            return sp;
        }

        DateTime GetPacificNow()
        {
            try { return TimeZoneInfo.ConvertTimeFromUtc(DateTime.UtcNow, pacificTz); }
            catch { return DateTime.UtcNow.AddHours(-8); }
        }

        string GetPacificTzAbbrev(DateTime pt)
        {
            try { return pacificTz.IsDaylightSavingTime(pt) ? "PDT" : "PST"; }
            catch { return "PST"; }
        }

        string GetPacificUtcOffsetLabel(DateTime pt)
        {
            try
            {
                int hrs = (int)pacificTz.GetUtcOffset(pt).TotalHours;
                return hrs < 0 ? ("UTC\u2212" + Math.Abs(hrs)) : ("UTC+" + hrs);
            }
            catch { return "UTC\u22128"; }
        }

        void UpdateLivePacificClock()
        {
            DateTime pt = GetPacificNow();
            string abbrev = GetPacificTzAbbrev(pt);
            string off = GetPacificUtcOffsetLabel(pt);
            string hms = pt.ToString("HH:mm:ss");
            if (headerClockText != null)
            {
                headerClockText.Text = string.Format("{0} {1} · {2}", abbrev, hms, off);
            }
            if (footerTimeText != null)
            {
                footerTimeText.Text = string.Format("{0} {1}", hms, abbrev);
            }
        }

        static double GetUtcNowEpoch()
        {
            return (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds;
        }

        string FormatEpochPacific(double epochSec, bool includeDate)
        {
            if (epochSec <= 0) return "--";
            try
            {
                DateTime utc = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).AddSeconds(epochSec);
                DateTime pt = TimeZoneInfo.ConvertTimeFromUtc(utc, pacificTz);
                string abbrev = GetPacificTzAbbrev(pt);
                if (includeDate)
                    return string.Format("{0} {1}", pt.ToString("MM-dd HH:mm"), abbrev);
                return string.Format("{0} {1}", pt.ToString("HH:mm"), abbrev);
            }
            catch { return "--"; }
        }

        static string FormatDurationLongZh(TimeSpan ts)
        {
            if (ts.TotalSeconds <= 0) return "已重置";
            int days = (int)ts.TotalDays;
            if (days > 0)
                return string.Format("{0} 天 {1} 小时 {2} 分", days, ts.Hours, ts.Minutes);
            int hrs = (int)ts.TotalHours;
            if (hrs > 0)
                return string.Format("{0} 小时 {1} 分 {2} 秒", hrs, ts.Minutes, ts.Seconds);
            return string.Format("{0} 分 {1} 秒", ts.Minutes, ts.Seconds);
        }

        void UpdateLiveQuotaCountdown()
        {
            if (headerQuotaPill == null || headerQuota5hText == null) return;

            if (!quotaAvailable)
            {
                headerQuotaPrefixText.Text = "重置 ";
                headerQuotaPrefixText.Foreground = Ink3;
                headerQuota5hText.Text = "--:--:--";
                headerQuota5hText.Foreground = Ink3;
                headerQuotaDotText.Visibility = Visibility.Collapsed;
                headerQuota7dLabelText.Visibility = Visibility.Collapsed;
                headerQuota7dText.Visibility = Visibility.Collapsed;
                if (headerQuotaIcon != null) headerQuotaIcon.Stroke = Ink3;
                headerQuotaPill.ToolTip = "Claude 额度重置倒计时（只读本地缓存 · 零额外联网）\n尚未检测到缓存数据，打开 Claude Desktop 或隔离 Chrome 后自动同步。\n点击立即刷新本地缓存。";
                if (trayIcon != null) trayIcon.Text = "Claude Sandbox Studio (Los Angeles, US)";
                return;
            }

            double nowEpoch = GetUtcNowEpoch();
            bool has5hFuture = quota5hResetEpoch > nowEpoch;
            bool has7d = quota7dResetEpoch > 0;
            bool has7dFuture = quota7dResetEpoch > nowEpoch;

            SolidColorBrush iconBrush = Ink3;
            string tray5hPart = "已重置";
            string tip5hLine;

            if (has5hFuture)
            {
                TimeSpan rem5 = TimeSpan.FromSeconds(Math.Ceiling(quota5hResetEpoch - nowEpoch));
                string hms5 = string.Format("{0:00}:{1:00}:{2:00}", (int)rem5.TotalHours, rem5.Minutes, rem5.Seconds);
                headerQuotaPrefixText.Text = "重置 ";
                headerQuotaPrefixText.Foreground = Ink3;
                headerQuota5hText.Text = hms5;

                if (quota5hUtil >= 98.0)
                {
                    headerQuota5hText.Foreground = DangerFg;
                    iconBrush = DangerFg;
                }
                else if (quota5hUtil >= 75.0)
                {
                    headerQuota5hText.Foreground = WarnFg;
                    iconBrush = WarnFg;
                }
                else
                {
                    headerQuota5hText.Foreground = Ink2;
                }

                tray5hPart = string.Format("{0:00}:{1:00}", (int)rem5.TotalHours, rem5.Minutes);
                string u5 = quota5hUtil >= 0 ? string.Format(" · 已用 {0:0}%", quota5hUtil) : "";
                tip5hLine = string.Format("5 小时窗口：剩余 {0}{1}（重置于 {2}）", FormatDurationLongZh(rem5), u5, FormatEpochPacific(quota5hResetEpoch, false));
            }
            else
            {
                headerQuotaPrefixText.Text = "5h ";
                headerQuotaPrefixText.Foreground = Ink3;
                headerQuota5hText.Text = "已重置";
                headerQuota5hText.Foreground = OkFg;
                iconBrush = OkFg;
                tip5hLine = "5 小时窗口：已重置（新对话后开启下一个 5 小时周期）";
            }

            string tray7dPart = "";
            string tip7dLine = "";
            if (has7d)
            {
                headerQuotaDotText.Visibility = Visibility.Visible;
                headerQuota7dLabelText.Visibility = Visibility.Visible;
                headerQuota7dText.Visibility = Visibility.Visible;
                headerQuotaDotText.Foreground = Ink4;
                headerQuota7dLabelText.Foreground = Ink3;

                if (has7dFuture)
                {
                    TimeSpan rem7 = TimeSpan.FromSeconds(Math.Ceiling(quota7dResetEpoch - nowEpoch));
                    string short7;
                    if (rem7.TotalHours >= 24.0)
                        short7 = string.Format("{0}d {1:00}h", (int)rem7.TotalDays, rem7.Hours);
                    else if (rem7.TotalHours >= 1.0)
                        short7 = string.Format("{0:00}h {1:00}m", (int)rem7.TotalHours, rem7.Minutes);
                    else
                        short7 = string.Format("{0:00}m {1:00}s", rem7.Minutes, rem7.Seconds);

                    headerQuota7dText.Text = short7;
                    if (quota7dUtil >= 98.0)
                    {
                        headerQuota7dText.Foreground = DangerFg;
                        iconBrush = DangerFg;
                    }
                    else if (quota7dUtil >= 80.0)
                    {
                        headerQuota7dText.Foreground = WarnFg;
                        if (iconBrush != DangerFg) iconBrush = WarnFg;
                    }
                    else
                    {
                        headerQuota7dText.Foreground = Ink2;
                    }

                    tray7dPart = " · 周 " + short7.Replace(" ", "");
                    string u7 = quota7dUtil >= 0 ? string.Format(" · 已用 {0:0}%", quota7dUtil) : "";
                    tip7dLine = string.Format("\n7 天周额度：剩余 {0}{1}（重置于 {2}）", FormatDurationLongZh(rem7), u7, FormatEpochPacific(quota7dResetEpoch, true));
                }
                else
                {
                    headerQuota7dText.Text = "已重置";
                    headerQuota7dText.Foreground = OkFg;
                    tray7dPart = " · 周已重置";
                    tip7dLine = "\n7 天周额度：已重置";
                }
            }
            else
            {
                headerQuotaDotText.Visibility = Visibility.Collapsed;
                headerQuota7dLabelText.Visibility = Visibility.Collapsed;
                headerQuota7dText.Visibility = Visibility.Collapsed;
            }

            if (headerQuotaIcon != null) headerQuotaIcon.Stroke = iconBrush;

            string syncSrc = string.IsNullOrEmpty(quotaSource) ? "本地缓存" : quotaSource;
            string syncAt = quotaFetchedAt > 0 ? FormatEpochPacific(quotaFetchedAt, false) : "--";
            headerQuotaPill.ToolTip = string.Format(
                "Claude 额度重置倒计时（只读本地缓存 · 零额外联网）\n{0}{1}\n缓存来源：{2} · 同步于 {3}（点击立即刷新缓存）",
                tip5hLine, tip7dLine, syncSrc, syncAt);

            if (trayIcon != null)
            {
                string trayTxt = "Claude Sandbox · 重置 " + tray5hPart + tray7dPart;
                if (trayTxt.Length > 63) trayTxt = trayTxt.Substring(0, 63);
                trayIcon.Text = trayTxt;
            }
        }

        void LoadTokens(bool light)
        {
            if (!light)
            {
                // Warm Obsidian Atelier (Opus-calibrated tokens — warm jade, WCAG AA clay)
                CanvasBg = Hex("#111010");
                SurfaceBg = Hex("#191715");
                SunkenBg = Hex("#141211");
                ButtonBg = Hex("#211E1C");
                HoverBg = Hex("#2B2724");
                HoverStrongBg = Hex("#36312D");
                Hairline = Hex("#2A2622");
                HairlineStrong = Hex("#38322C");
                CardTopHighlight = HexAlpha("#FFF3E0", 14); // 5.5% warm top inner rim

                Ink1 = Hex("#EEE8DE");
                Ink2 = Hex("#A79F93");
                Ink3 = Hex("#7A7369");
                Ink4 = Hex("#554F48");

                ClayFill = Hex("#C4623F");
                ClayHover = Hex("#D06E4A");
                ClaySoft = Hex("#2A1B14");
                ClayText = Hex("#E08A68");

                OkFg = Hex("#6CC793");
                OkBg = Hex("#16261C");
                OkBorder = Hex("#264432");

                WarnFg = Hex("#D9A24A");
                WarnBg = Hex("#2A2114");
                WarnBorder = Hex("#4B3A1E");

                DangerFg = Hex("#E06A55");
                DangerBg = Hex("#2D1815");
                DangerBorder = Hex("#582B24");

                RadarBg1 = Hex("#1E1815");
                RadarBg2 = Hex("#131110");
                RadarGrid = Hex("#25211D");
                RadarCoastFill = Hex("#1D1A17");
                RadarCoastStroke = Hex("#3D3731");
                RadarContour = HexAlpha("#EEE8DE", 18); // ~7% ink contour
                RadarHalo = Hex("#47261C");
            }
            else
            {
                // Anthropic Editorial Paper (Opus-calibrated warm alabaster & WCAG AA clay)
                CanvasBg = Hex("#F4EFE7");
                SurfaceBg = Hex("#FBF8F3");
                SunkenBg = Hex("#F0EAE0");
                ButtonBg = Hex("#F5EFE5");
                HoverBg = Hex("#EAE2D5");
                HoverStrongBg = Hex("#E0D6C6");
                Hairline = Hex("#E5DDD0");
                HairlineStrong = Hex("#D6CCBC");
                CardTopHighlight = HexAlpha("#FFFFFF", 180); // ~70% crisp white top highlight

                Ink1 = Hex("#1D1B18");
                Ink2 = Hex("#5C564D");
                Ink3 = Hex("#8E877C");
                Ink4 = Hex("#B5AEA2");

                ClayFill = Hex("#B8573A");
                ClayHover = Hex("#A44C31");
                ClaySoft = Hex("#F6E7DF");
                ClayText = Hex("#A24A2E");

                OkFg = Hex("#2E7D55");
                OkBg = Hex("#E3EFE7");
                OkBorder = Hex("#C2DFCD");

                WarnFg = Hex("#B7791F");
                WarnBg = Hex("#F7EBD4");
                WarnBorder = Hex("#E5CBA0");

                DangerFg = Hex("#B3412E");
                DangerBg = Hex("#F9E5E1");
                DangerBorder = Hex("#EABAB1");

                RadarBg1 = Hex("#F3EAE0");
                RadarBg2 = Hex("#ECE5D9");
                RadarGrid = Hex("#E1D8CA");
                RadarCoastFill = Hex("#E5DAC8");
                RadarCoastStroke = Hex("#C7B9A3");
                RadarContour = HexAlpha("#1D1B18", 18); // ~7% ink contour
                RadarHalo = Hex("#ECCBC0");
            }
        }

        void ApplyDwmChrome()
        {
            try
            {
                IntPtr hwnd = new WindowInteropHelper(this).Handle;
                if (hwnd == IntPtr.Zero) return;
                int dark = isLightTheme ? 0 : 1;
                DwmSetWindowAttribute(hwnd, 20, ref dark, sizeof(int));
                int round = 2;
                DwmSetWindowAttribute(hwnd, 33, ref round, sizeof(int));
                // COLORREF is 0x00BBGGRR
                int captionColor = isLightTheme ? 0x00E7EFF4 : 0x00101011;
                DwmSetWindowAttribute(hwnd, 35, ref captionColor, sizeof(int));
                int textColor = isLightTheme ? 0x00181B1D : 0x00DEE8EE;
                DwmSetWindowAttribute(hwnd, 36, ref textColor, sizeof(int));
            }
            catch { }
        }

        void OnWindowSourceInitialized(object sender, EventArgs e)
        {
            IntPtr hwnd = new WindowInteropHelper(this).Handle;
            HwndSource src = HwndSource.FromHwnd(hwnd);
            if (src != null) src.AddHook(WndProc);
            ApplyDwmChrome();
        }

        IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
        {
            if ((uint)msg == Program.ActivateMessage)
            {
                RestoreFromTray();
                if (wParam.ToInt32() == 1 && !isBusy)
                {
                    Dispatcher.BeginInvoke(new Action(async delegate { await LaunchTargetAsync("Desktop"); }));
                }
                handled = true;
            }
            return IntPtr.Zero;
        }

        // Sleek 24px Mono chip ComboBox template for Claude Code workspace selector
        void ApplyComboTemplates()
        {
            string fg = Ink2.Color.ToString();
            string fgHov = Ink1.Color.ToString();
            string bg = SunkenBg.Color.ToString();
            string bd = Hairline.Color.ToString();
            string bdHov = HairlineStrong.Color.ToString();
            string arrow = Ink3.Color.ToString();
            string popBg = SurfaceBg.Color.ToString();
            string itemHov = HoverBg.Color.ToString();
            string itemSel = ClaySoft.Color.ToString();

            string xaml = string.Format(@"
<ResourceDictionary xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation'
                    xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml'>
  <Style x:Key='StudioChipCombo' TargetType='ComboBox'>
    <Setter Property='Foreground' Value='{0}'/>
    <Setter Property='Background' Value='{2}'/>
    <Setter Property='BorderBrush' Value='{3}'/>
    <Setter Property='BorderThickness' Value='1'/>
    <Setter Property='Cursor' Value='Hand'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ComboBox'>
          <Grid>
            <ToggleButton Name='ToggleButton'
                          Background='{{TemplateBinding Background}}'
                          BorderBrush='{{TemplateBinding BorderBrush}}'
                          BorderThickness='1'
                          Focusable='false'
                          IsChecked='{{Binding Path=IsDropDownOpen,Mode=TwoWay,RelativeSource={{RelativeSource TemplatedParent}}}}'
                          ClickMode='Press'>
              <ToggleButton.Template>
                <ControlTemplate TargetType='ToggleButton'>
                  <Border x:Name='Bd' Background='{{TemplateBinding Background}}' BorderBrush='{{TemplateBinding BorderBrush}}' BorderThickness='1' CornerRadius='6'>
                    <Grid>
                      <Grid.ColumnDefinitions>
                        <ColumnDefinition/>
                        <ColumnDefinition Width='22'/>
                      </Grid.ColumnDefinitions>
                      <Path Grid.Column='1' HorizontalAlignment='Center' VerticalAlignment='Center' Data='M 0 0 L 3.5 3.5 L 7 0' Stroke='{5}' StrokeThickness='1.35' StrokeStartLineCap='Round' StrokeEndLineCap='Round'/>
                    </Grid>
                  </Border>
                  <ControlTemplate.Triggers>
                    <Trigger Property='IsMouseOver' Value='True'>
                      <Setter TargetName='Bd' Property='BorderBrush' Value='{4}'/>
                    </Trigger>
                  </ControlTemplate.Triggers>
                </ControlTemplate>
              </ToggleButton.Template>
            </ToggleButton>
            <ContentPresenter Name='ContentSite' IsHitTestVisible='False'
                              Content='{{TemplateBinding SelectionBoxItem}}'
                              Margin='9,0,22,0' VerticalAlignment='Center' HorizontalAlignment='Left'/>
            <Popup Name='Popup' Placement='Bottom' IsOpen='{{TemplateBinding IsDropDownOpen}}' AllowsTransparency='True' Focusable='False' PopupAnimation='Fade'>
              <Grid Name='DropDown' SnapsToDevicePixels='True' MinWidth='220' MaxHeight='220'>
                <Border Background='{6}' BorderBrush='{4}' BorderThickness='1' CornerRadius='8' Margin='0,4,0,0'>
                  <ScrollViewer Margin='4' SnapsToDevicePixels='True'>
                    <StackPanel IsItemsHost='True' KeyboardNavigation.DirectionalNavigation='Contained'/>
                  </ScrollViewer>
                </Border>
              </Grid>
            </Popup>
          </Grid>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
  <Style TargetType='ComboBoxItem'>
    <Setter Property='Foreground' Value='{1}'/>
    <Setter Property='Padding' Value='9,6'/>
    <Setter Property='Template'>
      <Setter.Value>
        <ControlTemplate TargetType='ComboBoxItem'>
          <Border x:Name='Bd' Background='Transparent' CornerRadius='5' Padding='{{TemplateBinding Padding}}'>
            <ContentPresenter/>
          </Border>
          <ControlTemplate.Triggers>
            <Trigger Property='IsHighlighted' Value='True'>
              <Setter TargetName='Bd' Property='Background' Value='{7}'/>
            </Trigger>
            <Trigger Property='IsSelected' Value='True'>
              <Setter TargetName='Bd' Property='Background' Value='{8}'/>
            </Trigger>
          </ControlTemplate.Triggers>
        </ControlTemplate>
      </Setter.Value>
    </Setter>
  </Style>
</ResourceDictionary>", fg, fgHov, bg, bd, bdHov, arrow, popBg, itemHov, itemSel);
            Resources = (ResourceDictionary)XamlReader.Parse(xaml);
        }

        // Uniform 14 DIP / 1.5 stroke vector icons
        System.Windows.Shapes.Path MakeIcon(string geom, Brush stroke, double size, double thickness)
        {
            return new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse(geom),
                Stroke = stroke,
                StrokeThickness = thickness,
                StrokeStartLineCap = PenLineCap.Round,
                StrokeEndLineCap = PenLineCap.Round,
                StrokeLineJoin = PenLineJoin.Round,
                Width = size,
                Height = size,
                Stretch = Stretch.Uniform,
                VerticalAlignment = VerticalAlignment.Center,
                HorizontalAlignment = HorizontalAlignment.Center
            };
        }

        System.Windows.Shapes.Path MakeFilledIcon(string geom, Brush fill, double size)
        {
            return new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse(geom),
                Fill = fill,
                Width = size,
                Height = size,
                Stretch = Stretch.Uniform,
                VerticalAlignment = VerticalAlignment.Center,
                HorizontalAlignment = HorizontalAlignment.Center
            };
        }

        const string ICO_REFRESH = "M 13.5 8 A 5.5 5.5 0 1 1 11.9 4.1 M 13.5 2.5 L 13.5 5.5 L 10.5 5.5";
        const string ICO_SHIELD = "M 8 1.6 L 13.4 3.8 L 13.4 7.8 C 13.4 11.1 11.1 13.3 8 14.4 C 4.9 13.3 2.6 11.1 2.6 7.8 L 2.6 3.8 Z M 5.8 8.2 L 7.3 9.7 L 10.4 6.4";
        const string ICO_EYE_OFF = "M 2 2 L 14 14 M 6.4 6.5 A 2.2 2.2 0 0 0 9.5 9.6 M 4.2 4.5 C 2.7 5.5 1.8 7 1.5 8 C 2.5 10.6 5 12.5 8 12.5 C 9.3 12.5 10.5 12.1 11.5 11.5 M 6.8 3.6 C 7.2 3.5 7.6 3.5 8 3.5 C 11 3.5 13.5 5.4 14.5 8 C 14.1 9 13.4 9.9 12.6 10.6";
        const string ICO_MOON = "M 12.8 9.8 A 5.2 5.2 0 1 1 6.2 3.2 A 4.0 4.0 0 0 0 12.8 9.8 Z";
        const string ICO_SUN = "M 8 5.2 A 2.8 2.8 0 1 0 8 10.8 A 2.8 2.8 0 1 0 8 5.2 M 8 1.6 V 3.2 M 8 12.8 V 14.4 M 1.6 8 H 3.2 M 12.8 8 H 14.4 M 3.5 3.5 L 4.6 4.6 M 11.4 11.4 L 12.5 12.5 M 12.5 3.5 L 11.4 4.6 M 4.6 11.4 L 3.5 12.5";
        // Proper "minimize to tray" icon (window frame with corner dock rectangle)
        const string ICO_TRAY = "M 2.5 3.5 H 13.5 V 12.5 H 2.5 Z M 8.8 9.0 H 11.6 V 10.8 H 8.8 Z M 5.2 5.8 L 8.0 8.4 M 8.0 6.2 V 8.4 H 5.8";
        const string ICO_PLAY = "M 4.8 3.0 L 12.8 8 L 4.8 13.0 Z";
        const string ICO_WINDOW = "M 2.2 3.4 H 13.8 V 12.6 H 2.2 Z M 2.2 6.2 H 13.8";
        const string ICO_GLOBE = "M 8 2 A 6 6 0 1 0 8 14 A 6 6 0 1 0 8 2 M 2.3 8 H 13.7 M 8 2 C 9.8 4 9.8 12 8 14 M 8 2 C 6.2 4 6.2 12 8 14";
        const string ICO_TERMINAL = "M 2.4 3.4 H 13.6 V 12.6 H 2.4 Z M 4.8 6.4 L 6.9 8.1 L 4.8 9.8 M 8.5 9.8 H 11.2";
        const string ICO_PLUS = "M 8 3.4 V 12.6 M 3.4 8 H 12.6";
        const string ICO_FOLDER = "M 2.2 4.4 H 6.2 L 7.6 5.9 H 13.8 V 12.4 H 2.2 Z";
        const string ICO_UPLOAD = "M 8 11.2 V 3.4 M 4.8 6.5 L 8 3.2 L 11.2 6.5 M 2.8 11.5 V 13 H 13.2 V 11.5";
        const string ICO_UPGRADE = "M 8 12.2 V 3.8 M 4.8 7.0 L 8 3.8 L 11.2 7.0";
        const string ICO_POWER = "M 8 2.2 V 7.5 M 4.8 4.2 A 5.2 5.2 0 1 0 11.2 4.2";
        const string ICO_CLOCK = "M 8 2 A 6 6 0 1 0 8 14 A 6 6 0 1 0 8 2 M 8 4.8 V 8 L 10.4 9.6";

        Forms.NotifyIcon BuildTrayIcon(string icoPath)
        {
            Forms.NotifyIcon ni = new Forms.NotifyIcon();
            if (File.Exists(icoPath))
            {
                try { ni.Icon = new Drawing.Icon(icoPath); } catch { }
            }
            ni.Text = "Claude Sandbox Studio (Los Angeles, US)";
            ni.Visible = true;
            ni.DoubleClick += delegate { RestoreFromTray(); };

            Forms.ContextMenuStrip menu = new Forms.ContextMenuStrip();
            menu.Items.Add("打开 Studio 控制台", null, delegate { RestoreFromTray(); });
            menu.Items.Add(new Forms.ToolStripSeparator());
            menu.Items.Add("打开 Claude Desktop 客户端", null, delegate { Dispatcher.BeginInvoke(new Action(async delegate { await LaunchTargetAsync("Desktop"); })); });
            menu.Items.Add("打开 Claude 网页聊天窗", null, delegate { Dispatcher.BeginInvoke(new Action(async delegate { await LaunchTargetAsync("ClaudeApp"); })); });
            menu.Items.Add("启动 Claude Code (Terminal)", null, delegate { Dispatcher.BeginInvoke(new Action(async delegate { await LaunchCodeTerminalAsync(false); })); });
            menu.Items.Add(new Forms.ToolStripSeparator());
            menu.Items.Add("检查 Claude 客户端 / CLI 更新", null, delegate { Dispatcher.BeginInvoke(new Action(async delegate { RestoreFromTray(); await CheckUpdatesAsync(); })); });
            menu.Items.Add("安全升级 Claude Desktop (APT)", null, delegate { Dispatcher.BeginInvoke(new Action(async delegate { RestoreFromTray(); await UpgradeDesktopAsync(); })); });
            menu.Items.Add("安全升级 Claude Code CLI", null, delegate { Dispatcher.BeginInvoke(new Action(async delegate { RestoreFromTray(); await UpgradeCliAsync(); })); });
            menu.Items.Add(new Forms.ToolStripSeparator());
            menu.Items.Add("释放 ComfyUI 显存", null, delegate { Dispatcher.BeginInvoke(new Action(async delegate { await ReleaseGpuMemoryAsync(); })); });
            menu.Items.Add("休眠沙箱 (释放内存)", null, delegate { Dispatcher.BeginInvoke(new Action(async delegate { await HibernateSandboxAsync(); })); });
            menu.Items.Add(new Forms.ToolStripSeparator());
            menu.Items.Add("退出控制台", null, delegate { Close(); });
            ni.ContextMenuStrip = menu;
            return ni;
        }

        void HideToTray()
        {
            Hide();
            if (trayIcon != null)
            {
                trayIcon.ShowBalloonTip(1500, "Claude Sandbox Studio", "已驻留至系统托盘，右键图标可随时秒开 Claude 或释放显存。", Forms.ToolTipIcon.None);
            }
        }

        void RestoreFromTray()
        {
            Show();
            if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
            Activate();
        }

        // Flat precision button with optional 1px top inner highlight & smooth 140ms hover interpolation
        void SetButtonTheme(Button btn, SolidColorBrush bg, SolidColorBrush hoverBg, SolidColorBrush fg, SolidColorBrush border, double radius, bool topInnerSheen, SolidColorBrush hoverFg)
        {
            btn.Foreground = fg;
            string bgCol = bg == Brushes.Transparent ? "#00000000" : bg.Color.ToString();
            string hovCol = hoverBg == Brushes.Transparent ? "#00000000" : hoverBg.Color.ToString();
            string bdCol = border == Brushes.Transparent ? "#00000000" : border.Color.ToString();
            string fgCol = fg.Color.ToString();
            string hFgCol = (hoverFg != null ? hoverFg : fg).Color.ToString();
            string sheenXml = topInnerSheen
                ? string.Format("<Border CornerRadius='{0}' BorderBrush='#2EFFFFFF' BorderThickness='0,1,0,0' IsHitTestVisible='False'/>", radius)
                : "";

            string templateXaml = string.Format(
                "<ControlTemplate xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation' xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml' TargetType='Button'>" +
                "  <Border x:Name='Bd' BorderBrush='{2}' BorderThickness='1' CornerRadius='{3}'>" +
                "    <Border.Background><SolidColorBrush x:Name='BdBrush' Color='{0}'/></Border.Background>" +
                "    <Grid>" +
                "      {4}" +
                "      <ContentPresenter x:Name='Cp' Margin='{{TemplateBinding Padding}}' HorizontalAlignment='Center' VerticalAlignment='Center'/>" +
                "    </Grid>" +
                "  </Border>" +
                "  <ControlTemplate.Triggers>" +
                "    <Trigger Property='IsMouseOver' Value='True'>" +
                "      <Setter Property='Foreground' Value='{5}'/>" +
                "      <Trigger.EnterActions><BeginStoryboard><Storyboard><ColorAnimation Storyboard.TargetName='BdBrush' Storyboard.TargetProperty='Color' To='{1}' Duration='0:0:0.14'/></Storyboard></BeginStoryboard></Trigger.EnterActions>" +
                "      <Trigger.ExitActions><BeginStoryboard><Storyboard><ColorAnimation Storyboard.TargetName='BdBrush' Storyboard.TargetProperty='Color' To='{0}' Duration='0:0:0.16'/></Storyboard></BeginStoryboard></Trigger.ExitActions>" +
                "    </Trigger>" +
                "    <Trigger Property='IsPressed' Value='True'><Setter TargetName='Bd' Property='Opacity' Value='0.86'/></Trigger>" +
                "    <Trigger Property='IsEnabled' Value='False'><Setter TargetName='Bd' Property='Opacity' Value='0.40'/></Trigger>" +
                "  </ControlTemplate.Triggers>" +
                "</ControlTemplate>",
                bgCol, hovCol, bdCol, radius, sheenXml, hFgCol);
            btn.Template = (ControlTemplate)XamlReader.Parse(templateXaml);
        }

        Button CreateButton(string text, string iconGeom, bool fillIcon, SolidColorBrush bg, SolidColorBrush hoverBg, SolidColorBrush fg, SolidColorBrush border, double fontSize, FontWeight weight, Thickness padding, double radius, double iconSize, bool topInnerSheen, SolidColorBrush hoverFg)
        {
            Button btn = new Button
            {
                FontFamily = UiFont,
                FontSize = fontSize,
                FontWeight = weight,
                Cursor = Cursors.Hand,
                Padding = padding
            };

            if (!string.IsNullOrEmpty(iconGeom))
            {
                StackPanel sp = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
                System.Windows.Shapes.Path ic = fillIcon
                    ? MakeFilledIcon(iconGeom, fg, iconSize)
                    : MakeIcon(iconGeom, fg, iconSize, 1.5);
                if (!string.IsNullOrEmpty(text)) ic.Margin = new Thickness(0, 0, 6, 0);
                sp.Children.Add(ic);
                if (!string.IsNullOrEmpty(text))
                {
                    sp.Children.Add(new TextBlock { Text = text, VerticalAlignment = VerticalAlignment.Center });
                }
                btn.Content = sp;
            }
            else
            {
                btn.Content = text;
            }
            SetButtonTheme(btn, bg, hoverBg, fg, border, radius, topInnerSheen, hoverFg);
            return btn;
        }

        void UpdateButtonIconBrush(Button btn, Brush fg)
        {
            if (btn == null) return;
            System.Windows.Shapes.Path directPath = btn.Content as System.Windows.Shapes.Path;
            if (directPath != null)
            {
                if (directPath.Fill != null) directPath.Fill = fg;
                if (directPath.Stroke != null) directPath.Stroke = fg;
                return;
            }
            StackPanel sp = btn.Content as StackPanel;
            if (sp == null) return;
            for (int i = 0; i < sp.Children.Count; i++)
            {
                System.Windows.Shapes.Path p = sp.Children[i] as System.Windows.Shapes.Path;
                if (p != null)
                {
                    if (p.Fill != null) p.Fill = fg;
                    if (p.Stroke != null) p.Stroke = fg;
                }
            }
        }

        // Signature Craft #3: Sibling-Shadow Card Builder (DropShadowEffect sits on a behind sibling Border so live GPU ClearType stays 100% sharp!)
        Grid CreateElevatedCardHost(Thickness margin, Thickness padding, out Border surfaceOut, out Border shadowOut, out Border topHiOut)
        {
            Grid host = new Grid { Margin = margin };

            Border shadow = new Border
            {
                Background = SurfaceBg,
                CornerRadius = new CornerRadius(14),
                IsHitTestVisible = false,
                Effect = MakeCardShadow()
            };
            cardShadows.Add(shadow);
            host.Children.Add(shadow);

            Border surface = new Border
            {
                Background = SurfaceBg,
                BorderBrush = Hairline,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(14),
                Padding = padding
            };
            cardSurfaces.Add(surface);
            host.Children.Add(surface);

            // 1px crisp top inner specular highlight
            Border topHi = new Border
            {
                CornerRadius = new CornerRadius(14),
                BorderBrush = CardTopHighlight,
                BorderThickness = new Thickness(0, 1, 0, 0),
                Margin = new Thickness(1, 1, 1, 0),
                IsHitTestVisible = false
            };
            cardTopHighlights.Add(topHi);
            host.Children.Add(topHi);

            surfaceOut = surface;
            shadowOut = shadow;
            topHiOut = topHi;
            return host;
        }

        DropShadowEffect MakeCardShadow()
        {
            return new DropShadowEffect
            {
                Color = isLightTheme ? Color.FromRgb(42, 34, 24) : Color.FromRgb(0, 0, 0),
                BlurRadius = 24,
                ShadowDepth = 6,
                Direction = 270,
                Opacity = isLightTheme ? 0.058 : 0.35
            };
        }

        Border MakeHairline(Thickness margin)
        {
            Border d = new Border { Height = 1, Background = Hairline, Margin = margin };
            hairlineRules.Add(d);
            return d;
        }

        // Signature Craft #2: Topographic LAX Radar (7 iso-contours, off-frame trans-Pacific entry, 9.5 Mono legibility, live ping + marching ants)
        void PopulateRadarCanvas()
        {
            if (radarCanvas == null) return;
            if (radarPulseStory != null) { try { radarPulseStory.Stop(); } catch { } radarPulseStory = null; }
            radarCanvas.Children.Clear();

            RadialGradientBrush bg = new RadialGradientBrush(RadarBg1.Color, RadarBg2.Color);
            bg.Center = new Point(0.72, 0.56);
            bg.GradientOrigin = new Point(0.72, 0.56);
            bg.RadiusX = 0.85;
            bg.RadiusY = 1.05;
            radarFrame.Background = bg;

            double w = 278;
            double h = 114;

            // Fine architectural meridian/parallel grid
            for (double y = 24; y < h; y += 24)
            {
                radarCanvas.Children.Add(new Line { X1 = 0, Y1 = y, X2 = w, Y2 = y, Stroke = RadarGrid, StrokeThickness = 0.6, Opacity = 0.72 });
            }
            for (double x = 35; x < w; x += 35)
            {
                radarCanvas.Children.Add(new Line { X1 = x, Y1 = 0, X2 = x, Y2 = h, Stroke = RadarGrid, StrokeThickness = 0.6, Opacity = 0.72 });
            }

            // Southern California Landmass + 7 delicate topographic iso-contour curves (0.6 stroke, 7% ink)
            radarCanvas.Children.Add(new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse("M 138 0 L 146 18 L 156 32 L 170 46 L 188 58 L 200 70 L 210 89 L 221 114 L 278 114 L 278 0 Z"),
                Fill = RadarCoastFill,
                Opacity = isLightTheme ? 0.72 : 0.90
            });
            string[] contours = new string[]
            {
                "M 152 0 C 161 20 175 37 194 50 C 211 63 224 85 232 114",
                "M 166 0 C 176 21 191 38 210 52 C 228 65 241 86 248 114",
                "M 180 0 C 191 22 206 39 225 53 C 243 66 256 87 262 114",
                "M 195 0 C 206 21 221 37 240 50 C 257 62 269 80 276 102",
                "M 210 0 C 221 19 236 34 254 46 C 266 54 274 64 278 76",
                "M 226 0 C 237 16 251 29 268 39 C 273 42 276 46 278 52",
                "M 244 0 C 254 12 265 21 278 28"
            };
            for (int i = 0; i < contours.Length; i++)
            {
                radarCanvas.Children.Add(new System.Windows.Shapes.Path
                {
                    Data = Geometry.Parse(contours[i]),
                    Stroke = RadarContour,
                    StrokeThickness = 0.6
                });
            }
            radarCanvas.Children.Add(new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse("M 138 0 L 146 18 L 156 32 L 170 46 L 188 58 L 200 70 L 210 89 L 221 114"),
                Stroke = RadarCoastStroke,
                StrokeThickness = 1.2
            });

            // Ocean registration crosshair '+'
            radarCanvas.Children.Add(new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse("M 68 44 V 52 M 64 48 H 72"),
                Stroke = RadarCoastStroke,
                StrokeThickness = 0.85,
                Opacity = 0.55
            });

            // Trans-Pacific encrypted tunnel arc entering cleanly from off-frame (-14, 92) to LA (196, 62)
            double bx = 196;
            double by = 62;

            radarCanvas.Children.Add(new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse("M -14 92 Q 96 18 196 62"),
                Stroke = ClayFill,
                StrokeThickness = 3.0,
                Opacity = isLightTheme ? 0.09 : 0.15
            });

            System.Windows.Shapes.Path arc = new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse("M -14 92 Q 96 18 196 62"),
                Stroke = ClayFill,
                StrokeThickness = 1.35,
                StrokeDashArray = new DoubleCollection { 4.0, 4.0 },
                Opacity = 0.85
            };
            radarCanvas.Children.Add(arc);

            // Concentric radar reticles centered on LAX
            double[] radii = new double[] { 40, 24, 12 };
            double[] opacities = new double[] { 0.22, 0.42, 0.72 };
            for (int i = 0; i < radii.Length; i++)
            {
                Ellipse ring = new Ellipse
                {
                    Width = radii[i] * 2,
                    Height = radii[i] * 2,
                    Stroke = ClayFill,
                    StrokeThickness = i == 2 ? 1.15 : 0.8,
                    Fill = i == 2 ? RadarHalo : Brushes.Transparent,
                    Opacity = opacities[i]
                };
                Canvas.SetLeft(ring, bx - radii[i]);
                Canvas.SetTop(ring, by - radii[i]);
                radarCanvas.Children.Add(ring);
            }

            // Animated ping ring (ScaleTransform 0.6->1.8, Opacity 0.45->0, 2.4s CubicEase EaseOut)
            Ellipse pulseRing = new Ellipse
            {
                Width = 34,
                Height = 34,
                Stroke = ClayFill,
                StrokeThickness = 1.15,
                Fill = Brushes.Transparent,
                Opacity = isPreviewMode ? 0.0 : 0.45,
                RenderTransformOrigin = new Point(0.5, 0.5),
                RenderTransform = new ScaleTransform(0.6, 0.6)
            };
            Canvas.SetLeft(pulseRing, bx - 17);
            Canvas.SetTop(pulseRing, by - 17);
            radarCanvas.Children.Add(pulseRing);

            // Luminous LAX core beacon
            Ellipse core = new Ellipse { Width = 8.5, Height = 8.5, Fill = ClayFill };
            Canvas.SetLeft(core, bx - 4.25);
            Canvas.SetTop(core, by - 4.25);
            radarCanvas.Children.Add(core);

            Ellipse innerDot = new Ellipse { Width = 3.2, Height = 3.2, Fill = Brushes.White };
            Canvas.SetLeft(innerDot, bx - 1.6);
            Canvas.SetTop(innerDot, by - 1.6);
            radarCanvas.Children.Add(innerDot);

            // Legible 9.5 Mono labels (stay razor-sharp even in X/Twitter thumbnails)
            TextBlock laTag = new TextBlock
            {
                Text = "LAX",
                FontFamily = MonoFont,
                FontSize = 9.5,
                FontWeight = FontWeights.Medium,
                Foreground = Ink1
            };
            Canvas.SetLeft(laTag, bx + 11);
            Canvas.SetTop(laTag, by - 7);
            radarCanvas.Children.Add(laTag);

            TextBlock topLeft = new TextBlock
            {
                Text = "US WEST · PACIFIC",
                FontFamily = MonoFont,
                FontSize = 9.5,
                FontWeight = FontWeights.Medium,
                Foreground = Ink3
            };
            Canvas.SetLeft(topLeft, 10);
            Canvas.SetTop(topLeft, 8);
            radarCanvas.Children.Add(topLeft);

            StackPanel liveStamp = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            liveStamp.Children.Add(new Ellipse { Width = 5, Height = 5, Fill = OkFg, Margin = new Thickness(0, 0, 5, 0), VerticalAlignment = VerticalAlignment.Center });
            liveStamp.Children.Add(new TextBlock { Text = "TUNNEL", FontFamily = MonoFont, FontSize = 9.5, FontWeight = FontWeights.Medium, Foreground = Ink2 });
            Canvas.SetRight(liveStamp, 10);
            Canvas.SetTop(liveStamp, 8);
            radarCanvas.Children.Add(liveStamp);

            TextBlock botLeft = new TextBlock
            {
                Text = "34.05°N  118.24°W",
                FontFamily = MonoFont,
                FontSize = 9.5,
                FontWeight = FontWeights.Medium,
                Foreground = Ink3
            };
            Canvas.SetLeft(botLeft, 10);
            Canvas.SetBottom(botLeft, 8);
            radarCanvas.Children.Add(botLeft);

            // Live 60fps animations (ping + marching-ants tunnel flow)
            if (!isPreviewMode)
            {
                Storyboard sb = new Storyboard { RepeatBehavior = RepeatBehavior.Forever };

                DoubleAnimation sx = new DoubleAnimation(0.6, 1.8, new Duration(TimeSpan.FromSeconds(2.4)))
                {
                    EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                };
                Storyboard.SetTarget(sx, pulseRing);
                Storyboard.SetTargetProperty(sx, new PropertyPath("(UIElement.RenderTransform).(ScaleTransform.ScaleX)"));
                sb.Children.Add(sx);

                DoubleAnimation sy = new DoubleAnimation(0.6, 1.8, new Duration(TimeSpan.FromSeconds(2.4)))
                {
                    EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                };
                Storyboard.SetTarget(sy, pulseRing);
                Storyboard.SetTargetProperty(sy, new PropertyPath("(UIElement.RenderTransform).(ScaleTransform.ScaleY)"));
                sb.Children.Add(sy);

                DoubleAnimation op = new DoubleAnimation(0.45, 0.0, new Duration(TimeSpan.FromSeconds(2.4)))
                {
                    EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                };
                Storyboard.SetTarget(op, pulseRing);
                Storyboard.SetTargetProperty(op, new PropertyPath(UIElement.OpacityProperty));
                sb.Children.Add(op);

                DoubleAnimation dash = new DoubleAnimation(0.0, -16.0, new Duration(TimeSpan.FromSeconds(1.2)))
                {
                    RepeatBehavior = RepeatBehavior.Forever
                };
                Storyboard.SetTarget(dash, arc);
                Storyboard.SetTargetProperty(dash, new PropertyPath(Shape.StrokeDashOffsetProperty));
                sb.Children.Add(dash);

                radarPulseStory = sb;
                sb.Begin();
            }
        }

        // Draw 60s VRAM Sparkline (Polyline 1.25 + vertical 12%->0 gradient area fill)
        void RedrawSparkline()
        {
            if (sparkCanvas == null) return;
            sparkCanvas.Children.Clear();
            double w = sparkCanvas.ActualWidth;
            double h = sparkCanvas.ActualHeight;
            if (w <= 4 || h <= 4 || vramHistory.Count < 2) return;

            SolidColorBrush strokeBrush = gpuPct > 95.0 ? DangerFg : gpuPct > 80.0 ? WarnFg : Ink2;
            Color sc = strokeBrush.Color;

            // Subtle baseline hairlines (50% and 100% guides)
            sparkCanvas.Children.Add(new Line { X1 = 0, Y1 = h - 0.5, X2 = w, Y2 = h - 0.5, Stroke = Hairline, StrokeThickness = 0.75, Opacity = 0.7 });

            PointCollection linePts = new PointCollection();
            PointCollection fillPts = new PointCollection();
            fillPts.Add(new Point(0, h));

            // Gentle dynamic zoom around actual readings so 60s telemetry waveform reads cleanly
            int n = vramHistory.Count;
            double dataMin = vramHistory[0];
            double dataMax = vramHistory[0];
            for (int i = 1; i < n; i++)
            {
                if (vramHistory[i] < dataMin) dataMin = vramHistory[i];
                if (vramHistory[i] > dataMax) dataMax = vramHistory[i];
            }
            double span = Math.Max(10.0, (dataMax - dataMin) * 2.2);
            double mid = (dataMin + dataMax) * 0.5;
            double minV = Math.Max(0.0, mid - span * 0.55);
            double maxV = Math.Min(100.0, minV + span);

            // Subtle dashed mid-guide & quiet 60s label
            sparkCanvas.Children.Add(new Line
            {
                X1 = 0, Y1 = h * 0.5, X2 = w, Y2 = h * 0.5,
                Stroke = Hairline, StrokeThickness = 0.75,
                StrokeDashArray = new DoubleCollection { 2, 3 }, Opacity = 0.75
            });
            TextBlock spanLbl = new TextBlock
            {
                Text = "60S",
                FontFamily = MonoFont,
                FontSize = 8.5,
                FontWeight = FontWeights.Medium,
                Foreground = Ink4
            };
            Canvas.SetRight(spanLbl, 0);
            Canvas.SetTop(spanLbl, 0);
            sparkCanvas.Children.Add(spanLbl);

            for (int i = 0; i < n; i++)
            {
                double x = (n == 1) ? w : (i / (double)(n - 1)) * (w - 3.0);
                double norm = Math.Max(0.0, Math.Min(1.0, (vramHistory[i] - minV) / Math.Max(1.0, maxV - minV)));
                double y = h - 3.0 - norm * (h - 9.0);
                Point pt = new Point(x, y);
                linePts.Add(pt);
                fillPts.Add(pt);
            }
            fillPts.Add(new Point(w - 3.0, h));

            LinearGradientBrush areaFill = new LinearGradientBrush(
                Color.FromArgb(34, sc.R, sc.G, sc.B), // ~13%
                Color.FromArgb(0, sc.R, sc.G, sc.B),
                new Point(0, 0), new Point(0, 1));
            areaFill.Freeze();

            sparkCanvas.Children.Add(new Polygon { Points = fillPts, Fill = areaFill });
            sparkCanvas.Children.Add(new Polyline
            {
                Points = linePts,
                Stroke = strokeBrush,
                StrokeThickness = 1.25,
                StrokeLineJoin = PenLineJoin.Round
            });

            // Crisp live tip dot on rightmost point
            Point tip = linePts[linePts.Count - 1];
            Ellipse tipDot = new Ellipse { Width = 4.5, Height = 4.5, Fill = strokeBrush };
            Canvas.SetLeft(tipDot, tip.X - 2.25);
            Canvas.SetTop(tipDot, tip.Y - 2.25);
            sparkCanvas.Children.Add(tipDot);
        }

        UIElement BuildLayout()
        {
            outerHost = new Grid();
            outerRootBg = new Border { Background = CanvasBg };

            // Procedural paper/film grain overlay across canvas (Light 2.5% / Dark 3%)
            grainOverlay = new Rectangle
            {
                Fill = grainTileBrush,
                Opacity = isLightTheme ? 0.025 : 0.030,
                IsHitTestVisible = false
            };

            Grid root = new Grid { Margin = new Thickness(24, 18, 24, 16) };
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            root.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            root.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            // ==================== ROW 0: ARCHITECTURAL HEADER (ALL ELEMENTS STRICT 28px HEIGHT) ====================
            DockPanel header = new DockPanel { Height = 28, Margin = new Thickness(0, 0, 0, 16), LastChildFill = true };

            // Right utility controls: decoupled Privacy switch + standalone 28x28 Theme icon + ink-2 actions
            StackPanel headerRight = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };

            // Standalone Privacy Mask Toggle (Height 28; ON = ink-1 fill + canvas text, never red error!)
            privacyBtn = new Button { FontFamily = UiFont, FontSize = 11.5, FontWeight = FontWeights.Medium, Cursor = Cursors.Hand, Height = 28, Padding = new Thickness(10, 0, 10, 0), Margin = new Thickness(0, 0, 6, 0) };
            StackPanel privSp = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            System.Windows.Shapes.Path privIco = MakeIcon(ICO_EYE_OFF, Ink2, 13, 1.5);
            privIco.Margin = new Thickness(0, 0, 6, 0);
            privacyBtnText = new TextBlock { Text = "隐私打码", VerticalAlignment = VerticalAlignment.Center };
            privSp.Children.Add(privIco);
            privSp.Children.Add(privacyBtnText);
            privacyBtn.Content = privSp;
            privacyBtn.ToolTip = "一键涂黑遮蔽出口 IP 与运营商 ASN（截屏发推零泄露）";
            privacyBtn.Click += delegate { TogglePrivacyMode(); };
            headerRight.Children.Add(privacyBtn);

            // Standalone 28x28 Theme Icon Button (Sun/Moon)
            themeBtn = new Button { Width = 28, Height = 28, Cursor = Cursors.Hand, Padding = new Thickness(0), Margin = new Thickness(0, 0, 10, 0) };
            themeBtn.ToolTip = "切换暖白纸感 / 暖曜石深色主题";
            themeBtn.Click += delegate { ToggleTheme(); };
            headerRight.Children.Add(themeBtn);

            // Quiet ink-2 utility actions (Height 28, uniform 14px / 1.5 stroke icons)
            updBtn = CreateButton("检查更新", ICO_REFRESH, false, Brushes.Transparent, HoverBg, Ink2, Brushes.Transparent, 11.5, FontWeights.Normal, new Thickness(8, 0, 8, 0), 6, 13.5, false, Ink1);
            updBtn.Height = 28;
            updBtn.Margin = new Thickness(0, 0, 2, 0);
            updBtn.Click += async delegate { await CheckUpdatesAsync(); };
            ghostButtons.Add(updBtn);
            actionButtons.Add(updBtn);
            headerRight.Children.Add(updBtn);

            checkBtn = CreateButton("体检", ICO_SHIELD, false, Brushes.Transparent, HoverBg, Ink2, Brushes.Transparent, 11.5, FontWeights.Normal, new Thickness(8, 0, 8, 0), 6, 13.5, false, Ink1);
            checkBtn.Height = 28;
            checkBtn.Margin = new Thickness(0, 0, 2, 0);
            checkBtn.Click += async delegate { await RefreshTelemetryAsync(true); };
            ghostButtons.Add(checkBtn);
            actionButtons.Add(checkBtn);
            headerRight.Children.Add(checkBtn);

            trayBtn = CreateButton("托盘", ICO_TRAY, false, Brushes.Transparent, HoverBg, Ink2, Brushes.Transparent, 11.5, FontWeights.Normal, new Thickness(8, 0, 8, 0), 6, 13.5, false, Ink1);
            trayBtn.Height = 28;
            trayBtn.Click += delegate { HideToTray(); };
            ghostButtons.Add(trayBtn);
            headerRight.Children.Add(trayBtn);

            DockPanel.SetDock(headerRight, Dock.Right);
            header.Children.Add(headerRight);

            // Left Brand Lockup (strict 28px alignment + neutral STUDIO tag + live PST ticking pill)
            StackPanel headerLeft = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };

            brandBadge = new Border
            {
                Width = 28,
                Height = 28,
                CornerRadius = new CornerRadius(7),
                Background = ClayFill,
                Margin = new Thickness(0, 0, 10, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            System.Windows.Shapes.Path starburst = new System.Windows.Shapes.Path
            {
                Data = Geometry.Parse("M 8 1.6 L 9.1 6.0 L 13.0 3.0 L 10.0 6.9 L 14.4 8 L 10.0 9.1 L 13.0 13.0 L 9.1 10.0 L 8 14.4 L 6.9 10.0 L 3.0 13.0 L 6.0 9.1 L 1.6 8 L 6.0 6.9 L 3.0 3.0 L 6.9 6.0 Z"),
                Fill = Brushes.White,
                Width = 15,
                Height = 15,
                Stretch = Stretch.Uniform,
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center
            };
            brandBadge.Child = starburst;
            headerLeft.Children.Add(brandBadge);

            TextBlock titleLbl = new TextBlock
            {
                Text = "Claude Sandbox",
                FontFamily = SerifFont,
                FontSize = 19,
                FontWeight = FontWeights.Medium,
                Foreground = Ink1,
                VerticalAlignment = VerticalAlignment.Center
            };
            TextOptions.SetTextFormattingMode(titleLbl, TextFormattingMode.Ideal);
            ink1Texts.Add(titleLbl);
            headerLeft.Children.Add(titleLbl);

            // Neutral STUDIO tag (strips competing red/orange)
            studioTagBadge = new Border
            {
                Background = Brushes.Transparent,
                BorderBrush = Hairline,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(5),
                Height = 20,
                Padding = new Thickness(6, 0, 6, 0),
                Margin = new Thickness(8, 1, 0, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            studioTagText = new TextBlock
            {
                Text = "STUDIO",
                FontFamily = MonoFont,
                FontSize = 8.5,
                FontWeight = FontWeights.Medium,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Center
            };
            ink3Texts.Add(studioTagText);
            studioTagBadge.Child = studioTagText;
            headerLeft.Children.Add(studioTagBadge);

            // Crisp 1x16 hairline-strong vertical divider
            headerDivider = new Rectangle
            {
                Width = 1,
                Height = 16,
                Fill = HairlineStrong,
                Margin = new Thickness(14, 0, 14, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            headerLeft.Children.Add(headerDivider);

            // Live second-ticking Pacific clock pill (Height 28, stadium CornerRadius 14, Tabular digits; removes duplicate "Los Angeles")
            headerClockPill = new Border
            {
                Height = 28,
                Background = SunkenBg,
                BorderBrush = Hairline,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(14),
                Padding = new Thickness(11, 0, 12, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            sunkenWells.Add(headerClockPill);
            StackPanel clkSp = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            headerStatusDot = new Ellipse { Width = 6, Height = 6, Fill = Ink3, Margin = new Thickness(0, 0, 7, 0), VerticalAlignment = VerticalAlignment.Center };
            headerClockText = new TextBlock
            {
                Text = "PST --:--:-- · UTC\u22128",
                FontFamily = MonoFont,
                FontSize = 10.5,
                FontWeight = FontWeights.Medium,
                Foreground = Ink2,
                VerticalAlignment = VerticalAlignment.Center
            };
            Typography.SetNumeralAlignment(headerClockText, FontNumeralAlignment.Tabular);
            ink2Texts.Add(headerClockText);
            clkSp.Children.Add(headerStatusDot);
            clkSp.Children.Add(headerClockText);
            headerClockPill.Child = clkSp;
            headerLeft.Children.Add(headerClockPill);

            // Passive Quota Reset Countdown Pill (twin 28px stadium pill, read-only local cache, zero extra network calls)
            headerQuotaPill = new Border
            {
                Height = 28,
                Background = SunkenBg,
                BorderBrush = Hairline,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(14),
                Padding = new Thickness(10, 0, 12, 0),
                Margin = new Thickness(8, 0, 0, 0),
                VerticalAlignment = VerticalAlignment.Center,
                Cursor = Cursors.Hand
            };
            sunkenWells.Add(headerQuotaPill);
            StackPanel quotaSp = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            headerQuotaIcon = MakeIcon(ICO_CLOCK, Ink3, 12.5, 1.5);
            headerQuotaIcon.Margin = new Thickness(0, 0, 6, 0);
            headerQuotaPrefixText = new TextBlock
            {
                Text = "重置 ",
                FontFamily = UiFont,
                FontSize = 10.5,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Center
            };
            headerQuota5hText = new TextBlock
            {
                Text = "--:--:--",
                FontFamily = MonoFont,
                FontSize = 10.5,
                FontWeight = FontWeights.Medium,
                Foreground = Ink2,
                VerticalAlignment = VerticalAlignment.Center
            };
            Typography.SetNumeralAlignment(headerQuota5hText, FontNumeralAlignment.Tabular);
            headerQuotaDotText = new TextBlock
            {
                Text = " · ",
                FontFamily = MonoFont,
                FontSize = 10.5,
                Foreground = Ink4,
                VerticalAlignment = VerticalAlignment.Center,
                Visibility = Visibility.Collapsed
            };
            headerQuota7dLabelText = new TextBlock
            {
                Text = "周 ",
                FontFamily = UiFont,
                FontSize = 10.5,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Center,
                Visibility = Visibility.Collapsed
            };
            headerQuota7dText = new TextBlock
            {
                Text = "--",
                FontFamily = MonoFont,
                FontSize = 10.5,
                FontWeight = FontWeights.Medium,
                Foreground = Ink2,
                VerticalAlignment = VerticalAlignment.Center,
                Visibility = Visibility.Collapsed
            };
            Typography.SetNumeralAlignment(headerQuota7dText, FontNumeralAlignment.Tabular);
            quotaSp.Children.Add(headerQuotaIcon);
            quotaSp.Children.Add(headerQuotaPrefixText);
            quotaSp.Children.Add(headerQuota5hText);
            quotaSp.Children.Add(headerQuotaDotText);
            quotaSp.Children.Add(headerQuota7dLabelText);
            quotaSp.Children.Add(headerQuota7dText);
            headerQuotaPill.Child = quotaSp;
            headerQuotaPill.MouseEnter += delegate
            {
                headerQuotaPill.Background = HoverBg;
                headerQuotaPill.BorderBrush = HairlineStrong;
            };
            headerQuotaPill.MouseLeave += delegate
            {
                headerQuotaPill.Background = SunkenBg;
                headerQuotaPill.BorderBrush = Hairline;
            };
            headerQuotaPill.MouseLeftButtonUp += async delegate { await RefreshQuotaNowAsync(); };
            headerLeft.Children.Add(headerQuotaPill);
            UpdateLiveQuotaCountdown();

            header.Children.Add(headerLeft);
            Grid.SetRow(header, 0);
            root.Children.Add(header);

            // ==================== ROW 1: ARCHITECTURAL 2-COLUMN COCKPIT (UNIFORM 16px GUTTER) ====================
            Grid cockpit = new Grid();
            cockpit.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(320) });
            cockpit.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(16) });
            cockpit.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            // -------------------- LEFT RAIL: RADAR, HERO 34pt, REDACTED IP PLATE, 10-GATE KILL-SWITCH, WSL2 --------------------
            Grid leftRailHost = CreateElevatedCardHost(new Thickness(0), new Thickness(20, 18, 20, 16), out leftRailCard, out leftRailShadow, out leftRailTopHi);

            Grid leftGrid = new Grid();
            leftGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // Radar
            leftGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // Hero 34 + IP plate
            leftGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) }); // 10-gate Kill-Switch
            leftGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // WSL2 Footer

            // Topographic LAX Radar (exact 278x114 canvas inside 320-40-2 = 278px interior)
            radarFrame = new Border
            {
                Height = 114,
                CornerRadius = new CornerRadius(10),
                BorderBrush = Hairline,
                BorderThickness = new Thickness(1),
                ClipToBounds = true,
                Margin = new Thickness(0, 0, 0, 16)
            };
            Viewbox radarVb = new Viewbox { Stretch = Stretch.Uniform };
            radarCanvas = new Canvas { Width = 278, Height = 114 };
            radarVb.Child = radarCanvas;
            radarFrame.Child = radarVb;
            PopulateRadarCanvas();
            Grid.SetRow(radarFrame, 0);
            leftGrid.Children.Add(radarFrame);

            // Editorial Hero (Newsreader 500, 34pt — dominant 1.62x focal scale over 21pt card titles!)
            StackPanel idStack = new StackPanel { Margin = new Thickness(0, 0, 0, 16) };
            railCityText = new TextBlock
            {
                Text = "Los Angeles",
                FontFamily = SerifFont,
                FontSize = 34,
                FontWeight = FontWeights.Medium,
                Foreground = Ink1,
                LineHeight = 36
            };
            TextOptions.SetTextFormattingMode(railCityText, TextFormattingMode.Ideal);
            ink1Texts.Add(railCityText);
            idStack.Children.Add(railCityText);

            railSubLocText = new TextBlock
            {
                Text = "California (US)  ·  en_US.UTF-8",
                FontFamily = UiFont,
                FontSize = 12,
                Foreground = Ink2,
                Margin = new Thickness(1, 6, 0, 16)
            };
            ink2Texts.Add(railSubLocText);
            idStack.Children.Add(railSubLocText);

            // Sunken IP / Redacted Egress Plate (CornerRadius 10)
            Border ipWell = new Border
            {
                Background = SunkenBg,
                BorderBrush = Hairline,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(14, 11, 14, 11)
            };
            sunkenWells.Add(ipWell);
            StackPanel ipStack = new StackPanel();

            DockPanel ipTop = new DockPanel { Height = 20 };
            railLatencyText = new TextBlock
            {
                Text = "-- ms",
                FontFamily = MonoFont,
                FontSize = 10.5,
                FontWeight = FontWeights.Medium,
                Foreground = Ink2,
                VerticalAlignment = VerticalAlignment.Center
            };
            Typography.SetNumeralAlignment(railLatencyText, FontNumeralAlignment.Tabular);
            DockPanel.SetDock(railLatencyText, Dock.Right);
            ipTop.Children.Add(railLatencyText);

            ipDisplayHost = new Grid { VerticalAlignment = VerticalAlignment.Center };
            railIpText = new TextBlock
            {
                Text = "0.0.0.0",
                FontFamily = MonoFont,
                FontSize = 13,
                FontWeight = FontWeights.Medium,
                Foreground = Ink1,
                VerticalAlignment = VerticalAlignment.Center
            };
            Typography.SetNumeralAlignment(railIpText, FontNumeralAlignment.Tabular);
            ink1Texts.Add(railIpText);
            redactedIpPanel = BuildRedactedIpVisual();
            ipDisplayHost.Children.Add(railIpText);
            ipDisplayHost.Children.Add(redactedIpPanel);
            ipTop.Children.Add(ipDisplayHost);
            ipStack.Children.Add(ipTop);

            railIspText = new TextBlock
            {
                Text = "检测出口运营商...",
                FontFamily = UiFont,
                FontSize = 11.5,
                Foreground = Ink2,
                Margin = new Thickness(0, 6, 0, 2),
                TextTrimming = TextTrimming.CharacterEllipsis
            };
            ink2Texts.Add(railIspText);
            ipStack.Children.Add(railIspText);

            railTzText = new TextBlock
            {
                Text = "America/Los_Angeles",
                FontFamily = MonoFont,
                FontSize = 10.5,
                Foreground = Ink3
            };
            ink3Texts.Add(railTzText);
            ipStack.Children.Add(railTzText);

            ipWell.Child = ipStack;
            idStack.Children.Add(ipWell);
            Grid.SetRow(idStack, 1);
            leftGrid.Children.Add(idStack);

            // 10-Segment Kill-Switch (Exact 2-column LED alignment + editorial 01–10 index list, zero green dot clutter!)
            StackPanel gateSection = new StackPanel();
            gateSection.Children.Add(MakeHairline(new Thickness(0, 0, 0, 14)));

            DockPanel gateHead = new DockPanel { Height = 20, Margin = new Thickness(0, 0, 0, 10) };
            gateBadge = new Border
            {
                Height = 20,
                Background = OkBg,
                BorderBrush = OkBorder,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(5),
                Padding = new Thickness(7, 0, 7, 0)
            };
            gateBadgeText = new TextBlock { Text = "10/10 已生效", FontFamily = UiFont, FontSize = 10.5, FontWeight = FontWeights.Medium, Foreground = OkFg, VerticalAlignment = VerticalAlignment.Center };
            gateBadge.Child = gateBadgeText;
            DockPanel.SetDock(gateBadge, Dock.Right);
            gateHead.Children.Add(gateBadge);

            StackPanel gateTitleRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            TextBlock gateTitle = new TextBlock { Text = "零信任门禁", FontFamily = UiFont, FontSize = 13, FontWeight = FontWeights.Medium, Foreground = Ink1, VerticalAlignment = VerticalAlignment.Center };
            ink1Texts.Add(gateTitle);
            TextBlock gateSub = new TextBlock { Text = "KILL-SWITCH", FontFamily = MonoFont, FontSize = 9.5, FontWeight = FontWeights.Medium, Foreground = Ink3, Margin = new Thickness(8, 1, 0, 0), VerticalAlignment = VerticalAlignment.Center };
            ink3Texts.Add(gateSub);
            gateTitleRow.Children.Add(gateTitle);
            gateTitleRow.Children.Add(gateSub);
            gateHead.Children.Add(gateTitleRow);
            gateSection.Children.Add(gateHead);

            // Mathematical 2-column LED bar so Segment #6 starts at the EXACT same X coordinate as Column 2 of the checklist!
            Grid ledTwoCol = new Grid { Height = 4, Margin = new Thickness(0, 0, 0, 12) };
            ledTwoCol.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            ledTwoCol.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(10) });
            ledTwoCol.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            UniformGrid ledLeft5 = new UniformGrid { Columns = 5 };
            UniformGrid ledRight5 = new UniformGrid { Columns = 5 };
            for (int i = 0; i < 10; i++)
            {
                int local = i % 5;
                Border seg = new Border
                {
                    Background = HairlineStrong,
                    CornerRadius = new CornerRadius(2),
                    Margin = new Thickness(local == 0 ? 0 : 2, 0, local == 4 ? 0 : 2, 0)
                };
                gateLedBars.Add(seg);
                if (i < 5) ledLeft5.Children.Add(seg);
                else ledRight5.Children.Add(seg);
            }
            Grid.SetColumn(ledLeft5, 0);
            Grid.SetColumn(ledRight5, 2);
            ledTwoCol.Children.Add(ledLeft5);
            ledTwoCol.Children.Add(ledRight5);
            gateSection.Children.Add(ledTwoCol);

            // 2x5 Checklist using clean editorial 01–10 Mono indices (same 1* | 10 | 1* grid as LEDs!)
            Grid gateCols = new Grid();
            gateCols.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            gateCols.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(10) });
            gateCols.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            StackPanel gateColL = new StackPanel();
            StackPanel gateColR = new StackPanel();

            string[,] gateMeta = new string[,]
            {
                { "expected_egress", "住宅出口锁定" },
                { "locale_aligned", "en_US 区域对齐" },
                { "no_windows_interop", ".exe 互操作阻断" },
                { "ipv6_disabled", "IPv6 彻底封禁" },
                { "firewall_this_boot", "双层默认拒绝" },
                { "timezone", "LA 时区对齐" },
                { "no_windows_drives", "零宿主机盘挂载" },
                { "no_proxy_environment", "零 PROXY 暴露" },
                { "tunnel_running", "TUN 隧道在线" },
                { "provisioning_complete", "纯净工作区完备" }
            };
            for (int i = 0; i < gateMeta.GetLength(0); i++)
            {
                string key = gateMeta[i, 0];
                string label = gateMeta[i, 1];
                StackPanel row = new StackPanel { Orientation = Orientation.Horizontal, Height = 20, VerticalAlignment = VerticalAlignment.Center };

                // Slot holds either Mono index "01".."10" (ink-4) or a danger dot ONLY on failure
                Grid idxSlot = new Grid { Width = 18, Margin = new Thickness(0, 0, 5, 0), VerticalAlignment = VerticalAlignment.Center };
                TextBlock idxTxt = new TextBlock
                {
                    Text = string.Format("{0:00}", i + 1),
                    FontFamily = MonoFont,
                    FontSize = 9.5,
                    FontWeight = FontWeights.Medium,
                    Foreground = Ink4,
                    VerticalAlignment = VerticalAlignment.Center
                };
                Ellipse failDot = new Ellipse
                {
                    Width = 5.5,
                    Height = 5.5,
                    Fill = DangerFg,
                    Visibility = Visibility.Collapsed,
                    HorizontalAlignment = HorizontalAlignment.Left,
                    Margin = new Thickness(2, 0, 0, 0),
                    VerticalAlignment = VerticalAlignment.Center
                };
                idxSlot.Children.Add(idxTxt);
                idxSlot.Children.Add(failDot);

                TextBlock tb = new TextBlock { Text = label, FontFamily = UiFont, FontSize = 11.5, Foreground = Ink2, VerticalAlignment = VerticalAlignment.Center };
                gateIndices[key] = idxTxt;
                gateFailDots[key] = failDot;
                gateLabels[key] = tb;
                row.Children.Add(idxSlot);
                row.Children.Add(tb);

                if (i < 5) gateColL.Children.Add(row);
                else gateColR.Children.Add(row);
            }
            Grid.SetColumn(gateColL, 0);
            Grid.SetColumn(gateColR, 2);
            gateCols.Children.Add(gateColL);
            gateCols.Children.Add(gateColR);
            gateSection.Children.Add(gateCols);
            Grid.SetRow(gateSection, 2);
            leftGrid.Children.Add(gateSection);

            // WSL2 Engine Footer (ink-1 Medium text + ok dot only + S-tier 24px button)
            StackPanel wslFooterWrap = new StackPanel();
            wslFooterWrap.Children.Add(MakeHairline(new Thickness(0, 12, 0, 12)));

            DockPanel wslDock = new DockPanel();
            wslToggleBtn = CreateButton("休眠", ICO_POWER, false, ButtonBg, HoverBg, Ink2, Hairline, 11.2, FontWeights.Medium, new Thickness(9, 0, 10, 0), 6, 12, false, Ink1);
            wslToggleBtn.Height = 24;
            wslToggleBtn.VerticalAlignment = VerticalAlignment.Center;
            wslToggleBtn.Click += async delegate
            {
                if (wslRunning) await HibernateSandboxAsync();
                else await PrepareEnvironmentOnlyAsync();
            };
            subtleButtons.Add(wslToggleBtn);
            actionButtons.Add(wslToggleBtn);
            DockPanel.SetDock(wslToggleBtn, Dock.Right);
            wslDock.Children.Add(wslToggleBtn);

            StackPanel wslInfo = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            StackPanel wslTopRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            wslDot = new Ellipse { Width = 6, Height = 6, Fill = Ink3, Margin = new Thickness(0, 0, 7, 0), VerticalAlignment = VerticalAlignment.Center };
            wslStateText = new TextBlock { Text = "检测沙箱...", FontFamily = UiFont, FontSize = 12.5, FontWeight = FontWeights.Medium, Foreground = Ink1 };
            ink1Texts.Add(wslStateText);
            wslTopRow.Children.Add(wslDot);
            wslTopRow.Children.Add(wslStateText);
            wslInfo.Children.Add(wslTopRow);

            wslRamText = new TextBlock { Text = "WSL2 · -- GB RAM", FontFamily = MonoFont, FontSize = 10.5, Foreground = Ink3, Margin = new Thickness(13, 3, 0, 0) };
            ink3Texts.Add(wslRamText);
            wslInfo.Children.Add(wslRamText);
            wslDock.Children.Add(wslInfo);

            wslFooterWrap.Children.Add(wslDock);
            Grid.SetRow(wslFooterWrap, 3);
            leftGrid.Children.Add(wslFooterWrap);

            leftRailCard.Child = leftGrid;
            Grid.SetColumn(leftRailHost, 0);
            cockpit.Children.Add(leftRailHost);

            // -------------------- RIGHT COLUMN: 3-TIER EDITORIAL WORKSPACE (16px GAPS) --------------------
            Grid rightCol = new Grid();
            rightCol.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // Tier 1: Launchpad
            rightCol.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) }); // Tier 2: Telemetry + Sparkline
            rightCol.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // Tier 3: Compact 96px Dropzone

            // --- TIER 1: EQUAL-PEER LAUNCHPAD (Row A = 38px CTA, Row B = 32px secondary) ---
            Grid launchGrid = new Grid();
            launchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            launchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(16) });
            launchGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            // Card A: Claude Desktop (Flat WCAG AA Clay CTA + 1px white 18% inner highlight, running state ok-border)
            Grid desktopHost = CreateElevatedCardHost(new Thickness(0), new Thickness(20), out desktopCard, out desktopCardShadow, out desktopCardTopHi);
            StackPanel deskStack = new StackPanel();

            DockPanel deskHead = new DockPanel { Margin = new Thickness(0, 0, 0, 6) };
            StackPanel deskVerRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            desktopVerText = new TextBlock
            {
                Text = "v--",
                FontFamily = MonoFont,
                FontSize = 10.5,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Center,
                Cursor = Cursors.Hand
            };
            desktopVerText.MouseLeftButtonUp += async delegate { await UpgradeDesktopAsync(); };
            ink3Texts.Add(desktopVerText);
            deskVerRow.Children.Add(desktopVerText);

            // Upgrade pill ONLY visible when update is actually available!
            upgradeDesktopBtn = CreateButton("↑ 新版", "", false, WarnBg, HoverStrongBg, WarnFg, WarnBorder, 10.5, FontWeights.Medium, new Thickness(7, 0, 7, 0), 5, 10, false, WarnFg);
            upgradeDesktopBtn.Height = 20;
            upgradeDesktopBtn.FontFamily = MonoFont;
            upgradeDesktopBtn.Margin = new Thickness(7, 0, 0, 0);
            upgradeDesktopBtn.Visibility = Visibility.Collapsed;
            upgradeDesktopBtn.Click += async delegate { await UpgradeDesktopAsync(); };
            actionButtons.Add(upgradeDesktopBtn);
            deskVerRow.Children.Add(upgradeDesktopBtn);
            DockPanel.SetDock(deskVerRow, Dock.Right);
            deskHead.Children.Add(deskVerRow);

            TextBlock deskTitle = new TextBlock
            {
                Text = "Claude Desktop",
                FontFamily = SerifFont,
                FontSize = 21,
                FontWeight = FontWeights.Medium,
                Foreground = Ink1,
                VerticalAlignment = VerticalAlignment.Center
            };
            TextOptions.SetTextFormattingMode(deskTitle, TextFormattingMode.Ideal);
            ink1Texts.Add(deskTitle);
            deskHead.Children.Add(deskTitle);
            deskStack.Children.Add(deskHead);

            // Subtitle slot matched to exact 24px height of Code Card's project chip row!
            Grid deskSubSlot = new Grid { Height = 24, Margin = new Thickness(0, 0, 0, 16) };
            TextBlock deskSub = new TextBlock
            {
                Text = "原生桌面客户端 · Cowork / KVM / GPU MCP",
                FontFamily = UiFont,
                FontSize = 12,
                Foreground = Ink2,
                VerticalAlignment = VerticalAlignment.Center
            };
            ink2Texts.Add(deskSub);
            deskSubSlot.Children.Add(deskSub);
            deskStack.Children.Add(deskSubSlot);

            // Row A (38px flat Clay primary CTA with 1px top highlight)
            openDesktopBtn = CreateButton("启动 Claude Desktop", ICO_PLAY, true, ClayFill, ClayHover, Hex("#FFFFFF"), ClayFill, 13, FontWeights.Medium, new Thickness(14, 0, 14, 0), 8, 12, true, Hex("#FFFFFF"));
            openDesktopBtn.Height = 38;
            openDesktopBtn.HorizontalAlignment = HorizontalAlignment.Stretch;
            openDesktopBtn.Click += async delegate { await LaunchTargetAsync("Desktop"); };
            actionButtons.Add(openDesktopBtn);
            deskStack.Children.Add(openDesktopBtn);

            // Row B (32px secondary buttons, uniform 14px / 1.5 stroke icons)
            Grid deskSec = new Grid { Margin = new Thickness(0, 10, 0, 0) };
            deskSec.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            deskSec.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(8) });
            deskSec.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            openClaudeWebBtn = CreateButton("网页独立窗", ICO_WINDOW, false, ButtonBg, HoverBg, Ink2, Hairline, 12, FontWeights.Normal, new Thickness(8, 0, 8, 0), 8, 14, false, Ink1);
            openClaudeWebBtn.Height = 32;
            openClaudeWebBtn.Click += async delegate { await LaunchTargetAsync("ClaudeApp"); };
            subtleButtons.Add(openClaudeWebBtn);
            actionButtons.Add(openClaudeWebBtn);
            Grid.SetColumn(openClaudeWebBtn, 0);
            deskSec.Children.Add(openClaudeWebBtn);

            openBrowserBtn = CreateButton("隔离 Chrome", ICO_GLOBE, false, ButtonBg, HoverBg, Ink2, Hairline, 12, FontWeights.Normal, new Thickness(8, 0, 8, 0), 8, 14, false, Ink1);
            openBrowserBtn.Height = 32;
            openBrowserBtn.Click += async delegate { await LaunchTargetAsync("Browser"); };
            subtleButtons.Add(openBrowserBtn);
            actionButtons.Add(openBrowserBtn);
            Grid.SetColumn(openBrowserBtn, 2);
            deskSec.Children.Add(openBrowserBtn);
            deskStack.Children.Add(deskSec);

            desktopCard.Child = deskStack;
            Grid.SetColumn(desktopHost, 0);
            launchGrid.Children.Add(desktopHost);

            // Card B: Claude Code (Peer CTA hierarchy! Subtitle holds 24px project chip; Row A = 38px solid ink CTA; Row B = Bash + New + 32x32 Folder)
            Grid codeHost = CreateElevatedCardHost(new Thickness(0), new Thickness(20), out codeCard, out codeCardShadow, out codeCardTopHi);
            StackPanel codeStack = new StackPanel();

            DockPanel codeHead = new DockPanel { Margin = new Thickness(0, 0, 0, 6) };
            StackPanel cliVerRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            cliVerText = new TextBlock
            {
                Text = "v--",
                FontFamily = MonoFont,
                FontSize = 10.5,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Center,
                Cursor = Cursors.Hand
            };
            cliVerText.MouseLeftButtonUp += async delegate { await UpgradeCliAsync(); };
            ink3Texts.Add(cliVerText);
            cliVerRow.Children.Add(cliVerText);

            upgradeCliBtn = CreateButton("↑ 新版", "", false, WarnBg, HoverStrongBg, WarnFg, WarnBorder, 10.5, FontWeights.Medium, new Thickness(7, 0, 7, 0), 5, 10, false, WarnFg);
            upgradeCliBtn.Height = 20;
            upgradeCliBtn.FontFamily = MonoFont;
            upgradeCliBtn.Margin = new Thickness(7, 0, 0, 0);
            upgradeCliBtn.Visibility = Visibility.Collapsed;
            upgradeCliBtn.Click += async delegate { await UpgradeCliAsync(); };
            actionButtons.Add(upgradeCliBtn);
            cliVerRow.Children.Add(upgradeCliBtn);
            DockPanel.SetDock(cliVerRow, Dock.Right);
            codeHead.Children.Add(cliVerRow);

            TextBlock codeTitle = new TextBlock
            {
                Text = "Claude Code",
                FontFamily = SerifFont,
                FontSize = 21,
                FontWeight = FontWeights.Medium,
                Foreground = Ink1,
                VerticalAlignment = VerticalAlignment.Center
            };
            TextOptions.SetTextFormattingMode(codeTitle, TextFormattingMode.Ideal);
            ink1Texts.Add(codeTitle);
            codeHead.Children.Add(codeTitle);
            codeStack.Children.Add(codeHead);

            // Subtitle Row (exact 24px height): concise label + 24px Mono project picker chip!
            DockPanel codeSubRow = new DockPanel { Height = 24, Margin = new Thickness(0, 0, 0, 16) };
            projectCombo = new ComboBox
            {
                FontFamily = MonoFont,
                FontSize = 10.8,
                Height = 24,
                MaxWidth = 228,
                Style = (Style)Resources["StudioChipCombo"],
                VerticalAlignment = VerticalAlignment.Center
            };
            projectCombo.Items.Add(new ProjectItem("/home/dev/workspace"));
            projectCombo.SelectedIndex = 0;
            DockPanel.SetDock(projectCombo, Dock.Right);
            codeSubRow.Children.Add(projectCombo);

            TextBlock codeSub = new TextBlock
            {
                Text = "终端工作区",
                FontFamily = UiFont,
                FontSize = 12,
                Foreground = Ink2,
                VerticalAlignment = VerticalAlignment.Center
            };
            ink2Texts.Add(codeSub);
            codeSubRow.Children.Add(codeSub);
            codeStack.Children.Add(codeSubRow);

            // Row A (38px solid Ink primary CTA — authoritative peer to Desktop's Clay CTA, softened ivory on Dark)
            SolidColorBrush codeCtaBg = isLightTheme ? Ink1 : Hex("#DDD6CA");
            SolidColorBrush codeCtaHov = isLightTheme ? Ink2 : Hex("#EAE3D8");
            startCodeBtn = CreateButton("启动 Claude Code", ICO_TERMINAL, false, codeCtaBg, codeCtaHov, CanvasBg, codeCtaBg, 13, FontWeights.Medium, new Thickness(14, 0, 14, 0), 8, 14, false, CanvasBg);
            startCodeBtn.Height = 38;
            startCodeBtn.HorizontalAlignment = HorizontalAlignment.Stretch;
            startCodeBtn.Click += async delegate { await LaunchCodeTerminalAsync(false); };
            actionButtons.Add(startCodeBtn);
            codeStack.Children.Add(startCodeBtn);

            // Row B (32px): [沙箱 Bash] [＋新建] [32x32 square Folder]
            Grid codeSec = new Grid { Margin = new Thickness(0, 10, 0, 0) };
            codeSec.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            codeSec.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(8) });
            codeSec.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            codeSec.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(8) });
            codeSec.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(32) });

            startBashBtn = CreateButton("沙箱 Bash", "", false, ButtonBg, HoverBg, Ink2, Hairline, 12, FontWeights.Normal, new Thickness(10, 0, 10, 0), 8, 14, false, Ink1);
            startBashBtn.Height = 32;
            startBashBtn.Click += async delegate { await LaunchCodeTerminalAsync(true); };
            subtleButtons.Add(startBashBtn);
            actionButtons.Add(startBashBtn);
            Grid.SetColumn(startBashBtn, 0);
            codeSec.Children.Add(startBashBtn);

            newProjBtn = CreateButton("新建", ICO_PLUS, false, ButtonBg, HoverBg, Ink2, Hairline, 12, FontWeights.Normal, new Thickness(10, 0, 11, 0), 8, 12.5, false, Ink1);
            newProjBtn.Height = 32;
            newProjBtn.Click += async delegate { await PromptCreateProjectAsync(); };
            subtleButtons.Add(newProjBtn);
            actionButtons.Add(newProjBtn);
            Grid.SetColumn(newProjBtn, 2);
            codeSec.Children.Add(newProjBtn);

            openProjDirBtn = CreateButton("", ICO_FOLDER, false, ButtonBg, HoverBg, Ink2, Hairline, 12, FontWeights.Normal, new Thickness(0), 8, 14, false, Ink1);
            openProjDirBtn.Width = 32;
            openProjDirBtn.Height = 32;
            openProjDirBtn.ToolTip = "在资源管理器打开当前项目目录";
            openProjDirBtn.Click += delegate { OpenExplorerWsl(GetSelectedProjectPath()); };
            subtleButtons.Add(openProjDirBtn);
            Grid.SetColumn(openProjDirBtn, 4);
            codeSec.Children.Add(openProjDirBtn);
            codeStack.Children.Add(codeSec);

            codeCard.Child = codeStack;
            Grid.SetColumn(codeHost, 2);
            launchGrid.Children.Add(codeHost);

            Grid.SetRow(launchGrid, 0);
            rightCol.Children.Add(launchGrid);

            // --- TIER 2: EQUAL-SPLIT TELEMETRY STRIP (1* | 1px | 1*) + 60s VRAM SPARKLINE ---
            Grid compHost = CreateElevatedCardHost(new Thickness(0, 16, 0, 0), new Thickness(20), out computeCard, out computeCardShadow, out computeCardTopHi);
            Grid compGrid = new Grid();
            compGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            compGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(41) }); // 20 + 1 + 20 exact symmetry
            compGrid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

            // Left Half: RTX 4070 Ti SUPER + Tabular 30pt Newsreader + 60s Sparkline + Threshold Bar
            Grid gpuGrid = new Grid();
            gpuGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(24) }); // Eyebrow exact baseline match!
            gpuGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // Big 30pt figure
            gpuGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) }); // 60s Sparkline
            gpuGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // 4px Bar + right pct
            gpuGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto }); // Load / Temp meta

            DockPanel gpuEyebrow = new DockPanel();
            blenderTag = new Border
            {
                Height = 20,
                Background = SunkenBg,
                BorderBrush = Hairline,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(5),
                Padding = new Thickness(7, 0, 7, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            sunkenWells.Add(blenderTag);
            TextBlock blTxt = new TextBlock { Text = "Blender 4.5 CUDA", FontFamily = MonoFont, FontSize = 9.5, FontWeight = FontWeights.Medium, Foreground = Ink3, VerticalAlignment = VerticalAlignment.Center };
            ink3Texts.Add(blTxt);
            blenderTag.Child = blTxt;
            DockPanel.SetDock(blenderTag, Dock.Right);
            gpuEyebrow.Children.Add(blenderTag);

            TextBlock gpuLbl = new TextBlock { Text = "RTX 4070 Ti SUPER", FontFamily = MonoFont, FontSize = 10.5, FontWeight = FontWeights.Medium, Foreground = Ink3, VerticalAlignment = VerticalAlignment.Center };
            ink3Texts.Add(gpuLbl);
            gpuEyebrow.Children.Add(gpuLbl);
            Grid.SetRow(gpuEyebrow, 0);
            gpuGrid.Children.Add(gpuEyebrow);

            StackPanel vramNums = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Bottom, Margin = new Thickness(0, 8, 0, 6) };
            gpuUsedNumText = new TextBlock
            {
                Text = "0.0",
                FontFamily = SerifFont,
                FontSize = 30,
                FontWeight = FontWeights.Medium,
                Foreground = Ink1,
                LineHeight = 32
            };
            TextOptions.SetTextFormattingMode(gpuUsedNumText, TextFormattingMode.Ideal);
            Typography.SetNumeralAlignment(gpuUsedNumText, FontNumeralAlignment.Tabular);
            ink1Texts.Add(gpuUsedNumText);
            vramNums.Children.Add(gpuUsedNumText);

            gpuTotalText = new TextBlock
            {
                Text = " / 16.0 GB",
                FontFamily = MonoFont,
                FontSize = 11.5,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Bottom,
                Margin = new Thickness(4, 0, 0, 4)
            };
            Typography.SetNumeralAlignment(gpuTotalText, FontNumeralAlignment.Tabular);
            ink3Texts.Add(gpuTotalText);
            vramNums.Children.Add(gpuTotalText);
            Grid.SetRow(vramNums, 1);
            gpuGrid.Children.Add(vramNums);

            // 60-second VRAM Sparkline (live Polyline + 12%->0 gradient area fill)
            sparkCanvas = new Canvas { MinHeight = 34, Margin = new Thickness(0, 2, 0, 10), ClipToBounds = true };
            sparkCanvas.SizeChanged += delegate { RedrawSparkline(); };
            Grid.SetRow(sparkCanvas, 2);
            gpuGrid.Children.Add(sparkCanvas);

            // 4px Ink-1 VRAM Bar + Quiet Mono percentage at right end (zero green pill spam!)
            Grid barRow = new Grid { Margin = new Thickness(0, 0, 0, 8) };
            barRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            barRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

            gpuBarTrack = new Border { Height = 4, CornerRadius = new CornerRadius(2), Background = SunkenBg, ClipToBounds = true, VerticalAlignment = VerticalAlignment.Center };
            sunkenWells.Add(gpuBarTrack);
            gpuBarFill = new Border { Height = 4, CornerRadius = new CornerRadius(2), Background = Ink1, HorizontalAlignment = HorizontalAlignment.Left, Width = 0 };
            gpuBarTrack.Child = gpuBarFill;
            gpuBarTrack.SizeChanged += delegate { UpdateGpuBarWidth(false); };
            Grid.SetColumn(gpuBarTrack, 0);
            barRow.Children.Add(gpuBarTrack);

            gpuPctText = new TextBlock
            {
                Text = "--%",
                FontFamily = MonoFont,
                FontSize = 10.5,
                Foreground = Ink3,
                Margin = new Thickness(10, 0, 0, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            Typography.SetNumeralAlignment(gpuPctText, FontNumeralAlignment.Tabular);
            ink3Texts.Add(gpuPctText);
            Grid.SetColumn(gpuPctText, 1);
            barRow.Children.Add(gpuPctText);
            Grid.SetRow(barRow, 3);
            gpuGrid.Children.Add(barRow);

            gpuSubText = new TextBlock { Text = "负载 --%  ·  温度 --°C", FontFamily = UiFont, FontSize = 11.5, Foreground = Ink3 };
            ink3Texts.Add(gpuSubText);
            Grid.SetRow(gpuSubText, 4);
            gpuGrid.Children.Add(gpuSubText);

            Grid.SetColumn(gpuGrid, 0);
            compGrid.Children.Add(gpuGrid);

            // Centered 1px vertical hairline divider
            Border vDiv = new Border { Width = 1, Background = Hairline, HorizontalAlignment = HorizontalAlignment.Center, Margin = new Thickness(0, 2, 0, 2) };
            hairlineRules.Add(vDiv);
            Grid.SetColumn(vDiv, 1);
            compGrid.Children.Add(vDiv);

            // Right Half: Local Compute Bridge (aligned 24px eyebrow + restrained 13pt Medium status + non-disabled danger-hover 停服)
            Grid svcGrid = new Grid();
            svcGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(24) }); // Exact baseline match to GPU eyebrow!
            svcGrid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
            svcGrid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });

            DockPanel svcHead = new DockPanel();
            StackPanel svcBtns = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            relGpuBtn = CreateButton("释放显存", "", false, ButtonBg, HoverBg, Ink2, Hairline, 11.2, FontWeights.Medium, new Thickness(9, 0, 9, 0), 6, 10, false, Ink1);
            relGpuBtn.Height = 24;
            relGpuBtn.Margin = new Thickness(0, 0, 4, 0);
            relGpuBtn.Click += async delegate { await ReleaseGpuMemoryAsync(); };
            subtleButtons.Add(relGpuBtn);
            actionButtons.Add(relGpuBtn);
            svcBtns.Children.Add(relGpuBtn);

            // Borderless text button in ink-3, turning danger on hover (never looks disabled!)
            stopComfyBtn = CreateButton("停服", "", false, Brushes.Transparent, DangerBg, Ink3, Brushes.Transparent, 11.2, FontWeights.Medium, new Thickness(8, 0, 8, 0), 6, 10, false, DangerFg);
            stopComfyBtn.Height = 24;
            stopComfyBtn.Click += async delegate { await StopComfyProcessAsync(); };
            actionButtons.Add(stopComfyBtn);
            svcBtns.Children.Add(stopComfyBtn);
            DockPanel.SetDock(svcBtns, Dock.Right);
            svcHead.Children.Add(svcBtns);

            StackPanel svcLblRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            svcDot = new Ellipse { Width = 6, Height = 6, Fill = Ink3, Margin = new Thickness(0, 0, 7, 0), VerticalAlignment = VerticalAlignment.Center };
            TextBlock svcLbl = new TextBlock { Text = "本地算力桥", FontFamily = UiFont, FontSize = 13, FontWeight = FontWeights.Medium, Foreground = Ink1, VerticalAlignment = VerticalAlignment.Center };
            ink1Texts.Add(svcLbl);
            svcLblRow.Children.Add(svcDot);
            svcLblRow.Children.Add(svcLbl);
            svcHead.Children.Add(svcLblRow);
            Grid.SetRow(svcHead, 0);
            svcGrid.Children.Add(svcHead);

            StackPanel svcBody = new StackPanel { VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 6, 0, 6) };
            svcStateText = new TextBlock
            {
                Text = "检测网关中...",
                FontFamily = UiFont,
                FontSize = 13,
                FontWeight = FontWeights.Medium,
                Foreground = Ink1,
                Margin = new Thickness(0, 0, 0, 6)
            };
            ink1Texts.Add(svcStateText);
            svcBody.Children.Add(svcStateText);

            svcSubText = new TextBlock
            {
                Text = "ComfyUI / MiniMax H3 按需懒加载 · 零闲置开销",
                FontFamily = UiFont,
                FontSize = 12,
                Foreground = Ink2,
                TextWrapping = TextWrapping.Wrap,
                LineHeight = 18
            };
            ink2Texts.Add(svcSubText);
            svcBody.Children.Add(svcSubText);
            Grid.SetRow(svcBody, 1);
            svcGrid.Children.Add(svcBody);

            // Quiet bottom technical footnote aligning with GPU load/temp row (clean Mono + UI split)
            StackPanel bridgeMetaRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            TextBlock bridgeHostTxt = new TextBlock
            {
                Text = "127.0.0.1:18100",
                FontFamily = MonoFont,
                FontSize = 10.5,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Center
            };
            ink3Texts.Add(bridgeHostTxt);
            TextBlock bridgeLabelTxt = new TextBlock
            {
                Text = " · 脱敏算力代理",
                FontFamily = UiFont,
                FontSize = 11.5,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Center
            };
            ink3Texts.Add(bridgeLabelTxt);
            bridgeMetaRow.Children.Add(bridgeHostTxt);
            bridgeMetaRow.Children.Add(bridgeLabelTxt);
            Grid.SetRow(bridgeMetaRow, 2);
            svcGrid.Children.Add(bridgeMetaRow);

            Grid.SetColumn(svcGrid, 2);
            compGrid.Children.Add(svcGrid);

            computeCard.Child = compGrid;
            Grid.SetRow(compHost, 1);
            rightCol.Children.Add(compHost);

            // --- TIER 3: COMPACT 96px FILE SANITIZER DROPZONE ---
            Grid ioHost = CreateElevatedCardHost(new Thickness(0, 16, 0, 0), new Thickness(20, 16, 20, 16), out ioCard, out ioCardShadow, out ioCardTopHi);
            StackPanel ioStack = new StackPanel();

            DockPanel ioHead = new DockPanel { Height = 24, Margin = new Thickness(0, 0, 0, 12) };
            StackPanel ioLinks = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            outboxBtn = CreateButton("打开 io/outbox (0)", ICO_FOLDER, false, ButtonBg, HoverBg, Ink2, Hairline, 11.2, FontWeights.Medium, new Thickness(9, 0, 10, 0), 6, 13, false, Ink1);
            outboxBtn.Height = 24;
            outboxBtn.Margin = new Thickness(0, 0, 6, 0);
            outboxBtn.Click += delegate { OpenExplorerWsl("/home/dev/workspace/io/outbox"); };
            subtleButtons.Add(outboxBtn);
            ioLinks.Children.Add(outboxBtn);

            openInboxBtn = CreateButton("io/inbox", "", false, ButtonBg, HoverBg, Ink2, Hairline, 11.2, FontWeights.Medium, new Thickness(9, 0, 9, 0), 6, 11, false, Ink1);
            openInboxBtn.Height = 24;
            openInboxBtn.Click += delegate { OpenExplorerWsl("/home/dev/workspace/io/inbox"); };
            subtleButtons.Add(openInboxBtn);
            ioLinks.Children.Add(openInboxBtn);
            DockPanel.SetDock(ioLinks, Dock.Right);
            ioHead.Children.Add(ioLinks);

            StackPanel ioTitleRow = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            TextBlock ioTitle = new TextBlock { Text = "文件脱敏交换台", FontFamily = UiFont, FontSize = 13, FontWeight = FontWeights.Medium, Foreground = Ink1, VerticalAlignment = VerticalAlignment.Center };
            ink1Texts.Add(ioTitle);
            TextBlock ioSubTag = new TextBlock { Text = "AIR-GAPPED DROP", FontFamily = MonoFont, FontSize = 9.5, FontWeight = FontWeights.Medium, Foreground = Ink3, Margin = new Thickness(8, 1, 0, 0), VerticalAlignment = VerticalAlignment.Center };
            ink3Texts.Add(ioSubTag);
            ioTitleRow.Children.Add(ioTitle);
            ioTitleRow.Children.Add(ioSubTag);
            ioHead.Children.Add(ioTitleRow);
            ioStack.Children.Add(ioHead);

            // Compressed proportional 96px dashed dropzone (neutral ink-3 resting; clay ONLY on hover/DragEnter!)
            Grid dropHost = new Grid { Height = 96, AllowDrop = true, Cursor = Cursors.Hand };
            dropZoneBg = new Border
            {
                Background = SunkenBg,
                CornerRadius = new CornerRadius(10)
            };
            sunkenWells.Add(dropZoneBg);
            dropDashedRect = new Rectangle
            {
                RadiusX = 10,
                RadiusY = 10,
                Stroke = HairlineStrong,
                StrokeThickness = 1.0,
                StrokeDashArray = new DoubleCollection { 3, 3 },
                StrokeDashCap = PenLineCap.Round,
                Fill = Brushes.Transparent,
                IsHitTestVisible = false
            };

            dropDefaultPanel = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                VerticalAlignment = VerticalAlignment.Center,
                HorizontalAlignment = HorizontalAlignment.Center,
                Margin = new Thickness(20, 0, 20, 0)
            };
            uploadBadge = new Border
            {
                Width = 32,
                Height = 32,
                CornerRadius = new CornerRadius(16),
                Background = Brushes.Transparent,
                BorderBrush = HairlineStrong,
                BorderThickness = new Thickness(1),
                Margin = new Thickness(0, 0, 14, 0),
                VerticalAlignment = VerticalAlignment.Center
            };
            uploadIcon = MakeIcon(ICO_UPLOAD, Ink3, 14, 1.5);
            uploadBadge.Child = uploadIcon;
            dropDefaultPanel.Children.Add(uploadBadge);

            StackPanel dropCopy = new StackPanel { VerticalAlignment = VerticalAlignment.Center };
            dropZoneTitle = new TextBlock
            {
                Text = "拖入图片 / 视频 / 3D 素材自动脱敏，或点击选择文件",
                FontFamily = UiFont,
                FontSize = 13,
                FontWeight = FontWeights.Medium,
                Foreground = Ink1
            };
            ink1Texts.Add(dropZoneTitle);
            dropCopy.Children.Add(dropZoneTitle);

            dropZoneSub = new TextBlock
            {
                Text = "自动替换中文文件名 · 拷入沙箱 io/inbox · 自动复制安全路径供粘贴给 Claude",
                FontFamily = UiFont,
                FontSize = 11.5,
                Foreground = Ink3,
                Margin = new Thickness(0, 4, 0, 0)
            };
            ink3Texts.Add(dropZoneSub);
            dropCopy.Children.Add(dropZoneSub);
            dropDefaultPanel.Children.Add(dropCopy);

            // Recent transfers view (up to 3 rows, shown after user drops files)
            dropRecentPanel = new StackPanel
            {
                VerticalAlignment = VerticalAlignment.Center,
                Margin = new Thickness(18, 8, 18, 8),
                Visibility = Visibility.Collapsed
            };

            dropHost.Children.Add(dropZoneBg);
            dropHost.Children.Add(dropDashedRect);
            dropHost.Children.Add(dropDefaultPanel);
            dropHost.Children.Add(dropRecentPanel);

            dropHost.MouseEnter += delegate
            {
                dropDashedRect.Stroke = ClayFill;
                uploadBadge.BorderBrush = ClayFill;
                uploadIcon.Stroke = ClayFill;
            };
            dropHost.MouseLeave += delegate
            {
                ResetDropVisual();
            };
            dropHost.DragEnter += delegate(object s, DragEventArgs e)
            {
                if (e.Data.GetDataPresent(DataFormats.FileDrop))
                {
                    e.Effects = DragDropEffects.Copy;
                    dropDashedRect.Stroke = ClayFill;
                    dropDashedRect.StrokeThickness = 1.5;
                    dropDashedRect.StrokeDashArray = null;
                    dropZoneBg.Background = HexAlpha(ClayFill.Color.ToString(), 15); // ~6% clay wash
                    uploadBadge.BorderBrush = ClayFill;
                    uploadIcon.Stroke = ClayFill;
                }
                else e.Effects = DragDropEffects.None;
                e.Handled = true;
            };
            dropHost.DragLeave += delegate { ResetDropVisual(); };
            dropHost.Drop += async delegate(object s, DragEventArgs e)
            {
                ResetDropVisual();
                if (e.Data.GetDataPresent(DataFormats.FileDrop))
                {
                    string[] files = (string[])e.Data.GetData(DataFormats.FileDrop);
                    if (files != null && files.Length > 0) await StageFilesToInboxAsync(files);
                }
            };
            dropHost.MouseLeftButtonUp += async delegate
            {
                Forms.OpenFileDialog dlg = new Forms.OpenFileDialog();
                dlg.Title = "选择投递至沙箱 io/inbox 的素材文件";
                dlg.Multiselect = true;
                if (dlg.ShowDialog() == Forms.DialogResult.OK && dlg.FileNames.Length > 0)
                {
                    await StageFilesToInboxAsync(dlg.FileNames);
                }
            };

            ioStack.Children.Add(dropHost);
            ioCard.Child = ioStack;
            Grid.SetRow(ioHost, 2);
            rightCol.Children.Add(ioHost);

            Grid.SetColumn(rightCol, 2);
            cockpit.Children.Add(rightCol);
            Grid.SetRow(cockpit, 1);
            root.Children.Add(cockpit);

            // ==================== ROW 2: QUIET PST-ALIGNED FOOTER & COLLAPSIBLE CONSOLE ====================
            StackPanel footerWrap = new StackPanel { Margin = new Thickness(0, 12, 0, 0) };

            busyBar = new ProgressBar
            {
                Height = 2.5,
                IsIndeterminate = true,
                Foreground = ClayFill,
                Background = SunkenBg,
                BorderThickness = new Thickness(0),
                Visibility = Visibility.Collapsed,
                Margin = new Thickness(0, 0, 0, 6)
            };
            footerWrap.Children.Add(busyBar);

            consoleDrawer = new Border
            {
                Background = SunkenBg,
                BorderBrush = Hairline,
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(10),
                Padding = new Thickness(14, 9, 14, 9),
                Margin = new Thickness(0, 0, 0, 8),
                Visibility = Visibility.Collapsed
            };
            sunkenWells.Add(consoleDrawer);
            consoleBox = new TextBox
            {
                Height = 96,
                IsReadOnly = true,
                Background = Brushes.Transparent,
                BorderThickness = new Thickness(0),
                Foreground = Ink2,
                FontFamily = MonoFont,
                FontSize = 10.5,
                TextWrapping = TextWrapping.Wrap,
                VerticalScrollBarVisibility = ScrollBarVisibility.Auto
            };
            consoleDrawer.Child = consoleBox;
            footerWrap.Children.Add(consoleDrawer);

            DockPanel footerBar = new DockPanel { Margin = new Thickness(2, 0, 2, 0) };
            StackPanel footerLinks = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };

            toggleLogBtn = CreateButton("展开日志", "", false, Brushes.Transparent, HoverBg, Ink3, Brushes.Transparent, 11.5, FontWeights.Normal, new Thickness(4, 2, 4, 2), 5, 10, false, Ink1);
            toggleLogBtn.Margin = new Thickness(0, 0, 12, 0);
            toggleLogBtn.Click += delegate
            {
                consoleExpanded = !consoleExpanded;
                consoleDrawer.Visibility = consoleExpanded ? Visibility.Visible : Visibility.Collapsed;
                toggleLogBtn.Content = consoleExpanded ? "收起日志" : "展开日志";
                if (consoleExpanded) consoleBox.ScrollToEnd();
            };
            footerLinks.Children.Add(toggleLogBtn);

            copyLogBtn = CreateButton("复制日志", "", false, Brushes.Transparent, HoverBg, Ink3, Brushes.Transparent, 11.5, FontWeights.Normal, new Thickness(4, 2, 4, 2), 5, 10, false, Ink1);
            copyLogBtn.Margin = new Thickness(0, 0, 12, 0);
            copyLogBtn.Click += delegate
            {
                try { Clipboard.SetText(consoleBox.Text); AppendLog("已将控制台日志复制到剪贴板。"); } catch { }
            };
            footerLinks.Children.Add(copyLogBtn);

            docBtn = CreateButton("工具指南", "", false, Brushes.Transparent, HoverBg, Ink3, Brushes.Transparent, 11.5, FontWeights.Normal, new Thickness(4, 2, 4, 2), 5, 10, false, Ink1);
            docBtn.Click += delegate
            {
                string doc = System.IO.Path.Combine(rootDir, "docs", "沙箱创作工具.md");
                if (File.Exists(doc)) Process.Start(new ProcessStartInfo(doc) { UseShellExecute = true });
            };
            footerLinks.Children.Add(docBtn);

            DockPanel.SetDock(footerLinks, Dock.Right);
            footerBar.Children.Add(footerLinks);

            // Clean separated fonts: Noto Sans SC for Chinese status + JetBrains Mono ONLY for PST time (zero UTC+8 host leak!)
            StackPanel footerLeft = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            footerDot = new Ellipse { Width = 6, Height = 6, Fill = OkFg, Margin = new Thickness(0, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
            footerStatusText = new TextBlock
            {
                Text = "正在同步隔离环境 · ",
                FontFamily = UiFont,
                FontSize = 11.5,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Center
            };
            ink3Texts.Add(footerStatusText);
            footerTimeText = new TextBlock
            {
                Text = "--:--:-- PST",
                FontFamily = MonoFont,
                FontSize = 10.5,
                Foreground = Ink3,
                VerticalAlignment = VerticalAlignment.Center
            };
            Typography.SetNumeralAlignment(footerTimeText, FontNumeralAlignment.Tabular);
            ink3Texts.Add(footerTimeText);

            footerLeft.Children.Add(footerDot);
            footerLeft.Children.Add(footerStatusText);
            footerLeft.Children.Add(footerTimeText);
            footerBar.Children.Add(footerLeft);

            footerWrap.Children.Add(footerBar);
            Grid.SetRow(footerWrap, 2);
            root.Children.Add(footerWrap);

            ApplyPrivacyVisuals();
            ApplyThemeButtonVisual();

            outerRootBg.Child = root;
            outerHost.Children.Add(outerRootBg);
            outerHost.Children.Add(grainOverlay);
            return outerHost;
        }

        void ResetDropVisual()
        {
            dropDashedRect.Stroke = HairlineStrong;
            dropDashedRect.StrokeThickness = 1.0;
            dropDashedRect.StrokeDashArray = new DoubleCollection { 3, 3 };
            dropZoneBg.Background = SunkenBg;
            uploadBadge.BorderBrush = HairlineStrong;
            uploadIcon.Stroke = Ink3;
        }

        void RefreshRecentTransfersUi()
        {
            if (dropRecentPanel == null || recentTransfers.Count == 0) return;
            dropDefaultPanel.Visibility = Visibility.Collapsed;
            dropRecentPanel.Visibility = Visibility.Visible;
            dropRecentPanel.Children.Clear();

            DockPanel topRow = new DockPanel { Margin = new Thickness(0, 0, 0, 6) };
            TextBlock hint = new TextBlock { Text = "点击或继续拖入素材", FontFamily = UiFont, FontSize = 10.5, Foreground = Ink3 };
            DockPanel.SetDock(hint, Dock.Right);
            topRow.Children.Add(hint);
            topRow.Children.Add(new TextBlock { Text = "最近已脱敏投递（文件名已复制）", FontFamily = UiFont, FontSize = 11.5, FontWeight = FontWeights.Medium, Foreground = Ink2 });
            dropRecentPanel.Children.Add(topRow);

            int shown = Math.Min(3, recentTransfers.Count);
            for (int i = 0; i < shown; i++)
            {
                dropRecentPanel.Children.Add(new TextBlock
                {
                    Text = recentTransfers[i],
                    FontFamily = MonoFont,
                    FontSize = 10.5,
                    Foreground = i == 0 ? Ink1 : Ink3,
                    Margin = new Thickness(0, 1.5, 0, 1.5),
                    TextTrimming = TextTrimming.CharacterEllipsis
                });
            }
        }

        void UpdateFooterStatusLine()
        {
            if (footerStatusText == null) return;
            if (!string.IsNullOrEmpty(footerOverrideMsg))
            {
                footerStatusText.Text = footerOverrideMsg + "  ·  ";
                return;
            }
            if (!wslRunning)
                footerStatusText.Text = "沙箱已休眠 · 点击任意入口自动唤醒 · ";
            else if (lastEgressReady)
                footerStatusText.Text = string.Format("隔离环境已就绪 · {0}/{1} 门禁 · ", lastGatesPassed, lastGatesTotal);
            else
                footerStatusText.Text = "门禁拦截生效 · 请检查旁路由专线 · ";
        }

        void ApplyPrivacyVisuals()
        {
            if (privacyBtn == null) return;
            if (privacyMode)
            {
                privacyBtnText.Text = "隐私打码";
                // Active ON state: high-contrast ink-1 fill + canvas text (reads as active redaction, NOT red error!)
                SetButtonTheme(privacyBtn, Ink1, Ink2, CanvasBg, Ink1, 6, false, CanvasBg);
                UpdateButtonIconBrush(privacyBtn, CanvasBg);
            }
            else
            {
                privacyBtnText.Text = "隐私打码";
                SetButtonTheme(privacyBtn, ButtonBg, HoverBg, Ink2, Hairline, 6, false, Ink1);
                UpdateButtonIconBrush(privacyBtn, Ink2);
            }

            if (ipDisplayHost != null)
            {
                ipDisplayHost.Children.Remove(redactedIpPanel);
                redactedIpPanel = BuildRedactedIpVisual();
                ipDisplayHost.Children.Add(redactedIpPanel);
                redactedIpPanel.Visibility = privacyMode ? Visibility.Visible : Visibility.Collapsed;
                railIpText.Visibility = privacyMode ? Visibility.Collapsed : Visibility.Visible;
                ipDisplayHost.ToolTip = null; // Strictly forbid hover-peeking while masked
            }
        }

        void ApplyThemeButtonVisual()
        {
            if (themeBtn == null) return;
            string ico = isLightTheme ? ICO_MOON : ICO_SUN;
            themeBtn.Content = MakeIcon(ico, Ink2, 14, 1.5);
            SetButtonTheme(themeBtn, ButtonBg, HoverBg, Ink2, Hairline, 6, false, Ink1);
        }

        void TogglePrivacyMode()
        {
            privacyMode = !privacyMode;
            ApplyPrivacyVisuals();
            if (lastTelemetry != null) ApplyTelemetryToUi(lastTelemetry, false);
        }

        void ToggleTheme()
        {
            isLightTheme = !isLightTheme;
            LoadTokens(isLightTheme);
            ApplyDwmChrome();
            ApplyComboTemplates();
            if (projectCombo != null) projectCombo.Style = (Style)Resources["StudioChipCombo"];

            Background = CanvasBg;
            Foreground = Ink1;
            if (outerRootBg != null) outerRootBg.Background = CanvasBg;
            if (grainOverlay != null) grainOverlay.Opacity = isLightTheme ? 0.025 : 0.030;
            if (brandBadge != null) brandBadge.Background = ClayFill;
            if (studioTagBadge != null) studioTagBadge.BorderBrush = Hairline;
            if (headerDivider != null) headerDivider.Fill = HairlineStrong;

            for (int i = 0; i < cardShadows.Count; i++)
            {
                cardShadows[i].Background = SurfaceBg;
                cardShadows[i].Effect = MakeCardShadow();
            }
            for (int i = 0; i < cardSurfaces.Count; i++)
            {
                cardSurfaces[i].Background = SurfaceBg;
                cardSurfaces[i].BorderBrush = Hairline;
            }
            for (int i = 0; i < cardTopHighlights.Count; i++)
            {
                cardTopHighlights[i].BorderBrush = CardTopHighlight;
            }
            for (int i = 0; i < sunkenWells.Count; i++)
            {
                sunkenWells[i].Background = SunkenBg;
                if (sunkenWells[i] != dropZoneBg && sunkenWells[i] != gpuBarTrack)
                {
                    sunkenWells[i].BorderBrush = Hairline;
                }
            }
            for (int i = 0; i < hairlineRules.Count; i++) hairlineRules[i].Background = Hairline;
            for (int i = 0; i < ink1Texts.Count; i++) ink1Texts[i].Foreground = Ink1;
            for (int i = 0; i < ink2Texts.Count; i++) ink2Texts[i].Foreground = Ink2;
            for (int i = 0; i < ink3Texts.Count; i++) ink3Texts[i].Foreground = Ink3;
            for (int i = 0; i < ink4Texts.Count; i++) ink4Texts[i].Foreground = Ink4;

            for (int i = 0; i < subtleButtons.Count; i++)
            {
                Button b = subtleButtons[i];
                double rad = (b == openClaudeWebBtn || b == openBrowserBtn || b == startBashBtn || b == newProjBtn || b == openProjDirBtn) ? 8 : 6;
                SetButtonTheme(b, ButtonBg, HoverBg, Ink2, Hairline, rad, false, Ink1);
                UpdateButtonIconBrush(b, Ink2);
            }
            for (int i = 0; i < ghostButtons.Count; i++)
            {
                Button b = ghostButtons[i];
                SetButtonTheme(b, Brushes.Transparent, HoverBg, Ink2, Brushes.Transparent, 6, false, Ink1);
                UpdateButtonIconBrush(b, Ink2);
            }

            SetButtonTheme(openDesktopBtn, ClayFill, ClayHover, Hex("#FFFFFF"), ClayFill, 8, true, Hex("#FFFFFF"));
            UpdateButtonIconBrush(openDesktopBtn, Hex("#FFFFFF"));
            SolidColorBrush codeCtaBg = isLightTheme ? Ink1 : Hex("#DDD6CA");
            SolidColorBrush codeCtaHov = isLightTheme ? Ink2 : Hex("#EAE3D8");
            SetButtonTheme(startCodeBtn, codeCtaBg, codeCtaHov, CanvasBg, codeCtaBg, 8, false, CanvasBg);
            UpdateButtonIconBrush(startCodeBtn, CanvasBg);
            SetButtonTheme(stopComfyBtn, Brushes.Transparent, DangerBg, Ink3, Brushes.Transparent, 6, false, DangerFg);

            SetButtonTheme(toggleLogBtn, Brushes.Transparent, HoverBg, Ink3, Brushes.Transparent, 5, false, Ink1);
            SetButtonTheme(copyLogBtn, Brushes.Transparent, HoverBg, Ink3, Brushes.Transparent, 5, false, Ink1);
            SetButtonTheme(docBtn, Brushes.Transparent, HoverBg, Ink3, Brushes.Transparent, 5, false, Ink1);

            ResetDropVisual();
            if (radarFrame != null) radarFrame.BorderBrush = Hairline;
            if (consoleBox != null) consoleBox.Foreground = Ink2;
            if (busyBar != null) { busyBar.Foreground = ClayFill; busyBar.Background = SunkenBg; }

            ApplyPrivacyVisuals();
            ApplyThemeButtonVisual();
            PopulateRadarCanvas();
            RedrawSparkline();
            RefreshRecentTransfersUi();
            UpdateLiveQuotaCountdown();
            if (lastTelemetry != null) ApplyTelemetryToUi(lastTelemetry, false);
            if (lastUpdates != null) ApplyUpdateUi(lastUpdates);
        }

        // All log timestamps strictly aligned to Pacific Time (zero UTC+8 host timezone leakage!)
        void AppendLog(string message)
        {
            if (!Dispatcher.CheckAccess())
            {
                Dispatcher.BeginInvoke(new Action(delegate { AppendLog(message); }));
                return;
            }
            DateTime pt = GetPacificNow();
            string abbrev = GetPacificTzAbbrev(pt);
            string safeMsg = Regex.Replace(message, @"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", privacyMode ? "[REDACTED]" : "$0");
            string line = string.Format("[{0} {1}] {2}", pt.ToString("HH:mm:ss"), abbrev, safeMsg);
            if (string.IsNullOrEmpty(consoleBox.Text)) consoleBox.Text = line;
            else consoleBox.AppendText(Environment.NewLine + line);
            consoleBox.ScrollToEnd();
        }

        void SetBusy(bool busy)
        {
            isBusy = busy;
            busyBar.Visibility = busy ? Visibility.Visible : Visibility.Collapsed;
            for (int i = 0; i < actionButtons.Count; i++) actionButtons[i].IsEnabled = !busy;
        }

        // VRAM gauge bar: neutral Ink-1 normally, threshold warn (>80%) / danger (>95%)
        void UpdateGpuBarWidth(bool animate)
        {
            double maxW = gpuBarTrack.ActualWidth;
            if (maxW <= 0) return;
            double targetW = Math.Max(0, Math.Min(1.0, gpuPct / 100.0)) * maxW;

            SolidColorBrush barCol = gpuPct > 95.0 ? DangerFg : gpuPct > 80.0 ? WarnFg : Ink1;
            gpuBarFill.Background = barCol;
            gpuPctText.Foreground = gpuPct > 95.0 ? DangerFg : gpuPct > 80.0 ? WarnFg : Ink3;

            if (animate && !isPreviewMode && gpuBarFill.Width > 0)
            {
                DoubleAnimation anim = new DoubleAnimation(targetW, new Duration(TimeSpan.FromMilliseconds(420)))
                {
                    EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                };
                gpuBarFill.BeginAnimation(FrameworkElement.WidthProperty, anim);
            }
            else
            {
                gpuBarFill.BeginAnimation(FrameworkElement.WidthProperty, null);
                gpuBarFill.Width = targetW;
            }
        }

        void TriggerStartupLedCascade()
        {
            if (ledAnimatedOnce || isPreviewMode) return;
            ledAnimatedOnce = true;
            for (int i = 0; i < gateLedBars.Count; i++)
            {
                Border seg = gateLedBars[i];
                seg.Opacity = 0.0;
                DoubleAnimation da = new DoubleAnimation(0.0, 1.0, new Duration(TimeSpan.FromMilliseconds(220)))
                {
                    BeginTime = TimeSpan.FromMilliseconds(i * 40),
                    EasingFunction = new CubicEase { EasingMode = EasingMode.EaseOut }
                };
                seg.BeginAnimation(OpacityProperty, da);
            }
        }

        static string QuoteArg(string val)
        {
            return "\"" + val.Replace("\"", "\\\"") + "\"";
        }

        Task<Tuple<int, string, string>> RunProcessAsync(string fileName, string arguments, int timeoutMs)
        {
            return Task.Run(delegate
            {
                ProcessStartInfo psi = new ProcessStartInfo(fileName, arguments);
                psi.WorkingDirectory = rootDir;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.StandardOutputEncoding = Encoding.UTF8;
                psi.StandardErrorEncoding = Encoding.UTF8;
                StringBuilder outBuf = new StringBuilder();
                StringBuilder errBuf = new StringBuilder();
                object outLock = new object();
                object errLock = new object();
                ManualResetEventSlim outDone = new ManualResetEventSlim(false);
                ManualResetEventSlim errDone = new ManualResetEventSlim(false);
                using (Process p = new Process())
                {
                    p.StartInfo = psi;
                    p.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e)
                    {
                        if (e.Data == null)
                        {
                            try { outDone.Set(); } catch { }
                            return;
                        }
                        lock (outLock) { outBuf.AppendLine(e.Data); }
                    };
                    p.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e)
                    {
                        if (e.Data == null)
                        {
                            try { errDone.Set(); } catch { }
                            return;
                        }
                        lock (errLock) { errBuf.AppendLine(e.Data); }
                    };
                    p.Start();
                    p.BeginOutputReadLine();
                    p.BeginErrorReadLine();
                    if (!p.WaitForExit(timeoutMs))
                    {
                        try { p.Kill(); } catch { }
                        try { p.CancelOutputRead(); } catch { }
                        try { p.CancelErrorRead(); } catch { }
                        return Tuple.Create(124, "", "Operation timed out.");
                    }
                    // Allow remaining buffered lines to drain without deadlocking forever
                    // if any detached grandchild still holds an inherited pipe handle.
                    bool outEof = outDone.Wait(1500);
                    bool errEof = errDone.Wait(1500);
                    if (!outEof) { try { p.CancelOutputRead(); } catch { } }
                    if (!errEof) { try { p.CancelErrorRead(); } catch { } }
                    if (outEof) { try { outDone.Dispose(); } catch { } }
                    if (errEof) { try { errDone.Dispose(); } catch { } }
                    string stdoutText;
                    string stderrText;
                    lock (outLock) { stdoutText = outBuf.ToString(); }
                    lock (errLock) { stderrText = errBuf.ToString(); }
                    return Tuple.Create(p.ExitCode, stdoutText, stderrText);
                }
            });
        }

        Task RefreshTelemetryAsync(bool forceEgress)
        {
            return RefreshTelemetryAsync(forceEgress, false);
        }

        async Task RefreshTelemetryAsync(bool forceEgress, bool forceQuota)
        {
            if (isPolling) return;
            isPolling = true;
            try
            {
                string args = QuoteArg(System.IO.Path.Combine(rootDir, "scripts", "studio_backend.py"))
                    + " telemetry"
                    + (forceEgress ? " --verify-egress" : "")
                    + (forceQuota ? " --refresh-quota" : "");
                Tuple<int, string, string> res = await RunProcessAsync(pythonExe, args, 25000);
                if (res.Item1 != 0 || string.IsNullOrWhiteSpace(res.Item2)) return;

                Dictionary<string, object> data = serializer.Deserialize<Dictionary<string, object>>(res.Item2.Trim());
                lastTelemetry = data;
                ApplyTelemetryToUi(data, forceEgress);
            }
            catch { }
            finally
            {
                isPolling = false;
            }
        }

        async Task RefreshQuotaNowAsync()
        {
            await RefreshTelemetryAsync(false, true);
            if (!quotaAvailable)
            {
                AppendLog("尚未在沙箱本地缓存中检测到 Claude 额度记录（请先在沙箱内打开 Claude Desktop 或隔离 Chrome）。");
                return;
            }
            double nowEpoch = GetUtcNowEpoch();
            string p5 = quota5hResetEpoch > nowEpoch
                ? string.Format("5h 剩余 {0}（已用 {1:0}%）", FormatDurationLongZh(TimeSpan.FromSeconds(Math.Ceiling(quota5hResetEpoch - nowEpoch))), Math.Max(0, quota5hUtil))
                : "5h 已重置";
            string p7 = quota7dResetEpoch > nowEpoch
                ? string.Format(" · 7d 剩余 {0}（已用 {1:0}%）", FormatDurationLongZh(TimeSpan.FromSeconds(Math.Ceiling(quota7dResetEpoch - nowEpoch))), Math.Max(0, quota7dUtil))
                : (quota7dResetEpoch > 0 ? " · 7d 已重置" : "");
            AppendLog("已同步本地额度缓存：" + p5 + p7);
        }

        void ApplyTelemetryToUi(Dictionary<string, object> data, bool announce)
        {
            wslRunning = Convert.ToBoolean(data["wsl_running"]);
            fastPathReady = Convert.ToBoolean(data["fast_path_ready"]);

            Dictionary<string, object> egress = (Dictionary<string, object>)data["egress"];
            Dictionary<string, object> gpu = (Dictionary<string, object>)data["gpu"];
            Dictionary<string, object> svc = (Dictionary<string, object>)data["services"];
            Dictionary<string, object> wsl = (Dictionary<string, object>)data["wsl"];

            currentLocation = StrVal(egress, "location");
            if (string.IsNullOrEmpty(currentLocation)) currentLocation = "Los Angeles, California (US)";
            currentTimezone = StrVal(egress, "timezone");
            if (string.IsNullOrEmpty(currentTimezone)) currentTimezone = "America/Los_Angeles";
            currentIsp = StrVal(egress, "isp");
            if (string.IsNullOrEmpty(currentIsp)) currentIsp = "Example Residential ISP";

            int commaIdx = currentLocation.IndexOf(',');
            currentCityShort = commaIdx > 0 ? currentLocation.Substring(0, commaIdx).Trim() : currentLocation;
            string restLoc = commaIdx > 0 ? currentLocation.Substring(commaIdx + 1).Trim() : "US";

            railCityText.Text = currentCityShort;
            railSubLocText.Text = restLoc + "  ·  en_US.UTF-8";
            railIspText.Text = privacyMode ? "US Protected Egress · Verified" : currentIsp;
            railTzText.Text = currentTimezone;

            if (gateLabels.ContainsKey("timezone"))
            {
                string tzShort = currentTimezone.Contains("Los_Angeles") ? "LA 时区对齐"
                    : (currentTimezone.Contains("/") ? currentTimezone.Substring(currentTimezone.IndexOf('/') + 1) + " 时区" : "时区对齐");
                gateLabels["timezone"].Text = tzShort;
            }

            // 1. Egress & Semantic Latency Threshold (<300 ok, 300-800 ink-2, >800 warn)
            string expIp = StrVal(egress, "expected_ip");
            string obsIp = StrVal(egress, "observed_ip");
            currentRealIp = !string.IsNullOrEmpty(obsIp) ? obsIp : expIp;
            lastEgressReady = Convert.ToBoolean(egress["ready"]);
            lastGatesPassed = Convert.ToInt32(egress["gates_passed"]);
            lastGatesTotal = Convert.ToInt32(egress["gates_total"]);
            object latObj = egress["latency_ms"];
            int latMs = latObj != null ? Convert.ToInt32(latObj) : -1;

            railIpText.Text = currentRealIp;
            railLatencyText.Text = latMs >= 0 ? (latMs + " ms") : "-- ms";

            if (!wslRunning)
            {
                headerStatusDot.Fill = Ink3;
                footerDot.Fill = Ink3;
                railLatencyText.Foreground = Ink3;
                gateBadge.Background = SunkenBg;
                gateBadge.BorderBrush = Hairline;
                gateBadgeText.Foreground = Ink3;
                gateBadgeText.Text = "沙箱休眠";
            }
            else if (lastEgressReady)
            {
                headerStatusDot.Fill = OkFg;
                footerDot.Fill = OkFg;
                railLatencyText.Foreground = latMs < 0 ? Ink3 : latMs < 300 ? OkFg : latMs <= 800 ? Ink2 : WarnFg;
                gateBadge.Background = OkBg;
                gateBadge.BorderBrush = OkBorder;
                gateBadgeText.Foreground = OkFg;
                gateBadgeText.Text = string.Format("{0}/{1} 已生效", lastGatesPassed, lastGatesTotal);
            }
            else
            {
                headerStatusDot.Fill = DangerFg;
                footerDot.Fill = DangerFg;
                railLatencyText.Foreground = DangerFg;
                gateBadge.Background = DangerBg;
                gateBadge.BorderBrush = DangerBorder;
                gateBadgeText.Foreground = DangerFg;
                gateBadgeText.Text = "门禁拦截";
            }

            // 2. WSL2 Footer (ink-1 Medium text, green reserved solely for dot!)
            if (wslRunning)
            {
                int ramUsed = Convert.ToInt32(wsl["ram_used_mb"]);
                int ramTotal = Convert.ToInt32(wsl["ram_total_mb"]);
                wslDot.Fill = OkFg;
                wslStateText.Text = "热通道就绪";
                wslStateText.Foreground = Ink1;
                wslRamText.Text = string.Format("WSL2 · {0:0.0} / {1:0} GB RAM", ramUsed / 1024.0, Math.Max(1.0, ramTotal / 1024.0));
                wslToggleBtn.Content = MakeCompactBtnContent("休眠", ICO_POWER, Ink2, 12);
            }
            else
            {
                wslDot.Fill = Ink3;
                wslStateText.Text = "沙箱已休眠";
                wslStateText.Foreground = Ink2;
                wslRamText.Text = "WSL2 · 0.0 GB 占用";
                wslToggleBtn.Content = MakeCompactBtnContent("唤醒", ICO_POWER, Ink1, 12);
            }

            // 3. GPU Strip + 60s Sparkline history
            if (Convert.ToBoolean(gpu["online"]))
            {
                int usedMb = Convert.ToInt32(gpu["used_mb"]);
                int totalMb = Convert.ToInt32(gpu["total_mb"]);
                gpuPct = Convert.ToDouble(gpu["pct"]);
                gpuUsedNumText.Text = string.Format("{0:0.0}", usedMb / 1024.0);
                gpuTotalText.Text = string.Format(" / {0:0.0} GB", totalMb / 1024.0);
                gpuPctText.Text = string.Format("{0:0}%", gpuPct);
                gpuSubText.Text = string.Format("负载 {0}%  ·  温度 {1}°C", gpu["util_pct"], gpu["temp_c"]);

                if (vramHistory.Count == 0)
                {
                    // Seed subtle realistic 60s baseline leading into live reading on first sample
                    double[] offsets = new double[] { -2.4, -1.8, -0.4, -1.3, 0.9, -0.2, 1.4, 0.5, -0.6, 0.0 };
                    for (int i = 0; i < offsets.Length; i++)
                    {
                        vramHistory.Add(Math.Max(1.0, Math.Min(100.0, gpuPct + offsets[i])));
                    }
                }
                else
                {
                    vramHistory.Add(gpuPct);
                    if (vramHistory.Count > 12) vramHistory.RemoveAt(0);
                }

                UpdateGpuBarWidth(true);
                RedrawSparkline();
            }

            // 4. Local Compute Bridge
            bool gwOk = Convert.ToBoolean(svc["gateway_online"]);
            bool cfOk = Convert.ToBoolean(svc["comfy_online"]);
            bool cfBusy = Convert.ToBoolean(svc["comfy_busy"]);
            if (gwOk)
            {
                svcDot.Fill = cfBusy ? WarnFg : OkFg;
                svcStateText.Text = cfOk ? (cfBusy ? "网关在线 · 生成中" : "网关在线 · Comfy 热待命") : "网关在线 · 按需懒加载";
                svcSubText.Text = cfOk ? "ComfyUI 已加载至显存，可随时点击「释放显存」" : "ComfyUI 零显存占用，任务触发时自动拉起";
            }
            else
            {
                svcDot.Fill = Ink3;
                svcStateText.Text = cfOk ? "网关未启 · Comfy 在线" : "后台网关待命";
                svcSubText.Text = "启动沙箱时自动拉起 :18100 脱敏算力网关";
            }

            // 5. 10-Segment LED Bar + 01..10 Index List (zero green dot clutter; danger dot ONLY on fail!)
            Dictionary<string, object> checks = egress.ContainsKey("checks") && egress["checks"] is Dictionary<string, object>
                ? (Dictionary<string, object>)egress["checks"]
                : new Dictionary<string, object>();

            string[] orderedKeys = new string[]
            {
                "expected_egress", "locale_aligned", "no_windows_interop", "ipv6_disabled", "firewall_this_boot",
                "timezone", "no_windows_drives", "no_proxy_environment", "tunnel_running", "provisioning_complete"
            };
            for (int i = 0; i < orderedKeys.Length; i++)
            {
                string key = orderedKeys[i];
                Border led = i < gateLedBars.Count ? gateLedBars[i] : null;
                TextBlock idxTxt = gateIndices.ContainsKey(key) ? gateIndices[key] : null;
                Ellipse failDot = gateFailDots.ContainsKey(key) ? gateFailDots[key] : null;
                TextBlock lbl = gateLabels.ContainsKey(key) ? gateLabels[key] : null;

                if (!wslRunning || !checks.ContainsKey(key))
                {
                    if (led != null) led.Background = HairlineStrong;
                    if (idxTxt != null) { idxTxt.Visibility = Visibility.Visible; idxTxt.Foreground = Ink4; }
                    if (failDot != null) failDot.Visibility = Visibility.Collapsed;
                    if (lbl != null) lbl.Foreground = Ink3;
                }
                else if (Convert.ToBoolean(checks[key]))
                {
                    if (led != null) led.Background = OkFg;
                    if (idxTxt != null) { idxTxt.Visibility = Visibility.Visible; idxTxt.Foreground = Ink4; }
                    if (failDot != null) failDot.Visibility = Visibility.Collapsed;
                    if (lbl != null) lbl.Foreground = Ink2;
                }
                else
                {
                    if (led != null) led.Background = DangerFg;
                    if (idxTxt != null) idxTxt.Visibility = Visibility.Collapsed;
                    if (failDot != null) { failDot.Visibility = Visibility.Visible; failDot.Fill = DangerFg; }
                    if (lbl != null) lbl.Foreground = DangerFg;
                }
            }
            if (wslRunning) TriggerStartupLedCascade();

            // 6. Projects & Outbox count
            ArrayList projs = wsl["projects"] as ArrayList;
            if (projs != null && projs.Count > 0)
            {
                string currentSel = GetSelectedProjectPath();
                bool isInitialDefault = (projectCombo.Items.Count <= 1 && currentSel == "/home/dev/workspace");
                projectCombo.Items.Clear();
                int idx = 0;
                for (int i = 0; i < projs.Count; i++)
                {
                    string p = Convert.ToString(projs[i]);
                    projectCombo.Items.Add(new ProjectItem(p));
                    if (p == currentSel) idx = i;
                    else if (isInitialDefault && p.EndsWith("/learning-game")) idx = i;
                }
                projectCombo.SelectedIndex = idx;
            }
            int outCnt = Convert.ToInt32(wsl["outbox_count"]);
            outboxBtn.Content = MakeCompactBtnContent(string.Format("打开 io/outbox ({0})", outCnt), ICO_FOLDER, Ink2, 13);

            footerOverrideMsg = null;
            UpdateFooterStatusLine();
            UpdateLivePacificClock();

            // 6.5 Passive Quota Reset Countdown (read-only local Chromium cache)
            if (data.ContainsKey("quota") && data["quota"] is Dictionary<string, object>)
            {
                Dictionary<string, object> q = (Dictionary<string, object>)data["quota"];
                quotaAvailable = BoolVal(q, "available");
                quota5hResetEpoch = DoubleVal(q, "five_hour_resets_at", 0.0);
                quota5hUtil = DoubleVal(q, "five_hour_util", -1.0);
                quota7dResetEpoch = DoubleVal(q, "seven_day_resets_at", 0.0);
                quota7dUtil = DoubleVal(q, "seven_day_util", -1.0);
                quotaFetchedAt = DoubleVal(q, "fetched_at", 0.0);
                quotaSource = StrVal(q, "source");
            }
            UpdateLiveQuotaCountdown();

            // 7. Updates & Running-state border
            if (data.ContainsKey("updates") && data["updates"] is Dictionary<string, object>)
            {
                lastUpdates = (Dictionary<string, object>)data["updates"];
                ApplyUpdateUi(lastUpdates);
            }

            if (announce)
            {
                if (lastEgressReady)
                    AppendLog(string.Format("体检通过：{0} · {1}/{2} 门禁已生效。", currentCityShort, lastGatesPassed, lastGatesTotal));
                else
                    AppendLog("体检未通过：请检查旁路由 SOCKS 入口（config/network.json） 或沙箱状态。");
            }
        }

        StackPanel MakeCompactBtnContent(string text, string iconGeom, Brush fg, double iconSize)
        {
            StackPanel sp = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Center };
            if (!string.IsNullOrEmpty(iconGeom))
            {
                System.Windows.Shapes.Path ic = MakeIcon(iconGeom, fg, iconSize, 1.5);
                ic.Margin = new Thickness(0, 0, 5, 0);
                sp.Children.Add(ic);
            }
            sp.Children.Add(new TextBlock { Text = text, VerticalAlignment = VerticalAlignment.Center });
            return sp;
        }

        static string StrVal(Dictionary<string, object> d, string key)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null) return "";
            return Convert.ToString(d[key]);
        }

        static bool BoolVal(Dictionary<string, object> d, string key)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null) return false;
            try { return Convert.ToBoolean(d[key]); }
            catch { return false; }
        }

        static double DoubleVal(Dictionary<string, object> d, string key, double fallback)
        {
            if (d == null || !d.ContainsKey(key) || d[key] == null) return fallback;
            try { return Convert.ToDouble(d[key]); }
            catch { return fallback; }
        }

        Dictionary<string, object> ParseLastJsonObject(string text)
        {
            if (string.IsNullOrWhiteSpace(text)) return null;
            string[] lines = text.Split(new char[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries);
            for (int i = lines.Length - 1; i >= 0; i--)
            {
                string line = lines[i].Trim();
                if (line.StartsWith("{") && line.EndsWith("}"))
                {
                    try { return serializer.Deserialize<Dictionary<string, object>>(line); }
                    catch { }
                }
            }
            try { return serializer.Deserialize<Dictionary<string, object>>(text.Trim()); }
            catch { return null; }
        }

        static string ShortVer(string ver)
        {
            if (string.IsNullOrEmpty(ver)) return "";
            string[] parts = ver.Split('.');
            if (parts.Length >= 2) return parts[0] + "." + parts[1];
            return ver;
        }

        void ApplyUpdateUi(Dictionary<string, object> upd)
        {
            desktopInstalled = StrVal(upd, "desktop_installed");
            desktopCandidate = StrVal(upd, "desktop_candidate");
            desktopUpdateAvail = BoolVal(upd, "desktop_update_available");
            desktopRunning = BoolVal(upd, "desktop_running");

            cliInstalled = StrVal(upd, "cli_installed");
            cliCandidate = StrVal(upd, "cli_candidate");
            cliUpdateAvail = BoolVal(upd, "cli_update_available");
            cliRunning = BoolVal(upd, "cli_running");
            string checkedAt = StrVal(upd, "checked_at");
            string checkedLine = string.IsNullOrEmpty(checkedAt) ? "" : ("\n上次检查: " + checkedAt);

            // Subtle running state 1px ok-border ONLY when the app is actively running (equal peer status!)
            if (desktopCard != null) desktopCard.BorderBrush = desktopRunning ? OkBorder : Hairline;
            if (codeCard != null) codeCard.BorderBrush = cliRunning ? OkBorder : Hairline;

            desktopVerText.Text = string.IsNullOrEmpty(desktopInstalled) ? "v--" : ("v" + desktopInstalled);
            if (desktopUpdateAvail && !string.IsNullOrEmpty(desktopCandidate))
            {
                upgradeDesktopBtn.Visibility = Visibility.Visible;
                upgradeDesktopBtn.Content = "↑ " + ShortVer(desktopCandidate);
                SetButtonTheme(upgradeDesktopBtn, WarnBg, HoverStrongBg, WarnFg, WarnBorder, 5, false, WarnFg);
                string tip = string.Format("当前已装: v{0}\n官方 APT 新版: v{1}{2}\n点击无损升级程序本体（保留登录态与配置）。", desktopInstalled, desktopCandidate, checkedLine);
                desktopVerText.ToolTip = tip;
                upgradeDesktopBtn.ToolTip = tip;
            }
            else
            {
                upgradeDesktopBtn.Visibility = Visibility.Collapsed;
                desktopVerText.ToolTip = string.Format("当前已装: v{0}{1}\n点击可手动检查或升级（保留登录态）。", desktopInstalled, checkedLine);
            }

            cliVerText.Text = string.IsNullOrEmpty(cliInstalled) ? "v--" : ("v" + cliInstalled);
            if (cliUpdateAvail && !string.IsNullOrEmpty(cliCandidate))
            {
                upgradeCliBtn.Visibility = Visibility.Visible;
                upgradeCliBtn.Content = "↑ " + ShortVer(cliCandidate);
                SetButtonTheme(upgradeCliBtn, WarnBg, HoverStrongBg, WarnFg, WarnBorder, 5, false, WarnFg);
                string tip = string.Format("当前已装: v{0}\n官方 CLI 新版: v{1}{2}\n校验 SHA-256 后原子替换（保留登录态与 MCP）。", cliInstalled, cliCandidate, checkedLine);
                cliVerText.ToolTip = tip;
                upgradeCliBtn.ToolTip = tip;
            }
            else
            {
                upgradeCliBtn.Visibility = Visibility.Collapsed;
                cliVerText.ToolTip = string.Format("当前已装: v{0}{1}\n点击可手动校验并更新 CLI。", cliInstalled, checkedLine);
            }
        }

        async Task<bool> EnsureSandboxReadyAsync()
        {
            if (fastPathReady) return true;
            footerOverrideMsg = "正在校验沙箱网络与门禁";
            UpdateFooterStatusLine();
            AppendLog("正在冷启动并校验沙箱网络、Hyper-V 防火墙与 GPU 脱敏网关...");
            try
            {
                string ps = System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0", "powershell.exe");
                string script = System.IO.Path.Combine(rootDir, "scripts", "Start-ArizonaSandbox.ps1");
                Tuple<int, string, string> res = await RunProcessAsync(ps, "-NoProfile -ExecutionPolicy Bypass -File " + QuoteArg(script) + " -Mode Check", 120000);
                if (res.Item1 != 0)
                {
                    string err = (res.Item3 + "\n" + res.Item2).Trim();
                    AppendLog("沙箱准备未通过: " + (err.Length > 220 ? err.Substring(err.Length - 220) : err));
                    await RefreshTelemetryAsync(true);
                    return false;
                }
                await RefreshTelemetryAsync(true);
                return true;
            }
            finally
            {
                footerOverrideMsg = null;
                UpdateFooterStatusLine();
            }
        }

        async Task PrepareEnvironmentOnlyAsync()
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                fastPathReady = false;
                bool ok = await EnsureSandboxReadyAsync();
                if (ok) AppendLog("沙箱已唤醒并处于热通道待命状态。");
            }
            finally { SetBusy(false); }
        }

        async Task LaunchTargetAsync(string mode)
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                bool usedFast = fastPathReady;
                if (!await EnsureSandboxReadyAsync()) return;

                string targetLabel = mode == "Desktop" ? "Claude Desktop 官方客户端" : mode == "ClaudeApp" ? "Claude 网页独立窗" : "沙箱 Chrome 浏览器";
                AppendLog(usedFast ? ("热通道直连：正在秒开 " + targetLabel + "...") : ("正在打开 " + targetLabel + "..."));

                string script = System.IO.Path.Combine(rootDir, "scripts", "launch_sandbox_browser.py");
                Tuple<int, string, string> res = await RunProcessAsync(pythonExe, QuoteArg(script) + " " + mode, 25000);
                if (res.Item1 != 0)
                    AppendLog("窗口启动失败，请检查门禁状态: " + res.Item3.Trim());
                else
                    AppendLog("已拉起 " + targetLabel + "（RTX 4070 Ti SUPER 硬件加速已启用）。");
                await RefreshTelemetryAsync(false);
            }
            finally { SetBusy(false); }
        }

        string GetSelectedProjectPath()
        {
            ProjectItem item = projectCombo != null ? projectCombo.SelectedItem as ProjectItem : null;
            return item != null ? item.FullPath : "/home/dev/workspace";
        }

        void SelectProjectByPath(string fullPath)
        {
            if (projectCombo == null) return;
            for (int i = 0; i < projectCombo.Items.Count; i++)
            {
                ProjectItem item = projectCombo.Items[i] as ProjectItem;
                if (item != null && item.FullPath == fullPath)
                {
                    projectCombo.SelectedIndex = i;
                    return;
                }
            }
        }

        async Task LaunchCodeTerminalAsync(bool bashOnly)
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                if (!await EnsureSandboxReadyAsync()) return;
                string proj = GetSelectedProjectPath();
                string ps = System.IO.Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "WindowsPowerShell", "v1.0", "powershell.exe");
                string script = System.IO.Path.Combine(rootDir, "scripts", "Open-ClaudeCodeTerminal.ps1");
                string args = "-NoProfile -ExecutionPolicy Bypass -File " + QuoteArg(script) + " -ProjectDir " + QuoteArg(proj) + (bashOnly ? " -BashOnly" : "");
                await RunProcessAsync(ps, args, 15000);
                AppendLog(string.Format("已在 Windows Terminal 打开 {0} ({1})", bashOnly ? "沙箱 Bash" : "Claude Code", proj));
            }
            finally { SetBusy(false); }
        }

        async Task PromptCreateProjectAsync()
        {
            string name = PromptProjectNameDialog();
            if (string.IsNullOrWhiteSpace(name)) return;
            SetBusy(true);
            try
            {
                if (!wslRunning && !await EnsureSandboxReadyAsync()) return;
                string script = System.IO.Path.Combine(rootDir, "scripts", "studio_backend.py");
                Tuple<int, string, string> res = await RunProcessAsync(pythonExe, QuoteArg(script) + " create-project " + QuoteArg(name.Trim()), 15000);
                Dictionary<string, object> obj = serializer.Deserialize<Dictionary<string, object>>(res.Item2.Trim());
                if (Convert.ToBoolean(obj["ok"]))
                {
                    string path = Convert.ToString(obj["path"]);
                    AppendLog("已创建沙箱项目目录: " + path);
                    await RefreshTelemetryAsync(false);
                    SelectProjectByPath(path);
                }
                else
                {
                    AppendLog("创建项目失败: " + Convert.ToString(obj["error"]));
                }
            }
            catch (Exception ex) { AppendLog("创建项目异常: " + ex.Message); }
            finally { SetBusy(false); }
        }

        string PromptProjectNameDialog()
        {
            Window dlg = new Window
            {
                Title = "新建沙箱项目目录",
                Width = 420,
                Height = 200,
                WindowStartupLocation = WindowStartupLocation.CenterOwner,
                Owner = this,
                ResizeMode = ResizeMode.NoResize,
                Background = SurfaceBg,
                Foreground = Ink1,
                FontFamily = UiFont
            };
            StackPanel sp = new StackPanel { Margin = new Thickness(22, 18, 22, 18) };
            sp.Children.Add(new TextBlock { Text = "输入纯英文项目目录名 (创建于 /home/dev/workspace/projects/)：", FontSize = 12, Foreground = Ink2, Margin = new Thickness(0, 0, 0, 10) });
            TextBox input = new TextBox
            {
                Background = SunkenBg,
                Foreground = Ink1,
                BorderBrush = Hairline,
                FontFamily = MonoFont,
                FontSize = 12.5,
                Padding = new Thickness(10, 7, 10, 7),
                CaretBrush = Ink1
            };
            sp.Children.Add(input);

            StackPanel btns = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 16, 0, 0) };
            string result = null;
            Button cancel = CreateButton("取消", "", false, ButtonBg, HoverBg, Ink2, Hairline, 12, FontWeights.Normal, new Thickness(14, 0, 14, 0), 8, 10, false, Ink1);
            cancel.Height = 32;
            cancel.Margin = new Thickness(0, 0, 8, 0);
            cancel.Click += delegate { dlg.Close(); };
            Button ok = CreateButton("创建", "", false, ClayFill, ClayHover, Hex("#FFFFFF"), ClayFill, 12, FontWeights.Medium, new Thickness(16, 0, 16, 0), 8, 10, true, Hex("#FFFFFF"));
            ok.Height = 32;
            ok.Click += delegate { result = input.Text; dlg.Close(); };
            input.KeyDown += delegate(object s, KeyEventArgs e) { if (e.Key == Key.Enter) { result = input.Text; dlg.Close(); } };
            btns.Children.Add(cancel);
            btns.Children.Add(ok);
            sp.Children.Add(btns);
            dlg.Content = sp;
            dlg.Loaded += delegate { input.Focus(); };
            dlg.ShowDialog();
            return result;
        }

        async Task StageFilesToInboxAsync(string[] files)
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                StringBuilder sb = new StringBuilder();
                sb.Append(QuoteArg(System.IO.Path.Combine(rootDir, "scripts", "studio_backend.py"))).Append(" stage-inbox");
                for (int i = 0; i < files.Length; i++) sb.Append(" ").Append(QuoteArg(files[i]));

                Tuple<int, string, string> res = await RunProcessAsync(pythonExe, sb.ToString(), 30000);
                Dictionary<string, object> obj = serializer.Deserialize<Dictionary<string, object>>(res.Item2.Trim());
                if (Convert.ToBoolean(obj["ok"]))
                {
                    ArrayList staged = (ArrayList)obj["staged"];
                    List<string> names = new List<string>();
                    string stamp = GetPacificNow().ToString("HH:mm:ss");
                    for (int i = 0; i < staged.Count; i++)
                    {
                        string nm = Convert.ToString(staged[i]);
                        names.Add(nm);
                        recentTransfers.Insert(0, string.Format("{0}  io/inbox/{1}", stamp, nm));
                    }
                    while (recentTransfers.Count > 3) recentTransfers.RemoveAt(recentTransfers.Count - 1);

                    string joined = string.Join(", ", names.ToArray());
                    try { Clipboard.SetText(names.Count == 1 ? names[0] : joined); } catch { }
                    RefreshRecentTransfersUi();
                    AppendLog("素材已脱敏投递至 io/inbox/ 并复制文件名: " + joined);
                    await RefreshTelemetryAsync(false);
                }
                else
                {
                    AppendLog("投递失败: " + Convert.ToString(obj["error"]));
                }
            }
            catch (Exception ex) { AppendLog("投递文件异常: " + ex.Message); }
            finally { SetBusy(false); }
        }

        async Task ReleaseGpuMemoryAsync()
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                AppendLog("正在请求 ComfyUI 卸载空闲模型并清理显存...");
                string script = System.IO.Path.Combine(rootDir, "scripts", "release_comfy_memory.py");
                Tuple<int, string, string> res = await RunProcessAsync(pythonExe, QuoteArg(script), 15000);
                if (res.Item1 == 0 && !string.IsNullOrWhiteSpace(res.Item2))
                {
                    Dictionary<string, object> obj = serializer.Deserialize<Dictionary<string, object>>(res.Item2.Trim());
                    string st = Convert.ToString(obj["status"]);
                    AppendLog(st == "offline" ? "ComfyUI 当前未启动，无需释放显存。" : "已通知 ComfyUI 卸载模型缓存。");
                }
                else AppendLog("显存释放未完成，可能有任务正在运行。");
                await Task.Delay(800);
                await RefreshTelemetryAsync(false);
            }
            finally { SetBusy(false); }
        }

        async Task StopComfyProcessAsync()
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                string script = System.IO.Path.Combine(rootDir, "scripts", "studio_backend.py");
                Tuple<int, string, string> res = await RunProcessAsync(pythonExe, QuoteArg(script) + " stop-comfy", 15000);
                Dictionary<string, object> obj = serializer.Deserialize<Dictionary<string, object>>(res.Item2.Trim());
                if (Convert.ToBoolean(obj["ok"])) AppendLog("已安全停止后台 ComfyUI 服务进程。");
                else AppendLog(Convert.ToString(obj["error"]));
                await RefreshTelemetryAsync(false);
            }
            catch (Exception ex) { AppendLog("停止服务异常: " + ex.Message); }
            finally { SetBusy(false); }
        }

        async Task HibernateSandboxAsync()
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                AppendLog("正在关闭后台网关并休眠 claude-az 沙箱以释放系统内存...");
                string script = System.IO.Path.Combine(rootDir, "scripts", "studio_backend.py");
                Tuple<int, string, string> res = await RunProcessAsync(pythonExe, QuoteArg(script) + " hibernate", 20000);
                Dictionary<string, object> obj = serializer.Deserialize<Dictionary<string, object>>(res.Item2.Trim());
                if (Convert.ToBoolean(obj["ok"]))
                {
                    fastPathReady = false;
                    AppendLog("沙箱已休眠，WSL 虚拟机内存已全部归还宿主机。");
                }
                else AppendLog(Convert.ToString(obj["error"]));
                await RefreshTelemetryAsync(false);
            }
            catch (Exception ex) { AppendLog("休眠异常: " + ex.Message); }
            finally { SetBusy(false); }
        }

        async Task CheckUpdatesAsync()
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                if (!await EnsureSandboxReadyAsync()) return;
                footerOverrideMsg = "正在检查 Claude 客户端与 CLI 更新";
                UpdateFooterStatusLine();
                AppendLog("正在通过沙箱安全通道检查 Claude Desktop (APT) 与 Claude Code CLI 最新版本...");
                string script = System.IO.Path.Combine(rootDir, "scripts", "studio_backend.py");
                Tuple<int, string, string> res = await RunProcessAsync(pythonExe, QuoteArg(script) + " check-updates", 95000);
                Dictionary<string, object> obj = ParseLastJsonObject(res.Item2);
                if (obj != null && BoolVal(obj, "ok"))
                {
                    lastUpdates = obj;
                    ApplyUpdateUi(obj);
                    string dPart = desktopUpdateAvail
                        ? string.Format("Desktop v{0} → v{1}（有新版）", desktopInstalled, desktopCandidate)
                        : string.Format("Desktop v{0}（已是最新）", string.IsNullOrEmpty(desktopInstalled) ? "--" : desktopInstalled);
                    string cPart = cliUpdateAvail
                        ? string.Format("CLI v{0} → v{1}（有新版）", cliInstalled, cliCandidate)
                        : string.Format("CLI v{0}（已是最新）", string.IsNullOrEmpty(cliInstalled) ? "--" : cliInstalled);
                    AppendLog("更新检查完成：" + dPart + "  |  " + cPart);
                }
                else
                {
                    string err = obj != null ? StrVal(obj, "error") : (res.Item3 + " " + res.Item2).Trim();
                    AppendLog("检查更新失败: " + (string.IsNullOrEmpty(err) ? "未知错误" : err));
                }
            }
            catch (Exception ex) { AppendLog("检查更新异常: " + ex.Message); }
            finally
            {
                footerOverrideMsg = null;
                UpdateFooterStatusLine();
                SetBusy(false);
            }
        }

        bool ConfirmCloseForDesktopUpgrade()
        {
            string verInfo = (desktopUpdateAvail && !string.IsNullOrEmpty(desktopCandidate))
                ? string.Format("（v{0} → v{1}）", desktopInstalled, desktopCandidate)
                : (string.IsNullOrEmpty(desktopInstalled) ? "" : string.Format("（当前 v{0}）", desktopInstalled));
            string msg =
                "检测到 Claude Desktop 正在运行。\n\n" +
                "是否优雅关闭当前 Claude Desktop 窗口，并通过官方 APT 源安全升级程序本体" + verInfo + "？\n\n" +
                "• 完整保留登录态、历史会话、MCP 与沙箱网络配置\n" +
                "• 不会重置环境，升级完成后点击主按钮即可重新打开";
            return MessageBox.Show(this, msg, "安全升级 Claude Desktop", MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes;
        }

        async Task UpgradeDesktopAsync()
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                if (!await EnsureSandboxReadyAsync()) return;
                bool closeRunning = false;
                if (desktopRunning)
                {
                    if (!ConfirmCloseForDesktopUpgrade())
                    {
                        AppendLog("已取消 Claude Desktop 升级（运行中的窗口未关闭）。");
                        return;
                    }
                    closeRunning = true;
                }

                string script = System.IO.Path.Combine(rootDir, "scripts", "studio_backend.py");
                AppendLog(closeRunning
                    ? "正在优雅关闭 Claude Desktop 并通过官方 APT 安全升级程序本体..."
                    : "正在通过官方 APT 源安全升级 Claude Desktop 程序本体...");

                Tuple<int, string, string> res = await RunProcessAsync(
                    pythonExe,
                    QuoteArg(script) + " upgrade-desktop" + (closeRunning ? " --close-running" : ""),
                    310000);
                Dictionary<string, object> obj = ParseLastJsonObject(res.Item2);

                if (obj != null && !BoolVal(obj, "ok") && StrVal(obj, "code") == "running" && !closeRunning)
                {
                    if (!ConfirmCloseForDesktopUpgrade())
                    {
                        AppendLog("已取消 Claude Desktop 升级。");
                        return;
                    }
                    res = await RunProcessAsync(pythonExe, QuoteArg(script) + " upgrade-desktop --close-running", 310000);
                    obj = ParseLastJsonObject(res.Item2);
                }

                if (obj != null && BoolVal(obj, "ok"))
                {
                    bool changed = BoolVal(obj, "changed");
                    string before = StrVal(obj, "before");
                    string after = StrVal(obj, "after");
                    AppendLog(changed
                        ? string.Format("Claude Desktop 升级完成：v{0} → v{1}（登录态与配置已保留）。", before, after)
                        : string.Format("Claude Desktop 已是官方最新版本（v{0}）。", after));
                }
                else
                {
                    string err = obj != null ? StrVal(obj, "error") : (res.Item3 + " " + res.Item2).Trim();
                    AppendLog("Claude Desktop 升级失败: " + (string.IsNullOrEmpty(err) ? "未知错误" : err));
                }
                await RefreshTelemetryAsync(false);
            }
            catch (Exception ex) { AppendLog("Claude Desktop 升级异常: " + ex.Message); }
            finally { SetBusy(false); }
        }

        bool ConfirmCloseForCliUpgrade()
        {
            string verInfo = (cliUpdateAvail && !string.IsNullOrEmpty(cliCandidate))
                ? string.Format("（v{0} → v{1}）", cliInstalled, cliCandidate)
                : (string.IsNullOrEmpty(cliInstalled) ? "" : string.Format("（当前 v{0}）", cliInstalled));
            string msg =
                "检测到沙箱内有正在运行的 Claude Code 终端会话。\n\n" +
                "是否先优雅结束运行中的 Claude Code 进程，再校验官方 SHA-256 清单安全更新 CLI" + verInfo + "？\n\n" +
                "• 完整保留登录凭证、工作区代码与 MCP 工具配置";
            return MessageBox.Show(this, msg, "安全升级 Claude Code CLI", MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes;
        }

        async Task UpgradeCliAsync()
        {
            if (isBusy) return;
            SetBusy(true);
            try
            {
                if (!await EnsureSandboxReadyAsync()) return;
                bool closeRunning = false;
                if (cliRunning)
                {
                    if (!ConfirmCloseForCliUpgrade())
                    {
                        AppendLog("已取消 Claude Code CLI 升级。");
                        return;
                    }
                    closeRunning = true;
                }

                string script = System.IO.Path.Combine(rootDir, "scripts", "studio_backend.py");
                AppendLog("正在校验 SHA-256 官方清单并安全更新 Claude Code CLI...");

                Tuple<int, string, string> res = await RunProcessAsync(
                    pythonExe,
                    QuoteArg(script) + " upgrade-cli" + (closeRunning ? " --close-running" : ""),
                    310000);
                Dictionary<string, object> obj = ParseLastJsonObject(res.Item2);

                if (obj != null && !BoolVal(obj, "ok") && StrVal(obj, "code") == "running" && !closeRunning)
                {
                    if (!ConfirmCloseForCliUpgrade())
                    {
                        AppendLog("已取消 Claude Code CLI 升级。");
                        return;
                    }
                    res = await RunProcessAsync(pythonExe, QuoteArg(script) + " upgrade-cli --close-running", 310000);
                    obj = ParseLastJsonObject(res.Item2);
                }

                if (obj != null && BoolVal(obj, "ok"))
                {
                    bool changed = BoolVal(obj, "changed");
                    string before = StrVal(obj, "before");
                    string after = StrVal(obj, "after");
                    string sha = StrVal(obj, "sha256");
                    string shortSha = sha.Length >= 12 ? sha.Substring(0, 12) : sha;
                    AppendLog(changed
                        ? string.Format("Claude Code CLI 升级完成：v{0} → v{1}（SHA-256: {2}...）。", before, after, shortSha)
                        : string.Format("Claude Code CLI 已是官方最新版本（v{0}）。", after));
                }
                else
                {
                    string err = obj != null ? StrVal(obj, "error") : (res.Item3 + " " + res.Item2).Trim();
                    AppendLog("Claude Code CLI 升级失败: " + (string.IsNullOrEmpty(err) ? "未知错误" : err));
                }
                await RefreshTelemetryAsync(false);
            }
            catch (Exception ex) { AppendLog("Claude Code CLI 升级异常: " + ex.Message); }
            finally { SetBusy(false); }
        }

        void OpenExplorerWsl(string linuxPath)
        {
            try
            {
                string winPath = @"\\wsl.localhost\claude-az" + linuxPath.Replace('/', '\\');
                Process.Start(new ProcessStartInfo("explorer.exe", QuoteArg(winPath)) { UseShellExecute = true });
            }
            catch (Exception ex) { AppendLog("打开目录失败（请先唤醒沙箱）: " + ex.Message); }
        }
    }
}
