//! Remembered window geometry.
//!
//! A desktop app that forgets where it was is a browser tab with extra steps, so
//! the shell writes its geometry on every move and resize (debounced to the last
//! value) and restores it on the next launch. The file lives next to the rest of
//! the app's data, and a geometry that no longer fits any monitor is dropped
//! rather than opening the window off-screen.

use serde::{Deserialize, Serialize};
use std::path::Path;

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq)]
pub struct Geometry {
    pub x: i32,
    pub y: i32,
    pub width: u32,
    pub height: u32,
    pub maximized: bool,
}

pub const MIN_WIDTH: u32 = 720;
pub const MIN_HEIGHT: u32 = 520;

fn state_path(data_dir: &Path) -> std::path::PathBuf {
    data_dir.join("window-state.json")
}

pub fn load(data_dir: &Path) -> Option<Geometry> {
    let raw = std::fs::read_to_string(state_path(data_dir)).ok()?;
    let geometry: Geometry = serde_json::from_str(&raw).ok()?;
    // A window narrower than the minimum, or one with no area at all, is a
    // corrupt file rather than a preference.
    if geometry.width < MIN_WIDTH || geometry.height < MIN_HEIGHT {
        return None;
    }
    Some(geometry)
}

pub fn save(data_dir: &Path, geometry: Geometry) -> std::io::Result<()> {
    std::fs::create_dir_all(data_dir)?;
    let path = state_path(data_dir);
    let temporary = path.with_extension("json.tmp");
    std::fs::write(&temporary, serde_json::to_vec_pretty(&geometry)?)?;
    std::fs::rename(&temporary, &path)?;
    Ok(())
}

/// Drop a saved position that no longer lands on any screen, keeping the size.
pub fn clamp_to_monitors(geometry: Geometry, monitors: &[(i32, i32, u32, u32)]) -> Geometry {
    if monitors.is_empty() {
        return geometry;
    }
    let visible = monitors.iter().any(|(x, y, width, height)| {
        let within_x = geometry.x >= *x - 32 && geometry.x < *x + *width as i32 - 64;
        let within_y = geometry.y >= *y - 16 && geometry.y < *y + *height as i32 - 64;
        within_x && within_y
    });
    if visible {
        return geometry;
    }
    let (x, y, width, height) = monitors[0];
    Geometry {
        x: x + ((width.saturating_sub(geometry.width)) / 2) as i32,
        y: y + ((height.saturating_sub(geometry.height)) / 2) as i32,
        width: geometry.width.min(width),
        height: geometry.height.min(height),
        maximized: geometry.maximized,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_window_off_every_screen_is_recentred() {
        let saved = Geometry { x: 9000, y: 9000, width: 1200, height: 800, maximized: false };
        let monitors = [(0, 0, 1920, 1080)];
        let placed = clamp_to_monitors(saved, &monitors);
        assert_eq!(placed.x, 360);
        assert_eq!(placed.y, 140);
        assert_eq!(placed.width, 1200);
    }

    #[test]
    fn a_visible_window_keeps_its_place() {
        let saved = Geometry { x: 100, y: 80, width: 1000, height: 700, maximized: true };
        let monitors = [(0, 0, 1920, 1080)];
        assert_eq!(clamp_to_monitors(saved, &monitors), saved);
    }

    #[test]
    fn a_tiny_saved_window_is_ignored() {
        let dir = std::env::temp_dir().join(format!("aira-window-state-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        save(&dir, Geometry { x: 10, y: 10, width: 100, height: 100, maximized: false }).unwrap();
        assert!(load(&dir).is_none());
        save(&dir, Geometry { x: 10, y: 10, width: 1200, height: 800, maximized: false }).unwrap();
        assert_eq!(load(&dir).unwrap().width, 1200);
        std::fs::remove_dir_all(&dir).ok();
    }
}
