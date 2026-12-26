//! The A/B analysis job (S37.12). It reads evaluation events, counts them for each
//! variant, asks the guardrail queries and ends an experiment through `flag-kill.yml`.
//! It never ends an experiment because of missing data and never names a winner.

pub mod analysis;
pub mod event;
pub mod experiment;
pub mod github;
pub mod metrics;
pub mod source;
pub mod state;

/// Errors are texts for the log. None of them holds a token or the answer of a server.
pub type Result<T> = std::result::Result<T, String>;

/// The HTTP client of the job: no redirects, a time limit, the certificates of the system.
pub fn http_agent() -> ureq::Agent {
    let tls = ureq::tls::TlsConfig::builder()
        .root_certs(ureq::tls::RootCerts::PlatformVerifier)
        .unversioned_rustls_crypto_provider(std::sync::Arc::new(
            rustls::crypto::aws_lc_rs::default_provider(),
        ))
        .build();
    ureq::Agent::config_builder()
        .tls_config(tls)
        .timeout_global(Some(std::time::Duration::from_secs(20)))
        .max_redirects(0)
        .http_status_as_error(false)
        .user_agent("ab-analysis")
        .build()
        .into()
}
