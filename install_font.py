"""按用户安装 F:/fonts/maple 下的字体，不需要管理员权限。"""
import ctypes
import shutil
from pathlib import Path

import winreg

SRC = Path("F:/fonts/maple")
DST = Path.home() / "AppData/Local/Microsoft/Windows/Fonts"
DST.mkdir(parents=True, exist_ok=True)
KEY = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"

gdi32 = ctypes.windll.gdi32
HWND_BROADCAST = 0xFFFF
WM_FONTCHANGE = 0x001D

n = 0
with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as k:
    for f in sorted(SRC.glob("*.ttf")):
        target = DST / f.name
        if target.exists():
            continue
        target.write_bytes(f.read_bytes())
        winreg.SetValueEx(k, f.stem, 0, winreg.REG_SZ, str(target))
        gdi32.AddFontResourceW(str(target))
        n += 1
ctypes.windll.user32.SendMessageTimeoutW(HWND_BROADCAST, WM_FONTCHANGE, 0, 0, 0, 1000, None)
print(f"已安装 {n} 个字体到 {DST}")