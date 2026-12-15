"""Rebuild the runtime list; export checks it against the current release inventory."""
from export_product import ROOT, registered_bytes, release_inventory

if __name__ == '__main__':
    (ROOT/'nmd_runtime/registered.json').write_bytes(registered_bytes(release_inventory()))
