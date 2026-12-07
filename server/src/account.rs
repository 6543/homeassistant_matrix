//! The Matrix account: login, restore on start, logout.

use std::path::{Path, PathBuf};

use matrix_bot::matrix_sdk;
use matrix_bot::matrix_sdk::ruma::api::error::ErrorKind;
use matrix_bot::{Bot, MatrixConfig};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::protocol::ApiError;

const ACCOUNT_FILE: &str = "account.json";
const STATE_DIR: &str = "matrix";
const DEVICE_NAME: &str = "Home Assistant";

/// What the server needs to restore the session after a restart. The access
/// token stays in matrix-bot's state file.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
struct Saved {
    homeserver: String,
    user: String,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LoginArgs {
    pub(crate) homeserver: String,
    pub(crate) user: String,
    pub(crate) password: String,
}

pub struct Account {
    data_dir: PathBuf,
    logged_in: Option<(Saved, Bot)>,
}

impl Account {
    /// Restore the saved session, if there is one.
    pub async fn open(data_dir: &Path) -> anyhow::Result<Self> {
        let mut account = Self {
            data_dir: data_dir.to_path_buf(),
            logged_in: None,
        };
        let Some(saved) = account.load()? else {
            return Ok(account);
        };
        let Some(bot) = account.restore(&saved, json!({})).await? else {
            tracing::warn!("account saved without a Matrix session, staying logged out");
            return Ok(account);
        };
        tracing::info!(user = %saved.user, "session restored");
        account.logged_in = Some((saved, bot));
        Ok(account)
    }

    /// Connect again on the same session, with secrets for the next step:
    /// `password` (when the homeserver asks for it) and `recovery_key`.
    /// matrix-bot reads both only from its config.
    pub async fn reconnect(&mut self, extra: Value) -> Result<(), ApiError> {
        let Some((saved, bot)) = self.logged_in.take() else {
            return Err(ApiError::new("not_logged_in", "log in first"));
        };
        // two clients must not share the encryption store
        drop(bot);
        let with_extra = self.restore(&saved, extra).await;
        let (bot, result) = match with_extra {
            Ok(Some(bot)) => (bot, Ok(())),
            Ok(None) => return Err(internal("the Matrix session is gone")),
            Err(e) => {
                tracing::warn!("reconnect failed: {e:#}");
                // stay logged in without the extra secrets
                let bot = self.restore(&saved, json!({})).await.map_err(internal)?;
                let bot = bot.ok_or_else(|| internal("the Matrix session is gone"))?;
                (bot, Err(ApiError::new("invalid_args", format!("{e:#}"))))
            }
        };
        self.logged_in = Some((saved, bot));
        result
    }

    /// Log in with the session matrix-bot saved. `None` without a session.
    async fn restore(&self, saved: &Saved, extra: Value) -> anyhow::Result<Option<Bot>> {
        let state = matrix_bot::state::State::load(&self.state_dir())?;
        let Some(session) = state.session else {
            return Ok(None);
        };
        let mut login = json!({
            "access_token": session.access_token.expose(),
            "device_id": session.device_id,
        });
        login
            .as_object_mut()
            .expect("object literal")
            .extend(extra.as_object().cloned().unwrap_or_default());
        let bot = Bot::login(self.matrix_config(saved, login)?).await?;
        bot.initial_sync().await?;
        Ok(Some(bot))
    }

    pub fn bot(&self) -> Result<&Bot, ApiError> {
        self.logged_in
            .as_ref()
            .map(|(_, bot)| bot)
            .ok_or_else(|| ApiError::new("not_logged_in", "log in first"))
    }

    pub async fn status(&self) -> Value {
        match &self.logged_in {
            None => json!({"logged_in": false}),
            Some((saved, bot)) => json!({
                "logged_in": true,
                "homeserver": saved.homeserver,
                "user_id": bot.user_id(),
                "device_id": bot.client().device_id().map(|d| d.to_string()),
            }),
        }
    }

