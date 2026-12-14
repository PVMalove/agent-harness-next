//! A deterministic ustar archive (POSIX.1-1988), written without a crate.
//!
//! The rollback keeps what format v3 cannot hold in `state/runtime-export/<store_id>.tar`
//! (ADR 0020, section 5). The same members give the same bytes: the members are sorted by name,
//! and every header has mtime 0, uid and gid 0, no owner names and mode `0444`. The archive file
//! is immutable: it is written once under a temporary name, flushed, renamed and made read-only.

use std::fs;
use std::io;
use std::path::Path;

use crate::error::{Error, Result};
use crate::platform;

const BLOCK: usize = 512;

/// One regular file of the archive.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Member {
    pub name: String,
    pub bytes: Vec<u8>,
}

/// Write `value` into `field` as `len - 1` octal digits, zero-padded, and a NUL.
///
/// # Errors
/// `Error::Invariant` when `value` needs more digits than the field holds.
fn octal(field: &mut [u8], value: u64) -> Result<()> {
    let digits = field.len() - 1;
    let text = format!("{value:0digits$o}");
    if text.len() > digits {
        return Err(Error::invariant(format!(
            "{value} does not fit an archive header field of {digits} octal digits"
        )));
    }
    field[..digits].copy_from_slice(text.as_bytes());
    field[digits] = 0;
    Ok(())
}

fn header(name: &str, size: u64) -> Result<[u8; BLOCK]> {
    let mut block = [0_u8; BLOCK];
    block[..name.len()].copy_from_slice(name.as_bytes());
    octal(&mut block[100..108], 0o444)?;
    octal(&mut block[108..116], 0)?;
    octal(&mut block[116..124], 0)?;
    octal(&mut block[124..136], size)?;
    octal(&mut block[136..148], 0)?;
    block[156] = b'0';
    block[257..263].copy_from_slice(b"ustar\0");
    block[263..265].copy_from_slice(b"00");
    // The checksum is computed with its own field read as eight spaces.
    block[148..156].copy_from_slice(b"        ");
    let sum: u64 = block.iter().map(|byte| u64::from(*byte)).sum();
    let text = format!("{sum:06o}\0 ");
    block[148..156].copy_from_slice(text.as_bytes());
    Ok(block)
}

/// The bytes of a ustar archive of `members`, sorted by name.
///
/// # Errors
/// `Error::Invariant` when a name is empty, longer than 99 bytes or not ASCII, or a member is
/// larger than the size field of its header holds.
pub fn ustar(members: &[Member]) -> Result<Vec<u8>> {
    let mut sorted: Vec<&Member> = members.iter().collect();
    sorted.sort_by(|a, b| a.name.cmp(&b.name));
    let mut out = Vec::new();
    for member in sorted {
        if member.name.is_empty() || member.name.len() >= 100 || !member.name.is_ascii() {
            return Err(Error::invariant(format!(
                "an archive member name must be short ASCII: {:?}",
                member.name
            )));
        }
        let size = u64::try_from(member.bytes.len())
            .map_err(|_| Error::invariant(format!("{} is too large", member.name)))?;
        out.extend_from_slice(&header(&member.name, size)?);
        out.extend_from_slice(&member.bytes);
        let padding = (BLOCK - member.bytes.len() % BLOCK) % BLOCK;
        out.resize(out.len() + padding, 0);
    }
    out.resize(out.len() + 2 * BLOCK, 0);
    Ok(out)
}

/// The names of the members of an archive `ustar` wrote, in archive order.
///
/// # Errors
/// `Error::Invariant` when a header has a size that is not octal, or a member reaches past the
/// end of the archive.
pub fn names(archive: &[u8]) -> Result<Vec<String>> {
    let mut found = Vec::new();
    let mut at = 0;
    while at + BLOCK <= archive.len() {
        let block = &archive[at..at + BLOCK];
        if block.iter().all(|byte| *byte == 0) {
            break;
        }
        let end = block[..100]
            .iter()
            .position(|byte| *byte == 0)
            .unwrap_or(100);
        let name = String::from_utf8_lossy(&block[..end]).into_owned();
        let size_text = String::from_utf8_lossy(&block[124..135]).into_owned();
        let size =
            usize::from_str_radix(size_text.trim_matches(char::from(0)), 8).map_err(|_| {
                Error::invariant(format!(
                    "the archive member {name} has the size {size_text:?}"
                ))
            })?;
        let next = size
            .div_ceil(BLOCK)
            .checked_mul(BLOCK)
            .and_then(|padded| padded.checked_add(at + BLOCK))
            .filter(|next| *next <= archive.len())
            .ok_or_else(|| {
                Error::invariant(format!(
                    "the archive member {name} of {size} bytes reaches past the end of the archive"
                ))
            })?;
        found.push(name);
        at = next;
    }
    Ok(found)
}

