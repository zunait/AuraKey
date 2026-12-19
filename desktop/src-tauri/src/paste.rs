use std::time::Duration;

/// Copies `text` to clipboard, sends Ctrl+V (or Ctrl+Shift+V), and restores prior text.
pub fn paste_text(text: &str, shortcut: &str, restore_delay_ms: u64) -> Result<(), String> {
    if text.is_empty() {
        return Ok(());
    }
    let mut clipboard =
        arboard::Clipboard::new().map_err(|e| format!("Clipboard unavailable: {e}"))?;
    let previous = clipboard.get_text().ok();
    clipboard
        .set_text(text.to_string())
        .map_err(|e| format!("Failed to copy transcript: {e}"))?;

    std::thread::sleep(Duration::from_millis(35));
    let send_res = send_paste_shortcut(shortcut);

    if let Some(prev) = previous {
        std::thread::sleep(Duration::from_millis(restore_delay_ms));
        let _ = clipboard.set_text(prev);
    }

    send_res
}

pub fn copy_only(text: &str) -> Result<(), String> {
    let mut clipboard =
        arboard::Clipboard::new().map_err(|e| format!("Clipboard unavailable: {e}"))?;
    clipboard
        .set_text(text.to_string())
        .map_err(|e| format!("Failed to copy text: {e}"))
}

#[cfg(target_os = "windows")]
fn send_paste_shortcut(shortcut: &str) -> Result<(), String> {
    use std::mem::size_of;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP, VK_CONTROL,
        VK_SHIFT, VK_V,
    };

    let key_input = |vk: u16, flags: u32| -> INPUT {
        INPUT {
            r#type: INPUT_KEYBOARD,
            Anonymous: INPUT_0 {
                ki: KEYBDINPUT {
                    wVk: vk,
                    wScan: 0,
                    dwFlags: flags,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        }
    };

    let inputs: Vec<INPUT> = if shortcut.eq_ignore_ascii_case("ctrl+shift+v") {
        vec![
            key_input(VK_CONTROL, 0),
            key_input(VK_SHIFT, 0),
            key_input(VK_V, 0),
            key_input(VK_V, KEYEVENTF_KEYUP),
            key_input(VK_SHIFT, KEYEVENTF_KEYUP),
            key_input(VK_CONTROL, KEYEVENTF_KEYUP),
        ]
    } else {
        vec![
            key_input(VK_CONTROL, 0),
            key_input(VK_V, 0),
            key_input(VK_V, KEYEVENTF_KEYUP),
            key_input(VK_CONTROL, KEYEVENTF_KEYUP),
        ]
    };

    let sent = unsafe { SendInput(inputs.len() as u32, inputs.as_ptr(), size_of::<INPUT>() as i32) };
    if sent != inputs.len() as u32 {
        return Err("Copied to clipboard, but paste key failed. Press Ctrl+V.".to_string());
    }
    Ok(())
}

#[cfg(not(target_os = "windows"))]
fn send_paste_shortcut(_shortcut: &str) -> Result<(), String> {
    Err("Copied to clipboard. Automatic paste is wired for Windows in this build.".to_string())
}
