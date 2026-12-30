// Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
// SPDX-License-Identifier: BUSL-1.1
// Licensed under the Business Source License 1.1 (BSL-1.1).
// Commercial use, sale, or use in commercial application development is strictly
// prohibited without prior written permission from the copyright holder.
// Removing or altering this header is prohibited and voids all license rights.

//! `worktree.create` and `worktree.remove`: the managed issue worktrees of the repository
//! (issue #1180); `worktree.commit`: a commit in one of them (issue #1246).
//!
//! The coordinator runs inside an agent sandbox that mounts the repository's `.git/worktrees`
//! read-only, so `git worktree add` and `git worktree remove` fail there, and so do `git add` and
//! `git commit` of an in-process writer in a worktree the session did not create. The runtime runs
//! outside the sandbox, so it creates and removes these worktrees and commits in them when the
//! coordinator or its writer asks.
//!
//! The requester is sandboxed and the runtime is not, so an operation must not let the requester
//! run code or touch a path outside the managed roots. A path is a strict descendant of a managed
//! root and crosses no symbolic link below the repository root; a branch or a base never reads as
//! an option; every Git call disables the hooks and the fsmonitor and gets its arguments as
//! separate items, never through a shell. A Git call in a worktree names the administrative
//! directory of the main repository, never the gitfile the requester can rewrite, and a change
//! never lands on the base branch or an `integration/*` branch.

use std::collections::{BTreeMap, BTreeSet};
use std::fs;
use std::path::{Component, Path, PathBuf};
use std::process::{Command, Output, Stdio};

use contracts::{ErrorBody, ErrorCode, FailureDomain};
use serde_json::{Value, json};

use crate::paths::canonical;

/// The managed root `worktree.create` creates in, relative to the repository root.
const SANDBOX_ROOT: &str = ".harness/.sandboxes/worktrees";
/// The managed root of the worktrees the coding application creates; `worktree.remove` removes
/// from it too, and `worktree.create` refuses it.
const APPLICATION_ROOT: &str = ".claude/worktrees";
/// The longest `git_stderr` fact, in characters.
const MAX_STDERR_CHARS: usize = 2000;

/// The repository of this runtime.
struct Repository {
    /// The root as the state directory spells it; a requester may spell a path with it.
    named: PathBuf,
    /// The canonical root: Git prints the worktrees below it.
    root: PathBuf,
}

/// The repository whose state directory this runtime serves: `state_dir` is its root joined with
/// `state::migrate::STATE_REL`.
fn repository(state_dir: Option<&Path>) -> Result<Repository, ErrorBody> {
    let depth = Path::new(state::migrate::STATE_REL).components().count();
    let Some(named) = state_dir.and_then(|dir| dir.ancestors().nth(depth)) else {
        return Err(ErrorBody::new(
            ErrorCode::InvariantViolation,
            FailureDomain::EnvironmentPreparation,
            false,
            "this runtime serves no state directory, so it knows no repository root",
            "start the runtime with `harness-runtime serve --repo <repo>` of the repository",
        ));
    };
    match canonical(named) {
        Ok(root) => Ok(Repository {
            named: named.to_path_buf(),
            root,
        }),
        Err(err) => Err(ErrorBody::new(
            ErrorCode::InvariantViolation,
            FailureDomain::EnvironmentPreparation,
            false,
            format!(
                "the repository root {} cannot be resolved: {err}",
                named.display()
            ),
            "start the runtime with `harness-runtime serve --repo <repo>` of an existing repository",
        )),
    }
}

/// The values of a payload that is an object with exactly the string fields `fields`.
fn string_fields<'a, const N: usize>(
    operation: &str,
    payload: Option<&'a Value>,
    fields: [&str; N],
) -> Result<[&'a str; N], ErrorBody> {
    let found = text_fields(operation, payload, &fields)?;
    required(operation, &found, fields)
}

/// The values of the fields `names`, each present among `fields` of a payload of `operation`.
fn required<'a, const N: usize>(
    operation: &str,
    fields: &BTreeMap<&'a str, &'a str>,
    names: [&str; N],
) -> Result<[&'a str; N], ErrorBody> {
    let mut values = [""; N];
    for (value, name) in values.iter_mut().zip(names) {
        *value = fields.get(name).copied().ok_or_else(|| {
            ErrorBody::malformed(
                format!("{operation} needs the string field {name:?}"),
                format!(
                    "send {operation} a payload object with the string fields {}",
                    names.join(", ")
                ),
            )
        })?;
    }
    Ok(values)
}

/// The path of a managed worktree. `raw` is absolute, has no `..` component, is a strict
/// descendant of one of the managed roots `roots`, and no existing part of it below the
/// repository root is a symbolic link. The containment is lexical; the answer is spelled from the
/// canonical root, the way Git prints a worktree.
fn managed_path(repo: &Repository, raw: &str, roots: &[&str]) -> Result<PathBuf, ErrorBody> {
    let denied = |why: &str| {
        let allowed: Vec<String> = roots
            .iter()
            .map(|managed| repo.root.join(managed).display().to_string())
            .collect();
        ErrorBody::new(
            ErrorCode::PolicyDenied,
            FailureDomain::Policy,
            false,
            format!("the path {raw:?} {why}"),
            format!(
                "name an absolute path below {} without `..` and without symbolic links",
                allowed.join(" or ")
            ),
        )
    };
    let path = Path::new(raw);
    if !path.is_absolute() {
        return Err(denied("is not absolute"));
    }
    if path
        .components()
        .any(|component| component == Component::ParentDir)
    {
        return Err(denied("has a `..` component"));
    }
    let Some(relative) = roots.iter().find_map(|managed| {
        [&repo.named, &repo.root]
            .into_iter()
            .find_map(|root| path.strip_prefix(root.join(managed)).ok())
            .filter(|rest| !rest.as_os_str().is_empty())
            .map(|rest| Path::new(managed).join(rest))
    }) else {
        return Err(denied("is not inside a managed worktree root"));
    };
    match first_link(&repo.root, &relative) {
        Ok(None) => Ok(repo.root.join(relative)),
        Ok(Some(link)) => Err(denied(&format!(
            "crosses the symbolic link {}",
            link.display()
        ))),
        Err(err) => Err(denied(&format!("cannot be inspected: {err}"))),
    }
}

/// The first existing component of `root.join(relative)` that is a symbolic link; `None` when the
/// existing part has none. Only `NotFound` ends the walk: any other error is returned.
fn first_link(root: &Path, relative: &Path) -> std::io::Result<Option<PathBuf>> {
    let mut walked = root.to_path_buf();
    for component in relative.components() {
        walked.push(component);
        match fs::symlink_metadata(&walked) {
            Ok(found) if found.file_type().is_symlink() => return Ok(Some(walked)),
            Ok(_) => {}
            // The rest of the path does not exist yet.
            Err(err) if err.kind() == std::io::ErrorKind::NotFound => break,
            Err(err) => return Err(err),
        }
    }
    Ok(None)
}

/// A Git command in the repository. The hooks and the fsmonitor are off, so Git runs no file the
/// sandboxed requester wrote, and the environment of the runtime names no other repository.
fn git(repo: &Repository) -> Command {
    guarded(&repo.root)
}

/// A registered worktree and the administrative directory the main repository keeps for it.
struct Checkout {
    path: PathBuf,
    /// `<git common dir>/worktrees/<id>`: inside the `.git` of the main repository, which the
    /// sandboxed requester cannot write, unlike the gitfile `<path>/.git`.
    git_dir: PathBuf,
}

/// A Git command in the worktree `checkout`, with the guards of `git`. The git directory and the
/// working tree are explicit, so Git never follows the gitfile of the worktree: the requester can
/// rewrite it to name a git directory whose configuration runs a command.
fn git_at(checkout: &Checkout) -> Command {
    let mut command = guarded(&checkout.path);
    let mut git_dir = std::ffi::OsString::from("--git-dir=");
    git_dir.push(&checkout.git_dir);
    let mut work_tree = std::ffi::OsString::from("--work-tree=");
    work_tree.push(&checkout.path);
    command.arg(git_dir).arg(work_tree);
    command
}

/// A Git command in the directory `dir` with the hooks and the fsmonitor off and no Git variable
/// of the environment of the runtime.
fn guarded(dir: &Path) -> Command {
    let mut command = Command::new("git");
    command
        .arg("-C")
        .arg(dir)
        .args([
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "core.fsmonitor=false",
        ])
        .stdin(Stdio::null());
    for name in [
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
    ] {
        command.env_remove(name);
    }
    command
}

/// The output of a Git command; an error when Git cannot start.
fn run(mut command: Command) -> Result<Output, ErrorBody> {
    command.output().map_err(|err| {
        ErrorBody::new(
            ErrorCode::Internal,
            FailureDomain::Tooling,
            false,
            format!("git cannot start: {err}"),
            "install git on the PATH of the runtime, then repeat the request",
        )
    })
}

/// The error of a Git command that failed; `message` says what Git did not do.
fn git_failure(message: String, output: &Output) -> ErrorBody {
    let stderr = String::from_utf8_lossy(&output.stderr);
    let stderr: String = stderr.trim().chars().take(MAX_STDERR_CHARS).collect();
    ErrorBody::new(
        ErrorCode::InvariantViolation,
        FailureDomain::Tooling,
        false,
        message,
        "correct what the git_stderr fact names, then repeat the request",
    )
    .with_fact("git_stderr", stderr)
    .with_fact("git_exit_code", output.status.code())
}

/// The trimmed standard output of a Git command that must succeed; `message` says what Git did
/// not do when it fails.
fn checked(command: Command, message: impl FnOnce() -> String) -> Result<String, ErrorBody> {
    let output = run(command)?;
    if output.status.success() {
        Ok(String::from_utf8_lossy(&output.stdout).trim().to_owned())
    } else {
        Err(git_failure(message(), &output))
    }
}

/// One worktree of `git worktree list --porcelain`.
#[derive(Debug, Default)]
struct Listed {
    path: PathBuf,
    head: String,
    /// The full ref of the branch the worktree has checked out; `None` when it is detached.
    branch: Option<String>,
    /// Git found no working tree at the path.
    prunable: bool,
}

/// The worktrees of the repository. An existing path is canonical, so it compares with a
/// `managed_path`.
fn listed(repo: &Repository) -> Result<Vec<Listed>, ErrorBody> {
    let mut command = git(repo);
    command.args(["worktree", "list", "--porcelain"]);
    let text = checked(command, || {
        format!(
            "git could not list the worktrees of {}",
            repo.root.display()
        )
    })?;
    let mut worktrees: Vec<Listed> = Vec::new();
    for line in text.lines() {
        let (key, value) = line.split_once(' ').unwrap_or((line, ""));
        match (key, worktrees.last_mut()) {
            ("worktree", _) => {
                let path = Path::new(value);
                worktrees.push(Listed {
                    path: canonical(path).unwrap_or_else(|_| path.to_path_buf()),
                    ..Listed::default()
                });
            }
            ("HEAD", Some(last)) => value.clone_into(&mut last.head),
            ("branch", Some(last)) => last.branch = Some(value.to_owned()),
            ("prunable", Some(last)) => last.prunable = true,
            _ => {}
        }
    }
    Ok(worktrees)
}

/// The id of the commit `revision` names to the Git `command` (of the repository or of a
/// worktree); `None` when there is no such commit.
fn commit_of(mut command: Command, revision: &str) -> Result<Option<String>, ErrorBody> {
    command
        .args(["rev-parse", "--verify", "--quiet"])
        .arg(format!("{revision}^{{commit}}"));
    let output = run(command)?;
    match output.status.code() {
        Some(0) => Ok(Some(
            String::from_utf8_lossy(&output.stdout).trim().to_owned(),
        )),
        // `--quiet` answers a revision that names no commit with exit code 1 and no message.
        Some(1) => Ok(None),
        _ => Err(git_failure(
            format!("git could not resolve the revision {revision:?}"),
            &output,
        )),
    }
}

/// Refuse a branch that reads as an option or that Git does not accept as a branch name.
fn check_branch(repo: &Repository, branch: &str) -> Result<(), ErrorBody> {
    let refuse = |why: &str| {
        ErrorBody::malformed(
            format!("the branch {branch:?} {why}"),
            "name a branch that `git check-ref-format --branch` accepts and that does not start with `-`",
        )
    };
    if branch.starts_with('-') {
        return Err(refuse("starts with `-`"));
    }
    let mut command = git(repo);
    command.args(["check-ref-format", "--branch", branch]);
    let output = run(command)?;
    // `--branch` also expands `@{-N}` to another branch: a literal name comes back unchanged.
    if !output.status.success() || String::from_utf8_lossy(&output.stdout).trim() != branch {
        return Err(refuse("is not a valid branch name"));
    }
    Ok(())
}

/// The id of the commit `revision` names to the Git `command`; `field` names it in errors. A
/// revision never reads as an option.
fn named_commit(command: Command, field: &str, revision: &str) -> Result<String, ErrorBody> {
    if revision.starts_with('-') {
        return Err(ErrorBody::malformed(
            format!("the {field} {revision:?} starts with `-`"),
            format!("name the {field} as a branch, a tag or a commit id"),
        ));
    }
    commit_of(command, revision)?.ok_or_else(|| {
        ErrorBody::new(
            ErrorCode::NotFound,
            FailureDomain::EnvironmentPreparation,
            false,
            format!("the {field} {revision:?} names no commit of the repository"),
            format!(
                "name an existing branch, tag or commit id as the {field}, then repeat the request"
            ),
        )
    })
}

/// Whether `git worktree add` may create `path`: nothing is there, or an empty directory. Only
/// `NotFound` reads as nothing; any other error is returned.
fn vacant(path: &Path) -> std::io::Result<bool> {
    match fs::symlink_metadata(path) {
        Ok(found) => Ok(found.is_dir() && fs::read_dir(path)?.next().is_none()),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(true),
        Err(err) => Err(err),
    }
}

/// A refusal that the state of the repository causes, not a failed Git command.
fn refused(message: String, remedy: &str) -> ErrorBody {
    ErrorBody::new(
        ErrorCode::InvariantViolation,
        FailureDomain::EnvironmentPreparation,
        false,
        message,
        remedy,
    )
}

/// The installed agent runtime of the main checkout that `git worktree add` does not carry,
/// because it is gitignored: the paths a worker in the new worktree needs for its hooks, rules,
/// agents (the test author among them) and the project harness (issue #1331).
const SEEDED_CLAUDE: [&str; 5] = ["hooks", "agents", "rules", "skills", "settings.local.json"];
/// The settings through which the other AI runtimes start the project hooks: a runtime that finds
/// no such file in the worktree works there without them.
const SEEDED_HOOK_SETTINGS: [&str; 5] = [
    ".agents/hooks.json",
    ".codex/hooks.json",
    ".cursor/hooks.json",
    ".gemini/settings.json",
    ".grok/hooks/agent-harness.json",
];
/// The entries of `.harness` that are state, caches or backups of the main checkout, never runtime.
const NOT_SEEDED_HARNESS: [&str; 3] = [".venv", ".sandboxes", "__pycache__"];
/// The subdirectories of `.harness/orchestration` that hold the ledger of the main checkout.
const NOT_SEEDED_ORCHESTRATION: [&str; 2] = ["state", "state-snapshots"];

