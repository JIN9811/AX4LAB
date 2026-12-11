FROM rebot-planning-mtc-build:local
USER root
RUN apt-get update && apt-get install -y --no-install-recommends ros-jazzy-behaviortree-cpp ros-jazzy-generate-parameter-library libboost-dev libfmt-dev libsqlite3-dev libssl-dev libtinyxml2-dev ros-jazzy-tinyxml2-vendor nlohmann-json3-dev python3-aiohttp python3-pytest && rm -rf /var/lib/apt/lists/*
