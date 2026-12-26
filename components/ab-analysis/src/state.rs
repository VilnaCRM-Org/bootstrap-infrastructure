//! What the job remembers between two runs, in one file. The offsets and the counts are
//! saved together, so an event is counted once, also after a crash.

use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    io::ErrorKind,
    path::Path,
};

use jiff::Timestamp;
use serde::{Deserialize, Serialize};

use crate::{Result, experiment::Experiment, source::Offsets};

const VERSION: u32 = 1;

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct State {
    pub version: u32,
    pub offsets: Offsets,
    pub experiments: BTreeMap<String, Tracked>,
    /// Ended experiments whose result is not in an issue yet.
    #[serde(default)]
    pub ended: Vec<Tracked>,
}

/// An experiment with its counts.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Tracked {
    pub experiment: Experiment,
    #[serde(default)]
    pub variants: BTreeMap<String, Count>,
    #[serde(default)]
    pub forced: u64,
    #[serde(default)]
    pub kill: Option<Kill>,
}

#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Count {
    pub evaluations: u64,
    /// The first 16 characters of each hash: enough to tell users apart.
    pub users: BTreeSet<String>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Kill {
    /// The last request.
    pub requested_at: Timestamp,
    pub requests: u32,
    pub reason: String,
}

impl Default for State {
    fn default() -> Self {
        Self {
            version: VERSION,
            offsets: Offsets::new(),
            experiments: BTreeMap::new(),
            ended: Vec::new(),
        }
    }
}

impl State {
    /// A missing file is the first run. A broken one is an error, never a new start.
    pub fn load(path: &Path) -> Result<Self> {
        let text = match fs::read_to_string(path) {
            Ok(text) => text,
            Err(error) if error.kind() == ErrorKind::NotFound => return Ok(Self::default()),
            Err(error) => return Err(format!("cannot read the state: {error}")),
        };
        let state: Self = serde_json::from_str(&text)
            .map_err(|error| format!("the state is not valid: {error}"))?;
        if state.version != VERSION {
            return Err(format!("the state has the unknown version {}", state.version));
        }
        Ok(state)
    }

    pub fn save(&self, path: &Path) -> Result<()> {
        write_json(path, self)
    }
}

/// Replaces the file in one step, so a crash leaves the old one.
pub fn write_json(path: &Path, value: &impl Serialize) -> Result<()> {
    let fail = |error: std::io::Error| format!("cannot write {}: {error}", path.display());
    let mut text = serde_json::to_vec_pretty(value).map_err(|error| fail(error.into()))?;
    text.push(b'\n');
    let part = path.with_extension("part");
    fs::write(&part, text).map_err(fail)?;
    fs::File::open(&part).and_then(|file| file.sync_all()).map_err(fail)?;
    fs::rename(&part, path).map_err(fail)
}
