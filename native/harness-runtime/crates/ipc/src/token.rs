//! The capability token: 256 random bits, hex-encoded, written to a file only the user can access
//! (`0600`; on Windows a DACL for the user alone) at start.

use std::fmt;
use std::hint::black_box;
use std::io;

/// The token of a runtime. Its `Debug` never shows the value, and it has no `Display`: only the
/// writer of the token file reads it through [`SecretToken::expose`].
#[derive(Clone)]
pub struct SecretToken(String);

impl SecretToken {
    pub const fn new(value: String) -> Self {
        Self(value)
    }

    /// The value itself, for the token file only.
    pub fn expose(&self) -> &str {
        &self.0
    }

    /// Whether `candidate` is this token, compared without stopping at the first different byte.
    pub fn matches(&self, candidate: &str) -> bool {
        tokens_equal(candidate.as_bytes(), self.0.as_bytes())
    }
}

impl fmt::Debug for SecretToken {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("SecretToken(<redacted>)")
    }
}

/// Fill `bytes` from the operating system's random source: `/dev/urandom`, or `BCryptGenRandom`
/// on Windows.
fn fill_random(bytes: &mut [u8]) -> io::Result<()> {
    #[cfg(unix)]
    {
        use std::io::Read;

        std::fs::File::open("/dev/urandom")?.read_exact(bytes)
    }
    #[cfg(windows)]
    {
        platform_ffi::random_bytes(bytes)
    }
}

/// A fresh token from the operating system's random source.
pub fn generate_token() -> io::Result<SecretToken> {
    let mut bytes = [0_u8; 32];
    fill_random(&mut bytes)?;
    Ok(SecretToken::new(lower_hex(&bytes)))
}

/// Lower-case hex of `bytes`, in one allocation of the exact size.
pub(crate) fn lower_hex(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let mut text = String::with_capacity(bytes.len() * 2);
    for &byte in bytes {
        text.push(char::from(DIGITS[usize::from(byte >> 4)]));
        text.push(char::from(DIGITS[usize::from(byte & 0x0f)]));
    }
    text
}

/// Compare two tokens without stopping at the first different byte. The length is public (64), so
/// it is compared first; `black_box` keeps the optimizer from ending the byte loop early.
pub fn tokens_equal(left: &[u8], right: &[u8]) -> bool {
    left.len() == right.len()
        && black_box(
            left.iter()
                .zip(right)
                .fold(0_u8, |difference, (a, b)| black_box(difference | (a ^ b))),
        ) == 0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_token_is_256_bits_of_lower_case_hex_and_never_repeats() {
        let first = generate_token().unwrap();
        let first = first.expose();

        assert_eq!(first.len(), 64);
        assert!(
            first
                .bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        );
        assert_ne!(first, generate_token().unwrap().expose());
    }

    #[test]
    fn tokens_are_equal_only_when_every_byte_is() {
        assert!(tokens_equal(b"abc", b"abc"));
        assert!(!tokens_equal(b"abc", b"abd"));
        assert!(!tokens_equal(b"abc", b"abcd"));
    }

    #[test]
    fn lower_hex_matches_the_two_digit_format_of_every_byte() {
        let bytes: Vec<u8> = (0..=255).collect();
        let reference: String = bytes.iter().map(|byte| format!("{byte:02x}")).collect();

        assert_eq!(lower_hex(&bytes), reference);
        assert_eq!(lower_hex(&[]), "");
    }

    #[test]
    fn a_secret_token_hides_its_value_from_debug() {
        let value = "f".repeat(64);
        let token = SecretToken::new(value.clone());

        let shown = format!("{token:?}");

        assert_eq!(shown, "SecretToken(<redacted>)");
        assert!(!shown.contains(&value));
        assert_eq!(token.expose(), value);
    }

    #[test]
    fn a_secret_token_matches_only_the_same_value() {
        let token = SecretToken::new("abcd".to_owned());

        assert!(token.matches("abcd"));
        assert!(!token.matches("abce"));
        assert!(!token.matches("abc"));
        assert!(!token.matches("abcde"));
        assert!(!token.matches(""));
    }
}