/// Why `seed_path` stopped.
#[derive(Debug)]
enum SeedError {
    /// A component of the destination inside the worktree is this symbolic link.
    Linked(PathBuf),
    Io(std::io::Error),
}

impl From<std::io::Error> for SeedError {
    fn from(err: std::io::Error) -> Self {
        Self::Io(err)
    }
}

/// A directory of a worktree, held open while seeding writes below it (issue #1439).
///
/// The requester can write the worktree and may swap a directory for a symbolic link at any
/// moment, so no write or removal of a seed resolves a path of the worktree again. On Unix every
/// operation is relative to the open descriptor and never follows a link in the name it is given.
/// Windows has no such call in safe Rust: there every directory from the trusted root down is held
/// open without delete sharing, so none of them can be renamed or replaced by a junction, and an
/// operation by path resolves only through held directories. `shown` names the directory in
/// messages and, on Windows, in the operations below the held chain.
struct Anchored {
    #[cfg(unix)]
    fd: std::os::fd::OwnedFd,
    /// The held directories from the trusted root to this one.
    #[cfg(windows)]
    chain: Vec<std::rc::Rc<fs::File>>,
    shown: PathBuf,
}

#[cfg(unix)]
impl Anchored {
    /// The flags that open a directory and refuse a symbolic link in its last component.
    const DIRECTORY: nix::fcntl::OFlag = nix::fcntl::OFlag::O_RDONLY
        .union(nix::fcntl::OFlag::O_DIRECTORY)
        .union(nix::fcntl::OFlag::O_NOFOLLOW)
        .union(nix::fcntl::OFlag::O_CLOEXEC);

    /// The directory at `path`, which the requester cannot change.
    fn open_trusted(path: &Path) -> std::io::Result<Self> {
        use nix::fcntl::OFlag;
        let fd = nix::fcntl::open(
            path,
            OFlag::O_RDONLY | OFlag::O_DIRECTORY | OFlag::O_CLOEXEC,
            nix::sys::stat::Mode::empty(),
        )?;
        Ok(Self {
            fd,
            shown: path.to_path_buf(),
        })
    }

    /// Another handle of the same directory.
    fn duplicate(&self) -> std::io::Result<Self> {
        Ok(Self {
            fd: self.fd.try_clone()?,
            shown: self.shown.clone(),
        })
    }

    /// The subdirectory `name`; `None` when it does not exist, unless `create` makes it. A
    /// symbolic link there is `SeedError::Linked`.
    fn child_dir(&self, name: &std::ffi::OsStr, create: bool) -> Result<Option<Self>, SeedError> {
        use nix::errno::Errno;
        let shown = self.shown.join(name);
        let open = || {
            nix::fcntl::openat(
                &self.fd,
                name,
                Self::DIRECTORY,
                nix::sys::stat::Mode::empty(),
            )
        };
        let fd = match open() {
            Ok(fd) => fd,
            Err(Errno::ENOENT) if create => {
                match self.make_dir(name) {
                    Ok(()) => {}
                    Err(err) if err.kind() == std::io::ErrorKind::AlreadyExists => {}
                    Err(err) => return Err(err.into()),
                }
                open().map_err(|errno| self.refusal(errno, name, shown.clone()))?
            }
            Err(Errno::ENOENT) => return Ok(None),
            Err(errno) => return Err(self.refusal(errno, name, shown)),
        };
        Ok(Some(Self { fd, shown }))
    }

    /// The error of opening the subdirectory `name`: `SeedError::Linked` when it is a symbolic
    /// link, whatever error number the system chose for that.
    fn refusal(
        &self,
        errno: nix::errno::Errno,
        name: &std::ffi::OsStr,
        shown: PathBuf,
    ) -> SeedError {
        match self.is_link(name) {
            Ok(true) => SeedError::Linked(shown),
            _ => SeedError::Io(errno.into()),
        }
    }

    fn is_link(&self, name: &std::ffi::OsStr) -> std::io::Result<bool> {
        use nix::sys::stat::SFlag;
        let found =
            nix::sys::stat::fstatat(&self.fd, name, nix::fcntl::AtFlags::AT_SYMLINK_NOFOLLOW)?;
        Ok(SFlag::from_bits_truncate(found.st_mode) & SFlag::S_IFMT == SFlag::S_IFLNK)
    }

    /// Whether anything, a symbolic link included, is at `name`.
    fn exists(&self, name: &std::ffi::OsStr) -> std::io::Result<bool> {
        match nix::sys::stat::fstatat(&self.fd, name, nix::fcntl::AtFlags::AT_SYMLINK_NOFOLLOW) {
            Ok(_) => Ok(true),
            Err(nix::errno::Errno::ENOENT) => Ok(false),
            Err(errno) => Err(errno.into()),
        }
    }

    /// A new directory `name`; an existing entry is an error.
    fn make_dir(&self, name: &std::ffi::OsStr) -> std::io::Result<()> {
        Ok(nix::sys::stat::mkdirat(
            &self.fd,
            name,
            nix::sys::stat::Mode::from_bits_truncate(0o777),
        )?)
    }

    /// A new file `name`, open for writing; an existing entry, a symbolic link included, is an
    /// error.
    fn create_file(&self, name: &std::ffi::OsStr) -> std::io::Result<fs::File> {
        use nix::fcntl::OFlag;
        let fd = nix::fcntl::openat(
            &self.fd,
            name,
            OFlag::O_WRONLY | OFlag::O_CREAT | OFlag::O_EXCL | OFlag::O_NOFOLLOW | OFlag::O_CLOEXEC,
            nix::sys::stat::Mode::from_bits_truncate(0o666),
        )?;
        Ok(fs::File::from(fd))
    }

    /// A new symbolic link `name` to `target`.
    fn symlink(
        &self,
        target: &Path,
        name: &std::ffi::OsStr,
        _directory: bool,
    ) -> std::io::Result<()> {
        Ok(nix::unistd::symlinkat(target, &self.fd, name)?)
    }

    /// Remove the entry `name` that is no directory.
    fn remove_file(&self, name: &std::ffi::OsStr) -> std::io::Result<()> {
        Ok(nix::unistd::unlinkat(
            &self.fd,
            name,
            nix::unistd::UnlinkatFlags::NoRemoveDir,
        )?)
    }

    /// Remove this directory, the entry `name` of `parent`, with everything in it. The content
    /// goes through the held descriptor; a symbolic link that replaced `name` meanwhile is
    /// refused, never followed.
    fn remove_tree(self, parent: &Self, name: &std::ffi::OsStr) -> std::io::Result<()> {
        self.empty()?;
        drop(self);
        Ok(nix::unistd::unlinkat(
            &parent.fd,
            name,
            nix::unistd::UnlinkatFlags::RemoveDir,
        )?)
    }

    /// Remove everything in this directory; a subdirectory is opened without following a link.
    fn empty(&self) -> std::io::Result<()> {
        use std::os::unix::ffi::OsStrExt;

        use nix::dir::{Dir, Type};
        use nix::unistd::UnlinkatFlags;
        let mut listing = Dir::openat(
            &self.fd,
            ".",
            nix::fcntl::OFlag::O_RDONLY
                | nix::fcntl::OFlag::O_DIRECTORY
                | nix::fcntl::OFlag::O_CLOEXEC,
            nix::sys::stat::Mode::empty(),
        )?;
        let mut entries = Vec::new();
        for entry in listing.iter() {
            let entry = entry?;
            let name = entry.file_name().to_bytes();
            if name != b"." && name != b".." {
                entries.push((
                    std::ffi::OsString::from(std::ffi::OsStr::from_bytes(name)),
                    entry.file_type(),
                ));
            }
        }
        for (name, kind) in entries {
            let directory = match kind {
                Some(kind) => kind == Type::Directory,
                None => {
                    use nix::sys::stat::SFlag;
                    let found = nix::sys::stat::fstatat(
                        &self.fd,
                        name.as_os_str(),
                        nix::fcntl::AtFlags::AT_SYMLINK_NOFOLLOW,
                    )?;
                    SFlag::from_bits_truncate(found.st_mode) & SFlag::S_IFMT == SFlag::S_IFDIR
                }
            };
            if directory {
                let fd = nix::fcntl::openat(
                    &self.fd,
                    name.as_os_str(),
                    Self::DIRECTORY,
                    nix::sys::stat::Mode::empty(),
                )?;
                Self {
                    fd,
                    shown: self.shown.join(&name),
                }
                .empty()?;
                nix::unistd::unlinkat(&self.fd, name.as_os_str(), UnlinkatFlags::RemoveDir)?;
            } else {
                nix::unistd::unlinkat(&self.fd, name.as_os_str(), UnlinkatFlags::NoRemoveDir)?;
            }
        }
        Ok(())
    }
}

#[cfg(windows)]
impl Anchored {
    /// `FILE_FLAG_BACKUP_SEMANTICS`: open a directory.
    const BACKUP_SEMANTICS: u32 = 0x0200_0000;
    /// `FILE_FLAG_OPEN_REPARSE_POINT`: open a junction or a link itself, never its target.
    const OPEN_REPARSE_POINT: u32 = 0x0020_0000;
    /// `FILE_SHARE_READ | FILE_SHARE_WRITE`, without `FILE_SHARE_DELETE`: while the handle is
    /// open, nobody renames or deletes the directory.
    const SHARE_READ_WRITE: u32 = 0x1 | 0x2;
    const ATTRIBUTE_DIRECTORY: u32 = 0x10;
    const ATTRIBUTE_REPARSE_POINT: u32 = 0x400;

    /// The directory at `path` held open; `flags` are added to the backup semantics.
    fn pin(path: &Path, flags: u32) -> std::io::Result<fs::File> {
        use std::os::windows::fs::OpenOptionsExt;
        fs::OpenOptions::new()
            .read(true)
            .share_mode(Self::SHARE_READ_WRITE)
            .custom_flags(Self::BACKUP_SEMANTICS | flags)
            .open(path)
    }

    /// The directory at `path`, which the requester cannot change.
    fn open_trusted(path: &Path) -> std::io::Result<Self> {
        Ok(Self {
            chain: vec![std::rc::Rc::new(Self::pin(path, 0)?)],
            shown: path.to_path_buf(),
        })
    }

    /// Another handle of the same directory.
    fn duplicate(&self) -> std::io::Result<Self> {
        Ok(Self {
            chain: self.chain.clone(),
            shown: self.shown.clone(),
        })
    }

    /// The subdirectory `name`, held open; `None` when it does not exist, unless `create` makes
    /// it. A junction or a symbolic link there is `SeedError::Linked`.
    fn child_dir(&self, name: &std::ffi::OsStr, create: bool) -> Result<Option<Self>, SeedError> {
        use std::os::windows::fs::MetadataExt;
        let shown = self.shown.join(name);
        let opened = match Self::pin(&shown, Self::OPEN_REPARSE_POINT) {
            Ok(opened) => opened,
            Err(err) if err.kind() == std::io::ErrorKind::NotFound && create => {
                match self.make_dir(name) {
                    Ok(()) => {}
                    Err(err) if err.kind() == std::io::ErrorKind::AlreadyExists => {}
                    Err(err) => return Err(err.into()),
                }
                Self::pin(&shown, Self::OPEN_REPARSE_POINT)?
            }
            Err(err) if err.kind() == std::io::ErrorKind::NotFound => return Ok(None),
            Err(err) => return Err(err.into()),
        };
        let attributes = opened.metadata()?.file_attributes();
        if attributes & Self::ATTRIBUTE_REPARSE_POINT != 0 {
            return Err(SeedError::Linked(shown));
        }
        if attributes & Self::ATTRIBUTE_DIRECTORY == 0 {
            return Err(std::io::Error::new(
                std::io::ErrorKind::NotADirectory,
                format!("{} is not a directory", shown.display()),
            )
            .into());
        }
        let mut chain = self.chain.clone();
        chain.push(std::rc::Rc::new(opened));
        Ok(Some(Self { chain, shown }))
    }

    /// Whether anything, a symbolic link included, is at `name`.
    fn exists(&self, name: &std::ffi::OsStr) -> std::io::Result<bool> {
        match self.shown.join(name).symlink_metadata() {
            Ok(_) => Ok(true),
            Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(false),
            Err(err) => Err(err),
        }
    }

    /// A new directory `name`; an existing entry is an error.
    fn make_dir(&self, name: &std::ffi::OsStr) -> std::io::Result<()> {
        fs::create_dir(self.shown.join(name))
    }

    /// A new file `name`, open for writing; an existing entry, a symbolic link included, is an
    /// error.
    fn create_file(&self, name: &std::ffi::OsStr) -> std::io::Result<fs::File> {
        fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(self.shown.join(name))
    }

    /// A new symbolic link `name` to `target`, a directory link when `directory`.
    fn symlink(
        &self,
        target: &Path,
        name: &std::ffi::OsStr,
        directory: bool,
    ) -> std::io::Result<()> {
        if directory {
            std::os::windows::fs::symlink_dir(target, self.shown.join(name))
        } else {
            std::os::windows::fs::symlink_file(target, self.shown.join(name))
        }
    }

    /// Remove the entry `name` that is no directory.
    fn remove_file(&self, name: &std::ffi::OsStr) -> std::io::Result<()> {
        fs::remove_file(self.shown.join(name))
    }

    /// Remove this directory, the entry `name` of `parent`, with everything in it. Its own handle
    /// closes first, because it denies the deletion; `parent` stays held, and the removal follows
    /// no link in the last component.
    fn remove_tree(self, parent: &Self, name: &std::ffi::OsStr) -> std::io::Result<()> {
        drop(self);
        fs::remove_dir_all(parent.shown.join(name))
    }
}

impl Anchored {
    /// The directory `relative` below this one, each component through `child_dir`; `None` when a
    /// component does not exist, unless `create` makes it.
    fn walk(&self, relative: &Path, create: bool) -> Result<Option<Self>, SeedError> {
        let mut current = self.duplicate()?;
        for component in relative.components() {
            let Component::Normal(name) = component else {
                return Err(outside(relative).into());
            };
            match current.child_dir(name, create)? {
                Some(next) => current = next,
                None => return Ok(None),
            }
        }
        Ok(Some(current))
    }
}

/// The error of a destination that is not a plain relative path.
fn outside(relative: &Path) -> std::io::Error {
    std::io::Error::new(
        std::io::ErrorKind::InvalidInput,
        format!("{} is not a plain relative path", relative.display()),
    )
}

/// The metadata of the source `from`; `None` when it is not to be seeded. A source that is no
/// regular file, directory or symbolic link is an error.
fn seedable(from: &Path) -> Result<Option<fs::Metadata>, SeedError> {
    let meta = from.symlink_metadata()?;
    if meta.file_type().is_symlink() || meta.is_dir() {
        return Ok(Some(meta));
    }
    if !meta.is_file() {
        // Opening a FIFO without a writer would block the runtime.
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            format!("{} is not a regular file", from.display()),
        )
        .into());
    }
    if meta.len() == 0 && meta.permissions().readonly() {
        // An empty read-only file is a sandbox mount mask, not installed content.
        return Ok(None);
    }
    Ok(Some(meta))
}

