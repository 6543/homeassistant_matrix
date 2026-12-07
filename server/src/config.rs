use std::net::SocketAddr;
use std::path::PathBuf;

use anyhow::{Context, Result, bail};

const DEFAULT_LISTEN: &str = "0.0.0.0:8765";
const DEFAULT_DATA_DIR: &str = "/data";

#[derive(Debug, Clone)]
pub struct Config {
    pub listen: SocketAddr,
    pub data_dir: PathBuf,
    pub token: String,
}

impl Config {
    pub fn from_env() -> Result<Self> {
        Self::from_lookup(|key| std::env::var(key).ok())
    }

    fn from_lookup(get: impl Fn(&str) -> Option<String>) -> Result<Self> {
        let listen = get("MATRIX_HA_LISTEN")
            .unwrap_or_else(|| DEFAULT_LISTEN.to_string())
            .parse()
            .context("MATRIX_HA_LISTEN must be an address like 0.0.0.0:8765")?;
        let data_dir = get("MATRIX_HA_DATA_DIR")
            .unwrap_or_else(|| DEFAULT_DATA_DIR.to_string())
            .into();
        let token = match (get("MATRIX_HA_TOKEN"), get("MATRIX_HA_TOKEN_FILE")) {
            (Some(token), None) => token,
            (None, Some(path)) => std::fs::read_to_string(&path)
                .with_context(|| format!("cannot read MATRIX_HA_TOKEN_FILE {path}"))?
                .trim()
                .to_string(),
            (Some(_), Some(_)) => bail!("set MATRIX_HA_TOKEN or MATRIX_HA_TOKEN_FILE, not both"),
            (None, None) => bail!("set MATRIX_HA_TOKEN or MATRIX_HA_TOKEN_FILE"),
        };
        if token.is_empty() {
            bail!("the client token is empty");
        }
        Ok(Self {
            listen,
            data_dir,
            token,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn lookup<'a>(vars: &'a [(&'a str, &'a str)]) -> impl Fn(&str) -> Option<String> + 'a {
        |key| {
            vars.iter()
                .find(|(k, _)| *k == key)
                .map(|(_, v)| v.to_string())
        }
    }

    #[test]
    fn defaults() {
        let c = Config::from_lookup(lookup(&[("MATRIX_HA_TOKEN", "t")])).unwrap();
        assert_eq!(c.listen.to_string(), DEFAULT_LISTEN);
        assert_eq!(c.data_dir, PathBuf::from(DEFAULT_DATA_DIR));
        assert_eq!(c.token, "t");
    }

    #[test]
    fn token_from_file() {
        let path = std::env::temp_dir().join(format!("matrix-ha-token-{}", std::process::id()));
        std::fs::write(&path, "secret\n").unwrap();
        let file = path.to_str().unwrap();
        let c = Config::from_lookup(lookup(&[("MATRIX_HA_TOKEN_FILE", file)])).unwrap();
        std::fs::remove_file(&path).unwrap();
        assert_eq!(c.token, "secret");
    }

    #[test]
    fn token_errors() {
        assert!(Config::from_lookup(lookup(&[])).is_err());
        assert!(Config::from_lookup(lookup(&[("MATRIX_HA_TOKEN", "")])).is_err());
        let both = [("MATRIX_HA_TOKEN", "t"), ("MATRIX_HA_TOKEN_FILE", "/x")];
        assert!(Config::from_lookup(lookup(&both)).is_err());
    }

    #[test]
    fn bad_listen() {
        let vars = [("MATRIX_HA_TOKEN", "t"), ("MATRIX_HA_LISTEN", "nope")];
        assert!(Config::from_lookup(lookup(&vars)).is_err());
    }
}
