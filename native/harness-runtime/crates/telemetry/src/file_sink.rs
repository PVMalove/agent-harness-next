//! Rotating CLEF/JSONL file sink under `.harness/.sandboxes/logs/runtime/`.
//!
//! Files are named `runtime-YYYYMMDD.clef.jsonl` (rotated to `runtime-YYYYMMDD.<n>.clef.jsonl`)
//! so `harness/console/backend/infrastructure/runtime_telemetry.py` reads them without change.

use std::collections::BTreeMap;
use std::fs::{self, File, OpenOptions};
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};

use serde_json::{Map, Value};
use state::orchestration_config::FileSinkConfig;
use state::time::now_micros;

use crate::event::{ENRICH_FIELDS, ScalarValue, TelemetryEvent, date_key_yyyymmdd};

pub const FILE_PREFIX: &str = "runtime-";
pub const FILE_SUFFIX: &str = ".clef.jsonl";

pub type ClockFn = Arc<dyn Fn() -> i64 + Send + Sync>;

/// Convert a [`ScalarValue`] into a `serde_json::Value` (mapping non-finite floats to `null`).
pub(crate) fn scalar_to_json(value: &ScalarValue) -> Value {
    match value {
        ScalarValue::Null => Value::Null,
        ScalarValue::Bool(b) => Value::Bool(*b),
        ScalarValue::Int(i) => Value::Number((*i).into()),
        ScalarValue::UInt(u) => Value::Number((*u).into()),
        ScalarValue::Float(f) => {
            serde_json::Number::from_f64(*f).map_or(Value::Null, Value::Number)
        }
        ScalarValue::String(s) => Value::String(s.clone()),
    }
}

/// Serialize event properties to a compact JSON object string.
pub(crate) fn properties_to_json_string(properties: &BTreeMap<String, ScalarValue>) -> String {
    let mut map = Map::new();
    for (key, value) in properties {
        map.insert(key.clone(), scalar_to_json(value));
    }
    serde_json::to_string(&Value::Object(map)).unwrap_or_else(|_| "{}".to_owned())
}

/// Ensure `dir` exists, is not a symlink, is a directory, and on Unix is owned by the current
/// effective UID with mode `0o700`. Returns `Ok(false)` when rejected as unsafe.
pub(crate) fn ensure_private_dir(dir: &Path) -> io::Result<bool> {
    if let Ok(meta) = fs::symlink_metadata(dir) {
        if meta.file_type().is_symlink() || !meta.file_type().is_dir() {
            return Ok(false);
        }
    } else {
        fs::create_dir_all(dir)?;
    }

    let meta = fs::symlink_metadata(dir)?;
    let is_safe_dir = !meta.file_type().is_symlink() && meta.file_type().is_dir();

    #[cfg(unix)]
    {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        if !is_safe_dir {
            return Ok(false);
        }
        let euid = nix::unistd::geteuid().as_raw();
        if meta.uid() != euid {
            return Ok(false);
        }
        if meta.mode() & 0o777 != 0o700 {
            fs::set_permissions(dir, fs::Permissions::from_mode(0o700))?;
        }
        Ok(true)
    }

    #[cfg(not(unix))]
    {
        Ok(is_safe_dir)
    }
}

/// True when `path` does not exist or is a regular non-symlink file owned by the current user.
pub(crate) fn is_safe_regular_target(path: &Path) -> io::Result<bool> {
    let meta = match fs::symlink_metadata(path) {
        Ok(meta) => meta,
        Err(err) if err.kind() == io::ErrorKind::NotFound => return Ok(true),
        Err(err) => return Err(err),
    };
    let is_regular = !meta.file_type().is_symlink() && meta.file_type().is_file();
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        Ok(is_regular && meta.uid() == nix::unistd::geteuid().as_raw())
    }
    #[cfg(not(unix))]
    {
        Ok(is_regular)
    }
}

