# Smart Tomato Greenhouse – Distributed IoT System

## Installation and Execution

### 1. Download the Project
- Download the provided ZIP file.
- Extract the ZIP file to your computer.
- Open the extracted project folder.

### 2. Prerequisites

Make sure you have installed:

- **Docker Desktop** (required).
- An active internet connection to download the required Docker images and dependencies.
- pika
- influxdb-client
- scikit-learn
-----------> python -m pip install pika scikit-learn influxdb-client

Make sure Docker Desktop is running before proceeding.

### 3. Environment Configuration

- Open the `.env` file located in the project root folder.
- Replace the placeholder values (such as `ur token`) with your own credentials and configuration.
- Save the file before launching the project.

### 4. Build and Run the Project

Open a terminal inside the project folder and execute:

```bash
docker compose up -d --build
```

Docker Compose will automatically:
- Download the required base images.
- Build the project images.
- Create the containers and network.
- Start all services.

### 5. Check the Services

To check whether all containers are running:

```bash
docker compose ps
```

To view the logs:

```bash
docker compose logs -f
```

### 6. Stop the Project

To stop all services:

```bash
docker compose down
```
