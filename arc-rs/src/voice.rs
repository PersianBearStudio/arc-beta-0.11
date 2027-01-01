//! Voice chat: on-device speech recognition with TinyASR (INT4 Zipformer,
//! streaming + end-of-turn detection) and on-device neural text-to-speech with
//! tiny-ava v2 (8.2M-parameter Persian + English voice model on ONNX Runtime).
//!
//! The browser streams 16 kHz mono PCM over `/ws/voice`; a worker thread runs
//! the recognizer and pushes partial / commit / final transcript events back.
//! The end-of-turn head decides when the speaker has finished, which closes the
//! utterance and starts a fresh one on the same connection, so a hands-free
//! conversation needs a single socket.

use crate::bus::EventBus;
use crate::tools::AppState;
use axum::extract::ws::{Message, WebSocket, WebSocketUpgrade};
use axum::response::Response;
use flate2::read::GzDecoder;
use futures_util::StreamExt;
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::io::AsyncWriteExt;
use tokio::sync::{mpsc::UnboundedSender, Mutex as AsyncMutex};

pub const SAMPLE_RATE: u32 = 16_000;
pub const MODEL_BASE: &str = "https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/models/";

pub const TINY_AVA_BASE: &str = "https://raw.githubusercontent.com/mallahyari/tiny-ava/main/demo/assets/";
pub const TTS_MODEL_MB: u32 = 46;

pub const PIPER_MODEL_MB: u32 = 64;
const PIPER_VOICES_BASE: &str = "https://huggingface.co/rhasspy/piper-voices/resolve/main/";

/// Where a Piper voice's files live and how to download them.
#[derive(Clone, Debug)]
pub struct PiperSpec {
    /// Folder relative to `data/models/piper/` that holds the model and config.
    pub folder: String,
    pub onnx: String,
    pub config: String,
    /// Base language whose bundled eSpeak data is needed (`fa`, `en`).
    pub espeak_lang: String,
    /// eSpeak voice name recorded in the voice config (`fa`, `en-us`, …).
    pub espeak_voice: String,
    /// Remote base URL for built-in voices; `None` for voices the user imported.
    pub url: Option<String>,
}

#[derive(Clone, Debug)]
pub struct VoiceDef {
    pub id: String,
    pub label: String,
    pub lang: String,
    pub gender: String,
    /// Speaker index inside the unified tiny-ava v2 model (unused by Piper).
    pub voice_index: i64,
    pub style: String,
    /// Synthesis engine: `piper` or `tiny-ava`.
    pub engine: String,
    pub size_mb: u32,
    pub quality: String,
    pub description: String,
    pub custom: bool,
    pub piper: Option<PiperSpec>,
}

#[allow(clippy::too_many_arguments)]
fn piper_voice(
    id: &str,
    label: &str,
    lang: &str,
    gender: &str,
    style: &str,
    quality: &str,
    size_mb: u32,
    description: &str,
    path: &str,
    name: &str,
) -> VoiceDef {
    let espeak_voice = if lang == "en" { "en-us" } else { "fa" };
    VoiceDef {
        id: id.to_string(),
        label: label.to_string(),
        lang: lang.to_string(),
        gender: gender.to_string(),
        voice_index: 0,
        style: style.to_string(),
        engine: "piper".to_string(),
        size_mb,
        quality: quality.to_string(),
        description: description.to_string(),
        custom: false,
        piper: Some(PiperSpec {
            folder: id.to_string(),
            onnx: format!("{name}.onnx"),
            config: format!("{name}.onnx.json"),
            espeak_lang: lang.to_string(),
            espeak_voice: espeak_voice.to_string(),
            url: Some(format!("{PIPER_VOICES_BASE}{path}")),
        }),
    }
}

fn tiny_ava_voice(id: &str, label: &str, lang: &str, gender: &str, index: i64, style: &str, description: &str) -> VoiceDef {
    VoiceDef {
        id: id.to_string(),
        label: label.to_string(),
        lang: lang.to_string(),
        gender: gender.to_string(),
        voice_index: index,
        style: style.to_string(),
        engine: "tiny-ava".to_string(),
        size_mb: TTS_MODEL_MB,
        quality: "medium".to_string(),
        description: description.to_string(),
        custom: false,
        piper: None,
    }
}

/// Built-in voices: Piper VITS models (downloaded on demand from the
/// piper-voices collection, phonemized by the bundled eSpeak NG) plus the
/// tiny-ava voices that ship with the local TTS model.
pub fn builtin_voices() -> Vec<VoiceDef> {
    vec![
        piper_voice("fa-arash", "آرش", "fa", "Male", "male", "high", 64, "مردانه، گرم و طبیعی — پیش‌فرض", "fa/fa_IR/ganji/medium/", "fa_IR-ganji-medium"),
        piper_voice("fa-amir", "امیر", "fa", "Male", "male", "high", 64, "مردانه، شمرده و رسمی", "fa/fa_IR/amir/medium/", "fa_IR-amir-medium"),
        piper_voice("fa-gyro", "گیو", "fa", "Male", "male", "high", 64, "مردانه، پرانرژی", "fa/fa_IR/gyro/medium/", "fa_IR-gyro-medium"),
        piper_voice("fa-reza", "رضا", "fa", "Male", "male", "high", 64, "مردانه، آرام", "fa/fa_IR/reza_ibrahim/medium/", "fa_IR-reza_ibrahim-medium"),
        piper_voice("fa-adabi", "ادیب", "fa", "Male", "male", "high", 64, "مردانه، ادبی و کتابی", "fa/fa_IR/ganji_adabi/medium/", "fa_IR-ganji_adabi-medium"),
        tiny_ava_voice("fa-parisa", "پریسا", "fa", "Female", 0, "female", "زنانه، نرم (tiny-ava)"),
        tiny_ava_voice("fa-mana", "مانا", "fa", "Female", 2, "female", "زنانه، شاد (tiny-ava)"),
        tiny_ava_voice("en-maya", "Maya", "en", "Female", 3, "english", "English female (tiny-ava)"),
        piper_voice("en-amy", "Amy", "en", "Female", "english", "medium", 64, "English female, warm", "en/en_US/amy/medium/", "en_US-amy-medium"),
        piper_voice("en-ryan", "Ryan", "en", "Male", "english", "high", 120, "English male, high quality", "en/en_US/ryan/high/", "en_US-ryan-high"),
        piper_voice("en-lessac", "Lessac", "en", "Female", "english", "medium", 64, "English female, clear", "en/en_US/lessac/medium/", "en_US-lessac-medium"),
    ]
}

/// Lowercase ASCII slug used for custom voice ids (`fa-my-voice`).
pub fn slugify(text: &str) -> String {
    let mut out = String::new();
    for ch in text.chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_lowercase());
        } else if !out.is_empty() && !out.ends_with('-') {
            out.push('-');
        }
        if out.len() >= 28 {
            break;
        }
    }
    out.trim_matches('-').to_string()
}

fn valid_voice_id(id: &str) -> bool {
    !id.is_empty()
        && id.len() <= 64
        && id.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
        && (id.starts_with("fa-") || id.starts_with("en-"))
}

/// Build a voice definition from one folder under `data/models/piper/custom/`:
/// either a `voice.json` written by the importer, or a raw Piper `.onnx` +
/// `.onnx.json` pair the user dropped there by hand.
fn custom_voice_from_folder(folder: &Path) -> Option<VoiceDef> {
    let folder_name = folder.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
    let meta: Option<Value> = std::fs::read_to_string(folder.join("voice.json"))
        .ok()
        .and_then(|text| serde_json::from_str::<Value>(&text).ok());
    let (onnx, config) = if let Some(meta) = &meta {
        let onnx = meta.get("onnx").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let config = meta.get("config").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        if onnx.is_empty()
            || config.is_empty()
            || onnx.contains('/')
            || onnx.contains('\\')
            || config.contains('/')
            || config.contains('\\')
        {
            return None;
        }
        if !folder.join(&onnx).is_file() || !folder.join(&config).is_file() {
            return None;
        }
        (onnx, config)
    } else {
        let mut found: Option<(String, String)> = None;
        for entry in std::fs::read_dir(folder).ok()?.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if !name.to_ascii_lowercase().ends_with(".onnx") {
                continue;
            }
            let cfg = format!("{name}.json");
            if folder.join(&cfg).is_file() {
                found = Some((name, cfg));
                break;
            }
        }
        found?
    };
    let config_json: Value = serde_json::from_str(&std::fs::read_to_string(folder.join(&config)).ok()?).ok()?;
    let has_map = config_json
        .get("phoneme_id_map")
        .and_then(|v| v.as_object())
        .map(|m| !m.is_empty())
        .unwrap_or(false);
    if !has_map {
        return None;
    }
    let cfg_espeak_voice = config_json
        .get("espeak")
        .and_then(|v| v.get("voice"))
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_lowercase();
    let cfg_lang = normalize_lang(&cfg_espeak_voice).or_else(|| {
        config_json
            .get("language")
            .and_then(|v| v.get("family"))
            .and_then(|v| v.as_str())
            .and_then(normalize_lang)
    });
    let lang = meta
        .as_ref()
        .and_then(|m| m.get("lang"))
        .and_then(|v| v.as_str())
        .and_then(normalize_lang)
        .map(String::from)
        .or_else(|| cfg_lang.map(String::from))
        .unwrap_or_else(|| "fa".to_string());
    let espeak_lang = meta
        .as_ref()
        .and_then(|m| m.get("espeak_lang"))
        .and_then(|v| v.as_str())
        .and_then(normalize_lang)
        .map(String::from)
        .or_else(|| normalize_lang(&cfg_espeak_voice).map(String::from))
        .unwrap_or_else(|| lang.clone());
    let espeak_voice = meta
        .as_ref()
        .and_then(|m| m.get("espeak_voice"))
        .and_then(|v| v.as_str())
        .filter(|s| !s.trim().is_empty())
        .map(|s| s.trim().to_string())
        .unwrap_or_else(|| {
            if cfg_espeak_voice.is_empty() {
                if espeak_lang == "en" { "en-us".to_string() } else { espeak_lang.clone() }
            } else {
                cfg_espeak_voice.clone()
            }
        });
    let meta_id = meta
        .as_ref()
        .and_then(|m| m.get("id"))
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    let id = if valid_voice_id(&meta_id) {
        meta_id
    } else {
        let stem = onnx.trim_end_matches(".onnx").trim_end_matches(".ONNX");
        let base = if !folder_name.is_empty() { folder_name.as_str() } else { stem };
        let mut slug = slugify(base);
        if slug.is_empty() {
            slug = "voice".into();
        }
        format!("{lang}-{slug}")
    };
    let label = meta
        .as_ref()
        .and_then(|m| m.get("label"))
        .and_then(|v| v.as_str())
        .filter(|s| !s.trim().is_empty())
        .map(String::from)
        .unwrap_or_else(|| if folder_name.is_empty() { id.clone() } else { folder_name.clone() });
    let gender = meta
        .as_ref()
        .and_then(|m| m.get("gender"))
        .and_then(|v| v.as_str())
        .unwrap_or("Male")
        .to_string();
    let description = meta
        .as_ref()
        .and_then(|m| m.get("description"))
        .and_then(|v| v.as_str())
        .filter(|s| !s.trim().is_empty())
        .unwrap_or("صدای سفارشی شما")
        .to_string();
    let size_mb = std::fs::metadata(folder.join(&onnx))
        .map(|m| ((m.len() / (1024 * 1024)).max(1)) as u32)
        .unwrap_or(1);
    Some(VoiceDef {
        id,
        label,
        lang,
        gender,
        voice_index: 0,
        style: "custom".to_string(),
        engine: "piper".to_string(),
        size_mb,
        quality: "custom".to_string(),
        description,
        custom: true,
        piper: Some(PiperSpec {
            folder: format!("custom/{folder_name}"),
            onnx,
            config,
            espeak_lang,
            espeak_voice,
            url: None,
        }),
    })
}

