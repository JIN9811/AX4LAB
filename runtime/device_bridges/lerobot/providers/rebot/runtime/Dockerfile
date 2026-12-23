FROM ros:jazzy-ros-base-noble
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ros-jazzy-moveit ros-jazzy-ros2-control ros-jazzy-ros2-controllers \
    ros-jazzy-xacro ros-jazzy-rviz2 ros-jazzy-warehouse-ros-sqlite \
    ros-jazzy-moveit-task-constructor-core ros-jazzy-moveit-task-constructor-msgs \
    ros-jazzy-moveit-task-constructor-capabilities ros-jazzy-moveit-task-constructor-visualization python3-pytest python3-scipy python3-yaml \
    python3-websockets python3-colcon-common-extensions xvfb xauth \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /workspace
ENV ROS_DOMAIN_ID=73
ENV ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ros-jazzy-moveit-servo && rm -rf /var/lib/apt/lists/*

# Native MoveIt kinematics plugin; no Python/Conda dependency in Servo.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ros-jazzy-pinocchio ros-jazzy-ament-cmake-gtest && rm -rf /var/lib/apt/lists/*

# XRoboToolkit-style Placo IK in a separate runtime (NumPy/Pinocchio ABI).
COPY requirements-placo.txt /tmp/requirements-placo.txt
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-venv \
    && python3 -m venv --system-site-packages /opt/placo-venv \
    && /opt/placo-venv/bin/python -m pip install --no-cache-dir -r /tmp/requirements-placo.txt \
    && rm -rf /var/lib/apt/lists/*
