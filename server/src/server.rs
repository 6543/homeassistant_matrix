use std::sync::Arc;

use axum::Router;
use axum::extract::State;
use axum::extract::ws::{Message, WebSocket, WebSocketUpgrade};
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Response};
use axum::routing::get;
use serde_json::Value;
use tokio::net::TcpListener;
use tokio::sync::{Mutex, broadcast, mpsc};

use crate::account::Account;
use crate::protocol::{self, ApiError, Command};
use crate::settings::Settings;
use crate::{chat, encryption, invites};

// files travel base64 encoded inside one message
const MAX_MESSAGE: usize = 64 << 20;

struct AppState {
    token: String,
    events: broadcast::Sender<Value>,
    account: Mutex<Account>,
}

pub async fn run(
    listener: TcpListener,
    token: String,
    account: Account,
    shutdown: impl Future<Output = ()> + Send + 'static,
) -> anyhow::Result<()> {
    let app = Router::new()
        .route("/ws", get(upgrade))
        .with_state(Arc::new(AppState {
            token,
            events: account.events(),
            account: Mutex::new(account),
        }));
    axum::serve(listener, app)
        .with_graceful_shutdown(shutdown)
        .await?;
    Ok(())
}

async fn upgrade(
    State(state): State<Arc<AppState>>,
    headers: HeaderMap,
    ws: WebSocketUpgrade,
) -> Response {
    let given = headers
        .get(header::AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "));
    if !given.is_some_and(|t| same_secret(t, &state.token)) {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    ws.max_message_size(MAX_MESSAGE)
        .max_frame_size(MAX_MESSAGE)
        .on_upgrade(move |socket| connection(socket, state))
}

// no early exit on the first different byte
fn same_secret(a: &str, b: &str) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0, |acc, (x, y)| acc | (x ^ y))
            == 0
}

async fn connection(mut socket: WebSocket, state: Arc<AppState>) {
    let (out_tx, mut out_rx) = mpsc::unbounded_channel::<Value>();
    let mut subscribed = false;
    if send(&mut socket, protocol::server_info()).await.is_err() {
        return;
    }
    loop {
        tokio::select! {
            incoming = socket.recv() => match incoming {
                Some(Ok(Message::Text(text))) => match protocol::parse(text.as_str()) {
                    Ok(cmd) if cmd.command == "subscribe" => {
                        if !subscribed {
                            subscribed = true;
                            tokio::spawn(forward_events(state.events.subscribe(), out_tx.clone()));
                        }
                        let _ = out_tx.send(protocol::result(cmd.id, serde_json::json!({})));
                    }
                    Ok(cmd) => {
                        let (state, out) = (state.clone(), out_tx.clone());
                        // commands may take long (login): answer in any order
                        tokio::spawn(async move {
                            let id = cmd.id;
                            let msg = match dispatch(&state, cmd).await {
                                Ok(result) => protocol::result(id, result),
                                Err(err) => protocol::error(Some(id), &err),
                            };
                            let _ = out.send(msg);
                        });
                    }
                    Err((id, err)) => {
                        let _ = out_tx.send(protocol::error(id, &err));
                    }
                },
                Some(Ok(Message::Binary(_))) => {
                    let err = ApiError::new("invalid_message", "binary frames are not supported");
                    let _ = out_tx.send(protocol::error(None, &err));
                }
                Some(Ok(_)) => {}
                Some(Err(_)) | None => break,
            },
            Some(msg) = out_rx.recv() => {
                if send(&mut socket, msg).await.is_err() {
                    break;
                }
            }
        }
    }
}

async fn forward_events(mut events: broadcast::Receiver<Value>, out: mpsc::UnboundedSender<Value>) {
    loop {
        match events.recv().await {
            Ok(event) => {
                if out.send(event).is_err() {
                    return;
                }
            }
            Err(broadcast::error::RecvError::Lagged(n)) => {
                tracing::warn!("a client was too slow, {n} events dropped");
            }
            Err(broadcast::error::RecvError::Closed) => return,
        }
    }
}

async fn send(socket: &mut WebSocket, msg: Value) -> Result<(), axum::Error> {
    socket.send(Message::Text(msg.to_string().into())).await
}