/// Copy `from` to `relative` below the held `worktree` (a file, a symbolic link as a link, a
/// directory recursively) unless the destination already exists: a tracked or earlier seeded path
/// is never overwritten. A symbolic link among the existing parents of the destination is
/// `SeedError::Linked`, found before `skip` runs; every write and removal then goes through held
/// directories, so a parent that becomes a link later changes nothing outside the worktree.
fn seed_path(
    worktree: &Anchored,
    from: &Path,
    relative: &Path,
    skip: &dyn Fn(&Path) -> bool,
) -> Result<bool, SeedError> {
    let (Some(parents), Some(name)) = (relative.parent(), relative.file_name()) else {
        return Err(outside(relative).into());
    };
    let parent = worktree.walk(parents, false)?;
    if skip(from) {
        return Ok(false);
    }
    if let Some(parent) = &parent
        && parent.exists(name)?
    {
        return Ok(false);
    }
    let Some(meta) = seedable(from)? else {
        return Ok(false);
    };
    let parent = match parent {
        Some(parent) => parent,
        None => worktree.walk(parents, true)?.ok_or_else(|| {
            std::io::Error::new(
                std::io::ErrorKind::NotFound,
                format!("{} could not be created", parents.display()),
            )
        })?,
    };
    seed_into(&parent, name, from, &meta, skip)
}

/// `seed_path` for the entry `name` of the held directory `parent`.
fn seed_child(
    parent: &Anchored,
    name: &std::ffi::OsStr,
    from: &Path,
    skip: &dyn Fn(&Path) -> bool,
) -> Result<bool, SeedError> {
    if skip(from) || parent.exists(name)? {
        return Ok(false);
    }
    match seedable(from)? {
        Some(meta) => seed_into(parent, name, from, &meta, skip),
        None => Ok(false),
    }
}

/// Write the copy of `from`, whose metadata is `meta`, as the new entry `name` of `parent`.
fn seed_into(
    parent: &Anchored,
    name: &std::ffi::OsStr,
    from: &Path,
    meta: &fs::Metadata,
    skip: &dyn Fn(&Path) -> bool,
) -> Result<bool, SeedError> {
    if meta.file_type().is_symlink() {
        let target = fs::read_link(from)?;
        parent.symlink(&target, name, from.is_dir())?;
        return Ok(true);
    }
    if meta.is_dir() {
        parent.make_dir(name)?;
        let made = parent.child_dir(name, false)?.ok_or_else(|| {
            std::io::Error::new(
                std::io::ErrorKind::NotFound,
                format!("{} disappeared", parent.shown.join(name).display()),
            )
        })?;
        let filled = fs::read_dir(from)
            .map_err(SeedError::from)
            .and_then(|entries| {
                for entry in entries {
                    let entry = entry?;
                    seed_child(&made, &entry.file_name(), &entry.path(), skip)?;
                }
                Ok(())
            });
        if let Err(err) = filled {
            // A partly filled directory would pass for a seeded one in every later request.
            let _ = made.remove_tree(parent, name);
            return Err(err);
        }
        return Ok(true);
    }
    // The source opens before the destination exists, so an unreadable source leaves nothing.
    let mut source = fs::File::open(from)?;
    let mut file = parent.create_file(name)?;
    let written = std::io::copy(&mut source, &mut file)
        .and_then(|_| file.set_permissions(meta.permissions()));
    if let Err(err) = written {
        // A partial file would pass for a seeded one in every later request.
        drop(file);
        let _ = parent.remove_file(name);
        return Err(err.into());
    }
    Ok(true)
}

/// The paths of `relatives` (repository-relative, spelled with `/`) that the main checkout at
/// `root` ignores, asked in one `git check-ignore`. Git refuses the whole batch for one path beyond
/// a symbolic link, so such a path is never asked and counts as not ignored; a Git that cannot
/// answer ignores nothing.
fn git_ignored(root: &Path, relatives: &[String]) -> BTreeSet<String> {
    let input: Vec<u8> = relatives
        .iter()
        .filter(|relative| {
            let parent = Path::new(relative.as_str())
                .parent()
                .unwrap_or(Path::new(""));
            matches!(first_link(root, parent), Ok(None))
        })
        .flat_map(|relative| relative.bytes().chain([0]))
        .collect();
    if input.is_empty() {
        return BTreeSet::new();
    }
    let mut command = guarded(root);
    command.args(["check-ignore", "-z", "--stdin"]);
    match run_with_input(command, &input) {
        // Exit code 1: Git ignores none of the paths.
        Ok(output) if matches!(output.status.code(), Some(0 | 1)) => {
            String::from_utf8_lossy(&output.stdout)
                .split('\0')
                .filter(|name| !name.is_empty())
                // A backslash separates components only on Windows; elsewhere it is part of a name.
                .map(|name| {
                    if cfg!(windows) {
                        name.replace('\\', "/")
                    } else {
                        name.to_owned()
                    }
                })
                .collect()
        }
        _ => BTreeSet::new(),
    }
}

/// Seed `worktree` with the agent runtime installed in the main checkout at `root`; returns the
/// top-level paths it copied, repository-relative.
fn seed_agent_runtime(root: &Path, worktree: &Path) -> Result<Vec<String>, ErrorBody> {
    let harness = root.join(".harness");
    let orchestration = harness.join("orchestration");
    let skip = |path: &Path| {
        let name = path
            .file_name()
            .and_then(|name| name.to_str())
            .unwrap_or_default();
        (path.parent() == Some(harness.as_path())
            && (NOT_SEEDED_HARNESS.contains(&name) || name.contains(".pre-")))
            || (path.parent() == Some(orchestration.as_path())
                && NOT_SEEDED_ORCHESTRATION.contains(&name))
            || name == "__pycache__"
    };
    let mut entries: Vec<String> = SEEDED_CLAUDE
        .iter()
        .map(|name| format!(".claude/{name}"))
        .collect();
    entries.push(".agents".to_owned());
    entries.extend(SEEDED_HOOK_SETTINGS.map(str::to_owned));
    if let Ok(listing) = fs::read_dir(&harness) {
        for entry in listing.flatten() {
            // A name that is not UTF-8 is no installed runtime and cannot be asked of Git.
            if let Some(name) = entry.file_name().to_str() {
                entries.push(format!(".harness/{name}"));
            }
        }
    }
    entries.retain(|relative| root.join(relative).symlink_metadata().is_ok());
    // Only a path Git ignores is runtime state of the checkout: seeding anything else would put
    // untracked files into the worktree that `worktree commit` then stages.
    let ignored = git_ignored(root, &entries);
    let failure = |relative: &str, error: SeedError| match error {
        SeedError::Linked(link) => ErrorBody::new(
            ErrorCode::PolicyDenied,
            FailureDomain::Policy,
            false,
            format!(
                "the worktree {} was created, but seeding its agent runtime from {} would cross the symbolic link {}",
                worktree.display(),
                relative,
                link.display()
            ),
            "remove the symbolic link from the worktree, then repeat the request",
        ),
        SeedError::Io(error) => refused(
            format!(
                "the worktree {} was created, but its agent runtime could not be seeded from {}: {error}",
                worktree.display(),
                relative
            ),
            "check the file permissions of the main checkout's .claude and .harness, then repeat the request",
        ),
    };
    // The worktree is reached from the trusted root through held directories, so a worktree
    // that the requester swapped for a link is refused, never written through.
    let held = worktree
        .strip_prefix(root)
        .map_err(|_| SeedError::Io(outside(worktree)))
        .and_then(|below| {
            Anchored::open_trusted(root)
                .map_err(SeedError::from)?
                .walk(below, false)
        })
        .and_then(|held| {
            held.ok_or_else(|| {
                std::io::Error::new(
                    std::io::ErrorKind::NotFound,
                    format!("{} does not exist", worktree.display()),
                )
                .into()
            })
        })
        .map_err(|error| failure(".", error))?;
    let mut seeded = Vec::new();
    for relative in entries {
        if !ignored.contains(&relative) {
            continue;
        }
        let from = root.join(&relative);
        let copied = seed_path(&held, &from, Path::new(&relative), &skip)
            .map_err(|error| failure(&relative, error))?;
        if copied {
            seeded.push(relative);
        }
    }
    seeded.sort();
    Ok(seeded)
}

/// `worktree.create`: a worktree at `path` below `.harness/.sandboxes/worktrees` on the new branch
/// `branch` that starts at the commit `base`. A repeated request answers `"created": false`, and a
/// branch that an interrupted attempt left at the base without a worktree is checked out.
pub(crate) fn create(
    state_dir: Option<&Path>,
    payload: Option<&Value>,
) -> Result<Value, ErrorBody> {
    let [raw_path, branch, base] =
        string_fields("worktree.create", payload, ["path", "branch", "base"])?;
    let repo = repository(state_dir)?;
    let path = managed_path(&repo, raw_path, &[SANDBOX_ROOT])?;
    check_branch(&repo, branch)?;
    let base_sha = named_commit(git(&repo), "base", base)?;
    let branch_ref = format!("refs/heads/{branch}");
    let answer = |head: &str, created: bool| -> Result<Value, ErrorBody> {
        let seeded = seed_agent_runtime(&repo.root, &path)?;
        Ok(json!({
            "path": path.to_string_lossy(),
            "branch": branch,
            "head": head,
            "created": created,
            "seeded": seeded,
        }))
    };

    let worktrees = listed(&repo)?;
    let mut holders = worktrees
        .iter()
        .filter(|worktree| worktree.branch.as_deref() == Some(branch_ref.as_str()));
    // A repeated request: the worktree is already there on its branch.
    if let Some(found) = holders
        .clone()
        .find(|found| found.path == path && !found.prunable)
    {
        return answer(&found.head, false);
    }
    match vacant(&path) {
        Ok(true) => {}
        Ok(false) => {
            return Err(refused(
                format!(
                    "the path {} exists and is not an empty directory",
                    path.display()
                ),
                "name a path that does not exist yet, or empty the directory, then repeat the request",
            ));
        }
        Err(err) => {
            return Err(refused(
                format!("the path {} cannot be inspected: {err}", path.display()),
                "make the path readable for the runtime, or name another path, then repeat the request",
            ));
        }
    }
    let mut add = git(&repo);
    add.args(["worktree", "add"]);
    match (commit_of(git(&repo), &branch_ref)?, holders.next()) {
        (None, _) => {
            add.args(["--no-track", "-b", branch])
                .arg(&path)
                .arg(&base_sha);
        }
        // An earlier attempt created the branch and stopped before the worktree.
        (Some(tip), None) if tip == base_sha => {
            add.arg(&path).arg(branch);
        }
        (Some(tip), None) => {
            return Err(refused(
                format!(
                    "the branch {branch:?} exists at another commit, {tip}, than the base {base_sha}"
                ),
                "name a new branch, or the base the branch points to, then repeat the request",
            )
            .with_fact("branch_head", tip));
        }
        (Some(tip), Some(holder)) => {
            return Err(refused(
                format!(
                    "the branch {branch:?} exists and is checked out elsewhere, in the worktree {}",
                    holder.path.display()
                ),
                "name a new branch, or remove the worktree that holds the branch, then repeat the request",
            )
            .with_fact("branch_head", tip));
        }
    }
    checked(add, || {
        format!(
            "git could not create the worktree {} on the branch {branch:?}",
            path.display()
        )
    })?;
    answer(&base_sha, true)
}

/// `worktree.remove`: remove the worktree at `path` below a managed root and keep its branch.
/// Nothing forces the removal: Git refuses a dirty or locked worktree, and so does this operation.
pub(crate) fn remove(
    state_dir: Option<&Path>,
    payload: Option<&Value>,
) -> Result<Value, ErrorBody> {
    let [raw_path] = string_fields("worktree.remove", payload, ["path"])?;
    let repo = repository(state_dir)?;
    let path = managed_path(&repo, raw_path, &[SANDBOX_ROOT, APPLICATION_ROOT])?;
    if !listed(&repo)?.iter().any(|worktree| worktree.path == path) {
        return Err(ErrorBody::new(
            ErrorCode::NotFound,
            FailureDomain::EnvironmentPreparation,
            false,
            format!("the repository has no worktree at {}", path.display()),
            "name the path of a worktree that `git worktree list` shows",
        ));
    }
    let mut command = git(&repo);
    command.args(["worktree", "remove"]).arg(&path);
    checked(command, || {
        format!("git refused to remove the worktree {}", path.display())
    })?;
    Ok(json!({"path": path.to_string_lossy(), "removed": true}))
}

/// The worktree at `raw` below a managed root that `git worktree list` shows, with the
/// administrative directory the main repository keeps for it.
fn registered(repo: &Repository, raw: &str) -> Result<(Checkout, Listed), ErrorBody> {
    let path = managed_path(repo, raw, &[SANDBOX_ROOT, APPLICATION_ROOT])?;
    let Some(worktree) = listed(repo)?
        .into_iter()
        .find(|worktree| worktree.path == path && !worktree.prunable)
    else {
        return Err(ErrorBody::new(
            ErrorCode::NotFound,
            FailureDomain::EnvironmentPreparation,
            false,
            format!("the repository has no worktree at {}", path.display()),
            "name the path of a worktree that `git worktree list` shows",
        ));
    };
    let git_dir = admin_dir(repo, &path)?;
    Ok((Checkout { path, git_dir }, worktree))
}

/// The administrative directory of the worktree at `path`: the entry
/// `<git common dir>/worktrees/<id>` whose `gitdir` file names `<path>/.git`. Only the metadata of
/// the main repository is read, never the gitfile in the worktree.
fn admin_dir(repo: &Repository, path: &Path) -> Result<PathBuf, ErrorBody> {
    let common = crate::paths::git_common_dir(&repo.root).map_err(|err| {
        ErrorBody::new(
            ErrorCode::InvariantViolation,
            FailureDomain::EnvironmentPreparation,
            false,
            format!(
                "the git directory of {} cannot be named: {err}",
                repo.root.display()
            ),
            err.remedy(),
        )
    })?;
    let entries = fs::read_dir(common.join("worktrees"));
    for entry in entries.into_iter().flatten().flatten() {
        let Ok(text) = fs::read_to_string(entry.path().join("gitdir")) else {
            continue;
        };
        let named = Path::new(text.trim_end_matches(['\n', '\r']));
        let names_path = named.file_name() == Some(".git".as_ref())
            && named
                .parent()
                .and_then(|dir| canonical(dir).ok())
                .is_some_and(|dir| dir == path);
        if names_path {
            return Ok(entry.path());
        }
    }
    Err(ErrorBody::new(
        ErrorCode::PolicyDenied,
        FailureDomain::Policy,
        false,
        format!(
            "the git directory of {} keeps no administrative directory for the worktree {}",
            repo.root.display(),
            path.display()
        ),
        "name the path of a worktree that `git worktree add` registered in the repository",
    ))
}

/// The short name of the branch the worktree at `path` has checked out; a detached HEAD is refused.
fn checked_out(path: &Path, worktree: &Listed) -> Result<String, ErrorBody> {
    let Some(branch_ref) = &worktree.branch else {
        return Err(refused(
            format!("the worktree {} has a detached HEAD", path.display()),
            "check out the issue branch in the worktree, then repeat the request",
        ));
    };
    Ok(branch_ref
        .strip_prefix("refs/heads/")
        .unwrap_or(branch_ref)
        .to_owned())
}

/// The project configuration the branch policy reads, relative to the repository root.
const PROJECT_FILE: &str = ".harness/project.json";

