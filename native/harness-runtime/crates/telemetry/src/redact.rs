//! Linear, regex-free secret redaction applied once before events reach any sink.
//!
//! Mirrors the sensitive keys, token prefixes, auth headers, URL credentials, and JSON secret
//! patterns from `harness/console/backend/domain/logs.py` without introducing regex backtracking
//! (ReDoS) or extra crate dependencies.

use std::collections::BTreeMap;

use crate::event::{
    MAX_MESSAGE_CHARS, MAX_PROPERTIES, MAX_PROPERTY_STRING_CHARS, ScalarValue, TelemetryEvent,
    truncate_chars,
};

/// Replacement marker written whenever a secret is redacted.
pub const REDACTED: &str = "<redacted>";

const SENSITIVE_KEY_MARKERS: [&str; 14] = [
    "token",
    "secret",
    "password",
    "passwd",
    "credential",
    "api_key",
    "api-key",
    "apikey",
    "authorization",
    "bearer",
    "cookie",
    "session_id",
    "session-id",
    "sessionid",
];

/// Return `true` when `key` names a sensitive credential/session field.
#[must_use]
pub fn is_sensitive_key(key: &str) -> bool {
    let lower = key.to_ascii_lowercase();
    SENSITIVE_KEY_MARKERS
        .iter()
        .any(|marker| lower.contains(marker))
}

/// Collect secret values from process environment variables whose names look sensitive.
#[must_use]
pub fn collect_env_secrets() -> Vec<String> {
    let mut secrets = Vec::new();
    for (key, value) in std::env::vars() {
        if is_sensitive_key(&key) && value.len() >= 4 {
            secrets.push(value);
        }
    }
    normalize_secrets(&secrets)
}

fn normalize_secrets(secrets: &[String]) -> Vec<String> {
    let mut out: Vec<String> = secrets.iter().filter(|s| s.len() >= 4).cloned().collect();
    out.sort_by(|a, b| b.len().cmp(&a.len()).then_with(|| a.cmp(b)));
    out.dedup();
    out
}

fn is_word_boundary_before(bytes: &[u8], idx: usize) -> bool {
    if idx == 0 {
        return true;
    }
    let prev = bytes[idx - 1];
    !(prev.is_ascii_alphanumeric() || prev == b'_')
}

fn is_ident_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_' || b == b'-'
}

fn is_token_value_stop(b: u8) -> bool {
    b.is_ascii_whitespace() || matches!(b, b',' | b';' | b'"' | b'\'' | b'}' | b'>' | b'<' | b')')
}

fn is_kv_value_stop(b: u8) -> bool {
    b.is_ascii_whitespace()
        || matches!(
            b,
            b'&' | b',' | b';' | b'"' | b'\'' | b'}' | b')' | b'>' | b'<' | b'#'
        )
}

/// Replace occurrences of `extra_secrets` (longest first) with `<redacted>`.
fn replace_extra_secrets(input: &str, secrets: &[String]) -> String {
    let mut result = input.to_owned();
    for secret in secrets {
        if result.contains(secret.as_str()) {
            result = result.replace(secret.as_str(), REDACTED);
        }
    }
    result
}

