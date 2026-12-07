//! Encryption identity: status, setup, reset.

use matrix_bot::matrix_sdk::encryption::backups::BackupState;
use matrix_bot::{Bot, IdentityError, IdentityOutcome};
use serde::Deserialize;
use serde_json::{Map, Value, json};

use crate::account::{Account, internal, login_error};
use crate::protocol::ApiError;

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SetupArgs {
    recovery_key: Option<String>,
    password: Option<String>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ResetArgs {
    password: Option<String>,
}

pub async fn status(bot: &Bot) -> Result<Value, ApiError> {
    let status = bot.status().await.map_err(internal)?;
    let identity = if status.cross_signing_complete {
        "ready"
    } else {
        let encryption = bot.client().encryption();
        let own = bot
            .client()
            .user_id()
            .ok_or_else(|| internal("no user id"))?;
        match encryption.request_user_identity(own).await {
            Ok(Some(_)) => "unverified",
            Ok(None) => "missing",
            Err(e) => return Err(login_error(&e.into())),
        }
    };
    let backup = match bot.client().encryption().backups().state() {
        BackupState::Enabled => "enabled",
        _ => "disabled",
    };
    Ok(json!({
        "identity": identity,
        "device_verified": status.device_cross_signed,
        "backup": backup,
        "recovery_key_saved": status.recovery_key_saved,
    }))
}

pub async fn setup(account: &mut Account, args: SetupArgs) -> Result<Value, ApiError> {
    let key_given = args.recovery_key.is_some();
    reconnect_with(account, args.password, args.recovery_key).await?;
    let bot = account.bot()?;
    let outcome = bot.ensure_identity().await.map_err(identity_error)?;
    Ok(match outcome {
        IdentityOutcome::Ready => json!({"outcome": "ready"}),
        IdentityOutcome::Recovered => json!({"outcome": "recovered"}),
        IdentityOutcome::Created => json!({"outcome": "created", "recovery_key": new_key(bot)?}),
        IdentityOutcome::Unverified if key_given => {
            return Err(ApiError::new(
                "invalid_recovery_key",
                "the recovery key does not unlock the encryption",
            ));
        }
        IdentityOutcome::Unverified => json!({"outcome": "unverified"}),
        // identity.on_unknown is verify: setup never replaces
        IdentityOutcome::Reset => return Err(internal("the identity was replaced")),
    })
}

pub async fn reset(account: &mut Account, args: ResetArgs) -> Result<Value, ApiError> {
    reconnect_with(account, args.password, None).await?;
    let bot = account.bot()?;
    bot.reset_identity().await.map_err(identity_error)?;
    Ok(json!({"recovery_key": new_key(bot)?}))
}

async fn reconnect_with(
    account: &mut Account,
    password: Option<String>,
    recovery_key: Option<String>,
) -> Result<(), ApiError> {
    let mut extra = Map::new();
    if let Some(p) = password {
        extra.insert("password".into(), p.into());
    }
    if let Some(k) = recovery_key {
        extra.insert("recovery_key".into(), k.into());
    }
    if extra.is_empty() {
        return account.bot().map(|_| ());
    }
    account.reconnect(Value::Object(extra)).await
}

fn new_key(bot: &Bot) -> Result<String, ApiError> {
    bot.recovery_key()
        .map(|k| k.expose().to_string())
        .ok_or_else(|| internal("no recovery key after creating the identity"))
}

fn identity_error(err: anyhow::Error) -> ApiError {
    match err.downcast_ref::<IdentityError>() {
        Some(IdentityError::PasswordNeeded { .. }) => ApiError::new(
            "password_required",
            "the homeserver wants the account password",
        ),
        Some(IdentityError::ApprovalNeeded { url, .. }) => {
            let mut e = ApiError::new("approval_required", "approve the change in a browser");
            e.data = Some(json!({"url": url}));
            e
        }
        None => login_error(&err),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::account::tests::{env, login_args};

    /// dev/synapse.sh start && dev/synapse.sh user ha2 secret1
    /// cargo test -- --ignored
    #[tokio::test]
    #[ignore = "needs a homeserver, see dev/synapse.sh"]
    async fn create_recover_reset() {
        let hs = env("MATRIX_HA_TEST_HOMESERVER", "http://localhost:8008");
        let user = env("MATRIX_HA_TEST_USER2", "@ha2:localhost");
        let password = env("MATRIX_HA_TEST_PASSWORD", "secret1");
        let args = |pw: &str| {
            let mut a = login_args(&hs, pw);
            a.user = user.clone();
            a
        };
        let setup_args = |key: Option<&str>| SetupArgs {
            recovery_key: key.map(Into::into),
            password: None,
        };
        let dir = tempfile::tempdir().unwrap();

        // first device: no identity yet, setup creates one
        let mut a = Account::open(dir.path()).await.unwrap();
        a.login(args(&password)).await.unwrap();
        let before = status(a.bot().unwrap()).await.unwrap();
        assert_eq!(before["identity"], "missing");
        let created = setup(&mut a, setup_args(None)).await.unwrap();
        assert_eq!(created["outcome"], "created");
        let key = created["recovery_key"].as_str().unwrap().to_string();
        let after = status(a.bot().unwrap()).await.unwrap();
        assert_eq!(after["identity"], "ready");
        assert_eq!(after["device_verified"], true);
        assert_eq!(after["backup"], "enabled");
        assert_eq!(after["recovery_key_saved"], true);
        assert_eq!(
            setup(&mut a, setup_args(None)).await.unwrap()["outcome"],
            "ready"
        );
        a.logout().await.unwrap();

        // second device: the identity exists, the key unlocks it
        a.login(args(&password)).await.unwrap();
        assert_eq!(
            setup(&mut a, setup_args(None)).await.unwrap()["outcome"],
            "unverified"
        );
        let wrong = "EsTc 1234 5678 9abc defg hijk lmno pqrs tuvw xyzA BCDE FGHJ";
        let err = setup(&mut a, setup_args(Some(wrong))).await.unwrap_err();
        assert_eq!(err.code, "invalid_recovery_key");
        let recovered = setup(&mut a, setup_args(Some(&key))).await.unwrap();
        assert_eq!(recovered["outcome"], "recovered");
        assert_eq!(status(a.bot().unwrap()).await.unwrap()["identity"], "ready");
        drop(a);

        // after a restart the session has no password: reset asks for it
        let mut a = Account::open(dir.path()).await.unwrap();
        let no_pw = ResetArgs { password: None };
        assert_eq!(
            reset(&mut a, no_pw).await.unwrap_err().code,
            "password_required"
        );
        let bad_pw = ResetArgs {
            password: Some("wrong".into()),
        };
        assert_eq!(
            reset(&mut a, bad_pw).await.unwrap_err().code,
            "invalid_auth"
        );
        let ok_pw = ResetArgs {
            password: Some(password.clone()),
        };
        let new_key = reset(&mut a, ok_pw).await.unwrap()["recovery_key"]
            .as_str()
            .unwrap()
            .to_string();
        assert_ne!(new_key, key);
        assert_eq!(status(a.bot().unwrap()).await.unwrap()["identity"], "ready");
        a.logout().await.unwrap();
    }
}
