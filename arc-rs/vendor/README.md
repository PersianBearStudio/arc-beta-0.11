# Vendored dependencies

- `tinyasr/` — [dkaraush/tinyasr](https://github.com/dkaraush/tinyasr) at commit
  `caecfc07cc1ebc5cc13337642ae7641c56455a6d` (Apache-2.0, see `tinyasr/LICENSE`).
  The upstream repository also carries the quantized model files (~1 GB), so only
  the Rust sources (`src/`, `Cargo.toml`, `LICENSE`) are vendored here; the
  models are downloaded on demand into `data/models/tinyasr/` at first use.

## tiny-ava voice models

The local text-to-speech engine is a Rust port of
[mallahyari/tiny-ava](https://github.com/mallahyari/tiny-ava) v2 (Apache-2.0,
see the upstream `LICENSE` and `NOTICE` files) — an 8.2M-parameter bilingual
Persian + English voice model. The engine itself lives in
`arc-rs/src/tiny_ava.rs`; the four model files (`tiny-ava-v2.onnx` 34.4 MB,
`g2p_encoder.onnx` 3.5 MB, `g2p_decoder.onnx` 5.3 MB, `lexicon_en.tsv`
3.4 MB) are downloaded on demand from the upstream repository into
`data/models/tiny-ava/`. ONNX Runtime is linked statically by `ort` at build
time (no CMake or LLVM needed).
