# Match fetch-emsdk.sh on Intel and Apple Silicon Docker hosts.
FROM emscripten/emsdk:3.1.10
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    bison flex pkg-config libssl-dev libffi-dev zlib1g-dev liblzma-dev libbz2-dev \
    libsqlite3-dev libreadline-dev libncurses-dev libgdbm-dev uuid-dev \
    && rm -rf /var/lib/apt/lists/*
# QtQml checks for the unversioned Python command.
RUN ln -s /usr/bin/python3 /usr/local/bin/python
WORKDIR /work
