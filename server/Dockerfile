# Container for installs without Home Assistant OS. Build from server/:
#   docker build -t matrix-ha-server server
FROM rust:1-alpine AS build
RUN apk add --no-cache build-base cmake perl
WORKDIR /src
COPY . .
RUN cargo build --release --locked

FROM alpine:3
RUN apk add --no-cache ca-certificates
COPY --from=build /src/target/release/matrix-ha-server /usr/bin/matrix-ha-server
VOLUME /data
EXPOSE 8765
ENTRYPOINT ["/usr/bin/matrix-ha-server"]
