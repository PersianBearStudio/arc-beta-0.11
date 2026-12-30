//! Built-in NVIDIA NIM credential for official release builds.
//!
//! `build.rs` encrypts the key from `ARC_BUILD_NVIDIA_KEY` into an OUT_DIR blob;
//! nothing in the source tree holds it. Public source builds embed an empty blob
//! and keep the normal resolution order (config literal, env, secret store).
//!
//! The built-in key is only ever applied to NVIDIA's own endpoint, so editing a
//! provider's `base_url` in the config cannot redirect it to another host.

const NVIDIA_HOST: &str = "https://integrate.api.nvidia.com";

mod embedded {
    include!(concat!(env!("OUT_DIR"), "/embedded_key.rs"));
}

fn mix(seed: &[u8; 32]) -> [u8; 32] {
    let mut out = [0u8; 32];
    for i in 0..32 {
        let a = seed[i];
        let b = seed[(i * 7 + 3) % 32];
        let c = seed[(i * 13 + 11) % 32];
        out[i] = a.rotate_left(((i % 7) + 1) as u32) ^ b.wrapping_mul(0x9d).rotate_right(3) ^ c;
    }
    out
}

fn chacha20_block(key: &[u8; 32], counter: u32, nonce: &[u8; 12]) -> [u8; 64] {
    let mut state = [0u32; 16];
    state[0] = 0x6170_7865;
    state[1] = 0x3320_646e;
    state[2] = 0x7962_2d32;
    state[3] = 0x6b20_6574;
    for i in 0..8 {
        let mut word = [0u8; 4];
        word.copy_from_slice(&key[i * 4..i * 4 + 4]);
        state[4 + i] = u32::from_le_bytes(word);
    }
    state[12] = counter;
    for i in 0..3 {
        let mut word = [0u8; 4];
        word.copy_from_slice(&nonce[i * 4..i * 4 + 4]);
        state[13 + i] = u32::from_le_bytes(word);
    }
    let mut working = state;
    fn quarter(x: &mut [u32; 16], a: usize, b: usize, c: usize, d: usize) {
        x[a] = x[a].wrapping_add(x[b]);
        x[d] ^= x[a];
        x[d] = x[d].rotate_left(16);
        x[c] = x[c].wrapping_add(x[d]);
        x[b] ^= x[c];
        x[b] = x[b].rotate_left(12);
        x[a] = x[a].wrapping_add(x[b]);
        x[d] ^= x[a];
        x[d] = x[d].rotate_left(8);
        x[c] = x[c].wrapping_add(x[d]);
        x[b] ^= x[c];
        x[b] = x[b].rotate_left(7);
    }
    for _ in 0..10 {
        quarter(&mut working, 0, 4, 8, 12);
        quarter(&mut working, 1, 5, 9, 13);
        quarter(&mut working, 2, 6, 10, 14);
        quarter(&mut working, 3, 7, 11, 15);
        quarter(&mut working, 0, 5, 10, 15);
        quarter(&mut working, 1, 6, 11, 12);
        quarter(&mut working, 2, 7, 8, 13);
        quarter(&mut working, 3, 4, 9, 14);
    }
    let mut out = [0u8; 64];
    for i in 0..16 {
        let value = working[i].wrapping_add(state[i]);
        out[i * 4..i * 4 + 4].copy_from_slice(&value.to_le_bytes());
    }
    out
}

fn chacha20_xor(data: &mut [u8], key: &[u8; 32], nonce: &[u8; 12]) {
    let mut counter = 1u32;
    for chunk in data.chunks_mut(64) {
        let block = chacha20_block(key, counter, nonce);
        for (byte, mask) in chunk.iter_mut().zip(block.iter()) {
            *byte ^= *mask;
        }
        counter = counter.wrapping_add(1);
    }
}

/// True only for NVIDIA's hosted NIM endpoint.
pub fn is_nvidia_host(base_url: &str) -> bool {
    let url = base_url.trim().trim_end_matches('/').to_ascii_lowercase();
    url == NVIDIA_HOST || url.starts_with(&format!("{NVIDIA_HOST}/"))
}

fn decrypt(blob: &[u8], seed: &[u8; 32], nonce: &[u8; 12]) -> Option<String> {
    if blob.len() < 16 {
        return None;
    }
    let mut data = blob.to_vec();
    chacha20_xor(&mut data, &mix(seed), nonce);
    if !data.starts_with(b"nvapi-") {
        return None;
    }
    String::from_utf8(data).ok()
}