/// Custom voices live in `data/models/piper/custom/<id>/` with a `voice.json`
/// metadata file or a plain Piper `.onnx` + `.onnx.json` pair.
pub fn custom_voices(piper_root: &Path) -> Vec<VoiceDef> {
    let dir = piper_root.join("custom");
    let mut out = Vec::new();
    let Ok(entries) = std::fs::read_dir(&dir) else {
        return out;
    };
    let mut seen: std::collections::HashSet<String> = std::collections::HashSet::new();
    for entry in entries.flatten() {
        let folder = entry.path();
        if !folder.is_dir() {
            continue;
        }
        if let Some(mut voice) = custom_voice_from_folder(&folder) {
            let base = voice.id.clone();
            let mut suffix = 1;
            while seen.contains(&voice.id) {
                suffix += 1;
                voice.id = format!("{base}-{suffix}");
            }
            seen.insert(voice.id.clone());
            out.push(voice);
        }
    }
    out.sort_by(|a, b| a.label.cmp(&b.label));
    out
}

pub fn all_voices(piper_root: &Path) -> Vec<VoiceDef> {
    let mut voices = builtin_voices();
    voices.extend(custom_voices(piper_root));
    voices
}

pub fn voice_by_id(voices: &[VoiceDef], id: &str) -> Option<VoiceDef> {
    let id = id.trim();
    if id.is_empty() || id.len() > 64 {
        return None;
    }
    voices.iter().find(|voice| voice.id == id).cloned()
}

pub fn resolve_voice(voices: &[VoiceDef], voice: Option<&str>, lang: &str) -> VoiceDef {
    if let Some(found) = voice.and_then(|id| voice_by_id(voices, id)) {
        return found;
    }
    let want = if normalize_lang(lang) == Some("en") { "en" } else { "fa" };
    voices
        .iter()
        .find(|voice| voice.lang == want)
        .cloned()
        .unwrap_or_else(|| builtin_voices().remove(0))
}

pub fn voice_json(voice: &VoiceDef) -> Value {
    json!({
        "id": voice.id, "name": voice.id, "label": voice.label, "lang": voice.lang,
        "gender": voice.gender, "quality": voice.quality, "style": voice.style,
        "engine": voice.engine, "size_mb": voice.size_mb, "local": true,
        "custom": voice.custom, "description": voice.description, "voice_index": voice.voice_index,
    })
}

pub struct ModelFile {
    pub key: &'static str,
    pub lang: &'static str,
    pub gz: &'static str,
    pub unpacked: &'static str,
    pub size_mb: u32,
}

pub const MODEL_FILES: &[ModelFile] = &[
    ModelFile { key: "vad", lang: "", gz: "silero_vad.onnx.gz", unpacked: "silero_vad.onnx", size_mb: 2 },
    ModelFile { key: "fa", lang: "fa", gz: "fa.tzf.gz", unpacked: "fa.tzf", size_mb: 38 },
    ModelFile { key: "en", lang: "en", gz: "en-ru-uk.tzf.gz", unpacked: "en-ru-uk.tzf", size_mb: 38 },
];

pub fn normalize_lang(raw: &str) -> Option<&'static str> {
    let value = raw.trim().to_lowercase();
    if value.is_empty() {
        return None;
    }
    let base = value.split(['-', '_']).next().unwrap_or("");
    match base {
        "fa" | "pes" | "persian" => Some("fa"),
        "en" | "eng" | "english" => Some("en"),
        _ => None,
    }
}

pub fn model_for(lang: &str) -> Option<&'static ModelFile> {
    MODEL_FILES.iter().find(|f| f.lang == lang)
}

/// A recognised word list joined the way it is written: a word with `join`
/// carries its own attachment (no space before it).
pub fn join_words(words: &[tinyasr::Word]) -> String {
    let mut out = String::new();
    for word in words {
        let text = word.text.trim();
        if text.is_empty() {
            continue;
        }
        if !out.is_empty() && !word.join {
            out.push(' ');
        }
        out.push_str(text);
    }
    out
}

pub fn decode_pcm16(bytes: &[u8]) -> Vec<f32> {
    bytes
        .chunks_exact(2)
        .map(|pair| i16::from_le_bytes([pair[0], pair[1]]) as f32 / 32768.0)
        .collect()
}

/// Parse a RIFF/WAVE file into mono float samples and its sample rate.
/// Accepts 8/16/24/32-bit PCM and 32-bit float, any channel count.
pub fn parse_wav(bytes: &[u8]) -> Result<(Vec<f32>, u32), String> {
    if bytes.len() < 44 || &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err("the audio is not a RIFF/WAVE file".into());
    }
    let mut pos = 12usize;
    let mut format = 0u16;
    let mut channels = 1u16;
    let mut rate = 0u32;
    let mut bits = 0u16;
    let mut data: Option<&[u8]> = None;
    while pos + 8 <= bytes.len() {
        let id = &bytes[pos..pos + 4];
        let size = u32::from_le_bytes([bytes[pos + 4], bytes[pos + 5], bytes[pos + 6], bytes[pos + 7]]) as usize;
        let body_start = pos + 8;
        let body_end = body_start.saturating_add(size).min(bytes.len());
        match id {
            b"fmt " if body_end - body_start >= 16 => {
                format = u16::from_le_bytes([bytes[body_start], bytes[body_start + 1]]);
                channels = u16::from_le_bytes([bytes[body_start + 2], bytes[body_start + 3]]);
                rate = u32::from_le_bytes([
                    bytes[body_start + 4],
                    bytes[body_start + 5],
                    bytes[body_start + 6],
                    bytes[body_start + 7],
                ]);
                bits = u16::from_le_bytes([bytes[body_start + 14], bytes[body_start + 15]]);
            }
            b"data" => data = Some(&bytes[body_start..body_end]),
            _ => {}
        }
        pos = body_start.saturating_add(size).saturating_add(size & 1);
    }
    let data = data.ok_or_else(|| "the WAV file has no data chunk".to_string())?;
    if rate == 0 || channels == 0 {
        return Err("the WAV header is incomplete".into());
    }
    let channels = channels as usize;
    let mut samples: Vec<f32> = Vec::new();
    match (format, bits) {
        (1, 16) => {
            let frame = channels * 2;
            for chunk in data.chunks_exact(frame) {
                let mut sum = 0.0f32;
                for ch in 0..channels {
                    let i = ch * 2;
                    sum += i16::from_le_bytes([chunk[i], chunk[i + 1]]) as f32 / 32768.0;
                }
                samples.push(sum / channels as f32);
            }
        }
        (1, 8) => {
            let frame = channels;
            for chunk in data.chunks_exact(frame) {
                let mut sum = 0.0f32;
                for &byte in chunk {
                    sum += (byte as f32 - 128.0) / 128.0;
                }
                samples.push(sum / channels as f32);
            }
        }
        (1, 24) => {
            let frame = channels * 3;
            for chunk in data.chunks_exact(frame) {
                let mut sum = 0.0f32;
                for ch in 0..channels {
                    let i = ch * 3;
                    let raw = (chunk[i] as i32) | ((chunk[i + 1] as i32) << 8) | ((chunk[i + 2] as i32) << 16);
                    let signed = if raw & 0x800000 != 0 { raw | !0xFFFFFF } else { raw };
                    sum += signed as f32 / 8_388_608.0;
                }
                samples.push(sum / channels as f32);
            }
        }
        (1, 32) => {
            let frame = channels * 4;
            for chunk in data.chunks_exact(frame) {
                let mut sum = 0.0f32;
                for ch in 0..channels {
                    let i = ch * 4;
                    sum += i32::from_le_bytes([chunk[i], chunk[i + 1], chunk[i + 2], chunk[i + 3]]) as f32 / 2_147_483_648.0;
                }
                samples.push(sum / channels as f32);
            }
        }
        (3, 32) => {
            let frame = channels * 4;
            for chunk in data.chunks_exact(frame) {
                let mut sum = 0.0f32;
                for ch in 0..channels {
                    let i = ch * 4;
                    sum += f32::from_le_bytes([chunk[i], chunk[i + 1], chunk[i + 2], chunk[i + 3]]);
                }
                samples.push(sum / channels as f32);
            }
        }
        _ => return Err(format!("unsupported WAV encoding (format {format}, {bits}-bit)")),
    }
    Ok((samples, rate))
}

/// Linear-interpolation resampler to the recognizer's 16 kHz.
pub fn resample(samples: &[f32], from: u32, to: u32) -> Vec<f32> {
    if from == to || samples.is_empty() {
        return samples.to_vec();
    }
    let ratio = from as f64 / to as f64;
    let length = ((samples.len() as f64) / ratio).floor() as usize;
    let mut out = Vec::with_capacity(length);
    for i in 0..length {
        let position = i as f64 * ratio;
        let index = position.floor() as usize;
        let fraction = (position - index as f64) as f32;
        let a = samples[index.min(samples.len() - 1)];
        let b = samples[(index + 1).min(samples.len() - 1)];
        out.push(a + (b - a) * fraction);
    }
    out
}

fn fnv1a64(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf29ce484222325;
    for &byte in bytes {
        hash ^= byte as u64;
        hash = hash.wrapping_mul(0x100000001b3);
    }
    hash
}

// ---------------------------------------------------------------------------
// Speech text preparation and audio post-processing
// ---------------------------------------------------------------------------

