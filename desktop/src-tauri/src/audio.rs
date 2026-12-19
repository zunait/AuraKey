use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{SampleFormat, StreamConfig};
use std::collections::VecDeque;
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use tokio::sync::Notify;

pub const TARGET_SAMPLE_RATE: u32 = 16_000;
const CHUNK_SAMPLES: usize = 1_600; // 100 ms at 16 kHz
const MAX_BUFFER_CHUNKS: usize = 50; // 5 s pre-connect FIFO buffer

pub struct AudioChunk {
    pub pcm: Vec<u8>,
    pub rms: f32,
}

#[derive(Clone)]
pub struct SharedAudioBuffer {
    queue: Arc<Mutex<VecDeque<AudioChunk>>>,
    notify: Arc<Notify>,
}

impl SharedAudioBuffer {
    pub fn new() -> Self {
        Self {
            queue: Arc::new(Mutex::new(VecDeque::with_capacity(MAX_BUFFER_CHUNKS))),
            notify: Arc::new(Notify::new()),
        }
    }

    pub fn push(&self, chunk: AudioChunk) {
        if let Ok(mut q) = self.queue.lock() {
            while q.len() >= MAX_BUFFER_CHUNKS {
                q.pop_front();
            }
            q.push_back(chunk);
        }
        self.notify.notify_one();
    }

    pub fn drain(&self) -> Vec<AudioChunk> {
        let Ok(mut q) = self.queue.lock() else {
            return Vec::new();
        };
        q.drain(..).collect()
    }

    pub async fn notified(&self) {
        self.notify.notified().await;
    }
}

/// Converts interleaved multi-channel samples into 16 kHz mono i16 LE PCM chunks.
struct ResamplerChunker {
    channels: usize,
    step: f64,
    phase: f64,
    last_mono: Option<f32>,
    out_samples: Vec<i16>,
    buffer: SharedAudioBuffer,
}

impl ResamplerChunker {
    fn new(in_rate: u32, channels: usize, buffer: SharedAudioBuffer) -> Self {
        Self {
            channels: channels.max(1),
            step: in_rate as f64 / TARGET_SAMPLE_RATE as f64,
            phase: 0.0,
            last_mono: None,
            out_samples: Vec::with_capacity(CHUNK_SAMPLES),
            buffer,
        }
    }

    fn push_frame(&mut self, mono: f32) {
        let prev = self.last_mono.unwrap_or(mono);
        while self.phase <= 1.0 {
            let t = self.phase as f32;
            let val = prev + (mono - prev) * t;
            let scaled = (val.clamp(-1.0, 1.0) * 32767.0) as i16;
            self.out_samples.push(scaled);
            if self.out_samples.len() >= CHUNK_SAMPLES {
                self.flush_chunk();
            }
            self.phase += self.step;
        }
        self.phase -= 1.0;
        self.last_mono = Some(mono);
    }

    fn flush_chunk(&mut self) {
        if self.out_samples.is_empty() {
            return;
        }
        let mut pcm = Vec::with_capacity(self.out_samples.len() * 2);
        let mut sum_sq: f64 = 0.0;
        for &s in &self.out_samples {
            pcm.extend_from_slice(&s.to_le_bytes());
            let norm = s as f64 / 32768.0;
            sum_sq += norm * norm;
        }
        let rms = (sum_sq / self.out_samples.len() as f64).sqrt() as f32;
        self.out_samples.clear();
        self.buffer.push(AudioChunk {
            pcm,
            rms: rms.min(1.0),
        });
    }

    fn push_interleaved_f32(&mut self, data: &[f32]) {
        for frame in data.chunks_exact(self.channels) {
            let mono = frame.iter().copied().sum::<f32>() / self.channels as f32;
            self.push_frame(mono);
        }
    }

    fn push_interleaved_i16(&mut self, data: &[i16]) {
        for frame in data.chunks_exact(self.channels) {
            let mono =
                frame.iter().map(|&s| s as f32 / 32768.0).sum::<f32>() / self.channels as f32;
            self.push_frame(mono);
        }
    }

