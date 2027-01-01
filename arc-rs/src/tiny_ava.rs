//! tiny-ava v2 — an 8.2M-parameter bilingual (Persian + English) neural voice.
//!
//! Port of the reference pipeline in `mallahyari/tiny-ava` (`demo/worker.js`):
//! text normalisation, Persian neural G2P (a tiny ByT5 encoder/decoder pair,
//! int8 ONNX) or an English lexicon, phoneme assembly with stress levels, and
//! one unified VITS-style ONNX model that renders 24 kHz audio for four voices
//! (Parisa, voa_man, Mana, Maya) 34–81× faster than real time on CPU.

use ort::session::Session;
use ort::value::Tensor;
use std::collections::HashMap;
use std::path::Path;

pub const SAMPLE_RATE: u32 = 24_000;
const PEAK: f32 = 0.99;
const SENTENCE_GAP_S: f32 = 0.10;

/// Model files (path inside the model directory, remote name, size in MB).
pub const MODEL_FILES: &[(&str, &str, &str, u32)] = &[
    ("tiny-ava-v2.onnx", "tiny-ava-v2.onnx", "tiny-ava-v2.onnx", 35),
    ("g2p_encoder.onnx", "g2p/g2p_encoder.onnx", "g2p_encoder.onnx", 4),
    ("g2p_decoder.onnx", "g2p/g2p_decoder.onnx", "g2p_decoder.onnx", 6),
    ("lexicon_en.tsv", "lexicon_en.tsv", "lexicon_en.tsv", 4),
];

/// The exact 84-symbol unified FA + EN table of tiny-ava v2.
pub const SYMBOLS: [&str; 84] = [
    "<pad>", "<bos>", "<eos>", "<sp>", "<unk>",
    ",", ".", "?", "!", ";", ":", "\"", "'", "(", ")", "—", "…",
    "p", "b", "t", "d", "k", "ɡ", "f", "v", "θ", "ð", "s", "z", "ʃ", "ʒ", "h",
    "m", "n", "ŋ", "l", "ɹ", "j", "w", "tʃ", "dʒ", "ɾ", "ʔ", "q", "x", "r",
    "ə", "ɐ", "ɚ", "ᵻ", "ɪ", "i", "iː", "ɛ", "æ", "ʌ", "ɑː", "ɔ", "ɔː", "ʊ", "uː", "ɜː",
    "eɪ", "aɪ", "ɔɪ", "oʊ", "aʊ", "iə", "oː",
    "ɑːɹ", "ɔːɹ", "oːɹ", "ɪɹ", "ɛɹ", "ʊɹ", "aɪɚ", "aɪə", "əl", "n̩",
    "a", "e", "o", "u", "ɑ",
];
const BOS: &str = "<bos>";
const EOS: &str = "<eos>";
const SP: &str = "<sp>";
const UNK: &str = "<unk>";
const PHONE_START: usize = 17;
const VOWEL_START: usize = 46;

fn symbol_id(symbol: &str) -> Option<i64> {
    SYMBOLS.iter().position(|item| *item == symbol).map(|index| index as i64)
}

fn is_phone(symbol: &str) -> bool {
    SYMBOLS[PHONE_START..].contains(&symbol)
}

fn is_vowel(symbol: &str) -> bool {
    SYMBOLS[VOWEL_START..].contains(&symbol)
}

fn repr1_to_ipa(ch: char) -> Option<&'static str> {
    Some(match ch {
        'a' => "a",
        'A' => "ɑ",
        'e' => "e",
        'o' => "o",
        'i' => "i",
        'u' => "u",
        'p' => "p",
        'b' => "b",
        't' => "t",
        'd' => "d",
        'k' => "k",
        'g' => "ɡ",
        'q' => "q",
        '?' => "ʔ",
        'f' => "f",
        'v' => "v",
        's' => "s",
        'z' => "z",
        'S' => "ʃ",
        'Z' => "ʒ",
        ';' => "ʒ",
        'x' => "x",
        'h' => "h",
        'C' => "tʃ",
        'j' => "dʒ",
        'm' => "m",
        'n' => "n",
        'l' => "l",
        'r' => "r",
        'y' => "j",
        _ => return None,
    })
}

