//! The exit code table of a containerised QA command (ADR 0022, section 3).

use contracts::FailureDomain;

/// Who stopped a command or the run.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum StoppedBy {
    /// An explicit `qa.stop`.
    Command,
    /// The deadline of the command.
    Deadline,
}

impl StoppedBy {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Command => "command",
            Self::Deadline => "deadline",
        }
    }
}

/// How one QA command ended: its real exit code, and who stopped it, if the runtime did.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Ending {
    /// The exit code of the engine CLI, which is the container's; `None` when the CLI did not
    /// start or a signal ended the CLI itself.
    pub code: Option<i32>,
    pub stopped_by: Option<StoppedBy>,
}

/// The failure domain of an ending, or `None` when the code is the command's own result.
///
/// In order: a command stopped at its deadline that did not pass is a `timeout`; no exit code is
/// `infrastructure`; 125 (the engine failed) is `infrastructure`; 126 and 127 (the command
/// cannot run or is not found) are `tooling`; 129 to 255 (a signal) are `cancelled` after an
/// explicit stop and `unknown` otherwise. Any other code is the command's own result.
pub const fn classify(ending: Ending) -> Option<FailureDomain> {
    let deadline = matches!(ending.stopped_by, Some(StoppedBy::Deadline));
    if deadline && !matches!(ending.code, Some(0)) {
        return Some(FailureDomain::Timeout);
    }
    let stopped = matches!(ending.stopped_by, Some(StoppedBy::Command));
    match ending.code {
        None | Some(125) => Some(FailureDomain::Infrastructure),
        Some(126 | 127) => Some(FailureDomain::Tooling),
        Some(129..=255) if stopped => Some(FailureDomain::Cancelled),
        Some(129..=255) => Some(FailureDomain::Unknown),
        Some(_) => None,
    }
}