fn strip_markdown(text: &str) -> String {
    let mut body = String::with_capacity(text.len());
    let mut in_fence = false;
    for raw in text.lines() {
        let line = raw.trim();
        if line.starts_with("```") {
            in_fence = !in_fence;
            continue;
        }
        if in_fence {
            continue;
        }
        let mut line = line.trim_start_matches('#').trim_start().to_string();
        for marker in ["- ", "* ", "+ ", "> "] {
            if let Some(rest) = line.strip_prefix(marker) {
                line = rest.trim_start().to_string();
                break;
            }
        }
        body.push_str(&line);
        body.push('\n');
    }
    let mut out = String::with_capacity(body.len());
    let mut rest = body.as_str();
    while !rest.is_empty() {
        if rest.starts_with("![") || rest.starts_with('[') {
            if let Some(close) = rest.find("](") {
                if let Some(end) = rest[close + 2..].find(')') {
                    let label_start = if rest.starts_with("![") { 2 } else { 1 };
                    out.push_str(&rest[label_start..close]);
                    rest = &rest[close + 2 + end + 1..];
                    continue;
                }
            }
        }
        if rest.starts_with("http://") || rest.starts_with("https://") {
            let end = rest.find(char::is_whitespace).unwrap_or(rest.len());
            rest = &rest[end..];
            continue;
        }
        let ch = rest.chars().next().unwrap();
        if matches!(ch, '*' | '_' | '`' | '~' | '|' | '#') {
            out.push(' ');
        } else {
            out.push(ch);
        }
        rest = &rest[ch.len_utf8()..];
    }
    out
}

fn normalize_persian(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        let mapped = match ch {
            'ي' | 'ئ' | 'ى' => 'ی',
            'ك' => 'ک',
            'ة' | 'ۀ' => 'ه',
            'ـ' => continue,
            '\u{200c}' | '\u{200f}' | '\u{200e}' | '\u{feff}' => ' ',
            '٠'..='٩' => char::from_u32('0' as u32 + (ch as u32 - '٠' as u32)).unwrap_or(ch),
            '۰'..='۹' => char::from_u32('0' as u32 + (ch as u32 - '۰' as u32)).unwrap_or(ch),
            '\u{064B}'..='\u{0652}' => continue,
            '٪' => ' ',
            other => other,
        };
        out.push(mapped);
    }
    out.replace('%', " درصد ").replace('٪', " درصد ")
}

fn persian_number_words(n: u64) -> String {
    if n == 0 {
        return "صفر".into();
    }
    let ones = ["", "یک", "دو", "سه", "چهار", "پنج", "شش", "هفت", "هشت", "نه"];
    let teens = ["ده", "یازده", "دوازده", "سیزده", "چهارده", "پانزده", "شانزده", "هفده", "هجده", "نوزده"];
    let tens = ["", "", "بیست", "سی", "چهل", "پنجاه", "شصت", "هفتاد", "هشتاد", "نود"];
    let hundreds = ["", "صد", "دویست", "سیصد", "چهارصد", "پانصد", "ششصد", "هفتصد", "هشتصد", "نهصد"];
    let scales = ["", "هزار", "میلیون", "میلیارد"];
    let mut parts: Vec<String> = Vec::new();
    let mut rest = n;
    let mut scale = 0usize;
    while rest > 0 && scale < scales.len() {
        let group = (rest % 1000) as usize;
        rest /= 1000;
        if group > 0 {
            let mut pieces: Vec<&str> = Vec::new();
            let h = group / 100;
            let t = (group % 100) / 10;
            let o = group % 10;
            if h > 0 {
                pieces.push(hundreds[h]);
            }
            if t == 1 {
                pieces.push(teens[o]);
            } else {
                if t > 1 {
                    pieces.push(tens[t]);
                }
                if o > 0 {
                    pieces.push(ones[o]);
                }
            }
            let mut text = pieces.join(" و ");
            if scale > 0 {
                text.push(' ');
                text.push_str(scales[scale]);
            }
            parts.push(text);
        }
        scale += 1;
    }
    parts.reverse();
    parts.join(" و ")
}

fn digit_word(ch: char) -> &'static str {
    match ch {
        '0' => "صفر",
        '1' => "یک",
        '2' => "دو",
        '3' => "سه",
        '4' => "چهار",
        '5' => "پنج",
        '6' => "شش",
        '7' => "هفت",
        '8' => "هشت",
        '9' => "نه",
        _ => "",
    }
}

fn spoken_number_run(run: &str) -> String {
    if run.contains(':') {
        return run
            .split(':')
            .filter(|piece| !piece.is_empty())
            .map(spoken_number_run)
            .collect::<Vec<_>>()
            .join(" و ");
    }
    if let Some((whole, fraction)) = run.split_once('.') {
        let whole_words = whole.parse::<u64>().map(persian_number_words).unwrap_or_default();
        let digits: Vec<&str> = fraction.chars().map(digit_word).filter(|w| !w.is_empty()).collect();
        return format!("{whole_words} ممیز {}", digits.join(" "));
    }
    if run.contains(['/', '-']) {
        return run
            .split(['/', '-'])
            .filter(|piece| !piece.is_empty())
            .map(spoken_number_run)
            .collect::<Vec<_>>()
            .join(" ");
    }
    run.parse::<u64>()
        .map(persian_number_words)
        .unwrap_or_else(|_| run.to_string())
}

fn persianize_numbers(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0usize;
    while i < chars.len() {
        if chars[i].is_ascii_digit() {
            let start = i;
            while i < chars.len() {
                if chars[i].is_ascii_digit() {
                    i += 1;
                    continue;
                }
                if matches!(chars[i], '.' | ':' | '/' | '-')
                    && i + 1 < chars.len()
                    && chars[i + 1].is_ascii_digit()
                {
                    i += 1;
                    continue;
                }
                break;
            }
            let run: String = chars[start..i].iter().collect();
            out.push_str(&spoken_number_run(&run));
        } else {
            out.push(chars[i]);
            i += 1;
        }
    }
    out
}

/// Clean model output for speech: markdown gone, Persian letters and digits
/// normalised, numbers spelled out (the G2P reads words, not digits).
pub fn prepare_speech_text(text: &str, lang: &str) -> String {
    let mut cleaned = strip_markdown(text);
    if normalize_lang(lang) != Some("en") {
        cleaned = normalize_persian(&cleaned);
        cleaned = persianize_numbers(&cleaned);
    }
    cleaned
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

/// Trim quiet edges, normalise the peak, fade in/out and convert to PCM16.
fn post_process(samples: &[f32]) -> Vec<i16> {
    if samples.is_empty() {
        return Vec::new();
    }
    let peak = samples.iter().fold(0.0f32, |max, value| max.max(value.abs()));
    let gain = if peak > 0.001 { (0.92 / peak).min(6.0) } else { 1.0 };
    let threshold = 0.0035f32;
    let first = samples.iter().position(|s| s.abs() > threshold).unwrap_or(0);
    let last = samples.iter().rposition(|s| s.abs() > threshold).map(|i| i + 1).unwrap_or(samples.len());
    let start = first.saturating_sub(220);
    let end = (last + 1100).min(samples.len()).max(start + 1);
    let slice = &samples[start..end.min(samples.len())];
    let len = slice.len();
    let fade = 160usize.min(len / 2);
    let mut out = Vec::with_capacity(len);
    for (index, &sample) in slice.iter().enumerate() {
        let mut value = sample * gain;
        if fade > 0 {
            if index < fade {
                value *= index as f32 / fade as f32;
            } else if index + fade >= len {
                value *= (len - 1 - index) as f32 / fade as f32;
            }
        }
        out.push((value.clamp(-1.0, 1.0) * 32767.0) as i16);
    }
    out
}

fn pcm_bytes(samples: &[i16]) -> Vec<u8> {
    let mut bytes = Vec::with_capacity(samples.len() * 2);
    for sample in samples {
        bytes.extend_from_slice(&sample.to_le_bytes());
    }
    bytes
}

fn encode_wav(samples: &[i16], sample_rate: u32) -> Vec<u8> {
    let data = pcm_bytes(samples);
    let mut bytes = Vec::with_capacity(44 + data.len());
    bytes.extend_from_slice(b"RIFF");
    bytes.extend_from_slice(&(36 + data.len() as u32).to_le_bytes());
    bytes.extend_from_slice(b"WAVE");
    bytes.extend_from_slice(b"fmt ");
    bytes.extend_from_slice(&16u32.to_le_bytes());
    bytes.extend_from_slice(&1u16.to_le_bytes());
    bytes.extend_from_slice(&1u16.to_le_bytes());
    bytes.extend_from_slice(&sample_rate.to_le_bytes());
    bytes.extend_from_slice(&(sample_rate * 2).to_le_bytes());
    bytes.extend_from_slice(&2u16.to_le_bytes());
    bytes.extend_from_slice(&16u16.to_le_bytes());
    bytes.extend_from_slice(b"data");
    bytes.extend_from_slice(&(data.len() as u32).to_le_bytes());
    bytes.extend_from_slice(&data);
    bytes
}

fn wav_pcm_body(bytes: &[u8]) -> Option<(Vec<u8>, u32)> {
    if bytes.len() < 44 || &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return None;
    }
    let mut pos = 12usize;
    let mut rate = 0u32;
    let mut body: Option<&[u8]> = None;
    while pos + 8 <= bytes.len() {
        let id = &bytes[pos..pos + 4];
        let size = u32::from_le_bytes([bytes[pos + 4], bytes[pos + 5], bytes[pos + 6], bytes[pos + 7]]) as usize;
        let start = pos + 8;
        let end = start.saturating_add(size).min(bytes.len());
        if id == b"fmt " && end - start >= 8 {
            rate = u32::from_le_bytes([bytes[start + 4], bytes[start + 5], bytes[start + 6], bytes[start + 7]]);
        }
        if id == b"data" {
            body = Some(&bytes[start..end]);
        }
        pos = start.saturating_add(size).saturating_add(size & 1);
    }
    body.map(|data| (data.to_vec(), rate))
}

fn file_ready(path: &Path, min_bytes: u64) -> bool {
    std::fs::metadata(path).map(|meta| meta.len() >= min_bytes).unwrap_or(false)
}

fn piper_files_ready(root: &Path, spec: &PiperSpec) -> bool {
    let dir = root.join(&spec.folder);
    file_ready(&dir.join(&spec.onnx), 10 * 1024 * 1024)
        && std::fs::metadata(dir.join(&spec.config))
            .map(|meta| meta.len() > 200)
            .unwrap_or(false)
}

/// Older installs kept the first Persian voice directly in `data/models/piper/`;
/// move those files into the per-voice folder so every voice looks the same.
fn migrate_legacy_piper(root: &Path, spec: &PiperSpec) {
    let dir = root.join(&spec.folder);
    let legacy_onnx = root.join(&spec.onnx);
    let legacy_config = root.join(&spec.config);
    if !dir.join(&spec.onnx).is_file() && legacy_onnx.is_file() {
        let _ = std::fs::create_dir_all(&dir);
        let _ = std::fs::rename(&legacy_onnx, dir.join(&spec.onnx));
    }
    if !dir.join(&spec.config).is_file() && legacy_config.is_file() {
        let _ = std::fs::create_dir_all(&dir);
        let _ = std::fs::rename(&legacy_config, dir.join(&spec.config));
    }
}

