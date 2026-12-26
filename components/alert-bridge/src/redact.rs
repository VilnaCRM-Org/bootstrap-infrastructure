//! What a public issue may show of a text. The rules are those of the status page
//! (`platform/addons/status-page/files/report.py`), and both run the cases in
//! `tests/fixtures/redaction/cases.json`. This one is stricter: it hides every address and
//! every host name of the cluster, because everybody can read the issues. It is a best
//! effort and no proof, so log lines stay out unless the owner turns them on.

use std::{borrow::Cow, net::Ipv6Addr, sync::LazyLock};

use regex::{Captures, Regex};

const HIDDEN: &str = "[hidden]";
const MAX_RAW: usize = 2000;
const MAX_LINE: usize = 400;
/// The namespaces of the platform: `<service>.<namespace>` is a host name in the cluster.
const NAMESPACES: &str = "databases|observability|argocd|edge|logs|cloudflared|alert-bridge";

/// No count in the patterns: this engine takes linear time anyway, and hides more so.
struct Rules {
    colour: Regex,
    first: Vec<(Regex, &'static str)>,
    pair: Regex,
    bare: Regex,
    second: Vec<(Regex, &'static str)>,
    /// IPv6, with one sign before it that belongs to no word.
    long: Regex,
    /// IPv4, wherever it stands.
    short: Regex,
    run: Regex,
}

static RULES: LazyLock<Rules> = LazyLock::new(|| {
    let new = |text: &str| Regex::new(text).expect("the pattern is constant");
    let block = "[A-Z0-9 ]*PRIVATE KEY";
    // `%3D` is an escaped `=`.
    let separator = r#"(?:\\*["'])?(?:\s?(?:=>|[:=]|%3[AaDd])\s?|\sis\s)"#;
    Rules {
        colour: new(r"\x1b\[[0-9;]*m|\p{Cf}"),
        first: vec![
            (new(&format!("-----BEGIN {block}.*?(?:-----END {block}[-]*|$)")), HIDDEN),
            (new(&format!("^.*-----END {block}[-]*")), HIDDEN),
            (new(r"eyJ[\w-]{5,}(?:\.[\w-]*)*"), HIDDEN),
            (new(r"(?:gh[a-z]_|github_pat_|xox[a-z]-|xapp-|glpat-|sk-|npm_)[\w-]{10,}"), HIDDEN),
            (new("(?:AKIA|ASIA)[A-Z0-9]{12,}"), HIDDEN),
            (new(r"(?i)(bearer|basic)[\s:=]+[\w.~+/=-]{8,}"), "$1 [hidden]"),
            (new(&format!("(?i)((?:cookies?|authorization){separator}).*")), "${1}[hidden]"),
        ],
        pair: new(&format!(
            r"(?i)(?:password|passwd|passphrase|pwd|secret|token|(?:api|private)[_-]?key|credential)[\w.-]*{separator}"
        )),
        bare: new(r#"^(?:[\[{].*|[^\s"']*)"#),
        second: vec![
            (new(r"://[^\s@]+@"), "://[hidden]@"),
            (new(r#"\?[^\s"']+"#), "?[hidden]"),
            (new(r"[\w.%+-]+@[\w-]+(?:\.[\w-]+)+"), HIDDEN),
            (new(r"(?i)\b[\w-]+(?:\.[\w-]+)*\.(?:svc|local|internal|lan)\b"), "[host]"),
            // Names that the provider gives its machines, and addresses written as a name.
            (new(r"(?i)\b[\w-]+(?:\.[\w-]+)*\.contaboserver\.net\b|\bvmi\d+\b"), "[host]"),
            (new(&format!(r"(?i)\b[\w-]+\.(?:{NAMESPACES})\b")), "[host]"),
            (new(r"(^|\D)\d{1,3}(?:-\d{1,3}){3}\b"), "${1}[address]"),
        ],
        long: new(r"(^|[\W_])([0-9A-Fa-f:]*:[0-9A-Fa-f:.]+)"),
        short: new(r"\d{1,3}(?:\.\d{1,3}){3}"),
        run: new("[A-Za-z0-9+/]{40,}={0,2}"),
    }
});

/// Returns `text` as one printable ASCII line without credentials, people, addresses and
/// host names of the cluster.
pub fn clean(text: &str) -> String {
    let rules = &*RULES;
    let raw: String = text.chars().take(MAX_RAW).collect();
    let line = raw.split_whitespace().collect::<Vec<_>>().join(" ");
    let line = rules.colour.replace_all(&line, "");
    let mut line: String = line.chars().filter(|c| !c.is_control()).collect();
    replace(&mut line, &rules.first);
    line = hide_pairs(&line);
    replace(&mut line, &rules.second);
    let line = rules.long.replace_all(&line, |found: &Captures| {
        // A time such as 02:37:12 looks like an address, but is none. The last sign can
        // belong to the sentence, and the first one to the word before.
        let text = &found[2];
        let short = text.trim_end_matches([':', '.']);
        let after = |text: &'_ str| text.find(':').map_or(0, |place| place + 1);
        let tries = [text, short, &text[after(text)..], &short[after(short)..]];
        match tries.into_iter().find(|text| text.parse::<Ipv6Addr>().is_ok()) {
            Some(address) => found[0].replace(address, "[address]"),
            None => found[0].to_owned(),
        }
    });
    let line = rules.short.replace_all(&line, "[address]");
    let line = rules.run.replace_all(&line, |found: &Captures| {
        // A digest or a path has no capital letter.
        if found[0].bytes().any(|c| c.is_ascii_uppercase()) {
            Cow::Borrowed(HIDDEN)
        } else {
            Cow::Owned(found[0].to_owned())
        }
    });
    let line: String = line.chars().map(|c| if c.is_ascii() { c } else { '?' }).collect();
    if line.len() > MAX_LINE { format!("{}...", &line[..MAX_LINE]) } else { line }
}

/// As [`clean`], for a line inside a code block: nothing in it can end the block.
pub fn in_block(text: &str) -> String {
    clean(text).replace('`', "'")
}

fn replace(line: &mut String, patterns: &[(Regex, &'static str)]) {
    for (pattern, with) in patterns {
        if let Cow::Owned(new) = pattern.replace_all(line, *with) {
            *line = new;
        }
    }
}

/// Hides the value after each name such as `password`, also in escaped JSON.
fn hide_pairs(text: &str) -> String {
    let mut out = String::new();
    let mut place = 0;
    while let Some(found) = RULES.pair.find_at(text, place) {
        out.push_str(&text[place..found.end()]);
        out.push_str(HIDDEN);
        place = found.end() + value_length(&text[found.end()..]);
    }
    out + &text[place..]
}

fn value_length(text: &str) -> usize {
    let slashes = text.bytes().take_while(|c| *c == b'\\').count();
    match text.as_bytes().get(slashes) {
        Some(quote @ (b'"' | b'\'')) => {
            let start = slashes + 1;
            start + closing_quote(&text.as_bytes()[start..], slashes, *quote)
        }
        _ => RULES.bare.find(text).map_or(0, |found| found.end()),
    }
}

/// A quote with more backslashes than the opening one is inside the value.
fn closing_quote(text: &[u8], level: usize, quote: u8) -> usize {
    let mut slashes = 0;
    for (place, byte) in text.iter().enumerate() {
        if *byte == quote && slashes <= level {
            return place - slashes;
        }
        slashes = if *byte == b'\\' { slashes + 1 } else { 0 };
    }
    text.len()
}

#[cfg(test)]
mod tests {
    use std::time::{Duration, Instant};

    use serde::Deserialize;

    use super::*;

    #[derive(Deserialize)]
    struct Case {
        line: String,
        hidden: String,
    }

    /// Made-up credentials, put together here so that a secret scan does not stop at them.
    fn sample(text: &str) -> String {
        text.replace("<jwt>", &["eyJhbGciOiJub25l", "eyJzdWIiOiJ4In0", "c2ln"].join("."))
            .replace("<github>", &format!("ghs_{}", "a1B2".repeat(9)))
            .replace("<run>", &"Ab1+".repeat(12))
    }

    #[test]
    fn hides_what_the_status_page_hides() {
        let cases: Vec<Case> =
            serde_json::from_str(include_str!("../../../tests/fixtures/redaction/cases.json"))
                .unwrap();
        assert!(cases.len() > 30);
        // What only this program must hide.
        let more: Vec<Case> =
            serde_json::from_str(include_str!("../../../tests/fixtures/redaction/bridge.json"))
                .unwrap();
        for case in cases.into_iter().chain(more) {
            let (line, hidden) = (sample(&case.line), sample(&case.hidden));
            assert!(line.contains(&hidden));
            let shown = clean(&line);
            assert!(!shown.contains(&hidden), "{shown}");
            let marks = [HIDDEN, "[address]", "[host]"];
            assert!(marks.iter().any(|mark| shown.contains(mark)), "{shown}");
        }
    }

    #[test]
    fn hides_the_addresses_and_hosts_of_the_cluster() {
        assert_eq!(
            clean("dial tcp 10.42.0.7:6443 fd00::1 pg-rw.databases.svc:5432 a.b.svc.cluster.local"),
            "dial tcp [address]:6443 [address] [host]:5432 [host]"
        );
    }

    #[test]
    fn keeps_what_a_diagnosis_needs() {
        for line in [
            "refused at 02:37:12",
            "since 2026-12-26T10:00:00Z",
            "deploy website-6c4f9b7d5c of 2026-12-26-10 in std::io",
            "image sha256:5862d971d1f0ae26b258 pulled, version v3.6.3",
            "GET /apis/apps/v1/namespaces/edge/deployments/traefik failed",
        ] {
            assert_eq!(clean(line), line);
        }
    }

    #[test]
    fn hides_a_private_key_in_one_message() {
        let key = format!("RSA PRIVATE{}", " KEY");
        let body = format!("MIIEow{}", "Ab1+".repeat(14));
        for joint in ["\n", "\\n"] {
            let text = format!(
                "failed: {joint}-----BEGIN {key}-----{joint}{body}{joint}-----END {key}-----"
            );
            let shown = clean(&text);
            assert!(!shown.contains("Ab1+") && shown.contains(HIDDEN), "{shown}");
        }
    }

    #[test]
    fn returns_one_short_ascii_line() {
        assert_eq!(clean("a\tb\n\x1b[1;31mc\0d \u{457}"), "a b cd ?");
        assert_eq!(clean(&"x.".repeat(5000)).len(), MAX_LINE + 3);
        assert_eq!(in_block("```\n@everyone"), "''' @everyone");
    }

    #[test]
    fn a_long_line_takes_linear_time() {
        let start = Instant::now();
        for part in ["a", "token", "token:\"\\", "eyJ", "a.", "1:", "?", "://", "cookie"] {
            hide_pairs(&part.repeat(200_000 / part.len()));
            clean(&part.repeat(200_000 / part.len()));
        }
        assert!(start.elapsed() < Duration::from_secs(20));
    }
}
