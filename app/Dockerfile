# Supervisor builds the app with this folder as context, so the server
# source comes from git until a prebuilt image is published.
FROM rust:1-alpine AS build
RUN apk add --no-cache build-base cmake perl git
ARG REPO=https://code.obermui.de/6543/homeassistant_matrix.git
# the Supervisor passes the version from config.yaml; each release has a tag
ARG BUILD_VERSION
RUN git clone --depth 1 --branch "v${BUILD_VERSION}" "$REPO" /src
WORKDIR /src/server
RUN cargo build --release --locked

FROM ghcr.io/home-assistant/base:latest
COPY --from=build /src/server/target/release/matrix-ha-server /usr/bin/matrix-ha-server
COPY run.sh /run.sh
RUN chmod a+x /run.sh
ARG BUILD_VERSION
ARG BUILD_ARCH
LABEL \
    io.hass.version="${BUILD_VERSION}" \
    io.hass.type="app" \
    io.hass.arch="${BUILD_ARCH}"
CMD ["/run.sh"]
