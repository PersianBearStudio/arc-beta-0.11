# Vendored dependencies

- `tinyasr/` — [dkaraush/tinyasr](https://github.com/dkaraush/tinyasr) at commit
  `caecfc07cc1ebc5cc13337642ae7641c56455a6d` (Apache-2.0, see `tinyasr/LICENSE`).
  The upstream repository also carries the quantized model files (~1 GB), so only
  the Rust sources (`src/`, `Cargo.toml`, `LICENSE`) are vendored here; the
  models are downloaded on demand into `data/models/tinyasr/` at first use.
