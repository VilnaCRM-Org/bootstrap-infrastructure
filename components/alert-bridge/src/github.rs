//! The calls to GitHub, as an App. Each token is asked for one repository and one
//! permission, so a key with more rights still gives this program no more.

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
use serde::{Deserialize, de::DeserializeOwned};
use serde_json::{Value, json};

use crate::{MAX_ANSWER, Result};

/// GitHub lists at most 100 issues on a page.
const PAGE: usize = 100;
const MAX_PAGES: usize = 10;

/// An App: the files `app-id`, `installation-id` and `private-key` of one directory.
pub struct App {
    pub api: String,
    pub owner: String,
    pub repository: String,
    pub credentials: PathBuf,
    pub agent: ureq::Agent,
}

/// An installation token, only in memory and only for one event.
pub struct Token(String);

#[derive(Clone, Debug, Deserialize)]
pub struct Issue {
    pub number: u64,
    pub state: String,
    #[serde(default)]
    pub body: Option<String>,
    #[serde(default)]
    pub user: Option<User>,
    #[serde(default)]
    pub labels: Vec<Label>,
    /// Present when the issue is a pull request.
    #[serde(default)]
    pub pull_request: Option<Value>,
}

#[derive(Clone, Debug, Deserialize)]
pub struct User {
    pub login: String,
}

#[derive(Clone, Debug, Deserialize)]
pub struct Label {
    pub name: String,
}

impl App {
    /// `permission` is `issues` or `actions`.
    pub fn token(&self, permission: &str) -> Result<Token> {
        #[derive(Deserialize)]
        struct Answer {
            token: String,
        }
        let installation = self.number("installation-id")?;
        let url = format!("{}/app/installations/{installation}/access_tokens", self.api);
        let body = json!({"repositories": [self.repository], "permissions": {permission: "write"}});
        let request = self.agent.post(url);
        let answer: Answer = self.send(request, &self.jwt()?, "the App token", &body)?;
        Ok(Token(answer.token))
    }

    /// The name under which this App writes.
    fn login(&self) -> Result<String> {
        #[derive(Deserialize)]
        struct Answer {
            slug: String,
        }
        let request = headers(self.agent.get(format!("{}/app", self.api)), &self.jwt()?);
        let answer: Answer = read(request.call(), "the name of the App")?;
        Ok(format!("{}[bot]", answer.slug))
    }

    /// All issues with a label that this App opened, newest change first; `open` leaves out
    /// the closed ones. An issue of somebody else can hold a made-up state.
    pub fn issues(&self, token: &Token, label: &str, open: bool) -> Result<Vec<Issue>> {
        let state = if open { "open" } else { "all" };
        let login = self.login()?;
        let mine = |issue: &Issue| {
            issue.pull_request.is_none()
                && issue.user.as_ref().is_some_and(|user| user.login == login)
        };
        let mut found = Vec::new();
        for page in 1..=MAX_PAGES {
            let path = format!(
                "issues?labels={label}&state={state}&sort=updated&per_page={PAGE}&page={page}"
            );
            let request = headers(self.agent.get(self.url(&path)), &token.0);
            let issues: Vec<Issue> = read(request.call(), "the list of issues")?;
            let last = issues.len() < PAGE;
            found.extend(issues.into_iter().filter(mine));
            if last {
                return Ok(found);
            }
        }
        // Going on would open an issue again that is only not on these pages.
        Err(format!("more than {} issues have the label {label}", PAGE * MAX_PAGES))
    }

    /// `None` when the issue was deleted or moved.
    pub fn issue(&self, token: &Token, number: u64) -> Result<Option<Issue>> {
        let request = self.agent.get(self.url(&format!("issues/{number}")));
        let answer = headers(request, &token.0).call();
        if answer.as_ref().is_ok_and(|a| matches!(a.status().as_u16(), 301 | 404 | 410)) {
            return Ok(None);
        }
        read(answer, "an issue").map(Some)
    }

    pub fn create(&self, token: &Token, title: &str, body: &str, label: &str) -> Result<Issue> {
        let content = json!({"title": title, "body": body, "labels": [label]});
        self.send(self.agent.post(self.url("issues")), &token.0, "the new issue", &content)
    }

    pub fn edit(&self, token: &Token, number: u64, body: &str) -> Result<()> {
        let request = self.agent.patch(self.url(&format!("issues/{number}")));
        self.send::<Value>(request, &token.0, "the edit of an issue", &json!({"body": body}))
            .map(|_| ())
    }

    pub fn comment(&self, token: &Token, number: u64, body: &str) -> Result<()> {
        let request = self.agent.post(self.url(&format!("issues/{number}/comments")));
        self.send::<Value>(request, &token.0, "a comment", &json!({"body": body})).map(|_| ())
    }

    /// Starts a workflow on `main`. The answer has no body.
    pub fn dispatch(&self, token: &Token, workflow: &str, inputs: &Value) -> Result<()> {
        let url = self.url(&format!("actions/workflows/{workflow}/dispatches"));
        let body = json!({"ref": "main", "inputs": inputs}).to_string();
        text(headers(self.agent.post(url), &token.0).send(body), "the dispatch").map(|_| ())
    }

    fn url(&self, path: &str) -> String {
        format!("{}/repos/{}/{}/{path}", self.api, self.owner, self.repository)
    }

    fn send<T: DeserializeOwned>(
        &self,
        request: ureq::RequestBuilder<ureq::typestate::WithBody>,
        auth: &str,
        what: &str,
        body: &Value,
    ) -> Result<T> {
        read(headers(request, auth).send(body.to_string()), what)
    }

    fn jwt(&self) -> Result<String> {
        let key = self.private_key()?;
        let now = Timestamp::now();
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
}

fn headers<B>(request: ureq::RequestBuilder<B>, auth: &str) -> ureq::RequestBuilder<B> {
    request
        .header("Accept", "application/vnd.github+json")
        .header("Authorization", format!("Bearer {auth}"))
        .header("Content-Type", "application/json")
        .header("X-GitHub-Api-Version", "2022-11-28")
}

type Answer = std::result::Result<ureq::http::Response<ureq::Body>, ureq::Error>;

fn text(answer: Answer, what: &str) -> Result<String> {
    let unreachable = || format!("GitHub is unreachable for {what}");
    let mut response = answer.map_err(|_| unreachable())?;
    if !response.status().is_success() {
        return Err(format!("GitHub refused {what} (HTTP {})", response.status().as_u16()));
    }
    let body = response.body_mut().with_config().limit(MAX_ANSWER);
    body.read_to_string().map_err(|_| unreachable())
}

fn read<T: DeserializeOwned>(answer: Answer, what: &str) -> Result<T> {
    serde_json::from_str(&text(answer, what)?)
        .map_err(|_| format!("GitHub sent an answer for {what} that is not understood"))
}
