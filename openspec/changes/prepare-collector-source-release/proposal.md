## Why
The checkout combines software, operational credentials and non-redistributable observations. A user cannot install that checkout as a clean Python 3.15 product.

## What Changes
Prepare all collector families for release review, not only the CLI. Export reviewed software by positive file list into a new directory. Supply a standard Python wheel/source distribution, collector sources with explicit prerequisites, and an offline invented fixture. Apply Apache-2.0 only to authorized original software and examples. Do not publish or run collection.

## Capabilities
### New Capabilities
- `collector-distribution`: independent source and binary installation, with explicit collector disposition.

## Impact
Collector registry inventory, package build metadata, local CLI input paths, optional upstream installation and archived evidence readers.
