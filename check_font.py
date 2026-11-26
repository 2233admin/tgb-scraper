import winreg
from pathlib import Path

dst = Path.home() / "AppData/Local/Microsoft/Windows/Fonts"
files = sorted(p.name for p in dst.glob("Maple*"))
print(f"已落盘 {len(files)} 个 Maple 字体")
for f in files[:5]:
    print("  ", f)

with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows NT\CurrentVersion\Fonts") as k:
    n = 0
    i = 0
    while True:
        try:
            name, val, _ = winreg.EnumValue(k, i)
        except OSError:
            break
        i += 1
        if "Maple" in name:
            n += 1
print(f"注册表登记 {n} 个")