/// Open a regular file safely with `O_NOFOLLOW` and mode `0o600` on Unix.
pub(crate) fn open_secure_file(path: &Path, create_new: bool, append: bool) -> io::Result<File> {
    let mut opts = OpenOptions::new();
    opts.write(true);
    if create_new {
        opts.create_new(true);
    } else {
        opts.create(true);
    }
    if append {
        opts.append(true);
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600)
            .custom_flags(nix::fcntl::OFlag::O_NOFOLLOW.bits());
    }
    let file = opts.open(path)?;
    let meta = file.metadata()?;
    if !meta.file_type().is_file() {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            "telemetry target is not a regular file",
        ));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::{MetadataExt, PermissionsExt};
        if meta.uid() != nix::unistd::geteuid().as_raw() {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "telemetry target is owned by another user",
            ));
        }
        if meta.mode() & 0o777 != 0o600 {
            file.set_permissions(fs::Permissions::from_mode(0o600))?;
        }
    }
    Ok(file)
}

/// Build a CLEF JSON line (without trailing newline) from a [`TelemetryEvent`].
#[must_use]
pub fn format_clef_line(event: &TelemetryEvent) -> String {
    let mut map = Map::new();
    map.insert("@t".to_owned(), Value::String(event.timestamp.clone()));
    map.insert("@m".to_owned(), Value::String(event.message.clone()));
    if let Some(ref template) = event.message_template {
        map.insert("@mt".to_owned(), Value::String(template.clone()));
    }
    map.insert(
        "@l".to_owned(),
        Value::String(event.level.as_str().to_owned()),
    );
    map.insert(
        "SourceContext".to_owned(),
        Value::String(event.source_context.clone()),
    );
    map.insert("Source".to_owned(), Value::String(event.source.to_owned()));
    for field in ENRICH_FIELDS {
        if let Some(value) = event.enrich_field(field) {
            map.insert(field.to_owned(), Value::String(value.to_owned()));
        }
    }
    for (key, value) in &event.properties {
        if !map.contains_key(key) {
            map.insert(key.clone(), scalar_to_json(value));
        }
    }
    serde_json::to_string(&Value::Object(map)).unwrap_or_else(|_| "{}".to_owned())
}

struct ActiveFile {
    file: File,
    date_key: String,
    size: u64,
}

/// Thread-safe rotating CLEF/JSONL sink.
pub struct ClefFileSink {
    dir: PathBuf,
    config: FileSinkConfig,
    clock: ClockFn,
    active: Mutex<Option<ActiveFile>>,
}

impl ClefFileSink {
    /// Create a new rotating CLEF/JSONL sink writing under `dir`.
    #[must_use]
    pub fn new(dir: PathBuf, config: FileSinkConfig) -> Self {
        Self {
            dir,
            config,
            clock: Arc::new(now_micros),
            active: Mutex::new(None),
        }
    }

    /// Override the UTC clock used for active file naming and age pruning (for tests).
    #[must_use]
    pub fn with_clock(mut self, clock: ClockFn) -> Self {
        self.clock = clock;
        self
    }

    /// Write one already-redacted [`TelemetryEvent`] as a single CLEF JSONL line.
    ///
    /// # Errors
    /// Returns an `io::Error` if creating, rotating, or writing the file fails.
    pub fn write(&self, event: &TelemetryEvent) -> io::Result<()> {
        let mut payload = format_clef_line(event);
        payload.push('\n');
        let bytes = payload.as_bytes();
        let now = (self.clock)();
        let today = date_key_yyyymmdd(now);

        let mut guard = self
            .active
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);