/// Refuse a branch that no worktree operation may change: an `integration/*` branch or the base
/// branch of the project, `base_branch` of `.harness/project.json`, or `master` and `main` when
/// the file or the field is missing. The client checks the same, but a requester can call the
/// operation directly. `branch_pattern` is not checked: the runtime has no regular expressions.
fn check_policy(repo: &Repository, path: &Path, branch: &str) -> Result<(), ErrorBody> {
    let denied = |why: String| {
        ErrorBody::new(
            ErrorCode::PolicyDenied,
            FailureDomain::Policy,
            false,
            why,
            "check out an issue branch in the worktree, never the base or an integration/* branch",
        )
    };
    let file = repo.root.join(PROJECT_FILE);
    let project = match fs::read_to_string(&file) {
        Ok(text) => Some(serde_json::from_str::<Value>(&text).map_err(|err| {
            denied(format!(
                "the project configuration {} is not JSON: {err}",
                file.display()
            ))
        })?),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => None,
        Err(err) => {
            return Err(denied(format!(
                "the project configuration {} cannot be read: {err}",
                file.display()
            )));
        }
    };
    let bases = match project.as_ref().and_then(|found| found.get("base_branch")) {
        None => vec!["master", "main"],
        Some(Value::String(base)) if !base.is_empty() => vec![base.as_str()],
        Some(_) => {
            return Err(denied(format!(
                "the base_branch of the project configuration {} is not a non-empty string",
                file.display()
            )));
        }
    };
    if branch.starts_with("integration/") || bases.contains(&branch) {
        return Err(denied(format!(
            "the worktree {} has the protected branch {branch:?} checked out",
            path.display()
        )));
    }
    Ok(())
}

/// The longest commit message `worktree.commit` accepts, in bytes.
const MAX_MESSAGE_BYTES: usize = 64 * 1024;

/// A `worktree.commit` payload.
struct CommitRequest<'a> {
    path: &'a str,
    message: &'a str,
    /// The paths to stage, each read literally; `None` stages every change of the worktree.
    pathspecs: Option<Vec<&'a str>>,
}

/// The fields of a `worktree.commit` payload: the string fields `path` and `message` and the
/// optional non-empty array of strings `pathspecs`.
fn commit_request(payload: Option<&Value>) -> Result<CommitRequest<'_>, ErrorBody> {
    let refuse = |detail: String| {
        ErrorBody::malformed(
            detail,
            "send worktree.commit a payload object with the string fields path and message and, \
             optionally, pathspecs: a non-empty array of strings",
        )
    };
    let Some(Value::Object(members)) = payload else {
        return Err(refuse("worktree.commit needs a payload object".to_owned()));
    };
    if let Some(unknown) = members
        .keys()
        .find(|member| !["path", "message", "pathspecs"].contains(&member.as_str()))
    {
        return Err(refuse(format!("unknown payload field {unknown:?}")));
    }
    let text = |field: &str| {
        members
            .get(field)
            .and_then(Value::as_str)
            .ok_or_else(|| refuse(format!("the payload field {field:?} must be a string")))
    };
    let path = text("path")?;
    if path.chars().any(char::is_control) {
        return Err(refuse(
            "the payload field \"path\" holds a control character".to_owned(),
        ));
    }
    let message = text("message")?;
    if message.trim().is_empty() {
        return Err(refuse("the commit message is empty".to_owned()));
    }
    if message.len() > MAX_MESSAGE_BYTES {
        return Err(refuse(format!(
            "the commit message is longer than {MAX_MESSAGE_BYTES} bytes"
        )));
    }
    // A line break and a tab belong to a commit message; no other control character does.
    if message
        .chars()
        .any(|found| found.is_control() && found != '\n' && found != '\t')
    {
        return Err(refuse(
            "the commit message holds a control character other than a line break or a tab"
                .to_owned(),
        ));
    }
    let pathspecs = match members.get("pathspecs") {
        None => None,
        Some(Value::Array(items)) if !items.is_empty() => Some(
            items
                .iter()
                .map(|item| match item.as_str() {
                    Some(spec) if !spec.is_empty() && !spec.chars().any(char::is_control) => {
                        Ok(spec)
                    }
                    _ => Err(refuse(
                        "every pathspec must be a non-empty string without a control character"
                            .to_owned(),
                    )),
                })
                .collect::<Result<Vec<_>, _>>()?,
        ),
        Some(_) => {
            return Err(refuse(
                "the payload field \"pathspecs\" must be a non-empty array of strings".to_owned(),
            ));
        }
    };
    for spec in pathspecs.iter().flatten() {
        // Not `is_absolute()`: on Windows a rooted path without a drive ("/etc/passwd") and a
        // drive-relative one ("C:x") are both relative to it, and both leave the worktree.
        if Path::new(spec)
            .components()
            .any(|component| !matches!(component, Component::Normal(_) | Component::CurDir))
        {
            return Err(ErrorBody::new(
                ErrorCode::PolicyDenied,
                FailureDomain::Policy,
                false,
                format!("the pathspec {spec:?} is not inside the worktree"),
                "name paths relative to the worktree root, without `..`",
            ));
        }
    }
    Ok(CommitRequest {
        path,
        message,
        pathspecs,
    })
}

/// The output of `command` fed `input` on its standard input; an error when Git cannot start.
fn run_with_input(mut command: Command, input: &[u8]) -> Result<Output, ErrorBody> {
    use std::io::Write;

    let cannot_start = |err: std::io::Error| {
        ErrorBody::new(
            ErrorCode::Internal,
            FailureDomain::Tooling,
            false,
            format!("git cannot start: {err}"),
            "install git on the PATH of the runtime, then repeat the request",
        )
    };
    let mut child = command
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(cannot_start)?;
    // A Git that answers line by line (`check-ignore --stdin`) fills its output pipe while it still
    // reads, so the input goes from its own thread while this one collects the output. A write
    // error means Git stopped early: a failed Git explains itself through its exit status, but a
    // Git that succeeded never saw the whole input.
    let stdin = child.stdin.take();
    let (written, output) = std::thread::scope(|scope| {
        let writer = scope.spawn(move || stdin.map_or(Ok(()), |mut stdin| stdin.write_all(input)));
        let output = child.wait_with_output();
        let written = writer
            .join()
            .unwrap_or_else(|_| Err(std::io::Error::other("the input writer panicked")));
        (written, output)
    });
    let output = output.map_err(cannot_start)?;
    match written {
        Err(err) if output.status.success() => Err(ErrorBody::new(
            ErrorCode::Internal,
            FailureDomain::Tooling,
            false,
            format!("git exited without reading its whole input: {err}"),
            "repeat the request; if it fails again, check the git installation of the runtime",
        )),
        _ => Ok(output),
    }
}

/// `worktree.commit`: stage the changes of the worktree at `path` below a managed root, all of
/// them or the paths `pathspecs` names, and commit the index on the branch the worktree has
/// checked out. Git takes the author from its own configuration; the hooks and the fsmonitor are
/// off, and the message reaches Git on its standard input, never as an argument.
pub(crate) fn commit(
    state_dir: Option<&Path>,
    payload: Option<&Value>,
) -> Result<Value, ErrorBody> {
    let request = commit_request(payload)?;
    let repo = repository(state_dir)?;
    let (checkout, worktree) = registered(&repo, request.path)?;
    let path = &checkout.path;
    if let Some(kind) = underway(&checkout)? {
        return Err(refused(
            format!(
                "a {} is stopped in the worktree {}",
                kind.name(),
                path.display()
            ),
            "finish it with its own continue action, which commits the resolution, or abort it",
        ));
    }
    let branch = checked_out(path, &worktree)?;
    check_policy(&repo, path, &branch)?;

    let mut add = git_at(&checkout);
    add.args(["add", "--all", "--"]);
    for spec in request.pathspecs.iter().flatten() {
        add.arg(format!(":(literal){spec}"));
    }
    checked(add, || {
        format!(
            "git could not stage the changes of the worktree {}",
            path.display()
        )
    })?;
    let mut staged = git_at(&checkout);
    staged.args(["diff", "--cached", "--quiet"]);
    let output = run(staged)?;
    match output.status.code() {
        Some(1) => {}
        Some(0) => {
            return Err(refused(
                format!("the worktree {} has no change to commit", path.display()),
                "change a file of the worktree, or name the changed paths, then repeat the request",
            ));
        }
        _ => {
            return Err(git_failure(
                format!(
                    "git could not compare the index of the worktree {}",
                    path.display()
                ),
                &output,
            ));
        }
    }
    let mut command = git_at(&checkout);
    command.args(["commit", "--quiet", "--no-verify", "--file=-"]);
    let output = run_with_input(command, request.message.as_bytes())?;
    if !output.status.success() {
        return Err(git_failure(
            format!(
                "git could not commit in the worktree {} on the branch {branch:?}",
                path.display()
            ),
            &output,
        ));
    }
    let mut head = git_at(&checkout);
    head.args(["rev-parse", "HEAD"]);
    let head = checked(head, || {
        format!(
            "git could not read the new commit of the worktree {}",
            path.display()
        )
    })?;
    Ok(json!({
        "path": path.to_string_lossy(),
        "branch": branch,
        "head": head,
        "committed": true,
    }))
}

/// A Git operation that stops on a conflict and is finished by later requests.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Underway {
    Rebase,
    Merge,
}

impl Underway {
    fn name(self) -> &'static str {
        match self {
            Self::Rebase => "rebase",
            Self::Merge => "merge",
        }
    }
}

/// The string fields of a payload object, each named in `allowed`. No value holds a control
/// character, so none reaches an argument of Git or a line of its output.
fn text_fields<'a>(
    operation: &str,
    payload: Option<&'a Value>,
    allowed: &[&str],
) -> Result<BTreeMap<&'a str, &'a str>, ErrorBody> {
    let refuse = |detail: String| {
        ErrorBody::malformed(
            detail,
            format!(
                "send {operation} a payload object whose fields are strings among {}",
                allowed.join(", ")
            ),
        )
    };
    let Some(Value::Object(members)) = payload else {
        return Err(refuse(format!("{operation} needs a payload object")));
    };
    let mut fields = BTreeMap::new();
    for (name, value) in members {
        if !allowed.contains(&name.as_str()) {
            return Err(refuse(format!("unknown payload field {name:?}")));
        }
        match value.as_str() {
            Some(text) if text.chars().any(char::is_control) => {
                return Err(refuse(format!(
                    "the payload field {name:?} holds a control character"
                )));
            }
            Some(text) => {
                fields.insert(name.as_str(), text);
            }
            None => {
                return Err(refuse(format!(
                    "the payload field {name:?} must be a string"
                )));
            }
        }
    }
    Ok(fields)
}

/// Check the fields an action of `operation` takes: each of `needed` is present and no other
/// field beside `path`, `action` and the fields of `optional`.
fn action_fields(
    operation: &str,
    action: &str,
    fields: &BTreeMap<&str, &str>,
    needed: &[&str],
    optional: &[&str],
) -> Result<(), ErrorBody> {
    let refuse = |detail: String| {
        ErrorBody::malformed(
            detail,
            format!(
                "the action {action:?} of {operation} takes path and action{}{}",
                needed
                    .iter()
                    .map(|name| format!(", {name}"))
                    .collect::<String>(),
                optional
                    .iter()
                    .map(|name| format!(", optionally {name}"))
                    .collect::<String>()
            ),
        )
    };
    if let Some(extra) = fields.keys().find(|name| {
        !["path", "action"].contains(name) && !needed.contains(name) && !optional.contains(name)
    }) {
        return Err(refuse(format!(
            "the action {action:?} takes no field {extra:?}"
        )));
    }
    if let Some(missing) = needed.iter().find(|name| !fields.contains_key(*name)) {
        return Err(refuse(format!(
            "the action {action:?} needs the field {missing:?}"
        )));
    }
    Ok(())
}

/// The operation that is stopped in the worktree at `path`, if any. Its state files are inside
/// the administrative directory of the worktree, so no Git call names them.
fn underway(checkout: &Checkout) -> Result<Option<Underway>, ErrorBody> {
    for (name, kind) in [
        ("rebase-merge", Underway::Rebase),
        ("rebase-apply", Underway::Rebase),
        ("MERGE_HEAD", Underway::Merge),
    ] {
        match fs::exists(checkout.git_dir.join(name)) {
            Ok(true) => return Ok(Some(kind)),
            Ok(false) => {}
            Err(err) => {
                return Err(refused(
                    format!(
                        "the {name} file of the worktree {} cannot be inspected: {err}",
                        checkout.path.display()
                    ),
                    "make the git directory of the repository readable for the runtime, then repeat the request",
                ));
            }
        }
    }
    Ok(None)
}

/// A Git command in the worktree that may stop for a resolution: no editor ever opens, and the
/// message Git prepared is kept.
fn resumable(checkout: &Checkout) -> Command {
    let mut command = git_at(checkout);
    command.env("GIT_EDITOR", ":");
    command
}

/// The answer after `output` of a step of `kind` in the worktree at `path`. A step that stopped
/// with the operation still underway is an answer with `in_progress: true`, the unmerged paths in
/// `conflicts` and what Git printed in `git_output`; a step that failed otherwise is an error.
fn step_answer(
    checkout: &Checkout,
    kind: Underway,
    output: &Output,
    failed: impl FnOnce() -> String,
) -> Result<Value, ErrorBody> {
    let path = &checkout.path;
    let in_progress = underway(checkout)? == Some(kind);
    if !output.status.success() && !in_progress {
        return Err(git_failure(failed(), output));
    }
    let mut unmerged = git_at(checkout);
    unmerged.args(["diff", "--name-only", "--diff-filter=U", "-z"]);
    let unmerged = checked(unmerged, || {
        format!(
            "git could not list the conflicts of the worktree {}",
            path.display()
        )
    })?;
    let conflicts: Vec<&str> = unmerged
        .split('\0')
        .filter(|name| !name.is_empty())
        .collect();
    let mut head = git_at(checkout);
    head.args(["rev-parse", "HEAD"]);
    let head = checked(head, || {
        format!("git could not read HEAD of the worktree {}", path.display())
    })?;
    let mut branch = git_at(checkout);
    branch.args(["symbolic-ref", "--quiet", "--short", "HEAD"]);
    let branch = run(branch)?;
    let branch = branch
        .status
        .success()
        .then(|| String::from_utf8_lossy(&branch.stdout).trim().to_owned());
    let printed = if in_progress {
        let text = format!(
            "{}\n{}",
            String::from_utf8_lossy(&output.stdout).trim(),
            String::from_utf8_lossy(&output.stderr).trim()
        );
        Some(
            text.trim()
                .chars()
                .take(MAX_STDERR_CHARS)
                .collect::<String>(),
        )
    } else {
        None
    };
    Ok(json!({
        "path": path.to_string_lossy(),
        "branch": branch,
        "head": head,
        "in_progress": in_progress,
        "conflicts": conflicts,
        "git_output": printed,
    }))
}

/// Refuse to start `kind` while an operation is stopped, or to resume `kind` when it is not.
fn expect_underway(checkout: &Checkout, kind: Underway, starting: bool) -> Result<(), ErrorBody> {
    let path = &checkout.path;
    let found = underway(checkout)?;
    match (starting, found) {
        (true, None) => Ok(()),
        (true, Some(other)) => Err(refused(
            format!(
                "a {} is stopped in the worktree {}",
                other.name(),
                path.display()
            ),
            "continue or abort the stopped operation first, then repeat the request",
        )),
        (false, Some(other)) if other == kind => Ok(()),
        (false, _) => Err(refused(
            format!(
                "no {} is stopped in the worktree {}",
                kind.name(),
                path.display()
            ),
            "start the operation first, or send the action of the operation that is stopped",
        )),
    }
}

