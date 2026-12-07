//! Rooms, messages and the events of the sync loop.

use matrix_bot::{Bot, EventKind, Message, Update};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::account::login_error;
use crate::protocol::ApiError;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CreateDmArgs {
    user_id: String,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SendArgs {
    room_id: String,
    text: String,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReactArgs {
    room_id: String,
    event_id: String,
    key: String,
}

pub async fn rooms(bot: &Bot) -> Value {
    let rooms: Vec<Value> = bot
        .joined_rooms()
        .await
        .into_iter()
        .map(|r| {
            json!({
                "room_id": r.room_id,
                "name": r.name,
                "encrypted": r.encrypted,
                "direct": r.direct,
            })
        })
        .collect();
    json!({"rooms": rooms})
}

pub async fn create_dm(bot: &Bot, args: CreateDmArgs) -> Result<Value, ApiError> {
    let room_id = bot
        .create_dm(&args.user_id)
        .await
        .map_err(|e| login_error(&e))?;
    Ok(json!({"room_id": room_id}))
}

pub async fn send(bot: &Bot, args: SendArgs) -> Result<Value, ApiError> {
    joined(bot, &args.room_id)?;
    let event_id = bot
        .send(&args.room_id, &Message::text(args.text))
        .await
        .map_err(|e| login_error(&e))?;
    Ok(json!({"event_id": event_id}))
}

pub async fn react(bot: &Bot, args: ReactArgs) -> Result<Value, ApiError> {
    joined(bot, &args.room_id)?;
    let event_id = bot
        .react(&args.room_id, &args.event_id, &args.key)
        .await
        .map_err(|e| login_error(&e))?;
    Ok(json!({"event_id": event_id}))
}

fn joined(bot: &Bot, room_id: &str) -> Result<(), ApiError> {
    bot.room(room_id)
        .map(|_| ())
        .map_err(|e| ApiError::new("invalid_args", format!("{e:#}")))
}

/// The protocol event for a sync update, if there is one. Events from the
/// account itself are left out.
pub fn event(update: &Update, own_user: &str) -> Option<Value> {
    let Update::Event(ev) = update else {
        return None;
    };
    if ev.sender == own_user {
        return None;
    }
    let (name, data) = match &ev.kind {
        EventKind::Text(text) => (
            "message",
            json!({
                "room_id": ev.room_id,
                "event_id": ev.id,
                "sender": ev.sender,
                "text": text.body,
                "timestamp": ev.ts_ms,
            }),
        ),
        EventKind::Reaction { target, key } => (
            "reaction",
            json!({
                "room_id": ev.room_id,
                "event_id": ev.id,
                "sender": ev.sender,
                "relates_to": target,
                "key": key,
            }),
        ),
        _ => return None,
    };
    Some(json!({"type": "event", "event": name, "data": data}))
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;
    use std::time::Duration;

    use matrix_bot::{InviteOutcome, MatrixConfig, RoomEvent, Text};
    use tokio::sync::mpsc;

    use super::*;
    use crate::account::Account;
    use crate::account::tests::{env, login_args};
    use crate::encryption;
    use crate::settings::{Invite, Settings};

    /// Wait up to 30 s for the first item that `pick` accepts.
    async fn wait_for<T, R>(
        mut next: impl AsyncFnMut() -> Option<T>,
        pick: impl Fn(&T) -> Option<R>,
    ) -> R {
        tokio::time::timeout(Duration::from_secs(30), async {
            loop {
                let item = next().await.expect("channel closed");
                if let Some(r) = pick(&item) {
                    return r;
                }
            }
        })
        .await
        .expect("timed out")
    }

    /// dev/synapse.sh start && dev/synapse.sh user ha3 secret1 &&
    /// dev/synapse.sh user human secret1; cargo test -- --ignored
    #[tokio::test]
    #[ignore = "needs a homeserver, see dev/synapse.sh"]
    async fn messages_reactions_invites() {
        let hs = env("MATRIX_HA_TEST_HOMESERVER", "http://localhost:8008");
        let password = env("MATRIX_HA_TEST_PASSWORD", "secret1");
        let (ha_user, human_user) = ("@ha3:localhost", "@human:localhost");
        let dirs = (tempfile::tempdir().unwrap(), tempfile::tempdir().unwrap());

        // the human: another matrix-bot that accepts invites from the account
        let human_config: MatrixConfig = serde_json::from_value(json!({
            "homeserver": hs, "user": human_user, "password": password,
            "state_dir": dirs.1.path(),
            "invite": {"allow_users": [ha_user]},
        }))
        .unwrap();
        let human = Arc::new(Bot::start(human_config.resolve().unwrap()).await.unwrap());
        let (tx, mut human_rx) = mpsc::channel(64);
        tokio::spawn(human.run(tx));

        let mut a = Account::open(dirs.0.path()).await.unwrap();
        let mut ha_args = login_args(&hs, &password);
        ha_args.user = ha_user.into();
        a.login(ha_args).await.unwrap();
        let setup = encryption::SetupArgs::default();
        encryption::setup(&mut a, setup).await.unwrap();
        let settings = Settings {
            invite: Invite {
                allow_users: vec![human_user.into()],
                allow_servers: vec![],
            },
        };
        a.set_settings(settings).await.unwrap();
        let mut events = a.events().subscribe();

        // the account opens an encrypted DM, the human joins
        let dm = create_dm(
            a.bot().unwrap(),
            CreateDmArgs {
                user_id: human_user.into(),
            },
        )
        .await
        .unwrap()["room_id"]
            .as_str()
            .unwrap()
            .to_string();
        wait_for(
            async || human_rx.recv().await,
            |u| match u {
                Update::Invite(i) if i.room_id == dm && i.outcome == InviteOutcome::Joined => {
                    Some(())
                }
                _ => None,
            },
        )
        .await;

        // human -> account
        let human_msg = human.send(&dm, &Message::text("hello ha")).await.unwrap();
        let got = wait_for(
            async || events.recv().await.ok(),
            |e| (e["event"] == "message" && e["data"]["event_id"] == human_msg).then(|| e.clone()),
        )
        .await;
        assert_eq!(got["data"]["text"], "hello ha");
        assert_eq!(got["data"]["sender"], human_user);

        // account -> human: message and reaction
        let send_args = SendArgs {
            room_id: dm.clone(),
            text: "hello human".into(),
        };
        let ha_msg = send(a.bot().unwrap(), send_args).await.unwrap()["event_id"]
            .as_str()
            .unwrap()
            .to_string();
        let body = wait_for(
            async || human_rx.recv().await,
            |u| match u {
                Update::Event(ev) if ev.id == ha_msg => match &ev.kind {
                    EventKind::Text(t) => Some(t.body.clone()),
                    _ => None,
                },
                _ => None,
            },
        )
        .await;
        assert_eq!(body, "hello human");
        let react_args = ReactArgs {
            room_id: dm.clone(),
            event_id: human_msg.clone(),
            key: "👍".into(),
        };
        react(a.bot().unwrap(), react_args).await.unwrap();
        let key = wait_for(
            async || human_rx.recv().await,
            |u| match u {
                Update::Event(ev) => match &ev.kind {
                    EventKind::Reaction { target, key } if *target == human_msg => {
                        Some(key.clone())
                    }
                    _ => None,
                },
                _ => None,
            },
        )
        .await;
        assert_eq!(key, "👍");

        // human -> account: reaction
        human.react(&dm, &ha_msg, "🎉").await.unwrap();
        let got = wait_for(
            async || events.recv().await.ok(),
            |e| (e["event"] == "reaction" && e["data"]["relates_to"] == ha_msg).then(|| e.clone()),
        )
        .await;
        assert_eq!(got["data"]["key"], "🎉");

        // the human is on the allow list: the account joins the human's DM
        let human_dm = human.create_dm(ha_user).await.unwrap();
        tokio::time::timeout(Duration::from_secs(30), async {
            loop {
                let list = rooms(a.bot().unwrap()).await;
                let joined = list["rooms"].as_array().unwrap();
                if joined.iter().any(|r| r["room_id"] == human_dm) {
                    let r = joined.iter().find(|r| r["room_id"] == dm).unwrap();
                    assert_eq!(r["encrypted"], true);
                    assert_eq!(r["direct"], true);
                    return;
                }
                tokio::time::sleep(Duration::from_millis(200)).await;
            }
        })
        .await
        .expect("the account did not join the human's DM");

        a.logout().await.unwrap();
    }

    fn update(sender: &str, kind: EventKind) -> Update {
        Update::Event(RoomEvent {
            room_id: "!r:x".into(),
            id: "$e".into(),
            sender: sender.into(),
            ts_ms: 7,
            thread_root: None,
            kind,
            encryption: None,
            raw: Value::Null,
        })
    }

    fn text(body: &str) -> EventKind {
        EventKind::Text(Text {
            msgtype: "m.text".into(),
            body: body.into(),
            formatted_body: None,
            mentions: None,
            reply_to: None,
        })
    }

    #[test]
    fn message_event() {
        let ev = event(&update("@a:x", text("hi")), "@ha:x").unwrap();
        assert_eq!(ev["event"], "message");
        assert_eq!(
            ev["data"],
            json!({"room_id": "!r:x", "event_id": "$e", "sender": "@a:x", "text": "hi", "timestamp": 7})
        );
    }

    #[test]
    fn reaction_event() {
        let kind = EventKind::Reaction {
            target: "$t".into(),
            key: "👍".into(),
        };
        let ev = event(&update("@a:x", kind), "@ha:x").unwrap();
        assert_eq!(ev["event"], "reaction");
        assert_eq!(ev["data"]["relates_to"], "$t");
        assert_eq!(ev["data"]["key"], "👍");
    }

    #[test]
    fn own_and_other_events_are_left_out() {
        assert!(event(&update("@ha:x", text("me")), "@ha:x").is_none());
        assert!(event(&update("@a:x", EventKind::Other), "@ha:x").is_none());
        assert!(
            event(
                &Update::LeftAlone {
                    room_id: "!r:x".into()
                },
                "@ha:x"
            )
            .is_none()
        );
    }
}
