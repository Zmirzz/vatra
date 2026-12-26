//! The microphone, on a thread of its own. Sound stays in memory and only until it is written down.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::time::Duration;

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};

use crate::sound::{FRAME, Heard, Resampler, Sentences, level};

/// The level is told this often, about 16 times a second.
const LEVEL_EVERY: usize = 4 * FRAME;

/// Finds the sentences in 16 kHz sound that arrives in pieces of any size.
#[derive(Default)]
pub struct Cutter {
    detector: earshot::Detector,
    sentences: Sentences,
    rest: Vec<f32>,
    /// What the next level is measured from.
    recent: Vec<f32>,
}

impl Cutter {
    pub fn push(&mut self, sound: &[f32], mut heard: impl FnMut(Heard)) {
        self.rest.extend_from_slice(sound);
        let whole = self.rest.len() / FRAME * FRAME;
        for frame in self.rest[..whole].chunks_exact(FRAME) {
            match self.sentences.push(frame, self.detector.predict(frame).as_f32()) {
                Heard::Nothing => {}
                event => heard(event),
            }
            if self.sentences.is_open() {
                self.recent.extend_from_slice(frame);
                if self.recent.len() >= LEVEL_EVERY {
                    heard(Heard::Level(level(&self.recent)));
                    self.recent.clear();
                }
            }
        }
        self.rest.drain(..whole);
    }
}

/// Listening while it exists.
pub struct Microphone {
    stop: Arc<AtomicBool>,
}

impl Drop for Microphone {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::SeqCst);
    }
}

/// Opens the default microphone. `heard` gets the start of speech and every finished sentence.
pub fn listen(heard: impl Fn(Heard) + Send + 'static) -> Result<Microphone, String> {
    let stop = Arc::new(AtomicBool::new(false));
    let (ready, opened) = mpsc::channel::<Result<(), String>>();
    let ended = Arc::clone(&stop);
    std::thread::spawn(move || {
        let (sender, blocks) = mpsc::channel::<Vec<f32>>();
        let open = || -> Result<_, String> {
            let device = cpal::default_host().default_input_device().ok_or("No microphone was found.")?;
            let config = device.default_input_config().map_err(|error| format!("The microphone can't be used: {error}"))?;
            let resampler = Resampler::new(config.sample_rate(), config.channels());
            let stream = device
                .build_input_stream(
                    cpal::StreamConfig { channels: config.channels(), sample_rate: config.sample_rate(), buffer_size: cpal::BufferSize::Default },
                    move |data: &[f32], _: &_| {
                        let _ = sender.send(data.to_vec());
                    },
                    |_| {},
                    None,
                )
                .map_err(|error| format!("The microphone can't be used. Check Windows Settings, Privacy, Microphone. ({error})"))?;
            stream.play().map_err(|error| error.to_string())?;
            Ok((stream, resampler))
        };
        let (_stream, mut resampler) = match open() {
            Ok(opened) => opened,
            Err(error) => {
                let _ = ready.send(Err(error));
                return;
            }
        };
        let _ = ready.send(Ok(()));
        let mut cutter = Cutter::default();
        let mut sound: Vec<f32> = Vec::new();
        while !ended.load(Ordering::SeqCst) {
            match blocks.recv_timeout(Duration::from_millis(200)) {
                Ok(block) => resampler.push(&block, &mut sound),
                Err(mpsc::RecvTimeoutError::Timeout) => continue,
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
            }
            cutter.push(&sound, &heard);
            sound.clear();
        }
    });
    opened.recv_timeout(Duration::from_secs(8)).map_err(|_| "The microphone didn't answer.".to_string())??;
    Ok(Microphone { stop })
}
