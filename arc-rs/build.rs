//! Build script: embeds the built-in NVIDIA NIM endpoint into official builds.
//!
//! Set `ARC_BUILD_NVIDIA_KEY` (or `ARC_BUILD_NVIDIA_KEY_FILE`, a path to a file
//! holding the key) when building an official release binary. The value is
//! encrypted with ChaCha20 and written to `$OUT_DIR/embedded_key.rs`; it never
//! appears in the source tree. Public source builds leave the variable unset and
//! embed an empty blob, keeping the normal env / secret-store behaviour.

use std::env;
use std::fs;
use std::path::PathBuf;
use std::time::{SystemTime, UNIX_EPOCH};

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

fn bytes_literal(data: &[u8]) -> String {
    let mut out = String::from("&[");
    for (i, byte) in data.iter().enumerate() {
        if i % 24 == 0 {
            out.push_str("\n    ");
        }
        out.push_str(&format!("0x{byte:02x}, "));
    }
    out.push_str("\n]");
    out
}

fn array_literal(parts: &[&[u8]]) -> String {
    let mut out = String::from("[");
    for part in parts {
        out.push('[');
        for byte in *part {
            out.push_str(&format!("0x{byte:02x}, "));
        }
        out.push_str("], ");
    }
    out.push(']');
    out
}

fn main() {
    println!("cargo:rerun-if-env-changed=ARC_BUILD_NVIDIA_KEY");
    println!("cargo:rerun-if-env-changed=ARC_BUILD_NVIDIA_KEY_FILE");
    println!("cargo:rerun-if-changed=build.rs");

    let mut key = env::var("ARC_BUILD_NVIDIA_KEY").unwrap_or_default();
    if key.trim().is_empty() {
        if let Ok(path) = env::var("ARC_BUILD_NVIDIA_KEY_FILE") {
            key = fs::read_to_string(path).unwrap_or_default();
        }
    }
    let key = key.trim().to_string();
    let out_dir = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR is set by cargo"));
    let code = if key.is_empty() {
        "pub const BLOB: &[u8] = &[];\npub const P: [[u8; 8]; 4] = [[0; 8]; 4];\npub const N: [[u8; 4]; 3] = [[0; 4]; 3];\n".to_string()
    } else {
        let mut state = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos() as u64)
            .unwrap_or(0x9e37_79b9_7f4a_7c15);
        for byte in key.as_bytes() {
            state = state.rotate_left(5) ^ (*byte as u64).wrapping_mul(0x0000_0100_0000_01b3);
        }
        let mut rng = state | 1;
        let mut next = move || {
            rng ^= rng << 13;
            rng ^= rng >> 7;
            rng ^= rng << 17;
            rng
        };
        let mut seed = [0u8; 32];
        for chunk in seed.chunks_mut(8) {
            chunk.copy_from_slice(&next().to_le_bytes());
        }
        let mut nonce = [0u8; 12];
        for chunk in nonce.chunks_mut(4) {
            chunk.copy_from_slice(&(next() as u32).to_le_bytes());
        }
        let mut blob = key.as_bytes().to_vec();
        chacha20_xor(&mut blob, &mix(&seed), &nonce);
        let parts: Vec<&[u8]> = seed.chunks(8).collect();
        let nonce_parts: Vec<&[u8]> = nonce.chunks(4).collect();
        format!(
            "pub const BLOB: &[u8] = {};\npub const P: [[u8; 8]; 4] = {};\npub const N: [[u8; 4]; 3] = {};\n",
            bytes_literal(&blob),
            array_literal(&parts),
            array_literal(&nonce_parts),
        )
    };
    fs::write(out_dir.join("embedded_key.rs"), code).expect("write embedded_key.rs");
}
