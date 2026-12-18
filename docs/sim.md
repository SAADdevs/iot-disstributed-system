# Simulator Service

## 1. Overview

The Simulator Service is responsible for generating simulated sensor measurements representing agricultural parcels in the Souss-Massa region.

It allows the distributed IoT platform to operate and be tested without requiring physical sensors. The service periodically generates measurements and sends them to RabbitMQ for processing by the other services.

## 2. Generated Measurements

The simulator generates the following environmental measurements:

- **Temperature:** Simulated air temperature.
- **Air Humidity:** Percentage of humidity in the surrounding air.
- **Soil Humidity:** Percentage of moisture in the soil.

Each measurement is associated with a sensor identifier (`sensor_id`), allowing the platform to distinguish between different simulated sensors.

## 3. Data Format

Measurements are represented as JSON messages.

Example:

```json
{
  "sensor_id": "sensor_01",
  "temperature": 28.5,
  "humidity": 65.2,
  "soil_humidity": 42.8
}
```

This structured format allows other services to receive and process the measurements consistently.

## 4. Communication with RabbitMQ

The simulator communicates with RabbitMQ using the Pika Python library.

The generated messages are published to the RabbitMQ exchange named `sensors`.

RabbitMQ distributes these messages to the appropriate queues according to the configured bindings. The ingestion service receives the measurements through the `influx_ingest` queue.

## 5. Technologies Used

- **Python:** Implements the simulation logic.
- **Pika:** Handles communication with RabbitMQ.
- **RabbitMQ:** Acts as the message broker.
- **Docker:** Runs the simulator as an independent container.

## 6. Execution

The simulator is launched as part of the Docker Compose environment.

To inspect its logs:

```bash
docker compose logs -f simulator
```

The service name in the command should match its name in the Docker Compose configuration.

## 7. Role in the Distributed System

The simulator represents the data-producing component of the platform. It continuously generates sensor measurements and publishes them to RabbitMQ, allowing the ingestion and other services to process the data independently.
