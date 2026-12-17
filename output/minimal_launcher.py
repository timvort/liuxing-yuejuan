import os, sys, tkinter as tk, ctypes
def main():
    try:
        sh=ctypes.windll.shell32
        sh.SetCurrentProcessExplicitAppUserModelID.argtypes=[ctypes.c_wchar_p]
        sh.SetCurrentProcessExplicitAppUserModelID("Tim.LiuXingYuejuanMin")
    except Exception:
        pass
    root=tk.Tk(); root.title('minimal build test')
    ico=os.path.join(getattr(sys,'_MEIPASS',os.path.dirname(os.path.abspath(__file__))),'assets','meteor_melon.ico')
    if os.path.exists(ico):
        root.iconbitmap(ico); root.iconbitmap(default=ico)
        user32=ctypes.windll.user32
        hwnd=user32.GetParent(root.winfo_id())
        hb=user32.LoadImageW(None,ico,1,user32.GetSystemMetrics(11),user32.GetSystemMetrics(12),0x10)
        hs=user32.LoadImageW(None,ico,1,user32.GetSystemMetrics(49),user32.GetSystemMetrics(50),0x10)
        user32.SendMessageW.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_void_p,ctypes.c_void_p]
        user32.SendMessageW(hwnd,0x80,ctypes.c_void_p(1),ctypes.c_void_p(hb))
        user32.SendMessageW(hwnd,0x80,ctypes.c_void_p(0),ctypes.c_void_p(hs))
        s=getattr(user32,'SetClassLongPtrW')
        s.argtypes=[ctypes.c_void_p,ctypes.c_int,ctypes.c_void_p]
        s(hwnd,-14,hb); s(hwnd,-34,hs)
    root.geometry('300x120')
    tk.Label(root,text='minimal spec build').pack()
    root.mainloop()
if __name__=='__main__':
    main()
