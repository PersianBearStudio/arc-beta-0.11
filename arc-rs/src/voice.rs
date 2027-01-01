//! Voice chat: on-device speech recognition with TinyASR (INT4 Zipformer,
//! streaming + end-of-turn detection) and neural text-to-speech over the
//! Microsoft Edge read-aloud voices.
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
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::io::AsyncWriteExt;
use tokio::sync::{mpsc::UnboundedSender, Mutex as AsyncMutex};

pub const SAMPLE_RATE: u32 = 16_000;
pub const MODEL_BASE: &str = "https://huggingface.co/TelegramMessenger/TinyASR/resolve/main/models/";

/// Curated Edge read-aloud voices. The first entry of each language is the
/// default; the UI offers the rest as a picker.
pub const TTS_VOICES: &[(&str, &str, &str, &str)] = &[
    ("fa-IR-DilaraNeural", "دلارا", "fa", "Female"),
    ("fa-IR-FaridNeural", "فرید", "fa", "Male"),
    ("en-US-AvaNeural", "Ava", "en", "Female"),
    ("en-US-AndrewNeural", "Andrew", "en", "Male"),
    ("en-US-EmmaNeural", "Emma", "en", "Female"),
    ("en-US-BrianNeural", "Brian", "en", "Male"),
];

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

pub fn resolve_voice(voice: Option<&str>, lang: &str) -> String {
    if let Some(name) = voice {
        let name = name.trim();
        if is_valid_voice(name) {
            return name.to_string();
        }
    }
    match lang {
        "en" => "en-US-AvaNeural".to_string(),
        _ => "fa-IR-DilaraNeural".to_string(),
    }
}

fn is_valid_voice(name: &str) -> bool {
    if name.is_empty() || name.len() > 64 {
        return false;
    }
    if !name.ends_with("Neural") {
        return false;
    }
    if !name.chars().all(|c| c.is_ascii_alphanumeric() || c == '-') {
        return false;
    }
    name.split('-')
        .next()
        .map(|locale| locale.len() == 2 && locale.chars().all(|c| c.is_ascii_alphabetic()))
        .unwrap_or(false)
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
// Engine
// ---------------------------------------------------------------------------

pub struct VoiceEngine {
    dir: PathBuf,
    cache_dir: PathBuf,
    bus: Arc<EventBus>,
    http: reqwest::Client,
    lock: AsyncMutex<()>,
    models: AsyncMutex<HashMap<String, Arc<tinyasr::Models>>>,
    progress: Mutex<HashMap<String, Value>>,
}

impl VoiceEngine {
    pub fn new(root: &Path, bus: Arc<EventBus>, http: reqwest::Client) -> Self {
        let data = root.join("data");
        Self {
            dir: data.join("models").join("tinyasr"),
            cache_dir: data.join("cache").join("tts"),
            bus,
            http,
            lock: AsyncMutex::new(()),
            models: AsyncMutex::new(HashMap::new()),
            progress: Mutex::new(HashMap::new()),
        }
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
        let voices: Vec<Value> = TTS_VOICES
            .iter()
            .map(|(id, label, lang, gender)| json!({ "id": id, "name": id, "label": label, "lang": lang, "gender": gender }))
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
            "tts": { "engine": "msedge-tts", "ready": true, "local": false, "voices": voices },
        })
    }

    pub async fn speak(
        &self,
        text: &str,
        voice: Option<&str>,
        lang: Option<&str>,
        rate: Option<i32>,
        format: Option<&str>,
    ) -> Result<Vec<u8>, String> {
        let text = text.trim();
        if text.is_empty() {
            return Err("text is required".into());
        }
        if text.chars().count() > 4_000 {
            return Err("text is too long for one speech request (max 4000 characters)".into());
        }
        let code = normalize_lang(lang.unwrap_or("")).unwrap_or("fa");
        let voice_name = resolve_voice(voice, code);
        let rate = rate.unwrap_or(0).clamp(-50, 100);
        let (audio_format, extension) = match format.unwrap_or("mp3").trim().to_lowercase().as_str() {
            "wav" | "pcm" => ("riff-24khz-16bit-mono-pcm", "wav"),
            _ => ("audio-24khz-48kbitrate-mono-mp3", "mp3"),
        };
        let key = format!("{voice_name}|{rate}|{audio_format}|{text}");
        let path = self.cache_dir.join(format!("{:016x}.{extension}", fnv1a64(key.as_bytes())));
        if let Ok(bytes) = tokio::fs::read(&path).await {
            if bytes.len() > 512 {
                return Ok(bytes);
            }
        }
        let text_owned = text.to_string();
        let voice_owned = voice_name.clone();
        let audio_format_owned = audio_format.to_string();
        let bytes = tokio::task::spawn_blocking(move || -> Result<Vec<u8>, String> {
            let mut client = msedge_tts::tts::client::connect().map_err(|error| format!("edge tts connect failed: {error}"))?;
            let config = msedge_tts::tts::SpeechConfig {
                voice_name: voice_owned,
                audio_format: audio_format_owned,
                pitch: 0,
                rate,
                volume: 0,
            };
            let audio = client
                .synthesize(&text_owned, &config)
                .map_err(|error| format!("edge tts synthesis failed: {error}"))?;
            if audio.audio_bytes.is_empty() {
                return Err("edge tts returned no audio".into());
            }
            Ok(audio.audio_bytes)
        })
        .await
        .map_err(|error| format!("tts task failed: {error}"))??;
        let _ = tokio::fs::create_dir_all(&self.cache_dir).await;
        let _ = tokio::fs::write(&path, &bytes).await;
        Ok(bytes)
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
        assert_eq!(resolve_voice(None, "fa"), "fa-IR-DilaraNeural");
        assert_eq!(resolve_voice(None, "en"), "en-US-AvaNeural");
        assert_eq!(resolve_voice(Some("fa-IR-FaridNeural"), "fa"), "fa-IR-FaridNeural");
        assert_eq!(resolve_voice(Some("en-US-EmmaNeural"), "fa"), "en-US-EmmaNeural");
        assert_eq!(resolve_voice(Some("not a voice!"), "fa"), "fa-IR-DilaraNeural");
        assert_eq!(resolve_voice(Some(""), "en"), "en-US-AvaNeural");
        assert_eq!(resolve_voice(Some("../../etc/passwd"), "fa"), "fa-IR-DilaraNeural");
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