// ---------------------------------------------------------------------------
// Engine
// ---------------------------------------------------------------------------

pub struct VoiceEngine {
    dir: PathBuf,
    tts_dir: PathBuf,
    piper_dir: PathBuf,
    espeak_dir: PathBuf,
    cache_dir: PathBuf,
    bus: Arc<EventBus>,
    http: reqwest::Client,
    lock: AsyncMutex<()>,
    models: AsyncMutex<HashMap<String, Arc<tinyasr::Models>>>,
    tts: AsyncMutex<Option<Arc<Mutex<crate::tiny_ava::TinyAva>>>>,
    tts_lock: AsyncMutex<()>,
    piper: AsyncMutex<HashMap<String, Arc<Mutex<crate::piper::Piper>>>>,
    piper_lock: AsyncMutex<()>,
    progress: Mutex<HashMap<String, Value>>,
}

pub struct Spoken {
    pub bytes: Vec<u8>,
    pub sample_rate: u32,
    pub mime: &'static str,
}

impl VoiceEngine {
    pub fn new(root: &Path, bus: Arc<EventBus>, http: reqwest::Client) -> Self {
        let data = root.join("data");
        let piper_dir = data.join("models").join("piper");
        if let Some(spec) = builtin_voices().into_iter().find(|v| v.id == "fa-arash").and_then(|v| v.piper) {
            migrate_legacy_piper(&piper_dir, &spec);
        }
        Self {
            dir: data.join("models").join("tinyasr"),
            tts_dir: data.join("models").join("tiny-ava"),
            piper_dir,
            espeak_dir: data.join("cache").join("espeak-ng-data"),
            cache_dir: data.join("cache").join("tts"),
            bus,
            http,
            lock: AsyncMutex::new(()),
            models: AsyncMutex::new(HashMap::new()),
            tts: AsyncMutex::new(None),
            tts_lock: AsyncMutex::new(()),
            piper: AsyncMutex::new(HashMap::new()),
            piper_lock: AsyncMutex::new(()),
            progress: Mutex::new(HashMap::new()),
        }
    }

    /// Every selectable voice: built-in Piper / tiny-ava voices plus the ones
    /// the user imported into `data/models/piper/custom/`.
    pub fn voices(&self) -> Vec<VoiceDef> {
        all_voices(&self.piper_dir)
    }

    fn emit_progress(&self, value: Value) {
        if let Some(key) = value.get("key").and_then(|v| v.as_str()) {
            if let Ok(mut map) = self.progress.lock() {
                if value.get("phase").and_then(|v| v.as_str()) == Some("ready") {
                    map.remove(key);
                } else {
                    map.insert(key.to_string(), value.clone());
                }
            }
        }
        self.bus.publish("voice.model", value, None, None);
    }

    pub async fn ensure_lang(&self, lang: &str) -> Result<Arc<tinyasr::Models>, String> {
        let code = normalize_lang(lang)
            .ok_or_else(|| format!("voice language '{lang}' is not supported (available: fa, en)"))?;
        if let Some(existing) = self.models.lock().await.get(code) {
            return Ok(existing.clone());
        }
        let _guard = self.lock.lock().await;
        if let Some(existing) = self.models.lock().await.get(code) {
            return Ok(existing.clone());
        }
        let vad = MODEL_FILES
            .iter()
            .find(|f| f.key == "vad")
            .ok_or_else(|| "the VAD model is not configured".to_string())?;
        self.ensure_file(vad, code).await?;
        let speech = model_for(code).ok_or_else(|| format!("no speech model is configured for '{code}'"))?;
        self.ensure_file(speech, code).await?;
        let asr_path = self.dir.join(speech.unpacked);
        let vad_path = self.dir.join(vad.unpacked);
        let threads = std::thread::available_parallelism()
            .map(|n| n.get().clamp(1, 4))
            .unwrap_or(2);
        let loaded = tokio::task::spawn_blocking(move || -> Result<tinyasr::Models, String> {
            let mut models = tinyasr::Models::load_file(&asr_path, &vad_path)
                .map_err(|error| format!("tinyasr could not load the speech model: {error}"))?;
            models.set_threads(threads);
            Ok(models)
        })
        .await
        .map_err(|error| format!("speech model load task failed: {error}"))?;
        let models = match loaded {
            Ok(models) => models,
            Err(error) => {
                // A corrupt or half-written model file must not poison every retry.
                let _ = tokio::fs::remove_file(self.dir.join(speech.unpacked)).await;
                return Err(error);
            }
        };
        let models = Arc::new(models);
        self.models.lock().await.insert(code.to_string(), models.clone());
        println!("[voice] tinyasr {code} model loaded ({} languages, {} threads)", models.langs().join("/"), threads);
        self.emit_progress(json!({ "phase": "ready", "key": speech.key, "lang": code, "file": speech.gz }));
        Ok(models)
    }

    async fn ensure_file(&self, file: &ModelFile, lang: &str) -> Result<(), String> {
        let target = self.dir.join(file.unpacked);
        if target.is_file() {
            let ok = std::fs::metadata(&target).map(|m| m.len() > 1024).unwrap_or(false);
            if ok {
                return Ok(());
            }
        }
        let _ = tokio::fs::create_dir_all(&self.dir).await;
        let url = format!("{MODEL_BASE}{}", file.gz);
        println!("[voice] downloading {} ({})", url, file.gz);
        self.emit_progress(json!({
            "phase": "downloading", "key": file.key, "lang": lang, "file": file.gz,
            "received": 0u64, "total": (file.size_mb as u64) * 1024 * 1024, "percent": 0.0,
        }));
        let response = self
            .http
            .get(&url)
            .send()
            .await
            .map_err(|error| format!("could not download {}: {error}", file.gz))?;
        if !response.status().is_success() {
            return Err(format!("downloading {} failed: HTTP {}", file.gz, response.status()));
        }
        let total = response
            .content_length()
            .unwrap_or((file.size_mb as u64) * 1024 * 1024)
            .max(1);
        let tmp_gz = self.dir.join(format!("{}.part", file.gz));
        {
            let mut out = tokio::fs::File::create(&tmp_gz)
                .await
                .map_err(|error| format!("cannot write {}: {error}", tmp_gz.display()))?;
            let mut stream = response.bytes_stream();
            let mut received: u64 = 0;
            let mut last_emit = Instant::now();
            while let Some(chunk) = stream.next().await {
                let chunk = chunk.map_err(|error| format!("download of {} was interrupted: {error}", file.gz))?;
                out.write_all(&chunk)
                    .await
                    .map_err(|error| format!("cannot write {}: {error}", tmp_gz.display()))?;
                received += chunk.len() as u64;
                if last_emit.elapsed() >= Duration::from_millis(300) {
                    last_emit = Instant::now();
                    let percent = (received as f64 / total as f64 * 100.0).min(99.9);
                    self.emit_progress(json!({
                        "phase": "downloading", "key": file.key, "lang": lang, "file": file.gz,
                        "received": received, "total": total, "percent": percent,
                    }));
                }
            }
            let _ = out.flush().await;
        }
        let tmp_out = self.dir.join(format!("{}.part", file.unpacked));
        let gz_path = tmp_gz.clone();
        let out_path = tmp_out.clone();
        let unpacked = tokio::task::spawn_blocking(move || -> Result<(), String> {
            let source = std::fs::File::open(&gz_path)
                .map_err(|error| format!("cannot open {}: {error}", gz_path.display()))?;
            let mut decoder = GzDecoder::new(std::io::BufReader::new(source));
            let sink = std::fs::File::create(&out_path)
                .map_err(|error| format!("cannot write {}: {error}", out_path.display()))?;
            let mut writer = std::io::BufWriter::new(sink);
            std::io::copy(&mut decoder, &mut writer)
                .map_err(|error| format!("cannot unpack {}: {error}", gz_path.display()))?;
            writer.flush().map_err(|error| format!("cannot finish {}: {error}", out_path.display()))?;
            Ok(())
        })
        .await
        .map_err(|error| format!("unpack task failed: {error}"))?;
        if let Err(error) = unpacked {
            let _ = tokio::fs::remove_file(&tmp_gz).await;
            let _ = tokio::fs::remove_file(&tmp_out).await;
            return Err(error);
        }
        tokio::fs::rename(&tmp_out, &target)
            .await
            .map_err(|error| format!("cannot move {} into place: {error}", file.unpacked))?;
        let _ = tokio::fs::remove_file(&tmp_gz).await;
        println!("[voice] model file ready: {}", target.display());
        Ok(())
    }

    pub async fn status(&self) -> Value {
        let loaded: Vec<String> = self.models.lock().await.keys().cloned().collect();
        let downloading: Vec<Value> = self
            .progress
            .lock()
            .map(|map| map.values().cloned().collect())
            .unwrap_or_default();
        let vad_ready = self.dir.join("silero_vad.onnx").is_file();
        let languages: Vec<Value> = MODEL_FILES
            .iter()
            .filter(|f| !f.lang.is_empty())
            .map(|f| {
                let ready = self.dir.join(f.unpacked).is_file();
                let label = match f.lang {
                    "fa" => "فارسی",
                    "en" => "English",
                    other => other,
                };
                json!({
                    "code": f.lang, "label": label, "file": f.unpacked, "size_mb": f.size_mb,
                    "ready": ready, "loaded": loaded.iter().any(|l| l == f.lang),
                })
            })
            .collect();
        let any_ready = vad_ready && languages.iter().any(|l| l["ready"] == true);
        let tts_loaded = self.tts.lock().await.is_some();
        let piper_loaded: Vec<String> = self.piper.lock().await.keys().cloned().collect();
        let tts_downloaded = crate::tiny_ava::MODEL_FILES.iter().all(|(local, _, _, mb)| {
            file_ready(&self.tts_dir.join(local), (*mb as u64) * 512 * 1024)
        });
        let defs = self.voices();
        let voices: Vec<Value> = defs
            .iter()
            .map(|voice| {
                let (downloaded, loaded) = if voice.engine == "piper" {
                    let ready = voice.piper.as_ref().map(|spec| piper_files_ready(&self.piper_dir, spec)).unwrap_or(false);
                    (ready, piper_loaded.iter().any(|id| id == &voice.id))
                } else {
                    (tts_downloaded, tts_loaded)
                };
                let mut row = voice_json(voice);
                row["downloaded"] = json!(downloaded);
                row["loaded"] = json!(loaded);
                row
            })
            .collect();
        json!({
            "enabled": true,
            "state": "idle",
            "microphone": true,
            "wake_word": "arc",
            "barge_in": true,
            "engine": "tinyasr",
            "version": tinyasr::version(),
            "model_dir": self.dir.to_string_lossy(),
            "vad_ready": vad_ready,
            "languages": languages,
            "loaded": loaded,
            "downloading": downloading,
            "stt": {
                "engine": "tinyasr", "local": true, "streaming": true, "ready": any_ready,
                "vad_ready": vad_ready, "languages": ["fa", "en"], "version": tinyasr::version(),
            },
            "tts": {
                "engine": "tiny-ava", "local": true, "ready": true, "version": "2",
                "model_mb": TTS_MODEL_MB, "downloaded": tts_downloaded, "loaded": tts_loaded,
                "model_dir": self.tts_dir.to_string_lossy(), "voices": voices,
            },
        })
    }