fn english_letter(name: char) -> &'static str {
    match name {
        'a' => "ˈeɪ",
        'b' => "b ˈiː",
        'c' => "s ˈiː",
        'd' => "d ˈiː",
        'e' => "ˈiː",
        'f' => "ˈɛ f",
        'g' => "dʒ ˈiː",
        'h' => "ˈeɪ tʃ",
        'i' => "ˈaɪ",
        'j' => "dʒ ˈeɪ",
        'k' => "k ˈeɪ",
        'l' => "ˈɛ l",
        'm' => "ˈɛ m",
        'n' => "ˈɛ n",
        'o' => "ˈoʊ",
        'p' => "p ˈiː",
        'q' => "k j ˈuː",
        'r' => "ˈɑːɹ",
        's' => "ˈɛ s",
        't' => "t ˈiː",
        'u' => "j ˈuː",
        'v' => "v ˈiː",
        'w' => "d ˈʌ b əl j uː",
        'x' => "ˈɛ k s",
        'y' => "w ˈaɪ",
        'z' => "z ˈiː",
        _ => "",
    }
}

type Word = Vec<(&'static str, i64)>;

pub struct TinyAva {
    tts: Session,
    g2p_enc: Session,
    g2p_dec: Session,
    lexicon: HashMap<String, String>,
}

impl TinyAva {
    pub fn load(dir: &Path) -> Result<Self, String> {
        let session = |name: &str| -> Result<Session, String> {
            let path = dir.join(name);
            Session::builder()
                .map_err(|error| format!("onnx runtime builder failed: {error}"))?
                .commit_from_file(&path)
                .map_err(|error| format!("could not load {}: {error}", path.display()))
        };
        let tts = session("tiny-ava-v2.onnx")?;
        let g2p_enc = session("g2p_encoder.onnx")?;
        let g2p_dec = session("g2p_decoder.onnx")?;
        let mut lexicon = HashMap::new();
        let lex_path = dir.join("lexicon_en.tsv");
        let text = std::fs::read_to_string(&lex_path)
            .map_err(|error| format!("could not read {}: {error}", lex_path.display()))?;
        for line in text.lines() {
            if let Some((word, phones)) = line.split_once('\t') {
                lexicon.insert(word.to_string(), phones.trim().to_string());
            }
        }
        if lexicon.is_empty() {
            return Err("the English lexicon is empty".into());
        }
        Ok(Self { tts, g2p_enc, g2p_dec, lexicon })
    }

    /// Render text with a voice index (0 Parisa, 1 voa_man, 2 Mana, 3 Maya) at `speed`×.
    pub fn synthesize(&mut self, text: &str, voice: i64, speed: f32) -> Result<Vec<f32>, String> {
        let sentences = split_sentences(text);
        let gap = (SAMPLE_RATE as f32 * SENTENCE_GAP_S).round() as usize;
        let mut waves: Vec<Vec<f32>> = Vec::new();
        for sentence in sentences {
            let Some((syms, stress)) = self.phonemize_sentence(&sentence)? else {
                continue;
            };
            let ids: Vec<i64> = syms.iter().map(|symbol| symbol_id(symbol).unwrap_or(4)).collect();
            let wave = self.render(&ids, &stress, voice, speed)?;
            if !wave.is_empty() {
                waves.push(wave);
            }
        }
        if waves.is_empty() {
            return Err("nothing pronounceable was found in that text".into());
        }
        let total: usize = waves.iter().map(|wave| wave.len()).sum::<usize>() + gap * (waves.len() - 1);
        let mut audio = Vec::with_capacity(total);
        for (index, wave) in waves.into_iter().enumerate() {
            if index > 0 {
                audio.extend(std::iter::repeat_n(0.0f32, gap));
            }
            audio.extend(wave);
        }
        Ok(audio)
    }

    fn render(&mut self, ids: &[i64], stress: &[i64], voice: i64, speed: f32) -> Result<Vec<f32>, String> {
        let len = ids.len();
        let tokens = Tensor::<i64>::from_array(([1usize, len], ids.to_vec().into_boxed_slice()))
            .map_err(|error| format!("token tensor failed: {error}"))?;
        let stress_t = Tensor::<i64>::from_array(([1usize, len], stress.to_vec().into_boxed_slice()))
            .map_err(|error| format!("stress tensor failed: {error}"))?;
        let voice_t = Tensor::<i64>::from_array(([1usize], vec![voice].into_boxed_slice()))
            .map_err(|error| format!("voice tensor failed: {error}"))?;
        let speed_t = Tensor::<f32>::from_array(([1usize], vec![speed].into_boxed_slice()))
            .map_err(|error| format!("speed tensor failed: {error}"))?;
        let pitch_t = Tensor::<f32>::from_array(([1usize], vec![0.0f32].into_boxed_slice()))
            .map_err(|error| format!("pitch tensor failed: {error}"))?;
        let range_t = Tensor::<f32>::from_array(([1usize], vec![1.05f32].into_boxed_slice()))
            .map_err(|error| format!("pitch range tensor failed: {error}"))?;
        let outputs = self
            .tts
            .run(ort::inputs![
                "tokens" => tokens,
                "stress" => stress_t,
                "voice" => voice_t,
                "speed" => speed_t,
                "pitch_shift" => pitch_t,
                "pitch_range" => range_t,
            ])
            .map_err(|error| format!("tiny-ava synthesis failed: {error}"))?;
        let (_, audio) = outputs["audio"]
            .try_extract_tensor::<f32>()
            .map_err(|error| format!("could not read tiny-ava audio: {error}"))?;
        let mut wave = audio.to_vec();
        limit_peak(&mut wave);
        Ok(wave)
    }

    fn run_fa_g2p(&mut self, clause: &str) -> Result<String, String> {
        let mut ids: Vec<i64> = clause.as_bytes().iter().map(|byte| *byte as i64 + 3).collect();
        ids.push(1);
        let src_len = ids.len();
        let input_t = Tensor::<i64>::from_array(([1usize, src_len], ids.into_boxed_slice()))
            .map_err(|error| format!("g2p input tensor failed: {error}"))?;
        let mask_t = Tensor::<i64>::from_array(([1usize, src_len], vec![1i64; src_len].into_boxed_slice()))
            .map_err(|error| format!("g2p mask tensor failed: {error}"))?;
        let enc = self
            .g2p_enc
            .run(ort::inputs!["input_ids" => input_t, "attention_mask" => &mask_t])
            .map_err(|error| format!("persian g2p encoder failed: {error}"))?;
        let hidden = &enc["encoder_hidden_states"];
        let mut decoded: Vec<i64> = vec![0];
        for _ in 0..256 {
            let len = decoded.len();
            let decoder_t = Tensor::<i64>::from_array(([1usize, len], decoded.clone().into_boxed_slice()))
                .map_err(|error| format!("g2p decoder tensor failed: {error}"))?;
            let out = self
                .g2p_dec
                .run(ort::inputs![
                    "decoder_input_ids" => decoder_t,
                    "encoder_hidden_states" => hidden,
                    "encoder_attention_mask" => &mask_t,
                ])
                .map_err(|error| format!("persian g2p decoder failed: {error}"))?;
            let (shape, logits) = out["logits"]
                .try_extract_tensor::<f32>()
                .map_err(|error| format!("could not read g2p logits: {error}"))?;
            let vocab = shape[2] as usize;
            let offset = (len - 1) * vocab;
            let mut best_id = 0i64;
            let mut best_value = f32::NEG_INFINITY;
            for index in 0..vocab {
                let value = logits[offset + index];
                if value > best_value {
                    best_value = value;
                    best_id = index as i64;
                }
            }
            if best_id == 1 {
                break;
            }
            decoded.push(best_id);
        }
        let bytes: Vec<u8> = decoded[1..]
            .iter()
            .filter(|id| (3..=258).contains(*id))
            .map(|id| (*id - 3) as u8)
            .collect();
        Ok(String::from_utf8_lossy(&bytes).trim().to_string())
    }

    fn phonemize_sentence(&mut self, sentence: &str) -> Result<Option<(Vec<&'static str>, Vec<i64>)>, String> {
        let normalized = normalize_text(&ensure_mark(sentence));
        let chunks = split_punct_chunks(&normalized);
        let mut syms: Vec<&'static str> = vec![BOS];
        let mut stress: Vec<i64> = vec![0];
        for (is_punct, value) in chunks {
            if is_punct {
                if let Some(symbol) = SYMBOLS.iter().find(|item| **item == value).copied() {
                    if syms.last() != Some(&symbol) {
                        syms.push(symbol);
                        stress.push(0);
                    }
                }
                continue;
            }
            for (lang, span) in split_lang_spans(&value) {
                let words: Vec<Word> = if lang == "fa" {
                    let repr = self.run_fa_g2p(&span)?;
                    repr1_to_words(&repr)
                } else {
                    english_to_words(&span, &self.lexicon)
                };
                for word in words {
                    let prev = *syms.last().unwrap_or(&BOS);
                    if is_phone(prev) || prev == UNK {
                        syms.push(SP);
                        stress.push(0);
                    }
                    for (phone, level) in word {
                        if is_phone(phone) {
                            syms.push(phone);
                            stress.push(level);
                        } else {
                            syms.push(UNK);
                            stress.push(0);
                        }
                    }
                }
            }
        }
        syms.push(EOS);
        stress.push(0);
        if !syms.iter().any(|symbol| is_phone(symbol)) {
            return Ok(None);
        }
        Ok(Some((syms, stress)))
    }
}

fn limit_peak(wave: &mut [f32]) {
    let peak = wave.iter().fold(0.0f32, |max, value| max.max(value.abs()));
    if peak <= PEAK || peak == 0.0 {
        return;
    }
    let scale = PEAK / peak;
    for value in wave.iter_mut() {
        *value *= scale;
    }
}

fn normalize_text(text: &str) -> String {
    let mut mapped = String::with_capacity(text.len());
    for ch in text.chars() {
        let out = match ch {
            '\u{064a}' | '\u{0649}' => 'ی',
            '\u{0643}' => 'ک',
            '\u{0629}' | '\u{06c0}' => 'ه',
            '\u{0623}' | '\u{0625}' | '\u{0671}' => 'ا',
            '\u{0640}' | '\u{200b}' | '\u{200d}' | '\u{feff}' => continue,
            '\u{00a0}' => ' ',
            '،' => ',',
            '؟' => '?',
            '؛' => ';',
            '«' | '»' => '"',
            '‘' | '’' => '\'',
            '“' | '”' => '"',
            '–' | '―' => '—',
            '\u{064b}'..='\u{064d}' | '\u{0652}'..='\u{065f}' | '\u{0670}' => continue,
            other => other,
        };
        mapped.push(out);
    }
    let chars: Vec<char> = mapped.chars().collect();
    let mut dotted = String::with_capacity(mapped.len());
    let mut index = 0usize;
    while index < chars.len() {
        if chars[index] == '.' {
            let start = index;
            while index < chars.len() && chars[index] == '.' {
                index += 1;
            }
            if index - start >= 3 {
                dotted.push('…');
            } else {
                for _ in start..index {
                    dotted.push('.');
                }
            }
        } else if chars[index] == '-' {
            let start = index;
            while index < chars.len() && chars[index] == '-' {
                index += 1;
            }
            if index - start >= 2 {
                dotted.push('—');
            } else {
                dotted.push('-');
            }
        } else {
            dotted.push(chars[index]);
            index += 1;
        }
    }
    let mut out = dotted.replace(" - ", "—");
    while out.contains("\u{200c}\u{200c}") {
        out = out.replace("\u{200c}\u{200c}", "\u{200c}");
    }
    while out.contains(" \u{200c}") {
        out = out.replace(" \u{200c}", "\u{200c}");
    }
    while out.contains("\u{200c} ") {
        out = out.replace("\u{200c} ", "\u{200c}");
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

pub(crate) fn split_sentences(text: &str) -> Vec<String> {
    let cleaned = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if cleaned.is_empty() {
        return Vec::new();
    }
    let chars: Vec<char> = cleaned.chars().collect();
    let mut raw: Vec<String> = Vec::new();
    let mut start = 0usize;
    let mut index = 0usize;
    while index < chars.len() {
        if matches!(chars[index], '.' | '!' | '؟' | '?' | '…') {
            let mut end = index + 1;
            while end < chars.len() && matches!(chars[end], '"' | '\'' | ')' | ']' | '»') {
                end += 1;
            }
            if end >= chars.len() || chars[end].is_whitespace() {
                let piece: String = chars[start..end].iter().collect();
                let piece = piece.trim().to_string();
                if piece.chars().any(|ch| ch.is_alphanumeric()) {
                    raw.push(piece);
                }
                start = end;
                index = end;
                continue;
            }
        }
        index += 1;
    }
    if start < chars.len() {
        let piece: String = chars[start..].iter().collect();
        let piece = piece.trim().to_string();
        if piece.chars().any(|ch| ch.is_alphanumeric()) {
            raw.push(piece);
        }
    }
    let mut out = Vec::new();
    for sentence in raw {
        if sentence.chars().count() <= 95 {
            out.push(sentence);
            continue;
        }
        let chars: Vec<char> = sentence.chars().collect();
        let mut clauses: Vec<String> = Vec::new();
        let mut start = 0usize;
        for index in 0..chars.len() {
            if matches!(chars[index], '،' | ',' | '؛' | ';' | ':' | '—') {
                let end = index + 1;
                if end < chars.len() && chars[end].is_whitespace() {
                    let piece: String = chars[start..end].iter().collect();
                    let piece = piece.trim().to_string();
                    if piece.chars().any(|ch| ch.is_alphanumeric()) {
                        clauses.push(piece);
                    }
                    start = end;
                }
            }
        }
        if start < chars.len() {
            let piece: String = chars[start..].iter().collect();
            let piece = piece.trim().to_string();
            if piece.chars().any(|ch| ch.is_alphanumeric()) {
                clauses.push(piece);
            }
        }
        if clauses.len() > 1 {
            out.extend(clauses);
        } else {
            out.push(sentence);
        }
    }
    out
}

fn ensure_mark(text: &str) -> String {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return String::new();
    }
    match trimmed.chars().last() {
        Some(ch) if ".!؟?…،,;؛:".contains(ch) => trimmed.to_string(),
        _ => format!("{trimmed}."),
    }
}

const PUNCTUATION: [char; 12] = [',', '.', '?', '!', ';', ':', '"', '\'', '(', ')', '—', '…'];

fn split_punct_chunks(text: &str) -> Vec<(bool, String)> {
    let chars: Vec<char> = text.chars().collect();
    let mut pieces: Vec<(bool, String)> = Vec::new();
    let mut start = 0usize;
    let mut index = 0usize;
    while index < chars.len() {
        let ch = chars[index];
        if !PUNCTUATION.contains(&ch) {
            index += 1;
            continue;
        }
        let prev = if index > 0 { chars[index - 1] } else { '\0' };
        let next = if index + 1 < chars.len() { chars[index + 1] } else { '\0' };
        if ch == '\'' && prev.is_ascii_alphanumeric() && next.is_ascii_alphanumeric() {
            index += 1;
            continue;
        }
        if matches!(ch, '.' | ',' | ':') && prev.is_ascii_digit() && next.is_ascii_digit() {
            index += 1;
            continue;
        }
        let segment: String = chars[start..index].iter().collect();
        let segment = segment.trim().to_string();
        if !segment.is_empty() {
            pieces.push((false, segment));
        }
        pieces.push((true, ch.to_string()));
        start = index + 1;
        index += 1;
    }
    if start < chars.len() {
        let tail: String = chars[start..].iter().collect();
        let tail = tail.trim().to_string();
        if !tail.is_empty() {
            pieces.push((false, tail));
        }
    }
    pieces
}

fn has_fa(text: &str) -> bool {
    text.chars().any(|ch| ('\u{0600}'..='\u{06ff}').contains(&ch))
}

fn has_en(text: &str) -> bool {
    text.chars().any(|ch| ch.is_ascii_alphabetic())
}

fn split_lang_spans(piece: &str) -> Vec<(&'static str, String)> {
    let fa = has_fa(piece);
    let en = has_en(piece);
    if fa && !en {
        return vec![("fa", piece.to_string())];
    }
    if en && !fa {
        return vec![("en", piece.to_string())];
    }
    if !fa && !en {
        return vec![("fa", piece.to_string())];
    }
    let mut spans: Vec<(&'static str, String)> = Vec::new();
    let mut current: Option<&'static str> = None;
    let mut buffer: Vec<&str> = Vec::new();
    for token in piece.split_whitespace() {
        let lang = if has_fa(token) {
            "fa"
        } else if has_en(token) {
            "en"
        } else {
            current.unwrap_or("fa")
        };
        if let Some(active) = current {
            if lang != active {
                spans.push((active, buffer.join(" ")));
                buffer.clear();
            }
        }
        current = Some(lang);
        buffer.push(token);
    }
    if let Some(active) = current {
        if !buffer.is_empty() {
            spans.push((active, buffer.join(" ")));
        }
    }
    spans
}

fn repr1_to_words(repr1: &str) -> Vec<Word> {
    let mut words: Vec<Word> = Vec::new();
    for raw in repr1.trim().split_whitespace() {
        if raw.is_empty() {
            continue;
        }
        let (stem_raw, ezafe) = if let Some(stem) = raw.strip_suffix("-ye") {
            (stem, "ye")
        } else if let Some(stem) = raw.strip_suffix("-e") {
            (stem, "e")
        } else {
            (raw, "")
        };
        let mut stem: String = stem_raw.chars().filter(|ch| *ch != '-').collect();
        let chars: Vec<char> = stem.chars().collect();
        if chars.len() >= 2 && chars[0] == '?' && "aAeoiu".contains(chars[1]) {
            stem = chars[1..].iter().collect();
        }
        let chars: Vec<char> = stem.chars().collect();
        let mut phones: Word = Vec::new();
        let mut index = 0usize;
        while index < chars.len() {
            if index + 1 < chars.len() && chars[index] == 'z' && chars[index + 1] == 'h' {
                phones.push(("ʒ", 0));
                index += 2;
                continue;
            }
            if let Some(ipa) = repr1_to_ipa(chars[index]) {
                phones.push((ipa, 0));
            }
            index += 1;
        }
        if let Some(last_vowel) = phones.iter().rposition(|(phone, _)| is_vowel(phone)) {
            phones[last_vowel].1 = 1;
        }
        if !ezafe.is_empty() {
            for ch in ezafe.chars() {
                if let Some(ipa) = repr1_to_ipa(ch) {
                    let level = if is_vowel(ipa) { 2 } else { 0 };
                    phones.push((ipa, level));
                }
            }
        }
        if !phones.is_empty() {
            words.push(phones);
        }
    }
    words
}

fn en_rule_fallback(word: &str) -> String {
    let chars: Vec<char> = word.chars().collect();
    let mut out: Vec<&'static str> = Vec::new();
    let mut index = 0usize;
    while index < chars.len() {
        let rest: String = chars[index..].iter().collect();
        let matched: Option<(usize, &[&str])> = if rest.starts_with("tion") {
            Some((4, &["ʃ", "ə", "n"]))
        } else if rest.starts_with("ch") {
            Some((2, &["tʃ"]))
        } else if rest.starts_with("sh") {
            Some((2, &["ʃ"]))
        } else if rest.starts_with("th") {
            Some((2, &["θ"]))
        } else if rest.starts_with("ph") {
            Some((2, &["f"]))
        } else if rest.starts_with("ng") {
            Some((2, &["ŋ"]))
        } else if rest.starts_with("ee") || rest.starts_with("ea") {
            Some((2, &["iː"]))
        } else if rest.starts_with("oo") {
            Some((2, &["uː"]))
        } else if rest.starts_with("ou") || rest.starts_with("ow") {
            Some((2, &["aʊ"]))
        } else if rest.starts_with("ai") || rest.starts_with("ay") {
            Some((2, &["eɪ"]))
        } else if rest.starts_with("ck") {
            Some((2, &["k"]))
        } else {
            None
        };
        if let Some((step, phones)) = matched {
            out.extend_from_slice(phones);
            index += step;
            continue;
        }
        let mapped = match chars[index] {
            'a' => "æ",
            'b' => "b",
            'c' => "k",
            'd' => "d",
            'e' => "ɛ",
            'f' => "f",
            'g' => "ɡ",
            'h' => "h",
            'i' => "ɪ",
            'j' => "dʒ",
            'k' => "k",
            'l' => "l",
            'm' => "m",
            'n' => "n",
            'o' => "ɑː",
            'p' => "p",
            'q' => "k",
            'r' => "ɹ",
            's' => "s",
            't' => "t",
            'u' => "ʌ",
            'v' => "v",
            'w' => "w",
            'x' => "k s",
            'y' => "j",
            'z' => "z",
            _ => "",
        };
        if !mapped.is_empty() {
            out.extend(mapped.split(' '));
        }
        index += 1;
    }
    out.join(" ")
}

fn ipa_units(ipa: &str) -> Word {
    let mut units: Word = Vec::new();
    for token in ipa.split_whitespace() {
        let mut unit = token;
        let mut level = 0i64;
        if let Some(rest) = unit.strip_prefix('ˈ') {
            level = 1;
            unit = rest;
        } else if let Some(rest) = unit.strip_prefix('ˌ') {
            level = 2;
            unit = rest;
        }
        if is_phone(unit) {
            if let Some(symbol) = SYMBOLS.iter().copied().find(|item| *item == unit) {
                units.push((symbol, level));
            }
        }
    }
    units
}

fn english_to_words(span: &str, lexicon: &HashMap<String, String>) -> Vec<Word> {
    let mut spaced = String::with_capacity(span.len() + 8);
    let chars: Vec<char> = span.chars().collect();
    for (index, ch) in chars.iter().enumerate() {
        if index > 0 && chars[index - 1].is_ascii_lowercase() && ch.is_ascii_uppercase() {
            spaced.push(' ');
        }
        spaced.push(*ch);
    }
    let mut words: Vec<Word> = Vec::new();
    for token in spaced.split(|ch: char| !(ch.is_ascii_alphabetic() || ch == '\'')) {
        let token = token.trim_matches('\'');
        if token.is_empty() {
            continue;
        }
        let low = token.to_ascii_lowercase();
        let mut ipa = lexicon.get(&low).cloned();
        if ipa.is_none() {
            let letters_ok = token.len() >= 2
                && token.len() <= 4
                && token.chars().all(|ch| ch.is_ascii_uppercase())
                && !token.chars().any(|ch| "AEIOU".contains(ch));
            if letters_ok || ["AI", "UI", "UX", "ID", "OS", "TV", "PC", "OK", "FT"].contains(&token) {
                ipa = Some(
                    low.chars()
                        .map(|ch| english_letter(ch).to_string())
                        .filter(|part| !part.is_empty())
                        .collect::<Vec<_>>()
                        .join(" "),
                );
            } else if let Some(stem) = low.strip_suffix('s') {
                ipa = lexicon.get(stem).map(|base| format!("{base} z"));
            } else if let Some(stem) = low.strip_suffix("ing") {
                ipa = lexicon
                    .get(stem)
                    .or_else(|| lexicon.get(&format!("{stem}e")))
                    .map(|base| format!("{base} ɪ ŋ"));
            } else if let Some(stem) = low.strip_suffix("ed") {
                ipa = lexicon
                    .get(stem)
                    .or_else(|| lexicon.get(&format!("{stem}e")))
                    .map(|base| format!("{base} d"));
            } else {
                ipa = Some(en_rule_fallback(&low));
            }
        }
        let units = ipa_units(ipa.as_deref().unwrap_or(""));
        if !units.is_empty() {
            words.push(units);
        }
    }
    words
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn symbol_table_has_84_entries() {
        assert_eq!(SYMBOLS.len(), 84);
        assert_eq!(symbol_id("<bos>"), Some(1));
        assert_eq!(symbol_id("…"), Some(16));
        assert!(is_phone("aɪ"));
        assert!(!is_phone("."));
        assert!(is_vowel("ɑ"));
        assert!(!is_vowel("p"));
    }

    #[test]
    fn text_normalisation_matches_the_reference() {
        let text = normalize_text("سلام  كجايي... «خوبي»؟  مي‌شود");
        assert!(text.contains("کجایی…"), "got: {text}");
        assert!(text.contains("سلام"), "got: {text}");
        assert!(text.contains("\"خوبی\""), "got: {text}");
        assert!(text.contains("می‌شود"), "got: {text}");
        assert_eq!(ensure_mark("سلام"), "سلام.");
        assert_eq!(ensure_mark("سلام؟"), "سلام؟");
    }

    #[test]
    fn sentences_split_on_punctuation_and_long_clauses() {
        let parts = split_sentences("سلام! حال شما چطور است؟ خوبم.");
        assert_eq!(parts, vec!["سلام!", "حال شما چطور است؟", "خوبم."]);
        let long = "این یک جمله‌ی بسیار طولانی است که شامل بخش‌های متعددی می‌شود، بخش دوم آن ادامه دارد و بخش سوم هم اینجاست تا طول جمله از حد مجاز بیشتر شود و شکسته شود.";
        let split = split_sentences(long);
        assert!(split.len() >= 2, "expected clauses, got {split:?}");
    }

    #[test]
    fn punctuation_chunks_keep_decimals_and_apostrophes() {
        let chunks = split_punct_chunks("قیمت 3.5 دلار است, don't worry!");
        let text: Vec<&str> = chunks.iter().filter(|(p, _)| !p).map(|(_, v)| v.as_str()).collect();
        assert!(text.iter().any(|piece| piece.contains("3.5")), "got {text:?}");
        assert!(text.iter().any(|piece| piece.contains("don't")), "got {text:?}");
        let puncts: Vec<&str> = chunks.iter().filter(|(p, _)| *p).map(|(_, v)| v.as_str()).collect();
        assert!(puncts.contains(&","));
        assert!(puncts.contains(&"!"));
    }

    #[test]
    fn language_spans_split_mixed_sentences() {
        let spans = split_lang_spans("سلام tiny-ava خوب است");
        assert_eq!(spans[0].0, "fa");
        assert!(spans.iter().any(|(lang, text)| *lang == "en" && text.contains("tiny-ava")));
        assert_eq!(split_lang_spans("hello world"), vec![("en", "hello world".to_string())]);
    }

    #[test]
    fn repr1_maps_to_ipa_with_stress_and_ezafe() {
        let words = repr1_to_words("s-l-aA-m x-u-b-e");
        assert_eq!(words.len(), 2);
        assert_eq!(words[0].first().unwrap().0, "s");
        assert!(words[0].iter().any(|(phone, level)| *phone == "ɑ" && *level == 1));
        let with_ezafe = repr1_to_words("d-e-l-e");
        assert!(with_ezafe[0].iter().any(|(phone, level)| *phone == "e" && *level == 2));
        let zh = repr1_to_words("zh-a-p-n");
        assert_eq!(zh[0][0].0, "ʒ");
    }

    #[test]
    fn english_words_use_the_lexicon_and_fallbacks() {
        let mut lexicon = HashMap::new();
        lexicon.insert("hello".to_string(), "h ˈɛ l ˈoʊ".to_string());
        lexicon.insert("voice".to_string(), "v ˈɔɪ s".to_string());
        let words = english_to_words("Hello voices BBC", &lexicon);
        assert_eq!(words.len(), 3);
        assert_eq!(words[0][0], ("h", 0));
        assert_eq!(words[0][1], ("ɛ", 1));
        assert!(words[1].iter().any(|(phone, _)| *phone == "z"));
        let bbc: String = words[2].iter().map(|(phone, _)| *phone).collect::<Vec<_>>().join(" ");
        assert!(bbc.contains("iː") && bbc.contains('s'), "got {bbc}");
        let fallback = en_rule_fallback("nation");
        assert_eq!(fallback, "n æ ʃ ə n");
    }
}
