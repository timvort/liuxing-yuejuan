// twain_bridge.cs — 32 位 TWAIN 扫描桥接进程（流星阅卷专用）
//
// 目的：DR-G2090 的 TWAIN 数据源只有 32 位（C:\Windows\twain_32\GAR20\GAR20.DS），
// 64 位主程序加载不了；32 位进程走 TWAIN 直连佳能官方驱动，进纸全速流水
// （目标 ~1 秒/张，对比 WIA 路径 3.2 秒/张）。
//
// 编译（无需 SDK，系统自带 32 位 csc）：
//   C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe /nologo /platform:x86
//     /out:twain_bridge.exe /r:System.Drawing.dll twain_bridge.cs
//
// 用法：
//   twain_bridge.exe --list-sources
//   twain_bridge.exe --dpi 300 --gray --keyword DR-G2090 --out <目录> [--max 500]
//   twain_bridge.exe --dib2jpg <in.dib> <out.jpg>   （调试：单个 DIB 文件转 JPEG，无扫描仪可用）
// 进度输出（stdout，逐行 flush）：PAGE <n> <jpg路径>
//   stdout 固定 UTF-8（Main 里设 OutputEncoding），主程序按 UTF-8 解码；
//   但主程序不依赖路径字段——按 out 目录+页码自行拼路径，防编码差异。
// 结束写 <out>\done.json：{"pages": n, "ms": 耗时}
// 退出码：0 成功 / 2 进纸器无纸 / 3 未找到设备或设备离线 / 4 其他错误
// 中途停止：往 <out>\stop.flag 写任意内容，当前页完成后正常收尾退出。
//
// 2026-10-14 晚修复两 bug（当晚 4 批 27 页全废）：
// 1) 零识别：stdout 原按 ANSI(GBK) 输出中文路径，主程序按 UTF-8 解码成乱码 →
//    每页 FileNotFoundError → 批量扫描 0 页。现固定 UTF-8 输出。
// 2) 发灰发红/反相：SaveDibAsJpeg 的 8 位/1 位路径把「像素区」当「调色板」读
//    （基址应为 pDib+biSize，代码写成了 pDib+biSize+paletteSize）→ 颜色全乱。
//    现从正确基址读调色板，并尊重 biClrUsed。
//
// 2026-10-16 修复（宽高比压扁，用户报"卡变短、文字扁扁的"）：
// 3) 分辨率 FIX32 编码方向反了——TW_FIX32 = {Whole(int16)低16位, Frac(uint16)高16位}，
//    值 300 应打包为 300，旧代码写 dpi*65536（Whole=0/Frac=300 ≈ 0.005dpi），
//    驱动收到乱值只能按默认出图（实测 DR-G2090：横300/纵200）→ 像素非正方形，
//    A4 卡高被压扁 1/3。已按 pytwain float2fix 对照改正。
// 4) 保险：DIB 转图时读 biXPelsPerMeter/biYPelsPerMeter，横纵不一致（>3%）则把
//    稀疏轴重采样到稠密密度（只放大不缩小），并把真实 DPI 写进 JPEG 元数据。
//
// TWAIN 常量/结构以官方 twain.h 为准（对照 pytwain 2.3.0 lowlevel，
// TWAIN Working Group 规范）：
// - 三元组 DG/DAT/MSG：DAT 小值（CAPABILITY=1/IDENTITY=3/PARENT=4/PENDINGXFERS=5/
//   USERINTERFACE=9/IMAGENATIVEXFER=260），MSG 带组偏移（OPENDSM=0x0301 等）
// - 结构体 Pack=2；TW_IDENTITY 为 2.x 字段序（Id 最前，Info 34 字节）
// - TW_ONEVALUE：ItemType@0、Item@2（Pack=2 下 uint32 按 2 对齐）
// - IMAGENATIVE 传输：DS 返回 DIB 全局句柄，用后 GlobalFree
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace TwainBridge
{
    internal static class Tw
    {
        public const ushort DG_CONTROL = 1, DG_IMAGE = 2;
        public const ushort DAT_CAPABILITY = 1, DAT_IDENTITY = 3, DAT_PARENT = 4,
            DAT_PENDINGXFERS = 5, DAT_USERINTERFACE = 9, DAT_IMAGENATIVEXFER = 260;
        public const ushort MSG_GET = 1, MSG_GETCURRENT = 2, MSG_GETFIRST = 4,
            MSG_GETNEXT = 5, MSG_SET = 6,
            MSG_OPENDSM = 769, MSG_CLOSEDSM = 770,      // 0x0301/0x0302
            MSG_OPENDS = 1025, MSG_CLOSEDS = 1026,      // 0x0401/0x0402
            MSG_DISABLEDS = 1281, MSG_ENABLEDS = 1282,  // 0x0501/0x0502
            MSG_ENDXFER = 1793;                          // 0x0701
        public const ushort TWRC_SUCCESS = 0, TWRC_FAILURE = 1, TWRC_CANCEL = 3,
            TWRC_XFERDONE = 6, TWRC_ENDOFLIST = 7, TWRC_INFONOTSUPPORTED = 8;
        public const ushort TWCC_CHECKDEVICEONLINE = 23, TWCC_MAXCONNECTIONS = 4,
            TWCC_OPERATIONERROR = 5, TWCC_PAPERJAM = 20;
        public const ushort TWON_ONEVALUE = 5;
        public const ushort TWTY_INT16 = 1, TWTY_UINT16 = 4, TWTY_UINT32 = 5,
            TWTY_BOOL = 6, TWTY_FIX32 = 7;
        public const ushort TWSX_NATIVE = 0;
        public const uint ICAP_XFERMECH = 259, ICAP_XRESOLUTION = 4376,
            ICAP_YRESOLUTION = 4377, ICAP_PIXELTYPE = 257, ICAP_BITDEPTH = 4395,
            ICAP_XFERCOUNT = 4389;
        public const uint CAP_FEEDERENABLED = 4098, CAP_FEEDERLOADED = 4099,
            CAP_AUTOFEED = 4103, CAP_INDICATORS = 4107;
        public const ushort TWPT_BW = 0, TWPT_GRAY = 1, TWPT_RGB = 2;
        public const uint GMEM_MOVEABLE = 0x0002, GMEM_ZEROINIT = 0x0040;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 2)]
    internal struct TW_VERSION
    {
        public ushort MajorNum, MinorNum, Language, Country;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 34)]
        public string Info;
    }

    // TWAIN 2.x 字段序：Id 在最前
    [StructLayout(LayoutKind.Sequential, Pack = 2)]
    internal struct TW_IDENTITY
    {
        public uint Id;
        public TW_VERSION Version;
        public ushort ProtocolMajor, ProtocolMinor;
        public uint SupportedGroups;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 34)]
        public string Manufacturer;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 34)]
        public string ProductFamily;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 34)]
        public string ProductName;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 2)]
    internal struct TW_USERINTERFACE
    {
        public ushort ShowUI, ModalUI;
        public IntPtr hParent;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 2)]
    internal struct TW_CAPABILITY
    {
        public ushort Cap;
        public ushort ConType;
        public IntPtr hContainer;
    }

    [StructLayout(LayoutKind.Sequential, Pack = 2)]
    internal struct TW_PENDINGXFERS
    {
        public ushort Count;
        public uint EOJ;
    }

    internal static class Program
    {
        private static IntPtr _entry;        // DSM_Entry 导出地址
        private static IntPtr _appId;        // 应用身份
        private static IntPtr _srcId = IntPtr.Zero;   // 已打开源身份（源定向调用作 pDest）
        private static volatile bool _pumpRunning = true;

        [DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr LoadLibrary(string name);
        [DllImport("kernel32.dll", SetLastError = true)]
        static extern IntPtr GetProcAddress(IntPtr h, string name);
        [DllImport("kernel32.dll")] static extern IntPtr GlobalAlloc(uint flags, UIntPtr bytes);
        [DllImport("kernel32.dll")] static extern IntPtr GlobalLock(IntPtr h);
        [DllImport("kernel32.dll")] static extern bool GlobalUnlock(IntPtr h);
        [DllImport("kernel32.dll")] static extern IntPtr GlobalFree(IntPtr h);

        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        delegate ushort DsmEntryDelegate(IntPtr origin, IntPtr dest, ushort dg,
            ushort dat, ushort msg, IntPtr data);

        struct NativeMessage { public IntPtr hwnd, wParam, lParam; public uint message; }
        [DllImport("user32.dll")] static extern bool PeekMessage(out NativeMessage msg,
            IntPtr hWnd, uint min, uint max, uint remove);
        [DllImport("user32.dll")] static extern bool TranslateMessage(ref NativeMessage msg);
        [DllImport("user32.dll")] static extern IntPtr DispatchMessage(ref NativeMessage msg);

        static int Main(string[] args)
        {
            try
            {
                // stdout 重定向时 .NET 默认用 ANSI 代码页（中文系统=GBK），
                // 主程序按 UTF-8 解码会得到乱码路径 → 统一固定 UTF-8
                try { Console.OutputEncoding = Encoding.UTF8; } catch { }
                return Run(args);
            }
            catch (BridgedError e) { Console.Error.WriteLine("ERROR " + e.Message); return e.Code; }
            catch (Exception e) { Console.Error.WriteLine("ERROR " + e); return 4; }
            finally { _pumpRunning = false; }
        }

        class BridgedError : Exception
        {
            public readonly int Code;
            public BridgedError(string msg, int code) : base(msg) { Code = code; }
        }

        static int Run(string[] args)
        {
            string keyword = "DR-G2090", outDir = null;
            int dpi = 300, maxPages = 500;
            bool gray = true, listOnly = false;
            for (int i = 0; i < args.Length; i++)
            {
                string a = args[i];
                if (a == "--list-sources") listOnly = true;
                else if (a == "--dib2jpg" && i + 2 < args.Length)
                {
                    // 调试模式：把一个 DIB 文件按同样的转换逻辑存成 JPEG，
                    // 无扫描仪也能验证 DIB→JPEG 的颜色/方向处理是否正确
                    SaveDibAsJpegDibFile(args[i + 1], args[i + 2], 95L);
                    return 0;
                }
                else if (a == "--dpi" && i + 1 < args.Length) dpi = int.Parse(args[++i]);
                else if (a == "--gray") gray = true;
                else if (a == "--color") gray = false;
                else if (a == "--keyword" && i + 1 < args.Length) keyword = args[++i];
                else if (a == "--out" && i + 1 < args.Length) outDir = args[++i];
                else if (a == "--max" && i + 1 < args.Length) maxPages = int.Parse(args[++i]);
            }

            OpenDsm();
            try
            {
                var sources = EnumSources();
                Console.WriteLine("SOURCES " + sources.Count);
                foreach (var s in sources) Console.WriteLine("SOURCE " + s);
                Console.Out.Flush();
                if (listOnly) return 0;

                string chosen = PickSource(sources, keyword);
                if (chosen == null)
                    throw new BridgedError("未找到匹配 \"" + keyword + "\" 的 TWAIN 数据源", 3);
                return Scan(chosen, dpi, gray, outDir, maxPages);
            }
            finally { CloseDsm(); }
        }

        // ---------------- DSM 基础 ----------------
        static void OpenDsm()
        {
            // 32 位进程：TWAINDSM.dll（TWAIN 2.x）在 SysWOW64；退回 twain_32.dll（1.x）
            IntPtr h = LoadLibrary("TWAINDSM.dll");
            if (h == IntPtr.Zero) h = LoadLibrary("twain_32.dll");
            if (h == IntPtr.Zero)
                throw new BridgedError("未找到 32 位 TWAIN DSM（SysWOW64\\TWAINDSM.dll）", 4);
            _entry = GetProcAddress(h, "DSM_Entry");
            if (_entry == IntPtr.Zero)
                throw new BridgedError("DSM 无 DSM_Entry 导出", 4);

            var app = new TW_IDENTITY();
            app.Id = 0;
            app.ProtocolMajor = 2; app.ProtocolMinor = 4;
            app.SupportedGroups = Tw.DG_IMAGE | Tw.DG_CONTROL;
            app.Manufacturer = "LocalGrader";
            app.ProductFamily = "LocalGrader";
            app.ProductName = "LocalGrader";
            app.Version.MajorNum = 1; app.Version.MinorNum = 0;
            app.Version.Language = 0x0409; app.Version.Country = 0x0409;
            app.Version.Info = "LocalGrader 1.0";
            _appId = StructToPtrH(app);
            IntPtr dsmId = StructToPtrH(new TW_IDENTITY());

            StartPump();

            // TWAIN 2.x：pDest 必须指向 TW_IDENTITY（DSM 回填），NULL 会 rc=1
            ushort rc = Dsm(Tw.DG_CONTROL, Tw.DAT_PARENT, Tw.MSG_OPENDSM, _appId, dsmId);
            if (rc != Tw.TWRC_SUCCESS)
                throw new BridgedError("TWAIN DSM 打开失败 rc=" + rc
                    + " cc=" + LastStatus().ToString("X"), 4);
        }

        static void CloseDsm()
        {
            if (_appId != IntPtr.Zero)
                Dsm(Tw.DG_CONTROL, Tw.DAT_PARENT, Tw.MSG_CLOSEDSM, _appId, IntPtr.Zero);
            _pumpRunning = false;
        }

        static void StartPump()
        {
            var t = new Thread(PumpLoop) { IsBackground = true };
            t.Start();
        }

        static void PumpLoop()
        {
            while (_pumpRunning)
            {
                NativeMessage msg;
                while (PeekMessage(out msg, IntPtr.Zero, 0, 0, 1))
                {
                    TranslateMessage(ref msg);
                    DispatchMessage(ref msg);
                }
                Thread.Sleep(10);
            }
        }

        static ushort Dsm(ushort dg, ushort dat, ushort msg, IntPtr pData, IntPtr pDest)
        {
            // pOrigin 必须是应用身份（规范要求；NULL 部分 DSM 会拒绝）
            var fn = (DsmEntryDelegate)Marshal.GetDelegateForFunctionPointer(
                _entry, typeof(DsmEntryDelegate));
            return fn(_appId, pDest, dg, dat, msg, pData);
        }

        // 读 DSM/源状态码（失败诊断用）
        static ushort LastStatus()
        {
            IntPtr st = Marshal.AllocHGlobal(8);
            try
            {
                ushort rc = Dsm(Tw.DG_CONTROL, 6 /*DAT_STATUS*/, 1 /*MSG_GET*/, st, _srcId);
                if (rc != Tw.TWRC_SUCCESS) return 0xFFFF;
                return (ushort)Marshal.ReadInt16(st, 2);   // TW_STATUS.ConditionCode
            }
            finally { Marshal.FreeHGlobal(st); }
        }

        static ushort DsmSrc(ushort dg, ushort dat, ushort msg, IntPtr pData)
        {
            // 源定向调用：pDest = 已打开源身份
            return Dsm(dg, dat, msg, pData, _srcId);
        }

        // ---------------- 数据源枚举 ----------------
        static List<string> EnumSources()
        {
            var names = new List<string>();
            IntPtr id = StructToPtrH(new TW_IDENTITY());
            try
            {
                ushort rc = Dsm(Tw.DG_CONTROL, Tw.DAT_IDENTITY, Tw.MSG_GETFIRST, id, IntPtr.Zero);
                while (rc == Tw.TWRC_SUCCESS)
                {
                    var ident = (TW_IDENTITY)Marshal.PtrToStructure(id, typeof(TW_IDENTITY));
                    names.Add((ident.ProductName ?? "").TrimEnd('\0'));
                    rc = Dsm(Tw.DG_CONTROL, Tw.DAT_IDENTITY, Tw.MSG_GETNEXT, id, IntPtr.Zero);
                }
            }
            finally { Marshal.FreeHGlobal(id); }
            return names;
        }

        static string Flat(string s)
        {
            var sb = new StringBuilder();
            foreach (char c in (s ?? "").ToLowerInvariant())
                if (c != '-' && c != ' ') sb.Append(c);
            return sb.ToString();
        }

        static string PickSource(List<string> sources, string keyword)
        {
            string flat = Flat(keyword);
            foreach (var s in sources)
                if (Flat(s).Contains(flat)) return s;
            return null;
        }

        // ---------------- 扫描 ----------------
        static int Scan(string sourceName, int dpi, bool gray, string outDir, int maxPages)
        {
            var sw = System.Diagnostics.Stopwatch.StartNew();
            Directory.CreateDirectory(outDir);
            string stopFlag = Path.Combine(outDir, "stop.flag");

            // 找到并打开源（离线/未连接时 OPENDS 失败 → 退出码 3）
            IntPtr id = StructToPtrH(new TW_IDENTITY());
            ushort rc = Dsm(Tw.DG_CONTROL, Tw.DAT_IDENTITY, Tw.MSG_GETFIRST, id, IntPtr.Zero);
            IntPtr found = IntPtr.Zero;
            while (rc == Tw.TWRC_SUCCESS)
            {
                var ident = (TW_IDENTITY)Marshal.PtrToStructure(id, typeof(TW_IDENTITY));
                if (Flat(ident.ProductName ?? "") == Flat(sourceName)) { found = id; break; }
                rc = Dsm(Tw.DG_CONTROL, Tw.DAT_IDENTITY, Tw.MSG_GETNEXT, id, IntPtr.Zero);
            }
            if (found == IntPtr.Zero)
                throw new BridgedError("源枚举中途消失", 3);
            rc = Dsm(Tw.DG_CONTROL, Tw.DAT_IDENTITY, Tw.MSG_OPENDS, id, IntPtr.Zero);
            if (rc != Tw.TWRC_SUCCESS)
                throw new BridgedError("打开数据源失败（设备可能离线）rc=" + rc, 3);
            _srcId = id;

            try
            {
                Configure(dpi, gray);

                var ui = new TW_USERINTERFACE(); ui.ShowUI = 0; ui.ModalUI = 0; ui.hParent = IntPtr.Zero;
                IntPtr uiPtr = StructToPtrH(ui);
                rc = DsmSrc(Tw.DG_CONTROL, Tw.DAT_USERINTERFACE, Tw.MSG_ENABLEDS, uiPtr);
                Marshal.FreeHGlobal(uiPtr);
                if (rc != Tw.TWRC_SUCCESS)
                    throw new BridgedError("启用扫描源失败 rc=" + rc, 4);

                int pages = 0;
                IntPtr nativePtr = Marshal.AllocHGlobal(IntPtr.Size);
                try
                {
                    while (pages < maxPages)
                    {
                        if (File.Exists(stopFlag))
                        {
                            Console.WriteLine("STOP requested");
                            break;
                        }
                        rc = DsmSrc(Tw.DG_IMAGE, Tw.DAT_IMAGENATIVEXFER, Tw.MSG_GET, nativePtr);
                        if (rc != Tw.TWRC_XFERDONE)
                        {
                            EndXfer();
                            if (pages == 0)
                                return 2;          // 首页失败 = 进纸器无纸
                            break;                  // 后续失败 = 没有更多页
                        }
                        IntPtr hDib = Marshal.ReadIntPtr(nativePtr);
                        pages++;
                        string path = Path.Combine(outDir, "page_" + pages.ToString("000") + ".jpg");
                        SaveDibAsJpeg(hDib, path, 92L);
                        GlobalFree(hDib);
                        Console.WriteLine("PAGE " + pages + " " + path);
                        Console.Out.Flush();

                        if (EndXfer() == 0) break;   // 无剩余页
                    }
                }
                finally { Marshal.FreeHGlobal(nativePtr); }

                var ui2 = new TW_USERINTERFACE(); ui2.ShowUI = 0; ui2.ModalUI = 0; ui2.hParent = IntPtr.Zero;
                IntPtr ui2Ptr = StructToPtrH(ui2);
                DsmSrc(Tw.DG_CONTROL, Tw.DAT_USERINTERFACE, Tw.MSG_DISABLEDS, ui2Ptr);
                Marshal.FreeHGlobal(ui2Ptr);

                sw.Stop();
                File.WriteAllText(Path.Combine(outDir, "done.json"),
                    "{\"pages\": " + pages + ", \"ms\": " + sw.ElapsedMilliseconds + "}");
                Console.WriteLine("DONE " + pages + " pages in " + sw.ElapsedMilliseconds + " ms");
                Console.Out.Flush();
                return 0;
            }
            finally
            {
                Dsm(Tw.DG_CONTROL, Tw.DAT_IDENTITY, Tw.MSG_CLOSEDS, id, id);
                _srcId = IntPtr.Zero;
                Marshal.FreeHGlobal(id);
            }
        }

        static ushort EndXfer()
        {
            IntPtr pend = StructToPtrH(new TW_PENDINGXFERS());
            ushort rc = DsmSrc(Tw.DG_CONTROL, Tw.DAT_PENDINGXFERS, Tw.MSG_ENDXFER, pend);
            ushort count = (ushort)Marshal.ReadInt16(pend);
            Marshal.FreeHGlobal(pend);
            return (rc == Tw.TWRC_SUCCESS) ? count : (ushort)0;
        }

        // ---------------- 能力设置 ----------------
        static void Configure(int dpi, bool gray)
        {
            SetCap(Tw.ICAP_XFERMECH, Tw.TWTY_UINT16, Tw.TWSX_NATIVE);
            // TW_FIX32 内存布局（小端）：Whole 在低 16 位、Frac 在高 16 位，
            // 整数 dpi 打包后就是 dpi 本身。之前误写 dpi*65536（Whole=0/Frac=dpi
            // ≈ 0.005dpi），驱动只按默认（横300/纵200）出图 → 卡被压扁。
            uint fx = (uint)dpi;
            SetCap(Tw.ICAP_XRESOLUTION, Tw.TWTY_FIX32, fx);
            SetCap(Tw.ICAP_YRESOLUTION, Tw.TWTY_FIX32, fx);
            SetCap(Tw.ICAP_PIXELTYPE, Tw.TWTY_UINT16, gray ? Tw.TWPT_GRAY : Tw.TWPT_RGB);
            // 明确要 8 位（部分驱动 PIXELTYPE=GRAY 默认给 1 位黑白，笔迹太细）
            TrySetCap(Tw.ICAP_BITDEPTH, Tw.TWTY_UINT16, 8);
            SetCap(Tw.CAP_INDICATORS, Tw.TWTY_BOOL, 0);      // 失败不致命
            SetCap(Tw.CAP_FEEDERENABLED, Tw.TWTY_BOOL, 1);
            SetCap(Tw.CAP_AUTOFEED, Tw.TWTY_BOOL, 1);
        }

        static void SetCap(uint cap, ushort itemType, uint value)
        {
            if (!TrySetCap(cap, itemType, value))
                throw new BridgedError("设置能力 0x" + cap.ToString("X") + " 失败", 4);
        }

        static bool TrySetCap(uint cap, ushort itemType, uint value)
        {
            IntPtr h = AllocContainer(itemType, value);
            try
            {
                var cs = new TW_CAPABILITY();
                cs.Cap = (ushort)cap; cs.ConType = Tw.TWON_ONEVALUE; cs.hContainer = h;
                IntPtr p = StructToPtrH(cs);
                ushort rc = DsmSrc(Tw.DG_CONTROL, Tw.DAT_CAPABILITY, Tw.MSG_SET, p);
                Marshal.FreeHGlobal(p);
                return rc == Tw.TWRC_SUCCESS || rc == Tw.TWRC_INFONOTSUPPORTED;
            }
            finally { GlobalFree(h); }
        }

        static IntPtr AllocContainer(ushort itemType, uint value)
        {
            // Pack=2：ItemType@0、Item@2，共 6 字节
            IntPtr h = GlobalAlloc(Tw.GMEM_MOVEABLE | Tw.GMEM_ZEROINIT, (UIntPtr)6);
            IntPtr p = GlobalLock(h);
            Marshal.WriteInt16(p, (short)itemType);
            Marshal.WriteInt32(p, 2, (int)value);
            GlobalUnlock(h);
            return h;
        }

        // ---------------- DIB → JPEG ----------------
        static void SaveDibAsJpegDibFile(string dibPath, string jpgPath, long quality)
        {
            // 调试用：.dib 文件 = BITMAPFILEHEADER(14B) + BITMAPINFO(头+调色板+像素)。
            // 跳过 14 字节文件头，从 BITMAPINFO 开始走与扫描传输相同的转换逻辑
            byte[] all = File.ReadAllBytes(dibPath);
            IntPtr p = Marshal.AllocHGlobal(all.Length - 14);
            Marshal.Copy(all, 14, p, all.Length - 14);
            try
            {
                ConvertDibToBmp(p, jpgPath, quality);
            }
            finally { Marshal.FreeHGlobal(p); }
        }

        static void ConvertDibToBmp(IntPtr pDib, string path, long quality)
        {
            int biSize = Marshal.ReadInt32(pDib, 0);
            int w = Marshal.ReadInt32(pDib, 4);
            int h = Marshal.ReadInt32(pDib, 8);
            int bitCount = Marshal.ReadInt16(pDib, 14);
            int compression = Marshal.ReadInt32(pDib, 16);
            int clrUsed = Marshal.ReadInt32(pDib, 32);   // biClrUsed（0 = 位深默认全色）
            int xppm = Marshal.ReadInt32(pDib, 24);      // biXPelsPerMeter
            int yppm = Marshal.ReadInt32(pDib, 28);      // biYPelsPerMeter
            if (compression != 0)   // BI_RGB only
                throw new BridgedError("DIB 压缩类型 " + compression + " 不支持", 4);
            bool topDown = h < 0;
            if (topDown) h = -h;
            // 修复（2026-10-14 晚）：调色板紧跟信息头（pDib+biSize），此前误把
            // 像素区当调色板读 → 颜色全乱（发灰/发红/反相）。biClrUsed 优先。
            int palEntries = 0;
            if (bitCount <= 8)
                palEntries = clrUsed > 0 ? clrUsed : (1 << bitCount);
            int paletteSize = palEntries * 4;
            IntPtr pal = (IntPtr)((long)pDib + biSize);
            int stride = ((w * bitCount + 31) / 32) * 4;
            IntPtr pix = (IntPtr)((long)pDib + biSize + paletteSize);

            Bitmap bmp = new Bitmap(w, h, PixelFormat.Format24bppRgb);
            try
            {
                var rect = new Rectangle(0, 0, w, h);
                var bd = bmp.LockBits(rect, ImageLockMode.WriteOnly, PixelFormat.Format24bppRgb);
                unsafe
                {
                    byte* baseP = (byte*)bd.Scan0;
                    byte* palP = (byte*)pal;
                    for (int y = 0; y < h; y++)
                    {
                        int srcRow = topDown ? y : (h - 1 - y);
                        byte* src = (byte*)pix + (long)srcRow * stride;
                        byte* dst = baseP + (long)y * bd.Stride;
                        if (bitCount == 24)
                        {
                            for (int x = 0; x < w; x++)
                            {
                                dst[x * 3] = src[x * 3];
                                dst[x * 3 + 1] = src[x * 3 + 1];
                                dst[x * 3 + 2] = src[x * 3 + 2];
                            }
                        }
                        else if (bitCount == 8)
                        {
                            for (int x = 0; x < w; x++)
                            {
                                byte* e = palP + src[x] * 4;   // BGRA 4 字节一项
                                dst[x * 3] = e[0];
                                dst[x * 3 + 1] = e[1];
                                dst[x * 3 + 2] = e[2];
                            }
                        }
                        else if (bitCount == 1)
                        {
                            for (int x = 0; x < w; x++)
                            {
                                int bit = (src[x >> 3] >> (7 - (x & 7))) & 1;
                                byte* e = palP + bit * 4;
                                dst[x * 3] = e[0];
                                dst[x * 3 + 1] = e[1];
                                dst[x * 3 + 2] = e[2];
                            }
                        }
                        else throw new BridgedError("位深 " + bitCount + " 不支持", 4);
                    }
                }
                bmp.UnlockBits(bd);

                // 保险（2026-10-16）：驱动忽略分辨率设置时会出横纵 DPI 不一致的
                // 非正方形像素（实测 DR-G2090 忽略乱值后横300/纵200 → 卡高被压扁
                // 1/3）。按 DIB 自带 pels/meter 把稀疏轴重采样到稠密密度
                // （只放大不缩小，不丢细节），使像素恢复正方形。
                double dpiX = xppm > 0 ? xppm * 0.0254 : 0.0;
                double dpiY = yppm > 0 ? yppm * 0.0254 : 0.0;
                bool nonsquare = dpiX > 1.0 && dpiY > 1.0 &&
                    Math.Abs(dpiX - dpiY) / Math.Min(dpiX, dpiY) > 0.03;
                if (nonsquare)
                {
                    int nw = w, nh = h;
                    if (dpiX > dpiY)
                        nh = Math.Max(h + 1, (int)Math.Round(h * dpiX / dpiY));
                    else
                        nw = Math.Max(w + 1, (int)Math.Round(w * dpiY / dpiX));
                    var b2 = new Bitmap(nw, nh, PixelFormat.Format24bppRgb);
                    using (var g = Graphics.FromImage(b2))
                    {
                        g.InterpolationMode =
                            System.Drawing.Drawing2D.InterpolationMode.HighQualityBilinear;
                        g.DrawImage(bmp, 0, 0, nw, nh);
                    }
                    bmp.Dispose();
                    bmp = b2;
                }
                // 把真实 DPI 写进 JPEG 元数据（WPS 等按此计算物理尺寸插入图片）；
                // 归一化后两轴都是稠密轴密度
                if (dpiX > 1.0 && dpiY > 1.0)
                {
                    if (nonsquare)
                    {
                        float d = (float)Math.Max(dpiX, dpiY);
                        bmp.SetResolution(d, d);
                    }
                    else
                    {
                        bmp.SetResolution((float)dpiX, (float)dpiY);
                    }
                }

                ImageCodecInfo jps = null;
                foreach (var ici in ImageCodecInfo.GetImageEncoders())
                    if (ici.FormatID == ImageFormat.Jpeg.Guid) { jps = ici; break; }
                var eps = new EncoderParameters(1);
                eps.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, quality);
                bmp.Save(path, jps, eps);
            }
            finally { bmp.Dispose(); }
        }

        static void SaveDibAsJpeg(IntPtr hDib, string path, long quality)
        {
            IntPtr pDib = GlobalLock(hDib);
            try { ConvertDibToBmp(pDib, path, quality); }
            finally { GlobalUnlock(hDib); }
        }

        // ---------------- 小工具 ----------------
        static IntPtr StructToPtrH(object s)
        {
            IntPtr p = Marshal.AllocHGlobal(Marshal.SizeOf(s));
            Marshal.StructureToPtr(s, p, false);
            return p;
        }
    }
}
