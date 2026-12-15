"""Compare distribution members and runtime bytes with the clean source used to build them."""
import argparse
import hashlib
from pathlib import Path, PurePosixPath
import tarfile
import zipfile

from public_boundary import checked_tree, check_member


def verify(source, sdist, wheel):
    tree = dict(checked_tree(source))
    with tarfile.open(sdist) as t:
        members = {}
        for item in t:
            check_member(item.name)
            key = PurePosixPath(item.name)
            if key.is_absolute() or '..' in key.parts or key.parts[0] != sdist.name[:-7]:
                raise ValueError('invalid sdist member path')
            if item.isdir():
                continue
            if not item.isfile():
                raise ValueError('unexpected non-file member')
            name = '/'.join(key.parts[1:])
            if name in members:
                raise ValueError('duplicate sdist member')
            members[name] = t.extractfile(item).read()
            check_member(item.name, members[name])
    extras = members.keys()-tree.keys()
    if not extras <= {'PKG-INFO','pyproject.toml.orig'} or tree.keys()-members.keys():
        raise ValueError(f'sdist differs from export: extra={extras} missing={tree.keys()-members.keys()}')
    for name, data in tree.items():
        member = 'pyproject.toml.orig' if name=='pyproject.toml' and 'pyproject.toml.orig' in members else name
        if members[member] != data:
            raise ValueError(f'different sdist bytes: {name}')
    runtime = {p[4:]: b for p,b in tree.items() if p.startswith('src/')}
    distinfo = wheel.name.split('-')[0]+'-'+wheel.name.split('-')[1]+'.dist-info/'
    metadata = {'METADATA','WHEEL','RECORD','entry_points.txt','licenses/LICENSE','licenses/NOTICE'}
    with zipfile.ZipFile(wheel) as z:
        for item in z.infolist():
            check_member(item.filename, z.read(item))
        names = [k for k in z.namelist() if not k.endswith('/')]
        if len(set(names)) != len(names) or set(names) != set(runtime)|{distinfo+k for k in metadata}:
            raise ValueError(f'unexpected wheel file set: {set(names) ^ (set(runtime)|{distinfo+k for k in metadata})}')
        for name, data in runtime.items():
            if z.read(name) != data:
                raise ValueError(f'wheel runtime mismatch: {name}')
        for name in ('LICENSE','NOTICE'):
            if z.read(distinfo+'licenses/'+name) != tree[name]:
                raise ValueError(f'wheel license mismatch: {name}')
    print(f'verified: source {len(tree)} files, sdist {len(members)} files, wheel {len(names)} files')
    for p in (sdist, wheel):
        print(hashlib.sha256(p.read_bytes()).hexdigest(), p.name)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('source','sdist','wheel'):
        parser.add_argument(key, type=Path)
    a = parser.parse_args()
    verify(a.source, a.sdist, a.wheel)
