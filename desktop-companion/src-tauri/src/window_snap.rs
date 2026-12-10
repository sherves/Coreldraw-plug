use serde::Serialize;
use tauri::WebviewWindow;

use crate::{AppError, AppResult};

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub enum SnapStatus {
    Disabled,
    Waiting,
    Attached,
    Unavailable,
}

#[cfg(not(windows))]
pub struct Dock;

#[cfg(not(windows))]
impl Dock {
    pub fn new(_: &WebviewWindow) -> AppResult<Self> {
        Ok(Self)
    }

    pub fn status(&self) -> SnapStatus {
        SnapStatus::Unavailable
    }

    pub fn set_enabled(&self, _: bool) -> AppResult<SnapStatus> {
        Err(AppError::new("CorelDRAW 窗口吸附当前仅支持 Windows。"))
    }
}

#[cfg(windows)]
mod win32 {
    use super::*;
    use std::{
        mem::{size_of, zeroed},
        ptr,
        sync::{atomic::{AtomicBool, Ordering}, Arc},
        thread,
        time::Duration,
    };
    use windows_sys::Win32::{
        Foundation::{CloseHandle, BOOL, HWND, LPARAM, RECT},
        Graphics::{
            Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS},
            Gdi::{GetMonitorInfoW, MonitorFromWindow, MONITORINFO, MONITOR_DEFAULTTONEAREST},
        },
        System::Threading::{OpenProcess, QueryFullProcessImageNameW, PROCESS_QUERY_LIMITED_INFORMATION},
        UI::{
            HiDpi::{GetDpiForWindow, SetThreadDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2},
            WindowsAndMessaging::{
                EnumWindows, GetAncestor, GetForegroundWindow, GetWindow, GetWindowLongW,
                GetWindowRect, GetWindowTextLengthW, GetWindowThreadProcessId, IsIconic,
                IsWindow, IsWindowVisible, SetWindowPos, GA_ROOT, GW_OWNER, GWL_EXSTYLE,
                SWP_ASYNCWINDOWPOS, SWP_NOACTIVATE, SWP_NOOWNERZORDER, SWP_NOSIZE, SWP_NOZORDER,
                WS_EX_TOOLWINDOW,
            },
        },
    };

    struct Flags {
        enabled: AtomicBool,
        attached: AtomicBool,
        stop: AtomicBool,
    }

    pub struct Dock(Arc<Flags>);

    impl Dock {
        pub fn new(window: &WebviewWindow) -> AppResult<Self> {
            let hwnd = window.hwnd().map_err(|_| AppError::new("无法获取伴侣窗口句柄。"))?.0 as isize;
            let flags = Arc::new(Flags {
                enabled: AtomicBool::new(true),
                attached: AtomicBool::new(false),
                stop: AtomicBool::new(false),
            });
            let listener = Arc::clone(&flags);
            thread::Builder::new().name("cdr-window-snap".into())
                .spawn(move || track(hwnd, &listener))
                .map_err(|_| AppError::new("无法启动 CorelDRAW 窗口跟随。"))?;
            Ok(Self(flags))
        }

        pub fn status(&self) -> SnapStatus {
            if !self.0.enabled.load(Ordering::Relaxed) {
                SnapStatus::Disabled
            } else if self.0.attached.load(Ordering::Relaxed) {
                SnapStatus::Attached
            } else {
                SnapStatus::Waiting
            }
        }

        pub fn set_enabled(&self, enabled: bool) -> AppResult<SnapStatus> {
            self.0.enabled.store(enabled, Ordering::Relaxed);
            if !enabled {
                self.0.attached.store(false, Ordering::Relaxed);
            }
            Ok(self.status())
        }
    }

    impl Drop for Dock {
        fn drop(&mut self) {
            self.0.stop.store(true, Ordering::Relaxed);
        }
    }

    fn track(companion: isize, flags: &Flags) {
        let companion = companion as HWND;
        let mut target = ptr::null_mut();
        unsafe { SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) };
        while !flags.stop.load(Ordering::Relaxed) && unsafe { IsWindow(companion) } != 0 {
            if flags.enabled.load(Ordering::Relaxed) {
                let foreground = unsafe { GetAncestor(GetForegroundWindow(), GA_ROOT) };
                if foreground != target && foreground != companion && is_cdr_main(foreground) {
                    target = foreground;
                }
                if !is_cdr_main(target) {
                    target = ptr::null_mut();
                    unsafe { EnumWindows(Some(pick_cdr), ptr::from_mut(&mut target) as LPARAM) };
                }
                let attached = !target.is_null() && follow(companion, target, flags);
                flags.attached.store(attached, Ordering::Relaxed);
            }
            thread::sleep(Duration::from_millis(175));
        }
    }

    unsafe extern "system" fn pick_cdr(hwnd: HWND, param: LPARAM) -> BOOL {
        if is_cdr_main(hwnd) {
            unsafe { *(param as *mut HWND) = hwnd };
            return 0;
        }
        1
    }

    fn is_cdr_main(hwnd: HWND) -> bool {
        if hwnd.is_null() || unsafe {
            IsWindowVisible(hwnd) == 0
                || IsIconic(hwnd) != 0
                || !GetWindow(hwnd, GW_OWNER).is_null()
                || GetWindowTextLengthW(hwnd) <= 0
                || GetWindowLongW(hwnd, GWL_EXSTYLE) as u32 & WS_EX_TOOLWINDOW != 0
        } {
            return false;
        }
        let mut pid = 0;
        unsafe { GetWindowThreadProcessId(hwnd, &mut pid) };
        let process = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
        if process.is_null() {
            return false;
        }
        let mut image = [0u16; 1024];
        let mut length = image.len() as u32;
        let found = unsafe { QueryFullProcessImageNameW(process, 0, image.as_mut_ptr(), &mut length) };
        unsafe { CloseHandle(process) };
        if found == 0 {
            return false;
        }
        let name = String::from_utf16_lossy(&image[..length as usize]);
        let corel = name.rsplit('\\').next().is_some_and(|name| name.eq_ignore_ascii_case("CorelDRW.exe"));
        if !corel {
            return false;
        }
        let mut cloaked = 0u32;
        let result = unsafe {
            DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED as u32, ptr::from_mut(&mut cloaked).cast(), size_of::<u32>() as u32)
        };
        result < 0 || cloaked == 0
    }

    fn follow(companion: HWND, target: HWND, flags: &Flags) -> bool {
        let mut frame: RECT = unsafe { zeroed() };
        let dwm = unsafe {
            DwmGetWindowAttribute(
                target, DWMWA_EXTENDED_FRAME_BOUNDS as u32, ptr::from_mut(&mut frame).cast(), size_of::<RECT>() as u32,
            )
        };
        if dwm < 0 && unsafe { GetWindowRect(target, &mut frame) } == 0 {
            return false;
        }
        let mut bounds: RECT = unsafe { zeroed() };
        let mut info: MONITORINFO = unsafe { zeroed() };
        info.cbSize = size_of::<MONITORINFO>() as u32;
        let monitor = unsafe { MonitorFromWindow(target, MONITOR_DEFAULTTONEAREST) };
        if unsafe { GetWindowRect(companion, &mut bounds) } == 0
            || unsafe { GetMonitorInfoW(monitor, &mut info) } == 0
        {
            return false;
        }

        let width = bounds.right - bounds.left;
        let height = bounds.bottom - bounds.top;
        let work = info.rcWork;
        let dpi = unsafe { GetDpiForWindow(target) }.max(96) as i32;
        let gap = 8 * dpi / 96;
        let right_limit = (work.right - width).max(work.left);
        let bottom_limit = (work.bottom - height).max(work.top);
        let x = (frame.right + gap).clamp(work.left, right_limit);
        let y = frame.top.clamp(work.top, bottom_limit);
        if !flags.enabled.load(Ordering::Relaxed) {
            return false;
        }
        if x == bounds.left && y == bounds.top {
            return true;
        }
        unsafe {
            SetWindowPos(
                companion, ptr::null_mut(), x, y, 0, 0,
                SWP_NOACTIVATE | SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_NOSIZE | SWP_ASYNCWINDOWPOS,
            ) != 0
        }
    }
}

#[cfg(windows)]
pub use win32::Dock;