    async fn download_file(&self, url: &str, target: &Path, size_mb: u32, meta: &Value) -> Result<(), String> {
        if let Some(parent) = target.parent() {
            let _ = tokio::fs::create_dir_all(parent).await;
        }
        let file_name = target.file_name().and_then(|n| n.to_str()).unwrap_or("model").to_string();
        println!("[voice] downloading {url}");
        let mut progress = meta.clone();
        if let Value::Object(map) = &mut progress {
            map.insert("phase".into(), json!("downloading"));
            map.insert("file".into(), json!(file_name));
            map.insert("received".into(), json!(0u64));
            map.insert("total".into(), json!((size_mb as u64) * 1024 * 1024));
            map.insert("percent".into(), json!(0.0));
        }
        self.emit_progress(progress);
        let response = self
            .http
            .get(url)
            .send()
            .await
            .map_err(|error| format!("could not download {file_name}: {error}"))?;
        if !response.status().is_success() {
            return Err(format!("downloading {file_name} failed: HTTP {}", response.status()));
        }
        let total = response
            .content_length()
            .unwrap_or((size_mb as u64) * 1024 * 1024)
            .max(1);
        let tmp = PathBuf::from(format!("{}.part", target.display()));
        {
            let mut out = tokio::fs::File::create(&tmp)
                .await
                .map_err(|error| format!("cannot write {}: {error}", tmp.display()))?;
            let mut stream = response.bytes_stream();
            let mut received: u64 = 0;
            let mut last_emit = Instant::now();
            while let Some(chunk) = stream.next().await {
                let chunk = chunk.map_err(|error| format!("download of {file_name} was interrupted: {error}"))?;
                out.write_all(&chunk)
                    .await
                    .map_err(|error| format!("cannot write {}: {error}", tmp.display()))?;
                received += chunk.len() as u64;
                if last_emit.elapsed() >= Duration::from_millis(300) {
                    last_emit = Instant::now();
                    let mut progress = meta.clone();
                    if let Value::Object(map) = &mut progress {
                        map.insert("phase".into(), json!("downloading"));
                        map.insert("file".into(), json!(file_name));
                        map.insert("received".into(), json!(received));
                        map.insert("total".into(), json!(total));
                        map.insert("percent".into(), json!((received as f64 / total as f64 * 100.0).min(99.9)));
                    }
                    self.emit_progress(progress);
                }
            }
            let _ = out.flush().await;
        }
        tokio::fs::rename(&tmp, target)
            .await
            .map_err(|error| format!("cannot move {file_name} into place: {error}"))?;
        println!("[voice] model file ready: {}", target.display());
        Ok(())
    }

    /// Download the tiny-ava model files (once) and load the ONNX sessions.
    pub async fn ensure_tts(&self) -> Result<Arc<Mutex<crate::tiny_ava::TinyAva>>, String> {
        if let Some(existing) = self.tts.lock().await.clone() {
            return Ok(existing);
        }
        let _guard = self.tts_lock.lock().await;
        if let Some(existing) = self.tts.lock().await.clone() {
            return Ok(existing);
        }
        let _ = tokio::fs::create_dir_all(&self.tts_dir).await;
        let meta = json!({ "key": "tts:tiny-ava", "kind": "tts", "voice": "tiny-ava", "lang": "fa" });
        for (local, remote, _name, size_mb) in crate::tiny_ava::MODEL_FILES {
            let target = self.tts_dir.join(local);
            if file_ready(&target, (*size_mb as u64) * 512 * 1024) {
                continue;
            }
            let url = format!("{TINY_AVA_BASE}{remote}");
            self.download_file(&url, &target, *size_mb, &meta).await?;
        }
        let dir = self.tts_dir.clone();
        let loaded = tokio::task::spawn_blocking(move || crate::tiny_ava::TinyAva::load(&dir))
            .await
            .map_err(|error| format!("voice load task failed: {error}"))?;
        let engine = match loaded {
            Ok(engine) => engine,
            Err(error) => {
                let _ = tokio::fs::remove_file(self.tts_dir.join("tiny-ava-v2.onnx")).await;
                return Err(error);
            }
        };
        let entry = Arc::new(Mutex::new(engine));
        *self.tts.lock().await = Some(entry.clone());
        println!("[voice] tiny-ava v2 voice model ready ({})", self.tts_dir.display());
        self.emit_progress(json!({
            "phase": "ready", "key": "tts:tiny-ava", "kind": "tts", "voice": "tiny-ava", "lang": "fa",
        }));
        Ok(entry)
    }

    /// Make sure a Piper voice's files are on disk (downloading built-in ones on
    /// first use) and load its engine; engines are cached per voice id.
    pub async fn ensure_piper(&self, voice: &VoiceDef) -> Result<Arc<Mutex<crate::piper::Piper>>, String> {
        let spec = voice
            .piper
            .as_ref()
            .ok_or_else(|| format!("voice '{}' is not a Piper voice", voice.id))?;
        if let Some(existing) = self.piper.lock().await.get(&voice.id).cloned() {
            return Ok(existing);
        }
        let _guard = self.piper_lock.lock().await;
        if let Some(existing) = self.piper.lock().await.get(&voice.id).cloned() {
            return Ok(existing);
        }
        if voice.id == "fa-arash" {
            migrate_legacy_piper(&self.piper_dir, spec);
        }
        let dir = self.piper_dir.join(&spec.folder);
        let _ = tokio::fs::create_dir_all(&dir).await;
        let meta = json!({ "key": format!("tts:{}", voice.id), "kind": "tts", "voice": voice.id, "lang": voice.lang });
        let onnx = dir.join(&spec.onnx);
        let config = dir.join(&spec.config);
        let mut downloaded = false;
        if !file_ready(&onnx, 10 * 1024 * 1024) {
            let Some(base) = spec.url.as_deref() else {
                return Err(format!(
                    "the model file for custom voice '{}' is missing at {}",
                    voice.label,
                    onnx.display()
                ));
            };
            self.download_file(&format!("{base}{}", spec.onnx), &onnx, voice.size_mb, &meta).await?;
            downloaded = true;
        }
        let config_ok = std::fs::metadata(&config).map(|m| m.len() > 200).unwrap_or(false);
        if !config_ok {
            let Some(base) = spec.url.as_deref() else {
                return Err(format!(
                    "the config for custom voice '{}' is missing at {}",
                    voice.label,
                    config.display()
                ));
            };
            self.download_file(&format!("{base}{}", spec.config), &config, 1, &meta).await?;
        }
        let model_path = onnx.clone();
        let config_path = config.clone();
        let espeak_lang = spec.espeak_lang.clone();
        let espeak_voice = spec.espeak_voice.clone();
        let data_dir = self.espeak_dir.clone();
        let loaded = tokio::task::spawn_blocking(move || {
            crate::piper::Piper::load(&model_path, &config_path, &espeak_lang, &espeak_voice, &data_dir)
        })
        .await
        .map_err(|error| format!("voice load task failed: {error}"))?;
        let engine = match loaded {
            Ok(engine) => engine,
            Err(error) => {
                if downloaded {
                    let _ = tokio::fs::remove_file(&onnx).await;
                }
                return Err(error);
            }
        };
        let entry = Arc::new(Mutex::new(engine));
        self.piper.lock().await.insert(voice.id.clone(), entry.clone());
        println!("[voice] piper voice ready: {} ({})", voice.id, dir.display());
        self.emit_progress(json!({
            "phase": "ready", "key": format!("tts:{}", voice.id), "kind": "tts", "voice": voice.id, "lang": voice.lang,
        }));
        Ok(entry)
    }

    /// Download and load the voice model ahead of time (called when the user picks a voice).
    pub async fn prepare_voice(&self, voice: Option<&str>, lang: Option<&str>) -> Result<Value, String> {
        let code = normalize_lang(lang.unwrap_or("")).unwrap_or("fa");
        let defs = self.voices();
        let voice = resolve_voice(&defs, voice, code);
        if voice.engine == "piper" {
            self.ensure_piper(&voice).await?;
        } else {
            self.ensure_tts().await?;
        }
        Ok(json!({
            "voice": voice.id, "label": voice.label, "lang": voice.lang,
            "ready": true, "local": true, "engine": voice.engine,
        }))
    }