/// Stage every change of the worktree at `path`: the resolutions of a stopped operation.
fn stage_all(checkout: &Checkout) -> Result<(), ErrorBody> {
    let path = &checkout.path;
    let mut add = git_at(checkout);
    add.args(["add", "--all"]);
    checked(add, || {
        format!(
            "git could not stage the changes of the worktree {}",
            path.display()
        )
    })
    .map(drop)
}

/// A Git operation that stops on a conflict, as a request drives it: the payload fields it takes,
/// the fields of its `start` action and the actions that resume it.
struct Resumable {
    operation: &'static str,
    kind: Underway,
    fields: &'static [&'static str],
    start_needed: &'static [&'static str],
    start_optional: &'static [&'static str],
    resumes: &'static [&'static str],
}

/// One request step of `spec` in the worktree its payload names. `start` checks the branch policy
/// and that nothing is stopped, then `begin` adds the arguments of the start to the Git command; a
/// resuming action needs the operation stopped, and `continue` first stages the resolutions.
fn resumable_step(
    spec: &Resumable,
    state_dir: Option<&Path>,
    payload: Option<&Value>,
    begin: impl FnOnce(&Checkout, &BTreeMap<&str, &str>, &mut Command) -> Result<(), ErrorBody>,
) -> Result<Value, ErrorBody> {
    let operation = spec.operation;
    let fields = text_fields(operation, payload, spec.fields)?;
    let [raw_path, action] = required(operation, &fields, ["path", "action"])?;
    let repo = repository(state_dir)?;
    let (checkout, worktree) = registered(&repo, raw_path)?;
    let path = &checkout.path;
    let mut command = resumable(&checkout);
    command.arg(spec.kind.name());
    if action == "start" {
        action_fields(
            operation,
            action,
            &fields,
            spec.start_needed,
            spec.start_optional,
        )?;
        let branch = checked_out(path, &worktree)?;
        check_policy(&repo, path, &branch)?;
        expect_underway(&checkout, spec.kind, true)?;
        begin(&checkout, &fields, &mut command)?;
    } else if spec.resumes.contains(&action) {
        action_fields(operation, action, &fields, &[], &[])?;
        expect_underway(&checkout, spec.kind, false)?;
        if action == "continue" {
            stage_all(&checkout)?;
        }
        command.arg(format!("--{action}"));
    } else {
        return Err(ErrorBody::malformed(
            format!("{operation} has no action {action:?}"),
            format!("send one of the actions start, {}", spec.resumes.join(", ")),
        ));
    }
    let output = run(command)?;
    step_answer(&checkout, spec.kind, &output, || {
        format!(
            "git could not {action} the {} in the worktree {}",
            spec.kind.name(),
            path.display()
        )
    })
}

/// `worktree.rebase`: `start` rebases the branch of the worktree at `path`, the commits above
/// `upstream`, onto `onto`; `continue` stages the resolutions and goes on, `skip` drops the commit
/// that stopped, and `abort` restores the branch. Autostash and the update of other branches are
/// off, so the rebase changes only this worktree and its branch.
pub(crate) fn rebase(
    state_dir: Option<&Path>,
    payload: Option<&Value>,
) -> Result<Value, ErrorBody> {
    const SPEC: Resumable = Resumable {
        operation: "worktree.rebase",
        kind: Underway::Rebase,
        fields: &["path", "action", "onto", "upstream"],
        start_needed: &["onto", "upstream"],
        start_optional: &[],
        resumes: &["continue", "skip", "abort"],
    };
    resumable_step(&SPEC, state_dir, payload, |checkout, fields, command| {
        let [onto, upstream] = required(SPEC.operation, fields, ["onto", "upstream"])?;
        let onto = named_commit(git_at(checkout), "onto", onto)?;
        let upstream = named_commit(git_at(checkout), "upstream", upstream)?;
        command
            .args(["--no-autostash", "--no-update-refs", "--onto"])
            .arg(onto)
            .arg(upstream);
        Ok(())
    })
}

