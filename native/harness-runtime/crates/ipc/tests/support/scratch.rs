//! A scratch directory for tests that is removed when its guard drops, even when the test panics.

use std::mem::DropGuard;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};

/// A scratch directory; dereferences to its path.
pub type TempDir = DropGuard<PathBuf, fn(PathBuf)>;

fn remove_dir(dir: PathBuf) {
    let _ = std::fs::remove_dir_all(dir);
}

/// A new empty directory `<TMPDIR>/<name>-<pid>-<n>`, unique within the process.
pub fn scratch(name: &str) -> TempDir {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("{name}-{}-{n}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    DropGuard::new(dir, remove_dir)
}