    /// Import a Piper voice the user picked (a `.onnx` model + its `.onnx.json`
    /// config) into `data/models/piper/custom/<id>/`.
    pub async fn import_voice(
        &self,
        label: String,
        lang: Option<String>,
        gender: Option<String>,
        description: Option<String>,
        onnx_name: Option<String>,
        onnx_bytes: Vec<u8>,
        config_bytes: Vec<u8>,
    ) -> Result<Value, String> {
        if onnx_bytes.len() < 1024 * 1024 {
            return Err("the .onnx model is too small to be a Piper voice".into());
        }
        if onnx_bytes.len() > 300 * 1024 * 1024 {
            return Err("the .onnx model is larger than the 300 MB limit".into());
        }
        if config_bytes.len() > 2 * 1024 * 1024 {
            return Err("the .onnx.json config is too large".into());
        }
        let config_text = String::from_utf8(config_bytes.clone())
            .map_err(|_| "the config file is not UTF-8 JSON".to_string())?;
        let config: Value = serde_json::from_str(&config_text)
            .map_err(|error| format!("the config is not valid JSON: {error}"))?;
        let has_map = config
            .get("phoneme_id_map")
            .and_then(|v| v.as_object())
            .map(|m| !m.is_empty())
            .unwrap_or(false);
        if !has_map {
            return Err("the config is not a Piper voice config (phoneme_id_map is missing)".into());
        }
        let espeak_voice_raw = config
            .get("espeak")
            .and_then(|v| v.get("voice"))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim()
            .to_lowercase();
        let cfg_lang = normalize_lang(&espeak_voice_raw).or_else(|| {
            config
                .get("language")
                .and_then(|v| v.get("family"))
                .and_then(|v| v.as_str())
                .and_then(normalize_lang)
        });
        let code = normalize_lang(lang.as_deref().unwrap_or("")).or(cfg_lang).unwrap_or("fa");
        let espeak_lang = normalize_lang(&espeak_voice_raw).unwrap_or(code).to_string();
        let espeak_voice = if espeak_voice_raw.is_empty() {
            if espeak_lang == "en" { "en-us".to_string() } else { espeak_lang.clone() }
        } else {
            espeak_voice_raw
        };
        let base_label = label.trim().to_string();
        let stem = onnx_name
            .as_deref()
            .map(|n| n.trim().trim_end_matches(".onnx").trim_end_matches(".ONNX"))
            .unwrap_or("");
        let display_label = if base_label.is_empty() {
            if stem.is_empty() { "صدای من".to_string() } else { stem.to_string() }
        } else {
            base_label
        };
        let mut slug = slugify(if !stem.is_empty() { stem } else { &display_label });
        if slug.is_empty() {
            slug = "voice".into();
        }
        let mut id = format!("{code}-{slug}");
        if id.len() > 60 {
            id.truncate(60);
            id = id.trim_end_matches('-').to_string();
        }
        let mut counter = 1;
        while self.voices().iter().any(|v| v.id == id) || self.piper_dir.join("custom").join(&id).exists() {
            counter += 1;
            id = format!("{code}-{slug}-{counter}");
        }
        let folder = self.piper_dir.join("custom").join(&id);
        tokio::fs::create_dir_all(&folder)
            .await
            .map_err(|error| format!("cannot create the voice folder: {error}"))?;
        let onnx_file = format!("{id}.onnx");
        let config_file = format!("{id}.onnx.json");
        tokio::fs::write(folder.join(&onnx_file), &onnx_bytes)
            .await
            .map_err(|error| format!("cannot save the model: {error}"))?;
        tokio::fs::write(folder.join(&config_file), &config_bytes)
            .await
            .map_err(|error| format!("cannot save the config: {error}"))?;
        let gender = match gender.as_deref().unwrap_or("").trim().to_lowercase().as_str() {
            "female" | "f" | "woman" | "زن" | "زنانه" => "Female",
            _ => "Male",
        }
        .to_string();
        let meta = json!({
            "id": id, "label": display_label, "lang": code, "gender": gender,
            "description": description.unwrap_or_default(),
            "espeak_lang": espeak_lang, "espeak_voice": espeak_voice,
            "onnx": onnx_file, "config": config_file,
        });
        tokio::fs::write(folder.join("voice.json"), serde_json::to_vec_pretty(&meta).unwrap_or_default())
            .await
            .map_err(|error| format!("cannot save the voice metadata: {error}"))?;
        let def = voice_by_id(&self.voices(), &id)
            .ok_or_else(|| "the imported voice could not be registered".to_string())?;
        Ok(json!({ "ok": true, "voice": voice_json(&def) }))
    }

    /// Remove a voice the user imported (built-in voices stay).
    pub async fn delete_voice(&self, id: &str) -> Result<Value, String> {
        let id = id.trim();
        if !valid_voice_id(id) {
            return Err("invalid voice id".into());
        }
        let Some(def) = voice_by_id(&self.voices(), id) else {
            return Err(format!("voice '{id}' was not found"));
        };
        if !def.custom {
            return Err("built-in voices cannot be deleted".into());
        }
        let folder = def
            .piper
            .as_ref()
            .map(|spec| self.piper_dir.join(&spec.folder))
            .unwrap_or_else(|| self.piper_dir.join("custom").join(id));
        self.piper.lock().await.remove(id);
        tokio::fs::remove_dir_all(&folder)
            .await
            .map_err(|error| format!("cannot remove the voice folder: {error}"))?;
        Ok(json!({ "ok": true, "deleted": id }))
    }

    pub async fn speak(
        &self,
        text: &str,
        voice: Option<&str>,
        lang: Option<&str>,
        rate: Option<i32>,
        format: Option<&str>,
    ) -> Result<Spoken, String> {
        let text = text.trim();
        if text.is_empty() {
            return Err("text is required".into());
        }
        if text.chars().count() > 4_000 {
            return Err("text is too long for one speech request (max 4000 characters)".into());
        }
        let code = normalize_lang(lang.unwrap_or("")).unwrap_or("fa");
        let defs = self.voices();
        let voice = resolve_voice(&defs, voice, code);
        let speed_percent = rate.unwrap_or(100).clamp(50, 200);
        let speed = speed_percent as f32 / 100.0;
        let pcm_out = format.map(|value| value.eq_ignore_ascii_case("pcm")).unwrap_or(false);
        let spoken_text = prepare_speech_text(text, &voice.lang);
        if spoken_text.is_empty() {
            return Err("there is nothing to speak in that text".into());
        }
        let key = format!("{}:{}|{}|{}", voice.id, voice.engine, speed_percent, spoken_text);
        let cache_path = self
            .cache_dir
            .join(format!("{:016x}.wav", fnv1a64(key.as_bytes())));
        if let Ok(bytes) = tokio::fs::read(&cache_path).await {
            if let Some((body, sample_rate)) = wav_pcm_body(&bytes) {
                return Ok(if pcm_out {
                    Spoken { bytes: body, sample_rate, mime: "application/octet-stream" }
                } else {
                    Spoken { bytes, sample_rate, mime: "audio/wav" }
                });
            }
        }
        let spoken_owned = spoken_text.clone();
        let (samples, sample_rate) = if voice.engine == "piper" {
            let engine = self.ensure_piper(&voice).await?;
            let rate = engine
                .lock()
                .map_err(|_| "the voice engine lock was poisoned".to_string())?
                .sample_rate();
            let samples = tokio::task::spawn_blocking(move || -> Result<Vec<f32>, String> {
                let mut guard = engine.lock().map_err(|_| "the voice engine lock was poisoned".to_string())?;
                guard.synthesize(&spoken_owned, speed)
            })
            .await
            .map_err(|error| format!("tts task failed: {error}"))??;
            (samples, rate)
        } else {
            let engine = self.ensure_tts().await?;
            let voice_index = voice.voice_index;
            let samples = tokio::task::spawn_blocking(move || -> Result<Vec<f32>, String> {
                let mut guard = engine.lock().map_err(|_| "the voice engine lock was poisoned".to_string())?;
                guard.synthesize(&spoken_owned, voice_index, speed)
            })
            .await
            .map_err(|error| format!("tts task failed: {error}"))??;
            (samples, crate::tiny_ava::SAMPLE_RATE)
        };
        let pcm = post_process(&samples);
        if pcm.is_empty() {
            return Err("the voice engine returned no audio".into());
        }
        let wav_bytes = encode_wav(&pcm, sample_rate);
        let _ = tokio::fs::create_dir_all(&self.cache_dir).await;
        let _ = tokio::fs::write(&cache_path, &wav_bytes).await;
        if pcm_out {
            Ok(Spoken { bytes: pcm_bytes(&pcm), sample_rate, mime: "application/octet-stream" })
        } else {
            Ok(Spoken { bytes: wav_bytes, sample_rate, mime: "audio/wav" })
        }
    }
}

// ---------------------------------------------------------------------------
// Recognition worker
// ---------------------------------------------------------------------------

enum WorkerCmd {
    Audio(Vec<f32>),
    Finish,
    Reset,
    Stop,
}

/// Fold recognizer events into the transcript protocol the UI speaks:
/// `partial` (live text), `commit` (frozen sentences), `eou` (end-of-turn
/// probability) and `final` (the utterance is complete). Returns true when the
/// utterance finished and the caller must start a fresh session.
fn handle_events(
    events: Vec<tinyasr::Event>,
    committed: &mut String,
    eou_pending: &mut bool,
    silence_ms: f64,
    out: &UnboundedSender<Value>,
) -> bool {
    let mut reset = false;
    for event in events {
        match event {
            tinyasr::Event::Partial { open, tail } => {
                let mut text = committed.clone();
                for piece in [join_words(&open), join_words(&tail)] {
                    if piece.is_empty() {
                        continue;
                    }
                    if !text.is_empty() {
                        text.push(' ');
                    }
                    text.push_str(&piece);
                }
                let _ = out.send(json!({ "type": "partial", "text": text, "final": committed }));
            }
            tinyasr::Event::Commit(words) => {
                let piece = join_words(&words);
                if !piece.is_empty() {
                    if !committed.is_empty() {
                        committed.push(' ');
                    }
                    committed.push_str(&piece);
                }
                let _ = out.send(json!({ "type": "commit", "text": committed }));
                // The end-of-turn head closes a sentence 0.24-0.48 s into a pause;
                // models without the head (the Persian one, for instance) only cut
                // a sentence after 1.6 s of silence. A commit that lands after at
                // least a second of quiet is therefore the end of the utterance.
                if *eou_pending || silence_ms >= 1_000.0 {
                    *eou_pending = false;
                    let text = committed.trim().to_string();
                    if !text.is_empty() {
                        let _ = out.send(json!({ "type": "final", "text": text, "reason": "end_of_turn" }));
                    }
                    reset = true;
                }
            }
            tinyasr::Event::Replace(words) => {
                *committed = join_words(&words);
                let _ = out.send(json!({ "type": "commit", "text": committed }));
            }
            tinyasr::Event::Eou { p, .. } => {
                if p > 0.5 {
                    *eou_pending = true;
                    let _ = out.send(json!({ "type": "eou", "p": p }));
                }
            }
        }
    }
    reset
}

const VOICE_RMS_GATE: f32 = 0.012;

fn rms(samples: &[f32]) -> f32 {
    if samples.is_empty() {
        return 0.0;
    }
    let sum: f32 = samples.iter().map(|value| value * value).sum();
    (sum / samples.len() as f32).sqrt()
}

fn asr_worker(
    models: Arc<tinyasr::Models>,
    lang: String,
    rx: std::sync::mpsc::Receiver<WorkerCmd>,
    out: UnboundedSender<Value>,
) {
    let create = || tinyasr::Session::new(&models, &lang, tinyasr::Options::default());
    let mut session = match create() {
        Ok(session) => session,
        Err(error) => {
            let _ = out.send(json!({ "type": "error", "message": format!("tinyasr session failed: {error}") }));
            return;
        }
    };
    let mut committed = String::new();
    let mut eou_pending = false;
    let mut silence_ms = 0.0f64;
    loop {
        match rx.recv() {
            Ok(WorkerCmd::Audio(samples)) => {
                let duration_ms = samples.len() as f64 / SAMPLE_RATE as f64 * 1000.0;
                if rms(&samples) > VOICE_RMS_GATE {
                    silence_ms = 0.0;
                } else {
                    silence_ms += duration_ms;
                }
                let events = session.push(&samples);
                if handle_events(events, &mut committed, &mut eou_pending, silence_ms, &out) {
                    match create() {
                        Ok(fresh) => session = fresh,
                        Err(error) => {
                            let _ = out.send(json!({ "type": "error", "message": format!("tinyasr session failed: {error}") }));
                            break;
                        }
                    }
                    committed.clear();
                    eou_pending = false;
                    silence_ms = 0.0;
                }
            }
            Ok(WorkerCmd::Finish) => {
                let events = session.finish();
                let finished = handle_events(events, &mut committed, &mut eou_pending, silence_ms, &out);
                if !finished {
                    let text = committed.trim().to_string();
                    let _ = out.send(json!({ "type": "final", "text": text, "reason": "stop" }));
                }
                match create() {
                    Ok(fresh) => session = fresh,
                    Err(error) => {
                        let _ = out.send(json!({ "type": "error", "message": format!("tinyasr session failed: {error}") }));
                        break;
                    }
                }
                committed.clear();
                eou_pending = false;
                silence_ms = 0.0;
            }
            Ok(WorkerCmd::Reset) => {
                match create() {
                    Ok(fresh) => session = fresh,
                    Err(error) => {
                        let _ = out.send(json!({ "type": "error", "message": format!("tinyasr session failed: {error}") }));
                        break;
                    }
                }
                committed.clear();
                eou_pending = false;
                silence_ms = 0.0;
                let _ = out.send(json!({ "type": "reset" }));
            }
            Ok(WorkerCmd::Stop) | Err(_) => break,
        }
    }
}

