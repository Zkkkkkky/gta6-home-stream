// Windows PowerShell 5.1. Resolve the actual monitor on every use. Never select
// a display by its transient DISPLAY number or by its position in the list.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;

namespace HomeStream {
    public sealed class GameDisplay {
        [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
        struct Device {
            public int size;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=32)] public string name;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] public string label;
            public uint flags;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] public string id;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=128)] public string key;
        }
        [StructLayout(LayoutKind.Sequential)] struct Rect { public int l,t,r,b; }
        [StructLayout(LayoutKind.Sequential)] struct Point { public int x,y; }
        [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
        struct MonitorInfo {
            public int size;
            public Rect bounds, work;
            public int flags;
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=32)] public string name;
        }
        delegate bool EnumProc(IntPtr h, IntPtr dc, IntPtr r, IntPtr state);
        [DllImport("user32.dll", CharSet=CharSet.Unicode)]
        static extern bool EnumDisplayDevicesW(string name, int index, ref Device device, uint flags);
        [DllImport("user32.dll", CharSet=CharSet.Unicode)]
        static extern bool GetMonitorInfoW(IntPtr h, ref MonitorInfo info);
        [DllImport("user32.dll")] static extern bool EnumDisplayMonitors(IntPtr dc, IntPtr clip, EnumProc callback, IntPtr data);
        [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
        [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
        [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr h, out Rect r);
        [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr h,ref Point point);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
        [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h,IntPtr after,int x,int y,int w,int height,uint flags);
        [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h,out Rect rect);
        [DllImport("user32.dll")] static extern bool ShowWindowAsync(IntPtr h, int command);
        public string Name, Path, Adapter, Hardware;
        public int X,Y,Width,Height;
        public bool Primary;
        static bool Same(string a,string b){return string.Equals(a,b,StringComparison.OrdinalIgnoreCase);}
        public static GameDisplay[] Active() {
            var results = new List<GameDisplay>();
            var old=SetThreadDpiAwarenessContext(new IntPtr(-4));
            try {
                var bounds=new Dictionary<string,MonitorInfo>(StringComparer.OrdinalIgnoreCase);
                if(!EnumDisplayMonitors(IntPtr.Zero,IntPtr.Zero,delegate(IntPtr handle,IntPtr dc,IntPtr r,IntPtr p){
                    var info=new MonitorInfo{size=Marshal.SizeOf(typeof(MonitorInfo))};
                    if(GetMonitorInfoW(handle, ref info)) bounds[info.name]=info;
                    return true;
                },IntPtr.Zero)) throw new InvalidOperationException("Display enumeration failed");
                var a=new Device{size=Marshal.SizeOf(typeof(Device))};
                for(int i=0;EnumDisplayDevicesW(null,i,ref a,0);i++){
                    MonitorInfo info;
                    if((a.flags & 1)==0 || !bounds.TryGetValue(a.name,out info)) continue;
                    var b=info.bounds;
                    var m=new Device{size=Marshal.SizeOf(typeof(Device))};
                    for(int j=0;EnumDisplayDevicesW(a.name,j,ref m,1);j++){
                        if((m.flags & 1)==0) continue;
                        results.Add(new GameDisplay{Name=a.name,Path=m.id,Adapter=a.label,Hardware=a.id,
                            Primary=(info.flags & 1)!=0,X=b.l,Y=b.t,Width=b.r-b.l,Height=b.b-b.t});
                    }
                }
            } finally {SetThreadDpiAwarenessContext(old);}
            return results.ToArray();
        }
        public static GameDisplay Select(GameDisplay[] all,string path) {
            GameDisplay found=null;
            if(String.IsNullOrEmpty(path)) return null;
            foreach(var d in all){
                if(!Same(d.Path,path))continue;
                if(found!=null || d.Primary || d.Width<640 || d.Height<360 ||
                    !Same(d.Adapter,"Virtual Display Driver") || !Same(d.Hardware,@"Root\MttVDD")) return null;
                found=d;
            }
            if(found==null)return null;
            bool primary=false;
            foreach(var d in all){
                if(d==found)continue;
                primary |= d.Primary;
                if(Same(d.Name,found.Name) || (d.X<found.X+found.Width && found.X<d.X+d.Width &&
                    d.Y<found.Y+found.Height && found.Y<d.Y+d.Height))return null;
            }
            return primary ? found : null;
        }
        public static GameDisplay Resolve(string path) {
            var result=Select(Active(),path);
            if(result==null)throw new InvalidOperationException("Dedicated display missing, cloned, primary or not the configured virtual monitor");
            return result;
        }
        static bool Owned(IntPtr h,int pid){
            uint owner;
            return h!=IntPtr.Zero && GetWindowThreadProcessId(h,out owner)!=0 && owner==pid;
        }
        public bool Covers(IntPtr h){
            var old=SetThreadDpiAwarenessContext(new IntPtr(-4));
            try {
                Rect rect; var p=new Point();
                return IsWindowVisible(h) && !IsIconic(h) && GetClientRect(h,out rect) && ClientToScreen(h,ref p)
                    && Math.Abs(p.x-X)<=2 && Math.Abs(p.y-Y)<=2 &&
                    Math.Abs(p.x+rect.r-X-Width)<=2 && Math.Abs(p.y+rect.b-Y-Height)<=2;
            } finally {SetThreadDpiAwarenessContext(old);}
        }
        public Func<IntPtr,bool> ExitCheck(){
            return delegate(IntPtr h){return Resolve(Path).Covers(h);};
        }
        public Func<bool> PresentCheck(){
            return PresentCheck(Resolve);
        }
        internal Func<bool> PresentCheck(Func<string,GameDisplay> resolve){
            // One delegate per stream. Reconnection requires a new preflight,
            // even if the same output reappears before the next watcher poll.
            bool present=true;
            return delegate(){
                if(!present)return false;
                try {present=Same(resolve(Path).Name,Name);}
                catch (Exception) {present=false;}
                return present;
            };
        }
        public bool Place(IntPtr h,int pid,bool game){
            if(!Owned(h,pid))return false;
            if(IsIconic(h)){ShowWindowAsync(h,4);return false;}
            if(!IsWindowVisible(h))return false;
            var current=Resolve(Path);
            var old=SetThreadDpiAwarenessContext(new IntPtr(-4));
            try {
                Rect r;
                if(!GetWindowRect(h,out r))return false;
                int w=game?current.Width:Math.Min(current.Width,r.r-r.l);
                int height=game?current.Height:Math.Min(current.Height,r.b-r.t);
                if(w<=0||height<=0||!Owned(h,pid))return false;
                // On the dedicated output only. Do not activate, steal keyboard
                // focus, or turn the game into a system-wide topmost window.
                return SetWindowPos(h,IntPtr.Zero,current.X+(current.Width-w)/2,current.Y+(current.Height-height)/2,
                    w,height,0x0010|0x0200|0x4000);
            } finally {SetThreadDpiAwarenessContext(old);}
        }
    }
}
