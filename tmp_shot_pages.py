"""只读截图脚本：遍历所有页面截图，不触发任何业务操作"""
import os
import time
import ctypes

from src.url.gui_app import SyaApp, _PAGE_META
from PIL import ImageGrab

OUT = os.path.join("output", "ui_shots_20261213")
os.makedirs(OUT, exist_ok=True)

app = SyaApp()

user32 = ctypes.windll.user32
SCALE = ImageGrab.grab().width / max(1, user32.GetSystemMetrics(0))

PAGES = list(_PAGE_META.keys())


def grab(name):
    app.root.attributes("-topmost", True)
    app.root.lift()
    app.root.focus_force()
    app.root.update_idletasks()
    app.root.update()
    time.sleep(0.4)
    x = app.root.winfo_rootx()
    y = app.root.winfo_rooty()
    w = app.root.winfo_width()
    h = app.root.winfo_height()
    img = ImageGrab.grab(bbox=(int(x * SCALE), int(y * SCALE),
                               int((x + w) * SCALE), int((y + h) * SCALE)))
    img.save(os.path.join(OUT, name))
    print("saved", name, img.size)


def shoot():
    print("geometry:", app.root.winfo_width(), app.root.winfo_height(),
          "theme:", app.current_theme, "scale:", __import__("src.url.gui_app", fromlist=["UI_SCALE"]).UI_SCALE)
    for i, page in enumerate(PAGES, 1):
        app.nav.select(page)
        time.sleep(0.35)
        grab("{:02d}_{}.png".format(i, page))
    # 不调用 _toggle_theme()：它会触发自动保存，把用户原本的 theme 配置改掉
    app.root.destroy()


app.root.after(800, shoot)
app.root.mainloop()
print("done ->", os.path.abspath(OUT))