/// Transcribe a finished recording with the full-context second pass.
pub fn transcribe_blocking(models: &tinyasr::Models, lang: &str, audio: &[f32]) -> Result<String, String> {
    let mut session = tinyasr::Session::new(models, lang, tinyasr::Options::default())?;
    let mut committed = String::new();
    let mut eou_pending = false;
    let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel::<Value>();
    let drain = |rx: &mut tokio::sync::mpsc::UnboundedReceiver<Value>| {
        while rx.try_recv().is_ok() {}
    };
    for chunk in audio.chunks(SAMPLE_RATE as usize) {
        let events = session.push(chunk);
        handle_events(events, &mut committed, &mut eou_pending, 0.0, &tx);
        drain(&mut rx);
    }
    let events = session.finish();
    handle_events(events, &mut committed, &mut eou_pending, 0.0, &tx);
    drain(&mut rx);
    Ok(committed.trim().to_string())
}

pub async fn transcribe(state: &Arc<AppState>, wav: Vec<u8>, lang: Option<&str>) -> Result<Value, String> {
    let started = Instant::now();
    let (samples, rate) = parse_wav(&wav)?;
    let code = normalize_lang(lang.unwrap_or("")).unwrap_or("fa");
    let audio = resample(&samples, rate, SAMPLE_RATE);
    if audio.is_empty() {
        return Ok(json!({ "text": "", "language": code, "engine": "tinyasr", "duration_s": 0.0, "elapsed_s": started.elapsed().as_secs_f64() }));
    }
    let models = state.voice.ensure_lang(code).await?;
    let duration_s = audio.len() as f64 / SAMPLE_RATE as f64;
    let lang_owned = code.to_string();
    let text = tokio::task::spawn_blocking(move || transcribe_blocking(&models, &lang_owned, &audio))
        .await
        .map_err(|error| format!("transcription task failed: {error}"))??;
    Ok(json!({
        "text": text,
        "language": code,
        "engine": "tinyasr",
        "duration_s": duration_s,
        "elapsed_s": started.elapsed().as_secs_f64(),
    }))
}

// ---------------------------------------------------------------------------
// WebSocket transport
// ---------------------------------------------------------------------------

async fn send_json(socket: &mut WebSocket, value: &Value) -> bool {
    match serde_json::to_string(value) {
        Ok(text) => socket.send(Message::Text(text.into())).await.is_ok(),
        Err(_) => true,
    }
}

pub async fn ws_upgrade(ws: WebSocketUpgrade, state: Arc<AppState>, lang: String) -> Response {
    ws.on_upgrade(move |socket| ws_loop(socket, state, lang))
}

