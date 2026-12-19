[package]
name = "tgb_scraper"
edition = "v0.13.3"
version = "0.1.0"

[dependencies]
ael = { path = ".gen/ael" }
packs = { path = ".gen/packs" }

[ael]
# Repository-relative globs excluded from source indexing.
ignore = ["fixtures/**", ".scratch/**", "lease-check-184ac/**", "lease-temp-evidence/**", "_tmp_*.py"]