    pub async fn login(&mut self, args: LoginArgs) -> Result<Value, ApiError> {
        if self.logged_in.is_some() {
            return Err(ApiError::new("already_logged_in", "log out first"));
        }
        let saved = Saved {
            homeserver: args.homeserver,
            user: args.user,
        };
        let config = self
            .matrix_config(&saved, json!({"password": args.password}))
            .map_err(|e| ApiError::new("invalid_args", e.to_string()))?;
        let bot = Bot::login(config).await.map_err(|e| login_error(&e))?;
        bot.initial_sync().await.map_err(|e| login_error(&e))?;
        self.save(&saved).map_err(internal)?;
        let result = json!({
            "user_id": bot.user_id(),
            "device_id": bot.client().device_id().map(|d| d.to_string()),
        });
        tracing::info!(user = %saved.user, "logged in");
        self.logged_in = Some((saved, bot));
        Ok(result)
    }

    pub async fn logout(&mut self) -> Result<Value, ApiError> {
        let bot = self.bot()?;
        bot.client()
            .logout()
            .await
            .map_err(|e| login_error(&anyhow::Error::from(e).context("logout failed")))?;
        self.logged_in = None;
        for path in [self.data_dir.join(ACCOUNT_FILE), self.state_dir()] {
            let removed = if path.is_dir() {
                std::fs::remove_dir_all(&path)
            } else {
                std::fs::remove_file(&path)
            };
            match removed {
                Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(internal(e)),
                _ => {}
            }
        }
        tracing::info!("logged out");
        Ok(json!({}))
    }

    fn state_dir(&self) -> PathBuf {
        self.data_dir.join(STATE_DIR)
    }

    fn matrix_config(&self, saved: &Saved, login: Value) -> anyhow::Result<matrix_bot::Config> {
        let mut config = json!({
            "homeserver": saved.homeserver,
            "user": saved.user,
            "state_dir": self.state_dir(),
            "display_name": DEVICE_NAME,
            // never replace an identity without the user asking for it
            "identity": {"on_unknown": "verify"},
            // who may invite comes with the room settings
            "invite": {"empty_means": "nobody"},
        });
        config
            .as_object_mut()
            .expect("object literal")
            .extend(login.as_object().cloned().unwrap_or_default());
        Ok(serde_json::from_value::<MatrixConfig>(config)?.resolve()?)
    }

    fn load(&self) -> anyhow::Result<Option<Saved>> {
        match std::fs::read(self.data_dir.join(ACCOUNT_FILE)) {
            Ok(bytes) => Ok(Some(serde_json::from_slice(&bytes)?)),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
            Err(e) => Err(e.into()),
        }
    }

