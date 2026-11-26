import zipfile
from pathlib import Path

src = Path("F:/fonts/maple.zip")
dst = Path("F:/fonts/maple")
dst.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(src) as z:
    names = z.namelist()
    z.extractall(dst)
ttf = [n for n in names if n.lower().endswith((".ttf", ".otf"))]
print(f"{len(names)} 个文件，{len(ttf)} 个字体")
for n in ttf[:8]:
    print("  ", n)