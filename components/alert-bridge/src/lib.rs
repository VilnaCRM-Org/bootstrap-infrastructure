//! Turns the alerts of Alertmanager and the reports of restore drills into GitHub issues,
//! and the alert of a broken flag guardrail into a run of `flag-kill.yml` (S9.4, S9.7,
//! S9.11). The issues are public, so every text goes through [`redact`].

pub mod alert;
pub mod drill;
pub mod evidence;
pub mod github;
pub mod issue;
pub mod kill;
pub mod redact;
pub mod server;

/// Errors are texts for the log. None of them holds a token or the answer of a server.
pub type Result<T> = std::result::Result<T, String>;

/// The largest answer that is read from another program.
pub const MAX_ANSWER: u64 = 4 * 1024 * 1024;

/// The HTTP client: no redirects, a time limit, the certificates of the system.
pub fn http_agent(seconds: u64) -> ureq::Agent {
    let tls = ureq::tls::TlsConfig::builder()
        .root_certs(ureq::tls::RootCerts::PlatformVerifier)
        .unversioned_rustls_crypto_provider(std::sync::Arc::new(
            rustls::crypto::aws_lc_rs::default_provider(),
        ))
        .build();
    ureq::Agent::config_builder()
        .tls_config(tls)
        .timeout_global(Some(std::time::Duration::from_secs(seconds)))
        .max_redirects(0)
        .http_status_as_error(false)
        .user_agent("alert-bridge")
        .build()
        .into()
}

/// A name that may stand in a title, a query and a workflow input.
pub fn is_name(text: &str) -> bool {
    (1..=63).contains(&text.len())
        && text.bytes().all(|c| c.is_ascii_alphanumeric() || b"-_.".contains(&c))
        && text.as_bytes()[0].is_ascii_alphanumeric()
}