        if !ensure_private_dir(&self.dir)? {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "telemetry log directory is unsafe",
            ));
        }

        let need_open = guard.as_ref().is_none_or(|active| active.date_key != today);
        if need_open {
            self.open_locked(&mut guard, &today, now)?;
        }

        let active_size = guard.as_ref().map_or(0, |active| active.size);
        let payload_len = u64::try_from(bytes.len()).unwrap_or(u64::MAX);
        if active_size > 0 && active_size.saturating_add(payload_len) > self.config.max_size {
            self.rotate_locked(&mut guard, &today, now)?;
        }

        let Some(active) = guard.as_mut() else {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "telemetry log file is unavailable",
            ));
        };
        active.file.write_all(bytes)?;
        active.size = active.size.saturating_add(payload_len);
        Ok(())
    }

    fn active_path(&self, day: &str) -> PathBuf {
        self.dir.join(format!("{FILE_PREFIX}{day}{FILE_SUFFIX}"))
    }

    fn rotated_path(&self, day: &str, index: u64) -> PathBuf {
        self.dir
            .join(format!("{FILE_PREFIX}{day}.{index}{FILE_SUFFIX}"))
    }

    fn open_locked(
        &self,
        guard: &mut Option<ActiveFile>,
        day: &str,
        now_micros: i64,
    ) -> io::Result<()> {
        *guard = None;
        let path = self.active_path(day);
        if !is_safe_regular_target(&path)? {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "telemetry log file target is unsafe",
            ));
        }
        let file = open_secure_file(&path, false, true)?;
        let size = file.metadata()?.len();
        *guard = Some(ActiveFile {
            file,
            date_key: day.to_owned(),
            size,
        });
        let _ = self.prune_locked(now_micros);
        Ok(())
    }

    fn rotate_locked(
        &self,
        guard: &mut Option<ActiveFile>,
        day: &str,
        now_micros: i64,
    ) -> io::Result<()> {
        *guard = None;
        let current = self.active_path(day);
        let retained = self.config.retained_files.max(1);
        if retained == 1 {
            if is_safe_regular_target(&current)? && current.exists() {
                let _ = fs::remove_file(&current);
            }
            return self.open_locked(guard, day, now_micros);
        }

        let max_index = retained - 1;
        let oldest = self.rotated_path(day, max_index);
        if is_safe_regular_target(&oldest)? && oldest.exists() {
            let _ = fs::remove_file(&oldest);
        }
        for index in (2..=max_index).rev() {
            let src = self.rotated_path(day, index - 1);
            let dst = self.rotated_path(day, index);
            if is_safe_regular_target(&src)? && src.exists() {
                let _ = fs::rename(&src, &dst);
            }
        }
        if is_safe_regular_target(&current)? && current.exists() {
            let first = self.rotated_path(day, 1);
            let _ = fs::rename(&current, &first);
        }
        self.open_locked(guard, day, now_micros)
    }

    fn prune_locked(&self, now_micros: i64) -> io::Result<()> {
        let now_secs = u64::try_from(now_micros.div_euclid(1_000_000)).unwrap_or(0);
        let max_age_secs = self.config.max_age.saturating_mul(86_400);
        let cutoff_secs = now_secs.saturating_sub(max_age_secs);
        let retained = usize::try_from(self.config.retained_files.max(1)).unwrap_or(usize::MAX);

        let mut candidates: Vec<(SystemTime, String, PathBuf)> = Vec::new();
        for entry in fs::read_dir(&self.dir)? {
            let Ok(entry) = entry else {
                continue;
            };
            let name = entry.file_name().to_string_lossy().into_owned();
            if !name.starts_with(FILE_PREFIX) || !name.ends_with(FILE_SUFFIX) {
                continue;
            }
            let path = entry.path();
            let Ok(meta) = fs::symlink_metadata(&path) else {
                continue;
            };
            if meta.file_type().is_symlink() || !meta.file_type().is_file() {
                continue;
            }
            let modified = meta.modified().unwrap_or(UNIX_EPOCH);
            let modified_secs = modified
                .duration_since(UNIX_EPOCH)
                .map_or(0, |dur| dur.as_secs());
            if self.config.max_age > 0 && modified_secs < cutoff_secs {
                let _ = fs::remove_file(&path);
                continue;
            }
            candidates.push((modified, name, path));
        }

        // Keep newest files first; break ties so active file (shorter/unnumbered name) wins over rotated ones.
        candidates.sort_by(|a, b| {
            b.0.cmp(&a.0)
                .then_with(|| a.1.len().cmp(&b.1.len()))
                .then_with(|| b.1.cmp(&a.1))
        });
        for (_, _, old_path) in candidates.into_iter().skip(retained) {
            let _ = fs::remove_file(old_path);
        }
        Ok(())
    }
}
