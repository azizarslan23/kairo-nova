//! K.A.I.R.O. Rust Core — Low-level Windows input, cursor & active window bridge.
//!
//! Protocol (stdin/stdout JSON lines):
//!   {"cmd":"ping"}
//!   {"cmd":"cursor_pos"}
//!   {"cmd":"move","x":640,"y":360}
//!   {"cmd":"click","button":"left"}
//!   {"cmd":"active_window"}
//!   {"cmd":"exit"}
//!
//! Build on Windows once Rust (rustup) is installed:
//!   cargo build --release

use serde::{Deserialize, Serialize};
use std::io::{self, BufRead, Write};

#[derive(Deserialize)]
#[serde(tag = "cmd", rename_all = "snake_case")]
enum Command {
    CursorPos,
    Move { x: i32, y: i32 },
    Click { button: Option<String> },
    ActiveWindow,
    Ping,
    Exit,
}

#[derive(Serialize)]
struct Response {
    ok: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    x: Option<i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    y: Option<i32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    note: Option<String>,
}

#[cfg(windows)]
fn get_cursor() -> (i32, i32) {
    use windows_sys::Win32::Foundation::POINT;
    use windows_sys::Win32::UI::WindowsAndMessaging::GetCursorPos;
    let mut pt = POINT { x: 0, y: 0 };
    unsafe {
        GetCursorPos(&mut pt);
    }
    (pt.x, pt.y)
}

#[cfg(windows)]
fn set_cursor(x: i32, y: i32) {
    use windows_sys::Win32::UI::WindowsAndMessaging::SetCursorPos;
    unsafe {
        SetCursorPos(x, y);
    }
}

#[cfg(windows)]
fn mouse_click(button: &str) {
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{
        mouse_event, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTDOWN,
        MOUSEEVENTF_RIGHTUP,
    };
    let (down, up) = if button.eq_ignore_ascii_case("right") {
        (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)
    } else {
        (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
    };
    unsafe {
        mouse_event(down, 0, 0, 0, 0);
        mouse_event(up, 0, 0, 0, 0);
    }
}

#[cfg(windows)]
fn get_active_window_title() -> String {
    use windows_sys::Win32::UI::WindowsAndMessaging::{GetForegroundWindow, GetWindowTextW};
    unsafe {
        let hwnd = GetForegroundWindow();
        if hwnd.is_null() {
            return String::new();
        }
        let mut buf = [0u16; 512];
        let len = GetWindowTextW(hwnd, buf.as_mut_ptr(), buf.len() as i32);
        if len <= 0 {
            return String::new();
        }
        String::from_utf16_lossy(&buf[..len as usize])
    }
}

fn main() {
    let stdin = io::stdin();
    let mut stdout = io::stdout();

    for line in stdin.lock().lines() {
        let Ok(raw) = line else { break };
        if raw.trim().is_empty() {
            continue;
        }
        let resp = match serde_json::from_str::<Command>(&raw) {
            Ok(Command::Ping) => Response {
                ok: true,
                x: None,
                y: None,
                note: Some("kairo-rust-core ready".into()),
            },
            Ok(Command::CursorPos) => {
                #[cfg(windows)]
                {
                    let (x, y) = get_cursor();
                    Response {
                        ok: true,
                        x: Some(x),
                        y: Some(y),
                        note: None,
                    }
                }
                #[cfg(not(windows))]
                Response {
                    ok: false,
                    x: None,
                    y: None,
                    note: Some("Windows only".into()),
                }
            }
            Ok(Command::Move { x, y }) => {
                #[cfg(windows)]
                set_cursor(x, y);
                Response {
                    ok: true,
                    x: Some(x),
                    y: Some(y),
                    note: None,
                }
            }
            Ok(Command::Click { button }) => {
                #[cfg(windows)]
                mouse_click(button.as_deref().unwrap_or("left"));
                Response {
                    ok: true,
                    x: None,
                    y: None,
                    note: Some("clicked".into()),
                }
            }
            Ok(Command::ActiveWindow) => {
                #[cfg(windows)]
                {
                    let title = get_active_window_title();
                    Response {
                        ok: true,
                        x: None,
                        y: None,
                        note: Some(title),
                    }
                }
                #[cfg(not(windows))]
                Response {
                    ok: false,
                    x: None,
                    y: None,
                    note: Some("Windows only".into()),
                }
            }
            Ok(Command::Exit) => break,
            Err(e) => Response {
                ok: false,
                x: None,
                y: None,
                note: Some(format!("invalid command: {e}")),
            },
        };

        let _ = writeln!(stdout, "{}", serde_json::to_string(&resp).unwrap());
        let _ = stdout.flush();
    }
}