    fn push_interleaved_u16(&mut self, data: &[u16]) {
        for frame in data.chunks_exact(self.channels) {
            let mono = frame
                .iter()
                .map(|&s| (s as f32 - 32768.0) / 32768.0)
                .sum::<f32>()
                / self.channels as f32;
            self.push_frame(mono);
        }
    }
}

/// Send-safe handle to a microphone capture stream running on its own OS thread.
pub struct MicStream {
    stop_tx: Option<mpsc::Sender<()>>,
    join: Option<thread::JoinHandle<()>>,
}

impl MicStream {
    pub fn start(buffer: SharedAudioBuffer) -> Result<Self, String> {
        let (init_tx, init_rx) = mpsc::channel::<Result<(), String>>();
        let (stop_tx, stop_rx) = mpsc::channel::<()>();

        let join = thread::spawn(move || {
            let host = cpal::default_host();
            let Some(device) = host.default_input_device() else {
                let _ = init_tx.send(Err("No microphone device found.".to_string()));
                return;
            };
            let supported = match device.default_input_config() {
                Ok(c) => c,
                Err(e) => {
                    let _ = init_tx.send(Err(format!("Failed to read microphone config: {e}")));
                    return;
                }
            };

            let sample_format = supported.sample_format();
            let config: StreamConfig = supported.into();
            let in_rate = config.sample_rate.0;
            let channels = config.channels as usize;
            let err_fn = |err| eprintln!("Audio stream error: {err}");
            let chunker = Arc::new(Mutex::new(ResamplerChunker::new(in_rate, channels, buffer)));

            let stream_res = match sample_format {
                SampleFormat::F32 => {
                    let c = chunker.clone();
                    device.build_input_stream(
                        &config,
                        move |data: &[f32], _| {
                            if let Ok(mut g) = c.lock() {
                                g.push_interleaved_f32(data);
                            }
                        },
                        err_fn,
                        None,
                    )
                }
                SampleFormat::I16 => {
                    let c = chunker.clone();
                    device.build_input_stream(
                        &config,
                        move |data: &[i16], _| {
                            if let Ok(mut g) = c.lock() {
                                g.push_interleaved_i16(data);
                            }
                        },
                        err_fn,
                        None,
                    )
                }
                SampleFormat::U16 => {
                    let c = chunker.clone();
                    device.build_input_stream(
                        &config,
                        move |data: &[u16], _| {
                            if let Ok(mut g) = c.lock() {
                                g.push_interleaved_u16(data);
                            }
                        },
                        err_fn,
                        None,
                    )
                }
                other => {
                    let _ = init_tx.send(Err(format!("Unsupported microphone format: {other:?}")));
                    return;
                }
            };

            let stream = match stream_res {
                Ok(s) => s,
                Err(e) => {
                    let _ = init_tx.send(Err(format!("Failed to open microphone: {e}")));
                    return;
                }
            };
            if let Err(e) = stream.play() {
                let _ = init_tx.send(Err(format!("Failed to start microphone: {e}")));
                return;
            }
            let _ = init_tx.send(Ok(()));

            // Keep stream alive until stop() drops or sends on stop_tx.
            let _ = stop_rx.recv();
            drop(stream);
            if let Ok(mut g) = chunker.lock() {
                g.flush_chunk();
            };
        });

        match init_rx.recv() {
            Ok(Ok(())) => Ok(Self {
                stop_tx: Some(stop_tx),
                join: Some(join),
            }),
            Ok(Err(e)) => {
                let _ = join.join();
                Err(e)
            }
            Err(_) => {
                let _ = join.join();
                Err("Microphone thread exited unexpectedly.".to_string())
            }
        }
    }

    pub fn stop(mut self) {
        if let Some(tx) = self.stop_tx.take() {
            let _ = tx.send(());
        }
        if let Some(handle) = self.join.take() {
            let _ = handle.join();
        }
    }
}

impl Drop for MicStream {
    fn drop(&mut self) {
        if let Some(tx) = self.stop_tx.take() {
            let _ = tx.send(());
        }
        if let Some(handle) = self.join.take() {
            let _ = handle.join();
        }
    }
}
