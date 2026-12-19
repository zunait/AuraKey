use crate::audio::TARGET_SAMPLE_RATE;
use crate::config::AppConfig;
use base64::engine::general_purpose::STANDARD as BASE64;
use base64::Engine;
use futures_util::{SinkExt, StreamExt};
use serde::Deserialize;
use serde_json::json;
use tokio_tungstenite::connect_async;
use tokio_tungstenite::tungstenite::Message;

const WS_BASE: &str =
    "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent";

/// Tracks finalized and interim transcript text.
///
/// In SMART mode, `inputTranscription` is a cumulative replacement for the
/// entire session (never append or text will duplicate).
#[derive(Debug, Default, Clone)]
pub struct TranscriptBuffer {
    smart_mode: bool,
    pub final_text: String,
    pub interim_text: String,
}

impl TranscriptBuffer {
    pub fn new(mode: &str) -> Self {
        Self {
            smart_mode: mode.eq_ignore_ascii_case("SMART"),
            final_text: String::new(),
            interim_text: String::new(),
        }
    }

    pub fn apply_interim(&mut self, text: &str) {
        self.interim_text = text.trim().to_string();
    }

    pub fn apply_final(&mut self, text: &str) {
        let cleaned = text.trim();
        self.interim_text.clear();
        if cleaned.is_empty() {
            return;
        }
        if self.smart_mode {
            self.final_text = cleaned.to_string();
        } else if self.final_text.is_empty() {
            self.final_text = cleaned.to_string();
        } else {
            self.final_text.push(' ');
            self.final_text.push_str(cleaned);
        }
    }

    pub fn display_text(&self) -> String {
        match (self.final_text.is_empty(), self.interim_text.is_empty()) {
            (false, false) => {
                let sep = if self.final_text.ends_with([' ', '\n']) {
                    ""
                } else {
                    " "
                };
                format!("{}{sep}{}", self.final_text, self.interim_text)
            }
            (false, true) => self.final_text.clone(),
            (true, false) => self.interim_text.clone(),
            (true, true) => String::new(),
        }
    }

    pub fn best_text(&self) -> String {
        if !self.final_text.is_empty() {
            self.final_text.clone()
        } else {
            self.interim_text.clone()
        }
    }
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct ServerMessage {
    setup_complete: Option<serde_json::Value>,
    server_content: Option<ServerContent>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct ServerContent {
    interim_input_transcription: Option<Transcription>,
    input_transcription: Option<Transcription>,
    turn_complete: Option<bool>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Transcription {
    text: Option<String>,
}

pub enum ServerEvent {
    Interim(String),
    Final(String),
    TurnComplete,
}

type WsStream =
    tokio_tungstenite::WebSocketStream<tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>>;
type WsWriter = futures_util::stream::SplitSink<WsStream, Message>;
type WsReader = futures_util::stream::SplitStream<WsStream>;

pub struct GeminiSession {
    write: WsWriter,
    read: WsReader,
}

impl GeminiSession {
    pub async fn connect(cfg: &AppConfig, api_key: &str) -> Result<Self, String> {
        let url = format!("{WS_BASE}?key={api_key}");
        let (ws, _) = connect_async(&url)
            .await
            .map_err(|_| "WebSocket connect failed. Check internet and API key.".to_string())?;
        let (mut write, mut read) = ws.split();

        let model_name = if cfg.model.starts_with("models/") {
            cfg.model.clone()
        } else {
            format!("models/{}", cfg.model)
        };

        let mut transcription_cfg = json!({ "mode": cfg.mode });
        if !cfg.language_codes.is_empty() {
            transcription_cfg["languageCodes"] = json!(cfg.language_codes);
        }
        if !cfg.custom_vocabulary.is_empty() {
            transcription_cfg["customVocabulary"] = json!(cfg.custom_vocabulary);
        }

        let setup = json!({
            "setup": {
                "model": model_name,
                "generationConfig": {
                    "responseModalities": ["TEXT"]
                },
                "inputAudioTranscription": transcription_cfg
            }
        });

        write
            .send(Message::text(setup.to_string()))
            .await
            .map_err(|e| format!("Failed to send setup message: {e}"))?;

        // Wait for setupComplete acknowledgment before streaming audio.
        let timeout = tokio::time::Duration::from_secs(10);
        let setup_res = tokio::time::timeout(timeout, async {
            while let Some(msg) = read.next().await {
                let msg = msg.map_err(|e| format!("WebSocket read error: {e}"))?;
                if let Some(parsed) = parse_server_message(&msg) {
                    if parsed.setup_complete.is_some() {
                        return Ok(());
                    }
                } else if let Message::Close(frame) = msg {
                    let reason = frame
                        .map(|f| f.reason.to_string())
                        .unwrap_or_else(|| "closed by server".to_string());
                    return Err(format!("Session rejected: {reason}"));
                }
            }
            Err("Connection closed before setupComplete.".to_string())
        })
        .await;

        match setup_res {
            Ok(Ok(())) => Ok(Self { write, read }),
            Ok(Err(e)) => Err(e),
            Err(_) => Err("Timed out waiting for Gemini Live setup.".to_string()),
        }
    }

    pub fn split(self) -> (GeminiWriter, GeminiReader) {
        (
            GeminiWriter { write: self.write },
            GeminiReader { read: self.read },
        )
    }
}

pub struct GeminiWriter {
    write: WsWriter,
}

impl GeminiWriter {
    pub async fn send_pcm(&mut self, pcm: &[u8]) -> Result<(), String> {
        let payload = json!({
            "realtimeInput": {
                "audio": {
                    "mimeType": format!("audio/pcm;rate={TARGET_SAMPLE_RATE}"),
                    "data": BASE64.encode(pcm)
                }
            }
        });
        self.write
            .send(Message::text(payload.to_string()))
            .await
            .map_err(|e| format!("Audio send error: {e}"))
    }

    pub async fn finish_audio(&mut self) -> Result<(), String> {
        let payload = json!({
            "realtimeInput": {
                "audioStreamEnd": true
            }
        });
        self.write
            .send(Message::text(payload.to_string()))
            .await
            .map_err(|e| format!("Stream end error: {e}"))
    }
}

pub struct GeminiReader {
    read: WsReader,
}

impl GeminiReader {
    pub async fn next_events(&mut self) -> Result<Option<Vec<ServerEvent>>, String> {
        while let Some(msg) = self.read.next().await {
            let msg = msg.map_err(|e| format!("Stream read error: {e}"))?;
            if let Message::Close(_) = msg {
                return Ok(None);
            }
            let Some(parsed) = parse_server_message(&msg) else {
                continue;
            };
            let Some(content) = parsed.server_content else {
                continue;
            };
            let mut events = Vec::new();
            if let Some(interim) = content.interim_input_transcription.and_then(|t| t.text) {
                if !interim.is_empty() {
                    events.push(ServerEvent::Interim(interim));
                }
            }
            if let Some(final_txt) = content.input_transcription.and_then(|t| t.text) {
                if !final_txt.is_empty() {
                    events.push(ServerEvent::Final(final_txt));
                }
            }
            if content.turn_complete.unwrap_or(false) {
                events.push(ServerEvent::TurnComplete);
            }
            if !events.is_empty() {
                return Ok(Some(events));
            }
        }
        Ok(None)
    }
}

fn parse_server_message(msg: &Message) -> Option<ServerMessage> {
    match msg {
        Message::Text(txt) => serde_json::from_str(txt.as_str()).ok(),
        Message::Binary(bytes) => serde_json::from_slice(bytes).ok(),
        _ => None,
    }
}
