mod account;
mod chat;
mod config;
mod encryption;
mod invites;
mod protocol;
mod server;
mod settings;

use tracing_subscriber::EnvFilter;

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    tracing_subscriber::fmt()
        .with_env_filter(EnvFilter::try_from_default_env().unwrap_or_else(|_| "info".into()))
        .init();
    let config = config::Config::from_env()?;
    std::fs::create_dir_all(&config.data_dir)?;
    let account = account::Account::open(&config.data_dir).await?;
    let listener = tokio::net::TcpListener::bind(config.listen).await?;
    tracing::info!(
        listen = %config.listen,
        data_dir = %config.data_dir.display(),
        version = env!("CARGO_PKG_VERSION"),
        "matrix-ha-server started"
    );
    server::run(listener, config.token, account, async {
        let _ = tokio::signal::ctrl_c().await;
    })
    .await
}