fn make_read_only(path: &Path) -> io::Result<()> {
    let mut permissions = fs::metadata(path)?.permissions();
    if !permissions.readonly() {
        permissions.set_readonly(true);
        fs::set_permissions(path, permissions)?;
    }
    Ok(())
}

/// Install `bytes` at `path` once: a temporary file next to it, flushed, renamed and made
/// read-only. A file already there with the same bytes is the result of an earlier attempt and
/// is kept.
///
/// # Errors
/// `Error::Invariant` when a file with other bytes is already there; `Error::Interrupted` when the
/// file cannot be written.
pub fn install(path: &Path, bytes: &[u8]) -> Result<()> {
    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    match fs::read(path) {
        Ok(existing) if existing == bytes => {
            make_read_only(path)?;
            return Ok(());
        }
        Ok(_) => {
            return Err(Error::invariant(format!(
                "{} already exists with other bytes; an export archive is never replaced",
                path.display()
            )));
        }
        Err(err) if err.kind() == io::ErrorKind::NotFound => {}
        Err(err) => return Err(err.into()),
    }
    fs::create_dir_all(parent)?;
    let name = path
        .file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_default();
    let temporary = parent.join(format!(".{name}.{}.tmp", platform::random_hex()?));
    let written = platform::write_durable(&temporary, bytes)
        .and_then(|()| make_read_only(&temporary))
        .and_then(|()| fs::rename(&temporary, path));
    if let Err(err) = written {
        let _ = fs::remove_file(&temporary);
        return Err(err.into());
    }
    platform::sync_dir(parent)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_members_are_sorted_and_padded_to_whole_blocks() {
        let archive = ustar(&[
            Member {
                name: "b.txt".to_owned(),
                bytes: b"bb".to_vec(),
            },
            Member {
                name: "a.txt".to_owned(),
                bytes: vec![b'a'; 513],
            },
        ])
        .unwrap();

        assert_eq!(names(&archive).unwrap(), ["a.txt", "b.txt"]);
        // Two headers, two blocks of a.txt, one block of b.txt and the two end blocks.
        assert_eq!(archive.len(), 7 * BLOCK);
        assert_eq!(&archive[257..263], b"ustar\0");
        assert_eq!(&archive[100..108], b"0000444\0");
    }

    #[test]
    fn a_member_name_the_header_cannot_hold_is_an_error() {
        for name in ["", "é.txt", &"x".repeat(100)] {
            let member = Member {
                name: name.to_owned(),
                bytes: Vec::new(),
            };

            assert!(ustar(&[member]).is_err(), "{name:?}");
        }
    }

    #[test]
    fn a_value_wider_than_its_octal_field_is_an_error() {
        let mut field = [0_u8; 3];

        assert!(octal(&mut field, 0o77).is_ok());
        assert_eq!(&field, b"77\0");
        assert!(octal(&mut field, 0o100).is_err());
    }

    #[test]
    fn a_header_whose_size_is_unreadable_or_past_the_end_is_an_error() {
        let archive = ustar(&[Member {
            name: "a.txt".to_owned(),
            bytes: b"a".to_vec(),
        }])
        .unwrap();
        let mut unreadable = archive.clone();
        unreadable[124..135].copy_from_slice(b"0000000000x");
        let mut past_the_end = archive.clone();
        past_the_end[124..135].copy_from_slice(b"77777777777");
        let truncated = &archive[..BLOCK];

        assert!(names(&unreadable).is_err());
        assert!(names(&past_the_end).is_err());
        assert!(names(truncated).is_err());
        assert_eq!(names(&archive).unwrap(), ["a.txt"]);
    }

    #[test]
    fn the_checksum_is_the_sum_of_the_header_with_spaces_in_its_field() {
        let block = header("x", 1).unwrap();
        let mut spaced = block;
        spaced[148..156].copy_from_slice(b"        ");
        let sum: u64 = spaced.iter().map(|byte| u64::from(*byte)).sum();

        assert_eq!(&block[148..156], format!("{sum:06o}\0 ").as_bytes());
    }
}
