"""Bundle the reviewed a19 wheel with its project-scoped agent skill (no host installation)."""

import argparse
import hashlib
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from public_boundary import check_member

WHEEL = "news_and_market_data-0.1.0a19-py3-none-any.whl"
DIGEST = "131d214e9596e02eb76f2432b2d9747e5d159f94caa627987e5422757f963743"


def bundle(wheel, output):
    raw = wheel.read_bytes()
    if wheel.name != WHEEL or hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError("expected the verified a19 release wheel")
    templates = Path(__file__).with_name("agent_bundle")
    files = {
        "README.md": (templates / "README.md").read_bytes(),
        ".agents/skills/news-and-market-data/SKILL.md": (
            templates / "news-and-market-data/SKILL.md"
        ).read_bytes(),
    }
    from io import BytesIO

    with ZipFile(BytesIO(raw)) as z:
        for name in ("LICENSE", "NOTICE"):
            files[name] = z.read(
                f"news_and_market_data-0.1.0a19.dist-info/licenses/{name}"
            )
    for path, content in files.items():
        check_member(path, content)
    files[f"wheels/{WHEEL}"] = raw
    with ZipFile(output, "x", ZIP_DEFLATED) as z:
        for path, content in files.items():
            z.writestr(path, content)
    with ZipFile(output) as z:
        assert set(z.namelist()) == files.keys() and all(
            z.read(k) == v for k, v in files.items()
        )
    print(
        hashlib.sha256(output.read_bytes()).hexdigest(), output, f"({len(files)} files)"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("wheel", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    bundle(args.wheel, args.output)
