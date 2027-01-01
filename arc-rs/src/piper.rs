//! Piper VITS voice for Persian — a clean, natural male voice (Ganji) from the
//! piper-voices collection, phonemized by the pure-Rust eSpeak NG port with the
//! Persian dictionary compiled into the binary.

use ort::session::Session;
use ort::value::Tensor;
use serde_json::Value;
use std::collections::HashMap;
use std::path::Path;

pub const SAMPLE_RATE: u32 = 22_050;

pub struct Piper {
    session: Session,
    id_map: HashMap<char, Vec<i64>>,
    sample_rate: u32,
    noise_scale: f32,
    length_scale: f32,
    noise_w: f32,
    engine: espeak_ng::EspeakNg,
}

impl Piper {
    /// Load one Piper voice from its `.onnx` model and `.onnx.json` config.
    /// `espeak_lang` selects the bundled eSpeak data (`fa`, `en`, …) and
    /// `espeak_voice` is the voice name recorded in the config (`fa`, `en-us`, …).
    pub fn load(
        model_path: &Path,
        config_path: &Path,
        espeak_lang: &str,
        espeak_voice: &str,
        data_dir: &Path,
    ) -> Result<Self, String> {
        std::fs::create_dir_all(data_dir)
            .map_err(|error| format!("cannot create {}: {error}", data_dir.display()))?;
        espeak_ng::install_bundled_language(data_dir, espeak_lang)
            .map_err(|error| format!("could not install the eSpeak '{espeak_lang}' data: {error}"))?;
        let engine = espeak_ng::EspeakNg::with_data_dir(espeak_voice, data_dir)
            .map_err(|error| format!("eSpeak NG could not start ({espeak_voice}): {error}"))?;
        let session = Session::builder()
            .map_err(|error| format!("onnx runtime builder failed: {error}"))?
            .commit_from_file(model_path)
            .map_err(|error| format!("could not load {}: {error}", model_path.display()))?;
        let config_text = std::fs::read_to_string(config_path)
            .map_err(|error| format!("could not read {}: {error}", config_path.display()))?;
        let config: Value = serde_json::from_str(&config_text)
            .map_err(|error| format!("invalid piper config: {error}"))?;
        let mut id_map: HashMap<char, Vec<i64>> = HashMap::new();
        if let Some(map) = config.get("phoneme_id_map").and_then(|value| value.as_object()) {
            for (key, ids) in map {
                let mut chars = key.chars();
                if let (Some(ch), None) = (chars.next(), chars.next()) {
                    let list: Vec<i64> = ids
                        .as_array()
                        .map(|items| items.iter().filter_map(|item| item.as_i64()).collect())
                        .unwrap_or_default();
                    if !list.is_empty() {
                        id_map.insert(ch, list);
                    }
                }
            }
        }
        if id_map.is_empty() {
            return Err("the piper config has no phoneme table".into());
        }
        let number = |key: &str, default: f32| -> f32 {
            config
                .get("inference")
                .and_then(|value| value.get(key))
                .and_then(|value| value.as_f64())
                .map(|value| value as f32)
                .unwrap_or(default)
        };
        let sample_rate = config
            .get("audio")
            .and_then(|value| value.get("sample_rate"))
            .and_then(|value| value.as_u64())
            .map(|value| value as u32)
            .unwrap_or(SAMPLE_RATE);
        Ok(Self {
            session,
            id_map,
            sample_rate,
            noise_scale: number("noise_scale", 0.667),
            length_scale: number("length_scale", 1.0),
            noise_w: number("noise_w", 0.8),
            engine,
        })
    }

    pub fn sample_rate(&self) -> u32 {
        self.sample_rate
    }

    fn phoneme_ids(&self, ipa: &str) -> Vec<i64> {
        let bos = self.id_map.get(&'^').cloned().unwrap_or_else(|| vec![1]);
        let pad = self.id_map.get(&'_').cloned().unwrap_or_else(|| vec![0]);
        let eos = self.id_map.get(&'$').cloned().unwrap_or_else(|| vec![2]);
        let mut ids = Vec::with_capacity(ipa.len() * 3 + 8);
        ids.extend_from_slice(&bos);
        ids.extend_from_slice(&pad);
        for ch in ipa.chars() {
            if let Some(found) = self.id_map.get(&ch) {
                ids.extend_from_slice(found);
                ids.extend_from_slice(&pad);
            }
        }
        ids.extend_from_slice(&eos);
        ids
    }

    pub fn synthesize(&mut self, text: &str, speed: f32) -> Result<Vec<f32>, String> {
        let sentences = crate::tiny_ava::split_sentences(text);
        let gap = (self.sample_rate as f32 * 0.12) as usize;
        let speed = speed.clamp(0.5, 2.0);
        let mut waves: Vec<Vec<f32>> = Vec::new();
        for sentence in sentences {
            let ipa = self
                .engine
                .text_to_phonemes_phonemizer(&sentence)
                .map_err(|error| format!("eSpeak NG could not phonemize: {error}"))?;
            let ids = self.phoneme_ids(&ipa);
            if ids.len() <= 6 {
                continue;
            }
            let len = ids.len();
            let input = Tensor::<i64>::from_array(([1usize, len], ids.into_boxed_slice()))
                .map_err(|error| format!("phoneme tensor failed: {error}"))?;
            let lengths = Tensor::<i64>::from_array(([1usize], vec![len as i64].into_boxed_slice()))
                .map_err(|error| format!("length tensor failed: {error}"))?;
            let scales = Tensor::<f32>::from_array((
                [3usize],
                vec![self.noise_scale, self.length_scale / speed, self.noise_w].into_boxed_slice(),
            ))
            .map_err(|error| format!("scale tensor failed: {error}"))?;
            let outputs = self
                .session
                .run(ort::inputs![
                    "input" => input,
                    "input_lengths" => lengths,
                    "scales" => scales,
                ])
                .map_err(|error| format!("piper synthesis failed: {error}"))?;
            let (_, audio) = outputs["output"]
                .try_extract_tensor::<f32>()
                .map_err(|error| format!("could not read piper audio: {error}"))?;
            let wave = audio.to_vec();
            if !wave.is_empty() {
                waves.push(wave);
            }
        }
        if waves.is_empty() {
            return Err("piper returned no audio".into());
        }
        let mut out = Vec::new();
        for (index, wave) in waves.into_iter().enumerate() {
            if index > 0 {
                out.extend(std::iter::repeat(0.0f32).take(gap));
            }
            out.extend(wave);
        }
        Ok(out)
    }
}