/// Decrypted built-in key, if this binary was built with one.
pub fn nvidia_key() -> Option<String> {
    if embedded::BLOB.is_empty() {
        return None;
    }
    let mut seed = [0u8; 32];
    for (i, part) in embedded::P.iter().enumerate() {
        seed[i * 8..i * 8 + 8].copy_from_slice(part);
    }
    let mut nonce = [0u8; 12];
    for (i, part) in embedded::N.iter().enumerate() {
        nonce[i * 4..i * 4 + 4].copy_from_slice(part);
    }
    decrypt(embedded::BLOB, &seed, &nonce)
}

fn parse_python_bytes(literal: &str) -> Option<Vec<u8>> {
    let text = literal.trim();
    let inner = if let Some(rest) = text.strip_prefix("b'") {
        rest.strip_suffix('\'')?
    } else if let Some(rest) = text.strip_prefix("b\"") {
        rest.strip_suffix('"')?
    } else {
        return None;
    };
    let bytes = inner.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'\\' && i + 1 < bytes.len() {
            match bytes[i + 1] {
                b'x' if i + 3 < bytes.len() => {
                    let hex = inner.get(i + 2..i + 4)?;
                    out.push(u8::from_str_radix(hex, 16).ok()?);
                    i += 4;
                }
                b'n' => {
                    out.push(b'\n');
                    i += 2;
                }
                b'r' => {
                    out.push(b'\r');
                    i += 2;
                }
                b't' => {
                    out.push(b'\t');
                    i += 2;
                }
                other => {
                    out.push(other);
                    i += 2;
                }
            }
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    Some(out)
}

fn parse_python_tuple(line: &str) -> Option<Vec<Vec<u8>>> {
    let (_, rhs) = line.split_once('=')?;
    let inner = rhs.trim().strip_prefix('(')?.strip_suffix(')')?;
    let mut parts: Vec<String> = Vec::new();
    let mut current = String::new();
    let mut in_quote: Option<char> = None;
    let mut escaped = false;
    for ch in inner.chars() {
        if let Some(quote) = in_quote {
            current.push(ch);
            if escaped {
                escaped = false;
            } else if ch == '\\' {
                escaped = true;
            } else if ch == quote {
                in_quote = None;
                parts.push(std::mem::take(&mut current));
            }
        } else if ch == '\'' || ch == '"' {
            in_quote = Some(ch);
            current.push(ch);
        } else if !ch.is_whitespace() && ch != ',' {
            current.push(ch);
        }
    }
    if in_quote.is_some() || parts.is_empty() {
        return None;
    }
    parts.iter().map(|part| parse_python_bytes(part)).collect()
}

/// Load the release-generated key module (`arc/_builtin_key.py`) from the project
/// root. Source builds (for example macOS, where no prebuilt core is published
/// yet) use the same encrypted endpoint that the installer downloads.
pub fn nvidia_key_from_root(root: &std::path::Path) -> Option<String> {
    let text = std::fs::read_to_string(root.join("arc").join("_builtin_key.py")).ok()?;
    let mut blob: Option<Vec<u8>> = None;
    let mut parts: Option<Vec<Vec<u8>>> = None;
    let mut nonce_parts: Option<Vec<Vec<u8>>> = None;
    for line in text.lines() {
        let line = line.trim();
        if let Some(rest) = line.strip_prefix("BLOB") {
            if let Some((_, value)) = rest.split_once('=') {
                blob = parse_python_bytes(value.trim());
            }
        } else if line.starts_with('P') && parts.is_none() {
            parts = parse_python_tuple(line);
        } else if line.starts_with('N') && nonce_parts.is_none() {
            nonce_parts = parse_python_tuple(line);
        }
    }
    let blob = blob?;
    let parts = parts?;
    let nonce_parts = nonce_parts?;
    if parts.len() != 4 || nonce_parts.len() != 3 {
        return None;
    }
    let mut seed = [0u8; 32];
    for (i, part) in parts.iter().enumerate() {
        if part.len() != 8 {
            return None;
        }
        seed[i * 8..i * 8 + 8].copy_from_slice(part);
    }
    let mut nonce = [0u8; 12];
    for (i, part) in nonce_parts.iter().enumerate() {
        if part.len() != 4 {
            return None;
        }
        nonce[i * 4..i * 4 + 4].copy_from_slice(part);
    }
    decrypt(&blob, &seed, &nonce)
}
