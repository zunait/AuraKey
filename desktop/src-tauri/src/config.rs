use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;

pub const DEFAULT_MODEL: &str = "gemini-transcribe-live-1";
const KEYRING_SERVICE: &str = "com.aurakey.desktop";
const KEYRING_USER: &str = "gemini_api_key";

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct AppConfig {
    pub model: String,
    pub mode: String,
    pub language_codes: Vec<String>,
    pub custom_vocabulary: Vec<String>,
    pub hotkey: String,
    pub paste_shortcut: String,
    pub auto_paste: bool,
    pub finalize_timeout_ms: u64,
    pub paste_restore_delay_ms: u64,
}

impl Default for AppConfig {
    fn default() -> Self {
        Self {
            model: DEFAULT_MODEL.to_string(),
            mode: "SMART".to_string(),
            language_codes: Vec::new(),
            custom_vocabulary: Vec::new(),
            hotkey: "Ctrl+Shift+Space".to_string(),
            paste_shortcut: "ctrl+v".to_string(),
            auto_paste: true,
            finalize_timeout_ms: 6000,
            paste_restore_delay_ms: 180,
        }
    }
}

impl AppConfig {
    pub fn sanitize(&mut self) {
        if self.model.trim().is_empty() {
            self.model = DEFAULT_MODEL.to_string();
        }
        self.mode = match self.mode.trim().to_ascii_uppercase().as_str() {
            "VERBATIM" => "VERBATIM".to_string(),
            _ => "SMART".to_string(),
        };
        self.language_codes = self
            .language_codes
            .iter()
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .collect();
        self.custom_vocabulary = self
            .custom_vocabulary
            .iter()
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty())
            .take(1000)
            .collect();
        if self.hotkey.trim().is_empty() {
            self.hotkey = "Ctrl+Shift+Space".to_string();
        }
        self.paste_shortcut = match self.paste_shortcut.trim().to_ascii_lowercase().as_str() {
            "ctrl+shift+v" => "ctrl+shift+v".to_string(),
            _ => "ctrl+v".to_string(),
        };
        self.finalize_timeout_ms = self.finalize_timeout_ms.clamp(1000, 15000);
        self.paste_restore_delay_ms = self.paste_restore_delay_ms.clamp(50, 1000);
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct SettingsView {
    pub config: AppConfig,
    pub has_api_key: bool,
    pub history: Vec<HistoryEntry>,
}

#[derive(Debug, Clone, Serialize)]
pub struct HistoryEntry {
    pub timestamp: String,
    pub text: String,
    pub mode: String,
    pub pasted: bool,
}

fn config_path() -> Result<PathBuf, String> {
    let base = dirs::config_dir().ok_or_else(|| "Could not find config directory.".to_string())?;
    Ok(base.join("aurakey").join("config.json"))
}

pub fn load_config() -> AppConfig {
    let Ok(path) = config_path() else {
        return AppConfig::default();
    };
    let Ok(raw) = fs::read_to_string(path) else {
        return AppConfig::default();
    };
    let mut cfg: AppConfig = serde_json::from_str(&raw).unwrap_or_default();
    cfg.sanitize();
    cfg
}

pub fn save_config(cfg: &AppConfig) -> Result<(), String> {
    let path = config_path()?;
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("Failed to create config dir: {e}"))?;
    }
    let json = serde_json::to_string_pretty(cfg)
        .map_err(|e| format!("Failed to serialize config: {e}"))?;
    fs::write(path, json).map_err(|e| format!("Failed to save config: {e}"))
}

pub fn get_api_key() -> Result<String, String> {
    if let Ok(env_key) = std::env::var("GEMINI_API_KEY") {
        let trimmed = env_key.trim();
        if !trimmed.is_empty() && trimmed != "your_gemini_api_key_here" {
            return Ok(trimmed.to_string());
        }
    }
    let entry = keyring::Entry::new(KEYRING_SERVICE, KEYRING_USER)
        .map_err(|e| format!("Keychain error: {e}"))?;
    match entry.get_password() {
        Ok(pw) if !pw.trim().is_empty() => Ok(pw.trim().to_string()),
        Ok(_) => Err("GEMINI_API_KEY is empty. Add it in Settings.".to_string()),
        Err(_) => Err("API key not set. Open Settings to add your Gemini API key.".to_string()),
    }
}

pub fn has_api_key() -> bool {
    get_api_key().is_ok()
}

pub fn set_api_key(key: &str) -> Result<(), String> {
    let trimmed = key.trim();
    let entry = keyring::Entry::new(KEYRING_SERVICE, KEYRING_USER)
        .map_err(|e| format!("Keychain error: {e}"))?;
    if trimmed.is_empty() {
        let _ = entry.delete_credential();
        return Ok(());
    }
    entry
        .set_password(trimmed)
        .map_err(|e| format!("Failed to save API key to OS keychain: {e}"))
}
