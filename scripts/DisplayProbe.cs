// Probe the same DXGI duplication API used by ddx. Do not acquire a frame.
using System;
using System.Runtime.InteropServices;

namespace HomeStream {
    public static class DisplayProbe {
        [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
        struct Output {
            [MarshalAs(UnmanagedType.ByValTStr,SizeConst=32)] public string name;
            public int l,t,r,b,attached,rotation;
            public IntPtr monitor;
        }
        [DllImport("dxgi.dll")] static extern int CreateDXGIFactory1(ref Guid iid, out IntPtr result);
        [DllImport("d3d11.dll")] static extern int D3D11CreateDevice(IntPtr adapter, int driverType,
            IntPtr software, uint flags, IntPtr levels, uint count, uint sdkVersion, out IntPtr device,
            IntPtr featureLevel, IntPtr immediateContext);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        delegate int Query(IntPtr obj, ref Guid iid, out IntPtr result);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        delegate int Enumerate(IntPtr obj, int index, out IntPtr value);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        delegate int Describe(IntPtr obj, out Output info);
        [UnmanagedFunctionPointer(CallingConvention.StdCall)]
        delegate int Duplicate(IntPtr output, IntPtr device, out IntPtr duplication);

        static T Method<T>(IntPtr obj, int index) where T:class {
            return Marshal.GetDelegateForFunctionPointer(
                Marshal.ReadIntPtr(Marshal.ReadIntPtr(obj),index*IntPtr.Size),typeof(T)) as T;
        }
        static void Release(IntPtr ptr){if(ptr!=IntPtr.Zero)Marshal.Release(ptr);}
        static bool TryOutput(IntPtr adapter, IntPtr output) {
            IntPtr device=IntPtr.Zero, output1=IntPtr.Zero, dup=IntPtr.Zero;
            var iid=new Guid("00cddea8-939b-4b83-a340-a685226666cc");
            try {
                if(Method<Query>(output,0)(output,ref iid,out output1)<0)return false;
                if(D3D11CreateDevice(adapter,0,IntPtr.Zero,0,IntPtr.Zero,0,7,out device,IntPtr.Zero,IntPtr.Zero)<0)return false;
                return Method<Duplicate>(output1,22)(output1,device,out dup)>=0 && dup!=IntPtr.Zero;
            } finally {Release(dup);Release(device);Release(output1);}
        }
        public static bool CanDuplicate(string display) {
            IntPtr factory=IntPtr.Zero;
            var iid=new Guid("770aae78-f26f-4dba-a829-253c83d1b387");
            try {
                if(CreateDXGIFactory1(ref iid,out factory)<0)return false;
                IntPtr adapter,output;
                var next=Method<Enumerate>(factory,12); // IDXGIFactory1::EnumAdapters1
                for(int i=0;next(factory,i,out adapter)>=0;i++) {
                    try {
                        var nextOutput=Method<Enumerate>(adapter,7);
                        for(int j=0;nextOutput(adapter,j,out output)>=0;j++) {
                            try {
                                Output info;
                                if(Method<Describe>(output,7)(output,out info)>=0 && info.attached!=0 &&
                                   String.Equals(info.name,display,StringComparison.OrdinalIgnoreCase))
                                    return TryOutput(adapter,output);
                            } finally {Release(output);}
                        }
                    } finally {Release(adapter);}
                }
                return false;
            } finally {Release(factory);}
        }
    }
}