async fn dispatch(state: &AppState, cmd: Command) -> Result<Value, ApiError> {
    match cmd.command.as_str() {
        "account.status" => Ok(state.account.lock().await.status().await),
        "account.login" => {
            let args = protocol::args(cmd.args)?;
            state.account.lock().await.login(args).await
        }
        "account.logout" => state.account.lock().await.logout().await,
        "encryption.status" => encryption::status(state.account.lock().await.bot()?).await,
        "encryption.setup" => {
            let args = protocol::args(cmd.args)?;
            encryption::setup(&mut *state.account.lock().await, args).await
        }
        "encryption.reset" => {
            let args = protocol::args(cmd.args)?;
            encryption::reset(&mut *state.account.lock().await, args).await
        }
        "settings.get" => {
            let settings = state.account.lock().await.settings().clone();
            serde_json::to_value(settings).map_err(|e| ApiError::new("internal", e.to_string()))
        }
        "settings.set" => {
            let settings: Settings = protocol::args(cmd.args)?;
            state.account.lock().await.set_settings(settings).await
        }
        "rooms.list" => Ok(chat::rooms(state.account.lock().await.bot()?).await),
        "rooms.create_dm" => {
            let args = protocol::args(cmd.args)?;
            chat::create_dm(state.account.lock().await.bot()?, args).await
        }
        "message.send" => {
            let args = protocol::args(cmd.args)?;
            chat::send(state.account.lock().await.bot()?, args).await
        }
        "message.react" => {
            let args = protocol::args(cmd.args)?;
            chat::react(state.account.lock().await.bot()?, args).await
        }
        "media.send" => {
            let args = protocol::args(cmd.args)?;
            chat::send_media(state.account.lock().await.bot()?, args).await
        }
        "media.download" => {
            let args = protocol::args(cmd.args)?;
            chat::download_media(state.account.lock().await.bot()?, args).await
        }
        "invites.list" => Ok(invites::list(state.account.lock().await.bot()?).await),
        "invites.accept" => {
            let args: invites::InviteArgs = protocol::args(cmd.args)?;
            state.account.lock().await.accept_invite(args.room_id).await
        }
        "invites.reject" => {
            let args = protocol::args(cmd.args)?;
            invites::reject(state.account.lock().await.bot()?, args).await
        }
        other => Err(ApiError::new(
            "unknown_command",
            format!("unknown command {other}"),
        )),
    }
}

#[cfg(test)]
mod tests {
    use futures_util::{SinkExt, StreamExt};
    use tokio_tungstenite::tungstenite::client::IntoClientRequest;
    use tokio_tungstenite::tungstenite::{self, Message as WsMessage};

    use super::*;

    const TOKEN: &str = "test-token";

    async fn start() -> String {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        let dir = tempfile::tempdir().unwrap().keep();
        let account = Account::open(&dir).await.unwrap();
        tokio::spawn(run(listener, TOKEN.into(), account, std::future::pending()));
        format!("ws://{addr}/ws")
    }

    async fn connect(
        url: &str,
        token: Option<&str>,
    ) -> Result<
        tokio_tungstenite::WebSocketStream<
            tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>,
        >,
        tungstenite::Error,
    > {
        let mut req = url.into_client_request().unwrap();
        if let Some(t) = token {
            req.headers_mut()
                .insert("Authorization", format!("Bearer {t}").parse().unwrap());
        }
        Ok(tokio_tungstenite::connect_async(req).await?.0)
    }

    async fn next_json<S>(ws: &mut S) -> Value
    where
        S: StreamExt<Item = Result<WsMessage, tungstenite::Error>> + Unpin,
    {
        match ws.next().await.unwrap().unwrap() {
            WsMessage::Text(t) => serde_json::from_str(t.as_str()).unwrap(),
            other => panic!("unexpected frame {other:?}"),
        }
    }

    #[test]
    fn secrets_compare() {
        assert!(same_secret("abc", "abc"));
        assert!(!same_secret("abc", "abd"));
        assert!(!same_secret("abc", "abcd"));
    }

    #[tokio::test]
    async fn rejects_missing_or_wrong_token() {
        let url = start().await;
        for token in [None, Some("wrong")] {
            match connect(&url, token).await {
                Err(tungstenite::Error::Http(resp)) => assert_eq!(resp.status(), 401),
                other => panic!("expected 401, got {other:?}"),
            }
        }
    }

    #[tokio::test]
    async fn handshake_and_errors() {
        let url = start().await;
        let mut ws = connect(&url, Some(TOKEN)).await.unwrap();

        let info = next_json(&mut ws).await;
        assert_eq!(info["type"], "server_info");
        assert_eq!(info["schema_version"], protocol::SCHEMA_VERSION);
        assert_eq!(info["min_schema_version"], protocol::MIN_SCHEMA_VERSION);

        ws.send(WsMessage::text(r#"{"id": 1, "command": "nope"}"#))
            .await
            .unwrap();
        let msg = next_json(&mut ws).await;
        assert_eq!(msg["type"], "error");
        assert_eq!(msg["id"], 1);
        assert_eq!(msg["code"], "unknown_command");

        ws.send(WsMessage::text(r#"{"id": 2, "command": "account.status"}"#))
            .await
            .unwrap();
        let msg = next_json(&mut ws).await;
        assert_eq!(msg["id"], 2);
        assert_eq!(msg["result"]["logged_in"], false);

        ws.send(WsMessage::text(r#"{"id": 3, "command": "account.login"}"#))
            .await
            .unwrap();
        assert_eq!(next_json(&mut ws).await["code"], "invalid_args");

        ws.send(WsMessage::text(r#"{"id": 4, "command": "account.logout"}"#))
            .await
            .unwrap();
        assert_eq!(next_json(&mut ws).await["code"], "not_logged_in");

        ws.send(WsMessage::text("not json")).await.unwrap();
        let msg = next_json(&mut ws).await;
        assert_eq!(msg["code"], "invalid_message");
        assert!(msg["id"].is_null());
    }
}
