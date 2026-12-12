"""仅在需要扫码时加载 Tk。窗口只接收图片和展示状态，不接触认证凭据。"""

import math
import sys


def open_window():
    try:
        import tkinter as tk
    except (ImportError, OSError):
        return None
    try:
        root = tk.Tk(className="XJTUAgent")
    except (tk.TclError, RuntimeError):
        return None
    return QRWindow(root, tk)


def choose_font(root):
    if sys.platform == "win32":
        family = "Microsoft YaHei UI"
    else:
        from tkinter.font import nametofont

        family = nametofont("TkDefaultFont", root=root).actual("family")
    from tkinter.font import Font, families

    installed = set(families(root))
    for preferred in ("Microsoft YaHei UI", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "PingFang SC"):
        if preferred in installed:
            family = preferred
            break
    font = Font(root=root, family=family, size=12)
    return family, font.measure("请") >= font.measure(r"\u8bf7") or family.lower() == "fixed"


def diagnose():
    window = open_window()
    if not window:
        return "terminal"
    try:
        _, english = choose_font(window.root)
        return "english" if english else "chinese"
    except window.tk.TclError:
        return "terminal"
    finally:
        window.close()


class QRWindow:
    def __init__(self, root, tk):
        self.root = root
        self.tk = tk
        self.cancelled = False
        self.last_status = None
        root.withdraw()
        root.title("西安交通大学 · 扫码登录")
        root.resizable(False, False)
        root.configure(bg="white")
        root.protocol("WM_DELETE_WINDOW", self.cancel)
        root.bind("<Escape>", self.cancel)

    def cancel(self, event=None):
        self.cancelled = True

    def show(self, data):
        tk, root = self.tk, self.root
        try:
            family, self.english = choose_font(root)
            if self.english:
                root.title("XJTU - QR login")
            image = tk.PhotoImage(master=root, data=data)
            # 只做整数倍放大，避免二维码边缘变模糊。
            scale = max(1, math.ceil(200 / max(1, image.width())))
            self.image = image.zoom(scale) if scale > 1 else image
            content = tk.Frame(root, bg="white", padx=32, pady=22)
            content.pack()
            tk.Label(content, text="XJTU Agent CLI", bg="white", fg="#245392", font=(family, 10, "bold")).pack()
            self.heading = tk.Label(
                content,
                text="Scan with Mobile XJTU" if self.english else "请用移动交通大学扫码",
                bg="white",
                fg="#152e50",
                font=(family, 14, "bold"),
            )
            self.heading.pack(pady=(6, 16))
            frame = tk.Frame(content, bg="white", highlightthickness=1, highlightbackground="#dce4ed")
            frame.pack()
            tk.Label(frame, image=self.image, bg="white", borderwidth=0).pack(padx=16, pady=16)
            self.status = tk.Label(content, bg="white", fg="#50647b", font=(family, 10))
            self.status.pack(pady=(14, 10))
            tk.Button(
                content,
                text="Cancel" if self.english else "取消登录",
                command=self.cancel,
                padx=16,
                pady=4,
                bg="#edf3fa",
                fg="#17385f",
                font=(family, 10),
                relief="flat",
                cursor="hand2",
            ).pack()
            root.update_idletasks()
            x = max(0, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)
            y = max(0, (root.winfo_screenheight() - root.winfo_reqheight()) // 2)
            root.geometry(f"+{x}+{y}")
            root.deiconify()
            root.lift()
            return True
        except tk.TclError:
            return False

    def refresh(self, scanned, seconds):
        """由主线程处理窗口事件，返回 False 表示用户已关闭窗口。"""
        try:
            if self.last_status != (scanned, seconds):
                self.last_status = scanned, seconds
                if scanned:
                    self.heading.configure(
                        text="Confirm on your phone" if self.english else "请在手机上确认登录"
                    )
                hint = "已扫码" if scanned else "等待扫码"
                if self.english:
                    hint = "Scanned" if scanned else "Waiting"
                    self.status.configure(text=f"{hint} - {seconds}s left")
                else:
                    self.status.configure(text=f"{hint}   ·   剩余 {seconds} 秒")
            self.root.update()
        except self.tk.TclError:
            return False
        return not self.cancelled

    def close(self):
        try:
            self.root.destroy()
        except self.tk.TclError:
            pass
