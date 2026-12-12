"""本机交互式密码登录。仅在请求交互时加载 Tk，窗口不持有会话。"""

from .core import CampusError
from .qr_popup import choose_font


def _captcha(root, data):
    from io import BytesIO
    try:
        from PIL import Image, ImageTk
    except ImportError:
        raise CampusError("DEPENDENCY_MISSING", '图形验证码需要 Pillow，请安装 ".[live,gui]" 或在终端去掉 --gui。', 6) from None
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "GIF"]) as image:
            if image.width > 1024 or image.height > 512:
                raise ValueError
            return ImageTk.PhotoImage(image, master=root)
    except (OSError, ValueError, Image.DecompressionBombError):
        raise CampusError("UPSTREAM_FORMAT", "无法显示校方图形验证码，请重新登录。", 4) from None


def ask(step, site, network, *, image=None, remember=False):
    unavailable = CampusError("INTERACTION_REQUIRED", "无法打开密码窗口。请检查桌面环境和 Tkinter，或在个人交互终端去掉 --gui。", 3)
    try:
        import tkinter as tk
    except (ImportError, OSError):
        raise unavailable from None
    root = None
    try:
        root = tk.Tk(className="XJTUAgent")
        root.withdraw()
        family, english = choose_font(root)

        def tr(zh, en):
            return en if english else zh

        title, fields, submit = {
            "password": (tr("统一身份认证", "Campus sign-in"),
                         [(tr("校园账号", "Account"), False), (tr("密码", "Password"), True)],
                         tr("登录", "Sign in")),
            "captcha": (tr("输入图形验证码", "Enter the image code"),
                        [(tr("验证码", "Code"), False)], tr("继续", "Continue")),
            "confirm": (tr("向绑定手机发送验证码？", "Send a code to your phone?"),
                        [], tr("发送短信", "Send SMS")),
            "sms": (tr("短信验证", "SMS verification"),
                    [(tr("短信验证码", "SMS code"), True)], tr("验证", "Verify")),
        }[step]
        root.title(tr("西安交通大学 · 密码登录", "XJTU - Password login"))
        root.resizable(False, False)
        box = tk.Frame(root, bg="white", padx=28, pady=22)
        box.pack()

        def label(text, size=11, color="#50647b", weight="normal"):
            tk.Label(box, text=text, bg="white", fg=color, font=(family, size, weight)).pack(anchor="w")

        label(f"XJTU Agent CLI   /   {site}   /   {network}", 10, "#245392")
        label(title, 16, "#152e50", "bold")
        if remember:
            label(tr("核验成功后保存到系统钥匙串", "Save in system keyring after verification"), 10)
        if image is not None:
            photo = _captcha(root, image)
            tk.Label(box, image=photo, bg="white").pack(pady=(12, 0))
        entries = []
        for name, secret in fields:
            tk.Label(box, text=name, bg="white", fg="#374d6a", font=(family, 11)).pack(anchor="w", pady=(12, 3))
            entry = tk.Entry(box, show="*" if secret else "", font=(family, 13), width=28,
                             exportselection=False, relief="solid", bd=1)
            entry.pack(fill="x", ipady=5)
            entries.append(entry)
        result = None

        def accept(event=None):
            nonlocal result
            values = [e.get() if e.cget("show") else e.get().strip() for e in entries]
            for entry, value in zip(entries, values):
                if not value:
                    entry.focus_set()
                    return
            result = tuple(values)
            root.quit()

        actions = tk.Frame(box, bg="white")
        actions.pack(fill="x", pady=(20, 0))
        button = tk.Button(actions, text=submit, command=accept, fg="white", bg="#245392",
                           font=(family, 11, "bold"), relief="flat", padx=20, pady=6)
        button.pack(side="right")
        cancel = tk.Button(actions, text=tr("取消", "Cancel"), command=root.quit, fg="#245392",
                           bg="#edf3fa", font=(family, 11), relief="flat", padx=16, pady=6)
        cancel.pack(side="left")
        root.protocol("WM_DELETE_WINDOW", root.quit)
        root.bind("<Escape>", lambda event: root.quit())
        if entries:
            for entry in entries:
                entry.bind("<Return>", accept)
        root.update_idletasks()
        x = max(0, (root.winfo_screenwidth() - root.winfo_reqwidth()) // 2)
        y = max(0, (root.winfo_screenheight() - root.winfo_reqheight()) // 2)
        root.geometry(f"+{x}+{y}")
        root.deiconify()
        root.lift()
        (entries[0] if entries else cancel).focus_set()
        root.mainloop()
        if result is None:
            raise CampusError("CANCELLED", "已取消密码登录。", 130)
        return result
    except (tk.TclError, RuntimeError):
        raise unavailable from None
    finally:
        if root is not None:
            root.destroy()
