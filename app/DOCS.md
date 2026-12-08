# Matrix

This app holds the Matrix account of Home Assistant: the login, the encryption
keys and the recovery key. They stay in the app's data folder.

## Setup

1. Install and start the app.
2. Go to Settings > Devices & services. Home Assistant has found the Matrix
   server: select Configure and log in with the Matrix account Home Assistant
   should use.

The app makes a token on the first start and gives it only to Home Assistant.

## Backups

Backups of the app hold the login and the recovery key. Keep them encrypted.

## The first install takes long

Until a prebuilt image is published, the app compiles the server when it is
installed. On a Raspberry Pi this can take an hour.