    fn save(&self, saved: &Saved) -> std::io::Result<()> {
        std::fs::write(
            self.data_dir.join(ACCOUNT_FILE),
            serde_json::to_vec_pretty(saved)?,
        )
    }
}

pub(crate) fn internal(e: impl std::fmt::Display) -> ApiError {
    ApiError::new("internal", e.to_string())
}

/// Map a login or logout failure to the protocol error codes.
pub(crate) fn login_error(err: &anyhow::Error) -> ApiError {
    let Some(sdk) = err
        .chain()
        .find_map(|e| e.downcast_ref::<matrix_sdk::Error>())
    else {
        return internal(format!("{err:#}"));
    };
    // asked again for auth after we sent the password: it was wrong
    if sdk.as_uiaa_response().is_some() {
        return ApiError::new("invalid_auth", "the homeserver refused the password");
    }
    match sdk.client_api_error_kind() {
        Some(ErrorKind::Forbidden | ErrorKind::UserDeactivated | ErrorKind::InvalidUsername) => {
            ApiError::new(
                "invalid_auth",
                "the homeserver refused the user or password",
            )
        }
        Some(_) => internal(format!("{err:#}")),
        // no Matrix answer at all: wrong URL, DNS, TLS, down
        None if matches!(sdk, matrix_sdk::Error::Http(_)) => {
            ApiError::new("cannot_connect", format!("{err:#}"))
        }
        None => internal(format!("{err:#}")),
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    fn account(dir: &Path) -> Account {
        Account {
            data_dir: dir.to_path_buf(),
            logged_in: None,
        }
    }

    fn saved() -> Saved {
        Saved {
            homeserver: "https://matrix.example.org".into(),
            user: "@ha:example.org".into(),
        }
    }

    #[test]
    fn save_and_load() {
        let dir = tempfile::tempdir().unwrap();
        let a = account(dir.path());
        assert_eq!(a.load().unwrap(), None);
        a.save(&saved()).unwrap();
        assert_eq!(a.load().unwrap(), Some(saved()));
    }

    #[test]
    fn config_checks_the_values() {
        let dir = tempfile::tempdir().unwrap();
        let a = account(dir.path());
        let pw = json!({"password": "pw"});
        assert!(a.matrix_config(&saved(), pw.clone()).is_ok());
        let mut bad_user = saved();
        bad_user.user = "ha".into();
        assert!(a.matrix_config(&bad_user, pw.clone()).is_err());
        let mut bad_url = saved();
        bad_url.homeserver = "matrix.example.org".into();
        assert!(a.matrix_config(&bad_url, pw).is_err());
    }

    pub(crate) fn env(key: &str, default: &str) -> String {
        std::env::var(key).unwrap_or_else(|_| default.to_string())
    }

    pub(crate) fn login_args(homeserver: &str, password: &str) -> LoginArgs {
        LoginArgs {
            homeserver: homeserver.into(),
            user: env("MATRIX_HA_TEST_USER", "@ha:localhost"),
            password: password.into(),
        }
    }

    /// dev/synapse.sh start && dev/synapse.sh user ha secret1
    /// cargo test -- --ignored
    #[tokio::test]
    #[ignore = "needs a homeserver, see dev/synapse.sh"]
    async fn login_restore_logout() {
        let hs = env("MATRIX_HA_TEST_HOMESERVER", "http://localhost:8008");
        let password = env("MATRIX_HA_TEST_PASSWORD", "secret1");
        let dir = tempfile::tempdir().unwrap();

        let mut a = Account::open(dir.path()).await.unwrap();
        let err = a.login(login_args(&hs, "wrong")).await.unwrap_err();
        assert_eq!(err.code, "invalid_auth");
        let err = a
            .login(login_args("http://127.0.0.1:1", &password))
            .await
            .unwrap_err();
        assert_eq!(err.code, "cannot_connect");

        let result = a.login(login_args(&hs, &password)).await.unwrap();
        let device = result["device_id"].clone();
        assert!(device.is_string());
        let err = a.login(login_args(&hs, &password)).await.unwrap_err();
        assert_eq!(err.code, "already_logged_in");
        drop(a);

        let mut a = Account::open(dir.path()).await.unwrap();
        let status = a.status().await;
        assert_eq!(status["logged_in"], true);
        assert_eq!(status["device_id"], device);

        a.logout().await.unwrap();
        assert_eq!(a.status().await["logged_in"], false);
        assert!(!dir.path().join(ACCOUNT_FILE).exists());
        assert!(!dir.path().join(STATE_DIR).exists());
        let a = Account::open(dir.path()).await.unwrap();
        assert_eq!(a.status().await["logged_in"], false);
    }

    #[tokio::test]
    async fn open_without_saved_account() {
        let dir = tempfile::tempdir().unwrap();
        let a = Account::open(dir.path()).await.unwrap();
        assert_eq!(a.status().await, json!({"logged_in": false}));
        assert_eq!(a.bot().err().unwrap().code, "not_logged_in");
    }
}
