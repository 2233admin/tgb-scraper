"""Gate regressions use synthetic members, not operational archives or secrets."""

import io
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
import zipfile

from verify_dist import verify


class PublicBoundaryTest(unittest.TestCase):
    def test_checked_surfaces(self):
        clean = b"Jin10 and coinglass_replay offline data"
        marker = b"\xffTiiNgo_ReLaY_Key"
        for surface in (
            "clean",
            "source",
            "source path",
            "sdist",
            "sdist path",
            "wheel",
            "wheel path",
        ):
            with self.subTest(surface=surface), TemporaryDirectory() as tmp:
                base = Path(tmp)
                src = base / "source"
                src.mkdir()
                files = {"LICENSE": clean, "NOTICE": clean}
                for name, data in files.items():
                    (src / name).write_bytes(data)
                if surface == "source":
                    (src / "NOTICE").write_bytes(marker)
                if surface == "source path":
                    (src / "relay_news").mkdir()
                sdist = base / "demo-1.tar.gz"
                with tarfile.open(sdist, "w:gz") as tar:
                    for name, data in (
                        files | {"PKG-INFO": marker if surface == "sdist" else clean}
                    ).items():
                        info = tarfile.TarInfo("demo-1/" + name)
                        info.size = len(data)
                        tar.addfile(info, io.BytesIO(data))
                    if surface == "sdist path":
                        tar.addfile(tarfile.TarInfo("demo-1/relay_news"))
                wheel = base / "demo-1-py3-none-any.whl"
                with zipfile.ZipFile(wheel, "w", zipfile.ZIP_DEFLATED) as z:
                    for name in (
                        "METADATA",
                        "WHEEL",
                        "RECORD",
                        "entry_points.txt",
                        "licenses/LICENSE",
                        "licenses/NOTICE",
                    ):
                        z.writestr(
                            "demo-1.dist-info/" + name,
                            marker
                            if surface == "wheel" and name == "METADATA"
                            else clean,
                        )
                    if surface == "wheel path":
                        z.writestr("relay_news/", b"")
                if surface == "clean":
                    verify(src, sdist, wheel)
                else:
                    with self.assertRaisesRegex(
                        ValueError, "private identifier in public member"
                    ):
                        verify(src, sdist, wheel)