/// Redact JSON `"<sensitive_key>": "<value>"` pairs in free-form text.
fn redact_json_secrets(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'"' {
            // Find closing quote for potential JSON key.
            let key_start = i + 1;
            let mut key_end = key_start;
            while key_end < bytes.len() && bytes[key_end] != b'"' && bytes[key_end] != b'\n' {
                if bytes[key_end] == b'\\' && key_end + 1 < bytes.len() {
                    key_end += 2;
                    continue;
                }
                key_end += 1;
            }
            if key_end < bytes.len() && bytes[key_end] == b'"' {
                let key = &input[key_start..key_end];
                if is_sensitive_key(key) {
                    let mut p = key_end + 1;
                    while p < bytes.len() && bytes[p].is_ascii_whitespace() {
                        p += 1;
                    }
                    if p < bytes.len() && bytes[p] == b':' {
                        p += 1;
                        while p < bytes.len() && bytes[p].is_ascii_whitespace() {
                            p += 1;
                        }
                        if p < bytes.len() && bytes[p] == b'"' {
                            let val_start = p + 1;
                            let mut val_end = val_start;
                            while val_end < bytes.len() && bytes[val_end] != b'"' {
                                if bytes[val_end] == b'\\' && val_end + 1 < bytes.len() {
                                    val_end += 2;
                                    continue;
                                }
                                val_end += 1;
                            }
                            if val_end < bytes.len() && bytes[val_end] == b'"' {
                                out.push_str(&input[i..val_start]);
                                out.push_str(REDACTED);
                                out.push('"');
                                i = val_end + 1;
                                continue;
                            }
                        }
                    }
                }
            }
        }
        let ch = input[i..].chars().next().unwrap_or('\0');
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

/// Redact `Bearer <secret>` and `Basic <secret>` authorization values.
fn redact_auth_headers(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    while i < bytes.len() {
        let matched = if is_word_boundary_before(bytes, i) {
            ["Bearer", "Basic"].into_iter().find(|scheme| {
                let end = i + scheme.len();
                end < bytes.len()
                    && input.is_char_boundary(end)
                    && input[i..end].eq_ignore_ascii_case(scheme)
                    && bytes[end].is_ascii_whitespace()
            })
        } else {
            None
        };
        if let Some(scheme) = matched {
            let scheme_end = i + scheme.len();
            out.push_str(&input[i..scheme_end]);
            let mut ws_end = scheme_end;
            while ws_end < bytes.len() && bytes[ws_end].is_ascii_whitespace() {
                ws_end += 1;
            }
            let mut val_end = ws_end;
            while val_end < bytes.len() && !is_token_value_stop(bytes[val_end]) {
                val_end += 1;
            }
            if val_end > ws_end {
                out.push_str(&input[scheme_end..ws_end]);
                out.push_str(REDACTED);
                i = val_end;
                continue;
            }
        }
        let ch = input[i..].chars().next().unwrap_or('\0');
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

fn match_known_token_len(input: &str, start: usize) -> Option<usize> {
    let bytes = input.as_bytes();
    if !is_word_boundary_before(bytes, start) {
        return None;
    }
    let tail = &bytes[start..];

    // ghp_/gho_/ghu_/ghs_/ghr_ + >=16 [A-Za-z0-9_]
    if tail.len() >= 20
        && tail[0] == b'g'
        && tail[1] == b'h'
        && matches!(tail[2], b'p' | b'o' | b'u' | b's' | b'r')
        && tail[3] == b'_'
    {
        let mut n = 4;
        while n < tail.len() && (tail[n].is_ascii_alphanumeric() || tail[n] == b'_') {
            n += 1;
        }
        if n >= 20 {
            return Some(n);
        }
    }

    // github_pat_ + >=16 [A-Za-z0-9_]
    if tail.starts_with(b"github_pat_") {
        let mut n = 11;
        while n < tail.len() && (tail[n].is_ascii_alphanumeric() || tail[n] == b'_') {
            n += 1;
        }
        if n >= 27 {
            return Some(n);
        }
    }

    // sk- + >=12 [A-Za-z0-9_-]
    if tail.starts_with(b"sk-") {
        let mut n = 3;
        while n < tail.len() && (tail[n].is_ascii_alphanumeric() || matches!(tail[n], b'_' | b'-'))
        {
            n += 1;
        }
        if n >= 15 {
            return Some(n);
        }
    }

    // xox[baprs]- + >=10 [A-Za-z0-9-]
    if tail.len() >= 15
        && tail.starts_with(b"xox")
        && matches!(tail[3], b'b' | b'a' | b'p' | b'r' | b's')
        && tail[4] == b'-'
    {
        let mut n = 5;
        while n < tail.len() && (tail[n].is_ascii_alphanumeric() || tail[n] == b'-') {
            n += 1;
        }
        if n >= 15 {
            return Some(n);
        }
    }

    // AKIA + 16 [0-9A-Z]
    if tail.len() >= 20 && tail.starts_with(b"AKIA") {
        let ok = tail[4..20]
            .iter()
            .all(|b| b.is_ascii_digit() || b.is_ascii_uppercase());
        let end_ok = tail.len() == 20 || !(tail[20].is_ascii_alphanumeric() || tail[20] == b'_');
        if ok && end_ok {
            return Some(20);
        }
    }

    None
}

/// Redact well-known API token prefixes (`ghp_`, `github_pat_`, `sk-`, `xox*-`, `AKIA*`).
fn redact_known_tokens(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    while i < bytes.len() {
        if let Some(len) = match_known_token_len(input, i) {
            out.push_str(REDACTED);
            i += len;
            continue;
        }
        let ch = input[i..].chars().next().unwrap_or('\0');
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

/// Redact userinfo (`https://user:pass@host`) and sensitive query params in URLs.
fn redact_urls(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    while i < bytes.len() {
        let scheme_len = if input[i..].starts_with("https://") {
            Some(8)
        } else if input[i..].starts_with("http://") {
            Some(7)
        } else {
            None
        };
        if let Some(len) = scheme_len {
            let mut end = i + len;
            while end < bytes.len()
                && !bytes[end].is_ascii_whitespace()
                && !matches!(bytes[end], b'"' | b'\'' | b'<' | b'>')
            {
                end += 1;
            }
            let url = &input[i..end];
            out.push_str(&redact_single_url(url, len));
            i = end;
            continue;
        }
        let ch = input[i..].chars().next().unwrap_or('\0');
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

fn redact_single_url(url: &str, scheme_len: usize) -> String {
    let scheme = &url[..scheme_len];
    let rest = &url[scheme_len..];
    let authority_end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    let authority = &rest[..authority_end];
    let after_authority = &rest[authority_end..];

    let mut out = String::with_capacity(url.len());
    out.push_str(scheme);
    if let Some(at_pos) = authority.rfind('@') {
        out.push_str(REDACTED);
        out.push('@');
        out.push_str(&authority[at_pos + 1..]);
    } else {
        out.push_str(authority);
    }

    if let Some(q_pos) = after_authority.find('?') {
        out.push_str(&after_authority[..=q_pos]);
        let query_and_frag = &after_authority[q_pos + 1..];
        let (query, frag) = query_and_frag.find('#').map_or((query_and_frag, ""), |f| {
            (&query_and_frag[..f], &query_and_frag[f..])
        });
        for (idx, part) in query.split('&').enumerate() {
            if idx > 0 {
                out.push('&');
            }
            if let Some((k, v)) = part.split_once('=') {
                out.push_str(k);
                out.push('=');
                if is_sensitive_key(k) {
                    out.push_str(REDACTED);
                } else {
                    out.push_str(v);
                }
            } else {
                out.push_str(part);
            }
        }
        out.push_str(frag);
    } else {
        out.push_str(after_authority);
    }
    out
}

/// Redact `key=value` fragments where `key` is sensitive.
fn redact_kv_secrets(input: &str) -> String {
    let bytes = input.as_bytes();
    let mut out = String::with_capacity(input.len());
    let mut i = 0;
    while i < bytes.len() {
        if is_ident_char(bytes[i])
            && (i == 0 || !(is_ident_char(bytes[i - 1]) || bytes[i - 1] == b'.'))
        {
            let mut key_end = i;
            while key_end < bytes.len() && is_ident_char(bytes[key_end]) {
                key_end += 1;
            }
            let key = &input[i..key_end];
            if key_end < bytes.len() && bytes[key_end] == b'=' && is_sensitive_key(key) {
                let val_start = key_end + 1;
                let mut val_end = val_start;
                if val_start < bytes.len() && matches!(bytes[val_start], b'"' | b'\'') {
                    let quote = bytes[val_start];
                    val_end += 1;
                    while val_end < bytes.len() && bytes[val_end] != quote {
                        if bytes[val_end] == b'\\' && val_end + 1 < bytes.len() {
                            val_end += 2;
                            continue;
                        }
                        val_end += 1;
                    }
                    out.push_str(key);
                    out.push('=');
                    out.push(quote as char);
                    out.push_str(REDACTED);
                    if val_end < bytes.len() {
                        out.push(quote as char);
                        i = val_end + 1;
                    } else {
                        i = val_end;
                    }
                    continue;
                }
                while val_end < bytes.len() && !is_kv_value_stop(bytes[val_end]) {
                    val_end += 1;
                }
                if val_end > val_start {
                    out.push_str(key);
                    out.push('=');
                    out.push_str(REDACTED);
                    i = val_end;
                    continue;
                }
            }
            out.push_str(key);
            i = key_end;
            continue;
        }
        let ch = input[i..].chars().next().unwrap_or('\0');
        out.push(ch);
        i += ch.len_utf8();
    }
    out
}

/// Redact secrets inside arbitrary log text and bound length to [`MAX_MESSAGE_CHARS`].
#[must_use]
pub fn redact_text(text: &str, extra_secrets: &[String]) -> String {
    let secrets = normalize_secrets(extra_secrets);
    let step1 = replace_extra_secrets(text, &secrets);
    let step2 = redact_json_secrets(&step1);
    let step3 = redact_auth_headers(&step2);
    let step4 = redact_known_tokens(&step3);
    let step5 = redact_urls(&step4);
    let step6 = redact_kv_secrets(&step5);
    truncate_chars(&step6, MAX_MESSAGE_CHARS)
}

/// Redact all sensitive fields of `event` before writing to any sink.
#[must_use]
pub fn redact_event(event: TelemetryEvent, extra_secrets: &[String]) -> TelemetryEvent {
    let secrets = normalize_secrets(extra_secrets);
    let clean = |text: &str| redact_text(text, &secrets);
    let clean_opt = |opt: Option<String>| opt.map(|v| clean(&v));

    let mut properties = BTreeMap::new();
    for (idx, (key, value)) in event.properties.into_iter().enumerate() {
        if idx >= MAX_PROPERTIES {
            break;
        }
        if is_sensitive_key(&key) && !matches!(value, ScalarValue::Null) {
            properties.insert(key, ScalarValue::String(REDACTED.to_owned()));
            continue;
        }
        let cleaned = match value {
            ScalarValue::String(s) => {
                ScalarValue::String(truncate_chars(&clean(&s), MAX_PROPERTY_STRING_CHARS))
            }
            other => other,
        };
        properties.insert(key, cleaned);
    }

    TelemetryEvent {
        timestamp: event.timestamp,
        level: event.level,
        source_context: clean(&event.source_context),
        message: clean(&event.message),
        message_template: clean_opt(event.message_template),
        source: event.source,
        correlation_id: clean_opt(event.correlation_id),
        saga_id: clean_opt(event.saga_id),
        step_id: clean_opt(event.step_id),
        epic_id: clean_opt(event.epic_id),
        batch_id: clean_opt(event.batch_id),
        dispatch_id: clean_opt(event.dispatch_id),
        ticket: clean_opt(event.ticket),
        properties,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn redacts_auth_tokens_urls_json_kv_and_extra_secrets() {
        let secret = "super-secret-value-1234";
        let sample = format!(
            "Authorization: Bearer tok_abc123; key={secret}; \
             ghp_1234567890abcdefghijklmnop; \
             https://alice:hunter2@example.com/api?token=xyz&keep=1; \
             {{\"password\":\"pw999\",\"ok\":\"yes\"}}; api_key=mykey123"
        );
        let cleaned = redact_text(&sample, &[secret.to_owned()]);
        for needle in [
            "tok_abc123",
            secret,
            "ghp_1234567890abcdefghijklmnop",
            "alice:hunter2",
            "token=xyz",
            "pw999",
            "mykey123",
        ] {
            assert!(!cleaned.contains(needle), "leaked {needle} in {cleaned}");
        }
        assert!(cleaned.contains("keep=1"));
        assert!(cleaned.contains("\"ok\":\"yes\""));
        assert!(cleaned.contains(REDACTED));
    }
}
