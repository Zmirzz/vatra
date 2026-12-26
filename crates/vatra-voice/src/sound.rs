//! Sound as the speech model wants it, and where a sentence begins and ends.

pub const RATE: usize = 16_000;
/// 16 milliseconds, the piece the voice detector judges.
pub const FRAME: usize = 256;

/// Turns the microphone's own format into 16 kHz mono.
pub struct Resampler {
    channels: usize,
    step: f64,
    at: f64,
    last: f32,
    sum: f32,
    count: usize,
}

impl Resampler {
    pub fn new(rate: u32, channels: u16) -> Resampler {
        Resampler { channels: channels.max(1) as usize, step: f64::from(rate) / RATE as f64, at: 0.0, last: 0.0, sum: 0.0, count: 0 }
    }

    /// Averages what falls between two results, which also keeps high tones from folding into the speech.
    pub fn push(&mut self, input: &[f32], out: &mut Vec<f32>) {
        for frame in input.chunks_exact(self.channels) {
            self.sum += frame.iter().sum::<f32>() / self.channels as f32;
            self.count += 1;
            self.at += 1.0;
            while self.at >= self.step {
                self.at -= self.step;
                if self.count > 0 {
                    self.last = self.sum / self.count as f32;
                    (self.sum, self.count) = (0.0, 0);
                }
                out.push(self.last);
            }
        }
    }
}

/// Cuts a stream of frames into sentences.
pub struct Sentences {
    lead: std::collections::VecDeque<Vec<f32>>,
    sound: Vec<f32>,
    voiced: usize,
    quiet: usize,
}

#[derive(Debug, PartialEq)]
pub enum Heard {
    Nothing,
    /// Somebody starts to speak.
    Begins,
    /// How loud the voice is right now, from 0 to 1. Only while somebody speaks.
    Level(f32),
    Sentence(Vec<f32>),
}

const LEAD: usize = 25; // 0.4 s before the first voice, since words begin softly
const QUIET: usize = 44; // 0.7 s of silence ends a sentence
const SHORTEST: usize = 14; // less than 0.22 s of voice is a cough
const LONGEST: usize = RATE * 20;

impl Default for Sentences {
    fn default() -> Self {
        Sentences { lead: Default::default(), sound: Vec::new(), voiced: 0, quiet: 0 }
    }
}

impl Sentences {
    pub fn push(&mut self, frame: &[f32], score: f32) -> Heard {
        if self.sound.is_empty() {
            self.lead.push_back(frame.to_vec());
            if self.lead.len() > LEAD {
                self.lead.pop_front();
            }
            if score < 0.5 {
                return Heard::Nothing;
            }
            self.sound = self.lead.drain(..).flatten().collect();
            (self.voiced, self.quiet) = (1, 0);
            return Heard::Begins;
        }
        self.sound.extend_from_slice(frame);
        if score >= 0.35 {
            self.voiced += 1;
            self.quiet = 0;
        } else {
            self.quiet += 1;
        }
        if self.quiet < QUIET && self.sound.len() < LONGEST {
            return Heard::Nothing;
        }
        let (sound, voiced) = (std::mem::take(&mut self.sound), self.voiced);
        if voiced < SHORTEST { Heard::Nothing } else { Heard::Sentence(sound) }
    }

    pub fn is_open(&self) -> bool {
        !self.sound.is_empty()
    }
}

/// Loudness as an ear judges it: a whisper is near 0, a raised voice near 1.
pub fn level(sound: &[f32]) -> f32 {
    let power = sound.iter().map(|x| x * x).sum::<f32>() / sound.len().max(1) as f32;
    ((10.0 * power.max(1e-9).log10() + 52.0) / 38.0).clamp(0.0, 1.0)
}

/// A WAV file of 16 kHz mono, made as loud as speech should be.
pub fn wav(sound: &[f32]) -> Vec<u8> {
    let peak = sound.iter().fold(0.02f32, |peak, x| peak.max(x.abs()));
    let data = (sound.len() * 2) as u32;
    let mut out = Vec::with_capacity(44 + data as usize);
    out.extend_from_slice(b"RIFF");
    out.extend_from_slice(&(36 + data).to_le_bytes());
    out.extend_from_slice(b"WAVEfmt ");
    out.extend_from_slice(&16u32.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&(RATE as u32).to_le_bytes());
    out.extend_from_slice(&(RATE as u32 * 2).to_le_bytes());
    out.extend_from_slice(&2u16.to_le_bytes());
    out.extend_from_slice(&16u16.to_le_bytes());
    out.extend_from_slice(b"data");
    out.extend_from_slice(&data.to_le_bytes());
    for x in sound {
        out.extend_from_slice(&((x / peak * 0.9 * 32767.0) as i16).to_le_bytes());
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_sentence_keeps_its_soft_start_and_ends_after_silence() {
        let mut cutter = Sentences::default();
        let frame = [0.1; FRAME];
        for _ in 0..40 {
            assert_eq!(cutter.push(&frame, 0.0), Heard::Nothing);
        }
        assert_eq!(cutter.push(&frame, 0.9), Heard::Begins);
        for _ in 0..30 {
            assert_eq!(cutter.push(&frame, 0.9), Heard::Nothing);
        }
        let end = (0..QUIET).map(|_| cutter.push(&frame, 0.0)).find(|heard| *heard != Heard::Nothing);
        assert_eq!(end, Some(Heard::Sentence(vec![0.1; FRAME * (LEAD + 30 + QUIET)])));
    }

    #[test]
    fn a_cough_is_not_a_sentence() {
        let mut cutter = Sentences::default();
        cutter.push(&[0.1; FRAME], 0.9);
        assert!((0..QUIET + 2).all(|_| cutter.push(&[0.0; FRAME], 0.0) == Heard::Nothing));
    }

    #[test]
    fn any_microphone_becomes_16_khz_mono() {
        for (rate, channels) in [(48_000, 2), (44_100, 1), (16_000, 1), (8_000, 1)] {
            let mut out = Vec::new();
            Resampler::new(rate, channels).push(&vec![0.5; rate as usize * channels as usize], &mut out);
            assert!(out.len().abs_diff(RATE) <= 2 && out.iter().skip(2).all(|x| (x - 0.5).abs() < 1e-4), "{rate}: {}", out.len());
        }
    }

    #[test]
    fn a_louder_voice_has_a_higher_level() {
        assert_eq!(level(&[0.0; 64]), 0.0);
        assert!(level(&[0.02; 64]) < level(&[0.1; 64]) && level(&[0.1; 64]) < 1.0 && level(&[0.9; 64]) == 1.0);
    }

    #[test]
    fn the_wav_header_matches_its_sound() {
        let file = wav(&[0.0, 0.5, -0.5]);
        assert_eq!((file.len(), &file[..4], u32::from_le_bytes(file[40..44].try_into().unwrap())), (50, b"RIFF".as_slice(), 6));
    }
}
