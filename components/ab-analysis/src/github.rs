//! The kill of S37.13: a dispatch of `flag-kill.yml` as the App `vilna-dispatch`. It is
//! the only thing that this job writes outside its own files.

use std::{fs, path::PathBuf};

use aws_lc_rs::{
    rand::SystemRandom,
    signature::{RSA_PKCS1_SHA256, RsaKeyPair},
};
use base64::{
    Engine,
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD},
};
use jiff::{Timestamp, ToSpan};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{Result, experiment::ORGANISATION};

const PLATFORM: &str = "bootstrap-infrastructure";
const MAX_REASON: usize = 500;

/// The inputs of `flag-kill.yml` (scripts/schemas/flag-kill-inputs.schema.json).
#[derive(Clone, Debug, PartialEq)]
pub struct KillRequest {
    pub repository: String,
    pub experiment: String,
    pub environment: String,
    /// It goes into a public pull request.
    pub reason: String,
}

pub trait Killer {
    fn kill(&self, request: &KillRequest) -> Result<()>;
}

/// Reads the App from the files `app-id`, `installation-id` and `private-key`.
pub struct GitHub {
    pub api: String,
    pub credentials: PathBuf,
    pub agent: ureq::Agent,
    pub now: fn() -> Timestamp,
}

impl Killer for GitHub {
    fn kill(&self, request: &KillRequest) -> Result<()> {
        let token = self.installation_token()?;
        let reason: String = request.reason.chars().take(MAX_REASON).collect();
        let path =
            format!("/repos/{ORGANISATION}/{PLATFORM}/actions/workflows/flag-kill.yml/dispatches");
        let body = json!({"ref": "refs/heads/main", "inputs": {
            "repository": request.repository,
            "experiment": request.experiment,
            "environment": request.environment,
            "reason": reason,
        }});
        self.post(&path, &token, "the dispatch", &body).map(|_| ())
    }
}

impl GitHub {
    /// A token for one repository with the one permission that the dispatch needs.
    fn installation_token(&self) -> Result<String> {
        #[derive(Deserialize)]
        struct Answer {
            token: String,
        }
        let installation = self.number("installation-id")?;
        let jwt = self.jwt()?;
        let path = format!("/app/installations/{installation}/access_tokens");
        let body = json!({"repositories": [PLATFORM], "permissions": {"actions": "write"}});
        let text = self.post(&path, &jwt, "the App token", &body)?;
        serde_json::from_str::<Answer>(&text)
            .map(|answer| answer.token)
            .map_err(|_| "GitHub sent an App token that is not understood".to_owned())
    }

    fn jwt(&self) -> Result<String> {
        let key = self.private_key()?;
        let now = (self.now)();
        // One minute back, because the clocks of a node and of GitHub can differ.
        let claims = json!({
            "iat": (now - 1.minute()).as_second(),
            "exp": (now + 8.minutes()).as_second(),
            "iss": self.number("app-id")?,
        });
        let head = URL_SAFE_NO_PAD.encode(r#"{"alg":"RS256","typ":"JWT"}"#);
        let text = format!("{head}.{}", URL_SAFE_NO_PAD.encode(claims.to_string()));
        let mut signature = vec![0; key.public_modulus_len()];
        key.sign(&RSA_PKCS1_SHA256, &SystemRandom::new(), text.as_bytes(), &mut signature)
            .map_err(|_| "cannot sign the App JWT".to_owned())?;
        Ok(format!("{text}.{}", URL_SAFE_NO_PAD.encode(signature)))
    }

    fn file(&self, name: &str) -> Result<String> {
        fs::read_to_string(self.credentials.join(name))
            .map_err(|_| format!("the credential file {name} is missing"))
    }

    fn number(&self, name: &str) -> Result<String> {
        let text = self.file(name)?.trim().to_owned();
        if text.is_empty() || !text.bytes().all(|c| c.is_ascii_digit()) {
            return Err(format!("the credential file {name} is not a number"));
        }
        Ok(text)
    }

    fn private_key(&self) -> Result<RsaKeyPair> {
        let bad = || "the credential file private-key is not an RSA key".to_owned();
        let text = self.file("private-key")?;
        let body: String = text.lines().filter(|line| !line.starts_with("-----")).collect();
        let der = STANDARD.decode(body).map_err(|_| bad())?;
        if text.contains("BEGIN RSA PRIVATE KEY") {
            RsaKeyPair::from_der(&der)
        } else {
            RsaKeyPair::from_pkcs8(&der)
        }
        .map_err(|_| bad())
    }

    fn post(&self, path: &str, auth: &str, what: &str, body: &Value) -> Result<String> {
        let mut response = self
            .agent
            .post(format!("{}{path}", self.api.trim_end_matches('/')))
            .header("Accept", "application/vnd.github+json")
            .header("Authorization", format!("Bearer {auth}"))
            .header("Content-Type", "application/json")
            .header("X-GitHub-Api-Version", "2022-11-28")
            .send(body.to_string())
            .map_err(|_| format!("GitHub is unreachable for {what}"))?;
        if !response.status().is_success() {
            return Err(format!("GitHub refused {what} (HTTP {})", response.status().as_u16()));
        }
        response
            .body_mut()
            .read_to_string()
            .map_err(|_| format!("GitHub is unreachable for {what}"))
    }
}