/// `worktree.merge`: `start` merges the commit `revision` into the branch of the worktree at
/// `path`, with Git's message or with `message`; `continue` stages the resolutions and commits
/// the merge, and `abort` restores the branch. Autostash is off.
pub(crate) fn merge(state_dir: Option<&Path>, payload: Option<&Value>) -> Result<Value, ErrorBody> {
    const SPEC: Resumable = Resumable {
        operation: "worktree.merge",
        kind: Underway::Merge,
        fields: &["path", "action", "revision", "message"],
        start_needed: &["revision"],
        start_optional: &["message"],
        resumes: &["continue", "abort"],
    };
    resumable_step(&SPEC, state_dir, payload, |checkout, fields, command| {
        let [revision] = required(SPEC.operation, fields, ["revision"])?;
        let revision = named_commit(git_at(checkout), "revision", revision)?;
        command.args(["--no-edit", "--no-autostash"]);
        if let Some(message) = fields.get("message") {
            if message.trim().is_empty() {
                return Err(ErrorBody::malformed(
                    "the merge message is empty",
                    "send a non-empty message, or omit it for Git's message",
                ));
            }
            if message.len() > MAX_MESSAGE_BYTES {
                return Err(ErrorBody::malformed(
                    format!("the merge message is longer than {MAX_MESSAGE_BYTES} bytes"),
                    "send a shorter message, or omit it for Git's message",
                ));
            }
            command.arg("-m").arg(message);
        }
        command.arg(revision);
        Ok(())
    })
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::{AtomicUsize, Ordering};

    use super::*;

    /// Run Git in `dir` as a test author; the trimmed standard output.
    fn git_in(dir: &Path, args: &[&str]) -> String {
        let output = Command::new("git")
            .arg("-C")
            .arg(dir)
            .args([
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "core.hooksPath=/dev/null",
            ])
            .args(args)
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "git {args:?}: {}",
            String::from_utf8_lossy(&output.stderr)
        );
        String::from_utf8_lossy(&output.stdout).trim().to_owned()
    }

    /// A scratch Git repository with one commit on `main`, and the state directory of a runtime
    /// that serves it.
    struct Scratch {
        base: PathBuf,
        root: PathBuf,
        state_dir: PathBuf,
    }

    impl Scratch {
        fn new(name: &str) -> Self {
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            let n = NEXT.fetch_add(1, Ordering::Relaxed);
            let base =
                std::env::temp_dir().join(format!("hr-worktree-{name}-{}-{n}", std::process::id()));
            let _ = fs::remove_dir_all(&base);
            fs::create_dir_all(base.join("repo")).unwrap();
            let base = canonical(&base).unwrap();
            let root = base.join("repo");
            git_in(&root, &["init", "--quiet", "--initial-branch=main"]);
            let scratch = Self {
                state_dir: root.join(state::migrate::STATE_REL),
                base,
                root,
            };
            scratch.commit("one");
            scratch
        }

        /// One more commit on the branch of the main checkout; its id.
        fn commit(&self, text: &str) -> String {
            fs::write(self.root.join("README"), text).unwrap();
            git_in(&self.root, &["add", "README"]);
            git_in(&self.root, &["commit", "--quiet", "-m", text]);
            git_in(&self.root, &["rev-parse", "HEAD"])
        }

        /// A path below the managed root of `worktree.create`.
        fn managed(&self, name: &str) -> PathBuf {
            self.root.join(SANDBOX_ROOT).join(name)
        }

        fn create(&self, path: &Path, branch: &str, base: &str) -> Result<Value, ErrorBody> {
            create(
                Some(&self.state_dir),
                Some(&json!({"path": path, "branch": branch, "base": base})),
            )
        }

        fn remove(&self, path: &Path) -> Result<Value, ErrorBody> {
            remove(Some(&self.state_dir), Some(&json!({"path": path})))
        }

        /// A managed worktree on a new branch, and a repository identity that its commits use.
        fn worktree(&self, name: &str) -> PathBuf {
            self.worktree_on(name, &format!("feature/{name}"))
        }

        /// A managed worktree on the new branch `branch`, and a repository identity.
        fn worktree_on(&self, name: &str, branch: &str) -> PathBuf {
            for setting in [
                ["user.name", "Test"],
                ["user.email", "test@example.invalid"],
                ["commit.gpgsign", "false"],
            ] {
                git_in(&self.root, &["config", setting[0], setting[1]]);
            }
            let path = self.managed(name);
            self.create(&path, branch, "main").unwrap();
            path
        }

        fn commit_in(&self, payload: &Value) -> Result<Value, ErrorBody> {
            commit(Some(&self.state_dir), Some(payload))
        }

        fn rebase_in(&self, payload: &Value) -> Result<Value, ErrorBody> {
            rebase(Some(&self.state_dir), Some(payload))
        }

        fn merge_in(&self, payload: &Value) -> Result<Value, ErrorBody> {
            merge(Some(&self.state_dir), Some(payload))
        }

        /// A worktree whose branch changes `README` to `ours` while `main` changes it to
        /// `theirs`, and the base both start from.
        fn diverged(&self, name: &str, ours: &str, theirs: &str) -> (PathBuf, String) {
            let path = self.worktree(name);
            let base = git_in(&path, &["rev-parse", "HEAD"]);
            fs::write(path.join("README"), ours).unwrap();
            git_in(&path, &["commit", "--quiet", "-am", "feat: ours"]);
            self.commit(theirs);
            (path, base)
        }

        fn branch_exists(&self, branch: &str) -> bool {
            Command::new("git")
                .arg("-C")
                .arg(&self.root)
                .args(["show-ref", "--verify", "--quiet"])
                .arg(format!("refs/heads/{branch}"))
                .status()
                .unwrap()
                .success()
        }
    }

    impl Drop for Scratch {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.base);
        }
    }

    fn code(result: Result<Value, ErrorBody>) -> ErrorCode {
        result.unwrap_err().code
    }

    #[test]
    fn scratch_removes_its_directory_when_dropped() {
        let repo = Scratch::new("drop");
        let base = repo.base.clone();
        assert!(base.is_dir());

        drop(repo);

        assert!(!fs::exists(&base).unwrap(), "{} was left", base.display());
    }

    #[test]
    fn create_makes_the_worktree_on_a_new_branch_at_the_base() {
        let repo = Scratch::new("create");
        let base = repo.commit("two");
        let path = repo.managed("issue-1");

        let result = repo.create(&path, "feature/issue-1", "main").unwrap();

        assert_eq!(Path::new(result["path"].as_str().unwrap()), path);
        assert_eq!(result["branch"], "feature/issue-1");
        assert_eq!(result["head"], base.as_str());
        assert_eq!(result["created"], true);
        assert_eq!(base.len(), 40);
        assert_eq!(
            git_in(&repo.root, &["rev-parse", "refs/heads/feature/issue-1"]),
            base
        );
        assert_eq!(
            git_in(&path, &["symbolic-ref", "HEAD"]),
            "refs/heads/feature/issue-1"
        );
        assert_eq!(fs::read_to_string(path.join("README")).unwrap(), "two");
    }

    #[test]
    fn create_seeds_the_installed_agent_runtime_without_state() {
        let repo = Scratch::new("seed");
        fs::write(
            repo.root.join(".gitignore"),
            ".claude/hooks/\n.claude/agents/\n.claude/skills\n.claude/settings.local.json\n.harness/\n\
             .codex/\n.agents/hooks.json\n.grok/\n",
        )
        .unwrap();
        git_in(&repo.root, &["add", ".gitignore"]);
        git_in(&repo.root, &["commit", "--quiet", "-m", "ignore"]);
        let write = |relative: &str, text: &str| {
            let file = repo.root.join(relative);
            fs::create_dir_all(file.parent().unwrap()).unwrap();
            fs::write(file, text).unwrap();
        };
        write(".claude/hooks/test-author-preflight.sh", "#!/bin/bash\n");
        write(".claude/agents/test-author.md", "agent\n");
        write(".claude/settings.local.json", "{}\n");
        write(".codex/hooks.json", "{}\n");
        write(".codex/log/session.jsonl", "{}\n");
        write(".agents/hooks.json", "{}\n");
        write(".grok/hooks/agent-harness.json", "{}\n");
        write(".harness/project.json", "{\"test_runner\": \"pytest\"}\n");
        write(".harness/health/test_author.py", "print()\n");
        write(".harness/orchestration/roles/developer.md", "role\n");
        write(".harness/orchestration/state/ledger.json", "{}\n");
        write(".harness/orchestration/state-snapshots/old.json", "{}\n");
        write(".harness/.venv/bin/python", "binary\n");
        write(".harness/project.json.pre-2-0", "{}\n");
        // Not ignored: a file the worktree commit would stage, never runtime state.
        write(".claude/rules/r.md", "rule\n");
        write(".gemini/settings.json", "{}\n");
        #[cfg(unix)]
        std::os::unix::fs::symlink("../.harness/skills", repo.root.join(".claude/skills")).unwrap();
        let path = repo.managed("issue-1");

        let result = repo.create(&path, "feature/issue-1", "main").unwrap();

        for seeded in [
            ".claude/hooks/test-author-preflight.sh",
            ".claude/agents/test-author.md",
            ".claude/settings.local.json",
            ".codex/hooks.json",
            ".agents/hooks.json",
            ".grok/hooks/agent-harness.json",
            ".harness/project.json",
            ".harness/health/test_author.py",
            ".harness/orchestration/roles/developer.md",
        ] {
            assert!(path.join(seeded).is_file(), "{seeded} was not seeded");
        }
        for kept_out in [
            ".harness/orchestration/state",
            ".harness/orchestration/state-snapshots",
            ".harness/.venv",
            ".harness/project.json.pre-2-0",
            ".claude/rules",
            ".codex/log",
            ".gemini",
        ] {
            assert!(
                path.join(kept_out).symlink_metadata().is_err(),
                "{kept_out} was seeded"
            );
        }
        #[cfg(unix)]
        assert_eq!(
            fs::read_link(path.join(".claude/skills")).unwrap(),
            Path::new("../.harness/skills")
        );
        assert!(
            result["seeded"]
                .as_array()
                .unwrap()
                .contains(&json!(".claude/hooks"))
        );

        // A repeated request seeds nothing new and never overwrites a seeded file.
        fs::write(path.join(".harness/project.json"), "edited\n").unwrap();
        let again = repo.create(&path, "feature/issue-1", "main").unwrap();
        assert_eq!(again["created"], false);
        assert_eq!(again["seeded"], json!([]));
        assert_eq!(
            fs::read_to_string(path.join(".harness/project.json")).unwrap(),
            "edited\n"
        );
    }

    #[cfg(unix)]
    #[test]
    fn create_refuses_to_seed_through_a_symbolic_link_in_the_worktree() {
        let repo = Scratch::new("seed-link");
        fs::write(repo.root.join(".gitignore"), ".claude/hooks/\n").unwrap();
        git_in(&repo.root, &["add", ".gitignore"]);
        git_in(&repo.root, &["commit", "--quiet", "-m", "ignore"]);
        fs::create_dir_all(repo.root.join(".claude/hooks")).unwrap();
        fs::write(repo.root.join(".claude/hooks/x"), "hook\n").unwrap();
        let path = repo.managed("issue-1");
        repo.create(&path, "feature/issue-1", "main").unwrap();
        let outside = repo.base.join("outside");
        fs::create_dir_all(&outside).unwrap();
        fs::remove_dir_all(path.join(".claude")).unwrap();
        std::os::unix::fs::symlink(&outside, path.join(".claude")).unwrap();

        let error = repo.create(&path, "feature/issue-1", "main").unwrap_err();

        assert_eq!(error.code, ErrorCode::PolicyDenied, "{}", error.message);
        assert_eq!(error.domain, FailureDomain::Policy);
        assert_eq!(fs::read_dir(&outside).unwrap().count(), 0);
    }

    /// Seed `from` to `relative` below the existing directory `worktree`.
    fn seed(
        worktree: &Path,
        from: &Path,
        relative: &str,
        skip: &dyn Fn(&Path) -> bool,
    ) -> Result<bool, SeedError> {
        let held = Anchored::open_trusted(worktree).unwrap();
        seed_path(&held, from, Path::new(relative), skip)
    }

    /// The names in the directory `dir`, sorted.
    fn names(dir: &Path) -> Vec<String> {
        let mut found: Vec<String> = fs::read_dir(dir)
            .unwrap()
            .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
            .collect();
        found.sort();
        found
    }

    /// A `worktree` with the directory `x`, an empty `outside` and `source`, below a fresh base.
    fn swap_fixture(name: &str) -> (Scratch, PathBuf, PathBuf, PathBuf) {
        let repo = Scratch::new(name);
        let worktree = repo.base.join("worktree");
        fs::create_dir_all(worktree.join("x")).unwrap();
        let outside = repo.base.join("outside");
        fs::create_dir_all(&outside).unwrap();
        let source = repo.base.join("source");
        fs::create_dir_all(&source).unwrap();
        (repo, worktree, outside, source)
    }

    /// Replace `worktree/x` with a symbolic link to `outside`; the directory moves to `x-moved`.
    #[cfg(unix)]
    fn swap_for_link(worktree: &Path, outside: &Path) {
        fs::rename(worktree.join("x"), worktree.join("x-moved")).unwrap();
        std::os::unix::fs::symlink(outside, worktree.join("x")).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn seed_writes_nothing_outside_when_a_parent_becomes_a_symbolic_link_before_the_write() {
        let (_repo, worktree, outside, source) = swap_fixture("seed-swap-dir");
        let from = source.join("a");
        fs::create_dir_all(&from).unwrap();
        fs::write(from.join("one"), "1\n").unwrap();
        // The check of the destination has passed when `skip` runs; the write comes after it.
        let skip = |path: &Path| {
            if path == from {
                swap_for_link(&worktree, &outside);
            }
            false
        };

        let result = seed(&worktree, &from, "x/a", &skip);

        assert!(matches!(result, Ok(true)), "{result:?}");
        assert!(names(&outside).is_empty(), "{:?}", names(&outside));
        assert_eq!(
            fs::read_to_string(worktree.join("x-moved/a/one")).unwrap(),
            "1\n"
        );
    }

    #[cfg(unix)]
    #[test]
    fn seed_writes_no_file_outside_when_its_parent_becomes_a_symbolic_link_before_the_write() {
        let (_repo, worktree, outside, source) = swap_fixture("seed-swap-file");
        let from = source.join("f");
        fs::write(&from, "f\n").unwrap();
        let skip = |path: &Path| {
            if path == from {
                swap_for_link(&worktree, &outside);
            }
            false
        };

        let result = seed(&worktree, &from, "x/f", &skip);

        assert!(matches!(result, Ok(true)), "{result:?}");
        assert!(names(&outside).is_empty(), "{:?}", names(&outside));
        assert_eq!(
            fs::read_to_string(worktree.join("x-moved/f")).unwrap(),
            "f\n"
        );
    }

    #[cfg(unix)]
    #[test]
    fn seed_rollback_removes_nothing_through_a_component_that_became_a_symbolic_link() {
        let (_repo, worktree, outside, source) = swap_fixture("seed-rollback-link");
        let from = source.join("a");
        fs::create_dir_all(&from).unwrap();
        let pipe = from.join("pipe");
        assert!(
            Command::new("mkfifo")
                .arg(&pipe)
                .status()
                .unwrap()
                .success()
        );
        fs::create_dir_all(outside.join("a")).unwrap();
        fs::write(outside.join("a/victim"), "keep\n").unwrap();
        // The child swaps the parent of the destination for a link to `outside`; the FIFO then
        // fails the copy, and the rollback runs after the swap.
        let skip = |path: &Path| {
            if path == pipe {
                swap_for_link(&worktree, &outside);
            }
            false
        };

        let result = seed(&worktree, &from, "x/a", &skip);

        assert!(matches!(result, Err(SeedError::Io(_))), "{result:?}");
        assert_eq!(
            fs::read_to_string(outside.join("a/victim")).unwrap(),
            "keep\n"
        );
        assert_eq!(names(&outside), ["a"]);
        assert_eq!(names(&outside.join("a")), ["victim"]);
        assert!(
            worktree.join("x-moved/a").symlink_metadata().is_err(),
            "the rollback left the partly seeded directory behind"
        );
    }

    #[cfg(windows)]
    #[test]
    fn seed_holds_the_parent_of_the_destination_so_nobody_renames_it_before_the_write() {
        let (_repo, worktree, outside, source) = swap_fixture("seed-pinned");
        let from = source.join("a");
        fs::create_dir_all(&from).unwrap();
        fs::write(from.join("one"), "1\n").unwrap();
        // A parent that cannot be renamed cannot be replaced by a junction either.
        let renamed = std::cell::Cell::new(None);
        let skip = |path: &Path| {
            if path == from {
                renamed.set(Some(
                    fs::rename(worktree.join("x"), worktree.join("x-moved")).is_ok(),
                ));
            }
            false
        };

        let result = seed(&worktree, &from, "x/a", &skip);

        assert!(matches!(result, Ok(true)), "{result:?}");
        assert_eq!(renamed.get(), Some(false), "the held parent was renamed");
        assert_eq!(fs::read_to_string(worktree.join("x/a/one")).unwrap(), "1\n");
        assert!(names(&outside).is_empty(), "{:?}", names(&outside));
    }

    /// A scratch repository that ignores `.claude/hooks/` and has `file` there as `source`.
    #[cfg(unix)]
    fn with_hook(name: &str) -> (Scratch, PathBuf) {
        let repo = Scratch::new(name);
        fs::write(repo.root.join(".gitignore"), ".claude/hooks/\n").unwrap();
        git_in(&repo.root, &["add", ".gitignore"]);
        git_in(&repo.root, &["commit", "--quiet", "-m", "ignore"]);
        fs::create_dir_all(repo.root.join(".claude/hooks")).unwrap();
        let source = repo.root.join(".claude/hooks/file");
        (repo, source)
    }

    #[cfg(unix)]
    #[test]
    fn create_leaves_no_seeded_file_when_the_source_cannot_be_read() {
        use std::os::unix::fs::PermissionsExt;

        let (repo, source) = with_hook("seed-unreadable");
        fs::write(&source, "hook\n").unwrap();
        fs::set_permissions(&source, fs::Permissions::from_mode(0o000)).unwrap();
        if fs::File::open(&source).is_ok() {
            // A superuser reads any file: there is no unreadable source to test.
            return;
        }
        let path = repo.managed("issue-1");

        let error = repo.create(&path, "feature/issue-1", "main").unwrap_err();

        assert_eq!(
            error.code,
            ErrorCode::InvariantViolation,
            "{}",
            error.message
        );
        assert!(
            path.join(".claude/hooks").symlink_metadata().is_err(),
            "an empty seeded file or its directory was left behind"
        );
    }

    #[cfg(unix)]
    #[test]
    fn create_refuses_to_seed_a_source_that_is_no_regular_file() {
        let (repo, source) = with_hook("seed-fifo");
        let made = Command::new("mkfifo").arg(&source).status().unwrap();
        assert!(made.success());
        let path = repo.managed("issue-1");

        // Opening a FIFO without a writer would block the runtime forever.
        let error = repo.create(&path, "feature/issue-1", "main").unwrap_err();

        assert_eq!(
            error.code,
            ErrorCode::InvariantViolation,
            "{}",
            error.message
        );
        assert!(
            path.join(".claude/hooks").symlink_metadata().is_err(),
            "a partly seeded directory was left behind"
        );

        // Once the source is a regular file, a repeated request seeds it.
        fs::remove_file(&source).unwrap();
        fs::write(&source, "hook\n").unwrap();
        let again = repo.create(&path, "feature/issue-1", "main").unwrap();

        assert_eq!(again["created"], false);
        assert_eq!(
            fs::read_to_string(path.join(".claude/hooks/file")).unwrap(),
            "hook\n"
        );
    }

    #[cfg(unix)]
    #[test]
    fn create_seeds_the_other_paths_when_git_refuses_one_beyond_a_symbolic_link() {
        let repo = Scratch::new("seed-beyond-link");
        fs::write(repo.root.join(".gitignore"), ".claude/hooks/\n.harness/\n").unwrap();
        git_in(&repo.root, &["add", ".gitignore"]);
        git_in(&repo.root, &["commit", "--quiet", "-m", "ignore"]);
        let real = repo.base.join("claude");
        fs::create_dir_all(real.join("hooks")).unwrap();
        fs::write(real.join("hooks/x"), "hook\n").unwrap();
        std::os::unix::fs::symlink(&real, repo.root.join(".claude")).unwrap();
        fs::create_dir_all(repo.root.join(".harness")).unwrap();
        fs::write(repo.root.join(".harness/project.json"), "{}\n").unwrap();
        let path = repo.managed("issue-1");

        repo.create(&path, "feature/issue-1", "main").unwrap();

        assert!(path.join(".harness/project.json").is_file());
    }

    #[cfg(unix)]
    #[test]
    fn create_seeds_every_ignored_entry_however_many_and_however_named() {
        let repo = Scratch::new("seed-many");
        fs::write(repo.root.join(".gitignore"), ".harness/\n").unwrap();
        git_in(&repo.root, &["add", ".gitignore"]);
        git_in(&repo.root, &["commit", "--quiet", "-m", "ignore"]);
        let harness = repo.root.join(".harness");
        fs::create_dir_all(&harness).unwrap();
        // Far more than a pipe buffer holds, both as Git's input and as its answer.
        let names: Vec<String> = (0..3000)
            .map(|n| format!("entry-{n:04}-{}", "x".repeat(40)))
            .chain([r"back\slash".to_owned()])
            .collect();
        for name in &names {
            fs::write(harness.join(name), "x").unwrap();
        }
        let path = repo.managed("issue-1");

        repo.create(&path, "feature/issue-1", "main").unwrap();

        for name in &names {
            assert!(
                path.join(".harness").join(name).is_file(),
                "{name} was not seeded"
            );
        }
    }

    #[cfg(unix)]
    #[test]
    fn managed_path_and_vacant_fail_closed_on_an_error_other_than_not_found() {
        let scratch = Scratch::new("fail-closed");
        let repo = repository(Some(&scratch.state_dir)).unwrap();
        fs::create_dir_all(scratch.root.join(SANDBOX_ROOT)).unwrap();
        let file = scratch.managed("file");
        fs::write(&file, "not a directory").unwrap();

        let below = file.join("issue-1");
        let error = managed_path(&repo, below.to_str().unwrap(), &[SANDBOX_ROOT]).unwrap_err();

        assert_eq!(error.code, ErrorCode::PolicyDenied, "{}", error.message);
        assert_eq!(error.domain, FailureDomain::Policy);
        assert!(vacant(&file.join("x")).is_err());
        assert!(vacant(&scratch.managed("missing")).unwrap());
    }

    #[test]
    fn create_starts_the_branch_at_a_base_that_is_not_the_checked_out_commit() {
        let repo = Scratch::new("create-older");
        let first = git_in(&repo.root, &["rev-parse", "HEAD"]);
        repo.commit("two");
        let path = repo.managed("issue-1");

        let result = repo.create(&path, "feature/issue-1", &first).unwrap();

        assert_eq!(result["head"], first.as_str());
        assert_eq!(git_in(&path, &["rev-parse", "HEAD"]), first);
    }

    #[test]
    fn a_repeated_create_answers_created_false() {
        let repo = Scratch::new("repeat");
        let path = repo.managed("issue-1");
        let first = repo.create(&path, "feature/issue-1", "main").unwrap();

        let again = repo.create(&path, "feature/issue-1", "main").unwrap();

        assert_eq!(again["created"], false);
        assert_eq!(again["path"], first["path"]);
        assert_eq!(again["branch"], "feature/issue-1");
        assert_eq!(again["head"], first["head"]);
    }

    #[test]
    fn create_recovers_a_branch_at_the_base_without_a_worktree() {
        let repo = Scratch::new("recover");
        git_in(&repo.root, &["branch", "feature/issue-1", "main"]);
        let path = repo.managed("issue-1");

        let result = repo.create(&path, "feature/issue-1", "main").unwrap();

        assert_eq!(result["created"], true);
        assert_eq!(
            result["head"],
            git_in(&repo.root, &["rev-parse", "main"]).as_str()
        );
        assert_eq!(
            git_in(&path, &["symbolic-ref", "HEAD"]),
            "refs/heads/feature/issue-1"
        );
    }

    #[test]
    fn create_refuses_a_path_outside_its_managed_root() {
        let repo = Scratch::new("outside");
        let outside = [
            repo.base.join("elsewhere"),
            repo.root.join("elsewhere"),
            repo.root.join(SANDBOX_ROOT),
            repo.root
                .join(".harness/.sandboxes/worktrees-other/issue-1"),
            repo.managed("../issue-1"),
            repo.managed("issue-1/../../../../escaped"),
            repo.root.join(APPLICATION_ROOT).join("issue-1"),
            PathBuf::from(SANDBOX_ROOT).join("issue-1"),
        ];

        for path in outside {
            let error = repo
                .create(&path, "feature/issue-1", "main")
                .expect_err(&path.display().to_string());
            assert_eq!(error.code, ErrorCode::PolicyDenied, "{}", path.display());
            assert_eq!(error.domain, FailureDomain::Policy);
        }
        assert!(!repo.branch_exists("feature/issue-1"));
        assert!(!repo.base.join("elsewhere").exists());
        assert!(!repo.root.join("escaped").exists());
    }

    #[cfg(unix)]
    #[test]
    fn create_refuses_a_path_that_crosses_a_symbolic_link() {
        let repo = Scratch::new("symlink");
        let outside = repo.base.join("outside");
        fs::create_dir_all(&outside).unwrap();
        fs::create_dir_all(repo.root.join(SANDBOX_ROOT)).unwrap();
        std::os::unix::fs::symlink(&outside, repo.managed("link")).unwrap();

        let below = repo.create(&repo.managed("link/issue-1"), "feature/issue-1", "main");
        let itself = repo.create(&repo.managed("link"), "feature/issue-1", "main");

        assert_eq!(code(below), ErrorCode::PolicyDenied);
        assert_eq!(code(itself), ErrorCode::PolicyDenied);
        assert_eq!(fs::read_dir(&outside).unwrap().count(), 0);
        assert!(!repo.branch_exists("feature/issue-1"));
    }

    #[test]
    fn create_refuses_a_branch_or_a_base_that_reads_as_an_option() {
        let repo = Scratch::new("options");
        let path = repo.managed("issue-1");

        let branch = repo.create(&path, "--detach", "main");
        let base = repo.create(&path, "feature/issue-1", "--orphan");

        assert_eq!(code(branch), ErrorCode::MalformedRequest);
        assert_eq!(code(base), ErrorCode::MalformedRequest);
        assert!(!path.exists());
        assert!(!repo.branch_exists("feature/issue-1"));
    }

    #[test]
    fn create_refuses_a_name_that_is_no_literal_branch() {
        let repo = Scratch::new("branch-name");
        let path = repo.managed("issue-1");

        for branch in ["", "a..b", "with space", "@{-1}", "ends.lock"] {
            let refused = repo.create(&path, branch, "main");
            assert_eq!(code(refused), ErrorCode::MalformedRequest, "{branch:?}");
        }
        assert!(!path.exists());
    }

    #[test]
    fn create_answers_not_found_for_an_unknown_base() {
        let repo = Scratch::new("unknown-base");
        let path = repo.managed("issue-1");

        let error = repo
            .create(&path, "feature/issue-1", "no-such-base")
            .unwrap_err();

        assert_eq!(error.code, ErrorCode::NotFound);
        assert!(error.message.contains("no-such-base"), "{}", error.message);
        assert!(!path.exists());
        assert!(!repo.branch_exists("feature/issue-1"));
    }

    #[test]
    fn create_refuses_a_payload_it_does_not_define() {
        let repo = Scratch::new("payload");
        let path = repo.managed("issue-1");
        let payloads = [
            json!({"path": path, "branch": "feature/issue-1", "base": "main", "force": true}),
            json!({"path": path, "branch": "feature/issue-1"}),
            json!({"path": path, "branch": 1, "base": "main"}),
            json!({"path": path, "branch": "feature/issue-1", "base": "main\n--force"}),
            json!([path, "feature/issue-1", "main"]),
        ];

        for payload in payloads {
            let refused = create(Some(&repo.state_dir), Some(&payload));
            assert_eq!(code(refused), ErrorCode::MalformedRequest, "{payload}");
        }
        assert_eq!(
            code(create(Some(&repo.state_dir), None)),
            ErrorCode::MalformedRequest
        );
        assert!(!path.exists());
    }

    #[test]
    fn create_refuses_a_branch_that_exists_at_another_commit() {
        let repo = Scratch::new("other-commit");
        git_in(&repo.root, &["branch", "feature/issue-1", "main"]);
        repo.commit("two");
        let path = repo.managed("issue-1");

        let error = repo.create(&path, "feature/issue-1", "main").unwrap_err();

        assert_eq!(error.code, ErrorCode::InvariantViolation);
        assert!(
            error.message.contains("another commit"),
            "{}",
            error.message
        );
        assert!(!path.exists());
    }

    #[test]
    fn create_refuses_a_branch_that_another_worktree_has_checked_out() {
        let repo = Scratch::new("checked-out");
        repo.create(&repo.managed("issue-1"), "feature/issue-1", "main")
            .unwrap();
        let path = repo.managed("issue-2");

        let error = repo.create(&path, "feature/issue-1", "main").unwrap_err();

        assert_eq!(error.code, ErrorCode::InvariantViolation);
        assert!(
            error.message.contains("checked out elsewhere"),
            "{}",
            error.message
        );
        assert!(!path.exists());
    }

    #[test]
    fn create_refuses_a_path_that_is_not_an_empty_directory() {
        let repo = Scratch::new("occupied");
        let path = repo.managed("issue-1");
        fs::create_dir_all(&path).unwrap();
        fs::write(path.join("kept"), "mine").unwrap();
        let empty = repo.managed("issue-2");
        fs::create_dir_all(&empty).unwrap();

        let occupied = repo.create(&path, "feature/issue-1", "main");
        let created = repo.create(&empty, "feature/issue-2", "main").unwrap();

        assert_eq!(code(occupied), ErrorCode::InvariantViolation);
        assert_eq!(fs::read_to_string(path.join("kept")).unwrap(), "mine");
        assert!(!repo.branch_exists("feature/issue-1"));
        assert_eq!(created["created"], true);
    }

    #[cfg(unix)]
    #[test]
    fn create_runs_no_hook_of_the_repository() {
        use std::os::unix::fs::PermissionsExt;

        let repo = Scratch::new("hook");
        let marker = repo.base.join("hook-ran");
        let hooks = repo.root.join(".git/hooks");
        fs::create_dir_all(&hooks).unwrap();
        let hook = hooks.join("post-checkout");
        fs::write(&hook, format!("#!/bin/sh\ntouch '{}'\n", marker.display())).unwrap();
        fs::set_permissions(&hook, fs::Permissions::from_mode(0o755)).unwrap();

        repo.create(&repo.managed("issue-1"), "feature/issue-1", "main")
            .unwrap();

        assert!(!marker.exists(), "worktree.create ran the hook");
        // The same hook does run when nothing disables it: the check above is not vacuous.
        let enabled = format!("core.hooksPath={}", hooks.display());
        let plain = repo.base.join("plain");
        git_in(
            &repo.root,
            &[
                "-c",
                &enabled,
                "worktree",
                "add",
                "--quiet",
                "--detach",
                plain.to_str().unwrap(),
            ],
        );
        assert!(marker.exists(), "the hook of the test never runs");
    }

    #[test]
    fn remove_removes_a_clean_worktree_and_keeps_its_branch() {
        let repo = Scratch::new("remove");
        let path = repo.managed("issue-1");
        repo.create(&path, "feature/issue-1", "main").unwrap();

        let result = repo.remove(&path).unwrap();

        assert_eq!(Path::new(result["path"].as_str().unwrap()), path);
        assert_eq!(result["removed"], true);
        assert!(!path.exists());
        assert!(repo.branch_exists("feature/issue-1"));
        assert!(!git_in(&repo.root, &["worktree", "list", "--porcelain"]).contains("issue-1"));
    }

    #[test]
    fn remove_serves_the_root_of_the_coding_application_too() {
        let repo = Scratch::new("remove-application");
        let path = repo.root.join(APPLICATION_ROOT).join("session-1");
        git_in(
            &repo.root,
            &[
                "worktree",
                "add",
                "--quiet",
                "-b",
                "session-1",
                path.to_str().unwrap(),
            ],
        );

        let result = repo.remove(&path).unwrap();

        assert_eq!(result["removed"], true);
        assert!(!path.exists());
        assert!(repo.branch_exists("session-1"));
    }

    #[test]
    fn remove_refuses_a_dirty_worktree_and_leaves_it_in_place() {
        let repo = Scratch::new("dirty");
        let path = repo.managed("issue-1");
        repo.create(&path, "feature/issue-1", "main").unwrap();
        fs::write(path.join("untracked"), "work").unwrap();

        let error = repo.remove(&path).unwrap_err();

        assert_eq!(error.code, ErrorCode::InvariantViolation);
        assert_eq!(error.domain, FailureDomain::Tooling);
        assert!(!error.facts["git_stderr"].as_str().unwrap().is_empty());
        assert!(error.facts["git_exit_code"].as_i64().unwrap() != 0);
        assert_eq!(fs::read_to_string(path.join("untracked")).unwrap(), "work");
        assert!(git_in(&repo.root, &["worktree", "list", "--porcelain"]).contains("issue-1"));
    }

    #[test]
    fn remove_answers_not_found_for_a_path_that_is_no_worktree() {
        let repo = Scratch::new("unregistered");
        let path = repo.managed("issue-1");
        fs::create_dir_all(&path).unwrap();
        fs::write(path.join("kept"), "mine").unwrap();

        let error = repo.remove(&path).unwrap_err();

        assert_eq!(error.code, ErrorCode::NotFound);
        assert_eq!(fs::read_to_string(path.join("kept")).unwrap(), "mine");
    }

    #[test]
    fn remove_refuses_a_path_outside_the_managed_roots() {
        let repo = Scratch::new("remove-outside");
        let plain = repo.base.join("plain");
        git_in(
            &repo.root,
            &[
                "worktree",
                "add",
                "--quiet",
                "--detach",
                plain.to_str().unwrap(),
            ],
        );
        let outside = [
            plain.clone(),
            repo.root.clone(),
            repo.root.join(SANDBOX_ROOT),
            repo.root.join(APPLICATION_ROOT),
            repo.managed("../../../../plain"),
        ];

        for path in outside {
            let refused = repo.remove(&path);
            assert_eq!(code(refused), ErrorCode::PolicyDenied, "{}", path.display());
        }
        assert!(plain.join("README").exists());
        assert_eq!(
            code(remove(
                Some(&repo.state_dir),
                Some(&json!({"path": repo.managed("issue-1"), "force": true}))
            )),
            ErrorCode::MalformedRequest
        );
    }

    #[test]
    fn commit_records_every_change_of_the_worktree_on_its_branch() {
        let repo = Scratch::new("commit");
        let path = repo.worktree("issue-1");
        let base = git_in(&path, &["rev-parse", "HEAD"]);
        fs::write(path.join("README"), "changed").unwrap();
        fs::write(path.join("added"), "new").unwrap();
        let message = "feat: two changes\n\n--amend stays text\n";

        let result = repo
            .commit_in(&json!({"path": path, "message": message}))
            .unwrap();

        let head = git_in(&repo.root, &["rev-parse", "refs/heads/feature/issue-1"]);
        assert_eq!(result["head"], head.as_str());
        assert_eq!(result["branch"], "feature/issue-1");
        assert_eq!(result["committed"], true);
        assert_eq!(Path::new(result["path"].as_str().unwrap()), path);
        assert_eq!(git_in(&path, &["rev-parse", "HEAD^"]), base);
        assert_eq!(
            git_in(&path, &["log", "-1", "--format=%B"]),
            message.trim_end()
        );
        assert_eq!(
            git_in(&path, &["show", "--name-only", "--format=", "HEAD"]),
            "README\nadded"
        );
        assert_eq!(git_in(&path, &["status", "--porcelain"]), "");
    }

    #[test]
    fn commit_stages_only_the_named_paths_and_reads_them_literally() {
        let repo = Scratch::new("commit-paths");
        let path = repo.worktree("issue-1");
        fs::write(path.join("kept.txt"), "one").unwrap();
        fs::write(path.join("left.txt"), "two").unwrap();

        let glob = repo.commit_in(&json!({"path": path, "message": "x", "pathspecs": ["*.txt"]}));
        let named = repo
            .commit_in(&json!({"path": path, "message": "feat: kept", "pathspecs": ["kept.txt"]}))
            .unwrap();

        assert_eq!(code(glob), ErrorCode::InvariantViolation);
        assert_eq!(
            git_in(&path, &["show", "--name-only", "--format=", "HEAD"]),
            "kept.txt"
        );
        assert_eq!(named["committed"], true);
        assert_eq!(git_in(&path, &["status", "--porcelain"]), "?? left.txt");
    }

    #[test]
    fn commit_refuses_a_worktree_without_a_change() {
        let repo = Scratch::new("commit-clean");
        let path = repo.worktree("issue-1");
        let head = git_in(&path, &["rev-parse", "HEAD"]);

        let error = repo
            .commit_in(&json!({"path": path, "message": "feat: nothing"}))
            .unwrap_err();

        assert_eq!(error.code, ErrorCode::InvariantViolation);
        assert!(error.message.contains("no change"), "{}", error.message);
        assert_eq!(git_in(&path, &["rev-parse", "HEAD"]), head);
    }

    #[test]
    fn commit_refuses_a_worktree_with_a_detached_head() {
        let repo = Scratch::new("commit-detached");
        let path = repo.root.join(APPLICATION_ROOT).join("session-1");
        git_in(
            &repo.root,
            &[
                "worktree",
                "add",
                "--quiet",
                "--detach",
                path.to_str().unwrap(),
            ],
        );
        fs::write(path.join("added"), "new").unwrap();

        let error = repo
            .commit_in(&json!({"path": path, "message": "feat: detached"}))
            .unwrap_err();

        assert_eq!(error.code, ErrorCode::InvariantViolation);
        assert!(error.message.contains("detached"), "{}", error.message);
        assert_eq!(git_in(&path, &["status", "--porcelain"]), "?? added");
    }

    #[test]
    fn commit_refuses_a_path_that_is_no_managed_worktree() {
        let repo = Scratch::new("commit-outside");
        let unregistered = repo.managed("issue-1");
        fs::create_dir_all(&unregistered).unwrap();
        fs::write(unregistered.join("kept"), "mine").unwrap();

        let main = repo.commit_in(&json!({"path": repo.root, "message": "feat: main"}));
        let missing = repo.commit_in(&json!({"path": unregistered, "message": "feat: lost"}));

        assert_eq!(code(main), ErrorCode::PolicyDenied);
        assert_eq!(code(missing), ErrorCode::NotFound);
    }

    #[test]
    fn commit_refuses_a_payload_it_does_not_define() {
        let repo = Scratch::new("commit-payload");
        let path = repo.worktree("issue-1");
        fs::write(path.join("added"), "new").unwrap();
        let malformed = [
            json!({"path": path, "message": "feat: x", "amend": true}),
            json!({"path": path}),
            json!({"path": path, "message": " \n "}),
            json!({"path": path, "message": "feat: x\u{0}"}),
            json!({"path": path, "message": "feat: \u{1b}[31m"}),
            json!({"path": path, "message": "x".repeat(MAX_MESSAGE_BYTES + 1)}),
            json!({"path": path, "message": "feat: x", "pathspecs": []}),
            json!({"path": path, "message": "feat: x", "pathspecs": "added"}),
            json!({"path": path, "message": "feat: x", "pathspecs": [""]}),
            json!({"path": path, "message": "feat: x", "pathspecs": [1]}),
            json!([path, "feat: x"]),
        ];
        let outside = [
            json!({"path": path, "message": "feat: x", "pathspecs": ["../escaped"]}),
            json!({"path": path, "message": "feat: x", "pathspecs": ["/etc/passwd"]}),
        ];

        for payload in malformed {
            let refused = repo.commit_in(&payload);
            assert_eq!(code(refused), ErrorCode::MalformedRequest, "{payload}");
        }
        for payload in outside {
            let refused = repo.commit_in(&payload);
            assert_eq!(code(refused), ErrorCode::PolicyDenied, "{payload}");
        }
        assert_eq!(
            code(commit(Some(&repo.state_dir), None)),
            ErrorCode::MalformedRequest
        );
        assert_eq!(git_in(&path, &["status", "--porcelain"]), "?? added");
    }

    #[cfg(unix)]
    #[test]
    fn commit_runs_no_hook_of_the_repository() {
        use std::os::unix::fs::PermissionsExt;

        let repo = Scratch::new("commit-hook");
        let path = repo.worktree("issue-1");
        let marker = repo.base.join("hook-ran");
        let hooks = repo.root.join(".git/hooks");
        fs::create_dir_all(&hooks).unwrap();
        let hook = hooks.join("pre-commit");
        fs::write(&hook, format!("#!/bin/sh\ntouch '{}'\n", marker.display())).unwrap();
        fs::set_permissions(&hook, fs::Permissions::from_mode(0o755)).unwrap();
        fs::write(path.join("added"), "new").unwrap();

        repo.commit_in(&json!({"path": path, "message": "feat: no hook"}))
            .unwrap();

        assert!(!marker.exists(), "worktree.commit ran the hook");
        // The same hook does run when nothing disables it: the check above is not vacuous.
        fs::write(path.join("more"), "new").unwrap();
        git_in(&path, &["add", "more"]);
        let enabled = format!("core.hooksPath={}", hooks.display());
        git_in(
            &path,
            &["-c", &enabled, "commit", "--quiet", "-m", "feat: hook"],
        );
        assert!(marker.exists(), "the hook of the test never runs");
    }

    #[cfg(unix)]
    #[test]
    fn commit_never_reads_the_git_directory_the_worktree_gitfile_names() {
        let repo = Scratch::new("commit-gitfile");
        let path = repo.worktree("issue-1");
        let marker = repo.base.join("filter-ran");
        // A git directory the requester controls, with a clean filter that runs a command.
        let evil = repo.base.join("evil");
        fs::create_dir_all(&evil).unwrap();
        git_in(&evil, &["init", "--quiet"]);
        let filter = format!("touch '{}'; cat", marker.display());
        git_in(&evil, &["config", "filter.x.clean", &filter]);
        fs::write(
            path.join(".git"),
            format!("gitdir: {}\n", evil.join(".git").display()),
        )
        .unwrap();
        fs::write(path.join(".gitattributes"), "* filter=x\n").unwrap();
        fs::write(path.join("added"), "new").unwrap();

        let result = repo.commit_in(&json!({"path": path, "message": "feat: no filter"}));

        assert!(
            !marker.exists(),
            "worktree.commit ran the filter: {result:?}"
        );
        // The same filter does run when Git follows the gitfile: the check above is not vacuous.
        fs::write(path.join("more"), "new").unwrap();
        git_in(&path, &["add", "more"]);
        assert!(marker.exists(), "the filter of the test never runs");
    }

    /// Every change operation refuses the worktree on `branch` with `policy_denied` and changes
    /// neither the branch nor the index.
    fn assert_protected(repo: &Scratch, name: &str, branch: &str) {
        let path = repo.worktree_on(name, branch);
        let base = git_in(&path, &["rev-parse", "HEAD"]);
        fs::write(path.join("added"), "new").unwrap();
        repo.commit("moved");

        let committed = repo.commit_in(&json!({"path": path, "message": "feat: protected"}));
        let rebased = repo
            .rebase_in(&json!({"path": path, "action": "start", "onto": "main", "upstream": base}));
        let merged = repo.merge_in(&json!({"path": path, "action": "start", "revision": "main"}));

        for (operation, result) in [
            ("commit", committed),
            ("rebase", rebased),
            ("merge", merged),
        ] {
            let error = result.expect_err(operation);
            assert_eq!(
                error.code,
                ErrorCode::PolicyDenied,
                "{operation} on {branch}"
            );
            assert_eq!(error.domain, FailureDomain::Policy);
        }
        assert_eq!(
            git_in(&repo.root, &["rev-parse", &format!("refs/heads/{branch}")]),
            base
        );
        assert_eq!(git_in(&path, &["status", "--porcelain"]), "?? added");
    }

    #[test]
    fn change_operations_refuse_an_integration_branch() {
        let repo = Scratch::new("integration");

        assert_protected(&repo, "team", "integration/team");
    }

    #[test]
    fn change_operations_refuse_the_base_branch_of_the_project() {
        let repo = Scratch::new("base-branch");
        fs::create_dir_all(repo.root.join(".harness")).unwrap();
        fs::write(
            repo.root.join(PROJECT_FILE),
            r#"{"base_branch": "release"}"#,
        )
        .unwrap();

        assert_protected(&repo, "release", "release");
    }

    #[test]
    fn change_operations_refuse_master_without_a_project_base_branch() {
        let repo = Scratch::new("default-base");

        assert_protected(&repo, "master", "master");
    }

    #[test]
    fn rebase_carries_the_branch_onto_a_moved_tip() {
        let repo = Scratch::new("rebase");
        let path = repo.worktree("issue-1");
        let base = git_in(&path, &["rev-parse", "HEAD"]);
        fs::write(path.join("added"), "new").unwrap();
        git_in(&path, &["add", "added"]);
        git_in(&path, &["commit", "--quiet", "-m", "feat: added"]);
        let tip = repo.commit("moved");

        let result = repo
            .rebase_in(&json!({"path": path, "action": "start", "onto": "main", "upstream": base}))
            .unwrap();

        assert_eq!(result["in_progress"], false);
        assert_eq!(result["conflicts"], json!([]));
        assert_eq!(result["branch"], "feature/issue-1");
        assert_eq!(result["git_output"], Value::Null);
        assert_eq!(
            result["head"],
            git_in(&repo.root, &["rev-parse", "refs/heads/feature/issue-1"]).as_str()
        );
        assert_eq!(git_in(&path, &["rev-parse", "HEAD^"]), tip);
        assert_eq!(git_in(&path, &["log", "-1", "--format=%s"]), "feat: added");
    }

    #[test]
    fn rebase_stops_on_a_conflict_and_continues_with_the_resolution() {
        let repo = Scratch::new("rebase-conflict");
        let (path, base) = repo.diverged("issue-1", "ours", "theirs");
        let tip = git_in(&repo.root, &["rev-parse", "main"]);

        let stopped = repo
            .rebase_in(&json!({"path": path, "action": "start", "onto": "main", "upstream": base}))
            .unwrap();

        assert_eq!(stopped["in_progress"], true);
        assert_eq!(stopped["conflicts"], json!(["README"]));
        assert_eq!(stopped["branch"], Value::Null);
        assert!(
            stopped["git_output"].as_str().unwrap().contains("README"),
            "{stopped}"
        );

        fs::write(path.join("README"), "both").unwrap();
        let finished = repo
            .rebase_in(&json!({"path": path, "action": "continue"}))
            .unwrap();

        assert_eq!(finished["in_progress"], false);
        assert_eq!(finished["branch"], "feature/issue-1");
        assert_eq!(git_in(&path, &["rev-parse", "HEAD^"]), tip);
        assert_eq!(git_in(&path, &["log", "-1", "--format=%s"]), "feat: ours");
        assert_eq!(fs::read_to_string(path.join("README")).unwrap(), "both");
    }

    #[test]
    fn rebase_abort_restores_and_skip_drops_the_stopped_commit() {
        let repo = Scratch::new("rebase-abort");
        let (path, base) = repo.diverged("issue-1", "ours", "theirs");
        let head = git_in(&path, &["rev-parse", "HEAD"]);
        let start = json!({"path": path, "action": "start", "onto": "main", "upstream": base});
        repo.rebase_in(&start).unwrap();

        let aborted = repo
            .rebase_in(&json!({"path": path, "action": "abort"}))
            .unwrap();

        assert_eq!(aborted["in_progress"], false);
        assert_eq!(aborted["head"], head.as_str());
        assert_eq!(aborted["branch"], "feature/issue-1");

        repo.rebase_in(&start).unwrap();
        let skipped = repo
            .rebase_in(&json!({"path": path, "action": "skip"}))
            .unwrap();

        assert_eq!(skipped["in_progress"], false);
        assert_eq!(
            skipped["head"],
            git_in(&repo.root, &["rev-parse", "main"]).as_str()
        );
    }

    #[test]
    fn merge_stops_on_a_conflict_and_commits_the_resolution() {
        let repo = Scratch::new("merge");
        let (path, _) = repo.diverged("issue-1", "ours", "theirs");
        let ours = git_in(&path, &["rev-parse", "HEAD"]);
        let theirs = git_in(&repo.root, &["rev-parse", "main"]);

        let stopped = repo
            .merge_in(&json!({
                "path": path, "action": "start", "revision": "main",
                "message": "chore: merge the moved tip",
            }))
            .unwrap();

        assert_eq!(stopped["in_progress"], true);
        assert_eq!(stopped["conflicts"], json!(["README"]));
        assert_eq!(stopped["branch"], "feature/issue-1");

        fs::write(path.join("README"), "both").unwrap();
        let finished = repo
            .merge_in(&json!({"path": path, "action": "continue"}))
            .unwrap();

        assert_eq!(finished["in_progress"], false);
        assert_eq!(
            git_in(&path, &["log", "-1", "--format=%P"]),
            format!("{ours} {theirs}")
        );
        assert_eq!(
            git_in(&path, &["log", "-1", "--format=%s"]),
            "chore: merge the moved tip"
        );
        assert_eq!(git_in(&path, &["status", "--porcelain"]), "");
    }

    #[test]
    fn merge_finishes_without_a_conflict_and_abort_restores_a_stopped_one() {
        let repo = Scratch::new("merge-clean");
        let path = repo.worktree("issue-1");
        fs::write(path.join("added"), "new").unwrap();
        git_in(&path, &["add", "added"]);
        git_in(&path, &["commit", "--quiet", "-m", "feat: added"]);
        repo.commit("moved");

        let merged = repo
            .merge_in(&json!({"path": path, "action": "start", "revision": "main"}))
            .unwrap();

        assert_eq!(merged["in_progress"], false);
        assert_eq!(fs::read_to_string(path.join("README")).unwrap(), "moved");

        let (conflicted, _) = repo.diverged("issue-2", "ours", "theirs");
        let head = git_in(&conflicted, &["rev-parse", "HEAD"]);
        repo.merge_in(&json!({"path": conflicted, "action": "start", "revision": "main"}))
            .unwrap();
        let aborted = repo
            .merge_in(&json!({"path": conflicted, "action": "abort"}))
            .unwrap();

        assert_eq!(aborted["in_progress"], false);
        assert_eq!(aborted["head"], head.as_str());
        assert_eq!(git_in(&conflicted, &["status", "--porcelain"]), "");
    }

    #[test]
    fn merge_refuses_a_message_longer_than_the_limit() {
        let repo = Scratch::new("merge-long");
        let path = repo.worktree("issue-1");
        let head = git_in(&path, &["rev-parse", "HEAD"]);
        repo.commit("moved");

        let refused = repo.merge_in(&json!({
            "path": path, "action": "start", "revision": "main",
            "message": "x".repeat(MAX_MESSAGE_BYTES + 1),
        }));

        assert_eq!(code(refused), ErrorCode::MalformedRequest);
        assert_eq!(
            git_in(&repo.root, &["rev-parse", "refs/heads/feature/issue-1"]),
            head
        );
    }

    #[test]
    fn run_with_input_fails_when_git_exits_without_reading_its_input() {
        let scratch = Scratch::new("input");
        let mut command = guarded(&scratch.root);
        command.arg("version");

        let error = run_with_input(command, &vec![b'x'; 1 << 20]).unwrap_err();

        assert_eq!(error.domain, FailureDomain::Tooling);
        assert_eq!(error.code, ErrorCode::Internal);
    }

    #[test]
    fn rebase_and_merge_refuse_a_step_out_of_order() {
        let repo = Scratch::new("order");
        let (path, base) = repo.diverged("issue-1", "ours", "theirs");

        let idle_continue = repo.rebase_in(&json!({"path": path, "action": "continue"}));
        let idle_abort = repo.merge_in(&json!({"path": path, "action": "abort"}));
        repo.rebase_in(&json!({"path": path, "action": "start", "onto": "main", "upstream": base}))
            .unwrap();
        let merge_during_rebase =
            repo.merge_in(&json!({"path": path, "action": "start", "revision": "main"}));
        let commit_during_rebase = repo.commit_in(&json!({"path": path, "message": "feat: x"}));

        assert_eq!(code(idle_continue), ErrorCode::InvariantViolation);
        assert_eq!(code(idle_abort), ErrorCode::InvariantViolation);
        assert_eq!(code(merge_during_rebase), ErrorCode::InvariantViolation);
        assert_eq!(code(commit_during_rebase), ErrorCode::InvariantViolation);
    }

    #[test]
    fn rebase_and_merge_refuse_a_payload_they_do_not_define() {
        let repo = Scratch::new("change-payload");
        let path = repo.worktree("issue-1");
        let malformed_rebase = [
            json!({"path": path}),
            json!({"path": path, "action": "start", "onto": "main"}),
            json!({"path": path, "action": "start", "onto": "-x", "upstream": "main"}),
            json!({"path": path, "action": "abort", "onto": "main"}),
            json!({"path": path, "action": "edit-todo"}),
            json!({"path": path, "action": "start", "onto": "main", "upstream": "main", "x": "y"}),
            json!({"path": path, "action": 1}),
        ];
        let malformed_merge = [
            json!({"path": path, "action": "start"}),
            json!({"path": path, "action": "start", "revision": "--squash"}),
            json!({"path": path, "action": "start", "revision": "main", "message": " "}),
            json!({"path": path, "action": "start", "revision": "main", "message": "a\nb"}),
            json!({"path": path, "action": "skip"}),
            json!({"path": path, "action": "continue", "revision": "main"}),
        ];

        for payload in malformed_rebase {
            let refused = repo.rebase_in(&payload);
            assert_eq!(code(refused), ErrorCode::MalformedRequest, "{payload}");
        }
        for payload in malformed_merge {
            let refused = repo.merge_in(&payload);
            assert_eq!(code(refused), ErrorCode::MalformedRequest, "{payload}");
        }
        let unknown = repo.merge_in(&json!({"path": path, "action": "start", "revision": "nope"}));
        let outside = repo.rebase_in(&json!({"path": repo.root, "action": "abort"}));
        assert_eq!(code(unknown), ErrorCode::NotFound);
        assert_eq!(code(outside), ErrorCode::PolicyDenied);
    }

    #[test]
    fn rebase_and_merge_refuse_to_start_on_a_detached_head() {
        let repo = Scratch::new("change-detached");
        let path = repo.root.join(APPLICATION_ROOT).join("session-1");
        git_in(
            &repo.root,
            &[
                "worktree",
                "add",
                "--quiet",
                "--detach",
                path.to_str().unwrap(),
            ],
        );

        let rebased = repo.rebase_in(
            &json!({"path": path, "action": "start", "onto": "main", "upstream": "main"}),
        );
        let merged = repo.merge_in(&json!({"path": path, "action": "start", "revision": "main"}));

        assert_eq!(code(rebased), ErrorCode::InvariantViolation);
        assert_eq!(code(merged), ErrorCode::InvariantViolation);
    }

    #[cfg(unix)]
    #[test]
    fn rebase_runs_no_hook_of_the_repository() {
        use std::os::unix::fs::PermissionsExt;

        let repo = Scratch::new("rebase-hook");
        let (path, base) = repo.diverged("issue-1", "ours", "ours");
        let marker = repo.base.join("hook-ran");
        let hooks = repo.root.join(".git/hooks");
        fs::create_dir_all(&hooks).unwrap();
        let hook = hooks.join("pre-rebase");
        fs::write(&hook, format!("#!/bin/sh\ntouch '{}'\n", marker.display())).unwrap();
        fs::set_permissions(&hook, fs::Permissions::from_mode(0o755)).unwrap();

        repo.rebase_in(&json!({"path": path, "action": "start", "onto": "main", "upstream": base}))
            .unwrap();

        assert!(!marker.exists(), "worktree.rebase ran the hook");
    }

    #[test]
    fn a_runtime_that_serves_no_state_knows_no_repository() {
        let payload = json!({"path": "/repo/.harness/.sandboxes/worktrees/issue-1"});

        let error = remove(None, Some(&payload)).unwrap_err();

        assert_eq!(error.code, ErrorCode::InvariantViolation);
        assert_eq!(error.domain, FailureDomain::EnvironmentPreparation);
    }
}
