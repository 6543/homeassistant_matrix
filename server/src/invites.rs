//! Invites the allow lists do not accept, kept open when `invite.ask` is on.

use matrix_bot::{Bot, Invite, InviteOutcome};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::protocol::ApiError;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InviteArgs {
    pub(crate) room_id: String,
}

pub async fn list(bot: &Bot) -> Value {
    let invites: Vec<Value> = bot
        .pending_invites()
        .await
        .into_iter()
        .map(|i| {
            json!({
                "room_id": i.room_id,
                "inviter": i.inviter,
                "direct": i.direct,
                "name": i.name,
            })
        })
        .collect();
    json!({"invites": invites})
}

/// Fails when there is no open invite, so the caller gets an error at once
/// and not only a missing event later.
pub async fn check_open(bot: &Bot, room_id: &str) -> Result<(), ApiError> {
    if bot
        .pending_invites()
        .await
        .iter()
        .any(|i| i.room_id == room_id)
    {
        Ok(())
    } else {
        Err(ApiError::new(
            "invalid_args",
            format!("no open invite to {room_id}"),
        ))
    }
}

pub async fn reject(bot: &Bot, args: InviteArgs) -> Result<Value, ApiError> {
    check_open(bot, &args.room_id).await?;
    bot.reject_invite(&args.room_id)
        .await
        .map_err(|e| ApiError::new("invalid_args", format!("{e:#}")))?;
    Ok(json!({}))
}

/// The `invite` protocol event.
pub fn event(invite: &Invite) -> Value {
    let outcome = match invite.outcome {
        InviteOutcome::Joined => "joined",
        InviteOutcome::NotAllowed => "rejected",
        InviteOutcome::TooLarge => "too_large",
        InviteOutcome::JoinFailed => "join_failed",
        InviteOutcome::Pending => "pending",
    };
    json!({
        "type": "event",
        "event": "invite",
        "data": {
            "room_id": invite.room_id,
            "inviter": invite.inviter,
            "direct": invite.direct,
            "outcome": outcome,
        },
    })
}

#[cfg(test)]
mod tests {
    use matrix_bot::MatrixConfig;

    use super::*;
    use crate::account::Account;
    use crate::account::tests::{env, login_args};
    use crate::chat::tests::wait_for;
    use crate::settings::{Invite as InviteSettings, Settings};

    #[test]
    fn event_names_the_outcome() {
        let invite = Invite {
            room_id: "!r:x".into(),
            inviter: Some("@a:x".into()),
            outcome: InviteOutcome::Pending,
            direct: true,
        };
        assert_eq!(
            event(&invite),
            json!({"type": "event", "event": "invite", "data": {
                "room_id": "!r:x", "inviter": "@a:x", "direct": true, "outcome": "pending",
            }})
        );
        let rejected = Invite {
            outcome: InviteOutcome::NotAllowed,
            ..invite
        };
        assert_eq!(event(&rejected)["data"]["outcome"], "rejected");
    }

    /// dev/synapse.sh start && dev/synapse.sh user ha4 secret1 &&
    /// dev/synapse.sh user human2 secret1; cargo test -- --ignored
    #[tokio::test]
    #[ignore = "needs a homeserver, see dev/synapse.sh"]
    async fn ask_accept_reject() {
        let hs = env("MATRIX_HA_TEST_HOMESERVER", "http://localhost:8008");
        let password = env("MATRIX_HA_TEST_PASSWORD", "secret1");
        let (ha_user, human_user) = ("@ha4:localhost", "@human2:localhost");
        let dirs = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());

        let human_config: MatrixConfig = serde_json::from_value(json!({
            "homeserver": hs, "user": human_user, "password": password,
            "state_dir": dirs.1.path(),
        }))
        .unwrap();
        let human = Bot::start(human_config.resolve().unwrap()).await.unwrap();

        let mut a = Account::open(dirs.0.path()).await.unwrap();
        let mut ha_args = login_args(&hs, &password);
        ha_args.user = ha_user.into();
        a.login(ha_args).await.unwrap();
        let mut ask = Settings::default();
        ask.invite.ask = true;
        a.set_settings(ask).await.unwrap();
        let mut events = a.events().subscribe();
        let outcome = |room: String| {
            move |e: &Value| {
                (e["event"] == "invite" && e["data"]["room_id"] == room)
                    .then(|| e["data"]["outcome"].as_str().unwrap().to_string())
            }
        };

        // kept open, then rejected
        let first = human.create_dm(ha_user).await.unwrap();
        let got = wait_for(async || events.recv().await.ok(), outcome(first.clone())).await;
        assert_eq!(got, "pending");
        let listed = list(a.bot().unwrap()).await;
        assert_eq!(listed["invites"][0]["room_id"], first.as_str());
        assert_eq!(listed["invites"][0]["inviter"], human_user);
        let args = InviteArgs {
            room_id: first.clone(),
        };
        reject(a.bot().unwrap(), args).await.unwrap();
        assert_eq!(list(a.bot().unwrap()).await, json!({"invites": []}));
        let again = InviteArgs { room_id: first };
        assert_eq!(
            reject(a.bot().unwrap(), again).await.unwrap_err().code,
            "invalid_args"
        );

        // kept open, then accepted in the background
        let second = human.create_dm(ha_user).await.unwrap();
        let got = wait_for(async || events.recv().await.ok(), outcome(second.clone())).await;
        assert_eq!(got, "pending");
        assert_eq!(a.accept_invite(second.clone()).await.unwrap(), json!({}));
        let got = wait_for(async || events.recv().await.ok(), outcome(second)).await;
        assert_eq!(got, "joined");

        // a new allow list applies without a new session
        let allow = Settings {
            invite: InviteSettings {
                allow_users: vec![human_user.into()],
                ..Default::default()
            },
        };
        a.set_settings(allow).await.unwrap();
        let third = human.create_dm(ha_user).await.unwrap();
        let got = wait_for(async || events.recv().await.ok(), outcome(third)).await;
        assert_eq!(got, "joined");
    }
}