async fn ws_loop(mut socket: WebSocket, state: Arc<AppState>, lang: String) {
    let Some(code) = normalize_lang(&lang) else {
        let _ = send_json(&mut socket, &json!({ "type": "error", "message": format!("unsupported voice language: {lang}") })).await;
        let _ = socket.send(Message::Close(None)).await;
        return;
    };
    let _ = send_json(&mut socket, &json!({ "type": "status", "phase": "loading", "lang": code })).await;
    let mut bus_rx = state.bus.subscribe();
    let models = {
        let ensure = state.voice.ensure_lang(code);
        tokio::pin!(ensure);
        loop {
            tokio::select! {
                result = &mut ensure => match result {
                    Ok(models) => break models,
                    Err(error) => {
                        let _ = send_json(&mut socket, &json!({ "type": "error", "message": error })).await;
                        let _ = socket.send(Message::Close(None)).await;
                        return;
                    }
                },
                event = bus_rx.recv() => {
                    if let Ok(event) = event {
                        if event.kind == "voice.model" && event.data.get("lang").and_then(|v| v.as_str()) == Some(code) {
                            let _ = send_json(&mut socket, &json!({
                                "type": "status", "phase": event.data.get("phase"),
                                "lang": code, "percent": event.data.get("percent"),
                                "file": event.data.get("file"),
                            })).await;
                        }
                    }
                }
            }
        }
    };
    let (cmd_tx, cmd_rx) = std::sync::mpsc::channel::<WorkerCmd>();
    let (out_tx, mut out_rx) = tokio::sync::mpsc::unbounded_channel::<Value>();
    let worker_models = models.clone();
    let worker_lang = code.to_string();
    let worker = std::thread::Builder::new()
        .name(format!("arc-voice-{code}"))
        .spawn(move || asr_worker(worker_models, worker_lang, cmd_rx, out_tx));
    if let Err(error) = worker {
        let _ = send_json(&mut socket, &json!({ "type": "error", "message": format!("could not start the speech worker: {error}") })).await;
        return;
    }
    let _ = send_json(&mut socket, &json!({
        "type": "ready", "lang": code, "engine": "tinyasr", "version": tinyasr::version(),
    })).await;
    loop {
        tokio::select! {
            outgoing = out_rx.recv() => match outgoing {
                Some(message) => {
                    if !send_json(&mut socket, &message).await { break; }
                }
                None => break,
            },
            incoming = socket.recv() => match incoming {
                Some(Ok(Message::Binary(bytes))) => {
                    let samples = decode_pcm16(&bytes);
                    if !samples.is_empty() && cmd_tx.send(WorkerCmd::Audio(samples)).is_err() { break; }
                }
                Some(Ok(Message::Text(text))) => {
                    let Ok(message) = serde_json::from_str::<Value>(text.as_str()) else { continue; };
                    match message.get("type").and_then(|v| v.as_str()).unwrap_or("") {
                        "finish" => { let _ = cmd_tx.send(WorkerCmd::Finish); }
                        "reset" => { let _ = cmd_tx.send(WorkerCmd::Reset); }
                        "ping" => { let _ = send_json(&mut socket, &json!({ "type": "pong" })).await; }
                        "stop" => break,
                        _ => {}
                    }
                }
                Some(Ok(Message::Close(_))) | None => break,
                Some(Ok(_)) => {}
                Some(Err(_)) => break,
            }
        }
    }
    let _ = cmd_tx.send(WorkerCmd::Stop);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn languages_normalise_to_the_two_models() {
        assert_eq!(normalize_lang("fa"), Some("fa"));
        assert_eq!(normalize_lang("fa-IR"), Some("fa"));
        assert_eq!(normalize_lang(" FA_ir "), Some("fa"));
        assert_eq!(normalize_lang("en-US"), Some("en"));
        assert_eq!(normalize_lang("English"), Some("en"));
        assert_eq!(normalize_lang(""), None);
        assert_eq!(normalize_lang("de"), None);
    }

    #[test]
    fn voices_default_per_language_and_reject_junk() {
        let voices = builtin_voices();
        assert_eq!(resolve_voice(&voices, None, "fa").id, "fa-arash");
        assert_eq!(resolve_voice(&voices, None, "en").id, "en-maya");
        assert_eq!(resolve_voice(&voices, Some("fa-arash"), "en").id, "fa-arash");
        assert_eq!(resolve_voice(&voices, Some("en-maya"), "fa").id, "en-maya");
        assert_eq!(resolve_voice(&voices, Some("fa-amir"), "en").id, "fa-amir");
        assert_eq!(resolve_voice(&voices, Some("en-ryan"), "fa").id, "en-ryan");
        assert_eq!(resolve_voice(&voices, Some("not a voice!"), "fa").id, "fa-arash");
        assert_eq!(resolve_voice(&voices, Some(""), "en").id, "en-maya");
        assert_eq!(resolve_voice(&voices, Some("../../etc/passwd"), "fa").id, "fa-arash");
        assert_eq!(resolve_voice(&voices, None, "fa").engine, "piper");
        assert_eq!(resolve_voice(&voices, None, "fa").gender, "Male");
        assert_eq!(resolve_voice(&voices, None, "en").voice_index, 3);
        assert_eq!(resolve_voice(&voices, Some("fa-parisa"), "fa").voice_index, 0);
        assert_eq!(resolve_voice(&voices, Some("fa-mana"), "fa").voice_index, 2);
        assert!(voices.iter().any(|v| v.id == "fa-amir" && v.engine == "piper"));
        assert!(voices.iter().any(|v| v.id == "en-ryan" && v.gender == "Male"));
        assert_eq!(slugify("صدای من 2"), "2");
        assert_eq!(slugify("My Cool Voice!"), "my-cool-voice");
    }

    #[test]
    fn custom_voice_metadata_is_loaded_and_validated() {
        let root = std::env::temp_dir().join(format!("arc-voice-test-{}", std::process::id()));
        let folder = root.join("custom").join("fa-my-voice");
        std::fs::create_dir_all(&folder).unwrap();
        std::fs::write(folder.join("fa-my-voice.onnx"), vec![0u8; 2048]).unwrap();
        std::fs::write(folder.join("fa-my-voice.onnx.json"), b"{\"phoneme_id_map\":{\"a\":[1]},\"espeak\":{\"voice\":\"fa\"}}").unwrap();
        let meta = json!({
            "id": "fa-my-voice", "label": "صدای من", "lang": "fa", "gender": "Female",
            "description": "test", "espeak_lang": "fa", "espeak_voice": "fa",
            "onnx": "fa-my-voice.onnx", "config": "fa-my-voice.onnx.json"
        });
        std::fs::write(folder.join("voice.json"), serde_json::to_vec(&meta).unwrap()).unwrap();
        let bad = root.join("custom").join("evil");
        std::fs::create_dir_all(&bad).unwrap();
        std::fs::write(bad.join("voice.json"), b"{\"id\":\"../escape\"}").unwrap();
        let dropped = root.join("custom").join("my-voice");
        std::fs::create_dir_all(&dropped).unwrap();
        std::fs::write(dropped.join("sample.onnx"), vec![0u8; 2048]).unwrap();
        std::fs::write(
            dropped.join("sample.onnx.json"),
            b"{\"phoneme_id_map\":{\"a\":[1]},\"espeak\":{\"voice\":\"fa\"}}",
        )
        .unwrap();
        let found = custom_voices(&root);
        assert_eq!(found.len(), 2);
        assert!(found.iter().any(|v| v.id == "fa-my-voice" && v.label == "صدای من" && v.custom));
        let auto = found.iter().find(|v| v.id == "fa-my-voice-2" || v.id.starts_with("fa-my-voice")).unwrap();
        assert_eq!(auto.piper.as_ref().unwrap().onnx, "sample.onnx");
        assert_eq!(auto.piper.as_ref().unwrap().espeak_voice, "fa");
        assert!(voice_by_id(&found, "fa-my-voice").is_some());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn speech_text_strips_markdown_and_normalises_persian() {
        let text = "## سلام\n- **دنیا** [لینک](https://example.com/a) `کد` ۱۲۳\n```rust\nfn main() {}\n```";
        let spoken = prepare_speech_text(text, "fa");
        assert!(!spoken.contains('*'));
        assert!(!spoken.contains('#'));
        assert!(!spoken.contains("https://"));
        assert!(!spoken.contains("fn main"));
        assert!(spoken.contains("لینک"));
        assert!(spoken.contains("صد و بیست و سه"), "got: {spoken}");
        assert!(!spoken.chars().any(|c| ('۰'..='۹').contains(&c)));

        let mixed = prepare_speech_text("كتاب من ٣ تا است", "fa");
        assert_eq!(mixed, "کتاب من سه تا است");
    }

    #[test]
    fn persian_numbers_spell_out_common_forms() {
        assert_eq!(persian_number_words(0), "صفر");
        assert_eq!(persian_number_words(7), "هفت");
        assert_eq!(persian_number_words(19), "نوزده");
        assert_eq!(persian_number_words(42), "چهل و دو");
        assert_eq!(persian_number_words(123), "صد و بیست و سه");
        assert_eq!(persian_number_words(1403), "یک هزار و چهارصد و سه");
        assert_eq!(persian_number_words(3_400_000), "سه میلیون و چهارصد هزار");
        assert_eq!(spoken_number_run("12:30"), "دوازده و سی");
        assert_eq!(spoken_number_run("3.5"), "سه ممیز پنج");
    }

    #[test]
    fn english_text_keeps_digits_and_drops_syntax() {
        let spoken = prepare_speech_text("**Hello** `world` 42", "en");
        assert_eq!(spoken, "Hello world 42");
    }

    #[test]
    fn post_processing_normalises_peak_and_pads_fades() {
        let samples: Vec<f32> = (0..2205).map(|i| (i as f32 / 2205.0 * std::f32::consts::TAU).sin() * 0.2).collect();
        let pcm = post_process(&samples);
        assert!(!pcm.is_empty());
        let peak = pcm.iter().map(|s| (*s as i32).abs()).max().unwrap_or(0);
        assert!(peak > 25_000 && peak <= 30_200, "peak {peak}");
        assert!(pcm[0].abs() < 200 && pcm[pcm.len() - 1].abs() < 200);
        assert!(post_process(&[]).is_empty());
    }

    #[test]
    fn wav_encoder_round_trips_through_the_parser() {
        let pcm = vec![0i16, 8000, -8000, 16000];
        let wav = encode_wav(&pcm, 22_050);
        let (samples, rate) = parse_wav(&wav).expect("encoded wav parses");
        assert_eq!(rate, 22_050);
        assert_eq!(samples.len(), pcm.len());
        assert!((samples[1] - 8000.0 / 32768.0).abs() < 0.001);
        let (body, body_rate) = wav_pcm_body(&wav).expect("body");
        assert_eq!(body_rate, 22_050);
        assert_eq!(body.len(), pcm.len() * 2);
    }

    fn wav(samples: &[i16], rate: u32, channels: u16) -> Vec<u8> {
        let data_len = samples.len() * 2;
        let mut bytes = Vec::with_capacity(44 + data_len);
        bytes.extend_from_slice(b"RIFF");
        bytes.extend_from_slice(&(36 + data_len as u32).to_le_bytes());
        bytes.extend_from_slice(b"WAVE");
        bytes.extend_from_slice(b"fmt ");
        bytes.extend_from_slice(&16u32.to_le_bytes());
        bytes.extend_from_slice(&1u16.to_le_bytes());
        bytes.extend_from_slice(&channels.to_le_bytes());
        bytes.extend_from_slice(&rate.to_le_bytes());
        bytes.extend_from_slice(&(rate * 2 * channels as u32).to_le_bytes());
        bytes.extend_from_slice(&(2 * channels).to_le_bytes());
        bytes.extend_from_slice(&16u16.to_le_bytes());
        bytes.extend_from_slice(b"data");
        bytes.extend_from_slice(&(data_len as u32).to_le_bytes());
        for sample in samples {
            bytes.extend_from_slice(&sample.to_le_bytes());
        }
        bytes
    }

    #[test]
    fn wav_parser_reads_pcm16_and_mixes_stereo() {
        let mono = wav(&[0, 16384, -16384, 32767], 16_000, 1);
        let (samples, rate) = parse_wav(&mono).expect("mono wav");
        assert_eq!(rate, 16_000);
        assert_eq!(samples.len(), 4);
        assert!((samples[1] - 0.5).abs() < 0.001);
        assert!((samples[2] + 0.5).abs() < 0.001);

        let stereo = wav(&[32767, -32768, 16384, 16384], 48_000, 2);
        let (samples, rate) = parse_wav(&stereo).expect("stereo wav");
        assert_eq!(rate, 48_000);
        assert_eq!(samples.len(), 2);
        assert!(samples[0].abs() < 0.001);
        assert!((samples[1] - 0.5).abs() < 0.001);
    }

    #[test]
    fn wav_parser_rejects_non_wav() {
        assert!(parse_wav(b"not a wav at all, definitely not").is_err());
        assert!(parse_wav(&[]).is_err());
    }

    #[test]
    fn resampler_matches_target_length() {
        let input: Vec<f32> = (0..4800).map(|i| i as f32 / 4800.0).collect();
        let out = resample(&input, 48_000, 16_000);
        assert_eq!(out.len(), 1600);
        assert!(out[0].abs() < 0.001);
        assert!((out[1599] - 0.999).abs() < 0.01);
        assert_eq!(resample(&input, 16_000, 16_000).len(), input.len());
    }

    #[test]
    fn pcm16_frames_decode_to_unit_range() {
        let bytes = [0x00, 0x00, 0x00, 0x40, 0x00, 0xC0];
        let samples = decode_pcm16(&bytes);
        assert_eq!(samples.len(), 3);
        assert_eq!(samples[0], 0.0);
        assert!((samples[1] - 0.5).abs() < 0.001);
        assert!((samples[2] + 0.5).abs() < 0.001);
        assert!(decode_pcm16(&[1]).is_empty());
    }

    #[test]
    fn word_joining_respects_the_join_flag() {
        let word = |text: &str, join: bool| tinyasr::Word { text: text.to_string(), start: 0.0, end: 0.0, join };
        let words = vec![word("سلام", false), word("دنیا", false), word("!", true)];
        assert_eq!(join_words(&words), "سلام دنیا!");
        assert_eq!(join_words(&[]), "");
    }

    #[test]
    fn events_fold_into_partial_commit_and_final() {
        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel::<Value>();
        let word = |text: &str| tinyasr::Word { text: text.to_string(), start: 0.0, end: 0.0, join: false };
        let mut committed = String::new();
        let mut eou_pending = false;

        let reset = handle_events(
            vec![tinyasr::Event::Partial { open: vec![word("سلام")], tail: vec![word("حالت")] }],
            &mut committed,
            &mut eou_pending,
            0.0,
            &tx,
        );
        assert!(!reset);
        let partial = rx.try_recv().expect("partial");
        assert_eq!(partial["type"], "partial");
        assert_eq!(partial["text"], "سلام حالت");

        let reset = handle_events(
            vec![tinyasr::Event::Eou { at: 1.0, p: 0.9 }, tinyasr::Event::Commit(vec![word("سلام"), word("حالت.")])],
            &mut committed,
            &mut eou_pending,
            0.0,
            &tx,
        );
        assert!(reset);
        let eou = rx.try_recv().expect("eou");
        assert_eq!(eou["type"], "eou");
        let commit = rx.try_recv().expect("commit");
        assert_eq!(commit["type"], "commit");
        let final_event = rx.try_recv().expect("final");
        assert_eq!(final_event["type"], "final");
        assert_eq!(final_event["text"], "سلام حالت.");
        assert_eq!(final_event["reason"], "end_of_turn");
    }

    #[test]
    fn low_eou_keeps_the_utterance_open() {
        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel::<Value>();
        let word = |text: &str| tinyasr::Word { text: text.to_string(), start: 0.0, end: 0.0, join: false };
        let mut committed = String::new();
        let mut eou_pending = false;
        let reset = handle_events(
            vec![tinyasr::Event::Eou { at: 1.0, p: 0.2 }, tinyasr::Event::Commit(vec![word("ادامه")])],
            &mut committed,
            &mut eou_pending,
            400.0,
            &tx,
        );
        assert!(!reset);
        assert_eq!(committed, "ادامه");
        let commit = rx.try_recv().expect("commit");
        assert_eq!(commit["type"], "commit");
        assert!(rx.try_recv().is_err());
    }

    #[test]
    fn commit_after_a_long_silence_ends_a_headless_utterance() {
        let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel::<Value>();
        let word = |text: &str| tinyasr::Word { text: text.to_string(), start: 0.0, end: 0.0, join: false };
        let mut committed = String::new();
        let mut eou_pending = false;
        // Models without an end-of-turn head (the Persian one) cut a sentence only
        // after 1.6 s of silence: that commit closes the utterance.
        let reset = handle_events(
            vec![tinyasr::Event::Commit(vec![word("سلام.")])],
            &mut committed,
            &mut eou_pending,
            1_640.0,
            &tx,
        );
        assert!(reset);
        let commit = rx.try_recv().expect("commit");
        assert_eq!(commit["type"], "commit");
        let final_event = rx.try_recv().expect("final");
        assert_eq!(final_event["type"], "final");
        assert_eq!(final_event["text"], "سلام.");
        assert_eq!(final_event["reason"], "end_of_turn");
    }

    #[test]
    fn rms_gate_separates_speech_from_room_noise() {
        assert!(rms(&[0.0; 160]) < VOICE_RMS_GATE);
        assert!(rms(&[0.2; 160]) > VOICE_RMS_GATE);
        assert!(rms(&[0.0, 0.3, -0.3, 0.0]) > VOICE_RMS_GATE);
    }
}
